"""Merge provider updates into data/zones.csv, keeping the source, date and
quality label of every refreshed value."""
import csv
import io

TRACKED = ["wholesale_usd_mwh", "carbon_g_kwh", "renewable_pct"]
META = ["source", "as_of", "label"]


def columns(base_cols):
    cols = list(base_cols)
    for f in TRACKED:
        for m in META:
            c = f"{f}_{m}"
            if c not in cols:
                cols.append(c)
    return cols


def read_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def merge(baseline_rows, current_rows, updates):
    """baseline_rows: sample zones. current_rows: last published zones (may be
    empty). updates: list of Update in priority order, later wins."""
    current = {r["zone"]: r for r in current_rows}
    out = []
    for base in baseline_rows:
        row = dict(base)
        prev = current.get(base["zone"], {})
        for f in TRACKED:
            if prev.get(f"{f}_label") and prev.get(f"{f}_label") != "sample":
                # keep the last good refreshed value until a newer one arrives
                row[f] = prev[f]
                for m in META:
                    row[f"{f}_{m}"] = prev.get(f"{f}_{m}", "")
            else:
                row[f"{f}_source"] = "Sample"
                row[f"{f}_as_of"] = ""
                row[f"{f}_label"] = "sample"
        out.append(row)
    by_zone = {r["zone"]: r for r in out}
    applied = 0
    for u in updates:
        row = by_zone.get(u.zone)
        if row is None or u.field not in TRACKED:
            continue
        row[u.field] = _fmt(u.value)
        row[f"{u.field}_source"] = u.source
        row[f"{u.field}_as_of"] = u.as_of
        row[f"{u.field}_label"] = u.label
        applied += 1
    return out, applied


def _fmt(v):
    v = float(v)
    return str(int(v)) if v.is_integer() else str(round(v, 1))


def to_csv(rows, base_cols):
    cols = columns(base_cols)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return buf.getvalue()
