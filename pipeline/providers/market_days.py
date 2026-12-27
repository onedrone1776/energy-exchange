"""Daily wholesale prices in Japan, Australia and New Zealand for the trends page.

The same open files as market_months, read day by day:

- Japan: JEPX day-ahead prices, one CSV per fiscal year, up to tomorrow.
- Australia: AEMO spot prices, one CSV per month and state. The current month's
  file grows each day.
- New Zealand: EMI prices, one CSV per finished month and one per recent day.
  A day is first published as interim (file name ending in _I) and replaced by
  the final file a few days later, so later runs pick up the final price.

Each function returns ({series: {day: US$/MWh}}, errors).
"""
import csv
import io
from collections import defaultdict
from datetime import date, timedelta

from .market_months import AEMO_REGIONS, AEMO_URL, EMI_NODE, EMI_URL, JEPX_AREAS, JEPX_URL, get

JEPX_SERIES = {"JP-TKY": "Japan Tokyo", "JP-KSI": "Japan Kansai"}
AEMO_SERIES = {"AU-NSW": "Australia NSW", "AU-VIC": "Australia VIC"}
EMI_SERIES = "New Zealand"
EMI_DAY_URL = EMI_URL.replace("ByMonth/{month}_FinalEnergyPrices.csv", "{day}_FinalEnergyPrices{interim}.csv")
MONTH_FILE_DAYS = 12   # with fewer days to read, New Zealand's small daily files are quicker


def day_means(pairs, need):
    """{day: mean} for days with at least `need` prices."""
    days = defaultdict(list)
    for day, price in pairs:
        days[day].append(price)
    return {d: sum(v) / len(v) for d, v in days.items() if len(v) >= need}


def inside(days, start, end):
    return {d: v for d, v in days.items() if start.isoformat() <= d <= end.isoformat()}


def in_usd(days, currency, fx):
    return {d: fx.usd(v, currency, d) for d, v in days.items()}


def months(start, end):
    """Every month from start to end as 'YYYYMM'."""
    first, last = start.year * 12 + start.month - 1, end.year * 12 + end.month - 1
    return [f"{n // 12}{n % 12 + 1:02d}" for n in range(first, last + 1)]


def jepx_days(text, column):
    """{day: yen per MWh} for one price area."""
    rows = csv.DictReader(io.StringIO(text))
    name = next((n for n in rows.fieldnames or [] if n.startswith(column)), None)
    if not name:
        raise ValueError(f"no column {column}")
    return day_means(((r["年月日"].replace("/", "-"), float(r[name]) * 1000) for r in rows if r["年月日"] and r[name]), 48)


def prices_jepx(session, start, end, fx):
    out, errors = {s: {} for s in JEPX_SERIES.values()}, []
    end += timedelta(days=1)  # tomorrow's auction is already published
    fiscal = [d.year - (d.month < 4) for d in (start, end)]  # the fiscal year starts in April
    for year in range(fiscal[0], fiscal[1] + 1):
        try:
            raw = get(session, JEPX_URL.format(year=year))
            if raw is None:
                raise ValueError("no file")
            text = raw.decode("cp932")
            for zone, (_, column) in JEPX_AREAS.items():
                out[JEPX_SERIES[zone]].update(in_usd(inside(jepx_days(text, column), start, end), "JPY", fx))
        except Exception as e:
            errors.append(f"JEPX {year}: {type(e).__name__}: {e}"[:300])
    return out, errors


def aemo_pairs(text):
    """(day, A$/MWh) for each interval. AEMO stamps an interval with the time it
    ends, so midnight belongs to the day before."""
    out = []
    for r in csv.DictReader(io.StringIO(text)):
        day, _, time = r["SETTLEMENTDATE"].replace("/", "-").partition(" ")
        if time.startswith("00:00"):
            day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        out.append((day, float(r["RRP"])))
    return out


def prices_aemo(session, start, end, fx):
    out, errors = {}, []
    for zone, region in AEMO_REGIONS.items():
        pairs = []
        for month in months(start, end):
            try:
                raw = get(session, AEMO_URL.format(month=month, region=region))
                if raw is not None:
                    pairs += aemo_pairs(raw.decode("utf-8-sig"))
                elif month != months(end, end)[0]:  # a new month's file can start a day late
                    raise ValueError("no file")
            except Exception as e:
                errors.append(f"{region} {month}: {type(e).__name__}: {e}"[:300])
        # 288 five-minute prices a day
        out[AEMO_SERIES[zone]] = in_usd(inside(day_means(pairs, 280), start, end), "AUD", fx)
    return out, errors


def emi_days(text):
    """{day: NZ$/MWh} at the Auckland node. Days have 46 to 50 half-hours when
    the clocks change."""
    return day_means(((r["TradingDate"], float(r["DollarsPerMegawattHour"])) for r in csv.DictReader(io.StringIO(text))
                      if r["PointOfConnection"] == EMI_NODE), 46)


def prices_emi(session, start, end, fx):
    found, errors = {}, []
    for month in months(start, end):
        first = max(start, start.replace(year=int(month[:4]), month=int(month[4:]), day=1))
        last = min(end, (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1))
        try:
            if (last - first).days >= MONTH_FILE_DAYS:
                url = EMI_URL.format(month=month)
                raw = get(session, url)
                if raw is not None:
                    found.update(emi_days(raw.decode("utf-8-sig")))
                    continue
                # A month with days missing (December 2025) has a file named so. Its
                # whole days are used, and the daily files fill in the rest.
                raw = get(session, url.replace(".csv", "_incomplete.csv"))
                if raw is not None:
                    found.update(emi_days(raw.decode("utf-8-sig")))
            for i in range((last - first).days + 1):
                day = first + timedelta(days=i)
                if (last - first).days >= MONTH_FILE_DAYS and day.isoformat() in found:
                    continue
                for interim in ("", "_I"):
                    raw = get(session, EMI_DAY_URL.format(day=day.strftime("%Y%m%d"), interim=interim))
                    if raw is not None:
                        found.update(emi_days(raw.decode("utf-8-sig")))
                        break
        except Exception as e:
            errors.append(f"EMI {month}: {type(e).__name__}: {e}"[:300])
    return {EMI_SERIES: in_usd(inside(found, start, end), "NZD", fx)}, errors
