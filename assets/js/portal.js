(async function () {
  const { fmt, fmt1, color } = EE;
  const state = { region: '', off: new Set(), search: '', sort: { col: 'cost_musd', dir: 'descending' } };
  const params = new URLSearchParams(location.search);
  if (EE.REGIONS.includes(params.get('region'))) state.region = params.get('region');
  // Regions switched off on the map, kept in the address so a reload or a shared link shows the same map.
  (params.get('off') || '').split(',').filter((r) => EE.REGIONS.includes(r) && r !== state.region).forEach((r) => state.off.add(r));

  let data, world;
  try {
    [data, world] = await Promise.all([EE.loadData(), EE.loadWorld()]);
  } catch (e) {
    document.getElementById('takeaway').textContent = 'The data could not be loaded. If you opened this file directly, serve the folder over HTTP instead.';
    document.getElementById('takeaway').className = 'lead error';
    return;
  }

  // Legends. The map's legend doubles as its region switches; they change the map only.
  const regionSwitches = document.getElementById('map-regions');
  const allSwitch = document.getElementById('map-regions-all');
  EE.REGIONS.forEach((r) => {
    regionSwitches.insertAdjacentHTML('beforeend', `<button type="button" class="chip" data-region="${r}"><i class="sw site"></i>${r} <span class="n"></span></button>`);
    regionSwitches.lastElementChild.addEventListener('click', () => { if (!state.off.delete(r)) state.off.add(r); regionsChanged(); });
  });
  regionSwitches.append(allSwitch);
  allSwitch.addEventListener('click', () => {
    if (state.off.size) state.off.clear(); else EE.REGIONS.forEach((r) => state.off.add(r));
    regionsChanged();
  });
  const onMap = (r) => !state.off.has(r) && state.off.size < EE.REGIONS.length;
  const altLegend = document.getElementById('alt-legend');
  Object.values(EE.ALTERNATIVES).forEach((a) => altLegend.insertAdjacentHTML('beforeend', `<span><i class="sw" style="background:var(--c${a.color})"></i>${a.label}</span>`));

  const regionSel = document.getElementById('region');
  const search = document.getElementById('search');
  regionSel.value = state.region;
  regionSel.addEventListener('change', () => {
    state.region = regionSel.value;
    state.off.delete(state.region); // picking a region always shows it
    saveRegions();
    render();
  });
  function saveRegions() {
    const u = new URL(location.href);
    if (state.region) u.searchParams.set('region', state.region); else u.searchParams.delete('region');
    if (state.off.size) u.searchParams.set('off', [...state.off].join(',')); else u.searchParams.delete('off');
    history.replaceState(null, '', u);
  }
  function regionsChanged() { saveRegions(); drawMap(document.getElementById('map'), current); }
  search.addEventListener('input', () => { state.search = search.value.trim().toLowerCase(); render(); });

  document.querySelectorAll('#sites th').forEach((th) => {
    th.addEventListener('click', () => {
      const col = th.dataset.col;
      state.sort = { col, dir: state.sort.col === col && state.sort.dir === 'descending' ? 'ascending' : 'descending' };
      render();
    });
  });

  let current = [];
  document.getElementById('download').addEventListener('click', () => {
    const cols = ['site_id', 'site', 'operator', 'city', 'zone', 'zone_name', 'region', 'it_mw', 'capacity_basis', 'capacity_source', 'pue', 'energy_gwh', 'cost_musd', 'premium_pct', 'tariff_vs_median_pct', 'water_km3', 'water_onsite_km3', 'water_grid_km3', 'wue_l_kwh', 'wue_basis', 'wue_source', 'grid_water_l_kwh', 'grid_water_source', 'co2_kt', 'best_alt', 'alt_price', 'alt_hours_pct', 'saving_musd', 'score'];
    const blob = new Blob([d3.csvFormat(current, cols)], { type: 'text/csv' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'energy-exchange-sites' + (state.region ? '-' + state.region.toLowerCase().replace(/\s+/g, '-') : '') + '.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });

  // The large circles are one neutral colour, so that on the map colour only ever means a dot's status.
  const siteColor = () => getComputedStyle(document.documentElement).getPropertyValue('--fg').trim();

  function makeTip(container) {
    const tip = document.createElement('div');
    tip.className = 'tip'; tip.hidden = true;
    container.appendChild(tip);
    const place = (event) => {
      const box = container.getBoundingClientRect();
      let x = event.clientX - box.left + 12, y = event.clientY - box.top + 12;
      if (x + tip.offsetWidth > box.width) x = Math.max(0, event.clientX - box.left - tip.offsetWidth - 12);
      if (y + tip.offsetHeight > box.height) y = Math.max(0, event.clientY - box.top - tip.offsetHeight - 12);
      tip.style.left = x + 'px'; tip.style.top = y + 'px';
    };
    return {
      show(event, lines) {
        tip.replaceChildren(...lines.map(([t, cls]) => { const d = document.createElement('div'); if (cls) d.className = cls; d.textContent = t; return d; }));
        tip.hidden = false; place(event);
      },
      move: place,
      hide() { tip.hidden = true; }
    };
  }

  const WUE_WORDS = { reported: "operator's figure", derived: 'worked out from operator totals', default: 'US average' };
  const CAPACITY_WORDS = { estimate: 'estimated', design: 'at most: planned or largest size' };
  const CAPACITY_MARK = { estimate: '*', design: '†' };
  // A site known only by its planned or largest size gets "up to" figures.
  const upTo = (d) => (d.capacity_basis === 'design' ? '≤ ' : '');
  const siteLines = (d) => [
    [`${d.operator}: ${d.site}`, ''],
    [`${d.city} · ${d.zone_name}`, 'm'],
    [`${upTo(d)}${fmt(d.it_mw)} MW IT (${CAPACITY_WORDS[d.capacity_basis] || d.capacity_basis}) · PUE ${d.pue}${d.pue_reported ? ' (reported)' : ' (default)'}`, ''],
    [`${upTo(d)}${fmt1(d.energy_gwh)} GWh/yr · ${upTo(d)}$${fmt1(d.cost_musd)}M/yr`, ''],
    [`Premium ${EE.pctText(d.premium_pct)} · tariff ${EE.vsMedianText(d.tariff_vs_median_pct)}`, ''],
    [`Water ${upTo(d)}${fmt(d.water_km3)}k m³/yr`, ''],
    [`Water: ${fmt1(d.water_onsite_km3)}k cooling (${WUE_WORDS[d.wue_basis] || d.wue_basis}), ${fmt1(d.water_grid_km3)}k power generation`, 'm'],
    [`Best: ${d.best_alt} at $${d.alt_price}/MWh for ${d.alt_hours_pct}% of its power, saves $${fmt1(d.saving_musd)}M/yr`, '']
  ];

  // What the registry holds for a small dot; more: how many others share its spot.
  const PLACE_WORDS = { town: 'Location is approximate (town level)', region: 'Location is approximate (region level)' };
  const dotLines = (d, more) => [
    [d.name || '(unnamed data center)', ''],
    [d.operator ? `Operator: ${d.operator}` : 'Operator not given in the source', 'm'],
    [[EE.REGISTRY_STATUSES[d.status], d.status_date, d.country].filter(Boolean).join(' · '), ''],
    [d.it_mw !== '' ? `${fmt1(+d.it_mw)} MW IT` : d.power_mw !== '' ? `${fmt1(+d.power_mw)} MW total power` : 'Capacity not given in the source', d.it_mw !== '' || d.power_mw !== '' ? '' : 'm'],
    [PLACE_WORDS[d.location_precision] || '', 'm'],
    [`Source: ${EE.REGISTRY_SOURCES[d.source] || d.source}`, 'm'],
    [more ? `${more} more at this spot. Zoom in or see the registry.` : '', 'm']
  ].filter(([t]) => t);

  // Every data center and project in the registry, as small dots coloured by status
  // under the sites that have estimates. The legend doubles as the switches. The
  // file is large, so it loads after the first draw.
  const STATUSES = Object.keys(EE.REGISTRY_STATUSES), statusesOff = new Set();
  // Drawn in this order, so rarer statuses are not buried under the operating dots.
  const DRAW_ORDER = ['operating', ...STATUSES.filter((s) => s !== 'operating')];
  const statusSwitches = document.getElementById('map-statuses'), allStatuses = document.getElementById('map-statuses-all');
  let registry = null;
  STATUSES.forEach((s) => {
    const b = document.createElement('button'), n = document.createElement('span');
    b.type = 'button'; b.className = 'chip'; b.dataset.status = s;
    b.innerHTML = '<i class="sw"></i>';
    b.firstChild.style.background = `var(--st-${s})`;
    n.className = 'n';
    b.append(EE.REGISTRY_STATUSES[s] + ' ', n);
    b.addEventListener('click', () => { if (!statusesOff.delete(s)) statusesOff.add(s); drawMap(document.getElementById('map'), current); });
    allStatuses.before(b);
  });
  allStatuses.addEventListener('click', () => {
    if (statusesOff.size) statusesOff.clear(); else STATUSES.forEach((s) => statusesOff.add(s));
    drawMap(document.getElementById('map'), current);
  });
  function drawStatuses(inRegions) {
    statusSwitches.hidden = !registry;
    if (!registry) return;
    const counts = d3.rollup(registry.filter(inRegions), (v) => v.length, (d) => d.status);
    statusSwitches.querySelectorAll('[data-status]').forEach((b) => {
      b.setAttribute('aria-pressed', !statusesOff.has(b.dataset.status));
      b.querySelector('.n').textContent = fmt(counts.get(b.dataset.status) || 0);
    });
    allStatuses.textContent = statusesOff.size ? 'Show all' : 'Hide all';
  }
  async function loadRegistry() {
    try {
      registry = await d3.csv(EE.dataUrl('data/registry/datacenters.csv'), (d) => (EE.REGISTRY_STATUSES[d.status] && d.lat && d.lon ? Object.assign(d, { lat: +d.lat, lon: +d.lon }) : null));
    } catch (e) { return; } // the portal works without it
    registry.sort((a, b) => DRAW_ORDER.indexOf(a.status) - DRAW_ORDER.indexOf(b.status));
    render();
  }

  // Esri basemap when an ArcGIS key is configured, else the built-in Natural Earth map.
  let arcReady = false;
  if (window.EEArcMap && EEArcMap.enabled) {
    EEArcMap.load().then(() => { arcReady = true; render(); }).catch((e) => console.warn('ArcGIS map off:', e.message));
  }

  function drawSwitches(rows) {
    regionSwitches.querySelectorAll('[data-region]').forEach((b) => {
      const r = b.dataset.region;
      b.setAttribute('aria-pressed', !state.off.has(r));
      b.disabled = !!state.region && r !== state.region; // the page's region filter already leaves it out
      b.querySelector('.n').textContent = rows.filter((d) => d.region === r).length;
    });
    allSwitch.hidden = !!state.region;
    allSwitch.textContent = state.off.size ? 'Show all' : 'Hide all';
  }

  // Map zoom. The view (a d3 zoom transform) outlives redraws, so switching a region
  // or searching does not move the map; only the page's region filter starts it over.
  const MAX_ZOOM = 200;
  const zoomTo = document.getElementById('zoom-to'), zoomToLabel = document.getElementById('zoom-to-label');
  EE.REGIONS.forEach((r) => zoomTo.add(new Option(r, r)));
  const allSites = EE.computeSites(data.sites, data.zones, '');
  const view = { t: d3.zoomIdentity, target: null, width: 0, region: null, jump: null };
  const zoomMs = () => (matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 500);
  zoomTo.addEventListener('change', () => {
    if (state.off.delete(zoomTo.value)) saveRegions(); // zooming to a region always shows it
    drawMap(document.getElementById('map'), current);
    if (view.jump) view.jump(zoomTo.value);
  });

  // Corners of the box around some sites, plus a margin.
  function siteBox(sites) {
    const lon = d3.extent(sites, (d) => +d.lon), lat = d3.extent(sites, (d) => +d.lat);
    const pad = Math.max(6, (lon[1] - lon[0]) * 0.12);
    return [
      [Math.max(-180, lon[0] - pad), Math.min(85, lat[1] + pad)],
      [Math.min(180, lon[1] + pad), Math.max(-60, lat[0] - pad)]];
  }

  // Details of the site or dot under the mouse, or tapped. Circles win over the dots beneath them.
  function addHover(svg, tip, dots) {
    const tree = d3.quadtree(dots, (p) => p[0], (p) => p[1]);
    let mouse = null; // last mouse event over the map
    const show = (e, target, reach) => {
      if (target && target.tagName === 'circle') { tip.show(e, siteLines(d3.select(target).datum())); return; }
      const [x, y] = view.t.invert(d3.pointer(e, svg.node())), k = view.t.k;
      const p = tree.find(x, y, reach / k);
      if (!p) { tip.hide(); return; }
      const more = dots.filter((o) => Math.hypot(o[0] - p[0], o[1] - p[1]) * k < 2).length - 1;
      tip.show(e, dotLines(p[2], more));
    };
    svg.on('pointermove.tip', (e) => {
      if (e.pointerType === 'touch') return;
      mouse = e;
      if (e.buttons) tip.hide(); else show(e, e.target, 6);
    }).on('pointerleave.tip', (e) => {
      if (e.pointerType === 'touch') return;
      mouse = null; tip.hide();
    }).on('click.tip', (e) => show(e, e.target, e.pointerType === 'touch' ? 14 : 6));
    return {
      hide: () => tip.hide(),
      refresh() {
        const at = mouse && document.elementFromPoint(mouse.clientX, mouse.clientY);
        if (at && svg.node().contains(at)) show(mouse, at, 6);
      }
    };
  }

  // Zoom buttons, scroll or pinch, and drag for the built-in map. paint(k) resizes what must keep its size on screen.
  function addZoom(el, svg, layer, { width, height, proj, paint, hover }) {
    const zoom = d3.zoom().scaleExtent([1, MAX_ZOOM]).extent([[0, 0], [width, height]]).translateExtent([[0, 0], [width, height]])
      // One finger scrolls the page until the map is zoomed in; then it moves the map.
      .filter((e) => (e.touches ? e.touches.length > 1 || view.t.k > 1 : (!e.ctrlKey || e.type === 'wheel') && !e.button))
      .on('zoom', (e) => {
        view.t = e.transform;
        layer.attr('transform', e.transform);
        svg.style('touch-action', e.transform.k > 1 ? 'none' : 'pan-x pan-y');
        paint(e.transform.k);
        hover.hide();
        if (e.sourceEvent && e.sourceEvent.type === 'mousemove') svg.style('cursor', 'grabbing');
        if (e.sourceEvent) { view.target = null; zoomTo.value = e.transform.k > 1 ? 'custom' : ''; }
      })
      // The hand shows only during a drag. When the map stops, show what is now under the pointer.
      .on('end', () => { svg.style('cursor', null); hover.refresh(); });
    const go = (t) => {
      view.target = t;
      svg.transition().duration(zoomMs()).call(zoom.transform, t).on('end', () => { view.target = null; });
    };
    const by = (f) => {
      const from = view.target || view.t, k = Math.max(1, Math.min(MAX_ZOOM, from.k * f));
      const [x, y] = from.invert([width / 2, height / 2]);
      zoomTo.value = k > 1 ? 'custom' : '';
      go(zoom.constrain()(d3.zoomIdentity.translate(width / 2 - k * x, height / 2 - k * y).scale(k), [[0, 0], [width, height]], zoom.translateExtent()));
    };
    view.jump = (region) => {
      const sites = region ? allSites.filter((d) => d.region === region) : [];
      if (!sites.length) { go(d3.zoomIdentity); return; }
      const [[w, n], [e, s]] = siteBox(sites), pts = [[w, n], [e, n], [w, s], [e, s]].map(proj);
      const [x0, x1] = d3.extent(pts, (p) => p[0]), [y0, y1] = d3.extent(pts, (p) => p[1]);
      const k = Math.max(1, Math.min(MAX_ZOOM, 1 / Math.max((x1 - x0) / width, (y1 - y0) / height)));
      const t = d3.zoomIdentity.translate(width / 2 - k * (x0 + x1) / 2, height / 2 - k * (y0 + y1) / 2).scale(k);
      go(zoom.constrain()(t, [[0, 0], [width, height]], zoom.translateExtent()));
    };
    const ctl = document.createElement('div');
    ctl.className = 'map-ctl';
    [['+', 'Zoom in', () => by(2)], ['−', 'Zoom out', () => by(0.5)], ['⟲', 'Reset view', () => { zoomTo.value = ''; go(d3.zoomIdentity); }]].forEach(([text, label, run]) => {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = text; b.title = label; b.setAttribute('aria-label', label);
      b.addEventListener('click', run);
      ctl.appendChild(b);
    });
    el.appendChild(ctl);
    svg.call(zoom).call(zoom.transform, view.t);
  }

  // The dots for the Esri map. The same list comes back until the choice changes, so the map redraws thousands of dots only then.
  let arcDotsFor = null, arcDotList = [];
  function arcDots(shown) {
    const choice = registry ? [state.region, ...state.off, ...statusesOff].join('|') : null;
    if (choice !== arcDotsFor) {
      arcDotsFor = choice;
      arcDotList = choice === null ? [] : registry.filter(shown);
    }
    return arcDotList;
  }

  // matching: the sites that pass the page's filters. The map draws those whose region is switched on.
  function drawMap(el, matching) {
    drawSwitches(matching);
    const rows = matching.filter((d) => onMap(d.region));
    const inRegions = (d) => onMap(d.region) && (!state.region || d.region === state.region);
    const dotShown = (d) => !statusesOff.has(d.status) && inRegions(d);
    drawStatuses(inRegions);
    zoomToLabel.hidden = !!state.region; // the page's region filter already zooms to its region
    if (arcReady) {
      view.jump = null;
      const jump = !state.region && EE.REGIONS.includes(zoomTo.value) ? zoomTo.value : '';
      EEArcMap.draw(el, rows, { region: state.region || jump, focus: jump ? allSites.filter((d) => d.region === jump) : matching, siteColor: siteColor(), linesOf: siteLines, dots: arcDots(dotShown), dotColorOf: (d) => EE.statusColor(d.status), dotLinesOf: dotLines, makeTip })
        .catch((e) => { console.warn('ArcGIS map failed:', e.message); arcReady = false; drawMap(el, matching); });
      return;
    }
    d3.select(el).select('svg').interrupt();
    el.replaceChildren();
    const width = el.clientWidth || 800;
    if (view.region !== state.region) { view.t = d3.zoomIdentity; view.target = null; zoomTo.value = ''; }
    const t = view.target || view.t, ratio = view.width ? width / view.width : 1;
    Object.assign(view, { t: d3.zoomIdentity.translate(t.x * ratio, t.y * ratio).scale(t.k), target: null, width, region: state.region });
    // Countries that hold at least one of the sites shown get a darker fill.
    const hosts = world.countries.filter((f) => rows.some((d) => d3.geoContains(f, [+d.lon, +d.lat])));
    // Whole world by default; with a region filter, zoom to that region's sites plus a margin.
    let focus = { type: 'FeatureCollection', features: world.countries };
    if (state.region && matching.length) focus = { type: 'MultiPoint', coordinates: siteBox(matching) };
    const height = Math.round(width * (state.region ? 0.56 : 0.5));
    const proj = d3.geoNaturalEarth1().fitExtent([[8, 8], [width - 8, height - 8]], focus);
    const path = d3.geoPath(proj);
    const svg = d3.select(el).append('svg').attr('width', width).attr('height', height)
      .attr('role', 'img').attr('aria-label', 'World map of tracked data center sites, sized by IT capacity, and other data centers coloured by status');
    const clip = 'map-clip';
    svg.append('clipPath').attr('id', clip).append('rect').attr('width', width).attr('height', height);
    const frame = svg.append('g').attr('clip-path', `url(#${clip})`);
    frame.append('rect').attr('width', width).attr('height', height).style('fill', 'var(--sea)');
    const g = frame.append('g'); // everything that zooms
    const graticule = g.append('path').datum(d3.geoGraticule10()).attr('d', path).style('fill', 'none').style('stroke', 'var(--graticule)').style('stroke-width', 0.5);
    const hostSet = new Set(hosts);
    g.append('g').selectAll('path').data(world.countries).join('path').attr('d', path)
      .style('fill', (f) => hostSet.has(f) ? 'var(--land-host)' : 'var(--land)');
    const borders = g.append('path').datum(world.borders).attr('d', path).style('fill', 'none').style('stroke', 'var(--border)').style('stroke-width', 0.5);
    let dotLayer = null, dots = [];
    if (registry) {
      dots = registry.filter(dotShown)
        .map((d) => [...proj([d.lon, d.lat]), d]).filter(([x, y]) => x >= 0 && x <= width && y >= 0 && y <= height);
      // One path of zero-length round-capped strokes per status: thousands of dots, a few elements.
      const byStatus = d3.group(dots, (p) => p[2].status);
      dotLayer = g.append('g').attr('id', 'registry-layer').style('fill', 'none').style('stroke-opacity', 0.75).style('stroke-width', 2.5).style('stroke-linecap', 'round');
      dotLayer.selectAll('path').data([...byStatus]).join('path')
        .attr('d', ([, pts]) => pts.map(([x, y]) => `M${x.toFixed(3)},${y.toFixed(3)}h0`).join(''))
        .style('stroke', ([status]) => `var(--st-${status})`);
    }
    const r = d3.scaleSqrt().domain([0, 600]).range([0, Math.max(10, width / 40)]);
    const tip = makeTip(el);
    const circles = g.append('g').selectAll('circle').data(rows.slice().sort((a, b) => b.it_mw - a.it_mw)).join('circle')
      .attr('cx', (d) => proj([d.lon, d.lat])[0]).attr('cy', (d) => proj([d.lon, d.lat])[1])
      .style('fill', 'var(--fg)').style('fill-opacity', 0.18)
      .style('stroke', 'var(--fg)');
    const hover = addHover(svg, tip, dots);
    // Lines, dots and circles keep their size on screen, so zooming in pulls crowded sites apart.
    addZoom(el, svg, g, { width, height, proj, hover, paint(k) {
      graticule.style('stroke-width', 0.5 / k);
      borders.style('stroke-width', 0.5 / k);
      if (dotLayer) dotLayer.style('stroke-width', Math.min(6, 2.5 + Math.log2(k) * 0.7) / k);
      circles.attr('r', (d) => Math.max(3, r(d.it_mw)) / k).style('stroke-width', 1 / k);
    } });
  }

  function barFrame(el, rows, labelOf, maxVal, tickFmt, ariaLabel, right = 56) {
    el.replaceChildren();
    const width = el.clientWidth || 400, rowH = 24, topPad = 22;
    const svg = d3.select(el).append('svg').attr('width', width).attr('role', 'img').attr('aria-label', ariaLabel);
    const names = svg.append('g').selectAll('text').data(rows).join('text').attr('class', 'strong').text(labelOf);
    const left = Math.min(width * 0.48, (d3.max(names.nodes(), (n) => n.getComputedTextLength()) || 0) + 14);
    const height = topPad + rows.length * rowH + 8;
    svg.attr('height', height);
    const x = d3.scaleLinear().domain([0, Math.max(1, maxVal)]).nice().range([left, width - right]);
    const ticks = x.ticks(Math.max(2, Math.floor((width - left - right) / 70)));
    const ax = svg.insert('g', ':first-child');
    ax.selectAll('line').data(ticks).join('line').attr('x1', x).attr('x2', x).attr('y1', topPad - 4).attr('y2', height - 8).style('stroke', 'var(--grid)');
    ax.selectAll('text').data(ticks).join('text').attr('x', x).attr('y', topPad - 8).attr('text-anchor', 'middle').text(tickFmt);
    const y = (i) => topPad + i * rowH + rowH / 2;
    names.attr('x', left - 10).attr('y', (d, i) => y(i) + 4).attr('text-anchor', 'end');
    return { svg, x, y, rowH, width };
  }

  const PREMIUM_ROWS = 30;
  function drawPremium(el, zrows) {
    if (!zrows.length) { el.replaceChildren(); return; }
    const wide = el.clientWidth >= 480; // a phone has no room for the median next to n/a; the tooltip gives it
    const { svg, x, y, rowH, width } = barFrame(el, zrows, (d) => d.zone_name, d3.max(zrows, (d) => Math.max(d.tariff, d.wholesale || 0)) * 1.05, (t) => '$' + t, 'Wholesale price and business tariff per grid zone, sorted by premium', wide ? 130 : 56);
    const g = svg.append('g').selectAll('g').data(zrows).join('g');
    // Zones without a wholesale price show the tariff alone.
    const priced = g.filter((d) => d.wholesale != null), rowY = (d) => y(zrows.indexOf(d));
    priced.append('line').attr('x1', (d) => x(d.wholesale)).attr('x2', (d) => x(d.tariff)).attr('y1', rowY).attr('y2', rowY).style('stroke', 'var(--axis)').style('stroke-width', 2);
    priced.append('circle').attr('cx', (d) => x(d.wholesale)).attr('cy', rowY).attr('r', 4.5).style('fill', 'var(--panel)').style('stroke', 'var(--muted)').style('stroke-width', 2);
    g.append('circle').attr('cx', (d) => x(d.tariff)).attr('cy', (d, i) => y(i)).attr('r', 5).style('fill', 'var(--c0)');
    g.append('text').attr('x', (d) => x(Math.max(d.tariff, d.wholesale || 0)) + 9).attr('y', (d, i) => y(i) + 4).text((d) => (d.premium_pct == null ? (wide ? `n/a (${d.vs_median_pct > 0 ? '+' : ''}${d.vs_median_pct}% vs median)` : 'n/a') : (d.premium_pct >= 0 ? '+' : '') + d.premium_pct + '%'));
    const tip = makeTip(el);
    g.append('rect').attr('width', width).attr('y', (d, i) => y(i) - rowH / 2).attr('height', rowH).style('fill', 'transparent')
      .on('pointerenter', (e, d) => tip.show(e, [[d.zone_name, ''], ...(d.wholesale == null ? [] : [[`Wholesale $${d.wholesale}/MWh`, 'm'], [d.wholesale_note, 'm']]), [`Business tariff $${d.tariff}/MWh`, 'm'], [d.tariff_note, 'm'], [`Premium ${EE.pctText(d.premium_pct)}`, ''], [`Tariff ${EE.vsMedianText(d.vs_median_pct)} of all zones ($${d.median}/MWh)`, 'm'], ...(d.premium_note ? [[d.premium_note, 'm']] : [])]))
      .on('pointermove', (e) => tip.move(e)).on('pointerleave', () => tip.hide());
  }

  function drawSavings(el, rows) {
    const top = rows.slice().sort((a, b) => b.saving_musd - a.saving_musd).slice(0, 12);
    if (!top.length) { el.replaceChildren(); return; }
    const { svg, x, y, rowH } = barFrame(el, top, (d) => { const t = `${d.operator} ${d.site}`; return t.length > 34 ? t.slice(0, 33) + '…' : t; }, d3.max(top, (d) => d.saving_musd), (t) => '$' + t + 'M', 'Top 12 sites by estimated yearly saving from their best alternative', 70);
    const tip = makeTip(el);
    svg.append('g').selectAll('rect').data(top).join('rect')
      .attr('x', x(0)).attr('y', (d, i) => y(i) - (rowH - 10) / 2).attr('height', rowH - 10).attr('rx', 2)
      .attr('width', (d) => Math.max(0, x(Math.max(0, d.saving_musd)) - x(0)))
      .style('fill', (d) => color(EE.ALTERNATIVES[d.best_key].color))
      .on('pointerenter', (e, d) => tip.show(e, siteLines(d))).on('pointermove', (e) => tip.move(e)).on('pointerleave', () => tip.hide());
    svg.append('g').selectAll('text').data(top).join('text')
      .attr('x', (d) => x(Math.max(0, d.saving_musd)) + 6).attr('y', (d, i) => y(i) + 4).text((d) => `${upTo(d)}$${fmt1(d.saving_musd)}M`);
  }

  function drawTable(rows) {
    const { col, dir } = state.sort;
    const sorted = rows.slice().sort((a, b) => {
      const v = typeof a[col] === 'number' ? a[col] - b[col] : String(a[col]).localeCompare(String(b[col]));
      return dir === 'ascending' ? v : -v;
    });
    document.querySelectorAll('#sites th').forEach((th) => {
      if (th.dataset.col === col) th.setAttribute('aria-sort', dir); else th.removeAttribute('aria-sort');
    });
    const tbody = document.querySelector('#sites tbody');
    tbody.replaceChildren(...sorted.map((d) => {
      const tr = document.createElement('tr');
      [[d.site, 1], [d.operator, 1], [d.zone_name, 1], [upTo(d) + fmt(d.it_mw) + (CAPACITY_MARK[d.capacity_basis] || '')], [upTo(d) + fmt1(d.energy_gwh)], [upTo(d) + fmt1(d.cost_musd)], [d.premium_pct == null ? 'n/a' : String(d.premium_pct)], [String(d.tariff_vs_median_pct)], [upTo(d) + fmt(d.water_km3)], [upTo(d) + fmt1(d.co2_kt)], [d.best_alt, 1], [(d.saving_musd > 0 ? upTo(d) : '') + fmt1(d.saving_musd)], [String(d.score)]]
        .forEach(([v, left]) => { const td = document.createElement('td'); td.textContent = v; if (left) td.className = 't-left'; tr.appendChild(td); });
      return tr;
    }));
    document.getElementById('table-count').textContent = `${sorted.length} site${sorted.length === 1 ? '' : 's'} shown. Click a column to sort. * IT capacity is an estimate: most operators do not publish it per site. † Only the planned or largest size is published, so the site may run below it: read its figures as at most (≤) this much.`;
  }

  function showFreshness(zones, status) {
    const f = EE.freshness(zones);
    const el = document.getElementById('freshness');
    const when = status && status.run_at ? ` Last data run ${new Date(status.run_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}.` : '';
    el.textContent = f.refreshed
      ? `${f.refreshed} of ${f.total} grid values come from public sources (${f.sources.join(', ')})${f.refreshed < f.total ? '; the rest have not refreshed lately' : ''}.${when} `
      : `No grid values yet: the hourly data job has not run.${when} `;
    const a = document.createElement('a');
    a.href = 'data.html#freshness';
    a.textContent = 'See sources and dates';
    el.append(a);
    if (f.refreshed) document.querySelector('.banner .wrap').textContent = 'Grid values come from free public sources, each with its date on the data page; site figures are estimates. All costs in US dollars.';
  }

  function render() {
    const all = EE.computeSites(data.sites, data.zones, state.region);
    const q = state.search;
    const rows = q ? all.filter((d) => [d.site, d.operator, d.city, d.zone_name].join(' ').toLowerCase().includes(q)) : all;
    current = rows;
    const t = EE.totals(rows);
    const z = EE.zonePremium(rows, data.zones);
    const f = { sites: fmt, it_mw: fmt, energy_twh: fmt1, cost_musd: fmt, premium_pct: (v) => (v == null ? 'n/a' : fmt(v)), water_mm3: fmt1, saving_musd: fmt };
    document.querySelectorAll('[data-k]').forEach((el) => { el.textContent = rows.length ? f[el.dataset.k](t[el.dataset.k]) : '—'; });

    const take = document.getElementById('takeaway');
    if (!rows.length) {
      take.textContent = 'No sites match this filter.';
    } else {
      take.textContent = `Across ${fmt(t.sites)} sites, estimated energy use is ${fmt1(t.energy_twh)} TWh a year, costing about $${fmt(t.cost_musd)}M. ` +
        (z[0].premium_pct == null ? 'Buying' : `${z[0].zone_name} has the highest power premium at ${z[0].premium_pct}%, and buying`) + ` what each site's best alternative can supply could save about $${fmt(t.saving_musd)}M a year.`;
    }
    drawMap(document.getElementById('map'), rows);
    drawPremium(document.getElementById('premium'), z.slice(0, PREMIUM_ROWS));
    document.getElementById('premium-more').textContent = z.length > PREMIUM_ROWS ? `Showing ${PREMIUM_ROWS} of ${z.length} zones. Pick a region to see the rest.` : '';
    drawSavings(document.getElementById('savings'), rows);
    drawTable(rows);
    showUsGrid();
  }

  // US zones: demand, NERC's reliability ratings and the interconnection queue.
  const usGrid = document.getElementById('us-grid');
  let usGridReady = false;
  const showUsGrid = () => { usGrid.hidden = !usGridReady || !['', 'North America'].includes(state.region); };
  async function loadUsGrid() {
    let rows, demand;
    try {
      [rows, demand] = await Promise.all([d3.csv(EE.dataUrl('data/baseline/us_grid.csv')), d3.csv(EE.dataUrl('data/us_demand.csv'))]);
    } catch (e) { return; } // the portal works without it
    const byArea = new Map(demand.map((d) => [d.area, d]));
    const names = new Map(data.zones.map((z) => [z.zone, z.zone_name]));
    const pct1 = (v) => `${(+v).toFixed(1)}%`;
    const parts = demand.filter((d) => d.kind === 'interconnection');
    document.getElementById('us-grid-demand').textContent = parts.length
      ? `Average demand over the latest 24 hours: ${parts.map((d) => `${d.area} Interconnection ${fmt1(+d.avg_gw_24h)} GW`).join(', ')}. Data to ${d3.min(parts, (d) => d.as_of).replace('T', ' ')}:00 UTC.` : '';
    document.getElementById('us-grid-rows').replaceChildren(...rows.map((d) => {
      const use = byArea.get(d.operator_code), tr = document.createElement('tr');
      [[names.get(d.zone) || d.zone, 1], [d.operator, 1], [d.interconnection, 1], [use ? fmt1(+use.avg_gw_24h) : 'n/a'], [d.nerc_winter_risk, 1], [d.nerc_long_term_risk.replace(/(\d{4})-(\d{4})/g, '$1–$2'), 1],
        [pct1(d.margin_2027_pct)], [`${pct1(d.margin_2030_pct)} (${pct1(d.target_2030_pct)})`], [`${Math.round(d.queue_gw)} (${Math.round(d.queue_agreed_gw)})`]]
        .forEach(([v, left]) => { const td = document.createElement('td'); td.textContent = v; if (left) td.className = 't-left'; tr.appendChild(td); });
      return tr;
    }));
    usGridReady = true;
    showUsGrid();
  }

  // One line linking to the trends page while any price spike is current.
  async function showAlerts() {
    let doc;
    try { doc = await d3.json(EE.dataUrl('data/history/alerts.json')); } catch (e) { return; }
    const active = doc.alerts.filter((a) => a.active);
    if (!active.length) return;
    const el = document.getElementById('alert-line'), a = document.createElement('a');
    a.href = `trends.html?zone=${encodeURIComponent(active[0].zones[0])}`;
    a.textContent = 'See trends and alerts';
    el.append(`Power prices are spiking now: ${active.map((x) => x.name).join(', ')}. `, a);
    el.hidden = false;
  }

  render();
  loadRegistry();
  loadUsGrid();
  showAlerts();
  showFreshness(data.zones, await EE.loadStatus());
  let lastW = window.innerWidth;
  window.addEventListener('resize', () => { if (Math.abs(window.innerWidth - lastW) > 20) { lastW = window.innerWidth; render(); } });
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', render);
})();
