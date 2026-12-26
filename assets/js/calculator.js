// Savings calculator page. The estimates come from EE.estimate in metrics.js.
(async function () {
  const $ = (id) => document.getElementById(id);
  const A = EE.ASSUMPTIONS;
  const FIELDS = ['mw', 'price', 'util', 'pue', 'wue', 'delivery'];
  const NAMES = { mw: 'IT capacity', price: 'the price', util: 'the share in use', pue: 'PUE', wue: 'WUE', delivery: 'network charges' };
  const FIXED = { mw: 10, util: A.utilisation * 100, pue: A.pueDefault, wue: A.wueOnsite };
  const FIRST_ZONE = 'US-VA';

  let zones;
  try {
    zones = (await EE.loadData()).zones;
  } catch (e) {
    $('answer-title').textContent = 'The data could not be loaded';
    $('answer-text').textContent = 'Please reload the page. If you opened this file directly, serve the folder over HTTP instead.';
    return;
  }

  const byZone = new Map(zones.map((z) => [z.zone, z]));
  EE.REGIONS.forEach((r) => {
    const group = document.createElement('optgroup');
    group.label = r;
    zones.filter((z) => z.region === r).sort((a, b) => a.zone_name.localeCompare(b.zone_name))
      .forEach((z) => group.append(new Option(z.zone_name, z.zone)));
    $('zone').append(group);
  });

  const zone = () => byZone.get($('zone').value);
  const round1 = (v) => Math.round(v * 10) / 10;
  const defaultOf = (f) => (f === 'price' ? +zone().tariff_usd_mwh : f === 'delivery' ? round1(EE.deliveryCharge(zone()).usd_mwh) : FIXED[f]);
  const setDefaults = (fields) => fields.forEach((f) => { $(f).value = defaultOf(f); });

  // The address holds the location and whatever differs from the defaults, so a
  // shared link keeps the visitor's own figures and picks up fresh grid prices.
  const params = new URLSearchParams(location.search);
  $('zone').value = byZone.has(params.get('zone')) ? params.get('zone') : FIRST_ZONE;
  setDefaults(FIELDS);
  FIELDS.forEach((f) => { if (params.has(f)) $(f).value = params.get(f); });
  if (['util', 'pue', 'wue', 'delivery'].some((f) => params.has(f))) $('more').open = true;

  function saveAddress() {
    const u = new URL(location.href);
    u.search = '';
    u.searchParams.set('zone', $('zone').value);
    FIELDS.forEach((f) => { if ($(f).value !== '' && +$(f).value !== defaultOf(f)) u.searchParams.set(f, $(f).value); });
    history.replaceState(null, '', u);
  }

  // The numbers entered, or null when one is missing or out of range.
  function read() {
    const v = {};
    let ok = true;
    FIELDS.forEach((f) => {
      const el = $(f), n = el.valueAsNumber, bad = !(n >= +el.min && n <= +el.max);
      el.setAttribute('aria-invalid', bad);
      $(f + '-err').hidden = !bad;
      if (bad) { ok = false; $(f + '-err').textContent = `Enter a number from ${EE.fmt(+el.min)} to ${EE.fmt(+el.max)}.`; }
      v[f] = n;
    });
    return ok ? v : null;
  }

  // Three significant figures at most: these are estimates.
  const sig = (v) => EE.fmt(v ? +v.toPrecision(3) : 0);
  const signed = (v) => (v < 0 ? '−' : '') + sig(Math.abs(v));
  function money(v) {
    const a = +Math.abs(v).toPrecision(3), sign = v < 0 ? '−' : '';
    if (a >= 1e9) return `${sign}$${sig(a / 1e9)}B`;
    if (a >= 1e6) return `${sign}$${sig(a / 1e6)}M`;
    return `${sign}$${a >= 1e3 ? sig(a / 1e3) + 'k' : sig(a)}`;
  }
  const usd = (v) => '$' + d3.format(',.1f')(v);
  const pct = (v) => +(v * 100).toFixed(1) + '%';

  function answer(z, v, r) {
    const b = r.best;
    if (!b) return [`No option here is cleaner than the grid`, `${z.zone_name}'s grid emits ${z.carbon_g_kwh} g of CO₂ per kWh, already less than new solar, wind or storage over their lifetimes.`];
    // Compared as shown, so a gap that rounds to nothing is not called a saving.
    const gap = round1(v.price) - round1(b.price);
    if (gap > 0) return [`${b.label} could save about ${money(b.saving_usd)} a year`, `It is the cheapest cleaner option in ${z.zone_name}: about ${usd(b.price)} per MWh with network charges, against your ${usd(v.price)}. The saving covers only the ${pct(b.hours)} of your power it can supply by itself.`];
    return ['No cleaner option beats your price', `The closest in ${z.zone_name} is ${b.label.toLowerCase()} at about ${usd(b.price)} per MWh with network charges, ${gap < 0 ? `${usd(-gap)} more than` : 'the same as'} your ${usd(v.price)}.`];
  }

  function fillTable(id, rows) {
    $(id).tBodies[0].replaceChildren(...rows.map((cells) => {
      const tr = document.createElement('tr');
      cells.forEach((c, j) => {
        const td = document.createElement('td');
        if (j === 0 || (id === 'sources' && j === 2)) td.className = 't-left';
        td.textContent = c;
        tr.append(td);
      });
      return tr;
    }));
  }

  function sources(z, v, r) {
    const own = (f, text) => (+$(f).value === defaultOf(f) ? text : 'Your figure');
    const charge = EE.deliveryCharge(z);
    const rows = [
      ['Power price', `${usd(v.price)}/MWh`, own('price', EE.provenance(z, 'tariff_usd_mwh'))],
      ['Network charges, tax and margin', `${usd(v.delivery)}/MWh`, own('delivery', charge.assumed ? `Assumed: ${pct(A.deliveryShare)} of the business tariff` : `Business tariff minus wholesale price${EE.PREMIUM_NOT_COMPARABLE[z.zone] ? ', which cover different periods here' : ''}`)],
      ['Carbon intensity', `${z.carbon_g_kwh} g/kWh`, EE.provenance(z, 'carbon_g_kwh')],
      ['Water for power generation', `${z.grid_water_l_kwh} L/kWh`, EE.provenance(z, 'grid_water_l_kwh')],
      ['Cooling water', `${v.wue} L/kWh`, own('wue', 'Berkeley Lab, US average for 2023')],
      ['PUE', String(v.pue), own('pue', 'Assumed: near the Uptime Institute survey average')],
      ['IT capacity in use', `${v.util}%`, own('util', 'Assumed: typical colocation site')],
      ['New solar', `${usd(+z.solar_ppa_usd_mwh)}/MWh`, EE.provenance(z, 'solar_ppa_usd_mwh')],
      ['New wind', `${usd(+z.wind_ppa_usd_mwh)}/MWh`, EE.provenance(z, 'wind_ppa_usd_mwh')],
      ['Battery, added to solar', `${usd(A.storageAdder)}/MWh`, 'Berkeley Lab, US figure for 2025']
    ];
    if (z.firm_clean) rows.push([`New ${z.firm_clean.toLowerCase()}`, `${usd(+z.firm_clean_usd_mwh)}/MWh`, EE.provenance(z, 'firm_clean_usd_mwh')]);
    r.options.forEach((o) => rows.push([`Share supplied: ${o.label.toLowerCase()}`, pct(o.hours), z.hours[o.key].note]));
    return rows;
  }

  function draw(el, v, options) {
    el.replaceChildren();
    const width = el.clientWidth, rowH = 38, top = 22, left = 128, right = 56;
    const height = top + options.length * rowH + 4;
    const x = d3.scaleLinear([0, d3.max([v.price, ...options.map((o) => o.price)])], [left, width - right]);
    const svg = d3.select(el).append('svg').attr('width', width).attr('height', height).attr('role', 'img')
      .attr('aria-label', `Your price is ${usd(v.price)} per MWh. ` + options.map((o) => `${o.label}: ${usd(o.price)}`).join('. '));
    const tip = document.createElement('div');
    tip.className = 'tip'; tip.hidden = true;
    const place = (e) => {
      const box = el.getBoundingClientRect();
      tip.style.left = Math.max(0, Math.min(e.clientX - box.left + 12, box.width - tip.offsetWidth)) + 'px';
      tip.style.top = e.clientY - box.top + 14 + 'px';
    };
    const g = svg.selectAll('g').data(options).join('g').attr('transform', (d, i) => `translate(0,${top + i * rowH})`);
    const barY = 10, barH = 18;
    g.append('text').attr('class', 'strong').attr('y', barY + 13).text((d) => d.label);
    g.append('rect').attr('x', left).attr('y', barY).attr('height', barH).attr('width', (d) => Math.max(0, x(d.energy) - left)).style('fill', 'var(--c0)');
    // A 2px gap separates the two parts; only the outer end is rounded.
    g.filter((d) => x(d.price) - x(d.energy) > 3).append('path').style('fill', 'var(--axis)').attr('d', (d) => {
      const a = x(d.energy) + 2, b = x(d.price), q = Math.min(4, b - a);
      return `M${a},${barY}H${b - q}q${q},0 ${q},${q}V${barY + barH - q}q0,${q} ${-q},${q}H${a}Z`;
    });
    const line = x(v.price);
    svg.append('line').attr('x1', line).attr('x2', line).attr('y1', top - 2).attr('y2', height).style('stroke', 'var(--fg)').style('stroke-width', 2);
    svg.append('text').attr('class', 'strong').attr('x', line).attr('y', 13).attr('text-anchor', line > width - 90 ? 'end' : 'middle').text(`Yours ${usd(v.price)}`);
    g.append('text').attr('class', 'strong halo').attr('y', barY + 13)
      // Past the line when the bar ends just short of it.
      .attr('x', (d) => { const end = x(d.price) + 7; return line >= x(d.price) - 1 && line < end + 46 ? line + 7 : end; }).text((d) => usd(d.price));
    g.append('rect').attr('width', width).attr('height', rowH).style('fill', 'transparent')
      .on('pointerenter pointerdown', (e, d) => {
        tip.replaceChildren(...[d.label, `Energy ${usd(d.energy)}/MWh`, `Network charges, tax and margin ${usd(v.delivery)}/MWh`, `Total ${usd(d.price)}/MWh`].map((t) => { const row = document.createElement('div'); row.textContent = t; return row; }));
        tip.hidden = false; place(e);
      }).on('pointermove', place).on('pointerleave', () => { tip.hidden = true; });
    el.append(tip);
  }

  function render() {
    const z = zone(), v = read();
    $('copied').textContent = '';
    const cents = +$('price').value / 10;
    $('price-note').textContent = `${cents > 0 ? `That is ${EE.fmt1(cents)}¢ per kWh. ` : ''}${z.tariff_usd_mwh_label === 'estimated' ? 'Estimated' : 'Published'} business price here: ${usd(+z.tariff_usd_mwh)}. Replace it with the price on your bill.`;
    $('delivery-note').textContent = EE.deliveryCharge(z).assumed
      ? `Not known here, so ${pct(A.deliveryShare)} of the business tariff is assumed. New supply pays this too.`
      : 'Part of your price. New supply pays this too.';
    $('results').hidden = !v;
    if (!v) {
      $('answer-title').textContent = 'Check the figures you entered';
      $('answer-text').textContent = `There is a problem with ${FIELDS.filter((f) => $(f).getAttribute('aria-invalid') === 'true').map((f) => NAMES[f]).join(', ')}.`;
      return;
    }
    saveAddress();
    const r = EE.estimate(z, { it_mw: v.mw, utilisation: v.util / 100, pue: v.pue, wue: v.wue, price: v.price, delivery: v.delivery });
    [$('answer-title').textContent, $('answer-text').textContent] = answer(z, v, r);
    const k = { cost: money(r.cost_usd), energy: sig(r.mwh / 1000), water: sig(r.water_onsite_m3 + r.water_grid_m3), co2: sig(r.co2_t) };
    document.querySelectorAll('[data-k]').forEach((el) => { el.textContent = k[el.dataset.k]; });
    $('water-note').textContent = `${sig(r.water_onsite_m3)} cooling, ${sig(r.water_grid_m3)} power generation`;
    draw($('chart'), v, r.options);
    fillTable('options', r.options.map((o) => [o.label, money(o.saving_usd), usd(o.price), pct(o.hours) + (o.key === 'storage' ? '*' : ''), signed(o.co2_saved_t), o.water_saved_m3 == null ? 'n/a' : signed(o.water_saved_m3)]));
    fillTable('sources', sources(z, v, r));
  }

  $('form').addEventListener('submit', (e) => e.preventDefault());
  FIELDS.forEach((f) => $(f).addEventListener('input', render));
  // Prices belong to a place, so a new location starts from its own.
  $('zone').addEventListener('change', () => { setDefaults(['price', 'delivery']); render(); });
  $('reset').addEventListener('click', () => { setDefaults(FIELDS); render(); });
  $('copy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(location.href); $('copied').textContent = 'Link copied'; } catch (e) { $('copied').textContent = 'Copy the address from your browser instead'; }
  });
  let lastW = window.innerWidth;
  window.addEventListener('resize', () => { if (window.innerWidth !== lastW) { lastW = window.innerWidth; render(); } });
  render();
})();
