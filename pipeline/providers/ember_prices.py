"""Ember's monthly European wholesale electricity prices (free, no key).

One small CSV covers every country, so this suits countries that would
otherwise need slow ENTSO-E queries on every run. Gives the average day-ahead
price of the latest complete month, and the average over the half-year a
Eurostat tariff covers. Licence: CC BY 4.0, credited to Ember on the site.
"""
import csv
import io

import requests

from ..config import EMBER_PRICE_COUNTRY
from . import Update

URL = "https://files.ember-energy.org/public-downloads/price/outputs/european_wholesale_electricity_price_data_monthly.csv"


def fetch(session=None):
    r = (session or requests.Session()).get(URL, timeout=60)
    r.raise_for_status()
    return parse(r.text)


def parse(text):
    """{ISO3 code: {'2026-11': EUR/MWh}}"""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    names = reader.fieldnames or []
    code = next((n for n in names if "iso" in n.lower()), None)
    price = next((n for n in names if "price" in n.lower() and "EUR" in n.upper()), None)
    if not code or not price or "Date" not in names:
        raise ValueError(f"unexpected columns {names}")
    out = {}
    for row in reader:
        try:
            out.setdefault(row[code], {})[row["Date"][:7]] = float(row[price])
        except (TypeError, ValueError):
            continue
    return out


def half_year_months(period):
    """'2026-S1' -> ['2026-01', ..., '2026-06'], or []."""
    year, _, half = (period or "").partition("-S")
    if half not in ("1", "2"):
        return []
    first = 1 if half == "1" else 7
    return [f"{year}-{m:02d}" for m in range(first, first + 6)]


def run(usd_per_eur, tariff_periods, now, prices=None):
    """tariff_periods: {zone: '2026-S1'} of the tariffs fetched from Eurostat."""
    if not usd_per_eur:
        return [], ["ECB rate unavailable, prices skipped"]
    prices = fetch() if prices is None else prices
    this_month = now.strftime("%Y-%m")
    updates, errors = [], []
    for zone, code in EMBER_PRICE_COUNTRY.items():
        months = {m: p for m, p in prices.get(code, {}).items() if m < this_month}  # this month is not complete
        if not months:
            errors.append(f"{zone}: no prices for {code}")
            continue
        last = max(months)
        updates.append(Update(zone, "wholesale_usd_mwh", round(months[last] * usd_per_eur, 1),
                              "Ember day-ahead price (monthly average)", last, "reported"))
        period = tariff_periods.get(zone)
        half = [months[m] for m in half_year_months(period) if m in months]
        if len(half) == 6:
            updates.append(Update(zone, "wholesale_same_period_usd_mwh", round(sum(half) / 6 * usd_per_eur, 1),
                                  f"Ember day-ahead price ({period} average)", period, "reported"))
    return updates, errors
