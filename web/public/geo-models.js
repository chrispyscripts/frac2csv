// FracView — the Alberta Geological Survey's formation models, under a 3D area.
//
// scripts/build_ags_models.py cuts the AGS grids (the provincial geological
// framework, and the detailed Duvernay, Montney and Cardium models) into tiles
// on the province's 500 m grid (10TM). The local server mounts that folder at
// data/models/; where it is missing, StratumModels.ready resolves null and the
// 3D view offers no layers.
//
// area() samples every horizon on a mesh over the 3D view's area and turns it
// into the scene's frame: a horizon's elevation (metres above sea level) less
// the kelly bushing the wells nearby measure their TVD from, so a surface lies
// at the same TVD under a well as that well's own log puts it. A unit is the
// rock between two horizons where it is more than half a metre thick: the
// Duvernay ends against the Leduc reefs and the Cooking Lake platform, so the
// edge of the Duvernay slab is the edge of the shelf.
//
// The layers shown are a setting (localStorage stratum.geoLayers) shared by
// every window. Public data: Open Government Licence – Alberta, with the
// Alberta Energy Regulator / Alberta Geological Survey named wherever it shows.
(() => {
'use strict';
const ROOT = 'data/models/';
const KEY = 'stratum.geoLayers';
const ND = -32768;
const dark = () => { const d = document.documentElement; return !!(d && d.dataset && d.dataset.theme === 'dark'); };
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

let IDX = null;
const ready = fetch(ROOT + 'index.json').then(r => (r.ok ? r.json() : null))
  .then(d => { IDX = d && d.grid && Array.isArray(d.packs) ? d : null; return IDX; }).catch(() => null);

// ---------- 10TM (NAD83, GRS80): transverse Mercator, Snyder's series ----------
const A_ = 6378137, F_ = 1 / 298.257222101, E2 = F_ * (2 - F_), EP2 = E2 / (1 - E2), RAD = Math.PI / 180;
function tmForward(lat, lon, P) {
  P = P || (IDX && IDX.proj) || { lon0: -115, k0: 0.9992, fe: 500000, fn: 0 };
  const phi = lat * RAD, lam = (lon - P.lon0) * RAD, s = Math.sin(phi), c = Math.cos(phi), t = Math.tan(phi);
  const N = A_ / Math.sqrt(1 - E2 * s * s), T = t * t, C = EP2 * c * c, A = lam * c, e4 = E2 * E2, e6 = e4 * E2;
  const M = A_ * ((1 - E2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi - (3 * E2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * Math.sin(2 * phi)
    + (15 * e4 / 256 + 45 * e6 / 1024) * Math.sin(4 * phi) - (35 * e6 / 3072) * Math.sin(6 * phi));
  const x = P.fe + P.k0 * N * (A + (1 - T + C) * A ** 3 / 6 + (5 - 18 * T + T * T + 72 * C - 58 * EP2) * A ** 5 / 120);
  const y = P.fn + P.k0 * (M + N * t * (A * A / 2 + (5 - T + 9 * C + 4 * C * C) * A ** 4 / 24 + (61 - 58 * T + T * T + 600 * C - 330 * EP2) * A ** 6 / 720));
  return [x, y];
}

// ---------- tiles ----------
// gzip of 'FVM1', uint16 layers, uint16 size, then each layer's size x size
// int16, row 0 the south row; a "delta" pack keeps layer k > 0 as metres below
// layer k - 1. Decoded to absolute elevations, once per tile.
const tiles = new Map();
async function bytes(r) {
  const b = new Uint8Array(await r.arrayBuffer());
  if (b[0] === 0x1f && b[1] === 0x8b) {
    const s = new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Uint8Array(await new Response(s).arrayBuffer());
  }
  return b;
}
function decode(b, delta) {
  if (String.fromCharCode(b[0], b[1], b[2], b[3]) !== 'FVM1') throw Error('not a model tile');
  const dv = new DataView(b.buffer, b.byteOffset, b.byteLength), n = dv.getUint16(4, true), s = dv.getUint16(6, true), m = s * s;
  const layers = [];
  for (let k = 0; k < n; k++) {
    const a = new Int16Array(m), o = 8 + k * m * 2;
    for (let i = 0; i < m; i++) a[i] = dv.getInt16(o + i * 2, true);
    if (delta && k) { const p = layers[k - 1]; for (let i = 0; i < m; i++) a[i] = p[i] === ND || a[i] === ND ? ND : p[i] - a[i]; }
    layers.push(a);
  }
  return { n, s, layers };
}
function tile(pack, tx, ty) {
  const id = tx + '-' + ty, key = pack.id + '/' + id;
  if (!pack._has) pack._has = new Set(pack.tiles || []);
  if (!pack._has.has(id)) return Promise.resolve(null);
  if (!tiles.has(key)) tiles.set(key, fetch(ROOT + 'tiles/' + pack.id + '/' + id + '.bin').then(r => { if (!r.ok) throw Error(key); return bytes(r); })
    .then(b => decode(b, !!pack.delta)).catch(e => { console.warn('model tile', e); return null; }));
  return tiles.get(key);
}

// ---------- the units of each pack ----------
// A unit is the rock from one horizon down to the next. The Duvernay model's
// horizons have holes where the reefs are; its middle carbonate zone is a
// unit of its own (the West Shale Basin only).
function packUnits(pack) {
  const L = pack.layers, ix = k => L.findIndex(l => l.k === k);
  if (pack.id === 'dv') return [
    { id: 'dv', t: 'Duvernay', d: 'The Duvernay Formation, from the AGS Duvernay model (MOD 2019-02)', top: ix('dv_top'), base: ix('dv_base'), c: '#a0703c', age: 'D' },
    { id: 'dv_carb', t: 'Duvernay carbonate zone', d: 'The middle Duvernay’s carbonate zone, West Shale Basin (AGS MOD 2019-02)', top: ix('dv_mid'), base: ix('dv_low'), c: '#4f8fc4', age: 'D' },
  ].filter(u => u.top >= 0 && u.base >= 0);
  const out = [];
  for (let k = 0; k + 1 < L.length; k++) {
    const l = L[k];
    out.push({ id: l.k, t: (l.t || l.k).replace(/\s*\(top: the ground\)$/, '').replace(/ top\b.*$/, '').replace(/ top \(.*\)$/, ''),
               d: l.d || '', top: k, base: k + 1, c: l.c || '#888888', age: l.age || '' });
  }
  return out;
}
const AGE = { Q: 'Quaternary', Pg: 'Paleogene', K: 'Cretaceous', J: 'Jurassic', T: 'Triassic', P: 'Permian', M: 'Mississippian',
  D: 'Devonian', E: 'Elk Point to Cambrian', PreC: 'Precambrian' };

// ---------- colours ----------
function rgb(h) { const n = parseInt(h.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
function mix(h, to, f) { const a = rgb(h), b = rgb(to); return `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * f)).join(',')})`; }
const SHADES = 6;
function shades(c, dk) { return Array.from({ length: SHADES }, (_, i) => dk ? mix(c, '#ffffff', i / (SHADES - 1) * .45) : mix(c, '#000000', (1 - i / (SHADES - 1)) * .32)); }

// ---------- an area ----------
// o: {lat0, lon0, R (half-width, m), wells: [{x, z, kb}]}
async function area(o) {
  const I = await ready;
  if (!I || !o || !(o.R > 0)) return null;
  const G = I.grid, T = G.tile || 64;
  const N = Math.max(25, Math.min(61, Math.round(2 * o.R / 350) + 1)), step = 2 * o.R / (N - 1), NN = N * N;
  const xs = new Float64Array(N), zs = new Float64Array(N);
  for (let i = 0; i < N; i++) { xs[i] = -o.R + i * step; zs[i] = -o.R + i * step; }
  const kx = 111320 * Math.cos(o.lat0 * RAD);
  // each mesh vertex on the province grid: a fractional column and row (cell centres)
  const fc = new Float64Array(NN), fr = new Float64Array(NN);
  let c0 = Infinity, c1 = -Infinity, r0 = Infinity, r1 = -Infinity;
  for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
    const v = r * N + c, [e, n] = tmForward(o.lat0 + zs[r] / 111320, o.lon0 + xs[c] / kx, I.proj);
    fc[v] = (e - G.x0) / G.cell - .5; fr[v] = (n - G.y0) / G.cell - .5;
    c0 = Math.min(c0, fc[v]); c1 = Math.max(c1, fc[v]); r0 = Math.min(r0, fr[v]); r1 = Math.max(r1, fr[v]);
  }
  if (c1 < 0 || r1 < 0 || c0 > G.ncols || r0 > G.nrows) return emptyArea(o, N, xs, zs);
  // the kelly bushing the scene measures from, as the wells near each vertex have it
  const kb = new Float64Array(NN), wk = (o.wells || []).filter(w => Number.isFinite(w.kb));
  for (let v = 0; v < NN; v++) {
    if (!wk.length) { kb[v] = 0; continue; }
    const x = xs[v % N], z = zs[(v / N) | 0];
    let sw = 0, s = 0;
    for (const w of wk) { const d2 = (w.x - x) ** 2 + (w.z - z) ** 2 + 250 ** 2, f = 1 / d2; sw += f; s += f * w.kb; }
    kb[v] = s / sw;
  }
  const tx0 = Math.max(0, Math.floor(c0 / T)), tx1 = Math.min(Math.ceil(G.ncols / T) - 1, Math.floor((c1 + 1) / T));
  const ty0 = Math.max(0, Math.floor(r0 / T)), ty1 = Math.min(Math.ceil(G.nrows / T) - 1, Math.floor((r1 + 1) / T));
  const units = [];
  await Promise.all(I.packs.map(async pack => {
    const got = new Map(), jobs = [];
    for (let ty = ty0; ty <= ty1; ty++) for (let tx = tx0; tx <= tx1; tx++) jobs.push(tile(pack, tx, ty).then(t => { if (t) got.set(tx + '-' + ty, t); }));
    await Promise.all(jobs);
    if (!got.size) return;
    const cell = (k, c, r) => {
      if (c < 0 || r < 0 || c >= G.ncols || r >= G.nrows) return NaN;
      const t = got.get(((c / T) | 0) + '-' + ((r / T) | 0));
      if (!t) return NaN;
      const v = t.layers[k][(r % T) * t.s + (c % T)];
      return v === ND ? NaN : v;
    };
    // bilinear over the valid neighbours, where the nearest cell has a value
    const sample = (k, v) => {
      const x = fc[v], y = fr[v], ci = Math.floor(x), ri = Math.floor(y), dx = x - ci, dy = y - ri;
      const near = cell(k, Math.round(x), Math.round(y));
      if (!Number.isFinite(near)) return NaN;
      let s = 0, w = 0;
      for (const [cc, rr, f] of [[ci, ri, (1 - dx) * (1 - dy)], [ci + 1, ri, dx * (1 - dy)], [ci, ri + 1, (1 - dx) * dy], [ci + 1, ri + 1, dx * dy]]) {
        const a = cell(k, cc, rr); if (Number.isFinite(a) && f > 0) { s += a * f; w += f; }
      }
      return w ? s / w : near;
    };
    const elev = new Map();
    const layer = k => { if (!elev.has(k)) { const a = new Float32Array(NN); for (let v = 0; v < NN; v++) a[v] = sample(k, v); elev.set(k, a); } return elev.get(k); };
    for (const u of packUnits(pack)) {
      const top = layer(u.top), base = layer(u.base), Y = new Float32Array(NN), B = new Float32Array(NN), on = new Uint8Array(NN);
      let n = 0, lo = Infinity, hi = -Infinity, th = 0;
      for (let v = 0; v < NN; v++) {
        const a = top[v], b = base[v];
        Y[v] = a - kb[v]; B[v] = b - kb[v];
        if (Number.isFinite(a) && Number.isFinite(b) && a - b > .5) { on[v] = 1; n++; lo = Math.min(lo, a); hi = Math.max(hi, a); th += a - b; }
      }
      if (n) units.push({ ...u, pack: pack.id, packName: pack.short || pack.name, model: pack.model, detail: !pack.delta, top: Y, base: B, on, n,
        share: n / NN, lo, hi, thick: th / n });
    }
  }));
  // shallow to deep, the detailed models before the framework's
  units.sort((a, b) => (b.hi + b.lo) / 2 - (a.hi + a.lo) / 2);
  return build(o, N, xs, zs, step, kb, units);
}
function emptyArea(o, N, xs, zs) { return build(o, N, xs, zs, 2 * o.R / (N - 1), new Float64Array(N * N), []); }

function build(o, N, xs, zs, step, kb, units) {
  const byId = new Map(units.map(u => [u.id, u]));
  const R = o.R;
  // a unit's top and base at a scene point (x, z), bilinear on the mesh; null outside it
  function at(u, x, z) {
    const fx = (x + R) / step, fz = (z + R) / step, c = Math.floor(fx), r = Math.floor(fz);
    if (c < 0 || r < 0 || c >= N - 1 || r >= N - 1) return null;
    const v = [r * N + c, r * N + c + 1, (r + 1) * N + c, (r + 1) * N + c + 1];
    if (!v.every(i => u.on[i])) return null;
    const dx = fx - c, dz = fz - r, w = [(1 - dx) * (1 - dz), dx * (1 - dz), (1 - dx) * dz, dx * dz];
    let t = 0, b = 0; v.forEach((i, j) => { t += u.top[i] * w[j]; b += u.base[i] * w[j]; });
    return { top: t, base: b };
  }
  // the shown unit a scene point lies in (scene y = -TVD)
  function unitAt(q, ids) {
    for (const u of units) { if (ids && !ids.has(u.id)) continue; const s = at(u, q[0], q[2]); if (s && q[1] <= s.top && q[1] >= s.base) return u; }
    return null;
  }
  // where a path crosses a unit's top and base: [{i, f, unit, edge: 'top'|'base', q}]
  function crossings(points, ids) {
    const out = [];
    for (const u of units) {
      if (ids && !ids.has(u.id)) continue;
      for (const edge of ['top', 'base']) {
        let prev = null;
        for (let i = 0; i < points.length; i++) {
          const q = points[i], s = at(u, q[0], q[2]), d = s ? q[1] - s[edge] : null;
          if (d != null && prev != null && prev.d !== 0 && Math.sign(d) !== Math.sign(prev.d)) {
            const f = prev.d / (prev.d - d), a = points[i - 1];
            out.push({ i: i - 1, f, unit: u, edge, q: [a[0] + (q[0] - a[0]) * f, a[1] + (q[1] - a[1]) * f, a[2] + (q[2] - a[2]) * f] });
          }
          prev = d == null ? null : { d };
        }
      }
    }
    return out;
  }
  // ---------- drawing (before the wells: they stay in front) ----------
  // the top filled in shades of the unit's colour by depth, the base a faint
  // mesh, and a wall wherever the unit ends: at the area's edge, and where it
  // pinches out or meets a reef (for the Duvernay, the shelf edge), drawn hard
  function draw(ctx, project, ids, opt = {}) {
    const dk = dark(), shown = units.filter(u => ids.has(u.id));
    if (!shown.length) return [];
    const labels = [];
    // deepest first: the shallower ones lie over them
    for (const u of shown.slice().reverse()) {
      const P = new Array(N * N), Q = new Array(N * N), on = u.on;
      for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
        const v = r * N + c; if (!on[v]) continue;
        P[v] = project([xs[c], u.top[v], zs[r]]); Q[v] = project([xs[c], u.base[v], zs[r]]);
      }
      const sh = shades(u.c, dk), paths = sh.map(() => new Path2D()), span = Math.max(1, u.hi - u.lo);
      // a cell is drawn where three or four of its corners have the unit: a
      // corner missing cuts it on the diagonal, so the edge runs at 45° and
      // not in 500 m steps
      const cnt = (r, c) => (r < 0 || c < 0 || r >= N - 1 || c >= N - 1) ? 0
        : on[r * N + c] + on[r * N + c + 1] + on[(r + 1) * N + c] + on[(r + 1) * N + c + 1];
      const walls = new Path2D(), edge = new Path2D(), pinch = new Path2D(), wire = new Path2D();
      const side = (a, b, inner) => {
        const pa = P[a], pb = P[b], qa = Q[a], qb = Q[b];
        walls.moveTo(pa[0], pa[1]); walls.lineTo(pb[0], pb[1]); walls.lineTo(qb[0], qb[1]); walls.lineTo(qa[0], qa[1]); walls.closePath();
        const e = inner ? pinch : edge; e.moveTo(pa[0], pa[1]); e.lineTo(pb[0], pb[1]);
        edge.moveTo(qa[0], qa[1]); edge.lineTo(qb[0], qb[1]);
      };
      const inside = (r, c) => r >= 0 && c >= 0 && r < N - 1 && c < N - 1;
      const W = Math.max(2, Math.round(N / 12));
      for (let r = 0; r < N - 1; r++) for (let c = 0; c < N - 1; c++) {
        const n = cnt(r, c);
        if (n < 3) continue;
        // corners anticlockwise: (r,c) (r,c+1) (r+1,c+1) (r+1,c)
        const V = [r * N + c, r * N + c + 1, (r + 1) * N + c + 1, (r + 1) * N + c], have = V.filter(v => on[v]);
        // shaded by the top's elevation (the kelly bushing added back): deeper is darker
        let el = 0; have.forEach(v => { el += u.top[v] + kb[v]; }); el /= have.length;
        const k = Math.max(0, Math.min(SHADES - 1, Math.round((el - u.lo) / span * (SHADES - 1))));
        const p = paths[k];
        p.moveTo(P[have[0]][0], P[have[0]][1]); for (let i = 1; i < have.length; i++) p.lineTo(P[have[i]][0], P[have[i]][1]); p.closePath();
        if (n === 4) {
          if (r % W === 0) { wire.moveTo(P[V[0]][0], P[V[0]][1]); wire.lineTo(P[V[1]][0], P[V[1]][1]); }
          if (c % W === 0) { wire.moveTo(P[V[0]][0], P[V[0]][1]); wire.lineTo(P[V[3]][0], P[V[3]][1]); }
        }
        // each side with both corners: a wall where the cell across it is not drawn
        const across = [[r - 1, c], [r, c + 1], [r + 1, c], [r, c - 1]];
        for (let s = 0; s < 4; s++) {
          const a = V[s], b = V[(s + 1) % 4];
          if (!on[a] || !on[b]) continue;
          const [rr, cc] = across[s];
          if (cnt(rr, cc) < 3) side(a, b, inside(rr, cc));
        }
        // a cut cell: its diagonal is where the unit ends
        if (n === 3) { const m = V.findIndex(v => !on[v]); side(V[(m + 1) % 4], V[(m + 3) % 4], true); }
      }
      const focus = opt.focus === u.id, a = (dk ? .3 : .26) * (focus ? 1.6 : 1) * (opt.alpha || 1);
      ctx.save();
      ctx.globalAlpha = a; paths.forEach((p, i) => { ctx.fillStyle = sh[i]; ctx.fill(p); });
      ctx.globalAlpha = Math.min(1, a * 1.35); ctx.fillStyle = sh[Math.floor(SHADES / 2)]; ctx.fill(walls);
      ctx.globalAlpha = dk ? .32 : .38; ctx.strokeStyle = sh[dk ? SHADES - 1 : 0]; ctx.lineWidth = .6; ctx.stroke(wire);
      ctx.globalAlpha = dk ? .55 : .6; ctx.lineWidth = .8; ctx.strokeStyle = u.c; ctx.stroke(edge);
      // the pinch-out, or the shelf edge: where the unit ends inside the area
      ctx.globalAlpha = .95; ctx.lineWidth = focus ? 2.6 : 1.8; ctx.strokeStyle = dk ? mix(u.c, '#ffffff', .25) : mix(u.c, '#000000', .2); ctx.stroke(pinch);
      ctx.restore();
      // a label where the unit's top reaches furthest right on screen (the
      // panel covers the left)
      let best = null;
      for (let v = 0; v < N * N; v++) if (P[v] && (!best || P[v][0] > best[0])) best = P[v];
      if (best) labels.push({ u, x: best[0], y: best[1] });
    }
    // the labels, out of each other's way
    ctx.save(); ctx.font = '600 11px system-ui,sans-serif'; ctx.textBaseline = 'middle';
    const placed = [];
    for (const l of labels.sort((a, b) => a.y - b.y)) {
      const ch = ctx.canvas.clientHeight || ctx.canvas.height;
      let y = Math.max(14, Math.min(ch - 40, l.y)); while (placed.some(p => Math.abs(p - y) < 14)) y += 14;
      placed.push(y);
      const t = l.u.t, w = ctx.measureText(t).width, cw = ctx.canvas.clientWidth || ctx.canvas.width, x = Math.max(6, Math.min(cw - w - 14, l.x + 8));
      ctx.globalAlpha = .85; ctx.fillStyle = dk ? '#0d1924' : '#ffffff'; ctx.fillRect(x - 3, y - 8, w + 6, 16);
      ctx.globalAlpha = 1; ctx.fillStyle = dk ? mix(l.u.c, '#ffffff', .35) : mix(l.u.c, '#000000', .25); ctx.fillText(t, x, y);
    }
    ctx.restore();
    return labels;
  }
  return { N, R, step, xs, zs, kb, units, byId, at, unitAt, crossings, draw, lat0: o.lat0, lon0: o.lon0 };
}

// ---------- the setting ----------
function chosen() { try { const a = JSON.parse(localStorage.getItem(KEY) || '[]'); return new Set(Array.isArray(a) ? a : []); } catch (e) { return new Set(); } }
function setChosen(ids) {
  const a = [...ids];
  try { localStorage.setItem(KEY, JSON.stringify(a)); } catch (e) { /* private mode */ }
  window.dispatchEvent(new CustomEvent('stratum:geolayers', { detail: a }));
}
addEventListener('storage', e => { if (e.key === KEY) window.dispatchEvent(new CustomEvent('stratum:geolayers', { detail: [...chosen()] })); });
// the Duvernay shelf: the Duvernay shales, the Leduc reefs and platform they
// lap against, and the Cooking Lake platform beneath
const SHELF = ['dv', 'pgf_54', 'pgf_55', 'pgf_56'];
function shelfIds(ar) {
  const has = id => ar && ar.byId.has(id), out = [];
  if (has('dv')) out.push('dv'); else if (has('pgf_54')) out.push('pgf_54');
  ['pgf_55', 'pgf_56'].forEach(id => { if (has(id)) out.push(id); });
  return out;
}

// ---------- the panel: which layers, under the button that opens it ----------
const CSS = `
.gm{position:fixed;z-index:90;width:330px;max-width:calc(100vw - 16px);max-height:min(560px,calc(100vh - 24px));display:flex;flex-direction:column;background:#ffffff;border:1px solid #b9c8d2;border-radius:12px;
  box-shadow:0 16px 40px rgba(20,33,43,.22);padding:12px 13px 10px;color:#14212b;font:13px/1.4 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;box-sizing:border-box}
.gm h3{margin:0 0 4px;font-size:13.5px;font-weight:650}
.gm .sub{color:#566b78;font-size:11.5px;margin:0 0 8px}
.gm .pre{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}
.gm button{background:#eef3f6;border:1px solid #b9c8d2;border-radius:7px;color:#14212b;padding:5px 10px;font:inherit;font-size:12.5px;cursor:pointer}
.gm button.on{border-color:#0d8577;background:#e2f3f0}
.gm button:hover{border-color:#0d8577}
.gm .list{overflow:auto;min-height:60px;border-top:1px solid #d3dde4;padding-top:4px}
.gm .grp{margin:8px 0 2px;color:#566b78;font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.04em}
.gm label{display:grid;grid-template-columns:16px 12px 1fr auto;gap:7px;align-items:center;margin:3px 0;font-size:12.5px;cursor:pointer;padding:1px 2px;border-radius:5px}
.gm label:hover{background:#eef3f6}
.gm label i{width:12px;height:12px;border-radius:3px;display:inline-block}
.gm label small{color:#7b8e9a;font:11px ui-monospace,Menlo,monospace;white-space:nowrap}
.gm label input{margin:0;accent-color:#0d8577}
.gm .foot{margin-top:8px;padding-top:7px;border-top:1px solid #d3dde4;color:#7b8e9a;font-size:11px;line-height:1.35}
.gm .none{color:#566b78;font-size:12.5px;padding:8px 0}
.gm input:focus-visible,.gm button:focus-visible{outline:2px solid #0d8577;outline-offset:1px}
[data-theme=dark] .gm{background:#0d1924;border-color:#345260;box-shadow:0 16px 40px #000b;color:#e7f4fa}
[data-theme=dark] .gm .sub,[data-theme=dark] .gm .grp,[data-theme=dark] .gm .none{color:#93adb9}
[data-theme=dark] .gm button{background:#152936;border-color:#345260;color:#e7f4fa}
[data-theme=dark] .gm button.on{border-color:#5ee2d0;background:#14403f}
[data-theme=dark] .gm button:hover{border-color:#5ee2d0}
[data-theme=dark] .gm .list,[data-theme=dark] .gm .foot{border-top-color:#243a46}
[data-theme=dark] .gm label:hover{background:#152936}
[data-theme=dark] .gm label small,[data-theme=dark] .gm .foot{color:#7f97a4}
[data-theme=dark] .gm label input{accent-color:#5ee2d0}
[data-theme=dark] .gm input:focus-visible,[data-theme=dark] .gm button:focus-visible{outline-color:#5ee2d0}`;
let open = null;
function close() { if (open) { open.el.remove(); document.removeEventListener('pointerdown', open.outside, true); open.anchor.setAttribute('aria-expanded', 'false'); const f = open.onFocus; open = null; if (f) f(null); } }
const fmtM = v => Math.round(v).toLocaleString();
// anchor: the button; ar: an area (or a promise of one); o.onFocus(id|null) as the pointer moves over the list
function panel(anchor, ar, o = {}) {
  if (open && open.anchor === anchor) { close(); return; }
  close();
  if (!document.getElementById('gm-style')) { const st = document.createElement('style'); st.id = 'gm-style'; st.textContent = CSS; document.head.append(st); }
  const el = document.createElement('div');
  el.className = 'gm'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-label', 'Geology layers');
  el.innerHTML = `<h3>Geology layers</h3><div class="sub">Loading the AGS models for this area…</div>`;
  document.body.append(el);
  const place = () => {
    const r = anchor.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
    el.style.left = Math.max(8, Math.min(innerWidth - w - 8, r.right - w)) + 'px';
    el.style.top = (r.bottom + 6 + h <= innerHeight - 8 ? r.bottom + 6 : Math.max(8, r.top - h - 6)) + 'px';
  };
  place();
  const outside = e => { if (!el.contains(e.target) && !anchor.contains(e.target)) close(); };
  document.addEventListener('pointerdown', outside, true);
  el.addEventListener('keydown', e => { if (e.key === 'Escape') { close(); anchor.focus(); } });
  anchor.setAttribute('aria-expanded', 'true');
  open = { el, anchor, outside, onFocus: o.onFocus };
  Promise.resolve(ar).then(a => {
    if (!open || open.el !== el) return;
    fill(el, a, o); place();
  });
}
function fill(el, ar, o) {
  const credit = IDX && IDX.credit || 'Alberta Energy Regulator / Alberta Geological Survey';
  if (!ar || !ar.units.length) {
    el.innerHTML = `<h3>Geology layers</h3><div class="none">${IDX ? 'No AGS model reaches this area: the models cover Alberta.' : 'The formation models are not on this server.'}</div>
      <div class="foot">${esc(credit)}</div>`;
    return;
  }
  const ids = chosen(), U = ar.units;
  const detail = U.filter(u => u.detail), frame = U.filter(u => !u.detail);
  const tvd = u => `${fmtM(Math.max(0, -Math.max(...[...u.top].filter((_, i) => u.on[i]))))}–${fmtM(-Math.min(...[...u.top].filter((_, i) => u.on[i])))} m`;
  const row = u => `<label data-id="${esc(u.id)}" title="${esc(u.d || u.t)} · ${Math.round(u.share * 100)}% of the area · about ${fmtM(u.thick)} m thick"><input type="checkbox" value="${esc(u.id)}"${ids.has(u.id) ? ' checked' : ''}><i style="background:${esc(u.c)}"></i><span>${esc(u.t)}</span><small>${tvd(u)}</small></label>`;
  let ages = '', last = null;
  for (const u of frame) { if (u.age !== last) { ages += `<div class="grp">${esc(AGE[u.age] || u.age || 'Other')}</div>`; last = u.age; } ages += row(u); }
  const shelf = shelfIds(ar);
  el.innerHTML = `<h3>Geology layers</h3>
    <div class="sub">The AGS formation models under these wells, at the TVD each well’s log would meet them (top of each unit, below the kelly bushing).</div>
    <div class="pre">${shelf.length ? '<button type="button" name="shelf" title="The Duvernay shales and the Leduc reefs and Cooking Lake platform they end against: the shelf edge is where the Duvernay stops">Duvernay shelf</button>' : ''}<button type="button" name="none">None</button></div>
    <div class="list">${detail.length ? '<div class="grp">Detailed models</div>' + detail.map(row).join('') : ''}${frame.length ? ages : ''}</div>
    <div class="foot">Contains information licensed under the Open Government Licence – Alberta: ${esc(credit.replace(/^.*Source:\s*/, '').replace(/\.$/, ''))}. Models on a 500 m grid; a well’s own tops are the better depth.</div>`;
  const sync = () => {
    const now = chosen();
    el.querySelectorAll('input[type=checkbox]').forEach(i => { i.checked = now.has(i.value); });
    const b = el.querySelector('[name=shelf]');
    if (b) b.classList.toggle('on', shelf.every(id => now.has(id)) && now.size === shelf.length);
  };
  sync();
  el.addEventListener('change', e => {
    const i = e.target.closest('input[type=checkbox]'); if (!i) return;
    const now = chosen(); i.checked ? now.add(i.value) : now.delete(i.value); setChosen(now); sync();
  });
  const b = el.querySelector('[name=shelf]');
  if (b) b.onclick = () => { setChosen(new Set(shelf)); sync(); };
  el.querySelector('[name=none]').onclick = () => { setChosen(new Set()); sync(); };
  el.addEventListener('pointerover', e => { const l = e.target.closest('label[data-id]'); if (o.onFocus) o.onFocus(l ? l.dataset.id : null); });
  el.addEventListener('pointerleave', () => { if (o.onFocus) o.onFocus(null); });
  const first = el.querySelector('button, input'); if (first) first.focus();
}

window.StratumModels = { ready, index: () => IDX, area, tmForward, chosen, setChosen, panel, close, shelfIds, SHELF, AGE, KEY,
  credit: () => (IDX && IDX.credit) || '' };
})();
