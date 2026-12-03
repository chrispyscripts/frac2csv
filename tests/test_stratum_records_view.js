// records.js: an approved frac record shown in place of a well file's stages. The pure
// conversion first (UWI keys, thinning, stage shape), then the fetch wrapper on a stand-in
// server. A made-up well and readings only.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict'), path = require('node:path');
const zlib = require('node:zlib'), crypto = require('node:crypto');
const SRC = fs.readFileSync(path.join(__dirname, '../web/public/records.js'), 'utf8');
const plain = o => JSON.parse(JSON.stringify(o));
const warned = [];

// a page: its own window, fetch answered by `serve`, the tab's sessionStorage shared when given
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
  return { win, calls, session, R: win.FVRecords };
}

(async () => {
  const { R } = page(async () => new Response('nothing', { status: 404 }));

  // ---------- UWI keys ----------
  const KEY = '100061203421W400';
  for (const u of ['100/06-12-034-21W4/00', '100/6-12-34-21W4/0', '100/06-12-034-21-W4/00', '100/06-12-034-21W4', ' 100061203421w400 ', KEY])
    assert.equal(R.uwiKey(u), KEY, u);
  for (const u of ['200/A-082-I/094-G-01/00', '200/a-82-i/94-g-1/0', '200A082I094G0100']) assert.equal(R.uwiKey(u), '200A082I094G0100', u);
  for (const u of ['', null, undefined, 'EXAMPLE HZ', '06-12-034-21W4', '300/06-12-034-21W4/00', '100/06-12-034-21W4/00/7'])
    assert.equal(R.uwiKey(u), '', String(u));

  // ---------- thinning: well_json.thin ----------
  const long = Array.from({ length: 725 }, (_, i) => (i >= 300 && i < 306 ? null : i % 7 === 0 ? null : i / 10));
  const t = R.thin(long);
  assert.equal(t.step, 3, 'ceil(725 / 360) samples a bin');
  assert.equal(t.values.length, 242);
  assert.equal(t.values[0], 0.15, 'nulls left out of the mean: (0.1 + 0.2) / 2');
  assert.equal(t.values[100], null, 'a gap stays a gap');
  assert.equal(t.values[241], 72.35, 'the last bin is short: (72.3 + 72.4) / 2');
  assert.deepEqual(plain(R.thin([1, null, 3])), { values: [1, null, 3], step: 1 }, 'short series kept as they are');
  assert.deepEqual(plain(R.thin([])), { values: [], step: 1 });

  // ---------- a record's stages as the file's ----------
  const press = Array.from({ length: 725 }, (_, i) => (i < 2 ? null : 30 + (i % 10) / 4));
  const chan = (name, values) => ({ name, raw: name, unit: '', decimals: 3, values });
  const record = {
    format: 'fracview-record', version: 1, id: 'a'.repeat(64), kind: 'frac',
    uwi: { key: KEY, display: '100/06-12-034-21W4/00', as_read: '100/06-12-034-21W4/00', how: 'read' },
    well: { name: 'EXAMPLE HZ 6-12-34-21', province: 'AB' }, depth: { units: 'm', ref: 'MD', datum: 'KB' },
    source: { file: 'example-completion-report.pdf', provider: 'Canyon', type: 'frac-report-pdf' },
    tool: { app: 'Frac2CSV', version: '2.6.5', reader: 'canyon' }, approval: null,
    checks: [{ severity: 'warn', kind: 'gap.missing', stage: '1', text: 'Slurry Rate has no reading for 42 s mid-stage' },
             { severity: 'info', kind: 'note', text: 'not about one stage' }],
    data: { tables: [], stages: [
      { label: '1', number: 1, seq: 1, start: '2019-06-14T09:12:05-06:00', duration_s: 725, step_s: 1, interval: { top_m: 2861.4, base_m: 2862.1 }, page: 41,
        channels: [chan('Tr Press', press), chan('Slurry Rate', press.map(v => (v == null ? null : v / 10))), chan('WH Prop Conc', press.map(() => null)), chan('Gorv Press', press)] },
      { label: '2 Surface', number: 2, seq: 2, start: '2019-06-14T11:40:00', step_s: 2, interval: null, page: 43, channels: [chan('Tr Press', [40, 41, 42])] },
      { label: '2 BH', number: 2, seq: 3, start: null, step_s: 2, interval: { top_m: null, base_m: null }, page: 44, channels: [chan('BH Prop Conc', [0, 120.12345, 250])] },
      { label: '3', number: 3, seq: 4, start: '2000-01-01T00:00:00', step_s: 1, interval: null, page: 45, channels: [chan('BH Pressure', [55, 56])] },
      { label: '5', number: 5, seq: 5, step_s: 1, channels: [chan('Tr Press', [null, null])] },          // nothing to draw: left out
    ] },
  };
  const file = {
    v: 1, well: { wa: '90001', name: 'EXAMPLE HZ 6-12-34-21', uwi: '100/06-12-034-21W4/00', prov: 'AB' }, file: 'older-report.pdf',
    units: { press: 'MPa' },
    stages: [
      { n: 1, label: '1', top_m: 2861, base_m: 2862, placed: false, date: '2019-06-14', start: '09:12:00', clock_chart: false, minutes: 10, step_s: 2,
        page: null, source: 'Lab CSV export', series: { press: [1, 2] }, peaks: { press: 2 }, notes: [] },
      { n: 3, label: '3', top_m: 2900, base_m: 2901, placed: false, date: '2019-06-15', start: '', source: 'BCER hydraulic fracture',
        series: {}, peaks: {}, notes: [], isip_mpa: 18.2, proppant_t: 41.5 },
      { n: 4, label: '4', top_m: 2950, base_m: 2951, placed: false, date: '2019-06-15', source: 'BCER hydraulic fracture', series: {}, peaks: {}, notes: [], isip_mpa: 17.9 },
      { n: 6, label: '6', top_m: 3000, base_m: 3001, placed: false, source: 'Lab CSV export', series: { press: [5, 6] }, peaks: {}, notes: [] },
    ],
    logs: [], notes: ['an older note'],
  };
  const entry = { id: record.id, kind: 'frac', slot: 'frac', parts: 1, bytes: 0, sha256: '', approved_at: '2026-12-02T22:40:00.000Z',
    by: 'f'.repeat(64), by_name: 'Alex', via: 'app', device: 'Alex’s laptop', note: '',
    source: { file: 'example-completion-report.pdf', provider: 'Canyon', type: 'frac-report-pdf' }, tool: record.tool, summary: { stages: 5, channels: [] } };

  const before = JSON.stringify(file);
  const out = R.applyFrac(file, record, entry);
  assert.equal(JSON.stringify(file), before, 'the file given is never changed');
  assert.deepEqual(plain(out.stages.map(s => [s.n, s.label, s.source])), [[1, '1', 'Approved record'], [2, '2', 'Approved record'], [3, '3', 'Approved record'],
    [4, '4', 'BCER hydraulic fracture']], 'the record’s stages, and the filed stage it has no chart for; the old curves of stage 6 are gone');
  const [s1, s2, s3] = out.stages;
  // stage 1: curves thinned as the build does, its interval and clock from the record
  assert.deepEqual(Object.keys(s1.series), ['press', 'rate'], 'WH Prop Conc had no readings; Gorv Press is not drawn');
  assert.deepEqual(plain(s1.series.press), plain(R.thin(press).values));
  assert.equal(s1.series.press.length, 242);
  assert.deepEqual(plain(s1.peaks), { press: 32.25, rate: 3.225 });
  assert.deepEqual([s1.top_m, s1.base_m, s1.placed, s1.date, s1.start, s1.page, s1.clock_chart], [2861.4, 2862.1, false, '2019-06-14', '09:12:05', 41, false]);
  assert.deepEqual([s1.minutes, s1.step_s], [12.1, 3], '725 one-second samples: 12.1 minutes, 3 s a point');
  assert.deepEqual(plain(s1.notes), ['Slurry Rate has no reading for 42 s mid-stage'], 'the tool’s note about this stage travels with it');
  // stage 2: charted twice, one stage; its clock as the chart printed it (no UTC offset); no depth in the record and none in the file
  assert.deepEqual(plain(s2.series), { press: [40, 41, 42], bh_conc: [0, 120.123, 250] });
  assert.deepEqual([s2.placed, s2.top_m, s2.step_s, s2.minutes, s2.date, s2.start], [true, null, 2, 0.1, '2019-06-14', '11:40:00']);
  assert.deepEqual(plain(s2.pages), [43, 44]);
  // stage 3: the record printed no depth or real date: the file's own, and its filed facts, stay
  assert.deepEqual([s3.top_m, s3.base_m, s3.placed, s3.date, s3.start, s3.isip_mpa, s3.proppant_t], [2900, 2901, false, '2019-06-15', '', 18.2, 41.5]);
  assert.deepEqual(plain(s3.series), { bh_press: [55, 56] });
  assert.match(s3.notes[0], /matched by stage number/);
  // the file says what was approved
  assert.deepEqual(plain(out.well.approved), { frac: entry });
  assert.equal(out.file, 'example-completion-report.pdf');
  assert.deepEqual(plain(out.units), { press: 'MPa', rate: 'm3/min', wh_conc: 'kg/m3', bh_conc: 'kg/m3', bh_press: 'MPa' });
  const day = new Date(entry.approved_at).toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' });
  assert.deepEqual(plain(out.notes), ['an older note', `Stages approved by Alex on ${day} from example-completion-report.pdf`]);
  assert.equal(out.well.name, 'EXAMPLE HZ 6-12-34-21');
  assert.equal(R.applyFrac(file, { ...record, data: { stages: [record.data.stages[4]] } }, entry), null, 'nothing to draw: the file stays');
  assert.equal(R.applyFrac({ well: { uwi: KEY } }, record, entry).stages.length, 3, 'a file with no stages yet');

  // as Frac2CSV sends it today: the chart's clock with no UTC offset, and no interval, so every
  // stage keeps the well file's own depth by stage number
  const today = { ...record, data: { tables: [], stages: [1, 3, 4].map(n => ({ label: String(n), number: n, seq: n, start: `2019-06-1${n}T08:0${n}:00`,
    duration_s: 3, step_s: 1, interval: null, page: n, channels: [chan('Tr Press', [10, 20, 30])] })) } };
  const t2 = R.applyFrac(file, today, entry).stages;
  assert.deepEqual(plain(t2.map(s => [s.n, s.top_m, s.base_m, s.placed, s.date, s.start])),
    [[1, 2861, 2862, false, '2019-06-11', '08:01:00'], [3, 2900, 2901, false, '2019-06-13', '08:03:00'], [4, 2950, 2951, false, '2019-06-14', '08:04:00']]);
  assert.equal(t2[2].isip_mpa, 17.9, 'the filed facts of stage 4 stay with it');
  console.log('PASS: records.js: UWI keys in every usual form, thinning as well_json.py, a record’s stages in the well file’s shape');

  // ---------- the fetch wrapper ----------
  const gz = zlib.gzipSync(Buffer.from(JSON.stringify(record)));
  const good = { ...entry, parts: 2, bytes: gz.length, sha256: crypto.createHash('sha256').update(gz).digest('hex') };
  const KEY_BAD = '100061203421W402', KEY_DOWN = '200A082I094G0100';
  const wellsOnDisk = {
    'data/wells/90001.json': file,
    'data/sk/wells/SK90X002.json': { ...file, well: { ...file.well, uwi: '100/06-12-034-21W4/02' } },   // its sidetrack: a part that does not match
    'data/wells/90003.json': { ...file, well: { ...file.well, uwi: '' } },                            // no UWI
    'data/wells/90004.json': { ...file, well: { ...file.well, uwi: '200/A-082-I/094-G-01/00' } },     // the well's own record cannot be reached
    'data/wells/index.json': { wells: [] },
  };
  const parts = [gz.subarray(0, 100), gz.subarray(100)];
  const serve = async u => {
    const q = new URL(u, 'https://fv.test/');
    if (q.pathname === '/api/records') {
      const a = q.searchParams.get('a'), key = q.searchParams.get('uwi');
      if (a === 'index') return Response.json({ wells: { [KEY]: { slots: { frac: { id: good.id } } }, [KEY_BAD]: { slots: { frac: { id: good.id } } },
        [KEY_DOWN]: { slots: { frac: { id: good.id } } }, '100061203421W403': { slots: { 'log:native': { id: 'b'.repeat(64) } } } }, updated: '' });
      if (a === 'well' && key === KEY) return Response.json({ current: { frac: good } });
      if (a === 'well' && key === KEY_BAD) return Response.json({ current: { frac: { ...good, sha256: '0'.repeat(64) } } });
      if (a === 'well') return Response.json({ error: 'down' }, { status: 500 });
      if (a === 'part') return new Response(parts[+q.searchParams.get('n')], { headers: { 'Content-Type': 'application/octet-stream' } });
    }
    const f = wellsOnDisk[q.pathname.slice(1)];
    return f ? Response.json(f, { headers: { 'Content-Length': '123' } }) : new Response('Not found.', { status: 404 });
  };
  const tab = new Map();
  const p1 = page(serve, tab);
  const got = await (await p1.win.fetch('data/wells/90001.json')).json();
  assert.equal(got.stages[0].source, 'Approved record', 'the approved stages, through fetch');
  assert.deepEqual(got.stages, plain(out.stages));
  assert.deepEqual(got.well.approved.frac, plain(good));
  assert.deepEqual(p1.calls.filter(c => c.startsWith('/api/')).map(c => c.replace(/&id=\w+/, '')),
    ['/api/records?a=index', '/api/records?a=well&uwi=' + KEY, `/api/records?a=part&uwi=${KEY}&n=0`, `/api/records?a=part&uwi=${KEY}&n=1`]);
  const again = await (await p1.win.fetch(new Request('https://fv.test/data/wells/90001.json'))).json();
  assert.equal(again.stages[0].source, 'Approved record', 'a Request works too');
  assert.equal(p1.calls.filter(c => c.startsWith('/api/')).length, 4, 'the index, the well and the record fetched once a page');
  // left as they came: no UWI, a well with no approved frac record, the wells list, a file not found
  for (const [u, why] of [['data/wells/90003.json', 'no UWI'], ['data/wells/index.json', 'not a well file'], ['data/sk/wells/SK90X002.json', 'parts that do not add up'],
    ['data/wells/90004.json', 'the record out of reach']]) {
    const r = await p1.win.fetch(u);
    assert.equal(r.status, 200, why);
    assert.deepEqual(await r.json(), plain(wellsOnDisk[u]), why);
  }
  assert.equal((await p1.win.fetch('data/wells/99999.json')).status, 404, 'not found stays not found');
  assert.ok(!p1.calls.some(c => c.includes('a=well&uwi=100061203421W403')), 'a well with only a log approved is not asked about');
  // another page in the same tab: the list of approved wells is kept for two minutes
  const p2 = page(serve, tab);
  assert.equal((await (await p2.win.fetch('data/wells/90001.json')).json()).stages[0].source, 'Approved record');
  assert.ok(!p2.calls.includes('/api/records?a=index'), 'the list came from the tab, not the server');
  // nothing approved anywhere: the files are not even read
  const p3 = page(async u => (u.startsWith('/api/') ? Response.json({ wells: {}, updated: null }) : serve(u)));
  assert.deepEqual(await (await p3.win.fetch('data/wells/90001.json')).json(), plain(file));
  // the server out of reach: the page still gets its file
  const p4 = page(async u => { if (u.startsWith('/api/')) throw new TypeError('offline'); return serve(u); });
  assert.deepEqual(await (await p4.win.fetch('data/wells/90001.json')).json(), plain(file));
  assert.ok(warned.some(w => /do not match/.test(w)) && warned.some(w => /500/.test(w)), 'what went wrong is told to the console');
  console.log('PASS: records.js: fetch() gives the approved stages for an approved well, once a page, and the file as it came whenever anything is missing or wrong');
})().catch(e => { console.error(e); process.exitCode = 1; });
