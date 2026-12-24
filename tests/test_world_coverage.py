"""Coverage outside the US and Europe: hand-kept prices, Ember prices, zones
without sample values, and the integrity of the site list."""
import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pipeline import build, config, history
from pipeline.providers import Update, ember_prices, published

DATA = Path(__file__).resolve().parent.parent / "data"
NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)
RATES = {"USD": 1.2, "JPY": 180.0}


def table(path):
    with open(DATA / path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


SITES, BASE, PRICES = table("sites.csv"), table("baseline/zones_sample.csv"), published.load()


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
    assert got[("PL", build.SAME_PERIOD)] == (42.0, "2026-S1")
    assert any(e.startswith("AT:") for e in errors)


def test_ember_prices_reject_unknown_columns():
    with pytest.raises(ValueError):
        ember_prices.parse("a,b\n1,2\n")


BLANK = "zone,wholesale_usd_mwh,tariff_usd_mwh,carbon_g_kwh\nPH,,,\n"


def test_zone_without_sample_values_stays_blank_until_fetched():
    rows, _ = build.merge(build.read_rows(BLANK), [], [], NOW)
    assert rows[0]["tariff_usd_mwh"] == rows[0]["tariff_usd_mwh_label"] == ""


def test_tariff_is_worked_out_from_wholesale_when_there_is_no_sample():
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
    priced = {r["zone"] for r in PRICES}
    for z in BASE:
        if not z["tariff_usd_mwh"]:
            assert z["zone"] in priced or z["zone"] in config.EUROSTAT_GEO, z["zone"]
        if not z["carbon_g_kwh"]:
            assert z["zone"] in config.EMBER_COUNTRY, z["zone"]
