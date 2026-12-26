"""Electricity demand on the three US interconnections and at the grid
operators the portal covers, from EIA-930.

EIA-930 reports every balancing authority and adds them up into 13 regions.
Those regions line up with the interconnections: Texas is its own, California,
the Northwest and the Southwest make up the Western one, and the other nine
the Eastern one. The three add up to EIA's US total.

Writes data/us_demand.csv, which the portal's US grid table shows. When the
feed is down the file keeps its last values, with their date.
"""
import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from ..config import EIA_RESPONDENT

URL = "https://api.eia.gov/v2/electricity/rto/region-data/data/"
PATH = Path(__file__).resolve().parent.parent.parent / "data" / "us_demand.csv"
INTERCONNECTIONS = {
    "Eastern": ["CAR", "CENT", "FLA", "MIDA", "MIDW", "NE", "NY", "SE", "TEN"],
    "Western": ["CAL", "NW", "SW"],
    "Texas": ["TEX"],
}
COLUMNS = ["area", "kind", "avg_gw_24h", "peak_gw_7d", "as_of"]


def fetch(api_key, now, session):
    wanted = {r for regions in INTERCONNECTIONS.values() for r in regions} | set(EIA_RESPONDENT.values())
    r = session.get(URL, timeout=90, params={
        "api_key": api_key, "frequency": "hourly", "data[0]": "value", "facets[type][]": "D",
        "facets[respondent][]": sorted(wanted), "start": (now - timedelta(days=7)).strftime("%Y-%m-%dT%H"),
        "sort[0][column]": "period", "sort[0][direction]": "desc", "length": 5000})
    r.raise_for_status()
    return r.json()["response"]["data"]


def demand(rows):
    """One row per interconnection and operator. Only hours for which every
    region of an interconnection has reported count towards it."""
    hours = defaultdict(dict)
    for row in rows:
        try:
            hours[row["period"]][row["respondent"]] = float(row["value"])
        except (TypeError, ValueError):
            continue
    areas = [(name, "interconnection", regions) for name, regions in INTERCONNECTIONS.items()]
    areas += [(code, "operator", [code]) for code in sorted(set(EIA_RESPONDENT.values()))]
    out = []
    for name, kind, parts in areas:
        sums = {h: sum(v[p] for p in parts) for h, v in hours.items() if all(p in v for p in parts)}
        if len(sums) < 24:
            continue
        latest = sorted(sums)[-24:]
        out.append({"area": name, "kind": kind, "avg_gw_24h": round(sum(sums[h] for h in latest) / 24000, 1),
                    "peak_gw_7d": round(max(sums.values()) / 1000, 1), "as_of": latest[-1]})
    return out


def run(api_key, session=None, now=None, path=PATH):
    """Writes the file. Returns ([], errors): these are not zone values."""
    rows = demand(fetch(api_key, now or datetime.now(timezone.utc), session or requests.Session()))
    old = {}
    if path.exists():
        with open(path, newline="") as f:
            old = {r["area"]: r for r in csv.DictReader(f)}
    fresh = {r["area"]: r for r in rows}
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows({**old, **fresh}.values())
    path.write_text(buf.getvalue())
    missing = [a for a in [*INTERCONNECTIONS, *sorted(set(EIA_RESPONDENT.values()))] if a not in fresh]
    return [], [f"no recent demand for {a}, kept the last value" for a in missing]
