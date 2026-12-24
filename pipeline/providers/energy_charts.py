"""Energy-Charts API by Fraunhofer ISE for European zones (free, no key).

https://api.energy-charts.info
Gives the 30-day average day-ahead price (in US dollars, at the ECB rate) and
the 7-day public generation mix, from which the renewable share and an
estimated carbon intensity are worked out.

Licence: CC BY 4.0, credited to energy-charts.info on the site. Day-ahead
prices carry their own licence per bidding zone: a price is used only when
its licence is CC BY, because some zones are for private and internal use only.

The API allows about 2 requests a minute, so calls are spaced out and a 429
answer is retried after its Retry-After time.
"""
import time
from datetime import datetime, timedelta, timezone

import requests

from ..config import ENERGY_CHARTS
from ..mix import entsoe_category, summarise
from . import Update

BASE = "https://api.energy-charts.info"
SPACING = 31  # seconds between calls, to stay under 2 a minute
SKIP_WORDS = ("load", "share", "trading", "consumption", "import", "export")


def _get(session, path, params, sleep):
    for attempt in range(3):
        r = session.get(f"{BASE}/{path}", params=params, timeout=60)
        if r.status_code == 429 and attempt < 2:
            sleep(int(r.headers.get("Retry-After", "60")) + 1)
            continue
        r.raise_for_status()
        sleep(SPACING)
        return r.json()


def price_open_licence(body):
    lic = str(body.get("license_info") or body.get("license") or "")
    return "CC BY" in lic.upper().replace("-", " ") and "PRIVATE" not in lic.upper()


def average_price(body):
    """(average EUR/MWh, last unix second) or None."""
    vals = [(t, p) for t, p in zip(body.get("unix_seconds") or [], body.get("price") or []) if p is not None]
    if not vals:
        return None
    return sum(p for _, p in vals) / len(vals), max(t for t, _ in vals)


def mix_from_power(body):
    """Sum public_power production types (MW per interval) into {category: total}."""
    mix, latest = {}, None
    times = body.get("unix_seconds") or []
    for pt in body.get("production_types") or []:
        name = str(pt.get("name", ""))
        if any(w in name.lower() for w in SKIP_WORDS):
            continue
        cat = entsoe_category(name)
        if not cat:
            continue
        data = pt.get("data") or []
        total = sum(v for v in data if v is not None and v > 0)
        mix[cat] = mix.get(cat, 0.0) + total
        for t, v in zip(times, data):
            if v is not None and (latest is None or t > latest):
                latest = t
    return mix, latest


def _iso(unix):
    return datetime.fromtimestamp(unix, timezone.utc).strftime("%Y-%m-%dT%H:%M")


def run(usd_per_eur, session=None, now=None, sleep=time.sleep):
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    end = now.strftime("%Y-%m-%dT%H:00Z")
    updates, errors = [], []
    for zone, (country, bzn) in ENERGY_CHARTS.items():
        if bzn and usd_per_eur:
            try:
                body = _get(session, "price", {"bzn": bzn, "start": (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:00Z"), "end": end}, sleep)
                avg = average_price(body)
                ts = [t for t, v in zip(body.get("unix_seconds") or [], body.get("price") or []) if v is not None]
                pv = [v for v in body.get("price") or [] if v is not None]
                if ts:  # printed to the job log only, to check the price range
                    print(f"Energy-Charts {bzn}: {len(pv)} prices {_iso(min(ts))} to {_iso(max(ts))}, "
                          f"min {min(pv):.1f} max {max(pv):.1f} mean {sum(pv) / len(pv):.1f} {body.get('unit', '')}")
                unit = str(body.get("unit", "EUR / MWh"))
                if "EUR" not in unit.upper() or "MWH" not in unit.upper():
                    errors.append(f"{zone} price: unexpected unit {unit!r}, kept sample"[:300])
                elif not price_open_licence(body):
                    errors.append(f"{zone} price: licence does not allow public use, kept sample")
                elif avg:
                    updates.append(Update(zone, "wholesale_usd_mwh", round(avg[0] * usd_per_eur, 1),
                                          f"Energy-Charts day-ahead {bzn} (30 days)", _iso(avg[1])[:10], "live"))
            except Exception as e:
                errors.append(f"{zone} price: {type(e).__name__}: {e}"[:300])
        try:
            body = _get(session, "public_power", {"country": country, "start": (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:00Z"), "end": end}, sleep)
            mix, latest = mix_from_power(body)
            summary = summarise(mix)
            if summary:
                renewable, carbon = summary
                as_of = _iso(latest) if latest else now.strftime("%Y-%m-%dT%H:%M")
                updates.append(Update(zone, "renewable_pct", renewable, "Energy-Charts (7 days)", as_of, "live"))
                updates.append(Update(zone, "carbon_g_kwh", carbon, "Energy-Charts mix (7 days)", as_of, "estimated"))
            else:
                errors.append(f"{zone}: no generation data")
        except Exception as e:
            errors.append(f"{zone} generation: {type(e).__name__}: {e}"[:300])
    return updates, errors


def half_year_bounds(period):
    """'2026-S1' -> ('2026-01-01T00:00Z', '2026-07-01T00:00Z'), or None."""
    try:
        year, half = period.split("-S")
        year, half = int(year), int(half)
    except (ValueError, AttributeError):
        return None
    if half == 1:
        return f"{year}-01-01T00:00Z", f"{year}-07-01T00:00Z"
    if half == 2:
        return f"{year}-07-01T00:00Z", f"{year + 1}-01-01T00:00Z"
    return None


# Zones whose tariff is a national average but whose country has several
# price zones: the same-period price is the plain mean of all of them, so it
# matches the tariff's geography. Norway's industry sits mostly in the
# cheaper northern zones, so its southern NO2 price alone made the premium
# negative. A plain mean is used because Energy-Charts gives no zone weights.
NATIONAL_AVERAGE_BZN = {"NO": ["NO1", "NO2", "NO3", "NO4", "NO5"]}


def same_period_prices(tariff_periods, usd_per_eur, session=None, sleep=time.sleep, deadline=None, clock=time.monotonic):
    """Average day-ahead price over each zone's tariff period.

    tariff_periods: {zone: '2026-S1'}. Returns Updates for
    wholesale_same_period_usd_mwh, used to work out the premium."""
    session = session or requests.Session()
    updates, errors = [], []
    if not usd_per_eur:
        return updates, ["ECB rate unavailable, same-period prices skipped"]
    for zone, period in sorted(tariff_periods.items()):
        if deadline is not None and clock() > deadline:
            left = [z for z in sorted(tariff_periods) if z >= zone]
            errors.append(f"time budget reached, {', '.join(left)} left for the next run")
            break
        bzn = (ENERGY_CHARTS.get(zone) or (None, None))[1]
        bounds = half_year_bounds(period)
        if not bzn or not bounds:
            continue
        areas = NATIONAL_AVERAGE_BZN.get(zone, [bzn])
        try:
            means = []
            for area in areas:
                body = _get(session, "price", {"bzn": area, "start": bounds[0], "end": bounds[1]}, sleep)
                if not price_open_licence(body):
                    continue  # same licence rule as the 30-day price
                avg = average_price(body)
                if avg:
                    print(f"Energy-Charts {area} {period}: mean {avg[0]:.1f} EUR/MWh")
                    means.append(avg[0])
            if len(means) == len(areas):
                label = bzn if len(areas) == 1 else f"{areas[0]}-{areas[-1]} average"
                updates.append(Update(zone, "wholesale_same_period_usd_mwh", round(sum(means) / len(means) * usd_per_eur, 1),
                                      f"Energy-Charts day-ahead {label} ({period} average)", period, "reported"))
            elif means:
                errors.append(f"{zone} {period} price: only {len(means)} of {len(areas)} price zones usable, skipped")
        except Exception as e:
            errors.append(f"{zone} {period} price: {type(e).__name__}: {e}"[:300])
    return updates, errors
