from pipeline.providers import energy_charts


class FakeSession:
    """Answers each bidding zone with its own flat price."""

    def __init__(self, prices):
        self.prices, self.asked = prices, []

    def get(self, url, params=None, timeout=None):
        self.asked.append(params["bzn"])
        price = self.prices[params["bzn"]]

        class R:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"unix_seconds": [1, 2], "price": [price, price], "license_info": "CC BY 4.0"}
        return R()


def test_norway_uses_mean_of_all_price_zones():
    s = FakeSession({"NO1": 100.0, "NO2": 110.0, "NO3": 40.0, "NO4": 30.0, "NO5": 70.0})
    updates, errors = energy_charts.same_period_prices({"NO": "2026-S1"}, 1.0, session=s, sleep=lambda _: None)
    assert not errors and s.asked == ["NO1", "NO2", "NO3", "NO4", "NO5"]
    u = updates[0]
    assert u.value == 70.0 and "NO1-NO5 average" in u.source and u.as_of == "2026-S1"


def test_other_zones_still_use_one_price_zone():
    s = FakeSession({"DE-LU": 100.0})
    updates, _ = energy_charts.same_period_prices({"DE": "2026-S1"}, 1.1, session=s, sleep=lambda _: None)
    assert s.asked == ["DE-LU"] and updates[0].value == 110.0 and "DE-LU" in updates[0].source
