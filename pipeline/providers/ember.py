"""Ember monthly electricity data for countries outside the live grid feeds.

Free key: https://api.ember-energy.org/signup (secret EMBER_API_KEY).
Gives the latest monthly carbon intensity and renewable share per country.
Countries with no monthly value in the window (Ember covers fewer countries
monthly) fall back to Ember's latest yearly value.
Ember's licence is CC-BY-4.0: the site credits Ember wherever it shows these.
"""
import requests

from ..config import EMBER_COUNTRY
from . import Update

BASE = "https://api.ember-energy.org/v1"
FIELDS = ("carbon_g_kwh", "renewable_pct")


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


def fetch_latest(session, api_key, period, params):
    """{field: {entity_code: (date, value)}} for 'monthly' or 'yearly' data, and errors."""
    by_field, errors = {}, []
    try:
        rows = _get(session, api_key, f"carbon-intensity/{period}", params)
        by_field["carbon_g_kwh"] = latest_by_country(rows, carbon_value)
    except Exception as e:
        errors.append(f"{period} carbon intensity: {type(e).__name__}: {e}"[:300])
    try:
        rows = _get(session, api_key, f"electricity-generation/{period}", params)
        by_field["renewable_pct"] = latest_by_country(rows, renewable_value)
    except Exception as e:
        errors.append(f"{period} generation: {type(e).__name__}: {e}"[:300])
    return by_field, errors


def run(api_key, start_date, start_year=None, session=None):
    session = session or requests.Session()
    codes = sorted(set(EMBER_COUNTRY.values()))
    monthly, errors = fetch_latest(session, api_key, "monthly", {"entity_code": ",".join(codes), "start_date": start_date})
    yearly = {}
    missing = [c for c in codes if any(c not in monthly.get(f, {}) for f in FIELDS)]
    if missing and start_year:
        yearly, more = fetch_latest(session, api_key, "yearly", {"entity_code": ",".join(missing), "start_date": start_year})
        errors += more
    updates = []
    for zone, code in EMBER_COUNTRY.items():
        for field in FIELDS:
            for found, source in ((monthly.get(field, {}), "Ember (monthly)"), (yearly.get(field, {}), "Ember (yearly)")):
                if code in found:
                    date, value = found[code]
                    updates.append(Update(zone, field, round(value, 1 if field == "renewable_pct" else 0),
                                          source, date, "reported"))
                    break
    return updates, errors
