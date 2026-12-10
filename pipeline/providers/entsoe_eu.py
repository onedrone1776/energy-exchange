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
