"""EIA-930 hourly generation by fuel type for US balancing authorities.

Free key: https://www.eia.gov/opendata/register.php (secret EIA_API_KEY).
Gives renewable share and an estimated carbon intensity over the last 7 days.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import requests

from ..config import EIA_RESPONDENT
from ..mix import EIA_FUEL, summarise
from . import Update

URL = "https://api.eia.gov/v2/electricity/rto/fuel-type-data/data/"


def fetch_respondent(api_key, respondent, start, session):
    params = {
        "api_key": api_key,
        "frequency": "hourly",
        "data[0]": "value",
        "facets[respondent][]": respondent,
        "start": start,
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 5000,
    }
    r = session.get(URL, params=params, timeout=60)
    r.raise_for_status()
    return r.json()["response"]["data"]


def mix_from_rows(rows):
    mix, latest = defaultdict(float), None
    for row in rows:
        fuel = EIA_FUEL.get(row.get("fueltype"), "other")
        try:
            value = float(row.get("value"))
        except (TypeError, ValueError):
            continue
        mix[fuel] += value
        p = row.get("period")
        if p and (latest is None or p > latest):
            latest = p
    return dict(mix), latest


def run(api_key, session=None, now=None):
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    start = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H")
    updates, errors, cache = [], [], {}
    for zone, respondent in EIA_RESPONDENT.items():
        try:
            if respondent not in cache:
                cache[respondent] = mix_from_rows(fetch_respondent(api_key, respondent, start, session))
            mix, latest = cache[respondent]
            summary = summarise(mix)
            if not summary:
                errors.append(f"{zone}: no generation rows")
                continue
            renewable, carbon = summary
            as_of = latest or now.isoformat()
            updates.append(Update(zone, "renewable_pct", renewable, "EIA-930 (7 days)", as_of, "live"))
            updates.append(Update(zone, "carbon_g_kwh", carbon, "EIA-930 mix (7 days)", as_of, "estimated"))
        except Exception as e:  # keep going for the other zones
            errors.append(f"{zone}: {type(e).__name__}: {e}"[:300])
    return updates, errors
