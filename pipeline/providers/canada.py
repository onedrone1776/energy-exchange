"""Provincial grid data for Ontario and Quebec (free, no key).

Ontario: IESO public report "Generator Output by Fuel Type Hourly", one XML
file per year, published at the end of each business day. Covers registered
generators of 20 MW or more. The last 7 days with data are used.
https://reports-public.ieso.ca/public/GenOutputbyFuelHourly/

Quebec: Hydro-Quebec open data, production by source for the last day or
two, hourly. Licence CC BY-NC 4.0: free for non-commercial use with credit,
so it must be reviewed before any commercial use of the site.
https://www.hydroquebec.com/documents-donnees/donnees-ouvertes/production-electricite-quebec.html
"""
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import requests

from ..mix import summarise
from . import Update

IESO_URL = "https://reports-public.ieso.ca/public/GenOutputbyFuelHourly/PUB_GenOutputbyFuelHourly_{year}.xml"
HQ_URL = "https://hydroquebec.com/data/documents-donnees/donnees-ouvertes/json/production.json"

IESO_FUEL = {"NUCLEAR": "nuclear", "GAS": "gas", "HYDRO": "hydro", "WIND": "wind",
             "SOLAR": "solar", "BIOFUEL": "biomass"}
HQ_FUEL = {"hydraulique": "hydro", "eolien": "wind", "solaire": "solar",
           "thermique": "gas", "autres": "other"}


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def ieso_daily(xml_text):
    """[(day, {hour: {category: MWh}})] for every day with data, oldest first."""
    root = ET.fromstring(xml_text)
    daily = []
    for d in root.iter():
        if _local(d.tag) != "DailyData":
            continue
        day = _child(d, "Day")
        if day is None or not (day.text or "").strip():
            continue
        hours = {}
        for h in d:
            if _local(h.tag) != "HourlyData":
                continue
            hour_el = _child(h, "Hour")
            hour = int(hour_el.text) if hour_el is not None and hour_el.text else 0
            for ft in h:
                if _local(ft.tag) != "FuelTotal":
                    continue
                fuel = _child(ft, "Fuel")
                out = next((o for o in ft.iter() if _local(o.tag) == "Output"), None)
                if fuel is None or out is None or not (out.text or "").strip():
                    continue
                cat = IESO_FUEL.get((fuel.text or "").strip().upper())
                if cat:
                    hours.setdefault(hour, {}).setdefault(cat, 0.0)
                    hours[hour][cat] += float(out.text)
        if hours:
            daily.append((day.text.strip(), hours))
    return sorted(daily, key=lambda d: d[0])


def ieso_mix(xml_text, days=7):
    """({category: MWh} over the last `days` days with data, 'YYYY-MM-DDTHH')."""
    daily = ieso_daily(xml_text)
    mix, latest = {}, None
    for day, hours in daily[-days:]:
        for hour, fuels in hours.items():
            for cat, v in fuels.items():
                mix[cat] = mix.get(cat, 0.0) + v
        latest = f"{day}T{max(hours) - 1:02d}"  # IESO hour 1 is 00:00 to 01:00
    return mix, latest


def hq_mix(body):
    """({category: MW summed over hours}, latest 'YYYY-MM-DDTHH:MM') from Hydro-Quebec JSON."""
    mix, latest = {}, None
    for row in body.get("details") or []:
        vals = row.get("valeurs") or {}
        if not vals or not (vals.get("total") or 0) > 0:
            continue  # hours not published yet come as total 0
        for key, cat in HQ_FUEL.items():
            v = vals.get(key)
            if v is not None and v > 0:
                mix[cat] = mix.get(cat, 0.0) + float(v)
        d = str(row.get("date", ""))[:16]
        if d and (latest is None or d > latest):
            latest = d
    return mix, latest


def run(session=None, now=None):
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    updates, errors = [], []

    def add(zone, mix, latest, source, window):
        summary = summarise(mix)
        if not summary:
            errors.append(f"{zone}: no generation data")
            return
        renewable, carbon = summary
        as_of = latest or now.strftime("%Y-%m-%dT%H")
        updates.append(Update(zone, "renewable_pct", renewable, f"{source} ({window})", as_of, "live"))
        updates.append(Update(zone, "carbon_g_kwh", carbon, f"{source} mix ({window})", as_of, "estimated"))

    try:
        mix, latest = {}, None
        for year in (now.year, now.year - 1):  # early January: last year's file
            r = session.get(IESO_URL.format(year=year), timeout=120)
            if r.status_code == 404:
                continue
            r.raise_for_status()
            mix, latest = ieso_mix(r.text)
            if mix:
                break
        add("CA-ON", mix, latest, "IESO", "7 days")
    except Exception as e:
        errors.append(f"CA-ON: {type(e).__name__}: {e}"[:300])
    try:
        r = session.get(HQ_URL, timeout=60)
        r.raise_for_status()
        mix, latest = hq_mix(r.json())
        add("CA-QC", mix, latest, "Hydro-Quebec", "48 hours")
    except Exception as e:
        errors.append(f"CA-QC: {type(e).__name__}: {e}"[:300])
    return updates, errors
