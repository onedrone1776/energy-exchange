"""Coverage outside the US and Europe: hand-kept prices, market feeds, clean
power costs, zones without values, and the integrity of the site list."""
import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pipeline import build, config, history
from pipeline.run import SAME_PERIOD
from pipeline.providers import Update, clean_costs, ember_prices, history_prices, market_months, published

DATA = Path(__file__).resolve().parent.parent / "data"
NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
RATES = {"USD": 1.2, "JPY": 180.0}


def table(path):
    with open(DATA / path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


SITES, BASE, PRICES = table("sites.csv"), table("baseline/zone_list.csv"), published.load()


def price(**kw):
    return {"zone": "X", "field": "tariff_usd_mwh", "value_per_mwh": "15000", "currency": "JPY",
            "units_per_usd": "", "source": "S", "as_of": "2026-09", "label": "reported", **kw}


def test_published_price_uses_the_ecb_rate():
    updates, errors = published.run(RATES, [price()])
    assert not errors and updates[0].value == 100.0  # 150 yen to the dollar


def test_published_price_uses_the_rate_in_the_file_first():
    updates, _ = published.run(RATES, [price(units_per_usd="300")])
    assert updates[0].value == 50.0


def test_published_price_without_a_rate_is_reported_and_skipped():
    updates, errors = published.run({}, [price()])
    assert updates == [] and "JPY" in errors[0]


def test_published_prices_are_complete():
    zones = {r["zone"] for r in BASE}
    keys = [(r["zone"], r["field"]) for r in PRICES]
    assert len(keys) == len(set(keys))
    for r in PRICES:
        assert r["zone"] in zones and r["field"] in build.TRACKED
        assert r["source_url"].startswith("https://") and r["as_of"] and float(r["value_per_mwh"]) > 0
        assert r["label"] in ("reported", "estimated")


EMBER = ("Country,ISO3 Code,Date,Price (EUR/MWhe)\n"
         + "".join(f"Poland,POL,2026-{m:02d}-01,{m * 10}\n" for m in range(1, 13)))


def test_ember_prices_use_complete_months_and_the_tariff_period():
    updates, errors = ember_prices.run(1.2, {"PL": "2026-S1"}, NOW, ember_prices.parse(EMBER))
    got = {(u.zone, u.field): (u.value, u.as_of) for u in updates}
    assert got[("PL", "wholesale_usd_mwh")] == (132.0, "2026-11")  # December is not over
    assert got[("PL", SAME_PERIOD)] == (42.0, "2026-S1")
    assert any(e.startswith("AT:") for e in errors)


def test_ember_prices_reject_unknown_columns():
    with pytest.raises(ValueError):
        ember_prices.parse("a,b\n1,2\n")


BLANK = "zone,zone_name\nPH,Philippines\n"


def test_zone_without_values_stays_blank_until_fetched():
    rows, _ = build.merge(build.read_rows(BLANK), [], [], NOW)
    assert rows[0]["tariff_usd_mwh"] == rows[0]["tariff_usd_mwh_label"] == ""


def test_tariff_is_worked_out_from_wholesale_when_none_is_published():
    first, _ = build.merge(build.read_rows(BLANK), [], [Update("PH", "wholesale_usd_mwh", 70, "WESM", "2026-11", "reported")], NOW)
    assert first[0]["tariff_usd_mwh"] == "100" and first[0]["tariff_usd_mwh_label"] == "estimated"
    # and again on the next run, rather than kept
    again, _ = build.merge(build.read_rows(BLANK), first, [Update("PH", "wholesale_usd_mwh", 35, "WESM", "2026-12", "reported")], NOW)
    assert again[0]["tariff_usd_mwh"] == "50"


def test_delivery_share_matches_the_portal():
    js = (DATA.parent / "assets/js/metrics.js").read_text(encoding="utf-8")
    assert f"deliveryShare: {build.DELIVERY_SHARE:.2f}" in js


def test_sites_are_well_formed():
    assert len({s["site_id"] for s in SITES}) == len(SITES)
    zones = {z["zone"] for z in BASE}
    for s in SITES:
        assert s["zone"] in zones, s
        assert -90 <= float(s["lat"]) <= 90 and -180 <= float(s["lon"]) <= 180 and float(s["it_mw"]) > 0
        assert s["capacity_basis"] in ("reported", "derived", "estimate", "design"), s
        if s["capacity_basis"] != "estimate":
            assert s["capacity_source"].startswith("http"), s


def test_every_zone_can_get_a_tariff_and_carbon():
    priced = {r["zone"] for r in PRICES} | set(config.EUROSTAT_GEO) | set(config.EIA_STATE) | set(market_months.AEMO_REGIONS)
    carbon = set(history.mix_zones())
    for z in BASE:
        assert z["zone"] in priced, z["zone"]
        assert z["zone"] in carbon, z["zone"]


def test_clean_power_costs_cover_every_zone():
    rows = clean_costs.load()
    have = {(r["zone"], r["technology"]) for r in rows}
    assert len(have) == len(rows)
    want = {(z["zone"], t) for z in BASE for t in ("solar", "wind")} | {(z["zone"], "firm") for z in BASE if z["firm_clean"]}
    assert have == want
    updates, errors = clean_costs.run()
    assert not errors and {u.field for u in updates} <= set(build.TRACKED)
    for r in rows:
        assert r["covers"].startswith(("own: ", "region: ")) and r["source_url"].startswith("https://") and float(r["usd_per_mwh"]) > 0


class Files:
    """A session that serves the files given and answers 404 for the rest."""
    def __init__(self, files): self.files, self.asked = files, []
    def get(self, url, **kw):
        self.asked.append(url)
        body = next((b for part, b in self.files.items() if part in url), None)

        class R:
            status_code, content = (200, body) if body is not None else (404, b"")
            def raise_for_status(self): pass
        return R()


def test_jepx_takes_the_latest_full_month_once():
    lines = ["年月日,時刻コード,エリアプライス東京(円/kWh),エリアプライス関西(円/kWh)"]
    lines += [f"2026/11/{d:02d},{h},30,15" for d in range(1, 31) for h in range(1, 49)]
    lines += ["2026/12/01,1,99,99"]
    s = Files({"spot_2026": "\n".join(lines).encode("cp932")})
    updates, errors = market_months.run_jepx({}, 150.0, NOW, s)
    assert not errors and {u.zone: (u.value, u.as_of) for u in updates} == {"JP-TKY": (200.0, "2026-11"), "JP-KSI": (100.0, "2026-11")}
    stored = {u.zone: {"wholesale_usd_mwh_source": u.source, "wholesale_usd_mwh_as_of": u.as_of} for u in updates}
    s.asked.clear()
    assert market_months.run_jepx(stored, 150.0, NOW, s) == ([], []) and not s.asked


def test_emi_falls_back_to_the_month_before():
    text = "TradingDate,TradingPeriod,PointOfConnection,DollarsPerMegawattHour\n" + "2026-10-01,1,OTA2201,80\n" * 1488 + "2026-10-01,1,ABY0111,5\n"
    updates, errors = market_months.run_emi({}, 1.6, NOW, Files({"202610": text.encode()}))
    assert not errors and (updates[0].value, updates[0].as_of) == (50.0, "2026-10")


def test_aemo_needs_all_twelve_months():
    month = b"REGION,SETTLEMENTDATE,TOTALDEMAND,RRP,PERIODTYPE\nNSW1,2026/11/01 00:05:00,7000,60,TRADE\nNSW1,2026/11/01 00:10:00,7000,90,TRADE\n"
    updates, errors = market_months.run_aemo({}, 1.5, NOW, Files({"_NSW1": month}))
    assert [(u.zone, u.value, u.as_of) for u in updates] == [("AU-NSW", 50.0, "2026-11")]
    assert errors and errors[0].startswith("AU-VIC")


def test_a_failing_market_does_not_stop_the_others():
    def broken(*_): raise OSError("down")
    good = lambda stored, per_usd, now: ([per_usd], [])
    updates, errors = market_months.run({}, {"USD": 1.2, "JPY": 180.0}, NOW, (("JPY", broken), ("JPY", good), ("AUD", good)))
    assert updates == [150.0] and len(errors) == 2


def test_tariff_periods_become_dates():
    d = lambda *a: tuple(x.isoformat() for x in history_prices.span(*a))
    assert d("2025") == ("2025-01-01", "2025-12-31")
    assert d("2026-Q2") == ("2026-04-01", "2026-06-30")
    assert d("2026-10", True) == ("2025-11-01", "2026-10-31")
    assert d("2025-12", True) == ("2025-01-01", "2025-12-31")
    assert history_prices.span("2026-27x") is None


def test_same_period_average_needs_the_whole_period():
    days = {f"2026-{m:02d}-{d:02d}": 100.0 for m in (4, 5, 6) for d in range(1, 29)}
    prices = {"GB": days}
    updates, _ = history_prices.run(prices, {"GB": "2026-Q2"}, NOW)
    assert [(u.zone, u.field, u.value) for u in updates] == [("GB", SAME_PERIOD, 100.0)]
    updates, _ = history_prices.run(prices, {"GB": "2026"}, NOW)
    assert updates == []
