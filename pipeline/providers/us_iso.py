"""California ISO and ERCOT data, read from the grid operators themselves.

CAISO: day-ahead prices from OASIS (all 24 hours, NP15 trading hub) and the
5-minute generation mix behind its Today's Outlook page. Free, no key.
https://oasis.caiso.com and https://www.caiso.com/todays-outlook/supply

ERCOT: the 5-minute generation mix behind its Fuel Mix dashboard (today and
yesterday) and the settled mix in its yearly Fuel Mix Report. Free, no key.
https://www.ercot.com/gridmktinfo/dashboards/fuelmix and
https://www.ercot.com/gridinfo/generation (prices are in pipeline/history.py)

Both mixes leave out batteries (energy moved in time, not generated) and
CAISO's leaves out imports, as EIA-930 does, so all US zones compare fairly.
"""
import csv
import io
import re
import time
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from ..mix import summarise
from . import Update

PACIFIC, CENTRAL = ZoneInfo("America/Los_Angeles"), ZoneInfo("America/Chicago")
RECENT_MIX = Path(__file__).resolve().parent.parent.parent / "data" / "history" / "recent_mix.csv"
MIX_DAYS = 7

# ---------------------------------------------------------------- CAISO

OASIS_URL = "https://oasis.caiso.com/oasisapi/SingleZip"
NP15 = "TH_NP15_GEN-APND"     # trading hub for northern California, where Santa Clara is
OASIS_SPAN = 30               # OASIS answers at most 31 days per request
OASIS_WAIT = 6                # and refuses requests less than about 5 seconds apart
OUTLOOK = "https://www.caiso.com/outlook/{day}/fuelsource.csv"

CAISO_FUEL = {
    "solar": "solar", "wind": "wind", "geothermal": "geothermal", "biomass": "biomass",
    "biogas": "biomass", "small hydro": "hydro", "large hydro": "hydro", "coal": "coal",
    "nuclear": "nuclear", "natural gas": "gas", "other": "other",
    "batteries": None, "imports": None,
}


def caiso_prices(session, start, end, sleep=time.sleep):
    """({day: average of the day's 24 hourly prices, US$/MWh}, errors), up to
    the day after `end`, whose prices come out the afternoon before."""
    out, errors, first, last = {}, [], start, end + timedelta(days=1)
    while first <= last:
        stop = min(last, first + timedelta(days=OASIS_SPAN - 1))
        try:
            r = session.get(OASIS_URL, timeout=120, params={
                "resultformat": 6, "queryname": "PRC_LMP", "version": 12, "market_run_id": "DAM", "node": NP15,
                "startdatetime": _gmt(first), "enddatetime": _gmt(stop + timedelta(days=1))})
            r.raise_for_status()
            out.update(oasis_days(r.content))
        except Exception as e:
            errors.append(f"CAISO {first}: {type(e).__name__}: {e}"[:300])
        first = stop + timedelta(days=1)
        if first <= last:
            sleep(OASIS_WAIT)
    return out, errors


def _gmt(day):
    """Midnight Pacific time on a day, as OASIS wants it."""
    utc = datetime(day.year, day.month, day.day, tzinfo=PACIFIC).astimezone(ZoneInfo("UTC"))
    return utc.strftime("%Y%m%dT%H:%M-0000")


def oasis_days(content):
    """{day: mean price} from an OASIS zip. A refusal is an XML file inside the zip."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = z.namelist()[0]
        text = z.read(name).decode("utf-8", "replace")
    if not name.lower().endswith(".csv"):
        found = re.search(r"<(?:\w+:)?ERR_DESC>(.*?)<", text)
        raise ValueError(found.group(1) if found else f"OASIS sent {name}, not a CSV file")
    hours = defaultdict(dict)
    for row in csv.DictReader(io.StringIO(text)):
        if row["LMP_TYPE"] == "LMP" and row["NODE"] == NP15:
            hours[row["OPR_DT"][:10]][row["OPR_HR"]] = float(row["MW"])   # the price column is called MW
    return {d: sum(h.values()) / len(h) for d, h in hours.items() if len(h) >= 23}


def outlook_mix(text):
    """({category: MWh}, number of 5-minute steps, last time 'HH:MM') from a
    fuelsource.csv file, whose columns are average MW per 5 minutes."""
    mix, steps, last = defaultdict(float), 0, None
    for row in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        values = {str(k).strip().lower(): v for k, v in row.items() if k}
        clock = (values.pop("time", "") or "").strip()
        got = False
        for name, v in values.items():
            try:
                mw = float(v)
            except (TypeError, ValueError):
                continue
            got = True
            fuel = CAISO_FUEL.get(name, "other")
            if fuel:
                mix[fuel] += max(mw, 0) / 12
        if got:
            steps, last = steps + 1, clock
    return dict(mix), steps, last


def caiso_mix(session, start, end):
    """({day: {category: MWh}}, errors) for whole days from start to end."""
    out, errors = {}, []
    day = start
    while day <= end:
        try:
            r = session.get(OUTLOOK.format(day=f"history/{day:%Y%m%d}"), timeout=60)
            r.raise_for_status()
            mix, steps, _ = outlook_mix(r.text)
            if steps >= 240:             # at least 20 hours
                out[day.isoformat()] = mix
        except Exception as e:
            errors.append(f"CAISO {day}: {type(e).__name__}: {e}"[:300])
            if len(errors) >= 10 and not out:
                break                    # the site is down: do not ask for every day
        day += timedelta(days=1)
    return out, errors


def caiso_today(session, now):
    """({day: mix so far}, 'YYYY-MM-DDTHH:MM' in UTC) from the live file."""
    r = session.get(OUTLOOK.format(day="current"), timeout=60)
    r.raise_for_status()
    mix, steps, clock = outlook_mix(r.text)
    if not steps:
        raise ValueError("the live file is empty")
    hour, minute = map(int, clock.split(":")[:2])
    local = now.astimezone(PACIFIC)
    when = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if when > local + timedelta(minutes=10):      # just after midnight the file still shows yesterday
        when -= timedelta(days=1)
    return {when.date().isoformat(): mix}, _utc(when)


def _utc(when):
    return when.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M")


# ---------------------------------------------------------------- ERCOT

ERCOT_DASHBOARD = "https://www.ercot.com/api/1/services/read/dashboards/fuel-mix.json"
ERCOT_GENERATION = "https://www.ercot.com/gridinfo/generation"


def ercot_fuel(name):
    """Mix category of a fuel name in either ERCOT source; None for storage."""
    n = re.sub(r"[^a-z]", "", str(name).lower())
    if "storage" in n or n in ("wsl", "battery"):
        return None
    if "coal" in n or "lignite" in n:
        return "coal"
    for word, fuel in (("gas", "gas"), ("nuclear", "nuclear"), ("solar", "solar"), ("wind", "wind"),
                       ("hydro", "hydro"), ("biomass", "biomass")):
        if word in n:
            return fuel
    return "other"


def dashboard_days(body):
    """({day: (mix in MWh, steps)}, last time in UTC) from the dashboard file.
    Its values are MW every 5 minutes."""
    days, last = {}, None
    for steps in (body.get("data") or {}).values():
        for stamp, fuels in steps.items():
            when = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", stamp.replace(" ", "T", 1)))
            local = when.astimezone(CENTRAL)
            mix, slots = days.setdefault(local.date().isoformat(), (defaultdict(float), set()))
            slots.add(round(when.timestamp() / 300))
            for name, v in fuels.items():
                fuel, mw = ercot_fuel(name), v.get("gen") if isinstance(v, dict) else None
                if fuel and mw is not None:
                    mix[fuel] += max(float(mw), 0) / 12
            last = max(last, when) if last else when
    return {d: (dict(m), len(s)) for d, (m, s) in days.items()}, (_utc(last) if last else None)


def ercot_dashboard(session):
    r = session.get(ERCOT_DASHBOARD, timeout=60)
    r.raise_for_status()
    return dashboard_days(r.json())


def ercot_reports(session, first_year, last_year):
    """{year: address} of the Fuel Mix Report files linked from ERCOT's page."""
    r = session.get(ERCOT_GENERATION, timeout=60)
    r.raise_for_status()
    found = {}
    for link in re.findall(r'(?:https://www\.ercot\.com)?/files/docs/[^"\'\s<>]*IntGenbyFuel(?:20\d\d)[^"\'\s<>]*\.xlsx', r.text):
        year = int(re.search(r"IntGenbyFuel(20\d\d)", link).group(1))
        if first_year <= year <= last_year:
            found[year] = link if link.startswith("http") else "https://www.ercot.com" + link
    return found


def report_days(sheets):
    """{day: {category: MWh}} from the monthly sheets of a Fuel Mix Report:
    one row per day, fuel and settlement type, with 15-minute MWh columns."""
    out = defaultdict(lambda: defaultdict(float))
    for frame in sheets.values():
        names = {str(c).strip().lower(): c for c in frame.columns}
        if "date" not in names or "fuel" not in names or "total" not in names:
            continue
        days = pd.to_datetime(frame[names["date"]], errors="coerce")
        totals = pd.to_numeric(frame[names["total"]], errors="coerce")
        for day, name, mwh in zip(days, frame[names["fuel"]], totals):
            fuel = ercot_fuel(name)
            if fuel and not pd.isna(day) and not pd.isna(mwh):
                out[day.strftime("%Y-%m-%d")][fuel] += max(float(mwh), 0)
    return {d: dict(m) for d, m in out.items()}


def ercot_mix(session, start, end):
    """({day: {category: MWh}}, errors) for the whole days ERCOT publishes: the
    settled report (monthly, some weeks behind), then the dashboard's yesterday."""
    out, errors = {}, []
    try:
        links = ercot_reports(session, start.year, end.year)
        if not links:
            errors.append("ERCOT: no Fuel Mix Report link found")
        for link in links.values():
            r = session.get(link, timeout=180)
            r.raise_for_status()
            out.update(report_days(pd.read_excel(io.BytesIO(r.content), sheet_name=None)))
    except Exception as e:
        errors.append(f"ERCOT Fuel Mix Report: {type(e).__name__}: {e}"[:300])
    try:
        for d, (mix, steps) in ercot_dashboard(session)[0].items():
            if steps >= 240:
                out.setdefault(d, mix)
    except Exception as e:
        errors.append(f"ERCOT dashboard: {type(e).__name__}: {e}"[:300])
    return {d: m for d, m in out.items() if start.isoformat() <= d <= end.isoformat()}, errors


# ---------------------------------------------------------------- the last week, for the portal


def read_recent(path=RECENT_MIX):
    """{series: {day: {category: MWh}}}, as the history job stored it."""
    out = defaultdict(lambda: defaultdict(dict))
    if path.exists():
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                out[row["series"]][row["date"]][row["fuel"]] = float(row["mwh"])
    return {s: dict(d) for s, d in out.items()}


def write_recent(mixes, path=RECENT_MIX, keep=40):
    lines = [["date", "series", "fuel", "mwh"]]
    for series, days in sorted(mixes.items()):
        for d in sorted(days)[-keep:]:
            lines += [[d, series, fuel, round(v)] for fuel, v in sorted(days[d].items())]
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(lines)
    path.write_text(buf.getvalue())


def week(stored, live, today):
    """(summed mix, days in it) over the last MIX_DAYS days: live days first, stored ones for the rest."""
    first = (today - timedelta(days=MIX_DAYS - 1)).isoformat()
    days = {d: m for d, m in {**stored, **live}.items() if first <= d <= today.isoformat()}
    total = defaultdict(float)
    for m in days.values():
        for fuel, v in m.items():
            total[fuel] += v
    return dict(total), len(days)


def run(session, now, stored=None):
    """Renewable share and estimated carbon of California and Texas."""
    stored = read_recent() if stored is None else stored
    updates, errors = [], []

    def ercot_today():
        days, last = ercot_dashboard(session)
        return {d: m for d, (m, _) in days.items()}, last

    for zone, series, tz, fetch in (("US-CA", "CAISO", PACIFIC, lambda: caiso_today(session, now)),
                                    ("US-TX", "ERCOT", CENTRAL, ercot_today)):
        try:
            live, as_of = fetch()
        except Exception as e:
            errors.append(f"{zone}: {type(e).__name__}: {e}"[:300])
            continue
        mix, n = week(stored.get(series, {}), live, now.astimezone(tz).date())
        summary = summarise(mix)
        if not summary:
            errors.append(f"{zone}: no generation in the {series} feed")
            continue
        period = f"{n} day{'' if n == 1 else 's'}"
        updates.append(Update(zone, "renewable_pct", summary[0], f"{series} fuel mix ({period})", as_of, "live"))
        updates.append(Update(zone, "carbon_g_kwh", summary[1], f"{series} fuel mix ({period})", as_of, "estimated"))
    return updates, errors
