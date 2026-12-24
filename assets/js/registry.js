// World data center registry page: status filters, a zoomable canvas map and a
// paged table over data/registry/datacenters.csv.
(function () {
  const STATUSES = ['operating', 'under_construction', 'planned', 'proposed', 'cancelled', 'decommissioned'];
  const LABELS = {
    operating: 'Operating', under_construction: 'Under construction', planned: 'Planned',
    proposed: 'Proposed or feasibility', cancelled: 'Cancelled', decommissioned: 'Past (closed or demolished)'
  };
  const SOURCES = { osm: 'OpenStreetMap', wikidata: 'Wikidata', epoch: 'Epoch AI', africa: 'Data Landscapers', dcatlas: 'Data Center Atlas', compute: 'Compute Atlas', curated: 'Cited report' };
  const REGIONS = ['North America', 'EMEA', 'South America', 'Africa', 'Asia-Pacific', 'Other'];
  const PAGE = 200;
  const base = document.querySelector('meta[name="data-base"]')?.content || 'data/';
  const fmt = d3.format(',');
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const statusColor = (s) => css('--st-' + s) || '#888';

  const params = new URLSearchParams(location.search);
  const state = {
    statuses: new Set(params.get('status') ? params.get('status').split(',').filter((s) => STATUSES.includes(s)) : STATUSES),
    region: REGIONS.includes(params.get('region')) ? params.get('region') : '',
    source: SOURCES[params.get('source')] ? params.get('source') : '',
    search: '',
    sort: { col: 'name', dir: 'ascending' },
    shown: PAGE
  };

  function syncUrl() {
    const u = new URL(location.href);
    const set = (k, v) => { if (v) u.searchParams.set(k, v); else u.searchParams.delete(k); };
    set('status', state.statuses.size === STATUSES.length ? '' : [...state.statuses].join(','));
    set('region', state.region);
    set('source', state.source);
    history.replaceState(null, '', u);
  }

  function row(d) {
    const it = d.it_mw === '' ? null : +d.it_mw, pw = d.power_mw === '' ? null : +d.power_mw;
    return Object.assign(d, { lat: +d.lat, lon: +d.lon, it: it, pw: pw, mw: it ?? pw ?? -1 });
  }

  async function main() {
    let recs, world, summary = null;
    try {
      [recs, world] = await Promise.all([d3.csv(EE.dataUrl(base + 'registry/datacenters.csv'), row), EE.loadWorld()]);
      summary = await d3.json(EE.dataUrl(base + 'registry/summary.json')).catch(() => null);
    } catch (e) {
      const t = document.getElementById('takeaway');
      t.textContent = 'The registry could not be loaded. It is built by the weekly registry job; if you opened this file directly, serve the folder over HTTP instead.';
      t.className = 'lead error';
      return;
    }
    if (summary && summary.built_at) {
      const failed = Object.entries(summary.sources || {}).filter(([, v]) => !v.ok).map(([k]) => SOURCES[k] || k);
      document.getElementById('built').textContent = `Built ${new Date(summary.built_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })} from ${Object.keys(summary.sources || {}).map((k) => SOURCES[k] || k).join(', ')}.` +
        (failed.length ? ` ${failed.join(' and ')} could not be reached in the last build, so its records are from the build before.` : '');
    }

    // Status chips
    const chips = document.getElementById('status-chips');
    const counts = d3.rollup(recs, (v) => v.length, (d) => d.status);
    STATUSES.forEach((s) => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'chip'; b.dataset.status = s;
      b.innerHTML = `<i class="sw"></i><span></span><span class="n"></span>`;
      b.querySelector('.sw').style.background = statusColor(s);
      b.querySelector('span').textContent = LABELS[s];
      b.querySelector('.n').textContent = fmt(counts.get(s) || 0);
      b.addEventListener('click', () => {
        if (state.statuses.has(s)) state.statuses.delete(s); else state.statuses.add(s);
        state.shown = PAGE; syncUrl(); render();
      });
      chips.appendChild(b);
    });
    const legend = document.getElementById('map-legend');
    STATUSES.forEach((s) => legend.insertAdjacentHTML('beforeend', `<span><i class="sw" style="background:${statusColor(s)}"></i>${LABELS[s]}</span>`));

    const regionSel = document.getElementById('region'), sourceSel = document.getElementById('source'), search = document.getElementById('search');
    regionSel.value = state.region; sourceSel.value = state.source;
    regionSel.addEventListener('change', () => { state.region = regionSel.value; state.shown = PAGE; syncUrl(); render(true); });
    sourceSel.addEventListener('change', () => { state.source = sourceSel.value; state.shown = PAGE; syncUrl(); render(); });
    search.addEventListener('input', () => { state.search = search.value.trim().toLowerCase(); state.shown = PAGE; render(); });
    document.getElementById('more').addEventListener('click', () => { state.shown += PAGE * 5; drawTable(); });
    document.querySelectorAll('#records th').forEach((th) => th.addEventListener('click', () => {
      const col = th.dataset.col;
      state.sort = { col, dir: state.sort.col === col && state.sort.dir === 'ascending' ? 'descending' : 'ascending' };
      drawTable();
    }));

    let current = [];
    document.getElementById('download').addEventListener('click', () => {
      const cols = recs.columns;
      const blob = new Blob([d3.csvFormat(current, cols)], { type: 'text/csv' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'world-data-centers.csv';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    });

    const map = makeMap(document.getElementById('map'), world);

    function filtered() {
      const q = state.search;
      return recs.filter((d) => state.statuses.has(d.status) &&
        (!state.region || d.region === state.region) &&
        (!state.source || d.source === state.source) &&
        (!q || (d.name + ' ' + d.operator + ' ' + d.country + ' ' + d.address).toLowerCase().includes(q)));
    }

    function drawTable() {
      const { col, dir } = state.sort;
      const key = (d) => col === 'status' ? STATUSES.indexOf(d.status) : col === 'source' ? SOURCES[d.source] : d[col];
      const sorted = current.slice().sort((a, b) => {
        const x = key(a), y = key(b);
        const v = typeof x === 'number' ? x - y : String(x || '￿').localeCompare(String(y || '￿'));
        return dir === 'ascending' ? v : -v;
      });
      document.querySelectorAll('#records th').forEach((th) => {
        if (th.dataset.col === col) th.setAttribute('aria-sort', dir); else th.removeAttribute('aria-sort');
      });
      const tbody = document.querySelector('#records tbody');
      tbody.replaceChildren(...sorted.slice(0, state.shown).map((d) => {
        const tr = document.createElement('tr');
        const td = (text, left) => { const c = document.createElement('td'); c.textContent = text; if (left) c.className = 't-left'; tr.appendChild(c); return c; };
        td(d.name || '(unnamed)', 1);
        td(d.operator || '—', 1);
        const st = td('', 1);
        st.innerHTML = `<span class="status-tag"><i class="sw" style="background:${statusColor(d.status)}"></i></span>`;
        st.firstChild.append(LABELS[d.status] || d.status);
        if (d.status_detail) st.title = d.status_detail + (d.status_date ? ` (${d.status_date})` : '');
        td(d.country || '—', 1);
        td(d.region || '—', 1);
        td(d.it != null ? fmt(d.it) + ' IT' : d.pw != null ? fmt(d.pw) + ' total' : '—');
        const src = td('', 1);
        const a = document.createElement('a');
        a.href = d.source_url; a.textContent = SOURCES[d.source] || d.source; a.rel = 'noopener'; a.target = '_blank';
        src.appendChild(a);
        return tr;
      }));
      const more = document.getElementById('more');
      more.hidden = sorted.length <= state.shown;
      document.getElementById('table-count').textContent = sorted.length > state.shown
        ? `Showing ${fmt(state.shown)} of ${fmt(sorted.length)} records. Click a column to sort; download the CSV for all of them.`
        : `${fmt(sorted.length)} record${sorted.length === 1 ? '' : 's'}. Click a column to sort.`;
    }

    function render(refit) {
      document.querySelectorAll('#status-chips .chip').forEach((b) => b.setAttribute('aria-pressed', state.statuses.has(b.dataset.status)));
      current = filtered();
      const by = d3.rollup(current, (v) => v.length, (d) => d.status);
      const countries = new Set(current.map((d) => d.country).filter(Boolean)).size;
      const parts = STATUSES.filter((s) => by.get(s)).map((s) => `${fmt(by.get(s))} ${LABELS[s].toLowerCase()}`);
      document.getElementById('takeaway').textContent = current.length
        ? `${fmt(current.length)} data centers and projects in ${fmt(countries)} ${countries === 1 ? "country" : "countries"}${state.region ? ' in ' + state.region : ''}: ${parts.join(', ')}.`
        : 'No records match these filters.';
      map.draw(current, refit);
      drawTable();
    }

    function regionFocus() {
      if (!state.region) return null;
      const pts = recs.filter((d) => d.region === state.region);
      return pts.length ? pts : null;
    }
    map.onFocus = regionFocus;
    render(true);
  }

  // Canvas map: Natural Earth countries plus one dot per record, with zoom and pan.
  function makeMap(el, world) {
    const canvas = document.createElement('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', 'World map of data centers coloured by status');
    el.appendChild(canvas);
    const ctl = document.createElement('div');
    ctl.className = 'map-ctl';
    ctl.innerHTML = '<button type="button" aria-label="Zoom in">+</button><button type="button" aria-label="Zoom out">−</button><button type="button" aria-label="Reset view">⟲</button>';
    el.appendChild(ctl);
    const tip = document.createElement('div');
    tip.className = 'tip'; tip.hidden = true;
    el.appendChild(tip);
    const ctx = canvas.getContext('2d');
    const proj = d3.geoNaturalEarth1();
    let rows = [], pts = [], tree = null, width = 0, height = 0, t = d3.zoomIdentity, pinned = null, baseFit = null;
    const api = { onFocus: null, draw };

    const zoom = d3.zoom().scaleExtent([1, 400]).on('zoom', (e) => { t = e.transform; hideTip(); paint(); });
    const sel = d3.select(canvas).call(zoom);
    const [zin, zout, zreset] = ctl.querySelectorAll('button');
    zin.onclick = () => sel.transition().duration(250).call(zoom.scaleBy, 2);
    zout.onclick = () => sel.transition().duration(250).call(zoom.scaleBy, 0.5);
    zreset.onclick = () => sel.transition().duration(250).call(zoom.transform, d3.zoomIdentity);

    function size() {
      const w = el.clientWidth, h = el.clientHeight;
      if (w === width && h === height) return false;
      width = w; height = h;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = w * dpr; canvas.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      proj.fitExtent([[8, 8], [w - 8, h - 8]], { type: 'Sphere' });
      baseFit = { scale: proj.scale(), translate: proj.translate() };
      return true;
    }

    function project() {
      proj.scale(baseFit.scale).translate(baseFit.translate);
      pts = rows.map((d) => { const p = proj([d.lon, d.lat]); return p ? { d, x: p[0], y: p[1] } : null; }).filter(Boolean);
      // Draw small statuses on top: rarer categories should not be buried under operating dots.
      const order = { operating: 0, decommissioned: 1, planned: 2, under_construction: 3, proposed: 4, cancelled: 5 };
      pts.sort((a, b) => order[a.d.status] - order[b.d.status]);
    }

    function paint() {
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = css('--sea'); ctx.fillRect(0, 0, width, height);
      ctx.save();
      ctx.translate(t.x, t.y); ctx.scale(t.k, t.k);
      const path = d3.geoPath(proj, ctx);
      ctx.beginPath(); path({ type: 'Sphere' }); ctx.fillStyle = css('--sea'); ctx.fill();
      ctx.beginPath(); path(d3.geoGraticule10()); ctx.strokeStyle = css('--graticule'); ctx.lineWidth = 0.5 / t.k; ctx.stroke();
      ctx.beginPath(); world.countries.forEach((f) => path(f)); ctx.fillStyle = css('--land'); ctx.fill();
      ctx.beginPath(); path(world.borders); ctx.strokeStyle = css('--border'); ctx.lineWidth = 0.6 / t.k; ctx.stroke();
      ctx.restore();
      const r = Math.min(6, 1.8 + Math.log2(t.k) * 0.7);
      const colors = {};
      for (const p of pts) {
        const x = t.applyX(p.x), y = t.applyY(p.y);
        if (x < -10 || y < -10 || x > width + 10 || y > height + 10) continue;
        const s = p.d.status;
        ctx.globalAlpha = s === 'operating' ? 0.7 : 0.95;
        ctx.fillStyle = colors[s] || (colors[s] = statusColor(s));
        ctx.beginPath();
        const big = s === 'cancelled' || s === 'proposed' || s === 'planned' || s === 'under_construction' || p.d.source === 'epoch';
        ctx.arc(x, y, big ? r + 1.2 : r, 0, 2 * Math.PI);
        ctx.fill();
      }
      ctx.globalAlpha = 1;
      if (pinned) { ctx.strokeStyle = css('--fg'); ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(t.applyX(pinned.x), t.applyY(pinned.y), r + 4, 0, 2 * Math.PI); ctx.stroke(); }
      tree = null;
    }

    function nearest(mx, my) {
      if (!tree) tree = d3.quadtree(pts, (p) => t.applyX(p.x), (p) => t.applyY(p.y));
      return tree.find(mx, my, 10);
    }

    function showTip(p, mx, my, withLink) {
      const d = p.d;
      const lines = [
        [d.name || '(unnamed data center)', 'strong'],
        [d.operator ? `Operator: ${d.operator}` : 'Operator not given in the source', 'm'],
        [`${LABELS[d.status] || d.status}${d.status_date ? ' · ' + d.status_date : ''}`, ''],
        [d.status_detail, 'm'],
        [[d.country, d.region].filter(Boolean).join(' · '), 'm'],
        [d.it != null ? `${fmt(d.it)} MW IT` : d.pw != null ? `${fmt(d.pw)} MW total power (${d.capacity_basis})` : '', ''],
        [{ town: 'Location is approximate (town level)', region: 'Location is approximate (region level)' }[d.location_precision] || '', 'm']
      ].filter(([s]) => s);
      tip.replaceChildren(...lines.map(([s, c]) => { const x = document.createElement('div'); if (c) x.className = c; x.textContent = s; return x; }));
      const src = document.createElement('div');
      if (withLink) {
        const a = document.createElement('a');
        a.href = d.source_url; a.target = '_blank'; a.rel = 'noopener';
        a.textContent = `Source: ${SOURCES[d.source] || d.source} ↗`;
        src.appendChild(a);
      } else {
        src.className = 'm'; src.textContent = `Source: ${SOURCES[d.source] || d.source} (click for link)`;
      }
      tip.appendChild(src);
      tip.hidden = false;
      let x = mx + 12, y = my + 12;
      if (x + tip.offsetWidth > width) x = Math.max(0, mx - tip.offsetWidth - 12);
      if (y + tip.offsetHeight > height) y = Math.max(0, my - tip.offsetHeight - 12);
      tip.style.left = x + 'px'; tip.style.top = y + 'px';
    }
    function hideTip() { if (!pinned) tip.hidden = true; }

    canvas.addEventListener('pointermove', (e) => {
      if (pinned || e.buttons) return;
      const b = canvas.getBoundingClientRect();
      const p = nearest(e.clientX - b.left, e.clientY - b.top);
      canvas.style.cursor = p ? 'pointer' : '';
      if (p) showTip(p, e.clientX - b.left, e.clientY - b.top, false); else tip.hidden = true;
    });
    canvas.addEventListener('pointerleave', () => { if (!pinned) tip.hidden = true; });
    canvas.addEventListener('click', (e) => {
      const b = canvas.getBoundingClientRect();
      const p = nearest(e.clientX - b.left, e.clientY - b.top);
      pinned = p || null;
      if (p) showTip(p, e.clientX - b.left, e.clientY - b.top, true); else tip.hidden = true;
      paint();
    });

    function fitTo(focus) {
      if (!focus) { sel.call(zoom.transform, d3.zoomIdentity); return; }
      const xy = focus.map((d) => proj([d.lon, d.lat])).filter(Boolean);
      // Ignore the outer 2% on each side so remote outliers (overseas territories,
      // the far east of Russia) do not zoom the region back out to the whole world.
      const q = (vals) => { vals.sort(d3.ascending); return [d3.quantileSorted(vals, 0.02), d3.quantileSorted(vals, 0.98)]; };
      const xs = q(xy.map((p) => p[0])), ys = q(xy.map((p) => p[1]));
      const w = Math.max(40, xs[1] - xs[0]), h = Math.max(40, ys[1] - ys[0]);
      const k = Math.max(1, Math.min(40, 0.85 / Math.max(w / width, h / height)));
      const cx = (xs[0] + xs[1]) / 2, cy = (ys[0] + ys[1]) / 2;
      sel.transition().duration(400).call(zoom.transform, d3.zoomIdentity.translate(width / 2 - k * cx, height / 2 - k * cy).scale(k));
    }

    function draw(newRows, refit) {
      rows = newRows; pinned = null; tip.hidden = true;
      const resized = size();
      project();
      paint();
      if (refit || resized) fitTo(api.onFocus ? api.onFocus() : null);
    }

    let lastW = window.innerWidth;
    window.addEventListener('resize', () => { if (Math.abs(window.innerWidth - lastW) > 20) { lastW = window.innerWidth; draw(rows, true); } });
    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => paint());
    return api;
  }

  main();
})();
