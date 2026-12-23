"""US wholesale prices: next-day on-peak prices at the main trading hubs,
from ICE, republished free by EIA (no key), updated about every two weeks.
https://www.eia.gov/electricity/wholesale/

These are peak-hour prices (weekday daytime), so they run above an
all-hours average. The site labels them as peak prices. The zone keeps its
sample price where no hub fits (the Southeast has no traded hub).
"""
import io
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from ..config import ICE_HUB
from . import Update

URL = "https://www.eia.gov/electricity/wholesale/xls/ice_electric-{year}.xlsx"
ARCHIVE_URL = "https://www.eia.gov/electricity/wholesale/xls/archive/ice_electric-{year}final.xlsx"
DAYS = 30


def _col(frame, *words):
    for c in frame.columns:
        name = str(c).lower()
        if all(w in name for w in words):
            return c
    raise KeyError(f"no column with {words} in {list(frame.columns)}")


def hub_key(name):
    """Map an ICE price hub name to one of the ICE_HUB values, or None."""
    n = str(name).lower().replace("-", " ").replace("_", " ")
    if "pjm" in n and "west" in n or "pjm wh" in n:
        return "PJM West"
    if "mid c" in n:
        return "Mid-C"
    if "palo verde" in n:
        return "Palo Verde"
    if "np15" in n or "np 15" in n:
        return "NP-15"
    if "sp15" in n or "sp 15" in n:
        return "SP-15"
    if "ercot" in n and "north" in n:
        return "ERCOT North"
    if "indiana" in n:
        return "Indiana Hub"
    if "mass" in n or "nepool" in n:
        return "Mass Hub"
    return None


def averages(frame, now, days=DAYS):
    """{hub: (latest trade date 'YYYY-MM-DD', average weighted price $/MWh)}
    over the `days` days before the latest trade date of each hub."""
    hub_c, date_c = _col(frame, "hub"), _col(frame, "trade", "date")
    price_c = _col(frame, "avg", "price")
    f = pd.DataFrame({
        "hub": frame[hub_c].map(hub_key),
        "date": pd.to_datetime(frame[date_c], errors="coerce"),
        "price": pd.to_numeric(frame[price_c], errors="coerce"),
    }).dropna()
    out = {}
    for hub, g in f.groupby("hub"):
        latest = g["date"].max()
        recent = g[g["date"] > latest - timedelta(days=days)]
        if len(recent):
            out[hub] = (latest.strftime("%Y-%m-%d"), float(recent["price"].mean()))
    return out


def _read(session, url):
    r = session.get(url, timeout=120)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return pd.read_excel(io.BytesIO(r.content))


def run(session=None, now=None):
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    frames = []
    try:
        cur = _read(session, URL.format(year=now.year))
        if cur is not None:
            frames.append(cur)
        if now.month == 1 or cur is None:
            prev = _read(session, ARCHIVE_URL.format(year=now.year - 1))
            if prev is None:
                prev = _read(session, URL.format(year=now.year - 1))
            if prev is not None:
                frames.append(prev)
        if not frames:
            return [], ["no ICE price file found"]
        frame = pd.concat(frames, ignore_index=True)
        print("EIA/ICE hub names in file: " + "; ".join(sorted(map(str, frame[_col(frame, "hub")].dropna().unique()))))
        found = averages(frame, now)
    except Exception as e:
        return [], [f"ICE prices: {type(e).__name__}: {e}"[:300]]
    print("EIA/ICE hubs: " + ", ".join(f"{h} {p:.1f} to {d}" for h, (d, p) in sorted(found.items())))
    updates, errors = [], []
    for zone, hub in ICE_HUB.items():
        if hub in found:
            day, price = found[hub]
            if (now.date() - datetime.strptime(day, "%Y-%m-%d").date()).days > 45:
                errors.append(f"{zone}: latest {hub} price is from {day}, kept previous value")
                continue
            updates.append(Update(zone, "wholesale_usd_mwh", round(price, 1),
                                  f"ICE next-day peak, {hub} ({DAYS} days, via EIA)", day, "reported"))
        else:
            errors.append(f"{zone}: no {hub} prices in the file")
    return updates, errors
