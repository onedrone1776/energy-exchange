"""Cost of new solar, wind, hydro and geothermal power by zone.

Kept in data/baseline/clean_power_costs.csv: levelized cost of new plants in
US$/MWh, without subsidies, from two free yearly reports:
- IRENA, Renewable Power Generation Costs in 2025 (reuse allowed with credit);
- Berkeley Lab, Utility-Scale Solar and Land-Based Wind Market Reports 2026,
  for the US regions.
A country's own figure is labelled reported. Where the report has none, the
average of its region is used and labelled estimated.
"""
import csv
from pathlib import Path

from . import Update

PATH = Path(__file__).resolve().parent.parent.parent / "data" / "baseline" / "clean_power_costs.csv"
FIELDS = {"solar": "solar_ppa_usd_mwh", "wind": "wind_ppa_usd_mwh", "firm": "firm_clean_usd_mwh"}


def load(path=PATH):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def run(rows=None):
    updates = []
    for row in load() if rows is None else rows:
        own = row["covers"].startswith("own")
        updates.append(Update(row["zone"], FIELDS[row["technology"]], float(row["usd_per_mwh"]),
                              f"{row['source']} ({row['covers'].partition(': ')[2]})", row["period"],
                              "reported" if own else "estimated"))
    return updates, []
