"""Run every provider whose key is set and rebuild data/zones.csv.

    python -m pipeline.run

Keys come from environment variables (GitHub Actions secrets):
EIA_API_KEY, ENTSOE_API_KEY, EMBER_API_KEY (free) and
ELECTRICITYMAPS_API_KEY (optional paid upgrade).
"""
import csv
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from . import build, water
from .history import mix_zones, read_table
from .providers import canada, clean_costs, eia, eia_retail, eia_wholesale, electricitymaps, ember, ember_prices, energy_charts, entsoe_eu, eurostat, fx, history_prices, market_months, published, us_interconnections, us_iso
from .redact import redact

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "data" / "baseline" / "zone_list.csv"
ZONES = ROOT / "data" / "zones.csv"
STATUS = ROOT / "data" / "status.json"


# Seconds into the run after which the slow same-period steps stop asking for
# more zones. The job is cancelled at 45 minutes, which loses everything, so the
# run stops early and saves what it has; the rest follows on the next run.
SAME_PERIOD_BUDGET = 30 * 60

# The same for ENTSO-E's 30-day prices and generation mix, which come earlier.
LIVE_BUDGET = 25 * 60

# Name of the stored field a same-period price is kept in.
SAME_PERIOD = "wholesale_same_period_usd_mwh"


def same_period_done(row, period):
    """True when the zone already has a same-period price for this half-year.

    A finished half-year's average never changes, so it is fetched once and
    then kept, which saves ENTSO-E's slow six-month queries on every run. A
    country priced as a national average of several zones only counts once
    it has that average, not an older single-zone value."""
    if not row or not row.get(SAME_PERIOD) or row.get(f"{SAME_PERIOD}_as_of") != period:
        return False
    if row.get("zone") in entsoe_eu.NATIONAL_AREAS:
        return entsoe_eu.NATIONAL_LABEL in (row.get(f"{SAME_PERIOD}_source") or "")
    return True


def main():
    started = time.monotonic()
    now = datetime.now(timezone.utc)
    env = os.environ.get
    status = {"run_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "providers": []}
    updates = []

    def record(name, key_name, fn):
        if key_name and not env(key_name):
            status["providers"].append({"name": name, "status": "skipped", "reason": f"{key_name} not set"})
            return
        began = time.monotonic()
        print(f"{name}: started", flush=True)
        try:
            got, errors = fn(env(key_name) if key_name else None)
        except Exception as e:  # a provider must never stop the run
            got, errors = [], [f"{type(e).__name__}: {e}"[:300]]
        # Error text can quote a request URL that carries the key: never publish it.
        errors = [redact(e) for e in errors]
        updates.extend(got)
        print(f"{name}: finished in {time.monotonic() - began:.0f} s", flush=True)
        status["providers"].append({
            "name": name,
            "status": "ok" if not errors else ("partial" if got else "failed"),
            "values": len(got),
            "errors": errors[:20],
        })

    # Lowest priority first: later updates win for the same zone and field.
    start = (now - timedelta(days=180)).strftime("%Y-%m")
    start_year = str(now.year - 4)
    record("Ember", "EMBER_API_KEY", lambda k: ember.run(k, start, start_year))
    record("EIA-930", "EIA_API_KEY", lambda k: eia.run(k, now=now))

    # California and Texas from the grid operators, over EIA-930's figures.
    record("CAISO and ERCOT", None, lambda _: us_iso.run(requests.Session(), now))

    # Demand on the three US interconnections, for the portal's US grid table.
    record("US interconnection demand (EIA-930)", "EIA_API_KEY", lambda k: us_interconnections.run(k, now=now))

    ecb_rates = {}

    def eur_rate():
        if "usd_per_eur" not in status:
            fx_date, rates = fx.reference_rates()
            ecb_rates.update(rates)
            rate = rates["USD"]
            status["usd_per_eur"] = {"rate": rate, "date": fx_date, "source": "European Central Bank"}
        return status["usd_per_eur"]["rate"]

    def run_published(_):
        try:
            eur_rate()
        except Exception:
            pass  # only the prices with their own rate can then be converted
        return published.run(ecb_rates)

    record("Published prices", None, run_published)
    record("Clean power costs", None, lambda _: clean_costs.run())
    stored = {r.get("zone"): r for r in build.read_rows(ZONES.read_text())} if ZONES.exists() else {}
    record("JEPX, EMI and AEMO", None, lambda _: market_months.run(stored, ecb_rates, now))

    def run_energy_charts(_):
        try:
            rate = eur_rate()
        except Exception:
            rate = None  # prices need the rate; the generation mix does not
        got, errors = energy_charts.run(rate, now=now)
        return got, errors + ([] if rate else ["ECB rate unavailable, prices skipped"])

    def run_entsoe(k):
        return entsoe_eu.run(k, eur_rate(), deadline=started + LIVE_BUDGET)

    # Free and keyless: covers Europe without an ENTSO-E key.
    record("Energy-Charts", None, run_energy_charts)
    record("IESO and Hydro-Quebec", None, lambda _: canada.run(now=now))
    record("ICE hub prices (EIA)", None, lambda _: eia_wholesale.run(now=now))

    record("ENTSO-E", "ENTSOE_API_KEY", run_entsoe)

    # Water used to generate the power, from the history the trends page shows.
    # Zones without one keep Ember's latest yearly mix.
    history = ROOT / "data" / "history"
    record("Water history", None, lambda _: water.run(
        mix_zones(read_table(history / "water.csv")), read_table(history / "water.csv"), read_table(history / "water_monthly.csv")))

    # Business tariffs: reported averages, slower than the grid feeds.
    retail_start = (now - timedelta(days=550)).strftime("%Y-%m")
    record("EIA retail prices", "EIA_API_KEY", lambda k: eia_retail.run(k, retail_start))

    # Wholesale prices from the history the trends page shows, over the last 30
    # days and over the months each reported tariff covers.
    record("Price history", None, lambda _: history_prices.run(
        read_table(history / "prices.csv"),
        {u.zone: u.as_of for u in updates if u.field == "tariff_usd_mwh"}, now))

    def run_eurostat(_):
        try:
            rate = eur_rate()
        except Exception:
            rate = None
        got, errors = eurostat.run(rate, f"{now.year - 2}-S1")
        tariff_periods.update({u.zone: u.as_of for u in got})
        return got, errors

    tariff_periods = {}
    record("Eurostat", None, run_eurostat)

    def run_ember_prices(_):
        try:
            rate = eur_rate()
        except Exception:
            rate = None
        return ember_prices.run(rate, tariff_periods, now)

    record("Ember wholesale prices", None, run_ember_prices)

    # The wholesale price over the period each Eurostat tariff covers, so the
    # premium is not distorted by a recent price spike or slump. Zones that
    # already have this half-year's average keep it. ENTSO-E goes first: it
    # publishes every price zone, so countries with several zones get a
    # national average. Energy-Charts, limited to about 2 calls a minute, then
    # fills only the zones ENTSO-E did not. Both stop at the time budget.
    deadline = started + SAME_PERIOD_BUDGET
    entsoe_zones = set()

    def to_fetch():
        return {z: p for z, p in tariff_periods.items()
                if z not in entsoe_zones and not same_period_done(stored.get(z), p)}

    def run_entsoe_same_period(k):
        got, errors = entsoe_eu.same_period_prices(k, to_fetch(), eur_rate(), deadline=deadline)
        entsoe_zones.update(u.zone for u in got)
        return got, errors

    record("ENTSO-E (tariff period)", "ENTSOE_API_KEY", run_entsoe_same_period)

    def run_same_period(_):
        try:
            rate = eur_rate()
        except Exception:
            rate = None
        return energy_charts.same_period_prices(to_fetch(), rate, deadline=deadline)

    record("Energy-Charts (tariff period)", None, run_same_period)
    record("Electricity Maps", "ELECTRICITYMAPS_API_KEY", electricitymaps.run)

    baseline_text = BASELINE.read_text()
    base_cols = next(csv.reader([baseline_text.splitlines()[0]]))
    current_rows = build.read_rows(ZONES.read_text()) if ZONES.exists() else []
    rows, applied = build.merge(build.read_rows(baseline_text), current_rows, updates, now=now)
    ZONES.write_text(build.to_csv(rows, base_cols))

    status["values_applied"] = applied
    status["zones_refreshed"] = sum(
        1 for r in rows if any(r.get(f"{f}_label") not in ("", "sample", "stale") for f in build.TRACKED))
    status["zones_total"] = len(rows)
    STATUS.write_text(json.dumps(status, indent=2) + "\n")
    print(json.dumps({k: v for k, v in status.items() if k != "providers"}))
    for p in status["providers"]:
        print(f"- {p['name']}: {p['status']}", p.get("reason") or f"{p.get('values', 0)} values", *p.get("errors", [])[:3], sep=" | ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
