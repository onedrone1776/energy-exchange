"""Offline tests for the portal's water figures."""
from datetime import date, datetime, timedelta, timezone

from pipeline import build, run, water
from pipeline.providers import Update


def test_daily_average_uses_the_latest_year_only():
    last = date(2026, 12, 21)
    days = {(last - timedelta(days=i)).isoformat(): 1.0 for i in range(365)}
    days["2025-06-01"] = 100.0  # older than 12 months
    assert water.average(days, "day") == (1.0, "12-month average", "2026-12-21")


def test_monthly_average_window_and_short_history():
    months = {"2025-11": 100.0, "2025-12": 1.0, "2026-11": 3.0}
    assert water.average(months, "month") == (2.0, "2-month average", "2026-11")
    december = {"2025-12": 100.0, "2026-01": 1.0, "2026-12": 3.0}
    assert water.average(december, "month")[0] == 2.0
    assert water.average({}, "day") is None


def test_run_skips_zones_without_history():
    zones = {"DE": ("DE", {"source": "Energy-Charts"}, "day"), "AE": ("AE", {"source": "Ember"}, "month")}
    updates, errors = water.run(zones, {"DE": {"2026-12-21": 0.92}}, {})
    assert not errors
    assert [(u.zone, u.field, u.value, u.label) for u in updates] == [("DE", "grid_water_l_kwh", 0.92, "estimated")]
    assert water.run(zones, {}, {})[1]


def test_water_keeps_two_decimals_and_is_not_marked_stale():
    rows, _ = build.merge([{"zone": "NO", "grid_water_l_kwh": "0.5"}], [],
                          [Update("NO", "grid_water_l_kwh", 0.01, "x", "2026-10", "estimated")],
                          now=datetime(2026, 12, 23, tzinfo=timezone.utc))
    assert rows[0]["grid_water_l_kwh"] == "0.01"
    assert rows[0]["grid_water_l_kwh_label"] == "estimated"


def test_every_site_cooling_figure_has_a_source():
    sites = build.read_rows((run.ROOT / "data" / "sites.csv").read_text())
    for s in sites:
        assert bool(s["wue_l_kwh"]) == bool(s["wue_basis"]) == s["wue_source"].startswith("https://"), s["site_id"]
        if s["wue_l_kwh"]:
            assert 0 <= float(s["wue_l_kwh"]) < 3
