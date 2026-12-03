// FracView: approved records, and the apps linked to an account, at /api/records?a=<action>
// (api/records.js). The contract with Frac2CSV is "Approve: the contract between Frac2CSV and
// FracView (v1)"; a record is the "FracView record format" (one kind of well data for one well).
//
//   Linking an app (Settings › Linked apps in FracView; Settings › FracView in Frac2CSV)
//     POST link-code   (signed in)            {code: 'XXXX-XXXX', expires}  8 letters, 10 minutes, one use
//     POST link        (the code)             {code, device} -> {token, link:{id, device, created}, account:{name}}
//     GET  me          (a linked app)         {account:{name}, link:{id, device, created}}
//     GET  links       (signed in)            {links:[{id, device, created, last_used}]}
//     POST unlink      (signed in) {id}       -> {links};  (a linked app) {} -> {ok:true}, the app unlinks itself
//   Records (signed in, or a linked app)
//     POST part        ?upload=<32 hex>&n=<0..199>, the body raw bytes (4,000,000 at most)
//     POST approve     {upload, parts, sha256, note}   the parts joined, checked, unpacked and filed
//     GET  index                               every well with an approved record, and what is current
//     GET  well        ?uwi=<key>              one well: what is current in each slot, and the history
//     GET  part        ?uwi=<key>&id=<id>&n=<i>        one part of an approved record, as filed
//     POST unapprove   {uwi, slot, id}         taken off the map (kept in the history); the approver or an admin
//     POST restore     {uwi, id}               a record from the history put back as current
//
// A record is gzip(JSON of the record), sent in parts of up to 4,000,000 bytes (Vercel takes
// 4.5 MB in one request). In the private Blob store beside the accounts:
//
//   uploads/<account>/<upload>/<n>        parts on their way in, removed once approved
//   records/<key>/<id>/<n>                an approved record's parts, never changed
//   records/<key>/index.json              {uwi, well, current:{<slot>: entry}, history:[entry]}
//   records/index.json                    {wells:{<key>:{display, name, province, wa, slots}}, updated}
//   applinks/codes/<code>.json            {uid, expires, used}
//   applinks/tokens/<sha256 of token>.json {uid, id, device, created}
//   applinks/accounts/<account>.json      {links:[{id, device, created, last_used}]}
//
// <key> is the well's 16-character UWI key; a slot is the record's kind, except a log's, which
// is log:native or log:printout, so a log read from its file and one read off its printout can
// both stand. The token is shown to the app once; only its SHA-256 is kept. A token stops
// working when its link is removed, or its account is removed or disabled. Every index is
// changed only if no one else wrote it meanwhile (retried), as in lib/account-docs.js.
import { createHash, randomBytes, randomInt } from 'node:crypto';
import { gunzip as gunzipCb } from 'node:zlib';
import { promisify } from 'node:util';
import { verify, readCookie } from './session.js';

const gunzip = promisify(gunzipCb);

export const PART_MAX = 4_000_000;          // bytes in one part
export const PARTS_MAX = 200;               // parts in one record
export const UNPACKED_MAX = 200_000_000;    // bytes of a record once unpacked
export const HISTORY_MAX = 50;              // entries kept per well, the current ones among them
export const CODE_MINUTES = 10;
export const LINKS_MAX = 20;                // linked apps per account
export const KINDS = ['frac', 'log', 'survey', 'geology'];
export const SLOTS = ['frac', 'log:native', 'log:printout', 'survey', 'geology'];
// how long a refused code or token waits before it is answered (tests set it to 0)
export const timing = { failDelay: 300 };

const CODE_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ';   // Crockford: no I, L, O, U
const KEY = /^[12][0-9A-Z]{15}$/, HEX64 = /^[0-9a-f]{64}$/, HEX32 = /^[0-9a-f]{32}$/, LINK_ID = /^[0-9a-f]{16}$/;
const NOT_LINKED = 'This app is no longer linked to FracView. Link it again from FracView’s Settings.';

// ---------- small things ----------
const json = (status, body, headers = {}) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers } });
const fail = (status, error) => json(status, { error });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const now = () => new Date().toISOString();
const sha256 = b => createHash('sha256').update(b).digest('hex');
const str = (v, n) => (typeof v === 'string' ? v.slice(0, n) : null);
const num = v => (typeof v === 'number' && isFinite(v) ? v : null);
// codes read the way people type them: case, spaces and dashes ignored, O→0, I/L→1
const normCode = c => String(c || '').toUpperCase().replace(/O/g, '0').replace(/[IL]/g, '1').replace(/[^0-9A-Z]/g, '').slice(0, 40);
const showCode = c => c.slice(0, 4) + '-' + c.slice(4);
const newCode = () => Array.from({ length: 8 }, () => CODE_ALPHABET[randomInt(CODE_ALPHABET.length)]).join('');
// a key as given in a query: case and separators ignored
const normKey = k => String(k || '').toUpperCase().replace(/[^0-9A-Z]/g, '');

const userPath = uid => `users/${uid}.json`;
const codePath = code => `applinks/codes/${code}.json`;
const tokenPath = hash => `applinks/tokens/${hash}.json`;
const linksPath = uid => `applinks/accounts/${uid}.json`;
const uploadDir = (uid, upload) => `uploads/${uid}/${upload}/`;
const partPath = (key, id, n) => `records/${key}/${id}/${n}`;
const wellPath = key => `records/${key}/index.json`;
const INDEX = 'records/index.json';

// a few at a time, in order
async function each(items, fn, width = 8) {
  const out = new Array(items.length);
  for (let i = 0; i < items.length; i += width) {
    const got = await Promise.all(items.slice(i, i + width).map((x, j) => fn(x, i + j)));
    got.forEach((g, j) => { out[i + j] = g; });
  }
  return out;
}

// a JSON file changed by `fn` and written back only if no one else wrote it meanwhile.
// `fn` returns the new contents, or null to leave the file as it is.
async function change(store, path, empty, fn) {
  for (let i = 0; i < 8; i++) {
    const cur = await store.read(path);
    const next = fn(cur ? cur.data : empty());
    if (next == null) return cur ? cur.data : null;
    try { await store.write(path, next, cur ? { ifMatch: cur.etag } : { create: true }); return next; }
    catch (e) { if (!e.conflict) throw e; await sleep(10 + Math.random() * 40 * i); }
  }
  throw Error('This is being changed elsewhere; try again.');
}

// ---------- who is asking ----------
// A linked app (Authorization: Bearer <token>) or the sign-in cookie, never both: a request
// that carries a token is judged by the token alone.
// -> {uid, user, via: 'app'|'web', link} or {error: Response}
async function whoIs(request, store, secret, { touch = true } = {}) {
  const auth = request.headers.get('authorization') || '';
  if (/^bearer\s/i.test(auth)) {
    const m = /^bearer\s+([A-Za-z0-9_-]{43})\s*$/i.exec(auth);
    const tok = m ? await store.read(tokenPath(sha256(m[1]))) : null;
    const t = tok && tok.data;
    const acct = t && /^[0-9a-f]{64}$/.test(String(t.uid)) ? await store.read(userPath(t.uid)) : null;
    if (!acct || acct.data.disabled) { await sleep(timing.failDelay); return { error: fail(401, NOT_LINKED) }; }
    const doc = await store.read(linksPath(t.uid));
    const link = doc && (doc.data.links || []).find(l => l.id === t.id);
    // an account removed and made again later does not get its old apps back
    const remade = link && acct.data.created && Date.parse(acct.data.created) > Date.parse(link.created);
    if (!link || remade) {
      // unlinked from FracView's Settings: the token goes too
      await store.remove(tokenPath(sha256(m[1]))).catch(() => {});
      return { error: fail(401, NOT_LINKED) };
    }
    // when the app was last seen, to the nearest ten minutes
    if (touch && !(link.last_used && Date.now() - Date.parse(link.last_used) < 600e3)) {
      await change(store, linksPath(t.uid), () => ({ links: [] }), d => {
        const l = (d.links || []).find(x => x.id === t.id);
        return l ? { ...d, links: d.links.map(x => (x.id === t.id ? { ...x, last_used: now() } : x)) } : null;
      }).catch(() => {});
    }
    return { uid: t.uid, user: acct.data, via: 'app', link: { id: link.id, device: link.device, created: link.created }, token: m[1] };
  }
  const s = await verify(readCookie(request.headers.get('cookie')), secret);
  const uid = s && typeof s.sub === 'string' && /^[0-9a-f]{64}$/.test(s.sub) ? s.sub : null;
  const acct = uid ? await store.read(userPath(uid)) : null;
  if (!acct || acct.data.disabled) return { error: fail(401, 'Sign in first.') };
  return { uid, user: acct.data, via: 'web', link: null };
}

// ---------- linking an app ----------
async function linkCode(store, who) {
  const expires = new Date(Date.now() + CODE_MINUTES * 60e3).toISOString();
  for (let i = 0; i < 5; i++) {
    const code = newCode();
    try { await store.write(codePath(code), { uid: who.uid, expires }, { create: true }); return json(200, { code: showCode(code), expires }); }
    catch (e) { if (!e.conflict) throw e; }
  }
  throw Error('No code could be made; try again.');
}

const cleanDevice = d => String(d == null ? '' : d).replace(/[\x00-\x1f\x7f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 80) || 'Frac2CSV';

async function link(store, b) {
  const code = normCode(b.code);
  const bad = async () => { await sleep(timing.failDelay); return fail(400, 'That code isn’t right. Check it, or make a new one in FracView’s Settings.'); };
  if (!/^[0-9A-HJKMNP-TV-Z]{8}$/.test(code)) return bad();
  const cur = await store.read(codePath(code));
  if (!cur || typeof cur.data.uid !== 'string') return bad();
  if (cur.data.used) return fail(410, 'That code has been used already. Make a new one in FracView’s Settings.');
  if (!(Date.parse(cur.data.expires) > Date.now())) return fail(410, 'That code has expired. Make a new one in FracView’s Settings.');
  const uid = cur.data.uid;
  const acct = await store.read(userPath(uid));
  if (!acct || acct.data.disabled) return fail(403, 'The FracView account that made that code is no longer open.');
  const have = (await store.read(linksPath(uid)))?.data.links || [];
  if (have.length >= LINKS_MAX) return fail(409, `That account has ${LINKS_MAX} linked apps already. Unlink one in FracView’s Settings first.`);
  // the code is spent first, and only if no one spent it meanwhile, so two apps cannot share it
  try { await store.write(codePath(code), { ...cur.data, used: now() }, { ifMatch: cur.etag }); }
  catch (e) { if (e.conflict) return fail(410, 'That code was used just now. Make a new one in FracView’s Settings.'); throw e; }
  const token = randomBytes(32).toString('base64url');
  const l = { id: randomBytes(8).toString('hex'), device: cleanDevice(b.device), created: now() };
  await store.write(tokenPath(sha256(token)), { uid, ...l }, { create: true });
  await change(store, linksPath(uid), () => ({ links: [] }), d => ({ ...d, links: [...(d.links || []), { ...l, last_used: null }] }));
  return json(200, { token, link: l, account: { name: acct.data.name || '' } });
}

const publicLinks = d => ((d && d.links) || []).map(({ id, device, created, last_used }) => ({ id, device, created, last_used: last_used || null }));

async function unlink(store, who, b) {
  if (who.via === 'app') {
    await change(store, linksPath(who.uid), () => ({ links: [] }), d => ({ ...d, links: (d.links || []).filter(l => l.id !== who.link.id) }));
    await store.remove(tokenPath(sha256(who.token))).catch(() => {});
    return json(200, { ok: true });
  }
  const id = String(b.id || '');
  if (!LINK_ID.test(id)) return fail(400, 'No such linked app.');
  // the token itself is refused from now on, because its link is gone (whoIs), and removed then
  const d = await change(store, linksPath(who.uid), () => ({ links: [] }), cur =>
    (cur.links || []).some(l => l.id === id) ? { ...cur, links: cur.links.filter(l => l.id !== id) } : null);
  return json(200, { links: publicLinks(d) });
}

// ---------- records ----------
const slotOf = r => (r.kind === 'log' ? 'log:' + r.data.from : r.kind);

// the shape the contract asks for; what each kind holds inside `data` is the reader's business
export function recordProblem(r) {
  if (!r || typeof r !== 'object' || Array.isArray(r) || r.format !== 'fracview-record') return 'That is not a FracView record.';
  if (r.version !== 1) return 'FracView reads version 1 records only.';
  if (!KINDS.includes(r.kind)) return 'A record’s kind is frac, log, survey or geology.';
  if (!r.uwi || typeof r.uwi !== 'object' || typeof r.uwi.key !== 'string' || !KEY.test(r.uwi.key)) return 'The record’s UWI key is not 16 characters in FracView’s form.';
  if (typeof r.id !== 'string' || !HEX64.test(r.id)) return 'The record’s id is not a SHA-256.';
  if (!r.data || typeof r.data !== 'object' || Array.isArray(r.data)) return 'The record holds no data.';
  if (r.kind === 'log' && !['native', 'printout'].includes(r.data.from)) return 'A log record says whether it was read from the log file or off a printout (native or printout).';
  return null;
}

const len = a => (Array.isArray(a) ? a.length : 0);
const r3 = v => Math.round(v * 1000) / 1000;
// a line or two about what a record holds, for lists
export function summaryOf(r) {
  const d = r.data;
  if (r.kind === 'frac') {
    const names = [];
    for (const s of Array.isArray(d.stages) ? d.stages : []) for (const c of (s && Array.isArray(s.channels) ? s.channels : []))
      if (c && typeof c.name === 'string' && !names.includes(c.name)) names.push(c.name);
    return { stages: len(d.stages), channels: names };
  }
  if (r.kind === 'log') {
    let top = null, base = null;
    for (const c of Array.isArray(d.curves) ? d.curves : []) {
      const t = num(c && c.top_m), st = num(c && c.step_m);
      if (t == null) continue;
      const b = t + Math.max(0, len(c.values) - 1) * (st || 0);
      top = top == null ? t : Math.min(top, t); base = base == null ? b : Math.max(base, b);
    }
    return { curves: len(d.curves), top_m: top == null ? null : r3(top), base_m: base == null ? null : r3(base) };
  }
  if (r.kind === 'survey') {
    const s = d.stations;
    return { stations: Array.isArray(s) ? s.length : s && typeof s === 'object' ? len(s.md) : 0 };
  }
  return { samples: len(d.samples), tops: len(d.tops) };
}

const pick = (o, keys, n = 200) => Object.fromEntries(keys.map(k => [k, str(o && o[k], n)]));
const WELL_TEXT = ['name', 'province', 'wa', 'licence', 'surface_location'];
// what the record says about the well, over what was known (a blank never wipes a value)
function wellFacts(had, r) {
  const out = { ...(had || {}) }, w = r.well && typeof r.well === 'object' ? r.well : {};
  for (const k of WELL_TEXT) { const v = str(w[k], 120); if (v && v.trim()) out[k] = v.trim(); else if (!(k in out)) out[k] = null; }
  for (const k of ['lat', 'lon']) { const v = num(w[k]); if (v != null) out[k] = v; else if (!(k in out)) out[k] = null; }
  return out;
}

// the history: newest first, one entry per record, HISTORY_MAX in all, the current ones always kept
function trimmed(history, current) {
  const cur = new Set(Object.values(current).map(e => e.id));
  let room = HISTORY_MAX - history.filter(e => cur.has(e.id)).length;
  return history.filter(e => cur.has(e.id) || room-- > 0);
}

// records/index.json follows the well's own index. The well's is read after the global one in
// each try, so whoever writes the global one last writes what the well holds now.
async function writeIndex(store, key) {
  for (let i = 0; i < 8; i++) {
    const g = await store.read(INDEX);
    const w = (await store.read(wellPath(key)))?.data;
    const wells = { ...((g && g.data.wells) || {}) };
    const slots = {};
    for (const [s, e] of Object.entries((w && w.current) || {})) slots[s] = { id: e.id, approved_at: e.approved_at, by_name: e.by_name };
    if (Object.keys(slots).length) {
      wells[key] = { display: w.uwi.display || key, name: w.well.name || null, province: w.well.province || null, wa: w.well.wa || null, slots };
    } else delete wells[key];
    try { await store.write(INDEX, { wells, updated: now() }, g ? { ifMatch: g.etag } : { create: true }); return; }
    catch (e) { if (!e.conflict) throw e; await sleep(10 + Math.random() * 40 * i); }
  }
  throw Error('The list of approved wells is being changed elsewhere; try again.');
}

async function readJsonBody(request) {
  const text = await request.text();
  if (text.length > 100_000) return { error: fail(413, 'That is too much at once.') };
  try { const b = JSON.parse(text || '{}'); return { b: b && typeof b === 'object' && !Array.isArray(b) ? b : {} }; }
  catch (e) { return { error: fail(400, 'That request was not readable.') }; }
}

async function putPart(request, store, who, url) {
  const upload = String(url.searchParams.get('upload') || '').toLowerCase(), nq = String(url.searchParams.get('n') ?? '');
  if (!HEX32.test(upload)) return fail(400, 'An upload is named by 32 hex characters.');
  if (!/^\d{1,3}$/.test(nq) || +nq >= PARTS_MAX) return fail(400, `A part is numbered 0 to ${PARTS_MAX - 1}.`);
  const said = Number(request.headers.get('content-length'));
  if (said > PART_MAX) return fail(413, `A part is ${PART_MAX.toLocaleString('en')} bytes at most.`);
  const bytes = Buffer.from(await request.arrayBuffer());
  if (bytes.length > PART_MAX) return fail(413, `A part is ${PART_MAX.toLocaleString('en')} bytes at most.`);
  if (!bytes.length) return fail(400, 'That part was empty.');
  await store.writeBytes(uploadDir(who.uid, upload) + Number(nq), bytes);
  return json(200, { ok: true, n: Number(nq), bytes: bytes.length });
}

async function getPart(store, url) {
  const key = normKey(url.searchParams.get('uwi')), id = String(url.searchParams.get('id') || ''), nq = String(url.searchParams.get('n') ?? '');
  if (!KEY.test(key) || !HEX64.test(id) || !/^\d{1,3}$/.test(nq) || +nq >= PARTS_MAX) return fail(400, 'Name the well (uwi), the record (id) and the part (n).');
  const got = await store.readBytes(partPath(key, id, Number(nq)));
  if (!got) return fail(404, 'There is no such part.');
  return new Response(got.bytes, { status: 200, headers: { 'Content-Type': 'application/octet-stream', 'Content-Length': String(got.bytes.length),
    'Cache-Control': 'private, max-age=31536000, immutable' } });
}

async function approve(store, who, b) {
  const upload = String(b.upload || '').toLowerCase(), parts = b.parts, want = String(b.sha256 || '').toLowerCase();
  if (!HEX32.test(upload)) return fail(400, 'An upload is named by 32 hex characters.');
  if (!Number.isInteger(parts) || parts < 1 || parts > PARTS_MAX) return fail(400, `A record comes in 1 to ${PARTS_MAX} parts.`);
  if (!HEX64.test(want)) return fail(400, 'Send the SHA-256 of the parts joined.');
  const note = typeof b.note === 'string' ? b.note.trim().slice(0, 500) : '';

  // the parts, all there, and not too large together
  const dir = uploadDir(who.uid, upload);
  const sizes = new Map((await store.list(dir)).map(f => [f.pathname.slice(dir.length), f.size]));
  for (let n = 0; n < parts; n++) if (!sizes.has(String(n))) return fail(400, `Part ${n} has not arrived. Send it again.`);
  let total = 0;
  for (let n = 0; n < parts; n++) total += sizes.get(String(n)) || 0;
  if (total > UNPACKED_MAX) return fail(413, 'That record is larger than FracView keeps (200 MB unpacked).');
  const got = await each(Array.from({ length: parts }, (_, n) => n), n => store.readBytes(dir + n));
  if (got.some(g => !g)) return fail(400, 'A part has gone missing. Send the record again.');
  const blobs = got.map(g => g.bytes), joined = Buffer.concat(blobs);
  if (sha256(joined) !== want) return fail(400, 'The parts do not add up to that SHA-256. Send the record again.');

  // unpacked, read and checked
  let text;
  try { text = (await gunzip(joined, { maxOutputLength: UNPACKED_MAX })).toString('utf8'); }
  catch (e) {
    if (e && (e.code === 'ERR_BUFFER_TOO_LARGE' || e instanceof RangeError)) return fail(413, 'That record is larger than FracView keeps (200 MB unpacked).');
    return fail(400, 'That record could not be unpacked (it should be gzip).');
  }
  let r;
  try { r = JSON.parse(text); } catch (e) { return fail(400, 'That record is not readable JSON.'); }
  text = null;
  const bad = recordProblem(r);
  if (bad) return fail(400, bad);
  const key = r.uwi.key, slot = slotOf(r);
  const clear = () => store.list(dir).then(fs => store.remove(fs.map(f => f.pathname))).catch(() => {});

  // the same record approved again: nothing changes
  const before = (await store.read(wellPath(key)))?.data;
  if (before && before.current && before.current[slot] && before.current[slot].id === r.id) {
    await clear();
    return json(200, { entry: before.current[slot], replaced: null, same: true });
  }

  const entry = {
    id: r.id, kind: r.kind, slot, parts, bytes: joined.length, sha256: want, approved_at: now(),
    by: who.uid, by_name: who.user.name || '', via: who.via, device: who.via === 'app' ? who.link.device : null, note,
    source: pick(r.source, ['file', 'provider', 'type']), tool: pick(r.tool, ['app', 'version', 'reader']), summary: summaryOf(r),
  };
  // the parts filed under the well, as they came
  await each(blobs, (bytes, n) => store.writeBytes(partPath(key, r.id, n), bytes));

  let replaced = null, same = null;
  await change(store, wellPath(key), () => ({ uwi: { key, display: null }, well: {}, current: {}, history: [] }), cur => {
    const current = { ...(cur.current || {}) };
    if (current[slot] && current[slot].id === r.id) { same = current[slot]; return null; }
    replaced = current[slot] || null;
    current[slot] = entry;
    const history = trimmed([entry, ...(cur.history || []).filter(e => e.id !== r.id)], current);
    return { uwi: { key, display: str(r.uwi.display, 40) || (cur.uwi && cur.uwi.display) || key }, well: wellFacts(cur.well, r), current, history };
  });
  await clear();
  if (same) return json(200, { entry: same, replaced: null, same: true });
  await writeIndex(store, key);
  return json(200, { entry, replaced, same: false });
}

function wellOut(doc) {
  return { uwi: doc.uwi, well: doc.well, current: doc.current || {}, history: doc.history || [] };
}

async function unapprove(store, who, b) {
  const key = normKey(b.uwi), slot = String(b.slot || ''), id = String(b.id || '');
  if (!KEY.test(key)) return fail(400, 'Name the well by its 16-character UWI key.');
  if (!SLOTS.includes(slot)) return fail(400, `A slot is one of ${SLOTS.join(', ')}.`);
  if (!HEX64.test(id)) return fail(400, 'Name the record by its id.');
  let refusal = null;
  const doc = await change(store, wellPath(key), () => null, cur => {
    if (!cur) { refusal = fail(404, 'No record is approved for that well.'); return null; }
    const e = cur.current && cur.current[slot];
    if (!e) { refusal = fail(404, 'Nothing is approved in that slot.'); return null; }
    if (e.id !== id) { refusal = fail(409, 'Another record was approved in that slot meanwhile.'); return null; }
    if (e.by !== who.uid && who.user.role !== 'admin') { refusal = fail(403, 'Only the person who approved it, or an admin, can take it off the map.'); return null; }
    const current = { ...cur.current };
    delete current[slot];
    return { ...cur, current };
  });
  if (refusal) return refusal;
  await writeIndex(store, key);
  return json(200, { current: doc.current, history: doc.history });
}

async function restore(store, b) {
  const key = normKey(b.uwi), id = String(b.id || '');
  if (!KEY.test(key)) return fail(400, 'Name the well by its 16-character UWI key.');
  if (!HEX64.test(id)) return fail(400, 'Name the record by its id.');
  let refusal = null;
  const doc = await change(store, wellPath(key), () => null, cur => {
    const e = cur && (cur.history || []).find(x => x.id === id);
    if (!e) { refusal = fail(404, 'That record is not in the well’s history.'); return null; }
    if (cur.current && cur.current[e.slot] && cur.current[e.slot].id === id) return null;   // current already
    return { ...cur, current: { ...(cur.current || {}), [e.slot]: e } };
  });
  if (refusal) return refusal;
  await writeIndex(store, key);
  return json(200, { current: doc.current, history: doc.history });
}

// ---------- the one entry point ----------
const ONLY_WEB = new Set(['link-code', 'links']), ONLY_APP = new Set(['me']);
const POSTS = new Set(['link-code', 'link', 'unlink', 'approve', 'unapprove', 'restore']), GETS = new Set(['me', 'links', 'index', 'well']);

export async function handle(request, store, secret) {
  const url = new URL(request.url), a = url.searchParams.get('a') || '', method = request.method;
  if (!POSTS.has(a) && !GETS.has(a) && a !== 'part') return fail(400, 'Unknown action.');
  if (POSTS.has(a) && method !== 'POST') return fail(405, 'Use POST.');
  if (GETS.has(a) && method !== 'GET') return fail(405, 'Use GET.');
  if (a === 'part' && method !== 'GET' && method !== 'POST') return fail(405, 'Use GET or POST.');

  if (a === 'link') {
    const { b, error } = await readJsonBody(request);
    return error || link(store, b);
  }
  const who = await whoIs(request, store, secret, { touch: a !== 'part' });
  if (who.error) return who.error;
  if (ONLY_WEB.has(a) && who.via !== 'web') return fail(403, 'That is done from FracView’s Settings.');
  if (ONLY_APP.has(a) && who.via !== 'app') return fail(403, 'That is for a linked app.');
  if (method === 'POST' && who.via === 'web') {
    // a form on another site cannot act as the signed-in user
    const origin = request.headers.get('origin');
    let host = null;
    try { host = origin ? new URL(origin).host : null; } catch (e) { host = '?'; }
    if (origin && host !== url.host) return fail(403, 'Cross-site request refused.');
  }

  if (a === 'part') return method === 'POST' ? putPart(request, store, who, url) : getPart(store, url);
  if (a === 'me') return json(200, { account: { name: who.user.name || '' }, link: who.link });
  if (a === 'links') {
    // (an account removed and made again does not see the old account's apps)
    const since = Date.parse(who.user.created) || 0;
    return json(200, { links: publicLinks((await store.read(linksPath(who.uid)))?.data).filter(l => !(Date.parse(l.created) < since)) });
  }
  if (a === 'index') {
    const d = (await store.read(INDEX))?.data;
    return json(200, { wells: (d && d.wells) || {}, updated: (d && d.updated) || null });
  }
  if (a === 'well') {
    const key = normKey(url.searchParams.get('uwi'));
    if (!KEY.test(key)) return fail(400, 'Name the well by its 16-character UWI key.');
    const d = (await store.read(wellPath(key)))?.data;
    return d ? json(200, wellOut(d)) : fail(404, 'No record has been approved for that well.');
  }
  const { b, error } = await readJsonBody(request);
  if (error) return error;
  if (a === 'link-code') return linkCode(store, who);
  if (a === 'unlink') return unlink(store, who, b);
  if (a === 'approve') return approve(store, who, b);
  if (a === 'unapprove') return unapprove(store, who, b);
  return restore(store, b);
}
