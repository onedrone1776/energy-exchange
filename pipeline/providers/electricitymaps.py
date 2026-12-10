"""Electricity Maps live carbon intensity: the optional paid upgrade.

Runs only when the secret ELECTRICITYMAPS_API_KEY is set. Its free tier is
for non-commercial use, so use a paid plan before any commercial launch.
When it runs, its live values take priority over the free sources.
"""
import requests

from ..config import ELECTRICITYMAPS_ZONE
from . import Update

URL = "https://api.electricitymap.org/v3/carbon-intensity/latest"


def run(api_key, session=None):
    session = session or requests.Session()
    updates, errors, cache = [], [], {}
    for zone, em_zone in ELECTRICITYMAPS_ZONE.items():
        try:
            if em_zone not in cache:
                r = session.get(URL, params={"zone": em_zone}, headers={"auth-token": api_key}, timeout=30)
                r.raise_for_status()
                cache[em_zone] = r.json()
            body = cache[em_zone]
            value = body.get("carbonIntensity")
            if value is None:
                continue
            updates.append(Update(zone, "carbon_g_kwh", round(float(value)), "Electricity Maps (live)",
                                  str(body.get("datetime", "")), "live"))
        except Exception as e:
            errors.append(f"{zone}: {type(e).__name__}: {e}"[:300])
    return updates, errors
