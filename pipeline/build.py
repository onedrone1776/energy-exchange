"""Merge provider updates into data/zones.csv, keeping the source, date and
quality label of every refreshed value."""
import csv
import io
from datetime import datetime, timedelta, timezone

# wholesale_same_period_usd_mwh: the wholesale price over the period the
# reported tariff covers, so the premium compares like with like.
TRACKED = ["wholesale_usd_mwh", "wholesale_same_period_usd_mwh", "tariff_usd_mwh", "carbon_g_kwh", "renewable_pct", "grid_water_l_kwh",
           "solar_ppa_usd_mwh", "wind_ppa_usd_mwh", "firm_clean_usd_mwh"]
# Zones with no published tariff: network charges, taxes and supplier margin are
# taken as this share of the tariff. It is close to the median of the US and
# European zones that report both prices (0.29 in December 2026).
# deliveryShare in assets/js/metrics.js is the same number.
DELIVERY_SHARE = 0.30
# Source text of such a tariff, which is worked out afresh each run.
DERIVED_SHARE_PREFIX = "Wholesale price + typical delivery share"
META = ["source", "as_of", "label"]
# Values from hourly feeds that have not refreshed for this long are shown
# as stale instead of live. Monthly and yearly reported values are exempt.
STALE_AFTER = timedelta(hours=48)
AGEING_LABELS = {"live", "estimated"}
# A 12-month average moves slowly and some of its sources are monthly or yearly.
NEVER_STALE = {"grid_water_l_kwh", "solar_ppa_usd_mwh", "wind_ppa_usd_mwh", "firm_clean_usd_mwh"}
DIGITS = {"grid_water_l_kwh": 2}   # one decimal for the other fields


def columns(base_cols):
    cols = list(base_cols)
    for f in TRACKED:
        if f not in cols:  # a tracked field with no baseline column
            cols.append(f)
        for m in META:
            c = f"{f}_{m}"
            if c not in cols:
                cols.append(c)
    return cols


def read_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


def parse_as_of(text):
    """'2026-12-10', '2026-12-10T21' or '2026-12-10T21:30' as a UTC time, or None."""
    text = (text or "").strip()
    for fmt, n in (("%Y-%m-%dT%H:%M", 16), ("%Y-%m-%dT%H", 13), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(text[:n], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def merge(zone_rows, current_rows, updates, now=None):
    """zone_rows: the zone list. current_rows: last published zones (may be
    empty). updates: list of Update in priority order, later wins.

    A value stays blank until a source has given one, and then keeps its last
    good value until a newer one arrives."""
    now = now or datetime.now(timezone.utc)
    current = {r["zone"]: r for r in current_rows}
    out = []
    for base in zone_rows:
        row = dict(base)
        prev = current.get(base["zone"], {})
        for f in TRACKED:
            keep = (prev.get(f) and prev.get(f"{f}_label") not in (None, "", "sample")
                    and not str(prev.get(f"{f}_source", "")).startswith("Wholesale price +"))
            row[f] = prev[f] if keep else ""
            for m in META:
                row[f"{f}_{m}"] = prev.get(f"{f}_{m}", "") if keep else ""
        out.append(row)
    by_zone = {r["zone"]: r for r in out}
    applied = 0
    for u in updates:
        row = by_zone.get(u.zone)
        if row is None or u.field not in TRACKED:
            continue
        row[u.field] = _fmt(u.value, DIGITS.get(u.field, 1))
        row[f"{u.field}_source"] = u.source
        row[f"{u.field}_as_of"] = u.as_of
        row[f"{u.field}_label"] = u.label
        applied += 1
    for row in out:
        mark_stale(row, now)
        derive_tariff(row)
    return out, applied


def mark_stale(row, now):
    """Relabel hourly-feed values that stopped refreshing as stale."""
    for f in TRACKED:
        if f not in NEVER_STALE and row.get(f"{f}_label") in AGEING_LABELS:
            when = parse_as_of(row.get(f"{f}_as_of"))
            if when and now - when > STALE_AFTER:
                row[f"{f}_label"] = "stale"


def derive_tariff(row):
    """Where no source publishes a tariff, work it out from the wholesale price
    plus a typical share for network charges, taxes and supplier margin."""
    if row["tariff_usd_mwh"] or not row["wholesale_usd_mwh"]:
        return
    row["tariff_usd_mwh"] = _fmt(round(float(row["wholesale_usd_mwh"]) / (1 - DELIVERY_SHARE), 1))
    row["tariff_usd_mwh_source"] = f"{DERIVED_SHARE_PREFIX} of {DELIVERY_SHARE:.0%}"
    row["tariff_usd_mwh_as_of"] = row["wholesale_usd_mwh_as_of"]
    row["tariff_usd_mwh_label"] = "estimated"


def _fmt(v, digits=1):
    v = float(v)
    return str(int(v)) if v.is_integer() else str(round(v, digits))


def to_csv(rows, base_cols):
    cols = columns(base_cols)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return buf.getvalue()
