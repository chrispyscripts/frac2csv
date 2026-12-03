// FracView — approved records on the pages that read well and pad files.
//
// Frac2CSV approves a reading of a well to FracView's back end (api/records.js), filed by
// the well's UWI. This shows it without a redeploy: every page that fetches a well's file
// (data/wells/<WA>.json, data/sk/wells/<licence>.json) or a pad's (data/sk/pads/<id>.json,
// data/region/pads/<id>.json) gets it through here. fetch() goes to the server as usual; when
// the file comes back, each well's UWI is looked up in the list of approved wells (fetched once
// a page, and kept two minutes in this tab), and an approved record's parts are fetched,
// joined, checked and unpacked, then put in the file's own shape:
//
//   frac   a well file's stages: each stage's pressure, rate and concentrations thinned to
//          POINTS values as the build does (well_json.py, stages_from_csv.py), with
//          well.approved.frac and a line in its notes
//   log    a pad file's well's logs, binned along MD as build_sk.py bins a WellSight log, with
//          well.approved['log:native' or 'log:printout']; and the log's descriptions and
//          formation tops among the well file's comments. When a log read from its own file
//          and one read off its printout are both approved, the file's is shown.
//
// Anything that goes wrong leaves the file as it came, so a page never breaks over it.
//
//   FVRecords.uwiKey(text)          the 16-character key of a UWI written any usual way, or ''
//   FVRecords.thin(values)          {values, step}: the mean of each bin, a gap stays a gap
//   FVRecords.stagesFromRecord(record, fileStages)      the record's stages as the file's
//   FVRecords.applyFrac(file, record, entry)            a copy of the file with the approved stages
//   FVRecords.vocab(log-vocab.json)                     the log vocabulary's curve(), unit(), convert()
//   FVRecords.logsFromRecord(record, {vocab, sk})       a log record as a pad file's logs, or null
//   FVRecords.applyLog(padWell, record, entry, {vocab, sk})   a copy of the pad's well with the log
//   FVRecords.applyLogComments(file, record, entry)     a copy of the well file with the log's comments
//   FVRecords.index()               Promise of {<key>: {<slot>: <id of the approved record>}}
(() => {
'use strict';
const root = window;

const POINTS = 360;                                   // well_json.POINTS
const SERIES = { 'Tr Press': 'press', 'Slurry Rate': 'rate', 'WH Prop Conc': 'wh_conc', 'BH Prop Conc': 'bh_conc', 'BH Pressure': 'bh_press' };
const UNITS = { press: 'MPa', rate: 'm3/min', wh_conc: 'kg/m3', bh_conc: 'kg/m3', bh_press: 'MPa' };
const SOURCE = 'Approved record';
const isNum = v => typeof v === 'number' && isFinite(v);
const round = (v, d) => +v.toFixed(d);
const pad = (s, n) => String(s).padStart(n, '0');

// ---------- the UWI ----------
// 100/06-12-034-21W4/00 (DLS), 200/A-082-I/094-G-01/00 (NTS), or the key itself; parts may
// come unpadded (100/6-12-34-21W4/0), and the event sequence may be missing (00 then)
function uwiKey(u) {
  const s = String(u == null ? '' : u).toUpperCase().trim();
  if (!s) return '';
  let m = /^(1)([0-9A-Z]{2})\s*\/\s*(\d{1,2})-(\d{1,2})-(\d{1,3})-(\d{1,2})\s*-?\s*W\s*(\d)\s*(?:\/\s*([0-9A-Z]{1,2}))?$/.exec(s);
  if (m) return m[1] + m[2] + pad(m[3], 2) + pad(m[4], 2) + pad(m[5], 3) + pad(m[6], 2) + 'W' + m[7] + pad(m[8] || '0', 2);
  m = /^(2)([0-9A-Z]{2})\s*\/\s*([A-L])\s*-\s*(\d{1,3})\s*-\s*([A-L])\s*\/\s*(\d{1,3})\s*-?\s*([A-P])\s*-?\s*(\d{1,2})\s*(?:\/\s*([0-9A-Z]{1,2}))?$/.exec(s);
  if (m) return m[1] + m[2] + m[3] + pad(m[4], 3) + m[5] + pad(m[6], 3) + m[7] + pad(m[8], 2) + pad(m[9] || '0', 2);
  const k = s.replace(/[^0-9A-Z]/g, '');
  return /^[12][0-9A-Z]{15}$/.test(k) ? k : '';
}

// ---------- a record's stages as the well file's ----------
// well_json.thin: the mean of each bin of ceil(n / POINTS) samples, rounded to 3 places
function thin(values, points = POINTS) {
  const n = values.length;
  if (!n) return { values: [], step: 1 };
  const step = Math.max(1, Math.ceil(n / points)), out = [];
  for (let i = 0; i < n; i += step) {
    let sum = 0, c = 0;
    for (let j = i, e = Math.min(n, i + step); j < e; j++) if (isNum(values[j])) { sum += values[j]; c++; }
    out.push(c ? round(sum / c, 3) : null);
  }
  return { values: out, step };
}
// well_json.stage_num and _label: "12 Surface" and "12 BH" are stage 12, charted twice
const stageNum = label => { const m = /^\s*(\d+)/.exec(String(label == null ? '' : label)); return m ? +m[1] : 1e9; };
const VARIANT = /^\s*(\d+(?:\.\d+)?)\s*(?:-\s*)?(?:surface|surf|bh|bottom\s*hole|btm)\b.*$/i;
const cleanLabel = label => { const m = VARIANT.exec(String(label)); return m ? m[1] : String(label).trim(); };
// "2019-06-14T09:12:05" (with or without a UTC offset) -> ["2019-06-14", "09:12:05"], the clock the chart printed
function when(iso) {
  const m = /^(\d{4}-\d\d-\d\d)(?:[T ](\d\d:\d\d(?::\d\d)?))?/.exec(String(iso || ''));
  if (!m || m[1].startsWith('2000-01-01')) return ['', ''];
  return [m[1], m[2] ? (m[2].length === 5 ? m[2] + ':00' : m[2]) : ''];
}
const hasCurves = s => !!(s && s.series && Object.values(s.series).some(a => Array.isArray(a) && a.some(v => v != null)));
const copy = o => JSON.parse(JSON.stringify(o));

// -> the file's stages: the record's, ordered by number, each with the file's own facts about
// the same stage number kept (a depth when the record has none, a date, the regulator's
// summary); the file's stages without curves that the record has no stage for stay too, so
// the well's stage count is still the completion's (as stages_from_csv.merge_bcer keeps them)
function stagesFromRecord(record, fileStages) {
  const checks = Array.isArray(record.checks) ? record.checks : [];
  const byLabel = new Map();
  for (const s of (record.data && Array.isArray(record.data.stages) ? record.data.stages : [])) {
    if (!s || typeof s !== 'object') continue;
    const chans = new Map();
    for (const c of Array.isArray(s.channels) ? s.channels : []) if (c && typeof c.name === 'string' && !chans.has(c.name)) chans.set(c.name, c);
    const series = {}, peaks = {};
    let samples = 0;
    for (const [name, key] of Object.entries(SERIES)) {
      const c = chans.get(name);
      if (!c || !Array.isArray(c.values)) continue;
      const t = thin(c.values);
      if (!t.values.some(v => v != null)) continue;
      series[key] = t.values;
      let top = null;
      for (const v of c.values) if (isNum(v) && (top == null || v > top)) top = v;
      peaks[key] = top == null ? null : round(top, 3);
      samples = Math.max(samples, c.values.length);
    }
    if (!Object.keys(series).length) continue;
    const printed = s.label != null ? String(s.label) : s.number != null ? String(s.number) : '';
    const label = cleanLabel(printed);
    const sec = isNum(s.step_s) && s.step_s > 0 ? s.step_s : 1;
    const iv = s.interval && typeof s.interval === 'object' ? s.interval : {};
    const top = isNum(iv.top_m) ? iv.top_m : null, base = isNum(iv.base_m) ? iv.base_m : null;
    const [date, start] = when(s.start);
    const st = {
      n: Number.isInteger(s.number) ? s.number : stageNum(label), label, top_m: top, base_m: base, placed: top == null && base == null,
      date, start, clock_chart: false, minutes: round(samples * sec / 60, 1), step_s: Math.max(1, Math.ceil(samples / POINTS)) * sec,
      page: isNum(s.page) ? s.page : null, source: SOURCE, series, peaks,
      notes: checks.filter(c => c && c.stage != null && (String(c.stage) === printed || String(c.stage) === label) && c.text).map(c => String(c.text)),
    };
    const have = byLabel.get(label);
    if (!have) { byLabel.set(label, st); continue; }
    // the same stage charted again: its curves fill what the first lacks (well_json.build)
    for (const [k, v] of Object.entries(series)) if (!(k in have.series)) { have.series[k] = v; have.peaks[k] = peaks[k]; }
    if (have.placed && !st.placed) Object.assign(have, { top_m: top, base_m: base, placed: false });
    if (!have.date && st.date) Object.assign(have, { date: st.date, start: st.start });
    for (const t of st.notes) if (!have.notes.includes(t)) have.notes.push(t);
    have.pages = [...new Set([have.page, st.page, ...(have.pages || [])])].filter(p => p != null).sort((a, b) => a - b);
  }
  const stages = [...byLabel.values()];
  const own = new Map();
  for (const o of Array.isArray(fileStages) ? fileStages : []) if (o && o.n != null && !own.has(o.n)) own.set(o.n, o);
  for (const st of stages) {
    const o = own.get(st.n);
    if (!o) continue;
    for (const [k, v] of Object.entries(o)) if (!(k in st) && v !== undefined) st[k] = copy(v);
    if (st.placed && (isNum(o.top_m) || isNum(o.base_m))) {
      Object.assign(st, { top_m: isNum(o.top_m) ? o.top_m : null, base_m: isNum(o.base_m) ? o.base_m : null, placed: false });
      st.notes.push('interval from the well’s own stage list, matched by stage number');
    }
    if (!st.date && o.date) st.date = o.date;
  }
  const numbers = new Set(stages.map(s => s.n));
  for (const o of own.values()) if (!numbers.has(o.n) && !hasCurves(o)) stages.push(copy(o));
  return stages.sort((a, b) => a.n - b.n);
}

const longDate = iso => { const d = new Date(iso); return isNaN(d) ? 'an unknown date' : d.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }); };

// -> a copy of the file with the record's stages, or null when the record has no curves to show
function applyFrac(file, record, entry) {
  const out = copy(file);
  const stages = stagesFromRecord(record, out.stages);
  if (!stages.some(s => s.source === SOURCE)) return null;
  const from = (entry.source && entry.source.file) || (record.source && record.source.file) || '';
  out.stages = stages;
  out.units = { ...(out.units || {}), ...UNITS };
  if (from) out.file = from;
  out.well = { ...(out.well || {}), approved: { ...((out.well && out.well.approved) || {}), frac: entry } };
  out.notes = [...(Array.isArray(out.notes) ? out.notes : []),
    `Stages approved by ${entry.by_name || 'a FracView user'} on ${longDate(entry.approved_at)} from ${from || 'a report'}`];
  return out;
}

// ---------- a log record as a pad file's logs ----------
// A pad file's well holds its WellSight log binned along MD (build_sk.py):
//   logs = {bin: 2, md0, n, types: {gamma, rock, por, show, 'c:<kind>', ...}, src: [{log, from, to, lith}]}
// a value per BIN metres from 0 m MD. A log record is binned the same way: each curve named
// by the log vocabulary (log-vocab.json, from the Lab's log_vocab.txt, as build_sk.py names it),
// the mean of its readings in a bin in the kind's own unit; porosity the most in the bin; the
// rock at each bin's middle; the strongest oil show reaching the bin. A type FracView has no
// name and scale for (not in data/sk/index.json), a rock not in its rock list, and the grain
// size cells are left out. SLIDE is kept beside the types (logs.slide), which no view draws yet.
const BIN = 2;                                        // build_sk.BIN
const SIG = 4;                                        // build_sk.SIG
const SKIP_COLS = /^(DEPTH|DEPT|LITH|PCT_|SLIDE|TVD|MD\b)/i;
const PICKS = /^(P|SH|F)?(TOP|BASE|BOT)S?\d*$/i;
const JUNK = /^(c|col|column|curve|track|new[ _]?track|zero|blank|dummy|none|unknown|pason)[ _#.]*\d*$/i;
const POR_MNEM = /^POR(_\d+)?$/i, GRAIN_MNEM = /^GS_/i;
const FROM = 'approved log';

// build_sk.sig: to SIG significant figures
function sig(v, n = SIG) {
  if (!isNum(v) || v === 0 || Number.isInteger(v)) return v;
  const d = n - 1 - Math.floor(Math.log10(Math.abs(v)));
  return d >= 0 ? +v.toFixed(Math.min(d, 20)) : Math.round(v / 10 ** -d) * 10 ** -d;
}
const median = a => { const s = a.slice().sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

// the log vocabulary's curves and units (log_vocab.curve, unit, convert), from log-vocab.json
function vocab(V) {
  const normC = s => String(s == null ? '' : s).toUpperCase().replace(/[^A-Z0-9]+/g, '');
  const normU = s => String(s == null ? '' : s).trim().toLowerCase().replace(/\s+/g, '');
  const unitKey = s => V.unit[normU(s)] || null;
  function unit(raw) {
    let s = String(raw == null ? '' : raw).trim().replace(/^[()[\]]+|[()[\]]+$/g, '').trim();
    if (!s) return null;
    const k = unitKey(s);
    if (k) return k;
    const sp = /\s*\/\s*([0-9O]*\.?[0-9O]+)\s*(m|ft|meter|metre)\.?\s*$/i.exec(s);
    if (sp) s = s.slice(0, sp.index);
    const sc = /\s*\/\s*(10+)\s*$/.exec(s);
    if (sc) s = s.slice(0, sc.index);
    return s.trim() ? unitKey(s) : null;
  }
  const formula = t => {
    t = t.replace(/ /g, '');
    let m = /^([0-9.]+)\/x$/.exec(t); if (m) { const k = +m[1]; return [x => k / x, y => k / y]; }
    m = /^x\*([0-9.]+)$/.exec(t); if (m) { const k = +m[1]; return [x => x * k, y => y / k]; }
    m = /^x\/([0-9.]+)$/.exec(t); if (m) { const k = +m[1]; return [x => x / k, y => y * k]; }
    return [x => x, y => y];
  };
  const conv = new Map();
  for (const [f, t, text] of V.convert) {
    const [fwd, back] = formula(text), a = unitKey(f), b = unitKey(t);
    conv.set(a + '>' + b, fwd);
    if (!conv.has(b + '>' + a)) conv.set(b + '>' + a, back);
  }
  function convert(v, frm, to) {
    const a = unit(frm), b = unit(to);
    if (a == null || b == null || v == null) return null;
    if (a === b) return v;
    const f = conv.get(a + '>' + b);
    if (!f) return null;
    const r = f(v);
    return isFinite(r) ? r : null;
  }
  const tokens = s => String(s).replace(/(?<=[a-z])(?=[A-Z])/g, ' ').replace(/(?<=[A-Z])(?=[A-Z][a-z])/g, ' ')
    .split(/[^A-Za-z0-9]+/).filter(Boolean).map(t => t.toUpperCase());
  function take(toks, seqs) {
    const rest = [], taken = [];
    for (let i = 0; i < toks.length;) {
      const hit = seqs.find(([seq]) => seq.every((t, j) => toks[i + j] === t));
      if (hit) { taken.push(hit[1]); i += hit[0].length; } else { rest.push(toks[i]); i++; }
    }
    return [rest, taken];
  }
  const LOCATION = /^[0-9][0-9A-Da-d/_.\-]*[0-9](?:[Ww][1-6][Mm]?)?(?:\/\d{2})?$/;
  const VALUE_UNITS = new Set(V.value_units);
  // -> {key, name, unit} when the name is known, else null
  function curve(raw) {
    const known = k => { const e = V.curve.kinds[k]; return { key: k, name: e ? e[0] : k, unit: e ? e[1] : null }; };
    let s = String(raw == null ? '' : raw).trim();
    let k = V.curve.index[normC(s)];
    if (k) return known(k);
    s = s.split(/\s+/).filter(w => { const b = w.replace(/[()]/g, ''); return !(LOCATION.test(b) && /[-/]/.test(b)); }).join(' ');
    s = s.replace(/\b(\d+)(?:st|nd|rd|th)\s+run\b/gi, ' ').replace(/\b(leg|run|lateral|sidetrack)\s*#?\s*\(?\s*(\d+)\s*\)?/gi, ' ');
    s = s.replace(/\bST\b\s*#?\s*(\d+)?/g, ' ');
    let alt = null;
    for (const m of s.matchAll(/\(([^()]*)\)/g)) {
      const c = m[1].trim();
      if (!c || unit(c)) continue;
      const ck = V.curve.index[normC(c)];
      if (ck) alt = ck;
    }
    s = s.replace(/\([^()]*\)/g, ' ').replace(/%/g, ' ');
    let toks = tokens(s);
    toks = take(toks, V.source)[0];
    toks = take(toks, V.qualifier)[0];
    if (toks.length > 1 && VALUE_UNITS.has(V.unit[normU(toks[toks.length - 1])])) toks = toks.slice(0, -1);
    if (toks.length > 1 && /^\d+$/.test(toks[toks.length - 1])) toks = toks.slice(0, -1);
    k = toks.length ? V.curve.index[toks.join('')] : null;
    if (k) return known(k);
    return alt ? known(alt) : null;
  }
  const show = term => (Object.prototype.hasOwnProperty.call(V.show, term) ? { name: V.show[term][0], rank: V.show[term][1] } : null);
  return { curve, unit, convert, show, shared: new Set(V.show_shared) };
}

// build_sk.curve_kind: [type key, title, unit] for a curve, or null for a track's placeholder
function curveKind(L, name, mnem) {
  for (const raw of [name, mnem]) {
    const c = raw ? L.curve(raw) : null;
    if (c) return [c.key === 'gamma' ? 'gamma' : 'c:' + c.key, c.name, c.unit];
  }
  const nm = String(name || mnem || '?').trim();
  if (JUNK.test(nm)) return null;
  if (/GAMMA|\bGR\b|\bAPI\b/.test(nm.toUpperCase())) return ['gamma', 'Gamma ray', 'API'];
  return ['x:' + nm.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, ''), nm, null];
}

// an oil show's rank, 0 dead .. 4 strong, or null. A symbol that says its group (or a show
// column's) is read by it; one that says only its term and name (the log's accessories) is a
// show when the name is the show's, and not a name another group shares (questionable porosity)
function showRank(L, s) {
  const sh = L.show(String(s.term || ''));
  if (!sh || sh.rank == null) return null;
  if (s.group != null) return s.group === 'show' ? sh.rank : null;
  if (s.category === 'show') return sh.rank;
  if (s.category === 'other' || L.shared.has(s.term)) return null;
  return (s.symbol == null || s.symbol === sh.name) ? sh.rank : null;
}

// the record as a pad file's logs, or null when it holds nothing FracView can show.
// opts: {vocab: log-vocab.json, sk: data/sk/index.json or null}
function logsFromRecord(record, opts) {
  const d = record && record.data;
  if (!d || typeof d !== 'object' || !opts || !opts.vocab) return null;
  if (record.depth && String(record.depth.ref).toUpperCase() === 'TVD') return null;    // the pad's logs run along MD
  const L = typeof opts.vocab.curve === 'function' ? opts.vocab : vocab(opts.vocab);     // made already, or log-vocab.json as it comes
  const sk = opts.sk || null, knownType = k => k === 'gamma' || !!(sk && sk.types && sk.types[k]);
  const bins = {};                                    // type -> Map(bin -> value)
  const put = (k, b, v, keep) => { const m = bins[k] || (bins[k] = new Map()); const h = m.get(b); m.set(b, h == null ? v : keep(h, v)); };
  const mdAt = (c, i) => Math.round((c.top_m + i * c.step_m) * 1e6) / 1e6;
  let lo = Infinity, hi = -Infinity;
  const reach = (a, b) => { if (isNum(a)) lo = Math.min(lo, a); if (isNum(b)) hi = Math.max(hi, b); };

  // curves: the mean of each bin's readings, in the kind's own unit; one column a kind (the fullest)
  const best = {};
  for (const c of Array.isArray(d.curves) ? d.curves : []) {
    if (!c || !Array.isArray(c.values) || !isNum(c.top_m) || !isNum(c.step_m) || c.step_m <= 0) continue;
    const mnem = String(c.mnemonic || ''), unit = String(c.unit || '').trim();
    if (POR_MNEM.test(mnem)) {
      // the Porosity cells: where the bar ends, %, the most in the bin
      c.values.forEach((v, i) => { if (isNum(v)) { const md = mdAt(c, i); put('por', Math.floor(md / BIN), v, Math.max); reach(md, md); } });
      continue;
    }
    if (GRAIN_MNEM.test(mnem) || SKIP_COLS.test(mnem) || PICKS.test(mnem) || ['m', 'metres', 'ft'].includes(unit.toLowerCase())) continue;
    const kind = curveKind(L, c.name || mnem, mnem);
    if (!kind || !knownType(kind[0])) continue;
    const [k, , kunit] = kind;
    const to = kunit && unit && L.convert(1, unit, kunit) != null ? kunit : null;
    const sums = new Map();
    let n = 0;
    c.values.forEach((v, i) => {
      if (!isNum(v)) return;
      if (to) { v = L.convert(v, unit, to); if (v == null) return; }
      const md = mdAt(c, i), b = Math.floor(md / BIN), s = sums.get(b) || [0, 0];
      s[0] += v; s[1]++; sums.set(b, s); n++;
      reach(md, md);
    });
    if (n && (!best[k] || n > best[k][0])) best[k] = [n, sums];
  }
  for (const [k, [, sums]] of Object.entries(best)) for (const [b, [sum, c]] of sums) put(k, b, round(sum / c, 3), (a, x) => x);

  // rock: the lithology at each bin's middle, as an index into FracView's rock list
  const rockIx = new Map(((sk && sk.rocks) || []).map((r, i) => [r[0], i]));
  for (const iv of Array.isArray(d.lithology) ? d.lithology : []) {
    if (!iv || !isNum(iv.top_m) || !isNum(iv.base_m) || iv.base_m <= iv.top_m) continue;
    const rocks = (Array.isArray(iv.rocks) ? iv.rocks : []).filter(r => r && r.rock);
    if (!rocks.length) continue;
    const top = rocks.reduce((a, r) => ((r.pct ?? -1) > (a.pct ?? -1) ? r : a), rocks[0]).rock;
    reach(iv.top_m, iv.base_m);
    if (top === 'blank' || !rockIx.has(top)) continue;
    for (let b = Math.floor(iv.top_m / BIN); b <= Math.floor(iv.base_m / BIN); b++) {
      const mid = (b + 0.5) * BIN;
      if (iv.top_m <= mid && mid < iv.base_m) put('rock', b, rockIx.get(top), (a, x) => x);
    }
  }

  // shows: each show symbol reaches from its depth down to the next sample (the log's usual
  // spacing between symbols); a show drawn as an interval covers it
  const syms = (Array.isArray(d.symbols) ? d.symbols : []).filter(s => s && isNum(s.top_m));
  const points = syms.filter(s => !isNum(s.base_m) || s.base_m <= s.top_m);
  const shows = points.map(s => [s.top_m, showRank(L, s)]).filter(x => x[1] != null);
  if (shows.length) {
    const ds = [...new Set((shows.length >= 3 ? shows.map(x => x[0]) : points.map(s => s.top_m)).map(v => Math.round(v * 1000) / 1000))].sort((a, b) => a - b);
    const gaps = ds.slice(1).map((v, i) => v - ds[i]).filter(g => g > 0.01);
    const sp = Math.min(10, Math.max(0.5, gaps.length ? median(gaps) : 1));
    for (const [md, r] of shows) {
      reach(md, md);
      for (let b = Math.floor(md / BIN); b <= Math.floor((md + sp - 1e-6) / BIN); b++) put('show', b, r, Math.max);
    }
  }
  for (const s of syms) {
    if (!(isNum(s.base_m) && s.base_m > s.top_m)) continue;
    const r = showRank(L, s);
    if (r == null) continue;
    reach(s.top_m, s.base_m);
    for (let b = Math.floor(s.top_m / BIN); b <= Math.floor((s.base_m - 1e-6) / BIN); b++) put('show', b, r, Math.max);
  }

  const used = Object.keys(bins).filter(k => bins[k].size);
  if (!used.length) return null;
  let b0 = Infinity, b1 = -Infinity;
  for (const k of used) for (const b of bins[k].keys()) { b0 = Math.min(b0, b); b1 = Math.max(b1, b); }
  const types = {};
  for (const k of used) types[k] = Array.from({ length: b1 - b0 + 1 }, (_, i) => {
    const v = bins[k].get(b0 + i);
    return v == null ? null : k === 'rock' || k === 'show' ? v : sig(v);
  });
  const log = d.from === 'printout' ? 'printout' : d.log_type === 'horizontal' ? 'horizontal' : 'strip';
  const out = { bin: BIN, md0: b0 * BIN, n: b1 - b0 + 1, types,
                src: [{ log, from: isFinite(lo) ? round(lo, 1) : null, to: isFinite(hi) ? round(hi, 1) : null, lith: null }] };
  // SLIDE, 1 sliding, 0 rotating: the share of each bin's readings that slide. No view draws it yet.
  const sl = d.slide;
  if (sl && Array.isArray(sl.values) && isNum(sl.start_m) && isNum(sl.step_m) && sl.step_m > 0) {
    const by = new Map();
    sl.values.forEach((v, i) => {
      if (v !== 0 && v !== 1) return;
      const b = Math.floor(Math.round((sl.start_m + i * sl.step_m) * 1e6) / 1e6 / BIN), s = by.get(b) || [0, 0];
      s[0] += v; s[1]++; by.set(b, s);
    });
    if (by.size) {
      const s0 = Math.min(...by.keys()), s1 = Math.max(...by.keys());
      out.slide = { column: sl.column || null, md0: s0 * BIN, n: s1 - s0 + 1,
                    v: Array.from({ length: s1 - s0 + 1 }, (_, i) => { const s = by.get(s0 + i); return s ? round(s[0] / s[1], 2) : null; }),
                    intervals: (Array.isArray(sl.intervals) ? sl.intervals : []).filter(x => x && isNum(x.top_m) && isNum(x.base_m)) };
    }
  }
  return out;
}

// -> a copy of a pad file's well with the approved log in place of its own, or null
function applyLog(padWell, record, entry, opts) {
  const logs = logsFromRecord(record, opts);
  if (!logs) return null;
  const w = copy(padWell);
  w.logs = logs;
  w.well = { ...(w.well || {}), logs: Math.max(1, +(w.well && w.well.logs) || 0),
             approved: { ...((w.well && w.well.approved) || {}), [entry.slot || 'log:' + record.data.from]: entry } };
  return w;
}

const f1 = v => v.toFixed(1);
// a log's descriptions and formation tops as a well file's comments (viking_geo.attach_comments)
function commentsFromRecord(record) {
  const d = (record && record.data) || {}, file = (record.source && record.source.file) || '';
  const out = [];
  const tvd = record.depth && String(record.depth.ref).toUpperCase() === 'TVD';
  if (!tvd) for (const s of Array.isArray(d.descriptions) ? d.descriptions : []) {
    if (!s || !isNum(s.top_m) || !String(s.text || '').trim()) continue;
    out.push({ top: s.top_m, base: isNum(s.base_m) ? s.base_m : s.top_m, text: String(s.text).trim(), kind: 'description', rocks: {}, at: 'range', from: FROM, file });
  }
  for (const t of Array.isArray(d.tops) ? d.tops : []) {
    if (!t || !isNum(t.md_m)) continue;
    const bits = [`${t.name || 'Top'}: ${f1(t.md_m)} m MD`];
    if (isNum(t.tvd_m)) bits.push(`${f1(t.tvd_m)} m TVD`);
    if (isNum(t.ss_m)) bits.push(`${f1(t.ss_m)} m SS`);
    out.push({ top: t.md_m, base: t.md_m, text: bits.join(', '), kind: 'note', rocks: {}, at: 'range', from: FROM, file });
  }
  return out;
}

// -> a copy of the well file with the log's comments added to its own (one of each), and the approval
function applyLogComments(file, record, entry) {
  const out = copy(file);
  const have = Array.isArray(out.comments) ? out.comments : [];
  const seen = new Set(have.map(c => [round(+c.top || 0, 1), round(+c.base || 0, 1), String(c.text || '').trim()].join('|')));
  const add = commentsFromRecord(record).filter(c => {
    const k = [round(c.top, 1), round(c.base, 1), c.text].join('|');
    if (seen.has(k)) return false;
    seen.add(k); return true;
  });
  if (add.length) {
    out.comments = [...have, ...add].sort((a, b) => (a.top - b.top) || (a.base - b.base));
    if (out.well && typeof out.well.comments === 'number') out.well.comments = out.comments.length;
  }
  out.well = { ...(out.well || {}), approved: { ...((out.well && out.well.approved) || {}), [entry.slot || 'log:' + record.data.from]: entry } };
  return out;
}

// ---------- what is approved ----------
const API = '/api/records', KEEP_MS = 120e3, STORE_KEY = 'fv.records.slots';
const SLOTS_SHOWN = ['frac', 'log:native', 'log:printout'];
const realFetch = typeof root.fetch === 'function' ? root.fetch.bind(root) : null;
const getJSON = u => realFetch(u, { credentials: 'same-origin', cache: 'no-store' }).then(r => { if (!r.ok) throw Error(u + ': ' + r.status); return r.json(); });
const memo = () => ({ at: 0, p: null });
const fresh = m => m.p && Date.now() - m.at < KEEP_MS;
const warn = (what, e) => { try { console.warn(`FracView: ${what} could not be shown; the file is shown as it is.`, e); } catch (x) { /* no console */ } };

// {<key>: {<slot>: <id>}} for every well with an approved frac record or log
const idx = memo();
function index() {
  if (fresh(idx)) return idx.p;
  idx.at = Date.now();
  idx.p = (async () => {
    try {
      const kept = JSON.parse(root.sessionStorage.getItem(STORE_KEY));
      if (kept && Date.now() - kept.at < KEEP_MS && kept.wells) return kept.wells;
    } catch (e) { /* none kept, or no storage */ }
    const d = await getJSON(API + '?a=index');
    const wells = {};
    for (const [k, w] of Object.entries((d && d.wells) || {})) {
      for (const s of SLOTS_SHOWN) if (w && w.slots && w.slots[s]) (wells[k] = wells[k] || {})[s] = w.slots[s].id;
    }
    try { root.sessionStorage.setItem(STORE_KEY, JSON.stringify({ at: Date.now(), wells })); } catch (e) { /* full, or private mode */ }
    return wells;
  })().catch(() => ({}));
  return idx.p;
}
// the log shown for a well: the one read from its own file when both are approved
const logSlot = slots => (slots && slots['log:native'] ? 'log:native' : slots && slots['log:printout'] ? 'log:printout' : null);

const wells = new Map(), records = new Map();
function wellDoc(key) {
  let m = wells.get(key);
  if (!m || !fresh(m)) { m = { at: Date.now(), p: getJSON(`${API}?a=well&uwi=${encodeURIComponent(key)}`) }; wells.set(key, m); m.p.catch(() => wells.delete(key)); }
  return m.p;
}
// once a page, when a pad has an approved log: the vocabulary, and the Saskatchewan set's types and rocks (null where it is not)
let vocabP = null, skP = null;
const vocabJSON = () => vocabP || (vocabP = realFetch('log-vocab.json').then(r => (r.ok ? r.json() : null)).catch(() => null).then(v => { if (!v) vocabP = null; return v; }));
const skIndex = () => skP || (skP = realFetch('data/sk/index.json').then(r => (r.ok ? r.json() : null)).catch(() => null));

const hex = buf => Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join('');
const goodEntry = e => !!e && Number.isInteger(e.parts) && e.parts >= 1 && /^[0-9a-f]{64}$/.test(String(e.id));
// an approved record: its parts joined, checked against the SHA-256 it was approved with, unpacked
function recordOf(key, entry) {
  const at = `${key}/${entry.id}/${entry.sha256}`;
  if (!records.has(at)) {
    const p = (async () => {
      const n = entry.parts, got = new Array(n);
      for (let i = 0; i < n; i += 6) {
        await Promise.all(Array.from({ length: Math.min(6, n - i) }, (_, j) => realFetch(`${API}?a=part&uwi=${encodeURIComponent(key)}&id=${entry.id}&n=${i + j}`,
          { credentials: 'same-origin' }).then(r => { if (!r.ok) throw Error('part ' + (i + j) + ': ' + r.status); return r.arrayBuffer(); }).then(b => { got[i + j] = new Uint8Array(b); })));
      }
      const joined = new Uint8Array(got.reduce((a, b) => a + b.length, 0));
      got.reduce((at, b) => { joined.set(b, at); return at + b.length; }, 0);
      if (root.crypto && root.crypto.subtle && hex(await root.crypto.subtle.digest('SHA-256', joined)) !== entry.sha256) throw Error('the parts do not match the record');
      const text = await new Response(new Response(joined).body.pipeThrough(new DecompressionStream('gzip'))).text();
      return JSON.parse(text);
    })();
    records.set(at, p);
    p.catch(() => records.delete(at));
  }
  return records.get(at);
}
// the approved record of one kind for a well, or null
async function approvedRecord(key, slot, kind) {
  const d = await wellDoc(key);
  const entry = d && d.current && d.current[slot];
  if (!goodEntry(entry)) return null;
  const record = await recordOf(key, entry);
  return record && record.format === 'fracview-record' && record.kind === kind && record.id === entry.id ? { record, entry } : null;
}

// a well file with its approved stages and its approved log's comments, or null to leave it as it is
async function approvedWellFile(file) {
  const key = uwiKey(file && file.well && file.well.uwi);
  const slots = key ? (await index())[key] : null;
  if (!slots) return null;
  let out = null;
  if (slots.frac) {
    try { const got = await approvedRecord(key, 'frac', 'frac'); if (got) out = applyFrac(file, got.record, got.entry) || out; }
    catch (e) { warn('the approved frac record', e); }
  }
  const ls = logSlot(slots);
  if (ls) {
    try { const got = await approvedRecord(key, ls, 'log'); if (got) out = applyLogComments(out || file, got.record, got.entry); }
    catch (e) { warn('the approved log', e); }
  }
  return out;
}

// a pad file with each well's approved log in place of its own, or null to leave it as it is
async function approvedPad(pad) {
  if (!pad || !Array.isArray(pad.wells)) return null;
  const slots = await index();
  const hits = pad.wells.map((w, i) => [i, uwiKey(w && w.well && w.well.uwi)]).filter(([, k]) => k && logSlot(slots[k]));
  if (!hits.length) return null;
  const [V, sk] = await Promise.all([vocabJSON(), skIndex()]);
  if (!V) return null;
  const L = vocab(V);
  const out = { ...pad, wells: pad.wells.slice() };
  let changed = false;
  await Promise.all(hits.map(async ([i, key]) => {
    try {
      const got = await approvedRecord(key, logSlot(slots[key]), 'log');
      const w = got && applyLog(pad.wells[i], got.record, got.entry, { vocab: L, sk });
      if (w) { out.wells[i] = w; changed = true; }
    } catch (e) { warn('an approved log', e); }
  }));
  return changed ? out : null;
}

const WELL_FILE = /(?:^|\/)data\/(?:sk\/)?wells\/([^/?#]+)\.json(?:[?#]|$)/;
const PAD_FILE = /(?:^|\/)data\/(?:sk|region)\/pads\/([^/?#]+)\.json(?:[?#]|$)/;
const LIMIT_MS = 30e3;
async function withApproved(res, merge) {
  if (!res || !res.ok) return res;
  if (!Object.keys(await index()).length) return res;        // nothing approved anywhere: the file as it came
  const doc = await res.clone().json();
  // a slow record waits LIMIT_MS at most; the file as it came after that
  let timer = null;
  const merged = await Promise.race([merge(doc), new Promise(r => { timer = setTimeout(() => r(null), LIMIT_MS); })])
    .finally(() => clearTimeout(timer));
  if (!merged) return res;
  const headers = new Headers(res.headers);
  headers.delete('content-length'); headers.delete('content-encoding');
  headers.set('content-type', 'application/json');
  return new Response(JSON.stringify(merged), { status: res.status, statusText: res.statusText, headers });
}

if (realFetch && !root.FVRecords) {
  root.fetch = function (input, init) {
    let merge = null;
    try {
      const url = typeof input === 'string' ? input : (input && (input.url || input.href)) || '';
      const w = WELL_FILE.exec(url), p = !w && PAD_FILE.exec(url);
      if (w && decodeURIComponent(w[1]) !== 'index') merge = approvedWellFile;
      else if (p) merge = approvedPad;
    } catch (e) { /* not a well's file */ }
    const p = realFetch(input, init);
    if (!merge) return p;
    return p.then(res => withApproved(res, merge).catch(e => { warn('an approved record', e); return res; }));
  };
}

root.FVRecords = { uwiKey, thin, stagesFromRecord, applyFrac, vocab, curveKind, logsFromRecord, applyLog, commentsFromRecord, applyLogComments,
                   index, POINTS, BIN };
})();
