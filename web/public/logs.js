// FracView — the log data a well can be coloured by, one choice for every view
// (the 3D view, the wine rack, the well section).
//
//   Gamma ray    the BC wells' LAS gamma (data/gamma.json) and the gamma curve
//                of a WellSight log
//   Rock type    the log's lithology column: the rock at each depth
//   Porosity     the log's Porosity cells: where the bar ends, %
//   Oil show     the log's Oil Show symbols, dead to strong
//   Fluorescence the sample descriptions' fluorescence and cut, none to bright
//                (scripts/build_fluor.py: a pad file's well `fluor`)
//   curves       every other curve-track curve the logs hold (ROP, total gas,
//                C1, ...), by kind, each on its own scale
//   AGS model    the Alberta Geological Survey's Duvernay property model where
//                an Alberta well passes through it: the zone (facies) and the
//                modelled TOC, porosity and carbonate of each cell (m: kinds,
//                a pad file's well `model`: scripts/build_dv_model.py). A
//                model's estimate, not a measurement, and named as one.
//
// The WellSight logs are Saskatchewan wells and not public data: they are
// built by scripts/build_sk.py into a folder outside the repo, which the local
// server mounts at data/sk/ (scripts/serve.py --mount). Where data/sk/ is
// missing (the live site) there are no Saskatchewan pads and the choices are
// gamma alone, as before.
//
// The type chosen is a setting (localStorage stratum.logType) shared by every
// window: a change fires `stratum:logtype` here and in every other open
// FracView window. Continuous types take the colours chosen for gamma
// (gamma-palettes.js); rock types and shows have colours of their own.
(() => {
'use strict';
const KEY = 'stratum.logType';
const BASE = [
  { k: 'gamma', t: 'Gamma ray', short: 'Gamma', u: 'API', kind: 'ramp' },
  { k: 'rock', t: 'Rock type', short: 'Rock type', kind: 'cat' },
  { k: 'por', t: 'Porosity', short: 'Porosity', u: '%', kind: 'por' },
  { k: 'show', t: 'Oil show', short: 'Oil show', kind: 'show' },
  { k: 'fluor', t: 'Fluorescence', short: 'Fluor.', kind: 'fluor' },
];
// the Duvernay model's kinds: the zone first, then the cells' properties
const MODEL = [
  { k: 'm:zone', t: 'Duvernay zone (AGS model)', short: 'Model zone', kind: 'zone', model: true },
  { k: 'm:toc', t: 'TOC (AGS model)', short: 'Model TOC', u: 'wt %', kind: 'ramp', model: true },
  { k: 'm:phi', t: 'Porosity (AGS model)', short: 'Model porosity', u: '%', kind: 'ramp', model: true },
  { k: 'm:carb', t: 'Carbonate (AGS model)', short: 'Model carbonate', u: '%', kind: 'ramp', model: true },
];
const isModel = k => /^m:/.test(String(k));
// the model's facies: its shales in earth tones (the organic-rich lower one
// darkest), its carbonates in the blues the rock types use
const ZONE_ORDER = [10, 9, 8, 3, 4];
const ZONE = { light: { 10: '#9c8463', 9: '#5d9fd6', 8: '#4f3624', 3: '#7a6448', 4: '#2f6aa3' },
               dark: { 10: '#b39a76', 9: '#6fb0ea', 8: '#8a6446', 3: '#9c8466', 4: '#4f8fd0' } };
const ZONE_NAMES = { 10: 'upper Duvernay shale', 9: 'middle Duvernay carbonate', 8: 'lower Duvernay shale', 3: 'East Shale Basin shale', 4: 'Leduc reef' };
const zoneName = v => (SK && SK.zones && SK.zones[Math.round(v)]) || ZONE_NAMES[Math.round(v)] || 'zone ' + v;
const dark = () => { const d = document.documentElement; return !!(d && d.dataset && d.dataset.theme === 'dark'); };
const SG = () => window.StratumGamma || null;
const fmt = (v, d = 0) => v == null || !isFinite(v) ? '–' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d });
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// ---------- the Saskatchewan set, where it is ----------
let SK = null;
const skReady = fetch('data/sk/index.json').then(r => (r.ok ? r.json() : null)).then(d => { SK = d && Array.isArray(d.pads) ? d : null; return SK; }).catch(() => null);
// (a pad or well from a file dropped on the map is kept in this browser:
// drop-store.js answers data/drop/ out of IndexedDB. It opens as a
// Saskatchewan pad does: a survey and stages, no BCER pad page)
const isSkPad = id => /^sk-/.test(String(id || ''));
const isDropPad = id => /^drop-/.test(String(id || ''));
const isDropWell = wa => /^DR\d+-/.test(String(wa || ''));
const isLocalPad = id => isSkPad(id) || isDropPad(id);
const isLocalWell = wa => /^SK/.test(String(wa || '')) || isDropWell(wa);
const padUrl = id => (isDropPad(id) ? 'data/drop/pads/' : isSkPad(id) ? 'data/sk/pads/' : 'data/region/pads/') + encodeURIComponent(id) + '.json';
const wellUrl = wa => (isDropWell(wa) ? 'data/drop/wells/' : /^SK/.test(String(wa || '')) ? 'data/sk/wells/' : 'data/wells/') + encodeURIComponent(wa) + '.json';
// how a well is named: its BCER well authorisation, or a Saskatchewan licence
const wellId = w => (w && w.licence ? 'Licence ' + w.licence + (w.prov === 'AB' ? ' (AB)' : '') : w && isDropWell(w.wa) ? (w.uwi || 'From your file') : 'WA ' + (w ? w.wa : '?'));

// ---------- the types ----------
// a curve type's name, unit and scale come from the set's index
function def(k) {
  const b = BASE.find(x => x.k === k) || MODEL.find(x => x.k === k);
  if (b) return b;
  const t = SK && SK.types && SK.types[k];
  if (!t) return { k, t: k.replace(/^[cx]:/, '').replace(/_/g, ' '), short: k.replace(/^[cx]:/, ''), u: '', kind: 'ramp' };
  const name = t.t.replace(/\s*\(rate of penetration\)/i, ' (ROP)');
  return { k, t: name, short: name.length > 16 ? name.replace(/\s*\(.*\)$/, '') : name, u: t.u || '', kind: 'ramp', curve: true };
}
function current() {
  let k = 'gamma';
  try { k = localStorage.getItem(KEY) || k; } catch (e) { /* private mode */ }
  return k;
}
function set(k) {
  if (!k) return;
  try { localStorage.setItem(KEY, k); } catch (e) { /* private mode: this window only */ }
  window.dispatchEvent(new CustomEvent('stratum:logtype', { detail: k }));
}
addEventListener('storage', e => { if (e.key === KEY) window.dispatchEvent(new CustomEvent('stratum:logtype', { detail: current() })); });

// A well's run of one type along MD: {md0, bin, v, est, from}, or null. A
// scene well carries a WellSight log as `logs` (its pad file), and a BC
// well's LAS gamma as gmd0/gbin/gv (attached from data/gamma.json).
function track(w, k) {
  if (!w) return null;
  if (k === 'fluor') return fluorTrack(w);
  if (isModel(k)) {
    const M = w.model;
    return M && M.types && Array.isArray(M.types[k]) && M.types[k].some(v => v != null) ? { md0: M.md0, bin: M.bin, v: M.types[k], model: true } : null;
  }
  const L = w.logs;
  if (L && L.types && Array.isArray(L.types[k]) && L.types[k].some(v => v != null)) return { md0: L.md0, bin: L.bin, v: L.types[k] };
  if (k === 'gamma' && Array.isArray(w.gv)) return { md0: w.gmd0, bin: w.gbin, v: w.gv, est: !!w.gest, from: w.gfrom };
  return null;
}
// fluorescence comes as the samples' runs ({iv: [[top, base, level]]}): a
// metre a bin, the highest level where samples overlap; null where none was
// described
const FL_BIN = 1;
function fluorTrack(w) {
  const F = w && w.fluor;
  if (!F || !Array.isArray(F.iv) || !F.iv.length) return null;
  if (F._t) return F._t;
  const md0 = Math.floor(F.iv[0][0] / FL_BIN) * FL_BIN, end = Math.max(...F.iv.map(r => r[1])), n = Math.max(1, Math.ceil((end - md0) / FL_BIN));
  const v = new Array(n).fill(null);
  for (const [t, b, l] of F.iv) for (let i = Math.max(0, Math.floor((t - md0) / FL_BIN)); i < Math.min(n, Math.ceil((b - md0) / FL_BIN)); i++) v[i] = v[i] == null ? l : Math.max(v[i], l);
  Object.defineProperty(F, '_t', { value: { md0, bin: FL_BIN, v, from: F.src }, enumerable: false, configurable: true });
  return F._t;
}
// a well's fluorescence: its highest level, and the runs at or above `min`
function fluor(w, min = 1) {
  const F = w && w.fluor;
  if (!F || !Array.isArray(F.iv)) return null;
  const runs = F.iv.filter(r => r[2] >= min);
  return { top: F.iv.reduce((a, r) => Math.max(a, r[2]), -1), runs, n: F.n || 0, src: F.src || [] };
}
const at = (t, md) => { if (!t) return null; const v = t.v[Math.floor((md - t.md0) / t.bin)]; return v == null ? null : v; };
const has = (w, k) => !!track(w, k);
// the types these wells hold, gamma first, then rock, porosity, shows, then the
// curves the most wells have
function available(wells) {
  const n = new Map();
  for (const w of wells || []) {
    if (w.logs && w.logs.types) for (const [k, a] of Object.entries(w.logs.types)) if (a.some(v => v != null)) n.set(k, (n.get(k) || 0) + 1);
    if (Array.isArray(w.gv)) n.set('gamma', (n.get('gamma') || 0) + 1);
    if (fluorTrack(w)) n.set('fluor', (n.get('fluor') || 0) + 1);
    if (w.model && w.model.types) for (const [k, a] of Object.entries(w.model.types)) if (MODEL.some(m => m.k === k) && a.some(v => v != null)) n.set(k, (n.get(k) || 0) + 1);
  }
  const base = BASE.filter(b => n.has(b.k)).map(b => b.k);
  const curves = [...n.keys()].filter(k => !BASE.some(b => b.k === k) && !isModel(k)).sort((a, b) => n.get(b) - n.get(a) || def(a).t.localeCompare(def(b).t));
  const model = MODEL.filter(m => n.has(m.k)).map(m => m.k);
  return base.concat(curves, model).map(k => ({ ...def(k), wells: n.get(k) }));
}
// the type to show for these wells: the one chosen, else the first they have
function pick(wells) {
  const av = available(wells), k = current();
  return av.find(x => x.k === k) ? k : av.length ? av[0].k : k;
}

// ---------- scales and colours ----------
// gamma on a BC well keeps data/gamma.json's scale (pass it as `bc`); every
// other run uses the Saskatchewan set's (P2-P98 over every log); porosity is
// the log's own 0-24 %, and shows run dead to strong
function scale(k, bc) {
  if (k === 'por') return { lo: 0, hi: 24, p50: 12 };
  if (k === 'show') return { lo: 0, hi: 4, p50: 2 };
  if (k === 'fluor') return { lo: 0, hi: 3, p50: 1.5 };
  if (k === 'gamma' && bc) return bc;
  const s = SK && SK.scales && SK.scales[k];
  return s || (k === 'gamma' && bc) || null;
}
const POR = { light: ['#cfe3f3', '#a9cde9', '#7fb3dc', '#5797cb', '#357cb7', '#1f62a0', '#134b85', '#0c3768'],
              dark: ['#1d3a55', '#24527a', '#2b6b9e', '#3586c0', '#4aa2da', '#6cbbe8', '#96d2f1', '#c4e7f8'] };
const SHOW = { light: ['#9aa4ab', '#e3cd7a', '#d9a03b', '#b9651c', '#7a300c'], dark: ['#64727a', '#7a6a32', '#b5862f', '#e09a35', '#ffbe5c'] };
const SHOW_NAMES = ['Dead', 'Questionable', 'Weak', 'Moderate', 'Strong'];
// fluorescence: none stated, weak (or a cut alone), fluorescence, bright; a
// yellow-green glow on the dark theme, deepening greens on the light one
const FLUOR = { light: ['#a7b3ba', '#b4c95a', '#6aa312', '#2f7300'], dark: ['#56666f', '#8fae4f', '#c9ef4f', '#f5ff8c'] };
const FLUOR_NAMES = ['None stated', 'Weak or a cut', 'Fluorescence', 'Bright'];
// rock types in the usual mud-log colours; pale ones a shade deeper on the light theme
const ROCK = { sandstone: '#e8c33b', siltstone: '#c49a5e', shale: '#7f9470', claystone: '#9cab8e', limestone: '#5d9fd6',
  dolomite: '#a77fd0', anhydrite: '#e48fa4', gypsum: '#d79ab9', salt: '#9fb4c7', coal: '#262626', chert: '#b5651d',
  conglomerate: '#e0904d', breccia: '#d0845a', marlstone: '#8fb091', bentonite: '#cdb46a', till: '#b5ad93', igneous: '#c0504d',
  metamorphic: '#7f6a93', cement: '#8f969e' };
const ROCK_DARK = { coal: '#6e6e6e', shale: '#93aa83', claystone: '#b0bfa2', salt: '#c9d6e2' };
function rockInk(term) {
  if (dark() && ROCK_DARK[term]) return ROCK_DARK[term];
  if (ROCK[term]) return ROCK[term];
  let h = 0; for (const ch of String(term)) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${h % 360} 38% ${dark() ? 62 : 52}%)`;
}
const rockTerm = i => (SK && SK.rocks && SK.rocks[i] ? SK.rocks[i][0] : String(i));
const rockName = i => (SK && SK.rocks && SK.rocks[i] ? SK.rocks[i][1] : 'Rock ' + i);
const ramp = (stops, f) => stops[Math.max(0, Math.min(stops.length - 1, Math.round(f * (stops.length - 1))))];
// a reading's colour, or null for none
function ink(k, v, s) {
  if (v == null) return null;
  if (k === 'rock') return rockInk(rockTerm(v));
  if (k === 'por') return ramp(POR[dark() ? 'dark' : 'light'], Math.min(1, v / 24));
  if (k === 'show') return SHOW[dark() ? 'dark' : 'light'][Math.max(0, Math.min(4, Math.round(v)))];
  if (k === 'fluor') return FLUOR[dark() ? 'dark' : 'light'][Math.max(0, Math.min(3, Math.round(v)))];
  if (k === 'm:zone') return ZONE[dark() ? 'dark' : 'light'][Math.round(v)] || '#8f969e';
  const g = SG();
  if (!g || !s) return null;
  return g.ink(v, s);
}
// how a bar for the reading stands, 0..1, for the strips under a well: the
// reading on its scale; a rock fills its bar
function height(k, v, s) {
  if (v == null) return 0;
  if (k === 'rock' || k === 'm:zone') return 1;
  if (k === 'show') return (Math.round(v) + 1) / 5;
  if (k === 'fluor') return (Math.round(v) + 1) / 4;
  if (k === 'por') return Math.max(.08, Math.min(1, v / 24));
  if (!s) return .5;
  return Math.max(.06, Math.min(1, (v - Math.min(0, s.lo)) / ((s.hi - Math.min(0, s.lo)) || 1)));
}
// a reading in words
function words(k, v) {
  if (v == null) return k === 'm:zone' ? 'outside the Duvernay model' : k === 'rock' ? 'no rock described' : k === 'show' ? 'no show' : k === 'fluor' ? 'no sample described' : 'no reading';
  if (k === 'fluor') return ['No fluorescence stated', 'Weak fluorescence or a cut', 'Fluorescence', 'Bright fluorescence'][Math.max(0, Math.min(3, Math.round(v)))];
  if (k === 'rock') return rockName(v);
  if (k === 'm:zone') return zoneName(v) + ' (AGS model)';
  if (k === 'por') return fmt(v, 1) + ' % porosity';
  if (k === 'show') return (SHOW_NAMES[Math.round(v)] || '?') + ' show';
  const d = def(k), dg = Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2;
  return `${d.short} ${fmt(v, dg)}${d.u ? ' ' + d.u : ''}`;
}

// ---------- the menu: the type, and a step back and on through the ones here ----------
// `opts`: {types: available(...), onPick(k), label}
function menu(opts) {
  const box = document.createElement('div');
  box.className = 'lg-menu';
  const types = opts.types || [];
  const now = opts.value || current();
  const prev = document.createElement('button'), next = document.createElement('button'), sel = document.createElement('select');
  prev.type = next.type = 'button';
  prev.textContent = '◀'; next.textContent = '▶';
  prev.title = 'The previous kind of log data'; next.title = 'The next kind of log data';
  prev.setAttribute('aria-label', prev.title); next.setAttribute('aria-label', next.title);
  sel.setAttribute('aria-label', opts.label || 'Log data to colour the wells by');
  const logs = types.filter(t => !t.curve && !t.model), curves = types.filter(t => t.curve && !t.model), models = types.filter(t => t.model);
  const group = (label, list) => {
    if (!list.length) return;
    const g = document.createElement('optgroup'); g.label = label;
    list.forEach(t => g.append(new Option(t.t + (t.u && t.kind === 'ramp' ? ` (${t.u})` : ''), t.k)));
    sel.append(g);
  };
  group('Log', logs); group('Log curves', curves); group('Duvernay model (AGS)', models);
  if (!types.length) sel.append(new Option('No log data here', ''));
  sel.value = types.some(t => t.k === now) ? now : (types[0] ? types[0].k : '');
  sel.disabled = types.length < 2; prev.disabled = next.disabled = types.length < 2;
  const go = k => { set(k); if (opts.onPick) opts.onPick(k); };
  sel.onchange = () => go(sel.value);
  const step = d => { const i = types.findIndex(t => t.k === sel.value); const t = types[(i + d + types.length) % types.length]; if (t) { sel.value = t.k; go(t.k); } };
  prev.onclick = () => step(-1); next.onclick = () => step(1);
  box.append(prev, sel, next);
  box.step = step;
  return box;
}
// step through the types from the keyboard: [ and ] (the views call this from their own key handlers)
function stepKey(e, types, onPick) {
  if (e.metaKey || e.ctrlKey || e.altKey || (e.key !== '[' && e.key !== ']') || !types || types.length < 2) return false;
  const k = current(), i = types.findIndex(t => t.k === k), t = types[(Math.max(0, i) + (e.key === ']' ? 1 : -1) + types.length) % types.length];
  set(t.k); if (onPick) onPick(t.k);
  return true;
}

// ---------- the key ----------
// the swatches or bar for a type, as HTML: `s` its scale; `rocks` the rock
// indices to show (the commonest first) for the rock key
function keyHtml(k, s, rocks) {
  const d = def(k);
  if (k === 'rock') {
    const list = (rocks || []).slice(0, 10);
    return `<div class="lg-sw">${list.map(i => `<span><b style="background:${rockInk(rockTerm(i))}"></b>${esc(rockName(i))}</span>`).join('') || '<span>No rocks described here</span>'}</div>`;
  }
  if (k === 'm:zone') return `<div class="lg-sw">${ZONE_ORDER.map(z => `<span><b style="background:${ZONE[dark() ? 'dark' : 'light'][z]}"></b>${esc(zoneName(z))}</span>`).join('')}</div>`;
  if (k === 'fluor') return `<div class="lg-sw">${FLUOR_NAMES.map((n, i) => `<span><b style="background:${FLUOR[dark() ? 'dark' : 'light'][i]}"></b>${n}</span>`).join('')}</div>`;
  if (k === 'show') return `<div class="lg-sw">${SHOW_NAMES.map((n, i) => `<span><b style="background:${SHOW[dark() ? 'dark' : 'light'][i]}"></b>${n}</span>`).join('')}</div>`;
  if (k === 'por') {
    const st = POR[dark() ? 'dark' : 'light'];
    return `<div class="lg-bar" style="background:linear-gradient(90deg,${st.join(',')})"></div><div class="lg-ticks"><span>0 %</span><span>12 %</span><span>24 %+</span></div>`;
  }
  const g = SG();
  if (!s || !g) return '<div class="lg-note">No scale for this curve</div>';
  const dg = Math.abs(s.hi) >= 100 ? 0 : Math.abs(s.hi) >= 10 ? 1 : 2;
  const mid = g.PALETTES[g.current()].diverging ? 'median ' + fmt(s.p50, dg) : fmt((s.lo + s.hi) / 2, dg);
  return `<div class="lg-bar" style="background:${g.gradient()}"></div><div class="lg-ticks"><span>≤${fmt(s.lo, dg)}</span><span>${mid}</span><span>≥${fmt(s.hi, dg)}${d.u ? ' ' + esc(d.u) : ''}</span></div>`
    + (k === 'gamma' ? '<div class="lg-ticks lg-ends"><span>cleaner</span><span>shalier</span></div>' : '');
}
// the rocks along these wells, the most metres first
function rocksIn(wells) {
  const n = new Map();
  for (const w of wells || []) { const t = track(w, 'rock'); if (t) for (const v of t.v) if (v != null) n.set(v, (n.get(v) || 0) + 1); }
  return [...n.keys()].sort((a, b) => n.get(b) - n.get(a));
}
// what a type is, for the key's foot
function about(k) {
  if (k === 'gamma') return 'Gamma ray: the BC wells’ LAS logs (BCER eLibrary), the gamma curve of a Saskatchewan mud log, and an Alberta well’s LAS logs.';
  if (k === 'rock') return 'Rock type: the mud log’s lithology column, the rock at each depth (a horizontal log’s from its cross-section where the well crosses it).';
  if (k === 'por') return 'Porosity: the mud log’s Porosity cells, where the bar ends (0–24 %, a cell every 3 %).';
  if (k === 'show') return 'Oil show: the mud log’s Oil Show symbols, dead to strong, each reaching down to the next sample.';
  if (k === 'fluor') return 'Fluorescence: what the sample descriptions say of fluorescence and cut (and a printout’s Fluorescence and Cut symbols), over each sample’s interval: bright, fluorescence, weak or a cut alone, or none stated.';
  if (k === 'm:zone') return 'Duvernay zone: the Alberta Geological Survey’s Duvernay property model (MOD 2019-02), the facies of the model cell the well passes through (500 m cells, thin layers between its horizons): upper shale, middle carbonate and lower shale in the West Shale Basin, shale in the East, and the Leduc reefs. A model, placed by the well’s KB elevation less its TVD; not a log.';
  if (isModel(k)) return def(k).t.replace(/ \(AGS model\)$/, '') + ': the Alberta Geological Survey’s Duvernay property model (MOD 2019-02), the mean of its 100 simulations in the model cell the well passes through (500 m cells, thin layers), every ' + ((SK && SK.bin_m) || 2) + ' m of MD. A model’s estimate, not a measurement at the well; the scale spans the local set (P2–P98). Open Government Licence – Alberta.';
  return def(k).t + ': the well’s log curve, averaged every ' + ((SK && SK.bin_m) || 2) + ' m of MD; the scale spans every log in the local set (P2–P98).';
}

if (!document.getElementById('lg-style')) {
  const st = document.createElement('style'); st.id = 'lg-style';
  st.textContent = `.lg-menu{display:flex;align-items:center;gap:4px;margin:4px 0 6px;pointer-events:auto}
.lg-menu select{flex:1;min-width:0;font:12px/1.2 -apple-system,Segoe UI,Roboto,sans-serif;padding:3px 4px;border-radius:6px;border:1px solid #c5d1d9;background:#fff;color:#14212b}
.lg-menu button{font:11px/1 -apple-system,Segoe UI,Roboto,sans-serif;padding:4px 6px;border-radius:6px;border:1px solid #c5d1d9;background:#f3f6f8;color:#3d505c;cursor:pointer}
.lg-menu button:hover:not(:disabled){border-color:#0d8577}.lg-menu button:disabled{opacity:.45;cursor:default}
[data-theme=dark] .lg-menu select{background:#0d1b25;border-color:#2c4452;color:#e7f4fa}
[data-theme=dark] .lg-menu button{background:#132331;border-color:#2c4452;color:#c9dbe3}
.lg-bar{height:9px;border-radius:4px;margin:4px 0 2px}.lg-ticks{display:flex;justify-content:space-between;font-size:11px;opacity:.85}
.lg-ends{opacity:.6}.lg-note{font-size:11px;opacity:.7}
.lg-sw{display:flex;flex-wrap:wrap;gap:3px 10px;margin:4px 0 2px;font-size:11px}.lg-sw span{display:inline-flex;align-items:center;gap:4px;white-space:nowrap}
.lg-sw b{display:inline-block;width:12px;height:10px;border-radius:2px;box-shadow:inset 0 0 0 1px rgba(0,0,0,.18)}`;
  (document.head || document.documentElement).append(st);
}

window.StratumLogs = { BASE, KEY, skReady, sk: () => SK, isLocalPad, isLocalWell, isSkPad, isDropPad, isDropWell, padUrl, wellUrl, wellId,
  def, current, set, track, at, has, available, pick, scale, ink, height, words, menu, stepKey, keyHtml, rocksIn, about, isModel, zoneName,
  rockName, rockInk, rockTerm, SHOW_NAMES, fluor, FLUOR_NAMES };
})();
