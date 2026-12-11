"""EIA average retail electricity price for industrial customers, by state.

Free key (the same EIA_API_KEY as EIA-930). Monthly data, published with a
lag of two to three months. The tariff is the average of the latest 12
months with a price, which smooths out seasonal swings.

The industrial sector average is used as the proxy for a large data center's
tariff: it covers customers taking power at high voltage. Some states report
data centers in the commercial sector instead, so this is an approximation.
"""
from collections import defaultdict

import requests

from ..config import EIA_STATE
from . import Update

URL = "https://api.eia.gov/v2/electricity/retail-sales/data/"
MONTHS = 12


def fetch(api_key, states, start, session):
    params = {
        "api_key": api_key,
        "frequency": "monthly",
        "data[0]": "price",
        "facets[sectorid][]": "IND",
        "facets[stateid][]": sorted(set(states)),
        "start": start,
        "sort[0][column]": "period",
        "sort[0][direction]": "desc",
        "length": 5000,
    }
    r = session.get(URL, params=params, timeout=60)
    r.raise_for_status()
    return r.json()["response"]["data"]


def average_by_state(rows, months=MONTHS):
    """{state: (latest period, average US$/MWh over the latest `months` months)}."""
    by_state = defaultdict(dict)
    for row in rows:
        try:
            cents = float(row.get("price"))
        except (TypeError, ValueError):
            continue
        state, period = row.get("stateid"), str(row.get("period", ""))
        if state and period:
            by_state[state][period] = cents
    out = {}
    for state, prices in by_state.items():
        latest = sorted(prices, reverse=True)[:months]
        if latest:
            out[state] = (latest[0], sum(prices[p] for p in latest) / len(latest) * 10)  # cents/kWh -> $/MWh
    return out


def run(api_key, start, session=None):
    session = session or requests.Session()
    try:
        found = average_by_state(fetch(api_key, EIA_STATE.values(), start, session))
    except Exception as e:
        return [], [f"retail prices: {type(e).__name__}: {e}"[:300]]
    updates, errors = [], []
    for zone, state in EIA_STATE.items():
        if state in found:
            period, price = found[state]
            updates.append(Update(zone, "tariff_usd_mwh", round(price, 1),
                                  f"EIA industrial retail price, {state} ({MONTHS}-month average)", period, "reported"))
        else:
            errors.append(f"{zone}: no industrial price for {state}")
    return updates, errors
