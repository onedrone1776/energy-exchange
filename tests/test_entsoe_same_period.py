import pandas as pd

from pipeline.providers import entsoe_eu


class FakeClient:
    def __init__(self, prices):
        self.prices, self.asked = prices, []

    def query_day_ahead_prices(self, area, start, end):
        self.asked.append((area, start, end))
        idx = pd.date_range(start, periods=2, freq="h")
        return pd.Series([self.prices[area]] * 2, index=idx)


def test_half_year():
    s, e = entsoe_eu.half_year("2026-S1")
    assert str(s.date()) == "2026-01-01" and str(e.date()) == "2026-07-01"
    s, e = entsoe_eu.half_year("2025-S2")
    assert str(s.date()) == "2025-07-01" and str(e.date()) == "2026-01-01"
    assert entsoe_eu.half_year("2026") is None


def test_norway_is_a_national_average_and_others_one_zone():
    c = FakeClient({"NO_1": 100.0, "NO_2": 110.0, "NO_3": 40.0, "NO_4": 30.0, "NO_5": 70.0, "DE_LU": 90.0})
    updates, errors = entsoe_eu.same_period_prices("k", {"NO": "2026-S1", "DE": "2026-S1", "GB": "2026-S1"}, 1.0, client=c)
    assert not errors
    got = {u.zone: u for u in updates}
    assert got["NO"].value == 70.0 and "national average of 5 price zones" in got["NO"].source
    assert got["DE"].value == 90.0 and "DE_LU" in got["DE"].source
    assert "GB" not in got  # not an ENTSO-E zone here
    assert [a for a, _, _ in c.asked].count("NO_3") == 1


def test_missing_zone_skips_the_country():
    class Partial(FakeClient):
        def query_day_ahead_prices(self, area, start, end):
            if area == "NO_4":
                raise RuntimeError("no data")
            return super().query_day_ahead_prices(area, start, end)
    c = Partial({"NO_1": 1.0, "NO_2": 1.0, "NO_3": 1.0, "NO_5": 1.0})
    updates, errors = entsoe_eu.same_period_prices("k", {"NO": "2026-S1"}, 1.0, client=c)
    assert not updates and errors
