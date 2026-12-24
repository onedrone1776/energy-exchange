"""The refresh must finish inside its time limit: finished half-years are
fetched once, and the slow steps stop at a time budget instead of the job
being cancelled with nothing saved."""
import pandas as pd

from pipeline.providers import energy_charts, entsoe_eu
from pipeline.run import same_period_done


class Client:
    def __init__(self):
        self.calls = []

    def query_day_ahead_prices(self, area, start, end):
        self.calls.append(area)
        return pd.Series([50.0, 70.0])


def test_done_when_period_matches():
    row = {"zone": "DE", "wholesale_same_period_usd_mwh": "105.4",
           "wholesale_same_period_usd_mwh_as_of": "2026-S1",
           "wholesale_same_period_usd_mwh_source": "Energy-Charts day-ahead DE-LU (2026-S1 average)"}
    assert same_period_done(row, "2026-S1")
    assert not same_period_done(row, "2026-S2")
    assert not same_period_done(None, "2026-S1")
    assert not same_period_done({**row, "wholesale_same_period_usd_mwh": ""}, "2026-S1")


def test_national_zone_needs_national_average():
    row = {"zone": "NO", "wholesale_same_period_usd_mwh": "106.8",
           "wholesale_same_period_usd_mwh_as_of": "2026-S1",
           "wholesale_same_period_usd_mwh_source": "Energy-Charts day-ahead NO2 (2026-S1 average)"}
    assert not same_period_done(row, "2026-S1")
    row["wholesale_same_period_usd_mwh_source"] = "ENTSO-E day-ahead, national average of 5 price zones (2026-S1 average)"
    assert same_period_done(row, "2026-S1")


def test_entsoe_same_period_stops_at_deadline():
    client = Client()
    times = iter([0, 100])  # first zone inside the budget, second past it
    got, errors = entsoe_eu.same_period_prices("k", {"DE": "2026-S1", "FR": "2026-S1"}, 1.0,
                                               client=client, deadline=50, clock=lambda: next(times))
    assert [u.zone for u in got] == ["DE"]
    assert client.calls == ["DE_LU"]
    assert "FR left for the next run" in errors[0]


def test_energy_charts_same_period_stops_at_deadline():
    got, errors = energy_charts.same_period_prices({"DE": "2026-S1"}, 1.0, session=object(),
                                                   deadline=0, clock=lambda: 1)
    assert got == [] and "DE left for the next run" in errors[0]


def test_entsoe_live_stops_at_deadline():
    got, errors = entsoe_eu.run("k", 1.0, client=Client(), deadline=0, clock=lambda: 1)
    assert got == [] and "time budget reached" in errors[0]
