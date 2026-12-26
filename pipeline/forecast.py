"""Forecast the next 7 days of price and carbon for trends.html.

    python -m pipeline.forecast          # write data/history/outlook.json
    python -m pipeline.forecast --test   # re-run the accuracy test on past data

Uses Chronos, Amazon's open forecasting model (Apache 2.0), on the daily history
that pipeline.history keeps. It sees past values only: no weather, no demand.

The test forecasts every week since TEST_FROM as if it were live, and writes
data/baseline/outlook_test.json. Two things on the live page come from it:
- a series is shown only if the model beat every simple method on it;
- the range is stretched or tightened until it held 80% of the real values.
Run the test again after changing the model, and commit the result.
"""
import json
import statistics
import sys
from datetime import date, datetime, timedelta, timezone

from .history import OUT, ROOT, read_table

MODEL = "amazon/chronos-3-small"
REVISION = "970fce788f2d59b637d65c748afc6e6ee580a14c"   # the exact version tested
TEST = ROOT / "data" / "baseline" / "outlook_test.json"
OUTLOOK = OUT / "outlook.json"
METRICS = {"price": ("prices", 1), "carbon": ("carbon", 0)}   # table, decimals
CONTEXT = 512         # days of history the model reads
MIN_DAYS = 365        # first to last day; shorter histories have not seen every season
MIN_FILLED = 0.6      # share of those days that must have a value
MAX_AGE_DAYS = 4      # no outlook from data older than this
RANGE = 0.8           # share of days the shown range should hold
TEST_FROM = date(2026, 1, 1)
SIMPLE = ("latest day", "same day last week", "average of last week", "median of last 30 days")
NAN = float("nan")


def is_weekday_series(days):
    """True for markets priced on weekdays only (the US hubs from ICE)."""
    return sum(date.fromisoformat(d).weekday() < 5 for d in days) > 0.97 * len(days)


def next_days(last, count, weekdays):
    out, d = [], date.fromisoformat(last)
    while len(out) < count:
        d += timedelta(days=1)
        if not weekdays or d.weekday() < 5:
            out.append(d.isoformat())
    return out


def fill(days, weekdays):
    """(dates, values) with every day in between, NaN where a value is missing."""
    first, last = min(days), max(days)
    dates = [first]
    while dates[-1] < last:
        dates += next_days(dates[-1], 1, weekdays)
    return dates, [days.get(d, NAN) for d in dates]


def enough(dates, values):
    span = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days + 1
    return span >= MIN_DAYS and sum(v == v for v in values) >= MIN_FILLED * len(values)


def simple_forecasts(values, steps):
    """What someone could guess without a model, by method."""
    known = [v for v in values if v == v]
    week = values[-steps:]
    mean = statistics.fmean([v for v in week if v == v] or known[-1:])
    return {
        "latest day": [known[-1]] * steps,
        "same day last week": [v if v == v else mean for v in week],
        "average of last week": [mean] * steps,
        "median of last 30 days": [statistics.median(known[-(30 if steps == 7 else 21):])] * steps,
    }


def widening(rows, share=RANGE):
    """How far to stretch the model's range so it holds `share` of the real values."""
    need = []
    for r in rows:
        half = (r["mid"] - r["low"]) if r["real"] < r["mid"] else (r["high"] - r["mid"])
        gap = abs(r["real"] - r["mid"])
        need.append(gap / half if half > 0 else (0.0 if gap == 0 else float("inf")))
    need.sort()
    return need[min(len(need) - 1, int(share * len(need)))]


def inside(rows, k):
    return sum(r["mid"] - k * (r["mid"] - r["low"]) <= r["real"] <= r["mid"] + k * (r["high"] - r["mid"]) for r in rows) / len(rows)


def load_model(name=MODEL, revision=REVISION):
    """A function (list of histories, steps) -> [[(low, mid, high), ...], ...]."""
    import torch
    from chronos import BaseChronosPipeline

    pipe = BaseChronosPipeline.from_pretrained(name, device_map="cpu", **({"revision": revision} if revision else {}))

    def predict(histories, steps):
        out = []
        # cross_learning is on by default in Chronos-3 and lets the series in a batch
        # inform each other. The test batches many past weeks of one market, so it would
        # see the answers in the later ones.
        for i in range(0, len(histories), 32):
            batch = [torch.tensor(h[-CONTEXT:], dtype=torch.float32) for h in histories[i:i + 32]]
            q, _ = pipe.predict_quantiles(batch, prediction_length=steps, quantile_levels=[0.1, 0.5, 0.9],
                                          cross_learning=False)
            out += [[tuple(step) for step in t.reshape(steps, 3).tolist()] for t in q]
        return out
    return predict


def run_test(tables, predict, model=MODEL):
    """Forecast each past week from the days before it and compare with what happened."""
    doc = {"model": model, "from": TEST_FROM.isoformat(), "simple_methods": list(SIMPLE)}
    for metric, (table, digits) in METRICS.items():
        rows = []
        for sid, days in sorted(tables[table].items()):
            weekdays = is_weekday_series(days)
            steps = 5 if weekdays else 7
            dates, values = fill(days, weekdays)
            starts = [i for i in range(len(dates)) if dates[i] >= TEST_FROM.isoformat()][::steps]
            # The same rule as live: a forecast starts the day after a real value.
            starts = [i for i in starts if i + steps <= len(dates) and i and values[i - 1] == values[i - 1]
                      and enough(dates[:i], values[:i])]
            if len(starts) < 20:
                continue
            forecasts = predict([values[:i] for i in starts], steps)
            alone = predict([values[:starts[0]]], steps)[0]
            if any(abs(a - b) > 0.01 * (1 + abs(a)) for x, y in zip(alone, forecasts[0]) for a, b in zip(x, y)):
                raise RuntimeError("a forecast changes with the others in its batch, so the test could see the future")
            for i, got in zip(starts, forecasts):
                guess = simple_forecasts(values[:i], steps)
                for n, (low, mid, high) in enumerate(got):
                    real = values[i + n]
                    if real == real:
                        rows.append({"series": sid, "date": dates[i + n], "real": real, "low": low, "mid": mid, "high": high,
                                     **{m: guess[m][n] for m in SIMPLE}})
        if not rows:
            continue
        doc["to"] = max(doc.get("to", ""), max(r["date"] for r in rows))
        series = {}
        for sid in sorted({r["series"] for r in rows}):
            mine = [r for r in rows if r["series"] == sid]
            miss = {m: statistics.fmean(abs(r[m] - r["real"]) for r in mine) for m in ("mid", *SIMPLE)}
            best = min(SIMPLE, key=miss.get)
            series[sid] = {"days": len(mine), "model_miss": round(miss["mid"], digits + 1), "best_simple": best,
                           "best_simple_miss": round(miss[best], digits + 1), "shown": miss["mid"] < miss[best]}
        k = widening(rows)
        # Tune on the earlier half and check on the later one, so the figure is a fair one.
        middle = sorted(r["date"] for r in rows)[len(rows) // 2]
        early, late = [r for r in rows if r["date"] < middle], [r for r in rows if r["date"] >= middle]
        doc[metric] = {
            "days": len(rows),
            "miss": {"model": round(statistics.fmean(abs(r["mid"] - r["real"]) for r in rows), digits + 1),
                     **{m: round(statistics.fmean(abs(r[m] - r["real"]) for r in rows), digits + 1) for m in SIMPLE}},
            # Each series counts the same, against the simple method that did best on it.
            "miss_vs_best_simple_pct": round((statistics.fmean(s["model_miss"] / s["best_simple_miss"] for s in series.values()) - 1) * 100, 1),
            "range_widening": round(k, 3), "range_held_unwidened": round(inside(rows, 1), 3),
            "range_held_on_later_half": round(inside(late, widening(early)), 3) if early else None,
            "series": series,
        }
    return doc


def build_outlook(tables, test, predict, today):
    out = {}
    for metric, (table, digits) in METRICS.items():
        result = test.get(metric)
        out[metric] = {}
        if not result:
            continue
        ready = []
        for sid, days in sorted(tables[table].items()):
            if not result["series"].get(sid, {}).get("shown"):
                continue
            if (today - date.fromisoformat(max(days))).days > MAX_AGE_DAYS:
                continue
            weekdays = is_weekday_series(days)
            dates, values = fill(days, weekdays)
            if enough(dates, values):
                ready.append((sid, max(days), weekdays, values))
        k = result["range_widening"]
        for weekdays, steps in ((True, 5), (False, 7)):
            group = [r for r in ready if r[2] == weekdays]
            if not group:
                continue
            for (sid, last, _, _), got in zip(group, predict([r[3] for r in group], steps)):
                rows = []
                for day, (low, mid, high) in zip(next_days(last, steps, weekdays), got):
                    bottom = mid - k * (mid - low)
                    if metric == "carbon":   # cannot go below zero; prices can
                        bottom, mid = max(0, bottom), max(0, mid)
                    rows.append({"date": day, "low": round(bottom, digits), "mid": round(mid, digits), "high": round(mid + k * (high - mid), digits)})
                out[metric][sid] = {"after": last, "days": rows}
    return out


def main(argv=None, predict=None, now=None):
    argv = sys.argv[1:] if argv is None else argv
    now = now or datetime.now(timezone.utc)
    tables = {t: read_table(OUT / f"{t}.csv") for t, _ in METRICS.values()}
    if "--test" in argv:
        doc = run_test(tables, predict or load_model())
        TEST.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        for m in METRICS:
            print(m, {k: v for k, v in doc[m].items() if k != "series"})
            print("  not shown:", [s for s, v in doc[m]["series"].items() if not v["shown"]])
        return 0
    test = json.loads(TEST.read_text())
    if test["model"] != MODEL:
        raise SystemExit(f"{TEST.name} is for {test['model']}, not {MODEL}: run --test first")
    out = build_outlook(tables, test, predict or load_model(), now.date())
    doc = {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "model": MODEL, "range": RANGE,
           "range_held_in_test": {m: test[m]["range_held_on_later_half"] for m in METRICS if m in test}, **out}
    OUTLOOK.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print("Outlook: " + ", ".join(f"{m} {len(out[m])} series" for m in METRICS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
