"""Prices published by regulators, market operators, utilities and the press,
for countries without a free price feed.

They are kept by hand in data/baseline/published_prices.csv, one line per zone
and field, in the currency they were published in, with the page each came
from. Every run converts them to US dollars: at the day's ECB rate, or at the
units_per_usd in the file for currencies the ECB does not cover (UK government
consular rates for December 2026).

To update a price, edit its line. These values do not refresh by themselves:
the as_of column says which period each one covers.
"""
import csv
from pathlib import Path

from . import Update

PATH = Path(__file__).resolve().parent.parent.parent / "data" / "baseline" / "published_prices.csv"


def load(path=PATH):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def units_per_usd(row, rates):
    """How many units of the row's currency buy one US dollar, or None."""
    if row["units_per_usd"]:
        return float(row["units_per_usd"])
    if rates.get("USD") and rates.get(row["currency"]):
        return rates[row["currency"]] / rates["USD"]
    return None


def run(rates, rows=None):
    """rates: {currency: units per euro} from the ECB, or {}."""
    updates, errors = [], []
    for row in load() if rows is None else rows:
        per_usd = units_per_usd(row, rates)
        if not per_usd:
            errors.append(f"{row['zone']} {row['field']}: no exchange rate for {row['currency']}")
            continue
        updates.append(Update(row["zone"], row["field"], round(float(row["value_per_mwh"]) / per_usd, 1),
                              row["source"], row["as_of"], row["label"]))
    return updates, errors
