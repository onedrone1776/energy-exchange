"""Monthly average wholesale prices straight from market operators in Japan,
Australia and New Zealand (free, no key).

- Japan: JEPX day-ahead area prices, one CSV per fiscal year. Free to use with
  JEPX named as the source (https://www.jepx.jp/disclaimer/).
- New Zealand: final prices from the Electricity Authority's EMI site, one CSV
  of about 10 MB per month, CC BY 4.0. Otahuhu (OTA2201) stands for Auckland.
- Australia: AEMO's price and demand files, one CSV per month and state. AEMO
  allows any use that credits it. The average covers 12 months, because the
  tariff for these zones is worked out from it and one month swings too much.

A month's average does not change once the month is over, so a price is only
fetched again when a newer month should be out.
"""
import csv
import io

import requests

from . import Update

FIELD = "wholesale_usd_mwh"
JEPX_URL = "https://www.jepx.jp/market/excel/spot_{year}.csv"
JEPX_AREAS = {"JP-TKY": ("Tokyo", "エリアプライス東京"), "JP-KSI": ("Kansai", "エリアプライス関西")}
JEPX_NAME = "JEPX day-ahead price"
EMI_URL = ("https://www.emi.ea.govt.nz/Wholesale/Datasets/DispatchAndPricing/"
           "FinalEnergyPrices/ByMonth/{month}_FinalEnergyPrices.csv")
EMI_NODE = "OTA2201"
EMI_NAME = "EMI final price"
AEMO_URL = "https://www.aemo.com.au/aemo/data/nem/priceanddemand/PRICE_AND_DEMAND_{month}_{region}.csv"
AEMO_REGIONS = {"AU-NSW": "NSW1", "AU-VIC": "VIC1"}
AEMO_NAME = "AEMO spot price"
AEMO_MONTHS = 12
LOOK_BACK = 3    # how many months to go back when the latest is not published yet
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; energy-data-job)"}


def previous_months(now, count):
    """The `count` complete months before `now`, newest first, as 'YYYY-MM'."""
    n = now.year * 12 + now.month - 1
    return [f"{(n - i) // 12}-{(n - i) % 12 + 1:02d}" for i in range(1, count + 1)]


def up_to_date(row, name, month):
    """True when the stored price already comes from this feed and covers `month`."""
    return bool(row and (row.get(f"{FIELD}_source") or "").startswith(name)
                and (row.get(f"{FIELD}_as_of") or "") >= month)


def mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def get(session, url):
    """The file's bytes, or None when it is not published."""
    r = session.get(url, timeout=90, headers=HEADERS)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.content


def jepx_month(text, month, column):
    """Average price of one month in yen per kWh, or None without a full month."""
    rows = csv.DictReader(io.StringIO(text))
    name = next((n for n in rows.fieldnames or [] if n.startswith(column)), None)
    if not name:
        raise ValueError(f"no column {column}")
    prefix = month.replace("-", "/") + "/"
    prices = [float(r[name]) for r in rows if (r["年月日"] or "").startswith(prefix) and r[name]]
    return mean(prices) if len(prices) >= 28 * 48 else None


def run_jepx(stored, per_usd, now, session=None):
    """per_usd: yen per US dollar."""
    session, updates, errors, files = session or requests.Session(), [], [], {}
    for zone, (area, column) in JEPX_AREAS.items():
        for month in previous_months(now, LOOK_BACK):
            if up_to_date(stored.get(zone), JEPX_NAME, month):
                break
            year = int(month[:4]) - (int(month[5:]) < 4)  # the fiscal year starts in April
            if year not in files:
                raw = get(session, JEPX_URL.format(year=year))
                files[year] = raw.decode("cp932") if raw else None
            price = jepx_month(files[year], month, column) if files[year] else None
            if price is not None:
                updates.append(Update(zone, FIELD, round(price * 1000 / per_usd, 1),
                                      f"{JEPX_NAME}, {area} area (monthly average)", month, "reported"))
                break
        else:
            errors.append(f"{zone}: no JEPX month found")
    return updates, errors


def emi_month(text, node=EMI_NODE):
    """Average price at one node in NZ$/MWh, or None without a full month."""
    prices = [float(r["DollarsPerMegawattHour"]) for r in csv.DictReader(io.StringIO(text))
              if r["PointOfConnection"] == node]
    return mean(prices) if len(prices) >= 27 * 48 else None


def run_emi(stored, per_usd, now, session=None):
    """per_usd: NZ dollars per US dollar."""
    session = session or requests.Session()
    for month in previous_months(now, LOOK_BACK):
        if up_to_date(stored.get("NZ"), EMI_NAME, month):
            return [], []
        raw = get(session, EMI_URL.format(month=month.replace("-", "")))
        price = emi_month(raw.decode("utf-8-sig")) if raw else None
        if price is not None:
            return [Update("NZ", FIELD, round(price / per_usd, 1),
                           f"{EMI_NAME}, Auckland (monthly average)", month, "reported")], []
    return [], ["NZ: no EMI month found"]


def run_aemo(stored, per_usd, now, session=None):
    """per_usd: Australian dollars per US dollar."""
    session, updates, errors = session or requests.Session(), [], []
    months = previous_months(now, AEMO_MONTHS)
    for zone, region in AEMO_REGIONS.items():
        if up_to_date(stored.get(zone), AEMO_NAME, months[0]):
            continue
        prices, missing = [], []
        for month in months:
            raw = get(session, AEMO_URL.format(month=month.replace("-", ""), region=region))
            got = [float(r["RRP"]) for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))] if raw else []
            prices += got
            if not got:
                missing.append(month)
        if missing:
            errors.append(f"{zone}: no AEMO file for {', '.join(missing)}")
        else:
            updates.append(Update(zone, FIELD, round(mean(prices) / per_usd, 1),
                                  f"{AEMO_NAME}, {region} ({AEMO_MONTHS}-month average)", months[0], "reported"))
    return updates, errors


FEEDS = (("JPY", run_jepx), ("NZD", run_emi), ("AUD", run_aemo))


def run(stored, rates, now, feeds=FEEDS):
    """stored: {zone: last published row}. rates: {currency: units per euro}."""
    updates, errors = [], []
    for currency, feed in feeds:
        if not (rates.get("USD") and rates.get(currency)):
            errors.append(f"no {currency} exchange rate")
            continue
        try:
            got, problems = feed(stored, rates[currency] / rates["USD"], now)
        except Exception as e:  # one market must not stop the others
            got, problems = [], [f"{feed.__name__}: {type(e).__name__}: {e}"[:200]]
        updates += got
        errors += problems
    return updates, errors
