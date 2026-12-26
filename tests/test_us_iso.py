import io
import zipfile
from datetime import date, datetime, timezone

import pandas as pd
import pytest

from pipeline import history as h
from pipeline.providers import us_interconnections, us_iso


def zipped(name, text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


def test_oasis_days_averages_the_total_price_only():
    rows = ["OPR_DT,OPR_HR,NODE,LMP_TYPE,MW"]
    rows += [f"2026-12-25,{i},{us_iso.NP15},{kind},{v}" for i in range(1, 25) for kind, v in (("LMP", 40 + i % 2), ("MCC", 5))]
    rows += [f"2026-12-26,{i},{us_iso.NP15},LMP,99" for i in range(1, 5)]
    assert us_iso.oasis_days(zipped("x.csv", "\n".join(rows))) == {"2026-12-25": 40.5}


def test_oasis_refusal_is_an_error():
    with pytest.raises(ValueError, match="No data"):
        us_iso.oasis_days(zipped("x.xml", "<m:ERROR><m:ERR_DESC>No data returned</m:ERR_DESC></m:ERROR>"))


def test_oasis_day_starts_at_pacific_midnight():
    assert us_iso._gmt(date(2026, 1, 5)) == "20260105T08:00-0000"
    assert us_iso._gmt(date(2026, 7, 5)) == "20260705T07:00-0000"


def test_outlook_mix_leaves_out_imports_and_batteries():
    text = "Time,Solar,Small hydro,Large Hydro,Batteries,Imports\n00:00,120,12,24,500,900\n00:05,-12,12,24,-500,900\n00:10,,,,,\n"
    mix, steps, last = us_iso.outlook_mix(text)
    assert mix == {"solar": 10, "hydro": 6} and steps == 2 and last == "00:05"


def test_ercot_dashboard_days():
    body = {"data": {"2026-12-25": {
        "2026-12-25 23:54:59-0600": {"Wind": {"gen": 1200}, "Power Storage": {"gen": 900}},
        "2026-12-25 23:59:59-0600": {"Coal and Lignite": {"gen": 600}, "Natural Gas": {"gen": 120}}}}}
    days, last = us_iso.dashboard_days(body)
    assert days["2026-12-25"][0] == {"wind": 100, "coal": 50, "gas": 10}
    assert last == "2026-12-26T05:59"


def test_ercot_report_days():
    f = pd.DataFrame({"Date": ["2026-01-01"] * 4, "Fuel": ["Gas", "Gas-CC", "WSL", "Nuclear"],
                      "Settlement Type": ["FINAL"] * 4, "Total": [10, 20, 5, 30]})
    assert us_iso.report_days({"Jan": f, "Notes": pd.DataFrame({"a": [1]})}) == {"2026-01-01": {"gas": 30, "nuclear": 30}}


def test_week_prefers_live_days_and_drops_old_ones():
    stored = {"2026-12-01": {"gas": 999}, "2026-12-24": {"gas": 10}, "2026-12-25": {"gas": 1}}
    assert us_iso.week(stored, {"2026-12-25": {"gas": 5}}, date(2026, 12, 26)) == ({"gas": 15}, 2)


def test_recent_mix_round_trip(tmp_path):
    p = tmp_path / "m.csv"
    us_iso.write_recent({"CAISO": {f"2026-12-{d:02d}": {"gas": 10.4} for d in range(1, 6)}}, p, keep=2)
    assert us_iso.read_recent(p) == {"CAISO": {"2026-12-04": {"gas": 10}, "2026-12-05": {"gas": 10}}}


def test_one_feed_down_does_not_stop_the_other(monkeypatch):
    monkeypatch.setattr(us_iso, "caiso_today", lambda *a: (_ for _ in ()).throw(OSError("down")))
    monkeypatch.setattr(us_iso, "ercot_dashboard", lambda s: ({"2026-12-26": ({"wind": 50, "gas": 50}, 100)}, "2026-12-26T19:35"))
    updates, errors = us_iso.run(None, datetime(2026, 12, 26, 20, tzinfo=timezone.utc), stored={})
    assert {(u.zone, u.field, u.value) for u in updates} == {("US-TX", "renewable_pct", 50.0), ("US-TX", "carbon_g_kwh", 250)}
    assert errors == ["US-CA: OSError: down"]


def test_eia_fills_only_days_the_operator_missed():
    table = {"CISO": {"2026-01-01": 1, "2026-01-03": 3, "2026-01-04": 4}, "CAISO": {"2026-01-02": 20, "2026-01-04": 40}, "ERCO": {"2026-01-01": 7}}
    h.fill_from_eia(table)
    assert table["CAISO"] == {"2026-01-02": 20, "2026-01-03": 3, "2026-01-04": 40}
    assert "ERCOT" not in table
    zones = h.mix_zones(table)
    assert zones["US-CA"][0] == "CAISO" and zones["US-TX"][0] == "ERCO"


def test_interconnection_demand_needs_every_region():
    rows = [{"period": f"2026-12-25T{i:02d}", "respondent": r, "value": "1000"} for i in range(24) for r in ("CAL", "NW", "SW", "TEX")]
    rows += [{"period": "2026-12-26T00", "respondent": "CAL", "value": "9000"}, {"period": "2026-12-26T00", "respondent": "TEX", "value": None}]
    got = {r["area"]: r for r in us_interconnections.demand(rows)}
    assert got["Western"] == {"area": "Western", "kind": "interconnection", "avg_gw_24h": 3.0, "peak_gw_7d": 3.0, "as_of": "2026-12-25T23"}
    assert set(got) == {"Western", "Texas"}
