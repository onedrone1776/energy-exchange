"""Eurostat electricity prices for non-household consumers (dataset nrg_pc_205).

Free, no key. Half-yearly prices per kWh, excluding VAT and other
recoverable taxes, which is what a business pays net. The largest
consumption band (150 GWh a year or more, band IG) fits a data center;
where a country keeps that band confidential, the next band down
(70 to 150 GWh, band IF) is used. Converted to US dollars at the ECB rate.

Licence: Eurostat data may be reused with credit to the source.
"""
import requests

from ..config import EUROSTAT_GEO
from . import Update

URL = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/nrg_pc_205"
BANDS = [("MWH_GE150000", "150 GWh+ band"), ("MWH70000-149999", "70-150 GWh band")]


def decode(body):
    """Unpack a JSON-stat 2.0 answer into [({dimension: code}, value)]."""
    ids, sizes = body["id"], body["size"]
    labels = []
    for d in ids:
        index = body["dimension"][d]["category"]["index"]
        if isinstance(index, list):
            index = {code: i for i, code in enumerate(index)}
        labels.append({i: code for code, i in index.items()})
    out = []
    values = body.get("value") or {}
    items = values.items() if isinstance(values, dict) else enumerate(values)
    for flat, v in items:
        if v is None:
            continue
        flat, coords = int(flat), {}
        for d, size, lab in zip(reversed(ids), reversed(sizes), reversed(labels)):
            coords[d] = lab[flat % size]
            flat //= size
        out.append((coords, float(v)))
    return out


def latest_by_geo(cells):
    """{geo: (period, EUR/kWh, band label)} taking the largest band with a value,
    then its latest period."""
    out = {}
    for band, band_label in BANDS:
        for coords, v in cells:
            if coords.get("nrg_cons") != band:
                continue
            geo, period = coords.get("geo"), coords.get("time", "")
            if geo in out and out[geo][2] != band_label:
                continue  # a larger band already gave this country a price
            if geo not in out or period > out[geo][0]:
                out[geo] = (period, v, band_label)
    return out


def run(usd_per_eur, since, session=None):
    if not usd_per_eur:
        return [], ["ECB rate unavailable, prices skipped"]
    session = session or requests.Session()
    params = [("format", "JSON"), ("lang", "EN"), ("unit", "KWH"), ("tax", "X_VAT"),
              ("currency", "EUR"), ("sinceTimePeriod", since)]
    params += [("geo", g) for g in sorted(set(EUROSTAT_GEO.values()))]
    params += [("nrg_cons", b) for b, _ in BANDS]
    try:
        r = session.get(URL, params=params, timeout=60)
        r.raise_for_status()
        found = latest_by_geo(decode(r.json()))
    except Exception as e:
        return [], [f"prices: {type(e).__name__}: {e}"[:300]]
    updates, errors = [], []
    for zone, geo in EUROSTAT_GEO.items():
        if geo in found:
            period, eur_kwh, band = found[geo]
            updates.append(Update(zone, "tariff_usd_mwh", round(eur_kwh * 1000 * usd_per_eur, 1),
                                  f"Eurostat non-household price, {band}, excl. VAT", period, "reported"))
        else:
            errors.append(f"{zone}: no price for {geo}")
    return updates, errors
