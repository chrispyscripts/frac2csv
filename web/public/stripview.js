// StripView: a well's mud-log printout as one long strip, depth running left
// to right across a wide window, as the well section runs; the Lab's stacked
// view of the printout, turned to lie along the well.
//
//   stripview.html?wa=<a local well id, SK...>[&md=<MD, m>][&file=<printout>]
//
// The well's printouts are its log's sources (a pad file's logs.src, `log`
// "printout": the file, the depths it covers, its maker). The strip is the
// Lab's stitch of the printout (scripts/strips.py, wellsight_print.stitch),
// asked of the local FracView server at /api/strips/; the printouts are not
// public data and are never on the live site, where this page says so. The
// strip's PDF is drawn here with pdf.js, turned a quarter left (a horizontal
// log's printout reads upright again), a tile at a time as it scrolls into
// view, so a 5 km log at any zoom costs only what is on screen.
//
// It keeps with the well section (BroadcastChannel 'fracview-strip', see
// stripview-link.js): with Follow on, the section's well becomes this one's,
// and one cursor runs between them -- the section's MD is marked here, and
// this one's is marked in the section.
//
// Read curves lays the curves FracView read off the printout over the
// printout's own lines, to check the reading against the original: each
// curve's readings (the ones on the map) placed where the Lab finds its line
// -- its track across the strip, its scale's ends as they lie there, the
// stretches drawn logarithmic -- in a colour unlike the printout's, drawn
// from corner to corner as LogViewer draws it, a reading past the scale
// wrapped back into the track as the printout wraps it. A flips between the
// printout alone and the printout with them; each curve can be left out.
(() => {
'use strict';
const Q = new URLSearchParams(location.search);
let WA = Q.get('wa') || '';
const $ = id => document.getElementById(id);
const fmt = (v, d = 0) => v == null || !isFinite(v) ? '–' : Number(v).toLocaleString(undefined, { maximumFractionDigits: d, minimumFractionDigits: d });
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const RULER = 26;                // the depth ruler along the top, px
const TILE_PX = 1600;            // a tile's length along the strip, CSS px
const KEY = 'stratum.stripview';
const ch = 'BroadcastChannel' in window ? new BroadcastChannel('fracview-strip') : null;

const S = { well: null, prints: [], cur: null, info: null, page: null, pdf: null, scale: 1, curves: false,
            follow: true, tiles: [], gen: 0, mdLeft: null, rot: 270, ok: false, wellSeq: 0,
            reads: null, over: true, off: new Set(), yOf: null, chart: true, chartH: 0 };
try {
  const saved = JSON.parse(localStorage.getItem(KEY) || '{}');
  S.curves = !!saved.curves; S.follow = saved.follow !== false; S.over = saved.over !== false; S.chart = saved.chart !== false;
  if (Array.isArray(saved.off)) S.off = new Set(saved.off.filter(k => typeof k === 'string'));
} catch (e) { /* private mode */ }
const save = () => { try { localStorage.setItem(KEY, JSON.stringify({ curves: S.curves, follow: S.follow, zoom: $('sv-zoom').value, over: S.over, chart: S.chart, off: [...S.off] })); } catch (e) { /* private mode */ } };

function msg(html) { const m = $('sv-msg'); m.innerHTML = html; m.hidden = !html; }
const api = (route, p) => '/api/strips/' + route + '?' + new URLSearchParams(p).toString();

// ---------- the well and its printouts ----------
async function loadWell(wa) {
  if (!/^SK/.test(wa)) throw new Error('StripView opens a Saskatchewan or Alberta well with a mud log (no such well given).');
  const r = await fetch('data/sk/wells/' + encodeURIComponent(wa) + '.json');
  if (!r.ok) throw new Error('No well ' + wa + ' in this set.');
  const d = await r.json();
  const padId = d.pad && d.pad.id;
  let row = null;
  if (padId) {
    const p = await fetch('data/sk/pads/' + encodeURIComponent(padId) + '.json').then(x => (x.ok ? x.json() : null)).catch(() => null);
    row = p && (p.wells || []).find(w => (w.well || {}).wa === wa);
  }
  const well = Object.assign({}, d.well || {}, row ? row.well : {});
  const seen = new Set();
  const prints = ((row && row.logs && row.logs.src) || [])
    .filter(x => x && x.log === 'printout' && x.file && isFinite(x.from) && isFinite(x.to) && x.to > x.from)
    .map(x => ({ file: x.file, top: +x.from, bottom: +x.to, maker: x.maker || '', lith: !!x.lith }))
    .filter(p => (seen.has(p.file) ? false : seen.add(p.file)))           // a printout read twice is one strip
    .sort((a, b) => a.top - b.top || (b.bottom - b.top) - (a.bottom - a.top));
  return { well, prints };
}

function header() {
  const w = S.well || {};
  const id = window.StratumLogs ? StratumLogs.wellId(w) : (w.licence ? 'Licence ' + w.licence : WA);
  $('sv-name').textContent = w.name || id || 'No well';
  document.title = 'StripView — ' + (w.name || id || WA);
  $('sv-sub').textContent = [id, w.uwi, w.operator, w.td_m ? 'TD ' + fmt(w.td_m) + ' m MD' : null,
    S.prints.length ? S.prints.length + ' printout' + (S.prints.length > 1 ? 's' : '') : 'no printout'].filter(Boolean).join(' · ');
}

function chooser() {
  const nav = $('sv-prints');
  nav.replaceChildren();
  if (S.prints.length < 2) { nav.hidden = true; return; }
  nav.hidden = false;
  S.prints.forEach(p => {
    const b = document.createElement('button');
    b.type = 'button';
    b.setAttribute('aria-pressed', String(p === S.cur));
    b.title = p.file;
    b.innerHTML = `${fmt(p.top)}–${fmt(p.bottom)} m <small>${esc(p.maker || 'printout')}${p.lith ? ' · rock' : ''}</small>`;
    b.onclick = () => openPrint(p);
    nav.append(b);
  });
}

// the printout to show for a depth (or, with none, the longest with rock)
function pick(prints, md) {
  const best = list => list.slice().sort((a, b) => (b.lith - a.lith) || ((b.bottom - b.top) - (a.bottom - a.top)))[0];
  const want = Q.get('file');
  return prints.find(x => x.file === want && WA === Q.get('wa'))
    || (md != null && isFinite(md) && best(prints.filter(x => md >= x.top && md <= x.bottom)))
    || best(prints);
}

// a well, here: from the URL first, then whichever the section turns to
async function showWell(wa, md) {
  const seq = ++S.wellSeq;
  let got;
  try { got = await loadWell(wa); } catch (e) {
    if (seq !== S.wellSeq) return;
    S.well = { name: 'No well' }; S.prints = []; header(); chooser(); clearStrip(); msg(esc(e.message || e)); return;
  }
  if (seq !== S.wellSeq) return;
  WA = wa;
  S.well = got.well; S.prints = got.prints; S.cur = null; marked = null;
  try { const q = new URLSearchParams(location.search); q.set('wa', wa); q.delete('file'); if (md != null && isFinite(md)) q.set('md', Math.round(md)); else q.delete('md'); history.replaceState(null, '', '?' + q); } catch (e) { /* a file: page */ }
  header();
  if (!S.ok) { chooser(); return; }
  if (!S.prints.length) { chooser(); clearStrip(); msg('This well has no mud-log printout on file. StripView keeps with the well section: pick another well there.'); return; }
  if (!window.pdfjsLib) { msg('The PDF reader (pdf.js) did not load: StripView needs the internet for it.'); return; }
  S.mdLeft = md != null && isFinite(md) ? md - 5 : null;
  openPrint(pick(S.prints, md));
}

// ---------- the strip ----------
const ppm = () => S.info.pt_per_m;
const across = () => (S.curves && S.info.curves_pt ? S.info.curves_pt : [0, S.info.width_pt]);
const stripH = () => { const [a, b] = across(); return (b - a) * S.scale; };     // across the strip, now up the window
const xOf = md => (md - S.info.top) * ppm() * S.scale;
const mdOf = x => S.info.top + x / (ppm() * S.scale);

// zoom: the slider runs from a third of the window's height to four and a half times it
function fitScale() {
  const [a, b] = across();
  return Math.max(0.15, ($('sv-body').clientHeight - RULER - 18 - chartRoom()) / (b - a));
}
function zoomScale() {
  const v = +$('sv-zoom').value / 100;                     // 0..1; 0.4 is the fit
  return fitScale() * Math.pow(4, v * 2 - 0.8);
}

function clearStrip() {
  S.gen++; S.info = null; S.page = null;
  $('sv-strip').replaceChildren(); $('sv-ruler').replaceChildren(); $('sv-over').replaceChildren();
  $('sv-chart').replaceChildren(); $('sv-chart').hidden = true; $('sv-keys').replaceChildren();
  S.reads = null; S.yOf = null; S.chartH = 0; reads();
  $('sv-inner').style.width = '0px'; $('sv-inner').style.height = '0px';
  $('sv-foot').textContent = '';
  for (const id of ['sv-pdf', 'sv-orig']) $(id).setAttribute('aria-disabled', 'true');
}

async function openPrint(p) {
  S.cur = p;
  chooser();
  clearStrip();
  const gen = S.gen;
  $('sv-orig').href = api('original.pdf', { file: p.file });
  msg(`Stitching <b>${esc(p.file)}</b> (${fmt(p.top)}–${fmt(p.bottom)} m)… a few seconds the first time.`);
  loadReads(p, gen);
  let info;
  try {
    const r = await fetch(api('strip.json', { file: p.file, top: p.top, bottom: p.bottom }));
    info = await r.json();
    if (!r.ok) throw new Error(info.error || ('HTTP ' + r.status));
  } catch (e) {
    if (gen !== S.gen) return;
    msg(`This printout could not be stitched: ${esc(e.message || e)}. <a class="sv-btn" href="${api('original.pdf', { file: p.file })}" target="_blank" rel="noopener">Open the original ↗</a>`);
    $('sv-orig').removeAttribute('aria-disabled');
    return;
  }
  if (gen !== S.gen) return;
  const pdfUrl = api('strip.pdf', { file: p.file, top: p.top, bottom: p.bottom });
  const doc = await pdfjsLib.getDocument({ url: pdfUrl, disableRange: true, disableStream: true }).promise;
  if (gen !== S.gen) { doc.destroy(); return; }
  if (S.pdf) S.pdf.destroy();
  S.pdf = doc;
  S.page = await doc.getPage(1);
  if (gen !== S.gen) return;
  S.info = info;
  // a quarter left: the strip's top (the log's top) to the left, depth on to the right
  S.rot = 270;
  if (corner(0, 100).x < corner(0, 0).x) S.rot = 90;
  $('sv-pdf').href = pdfUrl;
  $('sv-pdf').removeAttribute('aria-disabled'); $('sv-orig').removeAttribute('aria-disabled');
  $('sv-curves').disabled = !info.curves_pt;
  const c = info.check || {};
  $('sv-foot').textContent = `${p.file} · stitched from ${info.log_pages || '?'} printout pages by the Lab (header and legend pages left out)`
    + (c.labels ? `; ${fmt(c.labels)} depth labels checked, median ${fmt(c.median_m * 100, 1)} cm from their depth, worst ${fmt(c.worst_m * 100, 1)} cm` : '')
    + '. The original WellSight printout, not public data: shown from this computer only.'
    + ' Chart: the curves FracView read off it, each on its own range (C flips it). Read curves: the same readings laid where the Lab finds each line on the printout, to check them against it (A flips them).';
  msg('');
  layout(S.mdLeft != null ? S.mdLeft : (Q.get('md') != null ? +Q.get('md') - 5 : null));
}

// ---------- the curves FracView read, over the printout ----------
// a curve's line as the printout draws it: [depths], [values] (NaN: the pen
// lifts). A line drawn in steps (c.steps) holds each reading level over its
// interval; readings recorded on a coarser step than they are kept on (held
// over their interval, put back where the log has them) are otherwise drawn
// from the corner LogViewer drew each at, half the step shallower; others at their depth
function corners(c) {
  const v = c.values || [], n = v.length, st = +c.step || 0.1, top = +c.top || 0;
  const rec = +c.recorded_step || 0, sh = +c.shifted_m || 0, D = [], V = [];
  if (c.steps) {
    for (let i = 0; i < n;) {
      if (v[i] == null) { D.push(top + i * st); V.push(NaN); i++; continue; }
      let j = i;
      while (j + 1 < n && v[j + 1] === v[i]) j++;
      // (the readings were put back half a step deeper than the line: the line is that much shallower)
      D.push(top + i * st - st / 2 - sh, top + j * st + st / 2 - sh); V.push(v[i], v[i]);
      i = j + 1;
    }
  } else if (sh > 0 && rec > st * 1.5) {
    for (let i = 0; i < n;) {
      if (v[i] == null) { D.push(top + i * st); V.push(NaN); i++; continue; }
      let j = i;
      while (j + 1 < n && v[j + 1] === v[i]) j++;
      const a = top + i * st - st / 2, e = top + j * st + st / 2;
      D.push(a); V.push(v[i]);
      if (e - a > rec * 1.5) { D.push(e - rec); V.push(v[i]); }
      i = j + 1;
    }
  } else for (let i = 0; i < n; i++) { D.push(top + i * st - sh); V.push(v[i] == null ? NaN : v[i]); }
  return { D: Float64Array.from(D), V: Float64Array.from(V) };
}
// where a reading lies across its track, 0..1 from track_pt[0] (the scale's
// first end as it lies on the strip), past the ends when past the scale
function fracOf(c, sec, v) {
  const l = sec[1], r = sec[2];
  if (l == null || r == null || l === r || !isFinite(v)) return NaN;
  if (sec.log) return v > 0 && l > 0 && r > 0 ? Math.log(v / l) / Math.log(r / l) : NaN;
  return (v - l) / (r - l);
}
// a colour of ours for each curve: unlike its printout's, and unlike each other's
const OURS = ['#e6007e', '#0091ea', '#ff6d00', '#00a88f', '#8e24aa', '#b08900', '#d50000', '#2e7d32'];
function rgb(h) { const m = /^#?([0-9a-f]{6})$/i.exec(h || ''); if (!m) return null; const x = parseInt(m[1], 16); return [x >> 16, (x >> 8) & 255, x & 255]; }
function oursFor(list) {
  const used = [];
  return list.map(c => {
    const pc = rgb(c.colour), far = h => !pc || Math.hypot(...rgb(h).map((x, i) => x - pc[i])) > 150;
    const h = OURS.find(o => !used.includes(o) && far(o)) || OURS.find(o => !used.includes(o)) || OURS[0];
    used.push(h);
    return h;
  });
}
const keyOf = c => c.key || c.kind || (c.name || '').toLowerCase();
const shown = c => S.over && c.track_pt && !S.off.has(keyOf(c));
const fmtV = v => fmt(v, Math.abs(v) < 10 ? 2 : Math.abs(v) < 100 ? 1 : 0);
const scaleWords = c => {
  const sc = (c.scale || []).filter(s => s && s[1] != null && s[2] != null);
  if (!sc.length) return '';
  const one = s => `${fmtV(Math.min(s[1], s[2]))}–${fmtV(Math.max(s[1], s[2]))}`;
  return [...new Set(sc.map(one))].join(', ') + (c.unit || c.units ? ' ' + (c.unit || c.units) : '');
};

async function loadReads(p, gen) {
  let got = null, why = '';
  try {
    const r = await fetch(api('curves.json', { file: p.file, top: p.top, bottom: p.bottom }));
    got = await r.json();
    if (!r.ok) { why = got.error || ('HTTP ' + r.status); got = null; }
  } catch (e) { why = String(e.message || e); }
  if (gen !== S.gen) return;
  if (!got) { S.reads = { list: [], why }; reads(); return; }
  const list = (got.curves || []).filter(c => Array.isArray(c.values) && c.values.some(v => v != null));
  const ours = oursFor(list), seen = {};
  list.forEach((c, i) => {
    c.ours = ours[i];
    // a curve the printout's reading has twice (another scale, the same readings): told apart
    const k0 = c.kind || (c.name || '').toLowerCase();
    seen[k0] = (seen[k0] || 0) + 1;
    c.key = seen[k0] > 1 ? k0 + '#' + seen[k0] : k0;
    if (seen[k0] > 1) c.name = (c.name || c.kind) + ' (copy ' + seen[k0] + ')';
    const logs = c.log_scale_from || [];
    c.secs = (c.scale || []).filter(s => s && isFinite(s[0])).map(s => Object.assign([+s[0], s[1], s[2]], { log: logs.some(x => Math.abs(x - s[0]) < 1e-3) }));
    Object.assign(c, corners(c), ownRange(c.values));
  });
  S.reads = { list, from: got.values };
  reads();
  if (S.info && chartH() !== S.chartH) layout(S.mdLeft); else { chart(); overlay(); }
}
// a curve's own range: its 1st to 99th percentile, from nought when it sits
// near it (gamma, drill time, gas), else from its low end (mud weight)
function ownRange(v) {
  const a = (v || []).filter(x => x != null && isFinite(x)).sort((p, q) => p - q);
  if (!a.length) return { lo: 0, hi: 1 };
  const q = f => a[Math.min(a.length - 1, Math.max(0, Math.round(f * (a.length - 1))))];
  let lo = q(0.01), hi = q(0.99);
  if (lo >= 0 && lo < hi * 0.35) lo = 0;
  if (!(hi > lo)) hi = lo + (Math.abs(lo) || 1);
  return { lo, hi: lo + (hi - lo) * 1.05 };
}

// the buttons: Read curves (A), and each curve, its colour and its scale
function reads() {
  const box = $('sv-reads');
  box.replaceChildren();
  if (!S.cur) { box.hidden = true; return; }
  box.hidden = false;
  if (!S.reads) { box.append(Object.assign(document.createElement('span'), { className: 'sv-note', textContent: 'Reading the curves…' })); return; }
  if (!S.reads.list.length) {
    box.append(Object.assign(document.createElement('span'), { className: 'sv-note', textContent: 'No read curves to lay over it', title: S.reads.why || 'The reading of this printout has no curves' }));
    return;
  }
  const cb = document.createElement('button');
  cb.type = 'button'; cb.id = 'sv-chart-btn'; cb.textContent = 'Chart';
  cb.setAttribute('aria-pressed', String(S.chart));
  cb.title = 'The curves FracView read (the ones on the map), drawn as a chart above the printout, each on its own range (C flips)';
  cb.onclick = () => flipChart();
  box.append(cb);
  const all = document.createElement('button');
  all.type = 'button'; all.id = 'sv-over-btn'; all.textContent = 'Read curves';
  all.setAttribute('aria-pressed', String(S.over));
  all.title = 'Lay the curves FracView read (the ones on the map) over the printout\'s own lines, to check them against the original (A flips)';
  all.onclick = () => flip();
  box.append(all);
  for (const c of S.reads.list) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'sv-one';
    b.setAttribute('aria-pressed', String(!S.off.has(keyOf(c))));
    b.disabled = !S.chart && (!S.over || !c.track_pt);
    const i = document.createElement('i'); i.style.background = c.ours;
    const sm = document.createElement('small'); sm.textContent = scaleWords(c);
    b.append(i, document.createTextNode(c.name || c.kind || 'curve'), sm);
    b.title = !c.track_pt ? 'FracView has this curve (it is on the chart), but the Lab no longer finds its line on the printout, so it cannot be laid over it'
      : `${c.name}: FracView's reading in ${c.ours}, over the printout's own line${c.colour ? ' (' + c.colour + ')' : ''}; scale ${scaleWords(c)}${c.past_scale ? '; ' + c.past_scale + ' reading' + (c.past_scale > 1 ? 's' : '') + ' read past its scale' : ''}`;
    b.onclick = () => { const k = keyOf(c); if (S.off.has(k)) S.off.delete(k); else S.off.add(k); save(); reads(); rechart(); overlay(); };
    box.append(b);
  }
}
function flip() { S.over = !S.over; save(); reads(); overlay(); }
function flipChart() { S.chart = !S.chart; save(); reads(); rechart(); }
// the chart's room changed: the strip moves (and Fit with it); else the chart alone redrawn
function rechart() { if (S.info && chartH() !== S.chartH) layout(S.mdLeft); else chart(); }

// ---------- the chart: each read curve in a lane of its own, above the printout ----------
const GAP = 8;
const chartList = () => (S.chart && S.reads && S.reads.list ? S.reads.list.filter(c => !S.off.has(keyOf(c))) : []);
function chartH() {
  if (!S.chart || !S.cur) return 0;
  const base = Math.round(Math.max(110, Math.min(260, $('sv-body').clientHeight * 0.36)));
  if (!S.reads) return base;                            // being read: its room kept, so the strip does not jump
  const n = chartList().length;
  return n ? Math.max(base, n * 30) : 0;
}
const chartRoom = () => (S.chartH ? S.chartH + GAP : 0);
const rulerStep = () => [1, 2, 5, 10, 20, 25, 50, 100, 250, 500].find(s => s * ppm() * S.scale >= 64) || 1000;
function lanesOf(list, H) {
  return list.map((c, i) => { const y = Math.round(i * H / list.length); return { c, y, h: Math.round((i + 1) * H / list.length) - y }; });
}
function chart() {
  const box = $('sv-chart'), keys = $('sv-keys'), H = S.chartH;
  if (!S.info || !H) { box.hidden = true; box.replaceChildren(); keys.replaceChildren(); for (const t of S.tiles) { t.cv = null; t.ckey = null; } return; }
  box.hidden = false;
  const list = chartList(), lanes = lanesOf(list, H);
  // each lane's name and range, kept at the window's left edge
  keys.innerHTML = !S.reads ? `<span style="top:${RULER + 6}px">Reading the curves…</span>`
    : lanes.map(l => `<span style="top:${RULER + l.y + 2}px;color:${l.c.ours}"><b>${esc(l.c.name || l.c.kind)}</b> ${fmtV(l.c.lo)}–${fmtV(l.c.hi)}${l.c.unit || l.c.units ? ' ' + esc(l.c.unit || l.c.units) : ''}</span>`).join('');
  const dpr = Math.min(2, window.devicePixelRatio || 1), step = rulerStep();
  const key = S.gen + ':' + S.scale.toFixed(5) + ':' + H + ':' + list.map(keyOf).join(',');
  for (const t of S.tiles) {
    if (!t.el || !lanes.length) { if (t.cv) { t.cv.remove(); t.cv = null; t.ckey = null; } continue; }
    if (t.cv && t.ckey === key) continue;
    if (t.cv) t.cv.remove();
    const k = Math.min(dpr, 8000 / Math.max(1, t.w), 8000 / Math.max(1, H));
    const cv = document.createElement('canvas');
    cv.width = Math.max(1, Math.round(t.w * k)); cv.height = Math.max(1, Math.round(H * k));
    cv.style.width = t.w + 'px'; cv.style.height = H + 'px'; cv.style.left = t.x + 'px';
    box.append(cv);
    t.cv = cv; t.ckey = key;
    const g = cv.getContext('2d');
    g.setTransform(k, 0, 0, k, 0, 0);
    const d0 = mdOf(t.x) - 1, d1 = mdOf(t.x + t.w) + 1;
    lanes.forEach((l, i) => {
      g.fillStyle = i % 2 ? '#f6f8f9' : '#ffffff'; g.fillRect(0, l.y, t.w, l.h);
      g.strokeStyle = '#e3e9ed'; g.lineWidth = 1;
      g.beginPath();
      for (let d = Math.ceil(d0 / step) * step; d <= d1; d += step) { const x = Math.round(xOf(d) - t.x) + 0.5; g.moveTo(x, l.y); g.lineTo(x, l.y + l.h); }
      g.stroke();
      g.setLineDash([3, 4]); g.beginPath(); g.moveTo(0, l.y + l.h / 2 + 0.5); g.lineTo(t.w, l.y + l.h / 2 + 0.5); g.stroke(); g.setLineDash([]);
      g.strokeStyle = '#c9d3da'; g.beginPath(); g.moveTo(0, l.y + l.h - 0.5); g.lineTo(t.w, l.y + l.h - 0.5); g.stroke();
      laneOn(g, l, d0, d1, t.x);
    });
  }
}
// a curve in its lane, on its own range: filled under faintly, then its line
function laneOn(g, l, d0, d1, x0) {
  const { c, y, h } = l, D = c.D, V = c.V, lo = c.lo, span = (c.hi - c.lo) || 1, base = y + h - 2;
  let a = 0, b = D.length;
  while (a < b) { const m = (a + b) >> 1; if (D[m] < d0) a = m + 1; else b = m; }
  const runs = [];
  let run = null;
  for (let i = Math.max(0, a - 1); i < D.length && D[i] <= d1; i++) {
    const v = V[i];
    if (isNaN(v)) { run = null; continue; }
    if (!run) runs.push(run = []);
    run.push(xOf(D[i]) - x0, base - Math.max(0, Math.min(1, (v - lo) / span)) * (h - 6));
  }
  g.save();
  g.beginPath(); g.rect(0, y, 1e6, h); g.clip();
  g.fillStyle = c.ours; g.globalAlpha = 0.13;
  for (const r of runs) {
    g.beginPath(); g.moveTo(r[0], base);
    for (let j = 0; j < r.length; j += 2) g.lineTo(r[j], r[j + 1]);
    g.lineTo(r[r.length - 2], base); g.closePath(); g.fill();
  }
  g.globalAlpha = 1; g.strokeStyle = c.ours; g.lineWidth = 1.4; g.lineJoin = 'round';
  g.beginPath();
  for (const r of runs) { g.moveTo(r[0], r[1]); for (let j = 2; j < r.length; j += 2) g.lineTo(r[j], r[j + 1]); }
  g.stroke();
  g.restore();
}

// one canvas over each tile drawn, the shown curves on it
function overlay() {
  if (!S.info || !S.page || !S.yOf) return;
  const ov = $('sv-over'), dpr = Math.min(2, window.devicePixelRatio || 1), Hs = stripH();
  const list = S.reads && S.reads.list ? S.reads.list.filter(shown) : [];
  const key = S.gen + ':' + S.scale.toFixed(5) + ':' + S.curves + ':' + list.map(keyOf).join(',');
  for (const t of S.tiles) {
    if (!t.el || !list.length) { if (t.ov) { t.ov.remove(); t.ov = null; t.okey = null; } continue; }
    if (t.ov && t.okey === key) continue;
    if (t.ov) t.ov.remove();
    const k = Math.min(dpr, 8000 / Math.max(1, t.w), 8000 / Math.max(1, Hs));
    const cv = document.createElement('canvas');
    cv.width = Math.max(1, Math.round(t.w * k)); cv.height = Math.max(1, Math.round(Hs * k));
    cv.style.width = t.w + 'px'; cv.style.height = Hs + 'px'; cv.style.left = t.x + 'px';
    ov.append(cv);
    t.ov = cv; t.okey = key;
    const g = cv.getContext('2d');
    g.setTransform(k, 0, 0, k, 0, 0);
    g.lineJoin = 'round'; g.lineCap = 'round';
    const d0 = mdOf(t.x) - 1, d1 = mdOf(t.x + t.w) + 1;
    for (const c of list) traceOn(g, c, d0, d1, t.x);
  }
}
function traceOn(g, c, d0, d1, x0) {
  const D = c.D, V = c.V, [ta, tb] = c.track_pt, secs = c.secs;
  if (!secs.length) return;
  let lo = 0, hi = D.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (D[m] < d0) lo = m + 1; else hi = m; }
  let si = 0, pen = false, lastW = null;
  g.strokeStyle = c.ours; g.globalAlpha = 0.9; g.lineWidth = 1.5;
  g.beginPath();
  for (let i = Math.max(0, lo - 1); i < D.length && D[i] <= d1; i++) {
    const d = D[i], v = V[i];
    while (si + 1 < secs.length && secs[si + 1][0] <= d + 1e-6) si++;
    const f = isNaN(v) ? NaN : fracOf(c, secs[si], v);
    if (!isFinite(f)) { pen = false; continue; }
    // past the scale: wrapped back into the track, as the printout's main line is
    const w = f >= 0 && f <= 1 ? 0 : Math.floor(f), ff = f - w;
    const x = xOf(d) - x0, y = S.yOf(ta + ff * (tb - ta));
    if (pen && w === lastW) g.lineTo(x, y); else g.moveTo(x, y);
    pen = true; lastW = w;
  }
  g.stroke();
  g.globalAlpha = 1;
}
// the shown curves' readings at a depth, for the cursor
function readsAt(md) {
  if (!S.reads || !S.reads.list || !(S.over || S.chart)) return '';
  return S.reads.list.filter(c => !S.off.has(keyOf(c)) && (S.chart || shown(c))).map(c => {
    const i = Math.round((md - c.top) / c.step), v = i >= 0 && i < c.values.length ? c.values[i] : null;
    return ` · <b style="color:${c.ours}">${esc(c.name || c.kind)}</b> ${v == null ? '–' : fmtV(v)}`;
  }).join('');
}

// a point on the strip (stitch coordinates: x across, y down the log, pt) -> the turned page at scale 1
function corner(x, y, scale = 1) {
  const v = S.page.view, vp = S.page.getViewport({ scale, rotation: S.rot });
  const [px, py] = vp.convertToViewportPoint(v[0] + x, v[3] - y);
  return { x: px, y: py };
}

function layout(mdLeft) {
  if (!S.info || !S.page) return;
  const body = $('sv-body');
  const keep = mdLeft != null && isFinite(mdLeft) ? mdLeft : mdOf(body.scrollLeft);
  S.chartH = chartH();
  S.scale = zoomScale();
  $('sv-scale').textContent = fmt(ppm() * S.scale, 1) + ' px/m';
  const L = (S.info.bottom - S.info.top) * ppm() * S.scale, Hs = stripH();
  const inner = $('sv-inner');
  const top = RULER + chartRoom();
  inner.style.width = (L + 40) + 'px'; inner.style.height = (Hs + top) + 'px';
  const cbox = $('sv-chart');
  cbox.style.width = L + 'px'; cbox.style.height = S.chartH + 'px'; cbox.style.top = RULER + 'px';
  cbox.replaceChildren();
  const strip = $('sv-strip');
  strip.style.width = L + 'px'; strip.style.height = Hs + 'px'; strip.style.top = top + 'px';
  const ov = $('sv-over');
  ov.style.width = L + 'px'; ov.style.height = Hs + 'px'; ov.style.top = top + 'px';
  ov.replaceChildren();
  {
    // across the strip (pt) -> down the window (px), the way the page is turned
    const [a, b] = across(), ya = corner(a, 0, S.scale).y, yb = corner(b, 0, S.scale).y, y0 = Math.min(ya, yb);
    S.yOf = x => ya - y0 + (x - a) * (yb - ya) / (b - a);
  }
  $('sv-ruler').style.width = L + 'px';
  ruler();
  S.tiles = [];
  strip.replaceChildren();
  for (let x = 0; x < L; x += TILE_PX) S.tiles.push({ x, w: Math.min(TILE_PX, L - x), el: null, key: null, cv: null, ckey: null });
  if (isFinite(keep)) body.scrollLeft = Math.max(0, xOf(Math.max(S.info.top, keep)));
  draw();
}

function ruler() {
  const r = $('sv-ruler');
  const pxm = ppm() * S.scale;
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 250, 500].find(s => s * pxm >= 64) || 1000;
  const minor = step / 5;
  const out = [];
  for (let d = Math.ceil(S.info.top / minor) * minor; d <= S.info.bottom + 1e-6; d += minor) {
    const x = xOf(d), major = Math.abs(d / step - Math.round(d / step)) < 1e-6;
    out.push(`<i style="left:${x.toFixed(1)}px;height:${major ? 8 : 4}px"></i>`);
    if (major) out.push(`<span style="left:${x.toFixed(1)}px">${fmt(d)}</span>`);
  }
  r.innerHTML = out.join('');
}

// tiles: TILE_PX long, drawn when they near the window, dropped when far
function draw() {
  if (!S.page || !S.info) return;
  const body = $('sv-body'), v0 = body.scrollLeft - TILE_PX, v1 = body.scrollLeft + body.clientWidth + TILE_PX;
  const strip = $('sv-strip'), dpr = Math.min(2, window.devicePixelRatio || 1);
  const [a, b] = across(), Hs = stripH(), key = S.gen + ':' + S.scale.toFixed(5) + ':' + S.curves;
  for (const t of S.tiles) {
    const near = t.x + t.w > v0 && t.x < v1;
    if (!near) { if (t.el) { t.el.remove(); t.el = null; t.key = null; } if (t.cv) { t.cv.remove(); t.cv = null; t.ckey = null; } continue; }
    if (t.el && t.key === key) continue;
    if (t.el) t.el.remove();
    // keep each canvas under the browser's limits at big zooms
    const k = Math.min(dpr, 8000 / Math.max(1, t.w), 8000 / Math.max(1, Hs));
    const sc = S.scale * k;
    const y0 = t.x / (ppm() * S.scale) * ppm(), y1 = (t.x + t.w) / (ppm() * S.scale) * ppm();
    const p = [corner(a, y0, sc), corner(b, y0, sc), corner(a, y1, sc), corner(b, y1, sc)];
    const minx = Math.min(...p.map(q => q.x)), miny = Math.min(...p.map(q => q.y));
    const W = Math.max(...p.map(q => q.x)) - minx, H = Math.max(...p.map(q => q.y)) - miny;
    const cv = document.createElement('canvas');
    cv.width = Math.max(1, Math.round(W)); cv.height = Math.max(1, Math.round(H));
    cv.style.width = t.w + 'px'; cv.style.height = Hs + 'px'; cv.style.left = t.x + 'px';
    strip.append(cv);
    t.el = cv; t.key = key;
    const vp = S.page.getViewport({ scale: sc, rotation: S.rot });
    S.page.render({ canvasContext: cv.getContext('2d'), viewport: vp, transform: [1, 0, 0, 1, -minx, -miny] }).promise.catch(() => {});
  }
  S.mdLeft = mdOf(body.scrollLeft);
  chart();
  overlay();
  mark();
}

// ---------- the cursors: this one's, the section's ----------
let marked = null, sent = 0;
function post(md) {
  if (!ch || !WA) return;
  const now = Date.now();
  if (md != null && now - sent < 40) return;
  sent = now;
  ch.postMessage({ type: 'cursor', from: 'strip', wa: WA, md });
}
function cross(e) {
  if (!S.info) return;
  const inner = $('sv-inner').getBoundingClientRect(), x = e.clientX - inner.left, L = (S.info.bottom - S.info.top) * ppm() * S.scale;
  if (x < 0 || x > L) { leave(); return; }
  const c = $('sv-cross'), md = mdOf(x), body = $('sv-body');
  c.hidden = false; c.style.left = x + 'px';
  // its words on the side of the line with room for them
  c.classList.toggle('sv-flip', e.clientX - body.getBoundingClientRect().left > body.clientWidth * 0.55);
  $('sv-cross-md').innerHTML = esc(fmt(md, 1) + ' m MD') + readsAt(md);
  post(md);
}
function leave() { $('sv-cross').hidden = true; post(null); }
function mark() {
  const m = $('sv-mark');
  if (marked == null || !S.info || marked < S.info.top || marked > S.info.bottom) { m.hidden = true; return; }
  m.hidden = false; m.style.left = xOf(marked) + 'px';
  $('sv-mark-md').textContent = fmt(marked, 1) + ' m';
}
function goTo(md, quiet) {
  if (!S.info || md == null || !isFinite(md)) return;
  // a depth past this printout: the printout that has it, if the well has one
  if (md < S.info.top || md > S.info.bottom) {
    const p = pick(S.prints.filter(x => md >= x.top && md <= x.bottom), md);
    if (p && p !== S.cur) { S.mdLeft = md - 5; openPrint(p); }
    return;
  }
  const body = $('sv-body'), x = xOf(md);
  if (!quiet || x < body.scrollLeft + 40 || x > body.scrollLeft + body.clientWidth - 40) body.scrollLeft = Math.max(0, x - body.clientWidth / 3);
}

// ---------- wiring ----------
function wire() {
  const z = $('sv-zoom');
  try { const saved = JSON.parse(localStorage.getItem(KEY) || '{}'); if (saved.zoom != null) z.value = saved.zoom; } catch (e) { /* private mode */ }
  $('sv-curves').setAttribute('aria-pressed', String(!!S.curves));
  $('sv-follow').setAttribute('aria-pressed', String(!!S.follow));
  let zt = 0;
  z.oninput = () => { clearTimeout(zt); zt = setTimeout(() => { save(); layout(S.mdLeft); }, 120); };
  $('sv-fit').onclick = () => { z.value = 40; save(); layout(S.mdLeft); };       // 40: zoomScale() is fitScale() there
  $('sv-curves').onclick = () => { S.curves = !S.curves; $('sv-curves').setAttribute('aria-pressed', String(S.curves)); save(); layout(S.mdLeft); };
  $('sv-follow').onclick = () => { S.follow = !S.follow; $('sv-follow').setAttribute('aria-pressed', String(S.follow)); save(); };
  $('sv-md').onchange = () => goTo(+$('sv-md').value);
  const body = $('sv-body');
  let raf = 0;
  body.addEventListener('scroll', () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; draw(); }); });
  // the wheel runs along the strip; with Shift (or a trackpad's sideways swipe) as it comes
  body.addEventListener('wheel', e => {
    if (e.ctrlKey || e.metaKey) { e.preventDefault(); z.value = Math.max(0, Math.min(100, +z.value - Math.sign(e.deltaY) * 4)); z.oninput(); return; }
    if (!e.shiftKey && Math.abs(e.deltaY) > Math.abs(e.deltaX) && body.scrollHeight <= body.clientHeight + 2) { body.scrollLeft += e.deltaY; e.preventDefault(); }
  }, { passive: false });
  body.addEventListener('mousemove', cross);
  body.addEventListener('mouseleave', leave);
  addEventListener('resize', () => { clearTimeout(zt); zt = setTimeout(() => layout(S.mdLeft), 150); });
  addEventListener('keydown', e => {
    if (/input|select|textarea/i.test(e.target.tagName)) return;
    if (e.key === '+' || e.key === '=') { z.value = Math.min(100, +z.value + 8); z.oninput(); }
    if (e.key === '-') { z.value = Math.max(0, +z.value - 8); z.oninput(); }
    if ((e.key === 'a' || e.key === 'A') && !e.metaKey && !e.ctrlKey && S.reads && S.reads.list.length) flip();
    if ((e.key === 'c' || e.key === 'C') && !e.metaKey && !e.ctrlKey && S.reads && S.reads.list.length) flipChart();
  });
  if (ch) ch.onmessage = e => {
    const d = e.data || {};
    // the section turned to another well: this one goes with it
    if (d.type === 'well' && d.wa && d.wa !== WA && S.follow) { showWell(d.wa, null); return; }
    // the section's cursor (older senders carry no type)
    if ((d.type === 'cursor' && d.from === 'section') || (!d.type && d.md !== undefined)) {
      if (d.wa !== WA) return;
      marked = d.md == null || !isFinite(d.md) ? null : +d.md;
      mark();
      if (marked != null && S.follow) goTo(marked, true);
    }
  };
}

async function start() {
  wire();
  if (window.pdfjsLib) pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
  const ok = await fetch('/api/strips/status').then(r => (r.ok ? r.json() : null)).catch(() => null);
  S.ok = !!(ok && ok.ok);
  if (!S.ok) msg('StripView shows the original mud-log printouts, which are not public data and are not on this site. '
    + 'Open FracView from your own computer, with the printouts drive plugged in, to see them.');
  showWell(WA, Q.get('md') != null ? +Q.get('md') : null);
}
start();
})();
