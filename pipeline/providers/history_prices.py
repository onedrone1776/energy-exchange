"""Wholesale prices worked out from the daily history the trends page shows
(data/history/prices.csv): no extra download.

Gives two things:
- the latest 30-day average for zones whose market is only read by the history
  job (California, Texas, Ontario, Great Britain and Brazil);
- the average over the period a zone's tariff covers, so the premium compares
  the two over the same months.
"""
from datetime import date, timedelta

from . import Update

DAYS = 30
# zone: (column of prices.csv, source text)
LATEST = {
    "US-CA": ("CAISO NP15", "CAISO day-ahead price, NP15 hub"),
    "US-TX": ("ERCOT North", "ERCOT day-ahead price, North hub"),
    "CA-ON": ("Ontario", "IESO day-ahead price"),
    "GB": ("GB", "Elexon market index price"),
    "BR": ("Brazil SE", "ONS marginal operating cost, Southeast"),
}
# Zones whose tariff is a trailing 12-month average (EIA), by hub.
TRAILING_YEAR = {
    "US-VA": ("PJM West", "ICE next-day peak, PJM West"),
    "US-IL": ("PJM West", "ICE next-day peak, PJM West"),
    "US-OH": ("PJM West", "ICE next-day peak, PJM West"),
    "US-OR": ("Mid-C", "ICE next-day peak, Mid-C"),
    "US-AZ": ("Palo Verde", "ICE next-day peak, Palo Verde"),
    "US-CA": LATEST["US-CA"],
    "US-TX": LATEST["US-TX"],
}


def _month_end(year, month):
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def span(period, trailing_year=False):
    """First and last day of '2025', '2026-Q2' or '2026-10' (or of the 12 months
    ending with that month), or None."""
    try:
        year, _, rest = period.partition("-")
        year = int(year)
        if not rest:
            return date(year, 1, 1), date(year, 12, 31)
        if rest[0] == "Q":
            last = int(rest[1:]) * 3
            return date(year, last - 2, 1), _month_end(year, last)
        month = int(rest)
        end = _month_end(year, month)
        if trailing_year:
            return date(year - (month < 12), month % 12 + 1, 1), end
        return date(year, month, 1), end
    except ValueError:
        return None


def average(days, first, last, gap=20):
    """Mean of {iso date: price} between two dates, or None when the series
    does not reach both ends of the period or has too few days in it."""
    inside = {d: v for d, v in days.items() if first.isoformat() <= d <= last.isoformat()}
    if len(inside) < (last - first).days * 0.25:   # some US hubs trade on few days
        return None
    if min(inside) > (first + timedelta(days=gap)).isoformat() or max(inside) < (last - timedelta(days=gap)).isoformat():
        return None
    return sum(inside.values()) / len(inside)


def run(prices, tariff_periods, now):
    """prices: {series: {date: US$/MWh}}. tariff_periods: {zone: as_of}."""
    updates, errors = [], []
    today = now.date()
    for zone, (series, name) in LATEST.items():
        days = {d: v for d, v in prices.get(series, {}).items()
                if (today - timedelta(days=DAYS)).isoformat() <= d <= today.isoformat()}
        if len(days) < DAYS / 2:
            errors.append(f"{zone}: under {DAYS // 2} days of {series} prices")
            continue
        updates.append(Update(zone, "wholesale_usd_mwh", round(sum(days.values()) / len(days), 1),
                              f"{name} ({DAYS} days)", max(days), "reported"))
    for zone, period in tariff_periods.items():
        trailing = zone in TRAILING_YEAR
        series, name = TRAILING_YEAR.get(zone) or LATEST.get(zone) or (None, None)
        dates = span(period, trailing) if series else None
        value = average(prices.get(series, {}), *dates) if dates else None
        if value is not None:
            what = f"12 months to {period}" if trailing else period
            updates.append(Update(zone, "wholesale_same_period_usd_mwh", round(value, 1),
                                  f"{name} ({what} average)", period, "reported"))
    return updates, errors
