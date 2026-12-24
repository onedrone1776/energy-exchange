// The hand-kept price list. Separate from the rest so neither waits on the other.
(async function () {
  const body = document.getElementById('published-rows');
  let rows;
  try { rows = await d3.csv(EE.dataUrl('data/baseline/published_prices.csv')); } catch (e) { return; }
  const zones = new Map((await d3.csv(EE.dataUrl('data/baseline/zone_list.csv')).catch(() => [])).map((z) => [z.zone, z.zone_name]));
  rows.forEach((r) => {
    const tr = document.createElement('tr'), link = document.createElement('a');
    link.href = r.source_url;
    link.textContent = r.source;
    const kind = { tariff_usd_mwh: 'tariff', wholesale_usd_mwh: 'wholesale', wholesale_same_period_usd_mwh: "wholesale in the tariff's period" }[r.field];
    [zones.get(r.zone) || r.zone, `${d3.format(',')(+r.value_per_mwh)} ${r.currency}/MWh, ${kind}`, link, r.as_of, r.note].forEach((v) => {
      const td = document.createElement('td');
      td.className = 't-left';
      td.append(v);
      tr.append(td);
    });
    body.append(tr);
  });
})();

// Data page: latest run of the hourly data job and the source of every grid value.
(async function () {
  const summary = document.getElementById('run-summary');
  let data, status;
  try {
    [data, status] = await Promise.all([EE.loadData(), EE.loadStatus()]);
  } catch (e) {
    summary.textContent = 'The data could not be loaded. Serve the folder over HTTP to see it.';
    return;
  }
  const f = EE.freshness(data.zones);
  const run = status && status.run_at ? new Date(status.run_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : null;
  summary.textContent = (run ? `Last data run ${run}. ` : 'The data job has not run yet. ') +
    `${f.refreshed} of ${f.total} grid values come from public sources${f.refreshed < f.total ? '; the rest have not refreshed lately' : ''}.`;

  const box = document.getElementById('providers');
  const words = { ok: 'Working', partial: 'Partly working', failed: 'Failed', skipped: 'Not set up' };
  (status ? status.providers : []).forEach((p) => {
    const card = document.createElement('div');
    card.className = 'card';
    const h = document.createElement('h3');
    h.textContent = p.name;
    const s = document.createElement('p');
    s.className = 'sub';
    s.textContent = p.status === 'skipped'
      ? `${words.skipped}: add the ${p.reason.split(' ')[0]} secret to switch it on.` + (p.name === 'Electricity Maps' ? ' Optional paid upgrade.' : ' Free key.')
      : `${words[p.status] || p.status}: ${p.values || 0} values` + (p.errors && p.errors.length ? `, ${p.errors.length} errors` : '');
    card.append(h, s);
    box.append(card);
  });

  const units = { wholesale_usd_mwh: (v) => `$${v}/MWh`, tariff_usd_mwh: (v) => `$${v}/MWh`, carbon_g_kwh: (v) => `${v} g/kWh`, renewable_pct: (v) => `${v}%`, grid_water_l_kwh: (v) => `${v} L/kWh`, solar_ppa_usd_mwh: (v) => `$${v}/MWh`, wind_ppa_usd_mwh: (v) => `$${v}/MWh`, firm_clean_usd_mwh: (v) => `$${v}/MWh` };
  const cell = (text, sub) => {
    const td = document.createElement('td');
    td.className = 't-left';
    td.textContent = text;
    if (sub) {
      const s = document.createElement('div');
      s.className = 'sub';
      s.style.margin = '2px 0 0';
      s.textContent = sub;
      td.append(s);
    }
    return td;
  };
  const body = document.getElementById('fresh-rows');
  data.zones.forEach((z) => {
    const tr = document.createElement('tr');
    tr.append(cell(z.zone_name), cell(z.region));
    EE.TRACKED.forEach(([field]) => tr.append(cell(z[field] ? units[field](z[field]) : '—', EE.provenance(z, field))));
    body.append(tr);
  });
})();
