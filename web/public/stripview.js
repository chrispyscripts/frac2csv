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
            follow: true, tiles: [], gen: 0, mdLeft: null, rot: 270, ok: false, wellSeq: 0 };
try { const saved = JSON.parse(localStorage.getItem(KEY) || '{}'); S.curves = !!saved.curves; S.follow = saved.follow !== false; } catch (e) { /* private mode */ }
const save = () => { try { localStorage.setItem(KEY, JSON.stringify({ curves: S.curves, follow: S.follow, zoom: $('sv-zoom').value })); } catch (e) { /* private mode */ } };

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
  return Math.max(0.15, ($('sv-body').clientHeight - RULER - 18) / (b - a));
}
function zoomScale() {
  const v = +$('sv-zoom').value / 100;                     // 0..1; 0.4 is the fit
  return fitScale() * Math.pow(4, v * 2 - 0.8);
}

function clearStrip() {
  S.gen++; S.info = null; S.page = null;
  $('sv-strip').replaceChildren(); $('sv-ruler').replaceChildren();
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
    + '. The original WellSight printout, not public data: shown from this computer only.';
  msg('');
  layout(S.mdLeft != null ? S.mdLeft : (Q.get('md') != null ? +Q.get('md') - 5 : null));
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
  S.scale = zoomScale();
  $('sv-scale').textContent = fmt(ppm() * S.scale, 1) + ' px/m';
  const L = (S.info.bottom - S.info.top) * ppm() * S.scale, Hs = stripH();
  const inner = $('sv-inner');
  inner.style.width = (L + 40) + 'px'; inner.style.height = (Hs + RULER) + 'px';
  const strip = $('sv-strip');
  strip.style.width = L + 'px'; strip.style.height = Hs + 'px'; strip.style.top = RULER + 'px';
  $('sv-ruler').style.width = L + 'px';
  ruler();
  S.tiles = [];
  strip.replaceChildren();
  for (let x = 0; x < L; x += TILE_PX) S.tiles.push({ x, w: Math.min(TILE_PX, L - x), el: null, key: null });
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
    if (!near) { if (t.el) { t.el.remove(); t.el = null; t.key = null; } continue; }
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
  const c = $('sv-cross'), md = mdOf(x);
  c.hidden = false; c.style.left = x + 'px';
  $('sv-cross-md').textContent = fmt(md, 1) + ' m MD';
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
