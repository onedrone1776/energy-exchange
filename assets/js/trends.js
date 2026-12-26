// Trends page: price, carbon and water history per grid zone, and price alerts.
// The data comes from data/history/, written by pipeline/history.py.
(async function () {
  const $ = (id) => document.getElementById(id);
  const DAY = 864e5;
  const METRICS = {
    price: { table: 'prices', unit: 'US$/MWh', fmt: (v) => (v < 0 ? '−$' : '$') + d3.format(',.0f')(Math.abs(v)), none: 'No free public price history covers this zone yet.' },
    carbon: { table: 'carbon', unit: 'gCO₂e/kWh', fmt: d3.format(',.0f'), none: 'No carbon history for this zone yet.' },
    water: { table: 'water', unit: 'L/kWh', fmt: d3.format(',.2f'), none: 'No water history for this zone yet.' }
  };

  let zones, info, alertDoc, outlookDoc;
  const tables = {};
  try {
    const names = ['prices', 'carbon', 'water', 'carbon_monthly', 'water_monthly'];
    const [z, s, a, o, ...t] = await Promise.all([
      d3.csv(EE.dataUrl('data/zones.csv')), d3.json(EE.dataUrl('data/history/series.json')), d3.json(EE.dataUrl('data/history/alerts.json')),
      d3.json(EE.dataUrl('data/history/outlook.json')).catch(() => null),
      ...names.map((n) => d3.csv(EE.dataUrl(`data/history/${n}.csv`)))
    ]);
    info = s; alertDoc = a; outlookDoc = o;
    const seen = new Set();
    zones = z.filter((d) => EE.REGIONS.includes(d.region) && !seen.has(d.zone) && seen.add(d.zone));
    names.forEach((n, i) => { tables[n] = t[i]; });
  } catch (e) {
    $('takeaway').textContent = 'The trend data could not be loaded. If you opened this file directly, serve the folder over HTTP instead.';
    $('takeaway').className = 'lead error';
    return;
  }
  const zoneName = new Map(zones.map((z) => [z.zone, z.zone_name]));
  const parse = d3.utcParse('%Y-%m-%d');
  const dayText = d3.utcFormat('%-d %b %Y'), monthText = d3.utcFormat('%b %Y'), shortDay = d3.utcFormat('%-d %b');

  // [{ t: Date, v: number }] for one zone and metric, or null when there is none.
  const cache = new Map();
  function points(metric, zone) {
    const key = metric + '|' + zone;
    if (cache.has(key)) return cache.get(key);
    const meta = info[metric].zones[zone];
    let out = null;
    if (meta) {
      const table = tables[METRICS[metric].table + (meta.every === 'month' ? '_monthly' : '')];
      out = table.filter((r) => r[meta.series] !== '' && r[meta.series] != null)
        .map((r) => ({ t: parse(meta.every === 'month' ? r.date + '-01' : r.date), v: +r[meta.series] }));
      if (!out.length) out = null;
    }
    cache.set(key, out);
    return out;
  }
  const isMonthly = (metric, zone) => info[metric].zones[zone]?.every === 'month';

  // The 7-day outlook for one zone, or null. It must start right after the last
  // value on the chart: an outlook made before newer data came in is not shown.
  function outlook(metric, zone) {
    const meta = info[metric].zones[zone], got = meta && meta.every === 'day' && outlookDoc?.[metric]?.[meta.series];
    const last = metric === 'price' ? info.price.series[meta.series].last : meta?.last;
    if (!got || got.after !== last) return null;
    return got.days.map((d) => ({ t: parse(d.date), v: d.mid, low: d.low, high: d.high }));
  }

  // The median of the 30 days before the last point: the same rule as the alerts.
  function usual(pts, i = pts.length - 1) {
    const before = pts.filter((p) => p.t < pts[i].t && p.t >= +pts[i].t - 30 * DAY);
    return before.length >= 15 ? d3.median(before, (p) => p.v) : null;
  }

  // ---- Personal price alerts, kept in this browser only
  const store = {
    all() { try { return JSON.parse(localStorage.getItem('ee-price-alerts')) || {}; } catch (e) { return {}; } },
    set(zone, price) {
      const a = this.all();
      if (price) a[zone] = price; else delete a[zone];
      try { localStorage.setItem('ee-price-alerts', JSON.stringify(a)); return true; } catch (e) { return false; }
    }
  };

  // ---- State and controls
  const params = new URLSearchParams(location.search);
  const has = (z) => zoneName.has(z);
  const state = {
    zone: has(params.get('zone')) ? params.get('zone') : (info.price.zones.DE ? 'DE' : zones[0].zone),
    compare: has(params.get('compare')) ? params.get('compare') : '',
    range: ['30', '90', '365', '0'].includes(params.get('range')) ? params.get('range') : '365'
  };
  function fillZones(sel) {
    EE.REGIONS.forEach((r) => {
      const g = document.createElement('optgroup');
      g.label = r;
      zones.filter((z) => z.region === r).forEach((z) => g.append(new Option(z.zone_name + (info.price.zones[z.zone] ? '' : ' (carbon and water only)'), z.zone)));
      sel.append(g);
    });
  }
  $('compare').append(new Option('Nothing', ''));
  fillZones($('zone')); fillZones($('compare'));
  for (const k of ['zone', 'compare', 'range']) $(k).addEventListener('change', () => { state[k] = $(k).value; update(); });
  function choose(zone) { state.zone = zone; update(); $('controls').scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); }

  const shown = () => [state.zone, state.compare].filter((z, i, a) => z && a.indexOf(z) === i);
  const el = (tag, text, cls) => { const e = document.createElement(tag); if (text != null) e.textContent = text; if (cls) e.className = cls; return e; };

  // First day shown. Monthly series need at least a year to show a trend.
  function from(monthly) {
    if (state.range === '0') return parse(d3.min(Object.values(info.price.series).map((s) => s.first)) || '2025-01-01');
    return new Date(Date.now() - (monthly ? Math.max(365, +state.range) : +state.range) * DAY);
  }

  // ---- Line chart with a crosshair that lists every series
  function drawLines(box, metric, zs, runs, target) {
    box.replaceChildren();
    const M = METRICS[metric];
    const anyDaily = zs.some((z) => !isMonthly(metric, z));
    const start = from(!anyDaily);
    const series = zs.map((z) => ({
      zone: z, name: zoneName.get(z), color: `var(--c${z === state.zone ? 0 : 1})`, monthly: isMonthly(metric, z),
      pts: (points(metric, z) || []).filter((p) => p.t >= start), next: outlook(metric, z) || []
    })).filter((s) => s.pts.length);
    if (!series.length) { box.append(el('p', zs.some((z) => points(metric, z)) ? 'No values in this period. Choose a longer one.' : M.none, 'empty')); return; }

    const width = box.clientWidth || 600, height = metric === 'price' ? 320 : 240;
    const m = { t: 14, r: 14, b: 26, l: 46 };
    const all = series.flatMap((s) => [...s.pts, ...s.next]);
    const x = d3.scaleUtc().domain([start, Math.max(Date.now(), +d3.max(all, (p) => p.t))]).range([m.l, width - m.r]);
    const hi = d3.max(all, (p) => p.high ?? p.v);
    // Round only the top of the scale, so a brief negative price does not open a large empty band below zero.
    const top = d3.nice(0, Math.max(target && target < hi * 2 ? target * 1.05 : 0, hi) || 1, 5)[1];
    const y = d3.scaleLinear().domain([Math.min(0, d3.min(all, (p) => p.low ?? p.v) * 1.1), top]).range([height - m.b, m.t]);
    const svg = d3.select(box).append('svg').attr('width', width).attr('height', height).attr('tabindex', 0).attr('role', 'img')
      .attr('aria-label', `${series.map((s) => s.name).join(' and ')}: ${metric} in ${M.unit}, ${dayText(d3.min(all, (p) => p.t))} to ${dayText(d3.max(all, (p) => p.t))}. Use the arrow keys to read values.`);

    svg.append('g').selectAll('line').data(y.ticks(5)).join('line').attr('x1', m.l).attr('x2', width - m.r).attr('y1', y).attr('y2', y).style('stroke', (d) => d === 0 ? 'var(--axis)' : 'var(--grid)');
    svg.append('g').selectAll('text').data(y.ticks(5)).join('text').attr('x', m.l - 8).attr('y', (d) => y(d) + 4).attr('text-anchor', 'end').text((d) => metric === 'water' ? d3.format('.1f')(d) : M.fmt(d));
    const ticks = x.ticks(Math.max(2, Math.floor(width / 100)));
    const tickText = x.domain()[1] - x.domain()[0] > 120 * DAY ? monthText : d3.utcFormat('%-d %b');
    svg.append('g').selectAll('text').data(ticks).join('text').attr('x', x).attr('y', height - 6).attr('text-anchor', 'middle')
      .text(tickText).filter((d) => x(d) < m.l + 10 || x(d) > width - 28).remove();

    if (target && target <= y.domain()[1]) {
      svg.append('line').attr('x1', m.l).attr('x2', width - m.r).attr('y1', y(target)).attr('y2', y(target)).style('stroke', 'var(--muted)').style('stroke-width', 1.5).style('stroke-dasharray', '6 4');
    }
    for (const s of series) {
      // Break the line where data is missing instead of drawing across the gap.
      const gap = (s.monthly ? 70 : 6) * DAY;
      const parts = [];
      s.pts.forEach((p, i) => { if (!i || p.t - s.pts[i - 1].t > gap) parts.push([]); parts[parts.length - 1].push(p); });
      const line = d3.line().x((p) => x(p.t)).y((p) => y(p.v));
      svg.append('g').selectAll('path').data(parts).join('path').attr('d', line)
        .style('fill', 'none').style('stroke', s.color).style('stroke-width', 2).style('stroke-linejoin', 'round').style('stroke-linecap', 'round');
      if (s.next.length) {
        // Dashed from the last real value on, with the likely range shaded.
        const last = s.pts[s.pts.length - 1], ahead = [{ ...last, low: last.v, high: last.v }, ...s.next];
        svg.append('path').attr('class', 'outlook-range').attr('d', d3.area().x((p) => x(p.t)).y0((p) => y(p.low)).y1((p) => y(p.high))(ahead)).style('fill', s.color).style('opacity', .18);
        svg.append('path').attr('class', 'outlook-line').attr('d', line(ahead)).style('fill', 'none').style('stroke', s.color).style('stroke-width', 2).style('stroke-dasharray', '4 3');
      }
      if (s.monthly || s.pts.length === 1) svg.append('g').selectAll('circle').data(s.pts).join('circle').attr('cx', (p) => x(p.t)).attr('cy', (p) => y(p.v)).attr('r', 4).style('fill', s.color).style('stroke', 'var(--panel)').style('stroke-width', 2);
    }
    if (runs) {
      svg.append('g').selectAll('circle').data(runs.map((r) => ({ r, t: parse(r.peak_day) })).filter((d) => d.t >= start)).join('circle')
        .attr('cx', (d) => x(d.t)).attr('cy', (d) => y(d.r.peak_usd_mwh)).attr('r', 5).style('fill', 'var(--bad)').style('stroke', 'var(--panel)').style('stroke-width', 2);
    }

    zs.filter((z) => points(metric, z) && !series.some((s) => s.zone === z)).forEach((z) =>
      box.append(el('p', `${zoneName.get(z)} has no values in this period. Choose a longer one.`, 'sub')));

    if (target && target <= y.domain()[1]) {
      svg.append('text').attr('class', 'strong halo').attr('x', m.l + 6).attr('y', y(target) - 5).text(`Your alert ${M.fmt(target)}`);
    }

    // Crosshair and tooltip, by pointer or arrow keys
    const stops = [...new Set(all.map((p) => +p.t))].sort(d3.ascending);
    const cross = svg.append('g').style('display', 'none').style('pointer-events', 'none');
    const rule = cross.append('line').attr('y1', m.t).attr('y2', height - m.b).style('stroke', 'var(--axis)');
    const dots = cross.selectAll('circle').data(series).join('circle').attr('r', 4).style('fill', (s) => s.color).style('stroke', 'var(--panel)').style('stroke-width', 2);
    const tip = el('div', null, 'tip'); tip.hidden = true; box.append(tip);
    let at = -1;
    function show(i) {
      at = Math.max(0, Math.min(stops.length - 1, i));
      const t = stops[at], px = x(t);
      cross.style('display', null); rule.attr('x1', px).attr('x2', px);
      const values = series.map((s) => [...s.pts, ...s.next].find((p) => s.monthly ? monthText(p.t) === monthText(t) : +p.t === t));
      dots.style('display', (s, k) => values[k] ? null : 'none').attr('cx', (s, k) => values[k] ? x(values[k].t) : 0).attr('cy', (s, k) => values[k] ? y(values[k].v) : 0);
      const rows = series.map((s, k) => {
        const row = el('div', null, 'row'), key = el('i', null, 'key');
        key.style.background = s.color;
        row.append(key, el('b', values[k] ? `${M.fmt(values[k].v)}` : 'No value'),
          el('span', s.name + (s.monthly ? ' (month)' : '') + (values[k]?.high != null ? `, outlook (${M.fmt(values[k].low)} to ${M.fmt(values[k].high)})` : ''), 'm'));
        return row;
      });
      const run = runs?.find((r) => +parse(r.peak_day) === t);
      if (run) rows.push(el('div', `${run.level === 'severe' ? 'Severe spike' : 'Spike'}: usual price ${M.fmt(run.usual_usd_mwh)}`));
      tip.replaceChildren(el('div', series.every((s) => s.monthly) ? monthText(t) : dayText(t), 'm'), ...rows);
      tip.hidden = false;
      const w = tip.offsetWidth;
      tip.style.left = Math.max(0, px + 12 + w > width ? px - w - 12 : px + 12) + 'px'; tip.style.top = m.t + 'px';
    }
    const hide = () => { cross.style('display', 'none'); tip.hidden = true; };
    svg.on('pointermove pointerdown', (e) => show(d3.bisectCenter(stops, +x.invert(d3.pointer(e)[0]))))
      .on('pointerleave blur', hide)
      .on('focus', () => { if (svg.node().matches(':focus-visible')) show(stops.length - 1); })
      .on('keydown', (e) => {
        const step = { ArrowLeft: -1, ArrowRight: 1, PageUp: -30, PageDown: 30, Home: -1e6, End: 1e6 }[e.key];
        if (step) { e.preventDefault(); show((at < 0 ? stops.length - 1 : at) + step); } else if (e.key === 'Escape') hide();
      });
  }

  // Latest value per zone, and how it compares with the usual level
  function drawStats(box, metric, zs) {
    const M = METRICS[metric];
    box.replaceChildren(...zs.flatMap((z) => {
      const pts = points(metric, z);
      if (!pts) return zs.length > 1 ? [el('div', `${zoneName.get(z)}: ${M.none}`, 'sub')] : [];
      const last = pts[pts.length - 1], monthly = isMonthly(metric, z);
      const d = el('div', null, 'stat');
      const v = el('div', M.fmt(last.v), 'stat-value');
      v.append(el('span', M.unit.replace('US$', ''), 'kpi-unit'));
      d.append(v);
      const u = monthly ? null : usual(pts);
      let text = `${zs.length > 1 ? zoneName.get(z) + ', ' : ''}${monthly ? monthText(last.t) : dayText(last.t)}`;
      if (u > 0) { const p = Math.round((last.v / u - 1) * 100); text += p ? ` · ${Math.abs(p)}% ${p > 0 ? 'above' : 'below'} the usual ${M.fmt(u)}` : ` · at the usual ${M.fmt(u)}`; }
      d.append(el('div', text, 'sub'));
      const next = outlook(metric, z);
      if (next) d.append(el('div', `Outlook ${shortDay(next[0].t)} to ${shortDay(next[next.length - 1].t)}: about ${M.fmt(d3.mean(next, (p) => p.v))} a day on average`, 'sub'));
      return [d];
    }));
  }

  function note(metric, zs) {
    const parts = zs.filter((z) => info[metric].zones[z]).map((z) => {
      const m = info[metric].zones[z], s = metric === 'price' ? info.price.series[m.series] : m;
      const who = zs.length > 1 ? zoneName.get(z) + ': ' : '';
      return metric === 'price' ? `${s.name}: ${s.basis[0].toLowerCase()}${s.basis.slice(1)}. Source: ${s.source}.` : `${who}${m.every === 'month' ? 'Monthly' : 'Daily'} generation mix from ${s.source}.`;
    });
    if (!parts.length) return '';
    if (metric === 'price') parts.push(`Red dots mark the peak of each price spike${zs.length > 1 ? ' in ' + zoneName.get(state.zone) : ''}.`);
    if (metric !== 'water') {
      const held = outlookDoc?.range_held_in_test?.[metric];
      if (zs.some((z) => outlook(metric, z))) parts.push(`The dashed line is a computer forecast, not a published ${metric === 'price' ? 'price' : 'figure'}.` + (held ? ` In tests on past weeks, ${Math.round(held * 100)}% of days fell inside the shaded range.` : '') + (metric === 'price' ? ' It does not predict price spikes.' : ''));
    }
    if (metric === 'carbon') parts.push('Lifecycle emissions per kWh generated.');
    if (metric === 'water') parts.push('Water evaporated at power plants, from typical rates per fuel. Hydropower reservoirs are left out. No grid publishes live water use.');
    return parts.join(' ');
  }

  // ---- Alerts
  const tag = (level) => { const s = el('span', null, 'status-tag'); const i = el('i', null, 'sw'); i.style.background = level === 'severe' ? 'var(--bad)' : 'var(--c1)'; s.append(i, level === 'severe' ? 'Severe spike' : 'Spike'); return s; };

  function myHits() {
    return Object.entries(store.all()).filter(([z]) => has(z) && points('price', z)).map(([z, target]) => {
      const pts = points('price', z); return { zone: z, target, last: pts[pts.length - 1] };
    }).filter((h) => h.last.v >= h.target);
  }

  function drawNow() {
    const active = alertDoc.alerts.filter((a) => a.active), mine = myHits();
    const card = (title, big, text, zone, level) => {
      const c = el('div', null, 'card alert' + (level === 'severe' ? ' severe' : ''));
      const b = el('button', 'See the chart', 'link'); b.type = 'button'; b.addEventListener('click', () => choose(zone));
      const v = el('div', big, 'stat-value'); v.append(el('span', '/MWh', 'kpi-unit'));
      c.append(el('h3', title), level === 'mine' ? el('span', 'Your alert', 'status-tag') : tag(level), v, el('p', text, 'sub'), b);
      return c;
    };
    $('now').hidden = !active.length && !mine.length;
    $('now-cards').replaceChildren(
      ...mine.map((h) => card(zoneName.get(h.zone), METRICS.price.fmt(h.last.v), `For ${dayText(h.last.t)}. You asked for an alert at ${METRICS.price.fmt(h.target)}.`, h.zone, 'mine')),
      ...active.map((a) => {
        const pts = points('price', a.zones[0]), last = pts[pts.length - 1];
        return card(a.name, METRICS.price.fmt(last.v), `For ${dayText(last.t)}. Peak ${METRICS.price.fmt(a.peak_usd_mwh)}, usually ${METRICS.price.fmt(a.usual_usd_mwh)}. Began ${dayText(parse(a.start))}.`, a.zones[0], a.level);
      }));
    const n = active.length;
    $('takeaway').textContent = (n ? `Power prices are spiking in ${n} of the ${Object.keys(info.price.series).length} markets we track.` : `No price spikes right now in the ${Object.keys(info.price.series).length} markets we track.`)
      + ' See how price, carbon and water have moved for each grid zone, and set an alert for the price that matters to you.';
  }

  function drawMarkets() {
    const rows = Object.values(info.price.series).map((s) => {
      const pts = points('price', s.zones[0]), last = pts[pts.length - 1], u = usual(pts);
      return { s, last, u, diff: u >= 5 ? last.v / u - 1 : null, alert: alertDoc.alerts.find((a) => a.active && a.name === s.name) };
    }).sort((a, b) => d3.descending(a.diff ?? -9, b.diff ?? -9));
    document.querySelector('#markets tbody').replaceChildren(...rows.map((r) => {
      const tr = el('tr'), name = el('td', null, 't-left'), b = el('button', r.s.name, 'link'), st = el('td', null, 't-left');
      b.type = 'button'; b.addEventListener('click', () => choose(r.s.zones[0])); name.append(b);
      const old = Date.now() - r.last.t > 4 * DAY;
      st.append(r.alert ? tag(r.alert.level) : old ? 'Published with a delay' : 'Normal');
      tr.append(name, el('td', d3.format(',.1f')(r.last.v)), el('td', r.u == null ? '—' : d3.format(',.1f')(r.u)), el('td', r.diff == null ? '—' : d3.format('+.0%')(r.diff)), el('td', dayText(r.last.t), 't-left'), st);
      return tr;
    }));
    const R = alertDoc.rule;
    $('log-note').textContent = `A spike is a daily price at least ${Math.round((R.spike_times_usual - 1) * 100)}% and $${R.min_rise_usd_mwh} above the usual price. It is severe at ${R.severe_times_usual} times the usual price.`;
    document.querySelector('#log tbody').replaceChildren(...alertDoc.alerts.map((a) => {
      const tr = el('tr'), lv = el('td', null, 't-left'); lv.append(tag(a.level));
      tr.append(el('td', a.name, 't-left'), el('td', dayText(parse(a.start)), 't-left'), el('td', a.days), el('td', d3.format(',.1f')(a.peak_usd_mwh)), el('td', d3.format(',.1f')(a.usual_usd_mwh)), el('td', a.above_pct == null ? '—' : `+${EE.fmt(a.above_pct)}%`), lv);
      return tr;
    }));
  }

  function drawMine() {
    const target = store.all()[state.zone], can = Boolean(points('price', state.zone));
    $('my-alert').hidden = !can;
    $('my-zone').textContent = zoneName.get(state.zone);
    $('my-price').value = target || '';
    $('my-clear').hidden = !target;
  }
  $('my-alert').addEventListener('submit', (e) => {
    e.preventDefault();
    const v = +$('my-price').value;
    if (!(v > 0)) { $('my-status').textContent = 'Enter a price above 0.'; return; }
    const ok = store.set(state.zone, v);
    update();
    $('my-status').textContent = ok ? 'Saved in this browser.' : 'This browser blocks saving, so the alert was not kept.';
  });
  $('my-clear').addEventListener('click', () => { store.set(state.zone, null); update(); $('my-status').textContent = 'Removed.'; });

  // ---- Table and CSV of what the charts show
  function shownRows() {
    const cols = [], by = new Map();
    for (const z of shown()) for (const metric of Object.keys(METRICS)) {
      const pts = points(metric, z);
      if (!pts) continue;
      const monthly = isMonthly(metric, z), start = from(monthly), id = `${zoneName.get(z)} ${metric} (${METRICS[metric].unit}${monthly ? ', monthly' : ''})`;
      cols.push(id);
      for (const p of pts) if (p.t >= start) {
        const k = d3.utcFormat('%Y-%m-%d')(p.t);
        if (!by.has(k)) by.set(k, { date: k });
        by.get(k)[id] = p.v;
      }
    }
    return { cols: ['date', ...cols], rows: [...by.values()].sort((a, b) => d3.descending(a.date, b.date)) };
  }
  $('download').addEventListener('click', () => {
    const { cols, rows } = shownRows();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([d3.csvFormat(rows, cols)], { type: 'text/csv' }));
    a.download = `energy-exchange-trends-${shown().join('-').toLowerCase()}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  const details = document.querySelector('details');
  function drawTable() {
    if (!details.open) return;
    const { cols, rows } = shownRows();
    const head = el('tr'); head.append(...cols.map((c, i) => el('th', i ? c : 'Date', i ? '' : 't-left')));
    document.querySelector('#values thead').replaceChildren(head);
    document.querySelector('#values tbody').replaceChildren(...rows.map((r) => { const tr = el('tr'); tr.append(...cols.map((c, i) => el('td', r[c] ?? '', i ? '' : 't-left'))); return tr; }));
  }
  details.addEventListener('toggle', drawTable);

  function drawCharts() {
    const zs = shown();
    const target = store.all()[state.zone];
    const sid = info.price.zones[state.zone]?.series;
    for (const metric of Object.keys(METRICS)) {
      drawLines($(metric), metric, zs, metric === 'price' ? alertDoc.alerts.filter((a) => a.series === sid) : null, metric === 'price' ? target : null);
    }
  }

  function update() {
    for (const k of ['zone', 'compare', 'range']) $(k).value = state[k];
    const u = new URL(location.href);
    u.searchParams.set('zone', state.zone);
    if (state.compare) u.searchParams.set('compare', state.compare); else u.searchParams.delete('compare');
    u.searchParams.set('range', state.range);
    history.replaceState(null, '', u);
    const zs = shown();
    $('legend').replaceChildren(...(zs.length > 1 ? zs : []).map((z) => { const s = el('span'), i = el('i', null, 'key'); i.style.background = `var(--c${z === state.zone ? 0 : 1})`; s.append(i, zoneName.get(z)); return s; }));
    for (const metric of Object.keys(METRICS)) { drawStats($(metric + '-stats'), metric, zs); $(metric + '-note').textContent = note(metric, zs); }
    $('my-status').textContent = '';
    drawMine(); drawNow(); drawCharts(); drawTable();
  }

  drawMarkets();
  update();
  let lastW = window.innerWidth;
  window.addEventListener('resize', () => { if (Math.abs(window.innerWidth - lastW) > 20) { lastW = window.innerWidth; drawCharts(); } });
})();
