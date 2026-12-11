"""Ember monthly electricity data for countries outside the live grid feeds.

Free key: https://api.ember-energy.org/signup (secret EMBER_API_KEY).
Gives the latest monthly carbon intensity and renewable share per country.
Ember's licence is CC-BY-4.0: the site credits Ember wherever it shows these.
"""
import requests

from ..config import EMBER_COUNTRY
from . import Update

BASE = "https://api.ember-energy.org/v1"


def _get(session, api_key, path, params):
    r = session.get(f"{BASE}/{path}", params={**params, "api_key": api_key},  # key in the query; run.py redacts it from errors
                    headers={"X-API-Key": api_key}, timeout=60)
    r.raise_for_status()
    body = r.json()
    return body.get("data", body) if isinstance(body, dict) else body


def _num(row, *names):
    for n in names:
        if n in row and row[n] is not None:
            try:
                return float(row[n])
            except (TypeError, ValueError):
                pass
    return None


def latest_by_country(rows, value_of):
    """{entity_code: (date, value)} keeping the newest date with a value."""
    out = {}
    for row in rows:
        code = row.get("entity_code")
        date = str(row.get("date", ""))
        val = value_of(row)
        if code and val is not None and (code not in out or date > out[code][0]):
            out[code] = (date, val)
    return out


def carbon_value(row):
    return _num(row, "emissions_intensity_gco2_per_kwh", "carbon_intensity_gco2_per_kwh")


def renewable_value(row):
    series = str(row.get("series", "")).lower()
    if series in ("renewables", "renewable"):
        return _num(row, "share_of_generation_pct", "share_pct")
    return None


def run(api_key, start_date, session=None):
    session = session or requests.Session()
    codes = ",".join(sorted(set(EMBER_COUNTRY.values())))
    params = {"entity_code": codes, "start_date": start_date}
    updates, errors = [], []
    by_code = {}
    try:
        rows = _get(session, api_key, "carbon-intensity/monthly", params)
        by_code["carbon_g_kwh"] = latest_by_country(rows, carbon_value)
    except Exception as e:
        errors.append(f"carbon intensity: {type(e).__name__}: {e}"[:300])
    try:
        rows = _get(session, api_key, "electricity-generation/monthly", params)
        by_code["renewable_pct"] = latest_by_country(rows, renewable_value)
    except Exception as e:
        errors.append(f"generation: {type(e).__name__}: {e}"[:300])
    for zone, code in EMBER_COUNTRY.items():
        for field, found in by_code.items():
            if code in found:
                date, value = found[code]
                updates.append(Update(zone, field, round(value, 1 if field == "renewable_pct" else 0),
                                      "Ember (monthly)", date, "reported"))
    return updates, errors
