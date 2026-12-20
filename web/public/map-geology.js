// FracView — geology on the map: the fluorescence in the wells' samples, and
// the Duvernay shelf from the Alberta Geological Survey's models.
//
//   Fluorescence  each well whose sample descriptions saw fluorescence (or a
//                 cut), its fluorescent runs lit along its path in the
//                 fluorescence colours (logs.js), the other wells faded. The
//                 runs come with the local set's pads.json rows (`fl`, `flr`:
//                 scripts/build_fluor.py); where no well has them the row is
//                 not offered.
//   Duvernay shelf the shale basins of the AGS Duvernay model, the Leduc reefs
//                 and platforms (the carbonate shelf) the Duvernay ends
//                 against, the West Shale Basin's carbonate zone and the
//                 Cooking Lake platform (data/models/shelf.geojson:
//                 scripts/build_ags_models.py). Open Government Licence –
//                 Alberta: the AER / AGS is named in the map's attribution.
//   Duvernay model the AGS Duvernay property model (MOD 2019-02) as a map: one
//                 property at a time (TOC, porosity, carbonate -- each the
//                 mean over the formation's thickness -- and the pressure
//                 gradient, temperature gradient and condensate-gas ratio),
//                 laid on as an image (data/models/dv_props.json and
//                 dv_props/<property>-<theme>.png: scripts/build_dv_model.py),
//                 with its colour key. OGL – Alberta, credited as the shelf is.
//
// All are settings (localStorage stratum.mapFluor, stratum.mapShelf,
// stratum.mapDvProp: the property shown, or none).
(() => {
'use strict';
if (typeof map === 'undefined' || typeof afterLayers !== 'function') return;
const SL = window.StratumLogs;
const K_FL = 'stratum.mapFluor', K_SH = 'stratum.mapShelf';
const dark = () => document.documentElement.dataset.theme === 'dark';
const get = k => { try { return localStorage.getItem(k) === '1'; } catch (e) { return false; } };
const put = (k, on) => { try { localStorage.setItem(k, on ? '1' : '0'); } catch (e) { /* private mode */ } };
const fc = f => ({ type: 'FeatureCollection', features: f });
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
let dvDoc = null;           // the Duvernay model's maps (data/models/dv_props.json), once loaded
const FL = () => [1, 2, 3].map(l => (SL && SL.ink ? SL.ink('fluor', l) : ['#8fae4f', '#c9ef4f', '#f5ff8c'][l - 1]));

// ---------- the legend rows ----------
const legend = document.querySelector('.legend'), charted = document.getElementById('charted');
const row = (id, swatch, text, title) => {
  const l = document.createElement('label');
  l.className = 'row qk'; l.hidden = true; l.title = title;
  l.innerHTML = `<input type="checkbox" id="${id}"> ${swatch} ${text}`;
  if (legend) legend.insertBefore(l, charted ? charted.closest('label') : null);
  return l;
};
const flRow = row('fluor-on', '<span class="d fl-sw" style="box-shadow:none"></span>', 'fluorescence in the samples',
  'Light up the wells whose sample descriptions saw fluorescence or a cut, along the runs where they did (F)');
const shRow = row('shelf-on', '<span class="l thin sh-sw" style="border-top-width:3px"></span>', 'Duvernay shelf (AGS)',
  'The Duvernay’s shale basins and the Leduc reefs and platforms they end against: the shelf edge (Alberta Geological Survey models)');
const dvRow = row('dv-on', '<span class="l thin dv-sw" style="border-top-width:6px;opacity:1"></span>', 'Duvernay model (AGS)',
  'The Alberta Geological Survey’s Duvernay property model as a map: TOC, porosity, carbonate, pressure, temperature or condensate-gas ratio');
const dvSel = document.createElement('select');
dvSel.setAttribute('aria-label', 'Duvernay model property shown on the map');
dvSel.style.cssText = 'font:11.5px/1.2 inherit;margin-left:auto;max-width:120px;background:var(--btn);color:var(--ink);border:1px solid var(--btn-line);border-radius:6px;padding:1px 3px';
dvRow.append(dvSel);
const dvKey = document.createElement('div');
dvKey.className = 'dv-key'; dvKey.hidden = true;
dvKey.style.cssText = 'padding-left:22px;margin:2px 0 6px;max-width:230px;font-size:10.5px;line-height:1.35;color:var(--mut)';
dvRow.after(dvKey);
const flBox = flRow.querySelector('input'), shBox = shRow.querySelector('input'), dvBox = dvRow.querySelector('input');
const swatches = () => {
  const c = FL(), s = flRow.querySelector('.fl-sw');
  if (s) s.style.background = `linear-gradient(90deg,${c[0]},${c[1]},${c[2]})`;
  const h = shRow.querySelector('.sh-sw'); if (h) h.style.borderColor = dark() ? '#6fb0ea' : '#1f6fb5';
  const v = dvRow.querySelector('.dv-sw'), r = dvDoc && dvDoc.ramp && dvDoc.ramp[dark() ? 'dark' : 'light'];
  if (v) v.style.borderImage = r ? `linear-gradient(90deg,${r.join(',')}) 1` : '';
};
swatches();

// ---------- fluorescence ----------
// a point at a fractional index along a path
const along = (path, f) => {
  const i = Math.max(0, Math.min(path.length - 1, Math.floor(f))), j = Math.min(path.length - 1, i + 1), t = Math.max(0, Math.min(1, f - i));
  return [path[i][0] + (path[j][0] - path[i][0]) * t, path[i][1] + (path[j][1] - path[i][1]) * t];
};
function runLine(path, a, b) {
  const pts = [along(path, a)];
  for (let k = Math.floor(a) + 1; k < b; k++) pts.push(path[k]);
  pts.push(along(path, b));
  // a run within one point of a vertical well: a short tick, so it still shows
  if (pts.length === 2 && pts[0][0] === pts[1][0] && pts[0][1] === pts[1][1]) return null;
  return pts;
}
function fluorData() {
  const lines = [], dots = [];
  const sets = typeof SETS !== 'undefined' ? SETS : [];
  for (const S of sets) for (const p of S.pads) for (const w of p.wells) {
    if (!(w.fl >= 1) || !w.path || !w.path.length) continue;
    const props = { wa: w.wa, l: w.fl };
    let best = null;
    for (const [a, b, l] of w.flr || []) {
      const pts = runLine(w.path, a, b);
      if (pts) lines.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: pts }, properties: { wa: w.wa, l } });
      if (!best || l > best.l || (l === best.l && b - a > best.b - best.a)) best = { a, b, l };
    }
    // a dot at the well's best run (where it shows best), or at the well
    const at = best ? along(w.path, (best.a + best.b) / 2) : w.path[w.path.length - 1];
    dots.push({ type: 'Feature', geometry: { type: 'Point', coordinates: at }, properties: props });
  }
  return { lines: fc(lines), dots: fc(dots), n: dots.length };
}
// with the fluorescence on, the wells without it fade, and so do the pads
// with none of them
let saved = null;
function fade(on) {
  if (!map.getLayer('laterals')) return;
  const P = (id, k) => (map.getLayer(id) ? map.getPaintProperty(id, k) : undefined);
  if (!saved) saved = { lat: P('laterals', 'line-opacity'), toe: P('toes', 'circle-opacity'), pad: P('pads', 'circle-opacity'), padS: P('pads', 'circle-stroke-opacity') };
  const set = (id, k, v) => { if (map.getLayer(id)) map.setPaintProperty(id, k, v); };
  const lit = ['>=', ['get', 'fl'], 1];
  set('laterals', 'line-opacity', on ? ['case', lit, 1, .2] : saved.lat);
  set('toes', 'circle-opacity', on ? ['case', lit, 1, .2] : (saved.toe == null ? 1 : saved.toe));
  const ids = [];
  if (on) for (const S of (typeof SETS !== 'undefined' ? SETS : [])) for (const p of S.pads) if (p.wells.some(w => w.fl >= 1)) ids.push(p.id);
  const padLit = ['in', ['get', 'id'], ['literal', ids]];
  set('pads', 'circle-opacity', on ? ['case', padLit, 1, .15] : (saved.pad == null ? 1 : saved.pad));
  set('pads', 'circle-stroke-opacity', on ? ['case', padLit, 1, .2] : (saved.padS == null ? 1 : saved.padS));
}
function fluorPaint() {
  const c = FL(), dk = dark(), col = ['match', ['get', 'l'], 1, c[0], 2, c[1], c[2]];
  const set = (id, k, v) => { if (map.getLayer(id)) map.setPaintProperty(id, k, v); };
  set('fluor-glow', 'line-color', dk ? col : '#ecff3d'); set('fluor-glow', 'line-opacity', dk ? .45 : .75);
  set('fluor-line', 'line-color', col);
  set('fluor-dot', 'circle-color', col); set('fluor-dot', 'circle-stroke-color', dk ? '#0b1015' : '#ffffff');
  set('fluor-halo', 'circle-color', dk ? col : '#ecff3d'); set('fluor-halo', 'circle-opacity', dk ? .35 : .6);
}
function fluorLayers() {
  if (map.getSource('fluor-runs')) return;
  const before = map.getLayer('laterals-hl-halo') ? 'laterals-hl-halo' : map.getLayer('pads') ? 'pads' : undefined;
  map.addSource('fluor-runs', { type: 'geojson', data: fc([]) });
  map.addSource('fluor-dots', { type: 'geojson', data: fc([]) });
  const z = (a, b) => ['interpolate', ['linear'], ['zoom'], 8, a, 13, b];
  const vis = { visibility: 'none', 'line-cap': 'round', 'line-join': 'round' };
  map.addLayer({ id: 'fluor-halo', type: 'circle', source: 'fluor-dots', layout: { visibility: 'none' },
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, ['+', 3, ['get', 'l']], 12, ['+', 9, ['*', 2, ['get', 'l']]]], 'circle-blur': .8 } }, before);
  map.addLayer({ id: 'fluor-glow', type: 'line', source: 'fluor-runs', layout: vis,
    paint: { 'line-width': z(['+', 4, ['get', 'l']], ['+', 9, ['*', 2, ['get', 'l']]]), 'line-blur': z(2, 5) } }, before);
  map.addLayer({ id: 'fluor-line', type: 'line', source: 'fluor-runs', layout: vis,
    paint: { 'line-width': z(['+', 1.2, ['*', .4, ['get', 'l']]], ['+', 2.6, ['*', .8, ['get', 'l']]]) } }, before);
  map.addLayer({ id: 'fluor-dot', type: 'circle', source: 'fluor-dots', layout: { visibility: 'none' },
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 6, ['+', 1.2, ['*', .5, ['get', 'l']]], 12, ['+', 2.5, ['get', 'l']]], 'circle-stroke-width': 1 } }, before);
  fluorPaint();
}
function fluorUpdate() {
  if (!map.getSource('fluor-runs')) return;
  const d = fluorData();
  map.getSource('fluor-runs').setData(d.lines);
  map.getSource('fluor-dots').setData(d.dots);
  if (flBox.checked) fade(true);
}
function anyFluor() {
  const sets = typeof ALL_SETS !== 'undefined' ? ALL_SETS : [];
  return sets.some(S => S.pads.some(p => p.wells.some(w => w.fl >= 1)));
}
function setFluor(on) {
  flBox.checked = on; put(K_FL, on);
  fluorLayers();
  if (on) fluorUpdate();
  ['fluor-halo', 'fluor-glow', 'fluor-line', 'fluor-dot'].forEach(id => { if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); });
  fade(on);
}

// ---------- the Duvernay shelf ----------
let shelf = null;
const SHELF_URL = 'data/models/shelf.geojson';
const shelfReady = fetch(SHELF_URL).then(r => (r.ok ? r.json() : null)).then(d => { shelf = d && Array.isArray(d.features) ? d : null; return shelf; }).catch(() => null);
const INK = () => dark()
  ? { reef: '#5aa6ec', reefOp: .28, leduc: '#4a90d4', leducOp: .12, edge: '#7cc0ff', basin: '#c9935a', carb: '#7fb6e6', cook: '#9cc8ee', duv: '#c9935a' }
  : { reef: '#1f6fb5', reefOp: .22, leduc: '#2a7cc4', leducOp: .1, edge: '#155c9c', basin: '#8a5a2b', carb: '#3f7fb8', cook: '#5f95c4', duv: '#8a5a2b' };
function shelfPaint() {
  const k = INK(), set = (id, p, v) => { if (map.getLayer(id)) map.setPaintProperty(id, p, v); };
  set('shelf-leduc', 'fill-color', k.leduc); set('shelf-leduc', 'fill-opacity', k.leducOp);
  set('shelf-reef', 'fill-color', k.reef); set('shelf-reef', 'fill-opacity', k.reefOp);
  set('shelf-edge', 'line-color', k.edge);
  set('shelf-basin', 'line-color', k.basin);
  set('shelf-carb', 'line-color', k.carb);
  set('shelf-cook', 'line-color', k.cook);
}
function shelfLayers() {
  if (!shelf || map.getSource('shelf')) return;
  const credit = 'Duvernay shelf: Alberta Energy Regulator / Alberta Geological Survey (OGL – Alberta)';
  map.addSource('shelf', { type: 'geojson', data: shelf, attribution: credit });
  // under everything the wells draw, and under the permit areas
  const before = map.getLayer('areas-fill') ? 'areas-fill' : map.getLayer('quakes') ? 'quakes' : map.getLayer('laterals-halo') ? 'laterals-halo' : undefined;
  const kind = k => ['==', ['get', 'kind'], k], vis = { visibility: 'none' };
  map.addLayer({ id: 'shelf-leduc', type: 'fill', source: 'shelf', filter: kind('leduc'), layout: vis, paint: {} }, before);
  map.addLayer({ id: 'shelf-reef', type: 'fill', source: 'shelf', filter: kind('reef'), layout: vis, paint: {} }, before);
  map.addLayer({ id: 'shelf-cook', type: 'line', source: 'shelf', filter: kind('cooking'), layout: vis,
    paint: { 'line-width': 1, 'line-dasharray': [1, 2], 'line-opacity': .8 } }, before);
  map.addLayer({ id: 'shelf-carb', type: 'line', source: 'shelf', filter: kind('carb'), layout: vis,
    paint: { 'line-width': 1.2, 'line-dasharray': [2, 2], 'line-opacity': .9 } }, before);
  map.addLayer({ id: 'shelf-basin', type: 'line', source: 'shelf', filter: kind('basin'), layout: vis,
    paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 5, 1, 10, 2], 'line-dasharray': [4, 2], 'line-opacity': .9 } }, before);
  // the shelf edge: where the reefs and platform meet the basin
  map.addLayer({ id: 'shelf-edge', type: 'line', source: 'shelf', filter: ['any', kind('reef'), kind('leduc')], layout: vis,
    paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 5, .8, 10, 1.8], 'line-opacity': .9 } }, before);
  shelfPaint();
  // a click on the shelf (where no well or pad is) names what is there
  map.on('click', e => {
    if (!shBox.checked) return;
    if (typeof pickAt === 'function' && pickAt(e.point)) return;
    const f = map.queryRenderedFeatures(e.point, { layers: ['shelf-reef', 'shelf-leduc'] })[0]
      || map.queryRenderedFeatures([[e.point.x - 4, e.point.y - 4], [e.point.x + 4, e.point.y + 4]], { layers: ['shelf-basin', 'shelf-carb', 'shelf-cook'] })[0];
    if (!f) return;
    const p = f.properties;
    new maplibregl.Popup({ closeButton: true, maxWidth: '320px' }).setLngLat(e.lngLat)
      .setHTML(`<div class="pop"><b>${esc(p.name)}</b><div class="facts">${esc(p.what || '')}<br><small>Alberta Geological Survey (AER), Open Government Licence – Alberta. Below the surface, the Layers button draws these in 3D.</small></div></div>`).addTo(map);
  });
}
function setShelf(on) {
  shBox.checked = on; put(K_SH, on);
  shelfLayers();
  ['shelf-leduc', 'shelf-reef', 'shelf-cook', 'shelf-carb', 'shelf-basin', 'shelf-edge'].forEach(id => { if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none'); });
}

// ---------- the Duvernay property model ----------
const K_DV = 'stratum.mapDvProp', DV_URL = 'data/models/dv_props.json';
const dvReady = fetch(DV_URL).then(r => (r.ok ? r.json() : null)).then(d => { dvDoc = d && Array.isArray(d.maps) && d.maps.length && Array.isArray(d.bounds) ? d : null; return dvDoc; }).catch(() => null);
const dvGet = () => { try { return localStorage.getItem(K_DV) || ''; } catch (e) { return ''; } };
const dvPut = k => { try { localStorage.setItem(K_DV, k || ''); } catch (e) { /* private mode */ } };
const dvMap = k => dvDoc && dvDoc.maps.find(m => m.k === k);
const dvUrl = k => 'data/models/dv_props/' + encodeURIComponent(k) + '-' + (dark() ? 'dark' : 'light') + '.png';
function dvLayer(k) {
  if (map.getSource('dv-prop')) { map.getSource('dv-prop').updateImage({ url: dvUrl(k), coordinates: dvDoc.bounds }); return; }
  map.addSource('dv-prop', { type: 'image', url: dvUrl(k), coordinates: dvDoc.bounds });
  // an image source takes no attribution: an empty source shown with it carries the credit
  map.addSource('dv-credit', { type: 'geojson', data: fc([]),
    attribution: 'Duvernay property model: Alberta Energy Regulator / Alberta Geological Survey (OGL – Alberta)' });
  map.addLayer({ id: 'dv-credit', type: 'line', source: 'dv-credit', layout: { visibility: 'none' } });
  // under the survey grid, the shelf and the wells: the first of those the map has
  const ids = (map.getStyle().layers || []).map(l => l.id);
  const before = ids.find(id => /^grid-/.test(id) || /^shelf-/.test(id) || ['areas-fill', 'quakes', 'laterals-halo', 'laterals'].includes(id));
  map.addLayer({ id: 'dv-prop', type: 'raster', source: 'dv-prop', layout: { visibility: 'none' },
    paint: { 'raster-opacity': .72, 'raster-fade-duration': 0 } }, before);
}
function dvKeyHtml(m) {
  const r = dvDoc.ramp[dark() ? 'dark' : 'light'];
  return `<div style="height:8px;border-radius:3px;background:linear-gradient(90deg,${r.join(',')})"></div>`
    + `<div style="display:flex;justify-content:space-between;margin-top:2px"><span>≤${esc(m.lo)}</span><span>median ${esc(m.p50)}</span><span>≥${esc(m.hi)} ${esc(m.u)}</span></div>`
    + `<div style="margin-top:3px">${esc(m.t)}, ${esc(m.what)}: the AGS Duvernay property model (MOD 2019-02), 500 m cells. A model, not measurements; Open Government Licence – Alberta.</div>`;
}
function setDv(k) {
  const m = dvMap(k);
  dvBox.checked = !!m; dvPut(m ? k : '');
  if (m) { dvSel.value = k; dvLayer(k); dvKey.innerHTML = dvKeyHtml(m); }
  dvKey.hidden = !m;
  for (const id of ['dv-prop', 'dv-credit']) if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', m ? 'visible' : 'none');
}

// ---------- wiring ----------
afterLayers(() => {
  if (anyFluor()) {
    flRow.hidden = false;
    fluorLayers();
    if (get(K_FL)) setFluor(true);
  }
  shelfReady.then(d => {
    if (!d) return;
    shRow.hidden = false;
    if (get(K_SH)) setShelf(true);
  });
  dvReady.then(d => {
    if (!d) return;
    dvSel.replaceChildren(...d.maps.map(m => new Option(m.t, m.k)));
    dvRow.hidden = false;
    swatches();
    if (dvMap(dvGet())) setDv(dvGet());
  });
});
flBox.addEventListener('change', () => setFluor(flBox.checked));
shBox.addEventListener('change', () => setShelf(shBox.checked));
dvBox.addEventListener('change', () => setDv(dvBox.checked ? dvSel.value || (dvDoc && dvDoc.maps[0].k) : ''));
dvSel.addEventListener('change', () => setDv(dvSel.value));
// the wells shown change: so do their runs
if (charted) charted.addEventListener('change', () => setTimeout(() => { if (flBox.checked) fluorUpdate(); }, 0));
addEventListener('stratum:dropped', () => setTimeout(() => { if (flBox.checked) fluorUpdate(); }, 0));
addEventListener('stratum:theme', () => { swatches(); fluorPaint(); shelfPaint(); if (flBox.checked) fade(true); if (dvBox.checked) setDv(dvSel.value); });
addEventListener('keydown', e => {
  if (e.metaKey || e.ctrlKey || e.altKey || (e.key !== 'f' && e.key !== 'F') || flRow.hidden) return;
  if (/input|select|textarea/i.test((e.target && e.target.tagName) || '') || (e.target && e.target.isContentEditable)) return;
  const ug = document.getElementById('underground');
  if (ug && ug.classList.contains('active')) return;          // the 3D view has its own
  setFluor(!flBox.checked); e.preventDefault();
});
window.stratumGeology = { setFluor, setShelf, setDv, fluorData };
})();
