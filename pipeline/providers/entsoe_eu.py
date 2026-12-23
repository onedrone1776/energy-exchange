"""ENTSO-E Transparency Platform for European bidding zones.

Free token: register at https://transparency.entsoe.eu and request API access
by email (secret ENTSOE_API_KEY). Gives the 30-day average day-ahead price
(converted to US dollars) and the 7-day generation mix.
"""
from collections import defaultdict

import pandas as pd

from ..config import ENTSOE_AREA
from ..mix import entsoe_category, summarise
from . import Update


def mix_from_frame(df):
    """Sum a generation DataFrame (MW per interval) into {category: MWh-ish}."""
    if isinstance(df.columns, pd.MultiIndex):
        keep = [c for c in df.columns if c[-1] == "Actual Aggregated"]
        df = df[keep]
        df.columns = [c[0] for c in keep]
    mix = defaultdict(float)
    for col in df.columns:
        cat = entsoe_category(str(col))
        if cat:
            mix[cat] += float(pd.to_numeric(df[col], errors="coerce").fillna(0).clip(lower=0).sum())
    return dict(mix)


def run(api_key, usd_per_eur, client=None, now=None):
    if client is None:
        from entsoe import EntsoePandasClient
        client = EntsoePandasClient(api_key=api_key)
    now = now or pd.Timestamp.now(tz="UTC")
    end = now.floor("h")
    updates, errors = [], []
    for zone, area in ENTSOE_AREA.items():
        try:
            prices = client.query_day_ahead_prices(area, start=end - pd.Timedelta(days=30), end=end)
            if isinstance(prices, pd.DataFrame):
                prices = prices.iloc[:, 0]
            if len(prices):
                avg = float(prices.mean()) * usd_per_eur
                updates.append(Update(zone, "wholesale_usd_mwh", round(avg, 1), "ENTSO-E day-ahead (30 days)",
                                      str(prices.index.max().date()), "live"))
        except Exception as e:
            errors.append(f"{zone} prices: {type(e).__name__}: {e}"[:300])
        try:
            gen = client.query_generation(area, start=end - pd.Timedelta(days=7), end=end)
            summary = summarise(mix_from_frame(gen))
            if summary:
                renewable, carbon = summary
                as_of = str(gen.index.max())
                updates.append(Update(zone, "renewable_pct", renewable, "ENTSO-E (7 days)", as_of, "live"))
                updates.append(Update(zone, "carbon_g_kwh", carbon, "ENTSO-E mix (7 days)", as_of, "estimated"))
        except Exception as e:
            errors.append(f"{zone} generation: {type(e).__name__}: {e}"[:300])
    return updates, errors


# Countries whose tariff is a national average but which have several price
# zones: the same-period price is the plain mean of all of them, so it covers
# the same area as the tariff. ENTSO-E publishes every zone under one licence.
NATIONAL_AREAS = {
    "NO": ["NO_1", "NO_2", "NO_3", "NO_4", "NO_5"],
    "SE": ["SE_1", "SE_2", "SE_3", "SE_4"],
}
NATIONAL_LABEL = "national average"


def half_year(period):
    """'2026-S1' -> (start, end) as UTC Timestamps, or None."""
    try:
        year, half = period.split("-S")
        year, half = int(year), int(half)
    except (ValueError, AttributeError):
        return None
    if half not in (1, 2):
        return None
    start = pd.Timestamp(year=year, month=1 if half == 1 else 7, day=1, tz="UTC")
    end = pd.Timestamp(year=year if half == 1 else year + 1, month=7 if half == 1 else 1, day=1, tz="UTC")
    return start, end


def same_period_prices(api_key, tariff_periods, usd_per_eur, client=None):
    """Average day-ahead price over each zone's tariff period (Eurostat half-year).

    Runs after Energy-Charts' version, so it wins where both have a value, and
    covers the zones whose prices Energy-Charts may not publish."""
    if not usd_per_eur:
        return [], ["ECB rate unavailable, same-period prices skipped"]
    if client is None:
        from entsoe import EntsoePandasClient
        client = EntsoePandasClient(api_key=api_key)
    updates, errors = [], []
    for zone, period in sorted(tariff_periods.items()):
        bounds = half_year(period)
        if zone not in ENTSOE_AREA or not bounds:
            continue
        areas = NATIONAL_AREAS.get(zone, [ENTSOE_AREA[zone]])
        try:
            means = []
            for area in areas:
                prices = client.query_day_ahead_prices(area, start=bounds[0], end=bounds[1])
                if isinstance(prices, pd.DataFrame):
                    prices = prices.iloc[:, 0]
                prices = pd.to_numeric(prices, errors="coerce").dropna()
                if len(prices):
                    print(f"ENTSO-E {area} {period}: mean {prices.mean():.1f} EUR/MWh")
                    means.append(float(prices.mean()))
            if len(means) == len(areas):
                where = f"{NATIONAL_LABEL} of {len(areas)} price zones" if len(areas) > 1 else areas[0]
                updates.append(Update(zone, "wholesale_same_period_usd_mwh",
                                      round(sum(means) / len(means) * usd_per_eur, 1),
                                      f"ENTSO-E day-ahead, {where} ({period} average)", period, "reported"))
            else:
                errors.append(f"{zone} {period}: prices for {len(means)} of {len(areas)} zones, skipped")
        except Exception as e:
            errors.append(f"{zone} {period} price: {type(e).__name__}: {e}"[:300])
    return updates, errors
