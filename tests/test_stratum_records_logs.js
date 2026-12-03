// records.js: an approved log record shown in place of a well's log in its pad file, binned
// as build_sk.py bins a WellSight log, and its descriptions and tops among the well file's
// comments. A made-up well, log and Saskatchewan index only.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict'), path = require('node:path');
const zlib = require('node:zlib'), crypto = require('node:crypto');
const PUB = path.join(__dirname, '../web/public');
const SRC = fs.readFileSync(path.join(PUB, 'records.js'), 'utf8');
const VOCAB = JSON.parse(fs.readFileSync(path.join(PUB, 'log-vocab.json'), 'utf8'));
const plain = o => JSON.parse(JSON.stringify(o));
const warned = [];

function page(serve, session = new Map()) {
  const calls = [];
  const win = {
    fetch: async (u, init) => { const url = typeof u === 'string' ? u : u.url; calls.push(url); return serve(url, init); },
    sessionStorage: { getItem: k => (session.has(k) ? session.get(k) : null), setItem: (k, v) => session.set(k, String(v)) },
    Response, Headers, DecompressionStream, crypto: globalThis.crypto, setTimeout, clearTimeout,
    console: { warn: (...a) => warned.push(a.join(' ')), log: console.log, error: console.error },
  };
  win.window = win;
  vm.createContext(win);
  vm.runInContext(SRC, win);
  return { win, calls, R: win.FVRecords };
}

// the Saskatchewan set's index: the curve types and rocks FracView knows
const SK = { v: 1, set: 'sk', bin_m: 2, types: { 'c:rop': { t: 'Drill time (rate of penetration)', u: 'min/m', wells: 3 },
  'c:total_gas': { t: 'Total gas', u: 'units', wells: 2 } }, rocks: [['shale', 'Shale'], ['sandstone', 'Sandstone'], ['siltstone', 'Siltstone']], pads: [] };
const curve = (mnemonic, name, unit, top_m, step_m, values) => ({ mnemonic, name, unit, top_m, step_m, decimals: 4, values,
  display: { min: null, max: null, log: false, stepped: false } });
const KEY = '100061203421W400';
const logRecord = (over = {}, data = {}) => ({
  format: 'fracview-record', version: 1, id: 'c'.repeat(64), kind: 'log',
  uwi: { key: KEY, display: '100/06-12-034-21W4/00', as_read: '100/06-12-034-21W4/0', how: 'read' },
  well: { name: 'EXAMPLE HZ 6-12-34-21', province: 'SK' }, depth: { units: 'm', ref: 'MD', datum: 'KB' },
  source: { file: 'example-lateral.hlg', provider: 'WellSight', type: 'wellsight' }, tool: { app: 'Frac2CSV', version: '2.6.5', reader: 'wellsight' },
  approval: null, checks: [],
  data: {
    from: 'native', log_type: 'horizontal', header: { Operator: 'Example Oil Ltd.' },
    curves: [
      curve('GR', 'Gamma Ray', 'API', 900, 0.5, [80, 82, null, 86, 90, 92, 94, 96, 100, null, 104, 106]),
      curve('GR2', 'MWD Gamma', 'API', 900, 2, [70, 75]),                  // fewer readings: the first gamma stands
      curve('ROP', 'ROP', 'm/h', 900, 1, [30, 60, 20, 15, 10, 12]),         // to min/m, as the kind is kept
      curve('TG', 'Total Gas', 'units', 902, 1, [10, 30, 50]),
      curve('C1', 'Methane C1', 'units', 900, 1, [5, 6]),                  // a kind FracView has no scale for: left out
      curve('ODD', 'Weird Curve', '', 900, 1, [1, 2]),                     // not a kind at all: left out
      curve('TVD', 'TVD', 'm', 900, 1, [880, 881]),                        // a depth, not a reading
      curve('POR', 'Porosity from the Porosity column’s cells', '%', 900, 0.5, [null, 6, 9, 3]),
      curve('GS_1_16MM', 'Grain size 1/16 mm cell', '', 900, 0.5, [1, 0, 1]),
    ],
    slide: { column: 'Slide / Rotate', top_m: 900.5, base_m: 903.5, step_m: 0.5, start_m: 900, values: [null, 1, 1, 0, 0, 1, 1, 1, null], intervals: [{ top_m: 900.5, base_m: 901.5 }] },
    lithology: [
      { top_m: 900, base_m: 903, rocks: [{ rock: 'sandstone', name: 'Sandstone', pct: null }] },
      { top_m: 903, base_m: 906, rocks: [{ rock: 'shale', name: 'Shale', pct: 30 }, { rock: 'siltstone', name: 'Siltstone', pct: 70 }] },
      { top_m: 906, base_m: 908, rocks: [{ rock: 'blank', name: 'No sample', pct: null }] },
      { top_m: 908, base_m: 910, rocks: [{ rock: 'raw:ODDROCK', name: 'Odd rock', pct: null }] },   // not in FracView's rock list
    ],
    symbols: [
      { top_m: 900.5, base_m: 900.5, symbol: 'Pyrite', term: 'pyrite', category: 'accessory' },
      { top_m: 901, base_m: 901, symbol: 'Moderately sorted', term: 'moderate', category: 'accessory' },   // sorting, not a show
      { top_m: 902, base_m: 902, symbol: 'Oil stain', term: 'stain', category: 'accessory' },
      { top_m: 904, base_m: 904, symbol: 'Strong', term: 'strong', category: 'accessory' },
      { top_m: 905, base_m: 905, symbol: 'Questionable', term: 'questionable', category: 'accessory' },     // porosity or show: left out
      { top_m: 907, base_m: 909, symbol: 'Weak', term: 'weak', category: 'show', group: 'show' },
    ],
    descriptions: [{ top_m: 900, base_m: 904, text: 'SS (70%): lt gy, f gr' }, { top_m: 904, base_m: 906, text: '   ' }],
    tops: [{ name: 'Example Fm', md_m: 903.2, tvd_m: 880.1, ss_m: null }, { name: 'No depth', md_m: null, tvd_m: 870, ss_m: null }],
    ...data,
  },
  ...over,
});

(async () => {
  const { R } = page(async () => new Response('nothing', { status: 404 }));
  const L = R.vocab(VOCAB);

  // ---------- curves named as build_sk.py names them ----------
  assert.deepEqual(plain(R.curveKind(L, 'Gamma Ray', 'GR')), ['gamma', 'Gamma ray', 'API']);
  assert.deepEqual(plain(R.curveKind(L, 'Pason Gamma (API)', 'PGR')).slice(0, 1), ['gamma'], 'a company and a unit in the name');
  assert.equal(R.curveKind(L, 'Rate of Penetration (m/h)', 'X')[0], 'c:rop');
  assert.equal(R.curveKind(L, 'Total Gas 2', 'TG2')[0], 'c:total_gas', 'a trailing number');
  assert.equal(R.curveKind(L, 'Deep Ind. (RILD)', 'RD')[0], 'c:deep_resistivity');
  assert.equal(R.curveKind(L, 'Weird Curve', 'ODD')[0], 'x:weird_curve', 'not a kind: its own name');
  assert.equal(R.curveKind(L, 'New Track', ''), null, 'a track placeholder');
  assert.equal(L.convert(30, 'm/h', 'min/m'), 2);
  assert.equal(L.convert(2.4, 'g/cc', 'kg/m3'), 2400);
  assert.equal(L.unit('AAPI/0.1m'), 'API');

  // ---------- a log record as a pad file's logs ----------
  const rec = logRecord();
  const logs = R.logsFromRecord(rec, { vocab: VOCAB, sk: SK });
  assert.deepEqual(plain([logs.bin, logs.md0, logs.n]), [2, 900, 5], '2 m bins from 0 m: 900 to 910 m');
  assert.deepEqual(Object.keys(logs.types).sort(), ['c:rop', 'c:total_gas', 'gamma', 'por', 'rock', 'show'],
    'methane (no scale here), the odd curve, the depth, the grain size cells and SLIDE are not types');
  assert.deepEqual(plain(logs.types.gamma), [82.67, 93, 103.3, null, null], 'the mean of each bin, to 4 figures; the fuller gamma');
  assert.deepEqual(plain(logs.types['c:rop']), [1.5, 3.5, 5.5, null, null], 'ROP in m/h turned to min/m first');
  assert.deepEqual(plain(logs.types['c:total_gas']), [null, 20, 50, null, null]);
  assert.deepEqual(plain(logs.types.por), [9, null, null, null, null], 'porosity: the most in the bin');
  assert.deepEqual(plain(logs.types.rock), [1, 2, 2, null, null], 'the rock at each bin’s middle, by FracView’s rock list; blank and unknown rocks left out');
  assert.deepEqual(plain(logs.types.show), [null, 2, 4, 2, 2], 'stain 2 and strong 4 reach the next sample (1 m on); the weak interval covers 907–909 m');
  assert.deepEqual(plain(logs.src), [{ log: 'horizontal', from: 900, to: 910, lith: null }]);
  assert.deepEqual(plain(logs.slide), { column: 'Slide / Rotate', md0: 900, n: 2, v: [0.67, 0.75], intervals: [{ top_m: 900.5, base_m: 901.5 }] },
    'SLIDE kept beside the types: the share of each bin sliding');
  // what FracView knows decides what is shown
  const bare = R.logsFromRecord(rec, { vocab: VOCAB, sk: null });
  assert.deepEqual(Object.keys(bare.types).sort(), ['gamma', 'por', 'show'], 'no Saskatchewan index here: no rock list or curve scales, so no rock or curves');
  assert.equal(R.logsFromRecord(logRecord({ depth: { units: 'm', ref: 'TVD', datum: 'KB' } }), { vocab: VOCAB, sk: SK }), null, 'a log along TVD cannot go along MD');
  assert.equal(R.logsFromRecord(rec, { sk: SK }), null, 'no vocabulary, nothing');
  assert.equal(R.logsFromRecord(logRecord({}, { curves: [], lithology: [], symbols: [] }), { vocab: VOCAB, sk: SK }), null, 'nothing to show');
  assert.equal(R.logsFromRecord(logRecord({}, { from: 'printout', log_type: null }), { vocab: VOCAB, sk: SK }).src[0].log, 'printout');
  // three shows or more: their own spacing
  const three = R.logsFromRecord(logRecord({}, { curves: [], lithology: [], symbols: [900, 904, 908].map(d => ({ top_m: d, base_m: d, symbol: 'Weak', term: 'weak', category: 'accessory' })) }), { vocab: VOCAB, sk: SK });
  assert.deepEqual(plain([three.md0, three.types.show]), [900, [2, 2, 2, 2, 2, 2]], 'four metres apart: each reaches 4 m down, two bins');

  // ---------- into a pad file's well ----------
  const padWell = { well: { wa: 'SKX0001', name: 'EXAMPLE HZ 6-12-34-21', uwi: '100/06-12-034-21W4/00', prov: 'SK', logs: 1 },
    trajectory: { md: [0, 1000] }, stages: [], depth_intervals: [], logs: { bin: 2, md0: 880, n: 2, types: { gamma: [50, 60] }, src: [{ log: 'strip', from: 880, to: 884, lith: null }] } };
  const before = JSON.stringify(padWell);
  const entry = { id: rec.id, kind: 'log', slot: 'log:native', parts: 1, sha256: '', approved_at: '2026-12-02T22:40:00.000Z', by_name: 'Alex', source: { file: 'example-lateral.hlg' } };
  const w = R.applyLog(padWell, rec, entry, { vocab: VOCAB, sk: SK });
  assert.equal(JSON.stringify(padWell), before, 'the well given is never changed');
  assert.deepEqual(plain(w.logs), plain(logs), 'its own log replaced');
  assert.deepEqual(plain(w.well.approved), { 'log:native': entry });
  assert.deepEqual(plain(w.trajectory), padWell.trajectory);
  assert.equal(R.applyLog(padWell, logRecord({ depth: { ref: 'TVD' } }), entry, { vocab: VOCAB, sk: SK }), null);

  // ---------- comments on the well file ----------
  assert.deepEqual(plain(R.commentsFromRecord(rec)), [
    { top: 900, base: 904, text: 'SS (70%): lt gy, f gr', kind: 'description', rocks: {}, at: 'range', from: 'approved log', file: 'example-lateral.hlg' },
    { top: 903.2, base: 903.2, text: 'Example Fm: 903.2 m MD, 880.1 m TVD', kind: 'note', rocks: {}, at: 'range', from: 'approved log', file: 'example-lateral.hlg' }]);
  const file = { well: { wa: 'SKX0001', uwi: '100/06-12-034-21W4/00', comments: 2 }, stages: [], comments: [
    { top: 905, base: 905, text: 'Lost circulation', kind: 'note', rocks: {}, at: 'range', from: 'printout', file: 'example.pdf' },
    { top: 900, base: 904, text: 'SS (70%): lt gy, f gr', kind: 'description', rocks: { sandstone: 70 }, at: 'range', from: 'printout', file: 'example.pdf' }] };
  const fc = R.applyLogComments(file, rec, entry);
  assert.deepEqual(plain(fc.comments.map(c => [c.top, c.text, c.from])), [[900, 'SS (70%): lt gy, f gr', 'printout'], [903.2, 'Example Fm: 903.2 m MD, 880.1 m TVD', 'approved log'],
    [905, 'Lost circulation', 'printout']], 'the file’s own kept; the same description not twice; by depth');
  assert.equal(fc.well.comments, 3);
  assert.deepEqual(plain(fc.well.approved), { 'log:native': entry });
  assert.equal(file.comments.length, 2, 'the file given is never changed');
  assert.deepEqual(plain(R.commentsFromRecord(logRecord({ depth: { ref: 'TVD' } })).map(c => c.kind)), ['note'], 'a TVD log’s descriptions are not by MD; its tops say their MD');
  console.log('PASS: records.js logs: curves named and converted as build_sk.py does, binned every 2 m (mean, porosity most, rock at the middle, strongest show), unknown types left out, SLIDE kept aside; descriptions and tops as comments');

  // ---------- through fetch: pad files and well files ----------
  const pack = r => { const gz = zlib.gzipSync(Buffer.from(JSON.stringify(r))); return { gz, sha: crypto.createHash('sha256').update(gz).digest('hex') }; };
  const native = pack(rec), printout = pack(logRecord({ id: 'd'.repeat(64) }, { from: 'printout', log_type: null }));
  const KEY_BC = '200A082I094G0100', KEY_BAD = '100061203421W402';
  const bcRec = logRecord({ id: 'e'.repeat(64), uwi: { key: KEY_BC, display: '200/A-082-I/094-G-01/00' } }, { from: 'printout', log_type: null });
  const bc = pack(bcRec);
  const ent = (slot, id, p) => ({ id, kind: 'log', slot, parts: 1, bytes: p.gz.length, sha256: p.sha, approved_at: '2026-12-02T22:40:00.000Z', by_name: 'Alex', source: { file: 'example-lateral.hlg' } });
  const skPad = { id: 'sk-x0001', name: '14-01-034-21W4', set: 'sk', wells: [padWell,
    { ...padWell, well: { ...padWell.well, wa: 'SKX0002', uwi: '100/06-12-034-21W4/02' } },          // its sidetrack: a record that does not add up
    { ...padWell, well: { ...padWell.well, wa: 'SKX0003', uwi: '' } }] };
  const regionPad = { id: 'example-01', name: 'Example pad', wells: [{ well: { wa: '90001', uwi: KEY_BC, prov: 'BC' }, trajectory: {}, stages: [], depth_intervals: [] }] };
  const disk = { 'data/sk/pads/sk-x0001.json': skPad, 'data/region/pads/example-01.json': regionPad, 'data/sk/wells/SKX0001.json': file, 'data/sk/index.json': SK };
  let vocabServed = true;
  const serve = async u => {
    const q = new URL(u, 'https://fv.test/');
    if (q.pathname === '/api/records') {
      const a = q.searchParams.get('a'), key = q.searchParams.get('uwi');
      if (a === 'index') return Response.json({ wells: { [KEY]: { slots: { 'log:native': { id: rec.id }, 'log:printout': { id: 'd'.repeat(64) } } },
        [KEY_BC]: { slots: { 'log:printout': { id: bcRec.id } } }, [KEY_BAD]: { slots: { 'log:native': { id: rec.id } } } } });
      if (a === 'well' && key === KEY) return Response.json({ current: { 'log:native': ent('log:native', rec.id, native), 'log:printout': ent('log:printout', 'd'.repeat(64), printout) } });
      if (a === 'well' && key === KEY_BC) return Response.json({ current: { 'log:printout': ent('log:printout', bcRec.id, bc) } });
      if (a === 'well' && key === KEY_BAD) return Response.json({ current: { 'log:native': { ...ent('log:native', rec.id, native), sha256: '0'.repeat(64) } } });
      if (a === 'part') return new Response({ [rec.id]: native.gz, ['d'.repeat(64)]: printout.gz, [bcRec.id]: bc.gz }[q.searchParams.get('id')]);
    }
    if (q.pathname === '/log-vocab.json') return vocabServed ? Response.json(VOCAB) : new Response('Not found.', { status: 404 });
    const f = disk[q.pathname.slice(1)];
    return f ? Response.json(f) : new Response('Not found.', { status: 404 });
  };
  const p1 = page(serve);
  const pad = await (await p1.win.fetch('data/sk/pads/sk-x0001.json')).json();
  assert.deepEqual(pad.wells[0].logs, plain(logs), 'the approved log, read from its own file, over the printout');
  assert.equal(pad.wells[0].well.approved['log:native'].id, rec.id);
  assert.deepEqual(pad.wells[1], plain(skPad.wells[1]), 'a record that does not add up: that well as it came');
  assert.deepEqual(pad.wells[2], plain(skPad.wells[2]), 'no UWI: as it came');
  assert.deepEqual([pad.id, pad.name], ['sk-x0001', '14-01-034-21W4']);
  const rp = await (await p1.win.fetch('data/region/pads/example-01.json')).json();
  assert.deepEqual(Object.keys(rp.wells[0].logs.types).sort(), ['c:rop', 'c:total_gas', 'gamma', 'por', 'rock', 'show'], 'a BC pad’s well gets its log too');
  assert.equal(rp.wells[0].logs.src[0].log, 'printout');
  assert.equal(rp.wells[0].well.logs, 1, 'and counts as a well with a log');
  const wf = await (await p1.win.fetch('data/sk/wells/SKX0001.json')).json();
  assert.equal(wf.comments.length, 3, 'the well file gets the log’s comments');
  assert.deepEqual(Object.keys(wf.well.approved), ['log:native']);
  assert.equal(p1.calls.filter(c => c === 'log-vocab.json').length, 1, 'the vocabulary fetched once a page');
  assert.equal(p1.calls.filter(c => c === 'data/sk/index.json').length, 1);
  assert.ok(warned.some(w => /do not match/.test(w)), 'what went wrong is told to the console');
  // no vocabulary to be had: the pad as it came
  vocabServed = false;
  const p2 = page(serve);
  assert.deepEqual(await (await p2.win.fetch('data/sk/pads/sk-x0001.json')).json(), plain(skPad));
  console.log('PASS: records.js logs: fetch() puts approved logs into SK and BC pad files and their comments into the well file, the file’s own log otherwise');
})().catch(e => { console.error(e); process.exitCode = 1; });
