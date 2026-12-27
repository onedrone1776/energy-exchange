"""Build the price, carbon and water history behind trends.html, and the price
spike alerts.

    python -m pipeline.history            # refresh the last few days
    python -m pipeline.history --backfill # rebuild everything from START

Writes data/history/: prices.csv, carbon.csv and water.csv (one row per day,
one column per series), carbon_monthly.csv and water_monthly.csv (zones with
monthly data only), series.json (what each series is and which zone uses it),
alerts.json, and alerts.xml (the same alerts as an RSS feed).

A source that fails never stops the run: its series keep the values they had.
"""
import csv
import io
import json
import os
import statistics
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .config import (EIA_RESPONDENT, EMBER_COUNTRY, ENERGY_CHARTS, HISTORY_START, ICE_HUB,
                     ISO_MIX, SITE_URL)
from .mix import eia_category, entsoe_category, summarise, water_intensity
from .providers import canada, eia_wholesale, ember, energy_charts, market_days, us_iso
from .providers.ember import ember_mixes
from .redact import redact

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "history"
REFRESH_DAYS = 10     # re-read this many days each run, to pick up revisions
CET = ZoneInfo("Europe/Berlin")

def mix_values(mix):
    """(carbon g/kWh, water L/kWh) for one day's or month's generation mix."""
    s = summarise(mix)
    return None if s is None else (s[1], round(water_intensity(mix), 2))


# ---------------------------------------------------------------- exchange rates

FX_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip"


class Fx:
    """US dollars per unit of a currency on a day, from ECB reference rates.
    Weekends, holidays and tomorrow use the last rate before them."""

    def __init__(self, table):
        self.table = table                    # {date: {currency: units per euro}}
        self.days = sorted(table)

    @classmethod
    def load(cls, session):
        r = session.get(FX_URL, timeout=60)
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            return cls.parse(z.read(z.namelist()[0]).decode())

    @classmethod
    def parse(cls, text):
        table = {}
        for row in csv.DictReader(io.StringIO(text)):
            row = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k}
            rates = {"EUR": 1.0}
            for cur in ("USD", "GBP", "CAD", "BRL", "JPY", "AUD", "NZD"):
                try:
                    rates[cur] = float(row.get(cur, ""))
                except ValueError:
                    pass
            table[row["Date"]] = rates
        return cls(table)

    def usd(self, amount, currency, day):
        import bisect
        i = bisect.bisect_right(self.days, day) - 1
        while i >= 0:
            rates = self.table[self.days[i]]
            if "USD" in rates and currency in rates:
                return amount / rates[currency] * rates["USD"]
            i -= 1
        raise KeyError(f"no {currency} rate on or before {day}")


# ---------------------------------------------------------------- helpers


def daily_mean(pairs, min_count):
    """{day: mean} from (day, value) pairs, for days with enough values."""
    by_day = defaultdict(list)
    for day, v in pairs:
        if v is not None:
            by_day[day].append(float(v))
    return {d: sum(v) / len(v) for d, v in by_day.items() if len(v) >= min_count}


def chunks(start, end, days):
    """Split start..end (dates, inclusive) into (first, last) spans."""
    while start <= end:
        last = min(end, start + timedelta(days=days - 1))
        yield start, last
        start = last + timedelta(days=1)


# ---------------------------------------------------------------- prices
# Each returns {series: {day: US$/MWh}}.


def prices_energy_charts(session, start, end, fx, sleep=time.sleep):
    out, errors = {}, []
    for zone, (_, bzn) in ENERGY_CHARTS.items():
        if not bzn:
            continue
        pairs, open_licence = [], True
        for a, b in chunks(start, end + timedelta(days=1), 183):
            try:
                body = energy_charts._get(session, "price", {"bzn": bzn, "start": a.isoformat(), "end": b.isoformat()}, sleep)
            except Exception as e:
                errors.append(f"{bzn} {a}: {type(e).__name__}: {e}"[:300])
                continue
            if not energy_charts.price_open_licence(body):
                open_licence = False  # private use only: never publish it
                break
            pairs += energy_charts_days(body)
        if not open_licence:
            errors.append(f"{bzn}: licence does not allow public use, left out")
            continue
        out[bzn] = {d: fx.usd(p, "EUR", d) for d, p in daily_mean(pairs, 20).items()}
    return out, errors


def energy_charts_days(body):
    return [(datetime.fromtimestamp(t, CET).date().isoformat(), p)
            for t, p in zip(body.get("unix_seconds") or [], body.get("price") or [])]


def prices_ice(session, start, end, fx=None):
    out, errors = defaultdict(dict), []
    for year in range(start.year, end.year + 1):
        frame, problems = None, []
        # Finished years move to the archive; the old address then returns a web page.
        for url in (eia_wholesale.URL, eia_wholesale.ARCHIVE_URL)[::1 if year == end.year else -1]:
            try:
                frame = eia_wholesale._read(session, url.format(year=year))
            except Exception as e:
                problems.append(f"{type(e).__name__}: {e}")
            if frame is not None:
                break
        if frame is None:
            errors.append(f"{year}: no file. {' '.join(problems)}"[:300])
            continue
        for hub, days in ice_days(frame).items():
            out[hub].update(days)
    wanted = set(ICE_HUB.values())
    return {h: d for h, d in out.items() if h in wanted}, errors


def ice_days(frame):
    """{hub: {delivery day: average price}}"""
    c = eia_wholesale._col
    try:
        day_c = c(frame, "delivery", "start")
    except KeyError:
        day_c = c(frame, "trade", "date")
    f = pd.DataFrame({
        "hub": frame[c(frame, "hub")].map(eia_wholesale.hub_key),
        "day": pd.to_datetime(frame[day_c], errors="coerce"),
        "price": pd.to_numeric(frame[c(frame, "avg", "price")], errors="coerce"),
    }).dropna()
    f["day"] = f["day"].dt.strftime("%Y-%m-%d")
    out = defaultdict(dict)
    for (hub, day), p in f.groupby(["hub", "day"])["price"].mean().items():
        out[hub][day] = float(p)
    return dict(out)


def prices_caiso(session, start, end, fx=None):
    days, errors = us_iso.caiso_prices(session, start, end)
    return {"CAISO NP15": days}, errors


ERCOT_LIST = "https://www.ercot.com/misapp/servlets/IceDocListJsonWS?reportTypeId={}"
ERCOT_YEARLY, ERCOT_DAILY = 13060, 12331  # the yearly file runs a few days behind the daily one
ERCOT_DOC = "https://www.ercot.com/misdownload/servlets/mirDownload?doclookupId={}"


def prices_ercot(session, start, end, fx=None):
    docs = ercot_docs(session, ERCOT_YEARLY)
    out, errors = {}, []
    for year in range(start.year, end.year + 1):
        found = [d for d in docs if f"{year}.zip" in d.get("ConstructedName", "") or f"_{year}" in d.get("FriendlyName", "")]
        if not found:
            errors.append(f"{year}: no file")
            continue
        newest = max(found, key=lambda d: d.get("PublishDate", ""))
        r = session.get(ERCOT_DOC.format(newest["DocID"]), timeout=180)
        r.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            sheets = pd.read_excel(io.BytesIO(z.read(z.namelist()[0])), sheet_name=None)
        for frame in sheets.values():
            out.update(ercot_days(frame))
    try:
        daily = [d for d in ercot_docs(session, ERCOT_DAILY) if "csv" in d.get("FriendlyName", "").lower()]
        for doc in sorted(daily, key=lambda d: d.get("PublishDate", ""))[-REFRESH_DAYS:]:
            r = session.get(ERCOT_DOC.format(doc["DocID"]), timeout=60)
            r.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                out.update(ercot_days(pd.read_csv(io.BytesIO(z.read(z.namelist()[0])))))
    except Exception as e:
        errors.append(f"daily report: {type(e).__name__}: {e}"[:300])
    return {"ERCOT North": out}, errors


def ercot_docs(session, report):
    r = session.get(ERCOT_LIST.format(report), timeout=60)
    r.raise_for_status()
    return [d["Document"] for d in r.json()["ListDocsByRptTypeRes"]["DocumentList"]]


def ercot_days(frame):
    names = {str(c).lower().replace(" ", ""): c for c in frame.columns}
    if "deliverydate" not in names or "settlementpointprice" not in names:
        return {}
    point = names.get("settlementpoint") or names["settlementpointname"]
    f = frame[frame[point] == "HB_NORTH"]
    days = pd.to_datetime(f[names["deliverydate"]]).dt.strftime("%Y-%m-%d")
    return daily_mean(zip(days, pd.to_numeric(f[names["settlementpointprice"]], errors="coerce").astype(float)), 20)


ELEXON_URL = "https://data.elexon.co.uk/bmrs/api/v1/balancing/pricing/market-index"


def prices_elexon(session, start, end, fx):
    rows, errors = {}, []
    for a, b in chunks(start, end, 6):
        try:  # by time, not settlement period, which fails around clock changes
            r = session.get(ELEXON_URL, timeout=60, params={
                "from": f"{a}T00:00Z", "to": f"{b + timedelta(days=1)}T00:00Z", "dataProviders": "APXMIDP", "format": "json"})
            r.raise_for_status()
            rows.update(elexon_days(r.json()))
        except Exception as e:
            errors.append(f"{a}: {type(e).__name__}: {e}"[:300])
    pairs = [(day, p) for (day, _period), p in rows.items()]
    return {"GB": {d: fx.usd(p, "GBP", d) for d, p in daily_mean(pairs, 40).items()}}, errors


def elexon_days(body):
    # N2EXMIDP rows carry price 0 with no volume, so only APXMIDP is used.
    return {(x["settlementDate"], x["settlementPeriod"]): x["price"] for x in body.get("data") or []
            if x.get("dataProvider") == "APXMIDP" and (x.get("volume") or 0) > 0}


IESO_PRICE = "https://reports-public.ieso.ca/public/DAHourlyOntarioZonalPrice/PUB_DAHourlyOntarioZonalPrice_{day}.xml"


def prices_ieso(session, start, end, fx):
    out, errors, missing = {}, [], 0
    day = end + timedelta(days=1)
    while day >= start and missing < 12:  # newest first; stop where the files end
        r = session.get(IESO_PRICE.format(day=day.strftime("%Y%m%d")), timeout=60)
        if r.status_code == 404:
            missing += 1
        else:
            r.raise_for_status()
            missing = 0
            hours = ieso_hours(r.text)
            if len(hours) >= 20:
                d = day.isoformat()
                out[d] = fx.usd(sum(hours) / len(hours), "CAD", d)
        day -= timedelta(days=1)
    return {"Ontario": out}, errors


def ieso_hours(xml_text):
    return [float(el.text) for el in ET.fromstring(xml_text).iter()
            if canada._local(el.tag) == "ZonalPrice" and (el.text or "").strip()]


ONS_URL = "https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/cmo_tm/CMO_SEMIHORARIO_{year}.csv"


def prices_ons(session, start, end, fx):
    pairs = []
    for year in range(start.year, end.year + 1):
        r = session.get(ONS_URL.format(year=year), timeout=120)
        if r.status_code == 404:
            continue
        r.raise_for_status()
        pairs += ons_days(r.text)
    return {"Brazil SE": {d: fx.usd(p, "BRL", d) for d, p in daily_mean(pairs, 40).items() if d >= start.isoformat()}}, []


def ons_days(text):
    return [(r["din_instante"][:10], float(r["val_cmo"])) for r in csv.DictReader(io.StringIO(text), delimiter=";")
            if r["id_subsistema"].strip() == "SE" and r["val_cmo"]]


# ---------------------------------------------------------------- generation mix
# Each returns {series: {day: {category: energy}}}.

EIA_DAILY = "https://api.eia.gov/v2/electricity/rto/daily-fuel-type-data/data/"
EIA_TZ = {"PJM": "Eastern", "SOCO": "Eastern", "ERCO": "Central", "BPAT": "Pacific", "CISO": "Pacific", "AZPS": "Arizona"}


def mix_eia(session, start, end, key):
    out, errors = {}, []
    for resp in sorted(set(EIA_RESPONDENT.values())):
        rows, offset = [], 0
        try:
            while True:
                r = session.get(EIA_DAILY, timeout=90, params={
                    "api_key": key, "frequency": "daily", "data[0]": "value",
                    "facets[respondent][]": resp, "facets[timezone][]": EIA_TZ[resp],
                    "start": start.isoformat(), "end": end.isoformat(),
                    "sort[0][column]": "period", "sort[0][direction]": "asc", "offset": offset, "length": 5000})
                r.raise_for_status()
                page = r.json()["response"]["data"]
                rows += page
                offset += len(page)
                if len(page) < 5000:
                    break
        except Exception as e:
            errors.append(f"{resp}: {type(e).__name__}: {e}"[:300])
            continue
        out[resp] = eia_days(rows)
        if not out[resp]:
            errors.append(f"{resp}: no rows")
    return out, errors


def eia_days(rows):
    days = defaultdict(lambda: defaultdict(float))
    for row in rows:
        cat = eia_category(row.get("fueltype"), row.get("type-name", ""))
        try:
            value = float(row.get("value"))
        except (TypeError, ValueError):
            continue
        if cat:
            days[row["period"][:10]][cat] += value
    return {d: dict(m) for d, m in days.items()}


def mix_energy_charts(session, start_of, end, sleep=time.sleep):
    """start_of(zone) gives the first day to read for each zone."""
    out, errors = {}, []
    for zone, (country, _bzn) in ENERGY_CHARTS.items():
        days = {}
        for a, b in chunks(start_of(zone), end, 183):
            try:
                body = energy_charts._get(session, "public_power", {"country": country, "start": a.isoformat(), "end": b.isoformat()}, sleep)
                days.update(power_days(body))
            except Exception as e:
                errors.append(f"{zone} {a}: {type(e).__name__}: {e}"[:300])
        out[zone] = days
    return out, errors


def power_days(body):
    """Daily sums of public_power production types, for days that are at least
    20 hours complete."""
    times = body.get("unix_seconds") or []
    day_of = [datetime.fromtimestamp(t, CET).date().isoformat() for t in times]
    days, seen = defaultdict(lambda: defaultdict(float)), defaultdict(set)
    for pt in body.get("production_types") or []:
        name = str(pt.get("name", ""))
        if any(w in name.lower() for w in energy_charts.SKIP_WORDS):
            continue
        cat = entsoe_category(name)
        if not cat:
            continue
        for d, t, v in zip(day_of, times, pt.get("data") or []):
            if v is not None:
                seen[d].add(t // 3600)  # hours, as feeds move from hourly to 15-minute values
                days[d][cat] += max(v, 0)
    return {d: dict(m) for d, m in days.items() if len(seen[d]) >= 20}


def mix_us_iso(session, start_of, end):
    """CAISO's and ERCOT's own generation mix, whole days only."""
    out, errors = {}, []
    for series, fetch in (("CAISO", us_iso.caiso_mix), ("ERCOT", us_iso.ercot_mix)):
        out[series], problems = fetch(session, start_of(series), end - timedelta(days=1))
        errors += problems
    return out, errors


def fill_from_eia(table):
    """Days CAISO's or ERCOT's feed missed, once it has started, take EIA-930's
    figure, which the same operator reports to EIA."""
    for series, code in ISO_MIX.values():
        own = table.get(series)
        if own:
            table[series] = {**{d: v for d, v in table.get(code, {}).items() if d > min(own)}, **own}


def mix_canada(session, start, end, _=None):
    out, errors = {"CA-ON": {}, "CA-QC": {}}, []
    for year in range(start.year, end.year + 1):
        try:
            r = session.get(canada.IESO_URL.format(year=year), timeout=120)
            if r.status_code == 404:
                continue
            r.raise_for_status()
            for day, hours in canada.ieso_daily(r.text):
                if len(hours) >= 20 and day >= start.isoformat():
                    out["CA-ON"][day] = add_up(hours.values())
        except Exception as e:
            errors.append(f"CA-ON {year}: {type(e).__name__}: {e}"[:300])
    try:
        r = session.get(canada.HQ_URL, timeout=60)
        r.raise_for_status()
        rows = defaultdict(list)
        for row in r.json().get("details") or []:
            if ((row.get("valeurs") or {}).get("total") or 0) > 0:
                rows[str(row.get("date", ""))[:10]].append(row)
        steps = {d: len(v) for d, v in rows.items()}
        full = max(steps.values(), default=0)
        for d, v in rows.items():  # Hydro-Quebec keeps two days online: whole days only
            if full >= 20 and steps[d] >= full * 0.9:
                out["CA-QC"][d] = canada.hq_mix({"details": v})[0]
    except Exception as e:
        errors.append(f"CA-QC: {type(e).__name__}: {e}"[:300])
    return out, errors


def drop_incomplete(days, national=False):
    """Leave out days on which the feed missed part of the generation: less than
    half the usual total, or nothing from a fuel that is usually 10% or more.
    In a national feed, gas or nuclear below a tenth of its usual output also
    means missing plants; a small US grid can really lose its one reactor."""
    if len(days) < 5:
        return days
    totals = {d: sum(m.values()) for d, m in days.items()}
    usual = statistics.median(totals.values())
    main_fuels = [k for k in {k for m in days.values() for k in m}
                  if statistics.median(m.get(k, 0) / totals[d] if totals[d] > 0 else 0 for d, m in days.items()) >= 0.1]
    floor = {k: 0 for k in main_fuels}
    if national:
        for k in ("gas", "nuclear"):
            typical = statistics.median(m.get(k, 0) for m in days.values())
            if typical >= usual * 0.05:
                floor[k] = typical / 10
    return {d: m for d, m in days.items() if totals[d] >= usual / 2 and all(m.get(k, 0) > v for k, v in floor.items())}


def add_up(mixes):
    total = defaultdict(float)
    for m in mixes:
        for k, v in m.items():
            total[k] += v
    return dict(total)


def monthly_ember(session, start, key, zones):
    """({zone: {month: g/kWh}}, {zone: {month: L/kWh}}, errors)"""
    codes = defaultdict(list)  # several zones can share a country
    for z in zones:
        codes[EMBER_COUNTRY[z]].append(z)
    params = {"entity_code": ",".join(sorted(codes)), "start_date": start.strftime("%Y-%m")}
    carbon, water, errors = defaultdict(dict), defaultdict(dict), []
    try:
        for row in ember._get(session, key, "carbon-intensity/monthly", params):
            v = ember.carbon_value(row)
            if row.get("entity_code") in codes and v is not None:
                for z in codes[row["entity_code"]]:
                    carbon[z][str(row["date"])[:7]] = v
    except Exception as e:
        errors.append(f"carbon: {type(e).__name__}: {e}"[:300])
    try:
        mixes = ember_mixes(ember._get(session, key, "electricity-generation/monthly", params))
        for (code, month), mix in mixes.items():
            if code in codes:
                w = water_intensity(mix)
                if w is not None:
                    for z in codes[code]:
                        water[z][month] = w
    except Exception as e:
        errors.append(f"generation: {type(e).__name__}: {e}"[:300])
    return dict(carbon), dict(water), errors


# ---------------------------------------------------------------- tables


def read_table(path):
    """{series: {date: value}} from a wide CSV, or {} if there is none."""
    out = defaultdict(dict)
    if path.exists():
        for row in csv.DictReader(io.StringIO(path.read_text())):
            for k, v in row.items():
                if k != "date" and v not in ("", None):
                    out[k][row["date"]] = float(v)
    return dict(out)


def merge_table(old, new):
    for s, days in new.items():
        if days:
            old.setdefault(s, {}).update(days)
    return old


def write_table(path, table, digits):
    cols = sorted(table)
    lines = [["date", *cols]]
    for d in sorted({d for s in table.values() for d in s}):
        lines.append([d] + [("" if table[c].get(d) is None else f"{table[c][d]:.{digits}f}") for c in cols])
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(lines)
    path.write_text(buf.getvalue())


# ---------------------------------------------------------------- alerts

SPIKE, SEVERE = 1.5, 2.0   # times the usual price
MIN_RISE = 15              # US$/MWh, so small moves in cheap markets do not count
WINDOW_DAYS, MIN_POINTS = 30, 15
ACTIVE_DAYS = 3            # an alert is current while its last day is this recent
LOG_DAYS = 365


def usual_price(days, day):
    """Median price over the 30 days before `day`, or None with too few points."""
    d = date.fromisoformat(day)
    prior = [days[x] for x in ((d - timedelta(days=i)).isoformat() for i in range(1, WINDOW_DAYS + 1)) if x in days]
    return statistics.median(prior) if len(prior) >= MIN_POINTS else None


def spikes(days):
    """Runs of days on which the price was a spike, oldest first."""
    runs = []
    for day in sorted(days):
        usual = usual_price(days, day)
        price = days[day]
        if usual is None or price < usual * SPIKE or price - usual < MIN_RISE:
            continue
        d = date.fromisoformat(day)
        if runs and (d - date.fromisoformat(runs[-1]["end"])).days <= 3:  # bridges weekends in weekday-only series
            run = runs[-1]
            run["end"], run["days"] = day, run["days"] + 1
            if price > run["peak"]:
                run.update(peak=price, peak_day=day, usual=usual)
        else:
            runs.append({"start": day, "end": day, "days": 1, "peak": price, "peak_day": day, "usual": usual})
        # Severe if any day of the run was, whichever day had the highest price.
        if usual > 0 and price >= usual * SEVERE or usual <= 0:
            runs[-1]["severe"] = True
    return runs


def build_alerts(prices, series, today):
    out = []
    for sid, days in prices.items():
        for r in spikes(days):
            if (today - date.fromisoformat(r["end"])).days > LOG_DAYS:
                continue
            latest = max(days)
            out.append({
                "series": sid, "name": series[sid]["name"], "zones": series[sid]["zones"],
                "start": r["start"], "end": r["end"], "days": r["days"],
                "peak_usd_mwh": round(r["peak"], 1), "peak_day": r["peak_day"], "usual_usd_mwh": round(r["usual"], 1),
                "above_pct": round((r["peak"] / r["usual"] - 1) * 100) if r["usual"] >= 5 else None,
                "level": "severe" if r.get("severe") else "spike",
                "active": r["end"] == latest and (today - date.fromisoformat(latest)).days <= ACTIVE_DAYS,
            })
    return sorted(out, key=lambda a: (a["end"], a["peak_usd_mwh"]), reverse=True)


def rss(alerts, now):
    """The alerts as an RSS 2.0 feed, for feed readers and feed-to-email services."""
    root = ET.Element("rss", version="2.0")
    ch = ET.SubElement(root, "channel")
    for tag, text in (("title", "Energy Exchange: power price spikes"), ("link", f"{SITE_URL}/trends.html"),
                      ("description", "Wholesale power prices at least 50% above their usual level (the median of the 30 days before), in the grid zones Energy Exchange tracks."),
                      ("language", "en"), ("lastBuildDate", format_datetime(now))):
        ET.SubElement(ch, tag).text = text
    for a in alerts[:60]:
        item = ET.SubElement(ch, "item")
        pct = f", {a['above_pct']}% above usual" if a["above_pct"] is not None else ""
        level = "Severe price spike" if a["level"] == "severe" else "Price spike"
        ET.SubElement(item, "title").text = f"{level}: {a['name']} at ${a['peak_usd_mwh']:.0f}/MWh{pct}"
        ET.SubElement(item, "link").text = f"{SITE_URL}/trends.html?zone={a['zones'][0]}"
        ET.SubElement(item, "description").text = (
            f"Highest daily price ${a['peak_usd_mwh']:.1f}/MWh on {a['peak_day']}, against a usual ${a['usual_usd_mwh']:.1f}/MWh. "
            f"The spike began on {a['start']}" + (" and is still going." if a["active"] else f" and its last day in the data is {a['end']}."))
        # A spike that turns severe gets a new id, so readers are told again.
        ET.SubElement(item, "guid", isPermaLink="false").text = f"{a['series']}|{a['start']}|{a['level']}"
        # Day-ahead prices can be for tomorrow; a feed item is never dated in the future.
        when = min(now, datetime.fromisoformat(a["start"]).replace(tzinfo=timezone.utc))
        ET.SubElement(item, "pubDate").text = format_datetime(when)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


# ---------------------------------------------------------------- what each series is

EC = {"source": "Energy-Charts (Fraunhofer ISE)", "url": "https://energy-charts.info", "licence": "CC BY 4.0"}
EIA = {"source": "EIA-930", "url": "https://www.eia.gov/electricity/gridmonitor/", "licence": "US public domain"}
ICE = {"source": "ICE, republished by EIA", "url": "https://www.eia.gov/electricity/wholesale/", "licence": "Republished by EIA with ICE's permission",
       "basis": "Next-day price for weekday peak hours; published about every two weeks"}
CAISO = {"source": "CAISO", "url": "https://oasis.caiso.com", "licence": "Public data, © California ISO"}
ERCOT = {"source": "ERCOT", "url": "https://www.ercot.com/gridinfo/generation", "licence": "Free reuse of public data under ERCOT's terms"}
IESO = {"source": "IESO", "url": "https://www.ieso.ca/power-data", "licence": "IESO terms of use"}
JEPX = {"source": "JEPX", "url": "https://www.jepx.jp/electricpower/market-data/spot/", "licence": "Free use with JEPX named as the source"}
AEMO = {"source": "AEMO", "url": "https://www.aemo.com.au/energy-systems/electricity/national-electricity-market-nem/data-nem/aggregated-data", "licence": "Free use with credit under AEMO's copyright permissions",
        "basis": "Spot price, average of all 5-minute intervals"}
EMBER = {"source": "Ember", "url": "https://ember-energy.org", "licence": "CC BY 4.0"}
DAY_AHEAD = "Day-ahead price, average of all hours"

PRICE_SERIES = {
    "PJM West": {"name": "PJM West hub (Virginia, Illinois, Ohio)", **ICE},
    "Mid-C": {"name": "Mid-Columbia hub (Oregon)", **ICE},
    "Palo Verde": {"name": "Palo Verde hub (Arizona)", **ICE},
    "CAISO NP15": {"name": "CAISO NP15 hub (northern California)", **CAISO, "basis": DAY_AHEAD},
    "ERCOT North": {"name": "ERCOT North hub (Texas)", **ERCOT, "url": "https://www.ercot.com/mktinfo/prices", "basis": DAY_AHEAD},
    "Ontario": {"name": "Ontario", **IESO, "basis": DAY_AHEAD},
    "GB": {"name": "Great Britain", "source": "Elexon", "url": "https://www.elexon.co.uk/bsc/data/balancing-mechanism-reporting-agent/copyright-licence-bmrs-data/", "licence": "BMRS open data licence", "basis": "Market index price (short-term trades), average of all half-hours"},
    "NL": {"name": "Netherlands", **EC, "basis": DAY_AHEAD},
    "DE-LU": {"name": "Germany", **EC, "basis": DAY_AHEAD},
    "FR": {"name": "France", **EC, "basis": DAY_AHEAD},
    "NO2": {"name": "Norway (NO2, south-west)", **EC, "basis": DAY_AHEAD},
    "IT-North": {"name": "Italy (North)", **EC, "basis": DAY_AHEAD},
    "Brazil SE": {"name": "Brazil (Southeast)", "source": "ONS", "url": "https://dados.ons.org.br", "licence": "CC BY 4.0", "basis": "Marginal operating cost (CMO), average of all half-hours: the grid operator's cost signal, not a traded price"},
    "Japan Tokyo": {"name": "Japan (Tokyo)", **JEPX, "basis": DAY_AHEAD},
    "Japan Kansai": {"name": "Japan (Kansai)", **JEPX, "basis": DAY_AHEAD},
    "Australia NSW": {"name": "Australia (New South Wales)", **AEMO},
    "Australia VIC": {"name": "Australia (Victoria)", **AEMO},
    "New Zealand": {"name": "New Zealand (Auckland)", "source": "Electricity Authority (EMI)", "url": "https://www.emi.ea.govt.nz/Wholesale/Datasets/DispatchAndPricing/FinalEnergyPrices", "licence": "CC BY 4.0", "basis": "Spot price at Otahuhu, average of all half-hours; the latest days are interim until the final price is published"},
}
PRICE_ZONES = {**ICE_HUB, "US-CA": "CAISO NP15", "US-TX": "ERCOT North", "CA-ON": "Ontario", "GB": "GB", "BR": "Brazil SE",
               **market_days.JEPX_SERIES, **market_days.AEMO_SERIES, "NZ": market_days.EMI_SERIES,
               **{z: b for z, (_, b) in ENERGY_CHARTS.items() if b in PRICE_SERIES}}


def mix_zones(have=None):
    """{zone: (series, info, 'day' or 'month')} for carbon and water. have: the
    series with data; California and Texas use EIA-930 until their own has some."""
    out = {z: (r, EIA, "day") for z, r in EIA_RESPONDENT.items()}
    for z, info in (("US-CA", CAISO), ("US-TX", ERCOT)):
        series = ISO_MIX[z][0]
        if have is None or have.get(series):
            out[z] = (series, info, "day")
    out.update({z: (z, EC, "day") for z in ENERGY_CHARTS})
    out["CA-ON"] = ("CA-ON", IESO, "day")
    out["CA-QC"] = ("CA-QC", {"source": "Hydro-Québec", "url": "https://www.hydroquebec.com/documents-donnees/donnees-ouvertes/", "licence": "CC BY-NC 4.0"}, "day")
    for z in EMBER_COUNTRY:
        out.setdefault(z, (z, EMBER, "month"))
    return out


def describe(tables, now):
    zones = mix_zones(tables["carbon"])
    price = {}
    for sid, info in PRICE_SERIES.items():
        days = tables["prices"].get(sid)
        if days:
            price[sid] = {**info, "zones": [z for z, s in PRICE_ZONES.items() if s == sid], "first": min(days), "last": max(days)}
    doc = {"generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
           "price": {"unit": "US$/MWh", "series": price, "zones": {z: {"series": s, "every": "day"} for z, s in PRICE_ZONES.items() if s in price}}}
    for metric, unit in (("carbon", "gCO₂e/kWh"), ("water", "L/kWh")):
        doc[metric] = {"unit": unit, "zones": {}}
        for z, (sid, info, every) in zones.items():
            data = tables[metric if every == "day" else f"{metric}_monthly"].get(sid)
            if data:
                doc[metric]["zones"][z] = {"series": sid, "every": every, **info, "first": min(data), "last": max(data)}
    return doc


# ---------------------------------------------------------------- run


def main(argv=None, session=None, now=None):
    backfill = "--backfill" in (sys.argv[1:] if argv is None else argv)
    session = session or requests.Session()
    now = now or datetime.now(timezone.utc)
    today = now.date()
    files = {"prices": 1, "carbon": 0, "water": 2, "carbon_monthly": 0, "water_monthly": 2}
    OUT.mkdir(parents=True, exist_ok=True)
    tables = {n: read_table(OUT / f"{n}.csv") for n in files}
    recent = today - timedelta(days=REFRESH_DAYS)
    report = []

    def start_for(table, ids):
        """Backfill when asked, or when a series has no history yet."""
        have = [tables[table].get(i) for i in ids]
        if backfill or not all(have):
            return HISTORY_START
        # Reach back to the oldest last value, so a source that was down catches up.
        return max(HISTORY_START, min(recent, *(date.fromisoformat(max(h)) for h in have)))

    def attempt(name, fn):
        try:
            got, errors = fn()
        except Exception as e:
            got, errors = {}, [f"{type(e).__name__}: {e}"[:300]]
        errors = [redact(e) for e in errors]
        report.append({"name": name, "values": sum(len(v) for v in got.values()), "errors": errors[:20]})
        print(f"- {name}: " + ", ".join(f"{k} {len(v)} ({min(v)} to {max(v)})" if v else f"{k} 0" for k, v in got.items()), *errors[:20], sep=" | ")
        return got

    try:
        fx = Fx.load(session)
    except Exception as e:
        fx = None
        report.append({"name": "ECB exchange rates", "values": 0, "errors": [f"{type(e).__name__}: {e}"[:300]]})

    ec_open = [b for z, (_, b) in ENERGY_CHARTS.items() if b in PRICE_SERIES]
    sources = [
        ("ICE hub prices (EIA)", prices_ice, ["PJM West", "Mid-C", "Palo Verde"], False),
        ("CAISO prices", prices_caiso, ["CAISO NP15"], False),
        ("ERCOT prices", prices_ercot, ["ERCOT North"], False),
        ("Elexon prices", prices_elexon, ["GB"], True),
        ("IESO prices", prices_ieso, ["Ontario"], True),
        ("ONS prices", prices_ons, ["Brazil SE"], True),
        ("JEPX prices", market_days.prices_jepx, list(market_days.JEPX_SERIES.values()), True),
        ("AEMO prices", market_days.prices_aemo, list(market_days.AEMO_SERIES.values()), True),
        ("EMI prices", market_days.prices_emi, [market_days.EMI_SERIES], True),
        ("Energy-Charts prices", prices_energy_charts, ec_open, True),
    ]
    for name, fn, ids, needs_fx in sources:
        if needs_fx and fx is None:
            report.append({"name": name, "values": 0, "errors": ["ECB rate unavailable, prices skipped"]})
            continue
        merge_table(tables["prices"], attempt(name, lambda: fn(session, start_for("prices", ids), today, fx)))
    tables["prices"] = {k: v for k, v in tables["prices"].items() if k in PRICE_SERIES}

    def apply_mix(got, national=False):
        for sid, days in got.items():
            for d, mix in drop_incomplete(days, national).items():
                v = mix_values(mix)
                if v and d < today.isoformat():  # today is not complete yet
                    tables["carbon"].setdefault(sid, {})[d], tables["water"].setdefault(sid, {})[d] = v

    # The daily mix itself is kept for the last weeks: the hourly job adds today to it.
    recent_mix = us_iso.read_recent(OUT / "recent_mix.csv")
    got = attempt("CAISO and ERCOT mix", lambda: mix_us_iso(session, lambda s: start_for("carbon", [s]), today))
    apply_mix(got)

    key = os.environ.get("EIA_API_KEY")
    if key:
        eia = attempt("EIA-930 daily mix", lambda: mix_eia(session, start_for("carbon", set(EIA_RESPONDENT.values())), today, key))
        apply_mix(eia)
        whole = today.isoformat()
        for series, code in ISO_MIX.values():  # EIA-930 stands in for days not stored yet
            recent_mix[series] = {**{d: m for d, m in eia.get(code, {}).items() if d < whole}, **recent_mix.get(series, {})}
    us_iso.write_recent({s: {**recent_mix.get(s, {}), **got.get(s, {})} for s in {*recent_mix, *got}}, OUT / "recent_mix.csv")
    for name in ("carbon", "water"):
        fill_from_eia(tables[name])
    apply_mix(attempt("IESO and Hydro-Quebec mix", lambda: mix_canada(session, start_for("carbon", ["CA-ON"]), today)))
    apply_mix(attempt("Energy-Charts mix", lambda: mix_energy_charts(session, lambda z: start_for("carbon", [z]), today)), national=True)

    key = os.environ.get("EMBER_API_KEY")
    if key:
        monthly = [z for z, (_, _i, every) in mix_zones().items() if every == "month"]

        def run_ember():
            carbon, water, errors = monthly_ember(session, HISTORY_START, key, monthly)
            merge_table(tables["water_monthly"], water)
            return carbon, errors
        merge_table(tables["carbon_monthly"], attempt("Ember monthly", run_ember))

    for n, digits in files.items():
        write_table(OUT / f"{n}.csv", tables[n], digits)
    doc = describe(tables, now)
    doc["providers"] = report
    (OUT / "series.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    alerts = build_alerts({s: tables["prices"][s] for s in doc["price"]["series"]}, doc["price"]["series"], today)
    rule = {"spike_times_usual": SPIKE, "severe_times_usual": SEVERE, "min_rise_usd_mwh": MIN_RISE, "usual_window_days": WINDOW_DAYS}
    (OUT / "alerts.json").write_text(json.dumps({"generated_at": doc["generated_at"], "rule": rule, "alerts": alerts}, indent=1, ensure_ascii=False) + "\n")
    (OUT / "alerts.xml").write_text(rss(alerts, now))
    print(f"{len(alerts)} spikes in the last year, {sum(a['active'] for a in alerts)} current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
