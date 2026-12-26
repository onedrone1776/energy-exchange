"""The savings calculator's figures, by running assets/js/metrics.js in Node."""
import csv
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="needs Node")

RUN = """
const fs = require('fs'), vm = require('vm');
const root = process.argv[1];
global.window = global;
global.document = { querySelector: () => null, currentScript: { src: 'http://localhost/metrics.js' } };
global.d3 = require(root + '/assets/js/d3.v7.min.js');
vm.runInThisContext(fs.readFileSync(root + '/assets/js/metrics.js', 'utf8'));
const read = (f) => d3.csvParse(fs.readFileSync(root + '/data/' + f, 'utf8'));
const zones = read('zones.csv'), sites = read('sites.csv');
EE.addHours(zones, read('baseline/capacity_factors.csv'));
"""


def js(expr):
    out = subprocess.run(["node", "-e", RUN + f"console.log(JSON.stringify({expr}))", str(ROOT)],
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


ZONE = ("{ zone: 'X', tariff_usd_mwh: '100', wholesale_usd_mwh: '70', wholesale_same_period_usd_mwh: '80', carbon_g_kwh: '400',"
        " grid_water_l_kwh: '1', solar_ppa_usd_mwh: '60', wind_ppa_usd_mwh: '50', firm_clean: 'Hydro', firm_clean_usd_mwh: '90',"
        " hours: { solar: { share: 0.25 }, wind: { share: 0.35 }, firm: { share: 0.9 }, storage: { share: 0.6 } } }")
INPUT = "{ it_mw: 10, utilisation: 0.5, pue: 1.2, wue: 0.5, price: 100, delivery: 20 }"


def test_estimate_by_hand():
    r = js(f"EE.estimate({ZONE}, {INPUT})")
    assert r["mwh"] == pytest.approx(52560)            # 10 MW x 0.5 x 8760 h x 1.2
    assert r["cost_usd"] == pytest.approx(5256000)
    assert r["water_onsite_m3"] == pytest.approx(21900)  # per kWh of IT energy
    assert r["water_grid_m3"] == pytest.approx(52560)    # per kWh of all energy
    assert r["co2_t"] == pytest.approx(21024)
    assert [(o["key"], o["price"]) for o in r["options"]] == [("wind", 70), ("solar", 80), ("firm", 110), ("storage", 115)]
    wind = r["best"]
    assert wind["key"] == "wind"
    assert wind["saving_usd"] == pytest.approx(52560 * 0.35 * 30)  # only the share wind supplies
    assert wind["co2_saved_t"] == pytest.approx(52560 * 0.35 * 389 / 1000)
    assert wind["water_saved_m3"] == pytest.approx(52560 * 0.35)
    assert r["options"][2]["water_saved_m3"] is None


def test_best_must_be_cleaner_than_the_grid():
    assert js(f"EE.estimate({{ ...{ZONE}, carbon_g_kwh: '30', wind_ppa_usd_mwh: '65' }}, {INPUT})")["best"]["key"] == "wind"
    assert js(f"EE.estimate({{ ...{ZONE}, carbon_g_kwh: '5' }}, {INPUT})")["best"] is None


def test_delivery_charge():
    assert js(f"EE.deliveryCharge({ZONE})") == {"usd_mwh": 20, "assumed": False}
    for change in ("wholesale_usd_mwh: '', wholesale_same_period_usd_mwh: ''", "wholesale_same_period_usd_mwh: '140'"):
        assert js(f"EE.deliveryCharge({{ ...{ZONE}, {change} }})") == {"usd_mwh": 30, "assumed": True}


def test_every_zone_gives_numbers_and_matches_the_portal():
    """Same energy, cost, alternative price and saving as the portal for the same inputs."""
    rows = js("""EE.computeSites(sites, zones, '').map((p) => {
      const z = zones.find((q) => q.zone === p.zone);
      const e = EE.estimate(z, { it_mw: p.it_mw, utilisation: EE.ASSUMPTIONS.utilisation, pue: p.pue, wue: p.wue_l_kwh, price: +z.tariff_usd_mwh, delivery: EE.deliveryCharge(z).usd_mwh });
      return { p, e, alt: e.options.find((o) => o.key === p.best_key) };
    })""")
    assert len(rows) > 90
    for r in rows:
        p, e = r["p"], r["e"]
        assert e["mwh"] / 1000 == pytest.approx(p["energy_gwh"], abs=0.051)
        assert e["cost_usd"] / 1e6 == pytest.approx(p["cost_musd"], abs=0.051)
        assert (e["water_onsite_m3"] + e["water_grid_m3"]) / 1000 == pytest.approx(p["water_km3"], abs=0.51)
        assert r["alt"]["price"] == pytest.approx(p["alt_price"], abs=0.51)
        assert r["alt"]["saving_usd"] / 1e6 == pytest.approx(p["saving_musd"], abs=0.051)
        assert all(isinstance(o["saving_usd"], (int, float)) for o in e["options"])


def test_every_option_has_a_published_share():
    """One capacity factor for each new-build cost, with a source."""
    def rows(name):
        with open(ROOT / "data" / "baseline" / name, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    factors = rows("capacity_factors.csv")
    keys = [(r["zone"], r["technology"]) for r in factors]
    assert len(keys) == len(set(keys))
    assert set(keys) == {(r["zone"], r["technology"]) for r in rows("clean_power_costs.csv")}
    for r in factors:
        assert 10 <= float(r["percent"]) <= 90
        assert r["covers"].split(": ")[0] in ("own", "region")
        assert r["source_url"].startswith("https://") and r["source"] and r["period"]
