// Approved records and linked apps (web/lib/records.js), on an in-memory store standing in
// for the private Blob store. Made-up wells, people and readings only.
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { gzipSync } from 'node:zlib';
import { handle, timing, PART_MAX, HISTORY_MAX } from '../web/lib/records.js';
import { sign, COOKIE } from '../web/lib/session.js';

timing.failDelay = 0;
const SECRET = 'test-secret-' + 'r'.repeat(24);
const files = new Map();      // path -> {bytes, etag}
let n = 0, conflictsLeft = 0;
const conflict = () => Object.assign(Error('conflict'), { conflict: true });
const store = {
  async read(path) { const f = files.get(path); return f ? { data: JSON.parse(f.bytes.toString('utf8')), etag: f.etag } : null; },
  async write(path, data, opts) { return this.writeBytes(path, Buffer.from(JSON.stringify(data)), opts); },
  async readBytes(path) { const f = files.get(path); return f ? { bytes: Buffer.from(f.bytes), etag: f.etag } : null; },
  async writeBytes(path, bytes, { create = false, ifMatch } = {}) {
    const cur = files.get(path);
    if ((create && cur) || (ifMatch && (!cur || cur.etag !== ifMatch))) throw conflict();
    if (conflictsLeft > 0 && path.endsWith('index.json')) { conflictsLeft--; throw conflict(); }
    files.set(path, { bytes: Buffer.from(bytes), etag: 'e' + (++n) });
  },
  async list(prefix) { return [...files.keys()].filter(p => p.startsWith(prefix)).map(p => ({ pathname: p, size: files.get(p).bytes.length })); },
  async remove(path) { for (const p of [].concat(path)) files.delete(p); },
};
const sha = b => createHash('sha256').update(b).digest('hex');
const uid = email => sha(email);
const LONG_AGO = '2026-01-05T16:00:00.000Z';
const account = (email, name, extra = {}) => files.set(`users/${uid(email)}.json`,
  { bytes: Buffer.from(JSON.stringify({ email, name, role: 'user', created: LONG_AGO, ...extra })), etag: 'u' + (++n) });
account('alex@example.com', 'Alex');
account('dave@example.com', 'Dave');
account('pat@example.com', 'Pat', { role: 'admin' });
const cookieFor = async email => { const t = Math.floor(Date.now() / 1000); return `${COOKIE}=${await sign({ sub: uid(email), email, iat: t, exp: t + 3600 }, SECRET)}`; };
const alex = await cookieFor('alex@example.com'), dave = await cookieFor('dave@example.com'), pat = await cookieFor('pat@example.com');

// one request: who (a cookie, {token}, or nothing), the action, a JSON body or raw bytes
async function call(who, a, { q = '', body, bytes, method, origin } = {}) {
  const headers = {};
  if (typeof who === 'string') headers.cookie = who;
  else if (who && who.token) headers.authorization = 'Bearer ' + who.token;
  if (origin) headers.origin = origin;
  const m = method || (body !== undefined || bytes !== undefined ? 'POST' : 'GET');
  const r = await handle(new Request(`https://fv.test/api/records?a=${a}${q}`, { method: m, headers,
    body: bytes !== undefined ? bytes : body !== undefined ? JSON.stringify(body) : undefined }), store, SECRET);
  const type = r.headers.get('content-type') || '';
  return { status: r.status, headers: r.headers, body: type.includes('json') ? await r.json() : Buffer.from(await r.arrayBuffer()) };
}
const ok = (res, what) => { assert.equal(res.status, 200, `${what}: ${res.status} ${JSON.stringify(res.body)}`); return res.body; };

// ---------- linking an app ----------
assert.equal((await call(null, 'link-code', { body: {} })).status, 401, 'signed out: no code');
assert.equal((await call(alex, 'link-code', { body: {}, origin: 'https://evil.example' })).status, 403, 'another site cannot make one');
assert.equal((await call(alex, 'nope')).status, 400, 'an unknown action');
assert.equal((await call(alex, 'link-code')).status, 405, 'a code is made by POST');
const made = ok(await call(alex, 'link-code', { body: {}, origin: 'https://fv.test' }), 'link-code');
assert.match(made.code, /^[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}$/, 'eight Crockford letters, shown in two fours');
const left = Date.parse(made.expires) - Date.now();
assert.ok(left > 9.9 * 60e3 && left <= 10 * 60e3, 'good for ten minutes');
assert.equal((await call(null, 'link', { body: { code: 'ZZZZ-ZZZZ', device: 'x' } })).status, 400, 'a code never made');
assert.equal((await call(null, 'link', { body: { code: 'hello', device: 'x' } })).status, 400, 'not a code at all');
// typed loosely: lower case, no dash, O for 0
const typed = made.code.replace('-', ' ').toLowerCase().replace(/0/g, 'o');
const linked = ok(await call(null, 'link', { body: { code: typed, device: 'Alex’s laptop' } }), 'link');
assert.match(linked.token, /^[A-Za-z0-9_-]{43}$/, '32 random bytes, base64url');
assert.match(linked.link.id, /^[0-9a-f]{16}$/);
assert.equal(linked.link.device, 'Alex’s laptop');
assert.deepEqual(linked.account, { name: 'Alex' });
const app = { token: linked.token };
assert.ok(files.has(`applinks/tokens/${sha(linked.token)}.json`), 'filed under the token’s SHA-256');
assert.ok(![...files.values()].some(f => f.bytes.toString('latin1').includes(linked.token)), 'the token itself is kept nowhere');
assert.equal((await call(null, 'link', { body: { code: made.code, device: 'again' } })).status, 410, 'one use');
// an expired code
const old = ok(await call(alex, 'link-code', { body: {} }), 'second code');
const oldPath = `applinks/codes/${old.code.replace('-', '')}.json`;
await store.write(oldPath, { ...(await store.read(oldPath)).data, expires: new Date(Date.now() - 1000).toISOString() });
assert.equal((await call(null, 'link', { body: { code: old.code, device: 'late' } })).status, 410, 'expired');

// what the app and the person see
const me = ok(await call(app, 'me'), 'me');
assert.deepEqual(me, { account: { name: 'Alex' }, link: linked.link });
assert.equal((await call(alex, 'me')).status, 403, 'me is for a linked app');
assert.equal((await call(app, 'link-code', { body: {} })).status, 403, 'an app cannot make codes');
assert.equal((await call(app, 'links')).status, 403, 'nor list the links');
let links = ok(await call(alex, 'links'), 'links').links;
assert.equal(links.length, 1);
assert.deepEqual(Object.keys(links[0]).sort(), ['created', 'device', 'id', 'last_used']);
assert.ok(links[0].last_used, 'when the app was last seen');
assert.deepEqual(ok(await call(dave, 'links'), 'dave links').links, [], 'Dave sees only his own');

// a long device name is cut to 80 characters
const c2 = ok(await call(alex, 'link-code', { body: {} }), 'code 3');
const l2 = ok(await call(null, 'link', { body: { code: c2.code, device: 'W'.repeat(200) + '\n' } }), 'link 2');
assert.equal(l2.link.device.length, 80);
// unlinked from Settings: the token stops working, and its file goes
links = ok(await call(alex, 'unlink', { body: { id: l2.link.id } }), 'unlink').links;
assert.deepEqual(links.map(l => l.id), [linked.link.id]);
assert.equal((await call({ token: l2.token }, 'me')).status, 401, 'a revoked token is refused');
assert.ok(!files.has(`applinks/tokens/${sha(l2.token)}.json`), 'and removed');
assert.equal((await call({ token: 'x'.repeat(43) }, 'me')).status, 401, 'a made-up token');
assert.equal((await call({ token: 'short' }, 'index')).status, 401);
// an app unlinks itself
const c3 = ok(await call(alex, 'link-code', { body: {} }), 'code 4');
const l3 = ok(await call(null, 'link', { body: { code: c3.code, device: 'spare' } }), 'link 3');
assert.deepEqual(ok(await call({ token: l3.token }, 'unlink', { body: {} }), 'self unlink'), { ok: true });
assert.equal((await call({ token: l3.token }, 'me')).status, 401);
assert.deepEqual(ok(await call(alex, 'links'), 'links').links.map(l => l.id), [linked.link.id]);

// a removed or disabled account's apps stop working; a code it made is refused
const dc = ok(await call(dave, 'link-code', { body: {} }), 'dave code');
const daveApp = { token: ok(await call(null, 'link', { body: { code: dc.code, device: 'Dave’s PC' } }), 'dave link').token };
ok(await call(daveApp, 'me'), 'dave me');
const daveFile = files.get(`users/${uid('dave@example.com')}.json`);
files.delete(`users/${uid('dave@example.com')}.json`);
assert.equal((await call(daveApp, 'me')).status, 401, 'removed: refused');
account('dave@example.com', 'Dave', { created: new Date(Date.now() + 1000).toISOString() });
assert.equal((await call(daveApp, 'me')).status, 401, 'made again later: the old app is not his');
files.set(`users/${uid('dave@example.com')}.json`, daveFile);
account('dave@example.com', 'Dave', { disabled: true });
assert.equal((await call(daveApp, 'me')).status, 401, 'disabled: refused');
files.set(`users/${uid('dave@example.com')}.json`, daveFile);
const dc2 = ok(await call(dave, 'link-code', { body: {} }), 'dave code 2');
files.delete(`users/${uid('dave@example.com')}.json`);
assert.equal((await call(null, 'link', { body: { code: dc2.code, device: 'x' } })).status, 403, 'a code from a removed account');
files.set(`users/${uid('dave@example.com')}.json`, daveFile);
console.log('PASS: linking an app: codes (format, ten minutes, one use, loose typing), tokens (hashed, revoked, self-unlinked), removed and disabled accounts');

// ---------- records ----------
const stable = v => Array.isArray(v) ? v.map(stable) : v && typeof v === 'object'
  ? Object.fromEntries(Object.keys(v).sort().map(k => [k, stable(v[k])])) : v;
const idOf = r => { const { id, approval, ...rest } = r; return sha(JSON.stringify(stable(rest))); };
const KEY = '100061203421W400';
const stage = (label, k) => ({ label, number: +label, seq: +label, start: `2019-06-14T0${label}:12:05-06:00`, duration_s: 4, step_s: 1,
  interval: { top_m: 2861.4 + k, base_m: 2862.1 + k }, page: 40 + k, template: 'canyon',
  channels: [{ name: 'Tr Press', raw: 'Mainline Pressure', unit: 'MPa', decimals: 3, values: [0.412, 0.415, null, 0.418 + k] },
             { name: 'Slurry Rate', raw: 'Slurry Rate', unit: 'm3/min', decimals: 3, values: [0, 0, 0, k] }], quality: [] });
function record(over = {}, data) {
  const r = { format: 'fracview-record', version: 1, kind: 'frac',
    uwi: { key: KEY, display: '100/06-12-034-21W4/00', as_read: '100/06-12-034-21W4/0', how: 'read' },
    well: { name: 'EXAMPLE HZ 6-12-34-21', province: 'AB', wa: null, licence: null, surface_location: '14-01-034-21W4', lat: null, lon: null },
    depth: { units: 'm', ref: 'MD', datum: 'KB' },
    source: { file: 'example-completion-report.pdf', sha256: 'ab'.repeat(32), bytes: 18734, type: 'frac-report-pdf', pages: [12, 96], provider: 'Canyon' },
    tool: { app: 'Frac2CSV', version: '2.6.5', reader: 'canyon' }, approval: null, checks: [],
    data: data || { stages: [stage('1', 0), stage('2', 1)], tables: [] }, ...over };
  if (!('id' in over)) r.id = idOf(r);
  return r;
}
// a record sent as the app sends it: gzip, in parts, then approve
const upId = () => randomBytes(16).toString('hex');
async function send(who, r, { size = 200, tamper, raw, note = '', parts: skip } = {}) {
  const gz = raw || gzipSync(Buffer.from(JSON.stringify(r)));
  const upload = upId(), pieces = [];
  for (let i = 0; i < gz.length; i += size) pieces.push(gz.subarray(i, i + size));
  for (const [i, p] of pieces.entries()) if (i !== skip) ok(await call(who, 'part', { q: `&upload=${upload}&n=${i}`, bytes: p }), 'part ' + i);
  return call(who, 'approve', { body: { upload, parts: pieces.length, sha256: tamper ? sha('other') : sha(gz), note } });
}

// parts: named, numbered and sized
assert.equal((await call(app, 'part', { q: '&upload=xyz&n=0', bytes: Buffer.from('a') })).status, 400, 'an upload is 32 hex');
assert.equal((await call(app, 'part', { q: `&upload=${upId()}&n=200`, bytes: Buffer.from('a') })).status, 400, 'parts 0 to 199');
assert.equal((await call(app, 'part', { q: `&upload=${upId()}&n=0`, bytes: Buffer.alloc(PART_MAX + 1) })).status, 413, 'too big a part');
const edge = upId();
assert.deepEqual(ok(await call(app, 'part', { q: `&upload=${edge}&n=0`, bytes: Buffer.alloc(PART_MAX) }), 'a full part'), { ok: true, n: 0, bytes: PART_MAX });
assert.equal((await call(alex, 'part', { q: `&upload=${edge}&n=1`, bytes: Buffer.from('a'), origin: 'https://evil.example' })).status, 403, 'not from another site');

// approved
const r1 = record();
const a1 = ok(await send(app, r1, { note: 'first look' }), 'approve');
assert.equal(a1.same, false);
assert.equal(a1.replaced, null);
const e1 = a1.entry, gz1 = gzipSync(Buffer.from(JSON.stringify(r1)));
assert.deepEqual(Object.keys(e1).sort(), ['approved_at', 'by', 'by_name', 'bytes', 'device', 'id', 'kind', 'note', 'parts', 'sha256', 'slot', 'source', 'summary', 'tool', 'via']);
assert.equal(e1.id, r1.id);
assert.equal(e1.slot, 'frac');
assert.equal(e1.parts, Math.ceil(gz1.length / 200));
assert.ok(e1.parts > 1, 'sent in several parts');
assert.equal(e1.by, uid('alex@example.com'), 'an account id, not an email');
assert.deepEqual([e1.by_name, e1.via, e1.device, e1.note], ['Alex', 'app', 'Alex’s laptop', 'first look']);
assert.deepEqual(e1.source, { file: 'example-completion-report.pdf', provider: 'Canyon', type: 'frac-report-pdf' });
assert.deepEqual(e1.tool, { app: 'Frac2CSV', version: '2.6.5', reader: 'canyon' });
assert.deepEqual(e1.summary, { stages: 2, channels: ['Tr Press', 'Slurry Rate'] });
assert.ok(![...files.keys()].some(p => p.startsWith(`uploads/${uid('alex@example.com')}/`) && !p.includes(edge)), 'the upload is cleared once approved');
// its parts, read back as filed
const back = [];
for (let i = 0; i < e1.parts; i++) {
  const p = await call(dave, 'part', { q: `&uwi=${KEY}&id=${r1.id}&n=${i}` });
  assert.equal(p.status, 200);
  assert.equal(p.headers.get('content-type'), 'application/octet-stream');
  assert.equal(p.headers.get('cache-control'), 'private, max-age=31536000, immutable');
  back.push(p.body);
}
assert.equal(sha(Buffer.concat(back)), e1.sha256, 'every signed-in account can read it, byte for byte');
assert.equal((await call(dave, 'part', { q: `&uwi=${KEY}&id=${r1.id}&n=${e1.parts}` })).status, 404);
assert.equal((await call(null, 'part', { q: `&uwi=${KEY}&id=${r1.id}&n=0` })).status, 401, 'but not someone signed out');
// the index and the well
let idx = ok(await call(dave, 'index'), 'index');
assert.ok(idx.updated);
assert.deepEqual(idx.wells, { [KEY]: { display: '100/06-12-034-21W4/00', name: 'EXAMPLE HZ 6-12-34-21', province: 'AB', wa: null,
  slots: { frac: { id: r1.id, approved_at: e1.approved_at, by_name: 'Alex' } } } });
let well = ok(await call(app, 'well', { q: '&uwi=' + KEY }), 'well');
assert.deepEqual(well.uwi, { key: KEY, display: '100/06-12-034-21W4/00' });
assert.equal(well.well.surface_location, '14-01-034-21W4');
assert.deepEqual(well.current, { frac: e1 });
assert.deepEqual(well.history, [e1]);
assert.equal((await call(app, 'well', { q: '&uwi=100071203421W400' })).status, 404, 'a well with nothing approved');
assert.equal((await call(app, 'well', { q: '&uwi=nope' })).status, 400);

// the same record again: nothing changes
const indexEtag = files.get('records/index.json').etag, wellEtag = files.get(`records/${KEY}/index.json`).etag;
const again = ok(await send(app, r1), 'same again');
assert.equal(again.same, true);
assert.deepEqual(again.entry, e1);
assert.equal(files.get('records/index.json').etag, indexEtag, 'the index untouched');
assert.equal(files.get(`records/${KEY}/index.json`).etag, wellEtag);

// refused: parts that do not add up, a part missing, bad shapes, not gzip, too large unpacked
assert.equal((await send(app, record({ note: 'x' }), { tamper: true })).status, 400, 'SHA-256 mismatch');
assert.match((await send(app, record({ note: 'y' }), { parts: 1 })).body.error, /Part 1 has not arrived/);
const shapes = [
  [{ format: 'other' }, /not a FracView record/], [{ version: 2 }, /version 1/], [{ kind: 'gamma' }, /frac, log, survey or geology/],
  [{ uwi: { key: '100/06-12-034-21W4/00' } }, /UWI key/], [{ uwi: null }, /UWI key/], [{ id: 'abc' }, /SHA-256/], [{ data: [] }, /no data/],
  [{ kind: 'log' }, /native or printout/],
];
for (const [over, why] of shapes) {
  const res = await send(app, record(over));
  assert.equal(res.status, 400, JSON.stringify(over));
  assert.match(res.body.error, why);
}
assert.match((await send(app, null, { raw: Buffer.from('plain text, not gzip') })).body.error, /unpacked/);
assert.match((await send(app, null, { raw: gzipSync(Buffer.from('{"format":')) })).body.error, /not readable JSON/);
const huge = gzipSync(Buffer.alloc(200_000_001, 32));
const tooBig = await send(app, null, { raw: huge, size: PART_MAX });
assert.equal(tooBig.status, 413, 'over 200 MB unpacked');
assert.deepEqual(ok(await call(dave, 'index'), 'index').wells[KEY].slots.frac.id, r1.id, 'nothing refused reached the map');
console.log('PASS: parts and approve: filed in parts, read back byte for byte, indexed; the same record again changes nothing; bad sums, shapes and sizes refused');

// a newer reading replaces the current one; the older stays in the history
const r2 = record({}, { stages: [stage('1', 0), stage('2', 1), stage('3', 2)], tables: [] });
conflictsLeft = 2;       // the indexes busy for a moment: retried
const a2 = ok(await send(alex, r2), 'replace');
assert.deepEqual(a2.replaced, e1);
const e2 = a2.entry;
assert.deepEqual([e2.via, e2.device, e2.summary.stages], ['web', null, 3], 'approved in FracView itself');
well = ok(await call(app, 'well', { q: '&uwi=' + KEY }), 'well');
assert.deepEqual(well.current, { frac: e2 });
assert.deepEqual(well.history.map(e => e.id), [r2.id, r1.id], 'newest first');
// logs: one read from its file and one off its printout both stand
const log = from => record({ kind: 'log' }, { from, log_type: 'horizontal', header: {},
  curves: [{ mnemonic: 'GR', name: 'Gamma Ray', unit: 'API', top_m: 905, step_m: 0.1, decimals: 2, values: [88.2, 90.0, null, 70] }] });
const ln = ok(await send(app, log('native')), 'log native').entry, lp = ok(await send(dave, log('printout')), 'log printout').entry;
assert.deepEqual([ln.slot, lp.slot], ['log:native', 'log:printout']);
assert.deepEqual(ln.summary, { curves: 1, top_m: 905, base_m: 905.3 });
const sv = record({ kind: 'survey' }, { north: 'true', stations: { md: [0, 512, 540], inc: [0, 1.2, 4.8], azi: [0, 175, 179] } });
assert.deepEqual(ok(await send(app, sv), 'survey').entry.summary, { stations: 3 });
const geo = (i = 0) => record({ kind: 'geology' }, { samples: [{ top_m: 812.5 + i, base_m: 835, text: 'SANDSTONE' }], tops: [{ name: 'Example Fm', md_m: 812.4 }] });
assert.deepEqual(ok(await send(app, geo()), 'geology').entry.summary, { samples: 1, tops: 1 });
idx = ok(await call(app, 'index'), 'index');
assert.deepEqual(Object.keys(idx.wells[KEY].slots).sort(), ['frac', 'geology', 'log:native', 'log:printout', 'survey']);

// off the map: only the approver or an admin
const off = { uwi: KEY, slot: 'frac', id: r2.id };
assert.equal((await call(dave, 'unapprove', { body: off })).status, 403, 'Dave did not approve it');
assert.equal((await call(alex, 'unapprove', { body: { ...off, id: r1.id } })).status, 409, 'not the current one');
assert.equal((await call(alex, 'unapprove', { body: { ...off, slot: 'gamma' } })).status, 400);
assert.equal((await call(alex, 'unapprove', { body: off, origin: 'https://evil.example' })).status, 403, 'not from another site');
let un = ok(await call(alex, 'unapprove', { body: off }), 'unapprove');
assert.equal(un.current.frac, undefined);
assert.deepEqual(un.history.filter(e => e.slot === 'frac').map(e => e.id), [r2.id, r1.id], 'kept in the history');
assert.equal(ok(await call(app, 'index'), 'index').wells[KEY].slots.frac, undefined);
assert.equal((await call(alex, 'unapprove', { body: off })).status, 404, 'nothing there now');
// Dave's printout log: Pat is an admin
un = ok(await call(pat, 'unapprove', { body: { uwi: KEY, slot: 'log:printout', id: lp.id } }), 'admin unapprove');
assert.equal(un.current['log:printout'], undefined);
// and back: anyone signed in can restore
let rs = ok(await call(dave, 'restore', { body: { uwi: KEY, id: r1.id } }), 'restore');
assert.deepEqual(rs.current.frac, e1, 'the older reading is current again');
assert.equal(ok(await call(app, 'index'), 'index').wells[KEY].slots.frac.id, r1.id);
assert.equal((await call(dave, 'restore', { body: { uwi: KEY, id: 'f'.repeat(64) } })).status, 404);
rs = ok(await call(app, 'restore', { body: { uwi: KEY, id: r1.id } }), 'restore again');
assert.deepEqual(rs.current.frac, e1, 'already current: unchanged');
// the last slot taken off: the well leaves the index, its history stays
for (const [slot, e] of Object.entries(rs.current)) ok(await call(pat, 'unapprove', { body: { uwi: KEY, slot, id: e.id } }), 'clear ' + slot);
assert.equal(ok(await call(app, 'index'), 'index').wells[KEY], undefined);
assert.ok(ok(await call(app, 'well', { q: '&uwi=' + KEY }), 'well').history.length >= 5);
console.log('PASS: replace, history, both kinds of log, unapprove (approver or admin only), restore, and the index following along');

// the history keeps the newest 50, the current ones always among them
const KEY2 = '200A082I094G0100';
const other = i => record({ kind: 'geology', uwi: { key: KEY2, display: '200/A-082-I/094-G-01/00' } }, { samples: [{ top_m: i, base_m: i + 1, text: 'SHALE' }], tops: [] });
const keep = ok(await send(app, record({ uwi: { key: KEY2, display: '200/A-082-I/094-G-01/00' } })), 'frac on the second well').entry;
for (let i = 0; i < HISTORY_MAX + 2; i++) ok(await send(app, other(i)), 'geology ' + i);
well = ok(await call(app, 'well', { q: '&uwi=' + KEY2 }), 'well 2');
assert.equal(well.history.length, HISTORY_MAX);
assert.ok(well.history.some(e => e.id === keep.id), 'the current frac record stays in the history');
assert.equal(well.history[0].id, other(HISTORY_MAX + 1).id);
assert.equal(ok(await call(app, 'index'), 'index').wells[KEY2].display, '200/A-082-I/094-G-01/00');
console.log('PASS: the history keeps the newest 50 entries, the current ones always among them');
