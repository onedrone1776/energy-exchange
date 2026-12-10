# Energy Exchange

A prototype website and portal that shows how data centers use electricity and water, what they pay compared with wholesale power, and which cleaner, cheaper supply could serve each site. Coverage: North America, EMEA, South America and Africa.

> **Prototype data.** The 50 sites, their capacities and the grid zone prices in `data/` are approximate sample values put together for this prototype. Every site figure (energy, cost, water, CO₂, savings) is an estimate. Do not quote them as measurements.

## Pages

| Page | What it shows |
| --- | --- |
| `index.html` | Home: what the project measures and headline totals |
| `portal.html` | Portal: region filter, search, totals, site map, power premium by grid zone, top savings, sortable site table, CSV download |
| `methodology.html` | How every estimate and the alternative score are calculated |
| `data.html` | Data downloads, field guide and the sources for the live version |

## Run it locally

The pages load CSV files, so serve the folder over HTTP rather than opening the files directly:

```bash
python3 -m http.server 8000
# then open http://localhost:8000
```

No build step or package install is needed. D3 v7 is included in `assets/js/`.

## Publish with GitHub Pages

`.github/workflows/pages.yml` deploys the site on every push to `main`. To turn it on, open **Settings → Pages** in this repository and set **Source** to **GitHub Actions**. GitHub Pages on a private repository needs a paid GitHub plan; on a free plan, make the repository public first.

## Data

| File | Contents |
| --- | --- |
| `data/sites.csv` | 50 sample sites: operator, city, grid zone, coordinates, IT capacity (MW), reported fleet PUE where published |
| `data/zones.csv` | 31 grid zones: wholesale price, business tariff (US$/MWh), carbon intensity (gCO₂/kWh), renewable share, grid water intensity (L/kWh), water stress (0 to 5), new solar, wind and hydro or geothermal costs |
| `data/basemap.csv` | Hand-simplified continent outlines for the map background |

## Methodology

All logic is in `assets/js/metrics.js`.

- **Energy** (MWh/yr) = IT capacity × utilisation (default 60%) × PUE (reported, else 1.55) × 8,760 hours.
- **Cost** = energy × the zone's business tariff. **Power premium** = (tariff − wholesale) ÷ wholesale.
- **Water** (m³/yr) = energy × (1.9 L/kWh on site + the zone's grid water intensity).
- **CO₂** = energy × the zone's average carbon intensity.
- **Alternatives**: solar PPA, wind PPA, hydro or geothermal where available, and solar plus battery. Each pays the zone's network charge (tariff − wholesale) on top of its energy price.
- **Score** = 60% cost saving + 20% carbon reduction + 15% water reduction (scaled by water stress) + 5% share of hours supplied.

## Sources for the live version

| Region | Sources |
| --- | --- |
| Global | Electricity Maps, Ember API, IEA Energy and AI, PeeringDB, Global Solar Atlas, Global Wind Atlas, IRENA costs, WRI Aqueduct |
| North America | EIA-930 Hourly Grid Monitor, ISO markets (CAISO, ERCOT, PJM, MISO, SPP, NYISO, ISO-NE, IESO, AESO), Canada high-frequency electricity data, LBNL data center reports |
| EMEA | ENTSO-E Transparency Platform, EU data centre database (Energy Efficiency Directive), Eurostat electricity prices, Elexon and NESO (UK) |
| South America | ONS open data (Brazil), CCEE, XM (Colombia), CAMMESA (Argentina), Coordinador Eléctrico Nacional (Chile) |
| Africa | Eskom Data Portal, World Bank Africa Electricity Grids Explorer |

## Next steps

1. Replace the sample site list with a maintained site database.
2. Add scheduled jobs that pull live grid prices and carbon intensity into `data/`.
