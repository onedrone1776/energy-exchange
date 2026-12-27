# Energy Exchange

A prototype website and portal that shows how data centers use electricity and water, what they pay compared with wholesale power, and which cleaner, cheaper supply could serve each site. Coverage: North America, EMEA, South America, Africa and Asia-Pacific.

> **Prototype.** Grid values come from named public sources. Most operators publish no capacity per site, so many of the 95 sites' capacities are estimates. Every site figure (energy, cost, water, CO₂, savings) is an estimate. Do not quote them as measurements.

## Pages

| Page | What it shows |
| --- | --- |
| `index.html` | Home: what the project measures and headline totals |
| `portal.html` | Portal: region filter, search, totals, site map with region on/off switches and zoom, power premium by grid zone, top savings, sortable site table, CSV download |
| `calculator.html` | Savings calculator: enter a location, size and power price to estimate yearly cost, energy, water and CO₂, and compare the price of new clean supply. Inputs are kept in the page address, so a result can be shared as a link |
| `trends.html` | Trends and price alerts: daily price, carbon and water history per grid zone, a 7-day outlook, comparison of two zones, current and past price spikes, a personal price alert (kept in the browser) and an RSS alert feed |
| `methodology.html` | How every estimate and the alternative score are calculated |
| `data.html` | Data downloads, field guide and the sources for the live version |
| `registry.html` | World data center registry: every data center and project found in open sources, filterable by status (operating, under construction, planned, proposed or feasibility, cancelled, past), region and source |

## Run it locally

The pages load CSV files, so serve the folder over HTTP rather than opening the files directly:

```bash
python3 -m http.server 8000
# then open http://localhost:8000
```

No build step or package install is needed. D3 v7 is included in `assets/js/`.

## Publish with GitHub Pages

`.github/workflows/pages.yml` deploys the site on every push to `main`. To turn it on, open **Settings → Pages** in this repository and set **Source** to **GitHub Actions**. The site is meant to be public: make the repository public under **Settings → General → Danger Zone → Change visibility** (Pages on a private repository needs a paid GitHub plan).

## Map

The portal map uses an Esri basemap through the [ArcGIS Maps SDK for JavaScript](https://developers.arcgis.com/javascript/latest/) when an ArcGIS API key is set, and otherwise draws its own map from Natural Earth country boundaries.

To switch on the Esri map:

1. Create a free [ArcGIS Location Platform](https://location.arcgis.com/sign-up/) account (the free tier includes 2 million basemap tiles a month).
2. In the developer dashboard, create an API key with the **Basemap styles service** privilege only, and set its allowed referrers to the address the site is served from: `https://internationalenergyexchange.com`.
3. Add it here as the repository secret `ARCGIS_API_KEY`, then run the **Deploy site to GitHub Pages** workflow.

The portal asks Esri whether it accepts the key before it loads any Esri script. If Esri refuses (wrong referrer, expired key), the portal keeps its built-in map and writes the reason to the browser console.

Changing the allowed referrers in ArcGIS invalidates the existing key: regenerate it, update the `ARCGIS_API_KEY` secret, and run the deploy workflow again.

The key ends up in the published page, as with any browser map key, which is why the referrer limit matters.

## Data

| File | Contents |
| --- | --- |
| `data/sites.csv` | 95 major sites: operator, city, grid zone, coordinates, IT capacity (MW), reported fleet PUE and cooling water (`wue_*`) where published |
| `data/zones.csv` | Refreshed by the hourly data job (see Live data). 62 grid zones: wholesale price, business tariff (US$/MWh), carbon intensity (gCO₂/kWh), renewable share, grid water intensity (L/kWh), new solar, wind and hydro or geothermal costs |
| `data/status.json` | Report of the last data run: which providers worked and how many values they refreshed |
| `data/baseline/zone_list.csv` | The grid zones the portal covers, and which have hydro or geothermal supply |
| `data/baseline/clean_power_costs.csv` | Levelized cost of new solar, wind, hydro and geothermal power per zone (IRENA and Berkeley Lab), updated by hand once a year |
| `data/baseline/capacity_factors.csv` | Share of a site's power that new solar, wind, hydro and geothermal can supply: published capacity factors per zone (IRENA and Berkeley Lab), updated by hand once a year |
| `data/baseline/published_prices.csv` | Hand-kept prices for countries without a free price feed, in the currency published, each with its source, period and limits. Edit a line to update a price |
| `data/baseline/us_grid.csv` | For each US zone: grid operator, interconnection, NERC risk ratings and reserve margins, and new supply waiting to connect (Berkeley Lab). Updated by hand when NERC (each season, and yearly) or Berkeley Lab (yearly) publishes |
| `data/us_demand.csv` | Demand on the three US interconnections and at each US grid operator, from EIA-930, refreshed by the hourly data job |
| `data/registry/datacenters.csv` | World registry, rebuilt weekly by `registry.yml` (`python -m pipeline.registry`): one row per facility or project with status, location, operator and capacity where the source gives them, source URL and licence |
| `data/registry/curated.csv` | Hand-added projects that the open datasets miss, mostly cancelled, proposed or in South America; every row needs a public `source_url` |
| `data/registry/duplicates.csv` | Pairs of records confirmed by hand to be one facility. The builder folds the second into the first; general rules in `pipeline/registry.py` handle the rest |
| `data/history/` | Trends since January 2025, refreshed twice a day by `history.yml` (`python -m pipeline.history`; add `--backfill` to rebuild): `prices.csv`, `carbon.csv`, `water.csv` (daily), `carbon_monthly.csv`, `water_monthly.csv` (Ember zones), `recent_mix.csv` (daily generation by fuel in California and Texas, last 40 days, read by the hourly job), `series.json` (source, licence and zones of each series), `alerts.json` and `alerts.xml` (price spikes, as data and as an RSS feed) |
| `data/geo/countries-50m.json` | Country boundaries from Natural Earth 1:50m (public domain), as TopoJSON from the world-atlas package (ISC licence); drawn in the Natural Earth projection |

## Methodology

All logic is in `assets/js/metrics.js`.

- **Energy** (MWh/yr) = IT capacity × utilisation (default 60%) × PUE (reported, else 1.55) × 8,760 hours.
- **Cost** = energy × the zone's business tariff. **Power premium** = (tariff − wholesale) ÷ wholesale.
- **Water** (m³/yr) = IT energy × the operator's published WUE (else 0.36 L/kWh, LBNL's US average) + total energy × the zone's grid water intensity (12-month average of generation mix × Macknick 2012, `pipeline/water.py`).
- **CO₂** = energy × the zone's average carbon intensity.
- **Alternatives**: new solar, new wind, hydro or geothermal where available, and solar plus battery. Each pays the zone's network charge (tariff − wholesale, or 30% of the tariff where that gap is missing or not above zero) on top of its energy price.
- **Score** = 60% cost saving + 20% carbon reduction + 15% water reduction (scaled by water stress) + 5% share supplied.
- **Saving** = energy × share supplied × (tariff − alternative price). The share is a published capacity factor; solar plus battery uses an assumed 60%.

## Sources for the live version

| Region | Sources |
| --- | --- |
| Global | Electricity Maps, Ember API, IEA Energy and AI, PeeringDB, Global Solar Atlas, Global Wind Atlas, IRENA costs, WRI Aqueduct |
| North America | EIA-930 Hourly Grid Monitor, ISO markets (CAISO, ERCOT, PJM, MISO, SPP, NYISO, ISO-NE, IESO, AESO), Canada high-frequency electricity data, LBNL data center reports |
| EMEA | ENTSO-E Transparency Platform, EU data centre database (Energy Efficiency Directive), Eurostat electricity prices, Elexon and NESO (UK) |
| South America | ONS open data (Brazil), CCEE, XM (Colombia), CAMMESA (Argentina), Coordinador Eléctrico Nacional (Chile) |
| Africa | Eskom Data Portal, World Bank Africa Electricity Grids Explorer |

## Live data (phase 1: free sources)

GitHub starts scheduled workflows late and skips many, so `.github/workflows/clock.yml` keeps the time instead: each run starts the updates that are due, waits an hour, then starts the next run. The wait is a 60 minute wait timer on the `hourly-timer` environment (Settings > Environments, branch `main` only), which uses no runner time. Without that timer, updates start only when GitHub's own schedule does.

`.github/workflows/ingest.yml` is started every hour. It runs `python -m pipeline.run`, which:

1. Starts from `data/baseline/zone_list.csv` and the last published `data/zones.csv`.
2. Asks each provider whose key is set for fresh values. A provider without a key is skipped, and a failing provider never stops the run.
3. Writes `data/zones.csv` with a `_source`, `_as_of` and `_label` column for each refreshed field (wholesale price, tariff, carbon intensity, renewable share, grid water, new clean power costs), and `data/status.json` with the run report.
4. A second job commits the files when the zone table changed, then the site is redeployed.

A value that could not be refreshed keeps its last good value. The portal and the data page show which values are live, reported or estimated, and when.

| Provider | Zones | Fields | Key (repository secret) | Cost |
| --- | --- | --- | --- | --- |
| [Ember](https://ember-energy.org/data/api/) | Countries outside the live feeds (Latin America, Africa, Middle East, GB, Mexico) | Carbon intensity, renewable share (monthly) | `EMBER_API_KEY` | Free |
| CAISO and ERCOT (`pipeline/providers/us_iso.py`) | California, Texas | Renewable share (live), carbon intensity (estimated from the mix). Their day-ahead prices come through Price history | None needed | Free |
| [EIA-930](https://www.eia.gov/opendata/register.php) | US balancing authorities; backup for California and Texas | Renewable share (live), carbon intensity (estimated from the mix), demand by interconnection (`data/us_demand.csv`) | `EIA_API_KEY` | Free |
| [Energy-Charts](https://api.energy-charts.info) (Fraunhofer ISE) | Ireland, GB, Netherlands, Germany, France, Sweden, Norway, Spain, Italy | Day-ahead price in US$ (ECB rate) where its licence allows public use, renewable share, carbon (estimated) | None needed | Free, CC BY 4.0: credit energy-charts.info |
| [Ember European prices](https://ember-energy.org/data/european-wholesale-electricity-price-data/) | Austria, Denmark, Finland, Greece, Poland, Portugal | Wholesale price (monthly average) | None needed | Free, CC BY 4.0 |
| Published prices (`data/baseline/published_prices.csv`) | Asia-Pacific, Africa, Middle East, Latin America, Canada, GB, Iceland, Russia, Turkey | Wholesale price, tariff | None needed | Free, updated by hand, checked monthly |
| Clean power costs (`data/baseline/clean_power_costs.csv`) | All | New solar, wind, hydro and geothermal cost | None needed | Free: IRENA and Berkeley Lab |
| JEPX, EMI and AEMO (`pipeline/providers/market_months.py`) | Japan, New Zealand, Australia | Wholesale price (monthly, 12 months in Australia) | None needed | Free with credit; EMI is CC BY 4.0. Their daily prices, for the trends page, are read by `market_days.py` in the history job |
| Price history (`pipeline/providers/history_prices.py`) | California, Texas, Ontario, GB, Brazil; US zones for the tariff's months | Wholesale price | None needed | From `data/history/prices.csv` |
| [ENTSO-E](https://transparency.entsoe.eu) | EU and Nordic bidding zones | Day-ahead price in US$ (ECB rate), renewable share, carbon (estimated) | `ENTSOE_API_KEY` | Free, optional: overrides Energy-Charts when set (request API access by email after registering) |
| [Electricity Maps](https://www.electricitymaps.com/data-portal) | Any zone in `pipeline/config.py` | Live carbon intensity, overrides the free values | `ELECTRICITYMAPS_API_KEY` | Paid, optional upgrade |

Add keys under **Settings → Secrets and variables → Actions → New repository secret**. To upgrade to a paid service later, add its key; no code change is needed for Electricity Maps. Other paid providers go in `pipeline/providers/` and return `Update` records.

Run it yourself:

```sh
pip install -r pipeline/requirements.txt
EIA_API_KEY=... python -m pipeline.run
pip install pytest && python -m pytest tests
```

### How the workflows limit damage

Each data workflow has separate jobs. The first runs the Python code with the API keys but cannot change the repository. The last can commit, but runs no Python packages and takes only the named data files from the first (`.github/scripts/save-data.sh`). The 7-day outlook runs in a job of its own with no keys.

Packages are installed from `pipeline/locks/`, which holds exact versions and checksums, and actions are pinned to a commit.

### Update the Python packages

The `requirements*.txt` files say what is needed; the files in `pipeline/locks/` say exactly what is installed. Nothing updates them automatically, so refresh them now and then, or when GitHub reports a problem. With [uv](https://docs.astral.sh/uv/) installed:

```sh
lock() { uv pip compile --upgrade --generate-hashes --python-version 3.12 --python-platform x86_64-manylinux_2_28 --only-binary :all: "$@"; }
lock pipeline/requirements.txt -o pipeline/locks/data.txt
lock pipeline/requirements-registry.txt -o pipeline/locks/registry.txt
echo pytest | lock pipeline/requirements.txt - -o pipeline/locks/tests.txt
echo torch | lock pipeline/requirements.txt pipeline/requirements-forecast.txt - --torch-backend cpu --emit-index-url -o pipeline/locks/forecast.txt
```

Run the tests, and the outlook's own test (`python -m pipeline.forecast --test`) if its packages changed.

## Next steps

1. Replace the curated site list with a maintained site database.
2. Phase 2: move the data into a database with an API when hourly history, email alerts or user accounts are needed.

## Trends licences

ICE hub prices are republished by EIA with ICE's permission, IESO data is under IESO's website terms, and Hydro-Québec data is CC BY-NC 4.0. Review these three before any commercial use. ERCOT, Elexon (BMRS licence), Energy-Charts, Ember and ONS (CC BY 4.0), EIA-930 (public domain), JEPX, AEMO and EMI (CC BY 4.0) allow reuse with credit. If the site address changes, update `SITE_URL` in `pipeline/config.py`, which sets the links in the alert feed.

## World registry licences

The registry combines OpenStreetMap (ODbL 1.0), Wikidata (CC0), Epoch AI's Frontier Data Centers (Creative Commons Attribution), Data Landscapers' Africa data centres (CC BY 4.0), Data Center Atlas (CC BY 4.0), the Compute Atlas US survey as republished by SueDataCenters.org (CC BY 4.0) and hand-cited reports. All allow commercial use. PeeringDB is not used: its acceptable use policy rules out bulk reuse and commercial use. Two conditions matter if the site is monetised: credit OpenStreetMap, Epoch AI, Data Landscapers, Data Center Atlas, Compute Atlas and SueDataCenters.org wherever the data is shown, and because of the ODbL, anyone you give the registry database to (for example through a paid API or download) must be able to get it under the ODbL too. Selling services or analysis on top of it is fine; locking the OSM-derived database itself behind a proprietary licence is not.
