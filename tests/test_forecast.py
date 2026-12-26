"""Offline tests for the 7-day outlook. The model itself is replaced by a stand-in."""
import json
from datetime import date, timedelta

import pytest

from pipeline import forecast as f


def daily(n, last, value=lambda i: 50.0, weekdays=False):
    out, d = {}, date.fromisoformat(last)
    while len(out) < n:
        if not weekdays or d.weekday() < 5:
            out[d.isoformat()] = value(len(out))
        d -= timedelta(days=1)
    return dict(sorted(out.items()))


def flat(histories, steps):
    """Last known value, 10 either side."""
    return [[(v - 10, v, v + 10)] * steps for v in ([x for x in h if x == x][-1] for h in histories)]


def result(*shown, k=1.5):
    return {"range_widening": k, "series": {s: {"shown": True} for s in shown}}


def test_weekday_markets_skip_the_weekend():
    days = daily(400, "2026-12-25", weekdays=True)   # a Friday
    assert f.is_weekday_series(days) and not f.is_weekday_series(daily(400, "2026-12-25"))
    assert f.next_days("2026-12-25", 2, True) == ["2026-12-28", "2026-12-29"]
    assert f.next_days("2026-12-25", 2, False) == ["2026-12-26", "2026-12-27"]


def test_missing_days_become_gaps_not_shifted_values():
    dates, values = f.fill({"2026-12-01": 1.0, "2026-12-03": 3.0}, False)
    assert dates == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert values[0] == 1.0 and values[1] != values[1] and values[2] == 3.0


def test_widening_makes_the_range_hold_the_share_asked_for():
    rows = [{"real": 50 + i, "low": 40, "mid": 50, "high": 60} for i in range(-50, 50)]
    k = f.widening(rows)
    assert f.inside(rows, 1) < 0.3
    assert f.inside(rows, k) == pytest.approx(0.8, abs=0.02)


def test_outlook_leaves_out_old_short_and_failed_series():
    last = "2026-12-25"
    tables = {"prices": {"GOOD": daily(400, last), "OLD": daily(400, "2026-12-10"), "SHORT": daily(100, last),
                         "HOLES": {d: v for i, (d, v) in enumerate(daily(800, last).items()) if i % 2 or d == last}, "LOST": daily(400, last)},
              "carbon": {"NO": daily(400, last, lambda i: 5.0)}}
    test = {"price": result("GOOD", "OLD", "SHORT", "HOLES"), "carbon": result("NO")}
    test["price"]["series"]["LOST"] = {"shown": False}
    out = f.build_outlook(tables, test, flat, date(2026, 12, 26))
    assert list(out["price"]) == ["GOOD"]
    got = out["price"]["GOOD"]
    assert got["after"] == last and [d["date"] for d in got["days"]][::6] == ["2026-12-26", "2027-01-01"]
    assert got["days"][0] == {"date": "2026-12-26", "low": 35.0, "mid": 50.0, "high": 65.0}   # widened 1.5 times
    assert out["carbon"]["NO"]["days"][0]["low"] == 0   # carbon never goes below zero


def test_accuracy_test_never_shows_the_model_the_week_it_forecasts():
    seen = []

    def spy(histories, steps):
        seen.extend(histories)
        return flat(histories, steps)
    n = 800   # a full year before the test starts
    tables = {"prices": {"UP": daily(n, "2026-12-25", lambda i: float(n - i))}, "carbon": {}}
    doc = f.run_test(tables, spy)
    first = (f.TEST_FROM - date.fromisoformat(min(tables["prices"]["UP"]))).days
    assert len(seen[0]) == first and seen[0][-1] == first   # stops the day before
    s = doc["price"]["series"]["UP"]
    assert s["model_miss"] == s["best_simple_miss"] == 4.0 and not s["shown"]   # a tie is not a win


def test_accuracy_test_stops_if_weeks_leak_into_each_other():
    def leaky(histories, steps):   # like a model that shares information across its batch
        v = max(histories, key=len)[-1]
        return [[(v, v, v)] * steps for _ in histories]
    tables = {"prices": {"UP": daily(800, "2026-12-25", lambda i: float(800 - i))}, "carbon": {}}
    with pytest.raises(RuntimeError):
        f.run_test(tables, leaky)


def test_live_run_refuses_a_test_made_with_another_model(tmp_path, monkeypatch):
    p = tmp_path / "t.json"
    p.write_text(json.dumps({"model": "other"}))
    monkeypatch.setattr(f, "TEST", p)
    with pytest.raises(SystemExit):
        f.main([], predict=flat)


def test_committed_test_matches_the_model_in_use():
    assert json.loads(f.TEST.read_text())["model"] == f.MODEL


def test_a_weekday_market_with_a_year_of_history_is_tested():
    tables = {"prices": {"HUB": daily(500, "2026-12-25", lambda i: float(500 - i), weekdays=True)}, "carbon": {}}
    assert "HUB" in f.run_test(tables, flat)["price"]["series"]
