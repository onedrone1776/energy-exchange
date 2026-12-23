"""Grid water intensity per zone for the portal: the average over the latest
12 months of the water history that the trends page shows (data/history/).

Site water use is a yearly figure, so a 12-month average is used rather than
the last few days, which would swing with the season."""
from datetime import date, timedelta

from .providers import Update

DAYS, MONTHS = 365, 12
# Source names as the other grid fields spell them.
NAMES = {"Hydro-Québec": "Hydro-Quebec", "Energy-Charts (Fraunhofer ISE)": "Energy-Charts"}


def average(values, every):
    """(mean, words for the period, last date) of {date: value}, over the 12
    months up to the last date, or None when there are no values."""
    if not values:
        return None
    last = max(values)
    if every == "day":
        first = (date.fromisoformat(last) - timedelta(days=DAYS - 1)).isoformat()
        full = DAYS * 0.9
    else:
        year, month = map(int, last.split("-"))
        first = f"{year - 1}-{month + 1:02d}" if month < 12 else f"{year}-01"
        full = MONTHS * 0.75       # Ember publishes some months late
    used = [v for d, v in values.items() if first <= d <= last]
    n = len(used)
    period = "12-month average" if n >= full else f"{n}-{every} average"
    return sum(used) / n, period, last


def run(zones, daily, monthly):
    """zones: {zone: (series, info, 'day' or 'month')}. daily, monthly:
    {series: {date: L/kWh}}. Returns (updates, errors)."""
    updates, errors = [], []
    for zone, (series, info, every) in zones.items():
        got = average((daily if every == "day" else monthly).get(series), every)
        if got:
            value, period, last = got
            updates.append(Update(zone, "grid_water_l_kwh", round(value, 2),
                                  f"{NAMES.get(info['source'], info['source'])} mix x Macknick 2012 ({period})", last, "estimated"))
    if not updates:
        errors.append("no water history found")
    return updates, errors
