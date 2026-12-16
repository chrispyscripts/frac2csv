// geo-models.js: the AGS formation layers under a 3D area; and logs.js's
// fluorescence, the samples' runs read as a log type. An invented grid, tiles
// and wells only.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict'), path = require('node:path'), zlib = require('node:zlib');
const read = f => fs.readFileSync(path.join(__dirname, '../web/public', f), 'utf8');

const ND = -32768, T = 4, CELL = 500;
// a tile file: gzip of 'FVM1', uint16 layers, uint16 size, int16 layers (row 0 south)
function tileFile(layers) {
  const n = layers.length, m = T * T, b = Buffer.alloc(8 + n * m * 2);
  b.write('FVM1', 0, 'latin1'); b.writeUInt16LE(n, 4); b.writeUInt16LE(T, 6);
  layers.forEach((a, k) => a.forEach((v, i) => b.writeInt16LE(v, 8 + (k * m + i) * 2)));
  return zlib.gzipSync(b);
}

const store = new Map(), events = [];
const files = new Map();
const win = {
  document: { documentElement: { dataset: { theme: 'light' } }, getElementById: () => null, head: { append() {} }, createElement: () => ({}) },
  localStorage: { getItem: k => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) },
  fetch: async u => {
    const f = files.get(u);
    if (!f) return { ok: false, status: 404, json: async () => null, arrayBuffer: async () => new ArrayBuffer(0) };
    return { ok: true, json: async () => JSON.parse(f.toString()), arrayBuffer: async () => f.buffer.slice(f.byteOffset, f.byteOffset + f.byteLength) };
  },
  addEventListener: () => {}, dispatchEvent: e => events.push(e),
  CustomEvent: class { constructor(t, o) { this.type = t; this.detail = o && o.detail; } },
  Blob, Response, DecompressionStream, DataView, Int16Array, Uint8Array, Float32Array, Float64Array, ArrayBuffer,
  Promise, Math, Number, String, Object, Array, Map, Set, JSON, isFinite, Infinity, NaN, console,
  Path2D: class { constructor() { this.ops = 0; } moveTo() { this.ops++; } lineTo() { this.ops++; } closePath() {} },
};
win.window = win;
vm.createContext(win);

(async () => {
  // ---------- geo-models.js ----------
  // the grid first needs the projection: load the module once with no index to borrow it
  vm.runInContext(read('geo-models.js'), win);
  const tm = win.StratumModels.tmForward;
  const lat0 = 55, lon0 = -115.2, [e0, n0] = tm(lat0, lon0, { lon0: -115, k0: 0.9992, fe: 500000, fn: 0 });
  // an 8 x 8 grid of 500 m cells, the area's centre in its middle
  const G = { x0: e0 - 4 * CELL, y0: n0 - 4 * CELL, cell: CELL, ncols: 8, nrows: 8, tile: T };
  const tiles = { dv: [], pgf: [] };
  for (let ty = 0; ty < 2; ty++) for (let tx = 0; tx < 2; tx++) {
    const top = [], base = [], f1 = [], f2 = [], f3 = [];
    for (let r = 0; r < T; r++) for (let c = 0; c < T; c++) {
      const col = tx * T + c;
      // the Duvernay: 50 m thick in the west, a reef (no Duvernay) in the east
      top.push(col >= 4 ? ND : -2000); base.push(col >= 4 ? ND : -2050);
      // the framework: the ground at 800 m, then 2,700 m down, then 200 m more (kept as deltas)
      f1.push(800); f2.push(2700); f3.push(200);
    }
    files.set(`data/models/tiles/dv/${tx}-${ty}.bin`, tileFile([top, base]));
    files.set(`data/models/tiles/pgf/${tx}-${ty}.bin`, tileFile([f1, f2, f3]));
    tiles.dv.push(tx + '-' + ty); tiles.pgf.push(tx + '-' + ty);
  }
  const index = {
    v: 1, proj: { lon0: -115, k0: 0.9992, fe: 500000, fn: 0 }, grid: G, nodata: ND, credit: 'Contains information licensed under the Open Government Licence - Alberta. Source: Alberta Energy Regulator / Alberta Geological Survey.',
    packs: [
      { id: 'dv', name: 'Duvernay Formation', short: 'Duvernay', tiles: tiles.dv, layers: [{ k: 'dv_top', t: 'Duvernay top', c: '#a0703c' }, { k: 'dv_base', t: 'Duvernay base', c: '#6b4524' }] },
      { id: 'pgf', name: 'Framework', short: 'Framework', delta: true, tiles: tiles.pgf, layers: [
        { k: 'pgf_01', t: 'Upper rocks', age: 'K', c: '#7cbf52' }, { k: 'pgf_02', t: 'Lower rocks', age: 'D', c: '#c9934a' }, { k: 'pgf_03', t: 'Basement', age: 'PreC', c: '#d8578f' }] },
    ],
  };
  files.set('data/models/index.json', Buffer.from(JSON.stringify(index)));
  vm.runInContext(read('geo-models.js'), win);
  const M = win.StratumModels;
  assert.ok(await M.ready, 'the index loads');

  // two wells, both on an 800 m kelly bushing: the scene measures from there
  const A = await M.area({ lat0, lon0, R: 1000, wells: [{ x: -300, z: 0, kb: 800 }, { x: 300, z: 0, kb: 800 }] });
  const ids = A.units.map(u => u.id);
  assert.deepEqual([...ids].sort(), ['dv', 'pgf_01', 'pgf_02'], 'the units here: no carbonate zone, no unit under the last horizon');
  assert.equal(ids[0], 'pgf_01', 'shallowest first');
  const dv = A.byId.get('dv');
  assert.ok(dv.detail && !A.byId.get('pgf_02').detail);
  assert.ok(dv.share > .3 && dv.share < .7, 'the Duvernay covers the west half: ' + dv.share);
  assert.ok(Math.abs(dv.thick - 50) < 1);
  // the Duvernay's top 2,000 m below sea level lies 2,800 m below the kelly bushing
  const w = A.at(dv, -600, 0);
  assert.ok(w && Math.abs(w.top + 2800) < 1 && Math.abs(w.base + 2850) < 1, JSON.stringify(w));
  assert.equal(A.at(dv, 700, 0), null, 'none on the reef');
  // the framework's deltas come back as elevations: 800 - 2700 = -1900, then -2100
  const f2 = A.at(A.byId.get('pgf_02'), 0, 0);
  assert.ok(Math.abs(f2.top + 2700) < 1 && Math.abs(f2.base + 2900) < 1, JSON.stringify(f2));
  // a point in the Duvernay; the shown ones are asked first
  assert.equal(A.unitAt([-600, -2820, 0], new Set(['dv'])).id, 'dv');
  assert.equal(A.unitAt([-600, -2820, 0], new Set(['pgf_01'])), null);
  // a well drilled down through it crosses its top at 2,800 m TVD
  const pts = [[-600, 0, 0], [-600, -1500, 0], [-600, -2780, 0], [-600, -2830, 0], [-600, -3000, 0]];
  const x = A.crossings(pts, new Set(['dv']));
  const top = x.find(c => c.edge === 'top'), bot = x.find(c => c.edge === 'base');
  assert.ok(top && top.i === 2 && Math.abs(top.q[1] + 2800) < 1, JSON.stringify(top));
  assert.ok(bot && bot.i === 3 && Math.abs(bot.q[1] + 2850) < 1);
  // the Duvernay shelf: the Duvernay, and the Leduc and Cooking Lake where they are here
  assert.deepEqual([...M.shelfIds(A)], ['dv']);
  // drawing: fills and walls, a label for each unit drawn
  const calls = [];
  const ctx = new Proxy({ canvas: { clientWidth: 1200, clientHeight: 800 }, measureText: t => ({ width: t.length * 6 }) },
    { get: (o, k) => (k in o ? o[k] : (...a) => calls.push(k)), set: (o, k, v) => { o[k] = v; return true; } });
  const project = q => [600 + q[0] * .1, 400 - q[1] * .1 + q[2] * .05, q[2]];
  const labels = A.draw(ctx, project, new Set(['dv', 'pgf_02']), {});
  assert.deepEqual(Array.from(labels, l => l.u.id).sort(), ['dv', 'pgf_02']);
  assert.ok(calls.filter(k => k === 'fill').length >= 4 && calls.includes('stroke'));
  assert.equal(A.draw(ctx, project, new Set(), {}).length, 0, 'nothing shown, nothing drawn');
  // outside the grid: an area with no units
  const far = await M.area({ lat0: 49.1, lon0: -110.1, R: 1000, wells: [] });
  assert.equal(far.units.length, 0);
  // the setting: a list in localStorage, an event for every window
  M.setChosen(new Set(['dv', 'pgf_55']));
  assert.deepEqual([...M.chosen()], ['dv', 'pgf_55']);
  assert.equal(events.at(-1).type, 'stratum:geolayers');
  assert.equal(JSON.parse(store.get('stratum.geoLayers')).length, 2);

  // ---------- logs.js: fluorescence ----------
  const lw = { ...win, fetch: async () => ({ ok: false, json: async () => null }), Option: class {} };
  lw.window = lw;
  lw.document = { documentElement: { dataset: { theme: 'light' } }, createElement: () => ({ append() {}, setAttribute() {} }), getElementById: () => ({}), head: { append() {} } };
  vm.createContext(lw);
  vm.runInContext(read('gamma-palettes.js'), lw);
  vm.runInContext(read('logs.js'), lw);
  const L = lw.StratumLogs;
  const well = { fluor: { iv: [[1000.4, 1003, 2], [1003, 1005, 0], [1010, 1012.5, 3]], n: 3, src: ['printout'] } };
  const t = L.track(well, 'fluor');
  assert.equal(t.md0, 1000); assert.equal(t.bin, 1);
  assert.equal(L.at(t, 1001.5), 2); assert.equal(L.at(t, 1004.2), 0); assert.equal(L.at(t, 1007), null); assert.equal(L.at(t, 1012.2), 3);
  assert.equal(L.track(well, 'fluor'), t, 'built once');
  assert.ok(L.available([well, {}]).some(x => x.k === 'fluor' && x.wells === 1));
  assert.equal(L.track({}, 'fluor'), null);
  const s = L.fluor(well);
  assert.equal(s.top, 3); assert.deepEqual(JSON.parse(JSON.stringify(s.runs)), [[1000.4, 1003, 2], [1010, 1012.5, 3]]);
  assert.equal(L.words('fluor', 3), 'Bright fluorescence');
  assert.equal(L.words('fluor', null), 'no sample described');
  assert.ok(/^#/.test(L.ink('fluor', 1)) && L.ink('fluor', 1) !== L.ink('fluor', 3));
  assert.deepEqual(JSON.parse(JSON.stringify(L.scale('fluor'))), { lo: 0, hi: 3, p50: 1.5 });
  assert.ok(L.keyHtml('fluor').includes('Bright'));
  assert.ok(/fluorescence/i.test(L.about('fluor')));
  console.log('PASS: AGS layers under an area (tiles, deltas, the kelly bushing, units, crossings, drawing, the setting) and fluorescence as a log type');
})().catch(e => { console.error(e); process.exit(1); });
