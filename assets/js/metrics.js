// Shared data loading and estimation logic for the Energy Exchange site.
// The method is documented on methodology.html; keep the two in step.
(function () {
  const ASSUMPTIONS = {
    utilisation: 0.6,          // share of IT capacity in use on average
    pueDefault: 1.55,          // used when an operator publishes no PUE
    wueOnsite: 0.36,           // litres of cooling water per kWh of IT energy, used when an operator publishes no WUE
    weights: { cost: 0.60, carbon: 0.20, water: 0.15, hours: 0.05 },
    storageAdder: 35,          // US$/MWh added to solar for a battery: Berkeley Lab's 2025 US figure without tax credits (35.3)
    deliveryShare: 0.30        // share of the tariff taken as network charges, tax and margin where the wholesale price is unknown; same as DELIVERY_SHARE in pipeline/build.py
  };

  // Zones whose tariff is a national average while the default price covers
  // one price zone, so the premium would mislead. Shown as n/a with this note
  // unless the same-period price is a national average (ENTSO-E key set).
  const PREMIUM_NOT_COMPARABLE = {
    NO: 'Not comparable: the tariff is a Norwegian national average, but open price data covers only the southern NO2 zone.',
    'CA-ON': 'Not comparable: the tariff is for April 2025, but the open wholesale prices only go back to September 2026.',
    TR: 'Not comparable: the tariff is a half-year average, but the only open wholesale price found is for one later month.'
  };
  const NO_WHOLESALE = 'No premium: this zone has no published wholesale market price that the tariff can be compared with.';
  const TARIFF_FROM_WHOLESALE = 'No premium: no large-customer tariff was found for this zone, so its tariff is itself worked out from the wholesale price.';
  const TARIFF_FOLLOWS_WHOLESALE = 'No premium: large customers in Singapore pay the wholesale price plus a fixed network charge, so the tariff shown is worked out from the wholesale price.';
  const hasValue = (v) => v != null && v !== '';
  // The reason a zone's premium is left out, or '' when it can be shown.
  function notComparable(z) {
    if (!hasValue(z.wholesale_usd_mwh)) return NO_WHOLESALE;
    if (/typical delivery share/.test(z.tariff_usd_mwh_source || '')) return TARIFF_FROM_WHOLESALE;
    if (/^USEP \+/.test(z.tariff_usd_mwh_source || '')) return TARIFF_FOLLOWS_WHOLESALE;
    const known = PREMIUM_NOT_COMPARABLE[z.zone];
    return known && !/national average/.test(z.wholesale_same_period_usd_mwh_source || '') ? known : '';
  }
  // Zones whose premium is comparable but needs context to read correctly.
  // Norway's source: Statistics Norway, electricity prices, 3rd quarter 2026
  // (https://www.ssb.no/en/energi-og-industri/energi/statistikk/elektrisitetspriser).
  const PREMIUM_CONTEXT = {
    'US-GA': 'The Southeast has no open wholesale market. The wholesale figure is the hourly cost of the last power plant needed, which Southern Company files with FERC once a year; it covers 2025, while the tariff covers the latest 12 months.',
    NO: 'Likely reason for a negative premium: large Norwegian users buy mostly on fixed and long-term contracts. Statistics Norway reports energy-intensive industry paid 46.3 øre/kWh on average in Q3 2026, against 102.0 øre on spot-linked contracts.'
  };
  const premiumNote = (z) => notComparable(z) || PREMIUM_CONTEXT[z.zone] || '';
  // For every zone, and the only comparison where there is no premium: the
  // tariff against the middle tariff of all the portal's zones.
  const medianTariff = (zones) => d3.median(zones, (z) => +z.tariff_usd_mwh);
  const vsMedian = (z, median) => Math.round((+z.tariff_usd_mwh / median - 1) * 100);
  const vsMedianText = (v) => (v === 0 ? 'equal to the median' : `${Math.abs(v)}% ${v > 0 ? 'above' : 'below'} median`);
  const pctText = (v) => (v == null ? 'n/a' : `${v}%`);

  const REGIONS = ['North America', 'EMEA', 'South America', 'Africa', 'Asia-Pacific'];

  // hours: share of a year's power a plant sized to the site's demand supplies.
  // Solar, wind, hydro and geothermal use published capacity factors per zone
  // (data/baseline/capacity_factors.csv). No published figure was found for solar
  // with a battery of the size priced here, so its share is an assumption.
  const ALTERNATIVES = {
    solar:   { label: 'New solar',          ci: 48, water: 0.004, color: 0 },
    wind:    { label: 'New wind',           ci: 11, water: 0, color: 1 },
    firm:    { label: 'Hydro or geothermal', ci: 24, water: null, color: 2 },
    storage: { label: 'Solar plus battery', ci: 55, water: 0.005, hours: 0.60, color: 3 }
  };

  const base = document.querySelector('meta[name="data-base"]')?.content || 'data/';
  // Cloudflare and browsers keep data files for hours. Each deploy gives this
  // script a new ?v=, so asking for data with the same one always gets the
  // files that were published with the page.
  const version = new URL(document.currentScript.src).search;
  const dataUrl = (path) => path + version;

  async function loadData() {
    const [sites, zones, factors] = await Promise.all([
      d3.csv(dataUrl(base + 'sites.csv')),
      d3.csv(dataUrl(base + 'zones.csv')),
      d3.csv(dataUrl(base + 'baseline/capacity_factors.csv'))
    ]);
    addHours(zones, factors);
    // A zone just added has no figures until the next data run: leave it and its sites out until then.
    const ready = zones.filter((z) => hasValue(z.tariff_usd_mwh) && hasValue(z.carbon_g_kwh) && hasValue(z.grid_water_l_kwh));
    return { sites, zones: ready };
  }

  // Gives each zone its supply shares: z.hours.wind = { share, note }.
  function addHours(zones, factors) {
    const byZone = d3.group(factors, (f) => f.zone);
    zones.forEach((z) => {
      z.hours = { storage: { share: ALTERNATIVES.storage.hours, note: 'Assumed: no published figure found' } };
      (byZone.get(z.zone) || []).forEach((f) => {
        const [kind, area] = f.covers.split(': ');
        z.hours[f.technology] = { share: +f.percent / 100, note: `${f.source} (${area}), ${kind === 'own' ? LABELS.reported : LABELS.estimated}, ${f.period}` };
      });
    });
  }

  // Run report written by the hourly data job; null when it is missing.
  async function loadStatus() {
    try { return await d3.json(dataUrl(base + 'status.json')); } catch (e) { return null; }
  }

  const TRACKED = [
    ['wholesale_usd_mwh', 'Wholesale price'],
    ['tariff_usd_mwh', 'Business tariff'],
    ['carbon_g_kwh', 'Carbon intensity'],
    ['renewable_pct', 'Renewable share'],
    ['grid_water_l_kwh', 'Water per kWh'],
    ['solar_ppa_usd_mwh', 'New solar'],
    ['wind_ppa_usd_mwh', 'New wind'],
    ['firm_clean_usd_mwh', 'Hydro or geothermal']
  ];
  const LABELS = { live: 'Live', reported: 'Reported', estimated: 'Estimated', modelled: 'Modelled', stale: 'Stale (not refreshed for 48 hours)' };

  // First word of each automatic feed's source text; anything else is a hand-kept published price.
  const FEEDS = ['EIA', 'EIA-930', 'ICE', 'Energy-Charts', 'ENTSO-E', 'Ember', 'Eurostat', 'IESO', 'Hydro-Quebec', 'JEPX', 'EMI', 'AEMO', 'CAISO', 'ERCOT', 'FERC', 'Elexon', 'ONS', 'IRENA', 'Berkeley', 'Electricity'];

  // How many zone values are current rather than stale.
  function freshness(zones) {
    let refreshed = 0, total = 0;
    const sources = new Set();
    zones.forEach((z) => TRACKED.forEach(([f]) => {
      if (!hasValue(z[f])) return;
      total++;
      const label = z[f + '_label'];
      if (label && label !== 'stale') {
        refreshed++;
        const name = (z[f + '_source'] || '').split(' ')[0];
        if (name && name !== 'Wholesale') sources.add(FEEDS.includes(name) ? name.replace(/^Electricity$/, 'Electricity Maps').replace(/^Berkeley$/, 'Berkeley Lab') : 'published prices');
      }
    }));
    return { refreshed, total, sources: [...sources].sort() };
  }

  // "2026-12-10T21" or a full timestamp, shown as "2026-12-10 21:00".
  function asOf(v) {
    v = (v || '').slice(0, 16).replace('T', ' ');
    return /\d{4}-\d\d-\d\d \d\d$/.test(v) ? v + ':00' : v;
  }

  // "Ember (monthly), Reported, 2026-09-01" for one zone field.
  function provenance(z, field) {
    if (!hasValue(z[field])) return 'No published value';
    const label = z[field + '_label'];
    if (!label) return 'Source not recorded yet';
    return [z[field + '_source'], LABELS[label] || label, asOf(z[field + '_as_of'])].filter(Boolean).join(', ');
  }

  // Natural Earth 1:50m country boundaries (public domain), as TopoJSON.
  async function loadWorld() {
    const topo = await d3.json(base + 'geo/countries-50m.json');
    const countries = topojson.feature(topo, topo.objects.countries).features
      .filter((f) => f.id !== '010'); // leave out Antarctica
    const borders = topojson.mesh(topo, topo.objects.countries, (a, b) => a !== b);
    return { countries, borders };
  }

  // Network charges, tax and supplier margin per MWh, paid on top of energy
  // whoever generates it: the tariff minus the wholesale price over the same
  // period where it is known, otherwise minus the current wholesale price.
  // Where that gap is missing or not above zero it says nothing about the
  // charge, so a typical share of the tariff stands in for it.
  function deliveryCharge(z) {
    const tariff = +z.tariff_usd_mwh;
    if (hasValue(z.wholesale_usd_mwh)) {
      const gap = tariff - +(z.wholesale_same_period_usd_mwh || z.wholesale_usd_mwh);
      if (gap > 0) return { usd_mwh: gap, assumed: false };
    }
    return { usd_mwh: tariff * ASSUMPTIONS.deliveryShare, assumed: true };
  }

  // New clean supply available in a zone, with its price including delivery and
  // the share of hours it can supply. An option without a share is left out.
  function cleanOptions(z, delivery) {
    const opts = [
      { key: 'solar', label: 'New solar', energy: +z.solar_ppa_usd_mwh },
      { key: 'wind', label: 'New wind', energy: +z.wind_ppa_usd_mwh },
      { key: 'storage', label: 'Solar plus battery', energy: +z.solar_ppa_usd_mwh + ASSUMPTIONS.storageAdder }
    ];
    if (z.firm_clean) opts.push({ key: 'firm', label: z.firm_clean, energy: +z.firm_clean_usd_mwh });
    return opts.filter((o) => z.hours[o.key]).map((o) => ({ ...o, price: o.energy + delivery, hours: z.hours[o.key].share }));
  }

  // The savings calculator: one data center described by the visitor.
  // input: it_mw, utilisation (0 to 1), pue, wue (L/kWh of IT energy),
  // price and delivery (US$/MWh). Yearly results in MWh, US$, m³ and tonnes.
  function estimate(z, input) {
    const ci = +z.carbon_g_kwh, wi = +z.grid_water_l_kwh;
    const itMwh = input.it_mw * input.utilisation * 8760, mwh = itMwh * input.pue;
    const options = cleanOptions(z, input.delivery).map((o) => {
      const alt = ALTERNATIVES[o.key], covered = mwh * o.hours;
      return {
        ...o,
        cleaner: alt.ci < ci,
        // Only on the energy the option can supply itself; the rest is bought as now.
        saving_usd: covered * (input.price - o.price),
        co2_saved_t: covered * (ci - alt.ci) / 1000,
        water_saved_m3: alt.water == null ? null : covered * (wi - alt.water)
      };
    }).sort((a, b) => a.price - b.price);
    return {
      mwh, cost_usd: mwh * input.price,
      // 1 L/kWh is 1 m³/MWh
      water_onsite_m3: itMwh * input.wue, water_grid_m3: mwh * wi,
      co2_t: mwh * ci / 1000,
      options, best: options.find((o) => o.cleaner) || null
    };
  }

  function computeSites(sites, zones, region) {
    const A = ASSUMPTIONS, W = A.weights;
    const byZone = new Map(zones.map((z) => [z.zone, z]));
    const median = medianTariff(zones);
    const r1 = (v) => Math.round(v * 10) / 10;
    const out = [];
    for (const s of sites) {
      const z = byZone.get(s.zone);
      if (!z) continue;
      if (region && z.region !== region) continue;
      const mw = +s.it_mw;
      const pue = s.reported_pue ? +s.reported_pue : A.pueDefault;
      const wholesale = +z.wholesale_usd_mwh, tariff = +z.tariff_usd_mwh;
      const ci = +z.carbon_g_kwh, wi = +z.grid_water_l_kwh;
      // Score from WRI Aqueduct; 0 until a new site has been looked up.
      const stress = +(s.water_stress || 0);
      const itMwh = mw * A.utilisation * 8760;
      const mwh = itMwh * pue;
      // WUE is defined per kWh of IT energy; grid water per kWh of all energy used.
      const wueKnown = s.wue_l_kwh != null && s.wue_l_kwh !== '';
      const wue = wueKnown ? +s.wue_l_kwh : A.wueOnsite;
      const onsite = itMwh * wue / 1000, gridWater = mwh * wi / 1000;
      // The premium compares the tariff with the wholesale price over the same
      // period where it is known; otherwise with the current wholesale price.
      const ref = z.wholesale_same_period_usd_mwh ? +z.wholesale_same_period_usd_mwh : wholesale;
      const opts = cleanOptions(z, deliveryCharge(z).usd_mwh);
      for (const o of opts) {
        const alt = ALTERNATIVES[o.key];
        const altWater = alt.water == null ? wi : alt.water;
        const cs = Math.max(0, (tariff - o.price) / tariff);
        const cr = ci > 0 ? Math.max(0, (ci - alt.ci) / ci) : 0;
        const wr = wi > 0 ? Math.max(0, (wi - altWater) / wi) * (0.5 + stress / 10) : 0;
        o.score = 100 * (W.cost * cs + W.carbon * cr + W.water * wr + W.hours * o.hours);
      }
      const best = opts.reduce((a, b) => (b.score > a.score ? b : a));
      out.push({
        site_id: s.site_id, site: s.site, operator: s.operator, city: s.city,
        zone: s.zone, zone_name: z.zone_name, region: z.region,
        lat: +s.lat, lon: +s.lon, it_mw: mw, pue,
        capacity_basis: s.capacity_basis || 'estimate', capacity_source: s.capacity_source || '',
        pue_reported: Boolean(s.reported_pue),
        energy_gwh: r1(mwh / 1000),
        cost_musd: r1(mwh * tariff / 1e6),
        premium_pct: notComparable(z) ? null : Math.round((tariff - ref) / ref * 100),
        premium_note: premiumNote(z), tariff_vs_median_pct: vsMedian(z, median),
        water_km3: Math.round(onsite + gridWater),
        water_onsite_km3: r1(onsite), water_grid_km3: r1(gridWater),
        wue_l_kwh: wue, wue_basis: wueKnown ? s.wue_basis : 'default', wue_source: s.wue_source || '',
        grid_water_l_kwh: wi, grid_water_source: provenance(z, 'grid_water_l_kwh'),
        co2_kt: r1(mwh * ci / 1e6),
        water_stress: stress, water_stress_source: s.water_stress ? 'WRI Aqueduct 4.0' : 'Not looked up yet',
        best_alt: best.label, best_key: best.key,
        alt_price: Math.round(best.price),
        // Only on the power the option can supply itself, as in the calculator.
        alt_hours_pct: Math.round(best.hours * 100),
        saving_musd: r1(mwh * best.hours * (tariff - best.price) / 1e6),
        score: Math.round(best.score)
      });
    }
    return out;
  }

  function totals(rows) {
    const sum = (k) => d3.sum(rows, (d) => d[k]);
    const energy = sum('energy_gwh');
    return {
      sites: rows.length,
      it_mw: Math.round(sum('it_mw')),
      energy_twh: Math.round(energy / 100) / 10,
      cost_musd: Math.round(sum('cost_musd')),
      // energy-weighted, over the sites whose premium is comparable
      premium_pct: (() => {
        const ok = rows.filter((d) => d.premium_pct != null);
        const e = d3.sum(ok, (d) => d.energy_gwh);
        return e ? Math.round(d3.sum(ok, (d) => d.premium_pct * d.energy_gwh) / e) : null;
      })(),
      water_mm3: Math.round(sum('water_km3') / 100) / 10,
      co2_mt: Math.round(sum('co2_kt') / 100) / 10,
      saving_musd: Math.round(d3.sum(rows, (d) => Math.max(0, d.saving_musd)))
    };
  }

  function zonePremium(rows, zones) {
    const used = new Set(rows.map((d) => d.zone)), median = medianTariff(zones);
    return zones.filter((z) => used.has(z.zone)).map((z) => {
      const same = Boolean(z.wholesale_same_period_usd_mwh);
      const w = same ? +z.wholesale_same_period_usd_mwh : hasValue(z.wholesale_usd_mwh) ? +z.wholesale_usd_mwh : null, t = +z.tariff_usd_mwh;
      return { zone: z.zone, zone_name: z.zone_name, region: z.region, wholesale: w, tariff: t, premium_pct: notComparable(z) ? null : Math.round((t - w) / w * 100), premium_note: premiumNote(z), vs_median_pct: vsMedian(z, median), median: Math.round(median), wholesale_note: provenance(z, same ? 'wholesale_same_period_usd_mwh' : 'wholesale_usd_mwh'), tariff_note: provenance(z, 'tariff_usd_mwh') };
    }).sort((a, b) => (b.premium_pct ?? -Infinity) - (a.premium_pct ?? -Infinity));
  }

  const color = (i) => getComputedStyle(document.documentElement).getPropertyValue('--c' + i).trim();
  const fmt = d3.format(',');
  const fmt1 = d3.format(',.1f');

  // Names of the open sources behind the world registry.
  const REGISTRY_SOURCES = { osm: 'OpenStreetMap', wikidata: 'Wikidata', epoch: 'Epoch AI', africa: 'Data Landscapers', dcatlas: 'Data Center Atlas', compute: 'Compute Atlas', curated: 'Cited report' };

  // What a registry record's status means, in the order legends list them. Colours are --st-<status> in site.css.
  const REGISTRY_STATUSES = {
    operating: 'Operating', under_construction: 'Under construction', planned: 'Planned',
    proposed: 'Proposed or feasibility study', cancelled: 'Cancelled', decommissioned: 'Past (closed or demolished)'
  };
  const statusColor = (s) => getComputedStyle(document.documentElement).getPropertyValue('--st-' + s).trim() || '#888';

  window.EE = { addHours, deliveryCharge, estimate, REGISTRY_SOURCES, REGISTRY_STATUSES, statusColor, dataUrl, PREMIUM_NOT_COMPARABLE, pctText, vsMedianText, TRACKED, LABELS, loadStatus, freshness, provenance, ASSUMPTIONS, REGIONS, ALTERNATIVES, loadData, loadWorld, computeSites, totals, zonePremium, color, fmt, fmt1 };
})();
