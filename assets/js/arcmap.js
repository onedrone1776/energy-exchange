// Portal map on an Esri basemap, using the ArcGIS Maps SDK for JavaScript.
// Runs only when assets/js/config.js holds an ArcGIS API key (added at deploy
// time from the ARCGIS_API_KEY secret). Esri's script loads only once Esri has
// accepted the key. Without a key, or if anything fails to load, the portal
// keeps its built-in Natural Earth map.
(function () {
  const SDK = 'https://js.arcgis.com/4.31/';
  const STYLES = 'https://basemapstyles-api.arcgis.com/arcgis/rest/services/styles/v2/styles/';
  const key = (window.EE_CONFIG && window.EE_CONFIG.arcgisApiKey) || '';
  const TIMEOUT_MS = 20000;
  let ready = null;   // promise for the loaded modules
  let state = null;   // { view, layer, container, rows, tip }

  const refused = (why) => new Error(`Esri basemap did not load on ${location.origin} (${why}). Check that the ArcGIS API key allows this address and has not expired.`);

  // Ask Esri for the map style with the key before running any of its code here.
  async function checkKey(style) {
    const res = await fetch(`${STYLES}${style}?token=${encodeURIComponent(key)}`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
    const doc = await res.json().catch(() => null);
    if (!res.ok || !doc || doc.error) throw refused((doc && doc.error && doc.error.message) || 'HTTP ' + res.status);
  }

  function addCss(href) {
    if (document.querySelector(`link[href="${href}"]`)) return;
    const l = document.createElement('link');
    l.rel = 'stylesheet'; l.href = href;
    document.head.appendChild(l);
  }

  // Esri's view does not report a refused key: it only shows an empty box. So
  // load the basemap and its layers first, and reject if any of them fail.
  function loadBasemap(Basemap, style) {
    const basemap = new Basemap({ style: { id: style } });
    const late = new Promise((_, reject) => setTimeout(() => reject(new Error('timed out')), TIMEOUT_MS));
    return Promise.race([basemap.loadAll(), late]).then(() => basemap, (e) => {
      const status = e && e.details && e.details.httpStatus;
      const why = (status ? 'HTTP ' + status + ', ' : '') + ((e && e.message) || 'unknown error').split(key).join('***');
      throw refused(why);
    });
  }

  function load() {
    if (!key) return Promise.reject(new Error('No ArcGIS API key configured'));
    if (ready) return ready;
    const dark = matchMedia('(prefers-color-scheme: dark)').matches;
    const style = dark ? 'arcgis/dark-gray' : 'arcgis/light-gray';
    ready = checkKey(style).then(() => new Promise((resolve, reject) => {
      addCss(SDK + 'esri/themes/' + (dark ? 'dark' : 'light') + '/main.css');
      const s = document.createElement('script');
      s.src = SDK;
      s.onerror = () => reject(new Error('ArcGIS SDK did not load'));
      s.onload = () => window.require(
        ['esri/config', 'esri/Map', 'esri/views/MapView', 'esri/layers/GraphicsLayer', 'esri/Graphic', 'esri/geometry/Extent', 'esri/Basemap'],
        (esriConfig, Map, MapView, GraphicsLayer, Graphic, Extent, Basemap) => {
          esriConfig.apiKey = key;
          loadBasemap(Basemap, style).then((basemap) => resolve({ Map, MapView, GraphicsLayer, Graphic, Extent, basemap }), reject);
        },
        reject);
      document.head.appendChild(s);
    }));
    return ready;
  }

  function rgba(css, alpha) {
    const c = d3.color(css) || d3.color('#888');
    return [c.r, c.g, c.b, alpha];
  }

  // el: the map box; rows: sites to show; opts: { region, focus, colorOf, linesOf, makeTip }
  // focus: the sites to frame. The view moves only when they change, not when a region is switched on or off.
  async function draw(el, rows, opts) {
    const m = await load();
    if (!state || !el.contains(state.container)) {
      el.replaceChildren();
      const container = document.createElement('div');
      container.className = 'arcmap';
      el.appendChild(container);
      const layer = new m.GraphicsLayer();
      const map = new m.Map({ basemap: m.basemap, layers: [layer] });
      const view = new m.MapView({
        container, map, center: [10, 20], zoom: 1,
        constraints: { minZoom: 1, snapToZoom: false },
        popupEnabled: false,
        ui: { components: ['zoom', 'attribution'] }
      });
      const tip = opts.makeTip(el);
      state = { view, layer, container, rows: [], tip };
      view.on('pointer-move', async (e) => {
        const hit = await view.hitTest(e, { include: [layer] });
        const g = hit.results.length && hit.results[0].graphic;
        if (g && g.attributes) {
          container.style.cursor = 'pointer';
          tip.show(e.native, opts.linesOf(state.rows[g.attributes.i]));
        } else {
          container.style.cursor = '';
          tip.hide();
        }
      });
      view.on('pointer-leave', () => tip.hide());
    }
    state.rows = rows;
    const r = d3.scaleSqrt().domain([0, 600]).range([0, 26]);
    const order = rows.map((d, i) => i).sort((a, b) => rows[b].it_mw - rows[a].it_mw);
    state.layer.removeAll();
    state.layer.addMany(order.map((i) => {
      const d = rows[i], col = opts.colorOf(d.region);
      return new m.Graphic({
        geometry: { type: 'point', longitude: +d.lon, latitude: +d.lat },
        attributes: { i },
        symbol: {
          type: 'simple-marker', style: 'circle',
          size: Math.max(6, r(d.it_mw)),
          color: rgba(col, 0.55),
          outline: { color: rgba(col, 1), width: 1 }
        }
      });
    }));
    await state.view.when();
    const focus = opts.focus, focusKey = opts.region + '|' + focus.map((d) => d.site_id).join();
    if (state.focusKey === focusKey) return;
    state.focusKey = focusKey;
    if (opts.region && focus.length) {
      const lon = d3.extent(focus, (d) => +d.lon), lat = d3.extent(focus, (d) => +d.lat);
      const pad = Math.max(6, (lon[1] - lon[0]) * 0.12);
      const ext = new m.Extent({
        xmin: Math.max(-180, lon[0] - pad), xmax: Math.min(180, lon[1] + pad),
        ymin: Math.max(-60, lat[0] - pad), ymax: Math.min(80, lat[1] + pad),
        spatialReference: { wkid: 4326 }
      });
      state.view.goTo(ext).catch(() => {});
    } else {
      state.view.goTo({ center: [10, 20], zoom: 1 }).catch(() => {});
    }
  }

  window.EEArcMap = { enabled: !!key, load, draw };
})();
