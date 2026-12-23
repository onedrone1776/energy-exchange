"""Offline tests for the trends history and price alerts."""
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from pipeline import history as h

FX = h.Fx({"2026-01-02": {"EUR": 1.0, "USD": 1.10, "GBP": 0.88}, "2026-01-05": {"EUR": 1.0, "USD": 1.20, "GBP": 0.80}})


def series(prices, start="2026-01-01"):
    d0 = date.fromisoformat(start)
    return {(d0 + timedelta(days=i)).isoformat(): float(p) for i, p in enumerate(prices)}


def test_fx_uses_last_rate_before_the_day():
    assert FX.usd(100, "EUR", "2026-01-04") == pytest.approx(110)   # Sunday: Friday's rate
    assert FX.usd(80, "GBP", "2026-01-09") == pytest.approx(120)
    with pytest.raises(KeyError):
        FX.usd(1, "EUR", "2026-01-01")


def test_fx_parse_skips_missing_rates():
    fx = h.Fx.parse("Date,USD,GBP,BRL,\n2026-01-02,1.1,0.85,N/A,\n")
    assert fx.table["2026-01-02"] == {"EUR": 1.0, "USD": 1.1, "GBP": 0.85}


def test_water_leaves_out_hydro_evaporation():
    assert h.water_intensity({"hydro": 100}) == 0
    assert h.water_intensity({"coal": 50, "wind": 50}) == pytest.approx(1.30)
    assert h.water_intensity({}) is None


def test_daily_mean_needs_a_nearly_full_day():
    pairs = [("2026-01-01", 10)] * 24 + [("2026-01-02", 99)] * 5
    assert h.daily_mean(pairs, 20) == {"2026-01-01": 10}


def test_chunks_cover_range_once():
    got = list(h.chunks(date(2026, 1, 1), date(2026, 1, 15), 7))
    assert got == [(date(2026, 1, 1), date(2026, 1, 7)), (date(2026, 1, 8), date(2026, 1, 14)), (date(2026, 1, 15), date(2026, 1, 15))]


def test_spike_groups_days_and_keeps_peak():
    days = series([50] * 30 + [90, 120, 60, 50])
    (run,) = h.spikes(days)
    assert (run["start"], run["end"], run["days"]) == ("2026-01-31", "2026-02-01", 2)
    assert run["peak"] == 120 and run["usual"] == 50 and run["severe"]


def test_no_spike_for_small_rise_or_short_history():
    assert h.spikes(series([10] * 30 + [20])) == []       # up 100%, but only $10
    assert h.spikes(series([50] * 10 + [200])) == []      # not enough history
    assert h.spikes(series([50] * 30 + [74])) == []       # under 50% above usual


def test_spike_when_usual_price_is_zero_or_negative():
    (run,) = h.spikes(series([-5] * 30 + [40]))
    assert run["severe"]


def test_alert_is_active_only_while_recent():
    days = series([50] * 30 + [120])
    info = {"X": {"name": "X", "zones": ["DE"]}}
    assert h.build_alerts({"X": days}, info, date(2026, 2, 1))[0]["active"]
    assert not h.build_alerts({"X": days}, info, date(2026, 2, 10))[0]["active"]
    # a normal price after the spike ends it
    days["2026-02-01"] = 50.0
    assert not h.build_alerts({"X": days}, info, date(2026, 2, 1))[0]["active"]


def test_rss_is_valid_and_not_future_dated():
    days = series([50] * 30 + [120])
    alerts = h.build_alerts({"X": days}, {"X": {"name": "A & B", "zones": ["DE"]}}, date(2026, 1, 30))
    root = ET.fromstring(h.rss(alerts, datetime(2026, 1, 30, 14, tzinfo=timezone.utc)))
    item = root.find("channel/item")
    assert item.find("title").text == "Severe price spike: A & B at $120/MWh, 140% above usual"
    assert item.find("pubDate").text.startswith("Fri, 30 Jan 2026 14:00")


def test_power_days_drops_incomplete_days():
    t0 = int(datetime(2026, 1, 1, tzinfo=h.CET).timestamp())
    times = [t0 + 3600 * i for i in range(30)]
    body = {"unix_seconds": times, "production_types": [
        {"name": "Fossil gas", "data": [10] * 30}, {"name": "Load", "data": [99] * 30}]}
    assert h.power_days(body) == {"2026-01-01": {"gas": 240}}


def test_ice_days_uses_delivery_day():
    f = pd.DataFrame({"Price hub": ["PJM WH Real Time Peak", "Other"], "Trade date": ["2026-01-02"] * 2,
                      "Delivery start date": ["2026-01-05"] * 2, "Wtd avg price $/MWh": [61.5, 1]})
    assert h.ice_days(f) == {"PJM West": {"2026-01-05": 61.5}}


def test_ercot_days():
    f = pd.DataFrame({"Delivery Date": ["01/02/2026"] * 48, "Settlement Point": ["HB_NORTH", "HB_WEST"] * 24,
                      "Settlement Point Price": [30, 90] * 24})
    assert h.ercot_days(f) == {"2026-01-02": 30}


def test_elexon_ignores_n2ex_and_empty_rows():
    body = {"data": [{"dataProvider": "APXMIDP", "settlementDate": "2026-01-02", "settlementPeriod": 1, "price": 80, "volume": 5},
                     {"dataProvider": "N2EXMIDP", "settlementDate": "2026-01-02", "settlementPeriod": 1, "price": 0, "volume": 0}]}
    assert h.elexon_days(body) == {("2026-01-02", 1): 80}


def test_ieso_hours():
    xml = '<D xmlns="http://x"><H><PricingHour>1</PricingHour><ZonalPrice>42.5</ZonalPrice></H></D>'
    assert h.ieso_hours(xml) == [42.5]


def test_ons_days_keeps_southeast():
    text = "id_subsistema;nom_subsistema;din_instante;val_cmo\nSE;SUDESTE;2026-12-23 23:30:00;36.49\nS;SUL;2026-12-23 23:30:00;1\n"
    assert h.ons_days(text) == [("2026-12-23", 36.49)]


def test_ember_mixes_ignore_totals():
    rows = [{"entity_code": "ZAF", "date": "2026-01-01", "series": s, "generation_twh": v}
            for s, v in (("Coal", 15), ("Solar", 2), ("Fossil", 15), ("Total generation", 17))]
    assert h.ember_mixes(rows) == {("ZAF", "2026-01"): {"coal": 15, "solar": 2}}


def test_table_round_trip(tmp_path):
    p = tmp_path / "t.csv"
    h.write_table(p, {"B": {"2026-01-02": 2.0}, "A": {"2026-01-01": 1.25}}, 2)
    assert p.read_text() == "date,A,B\n2026-01-01,1.25,\n2026-01-02,,2.00\n"
    assert h.merge_table(h.read_table(p), {"A": {"2026-01-02": 3}, "B": {}})["A"] == {"2026-01-01": 1.25, "2026-01-02": 3}


def test_failed_sources_keep_old_values(tmp_path, monkeypatch):
    class Down:
        def get(self, *a, **k):
            raise OSError("down")
    monkeypatch.setattr(h, "OUT", tmp_path)
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    monkeypatch.delenv("EMBER_API_KEY", raising=False)
    h.write_table(tmp_path / "prices.csv", {"GB": {"2026-01-01": 80.0}}, 1)
    assert h.main([], session=Down(), now=datetime(2026, 1, 2, tzinfo=timezone.utc)) == 0
    assert h.read_table(tmp_path / "prices.csv") == {"GB": {"2026-01-01": 80.0}}


def test_power_days_keeps_hourly_days_when_the_feed_turns_quarter_hourly():
    t0 = int(datetime(2025, 12, 31, tzinfo=h.CET).timestamp())
    times = [t0 + 3600 * i for i in range(24)] + [t0 + 86400 + 900 * i for i in range(96)]
    body = {"unix_seconds": times, "production_types": [{"name": "Nuclear", "data": [1] * len(times)}]}
    assert set(h.power_days(body)) == {"2025-12-31", "2026-01-01"}


def test_drop_incomplete_leaves_out_days_missing_a_main_fuel():
    days = {f"2026-01-0{i}": {"gas": 50.0, "wind": 50.0} for i in range(1, 8)}
    days["2026-01-03"] = {"gas": 0.0, "wind": 90.0}
    days["2026-01-04"] = {"gas": 10.0, "wind": 10.0}
    assert set(days) - set(h.drop_incomplete(days)) == {"2026-01-03", "2026-01-04"}


def test_drop_incomplete_national_needs_gas_and_nuclear():
    days = {f"2026-01-0{i}": {"gas": 30.0, "wind": 60.0, "nuclear": 8.0} for i in range(1, 8)}
    days["2026-01-03"] = {"gas": 1.0, "wind": 90.0, "nuclear": 8.0}
    days["2026-01-04"] = {"gas": 30.0, "wind": 60.0}
    assert len(h.drop_incomplete(days)) == 7
    assert set(days) - set(h.drop_incomplete(days, national=True)) == {"2026-01-03", "2026-01-04"}
