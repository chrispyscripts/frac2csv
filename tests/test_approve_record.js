// Approve, the Lab's side: a UWI read the way FracView files it (the same
// cases fracview_link.py is held to), where a file's UWI comes from, and the
// FracView record a file's stages become.
//
//   node tests/test_approve_record.js
const fs = require("fs");
const path = require("path");
const src = fs.readFileSync(path.join(__dirname, "..", "lab", "public", "index.html"), "utf8");
function lift(name) {
  const at = src.indexOf("function " + name + "(");
  if (at < 0) throw new Error(`${name} is gone from index.html`);
  let d = 0;
  for (let i = src.indexOf("{", at); i < src.length; i++) {
    if (src[i] === "{") d++; else if (src[i] === "}" && --d === 0) return src.slice(at, i + 1);
  }
}
eval(lift("uwiKey"));
eval(lift("fileUwi"));
eval(lift("fracRecord"));

let pass = 0, fail = 0;
function eq(got, want, what) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g === w) { pass++; return; }
  fail++;
  console.log(`FAIL ${what}\n  got:  ${g}\n  want: ${w}`);
}

// the shared cases
const { cases } = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "uwi_cases.json"), "utf8"));
for (const [text, key, display] of cases)
  eq(uwiKey(text), key == null ? null : { key, display }, `uwiKey(${JSON.stringify(text)})`);

// where the UWI comes from: the charts first, then the file name
eq(fileUwi({ well: { stages: [{ meta: { uwi: "" } }, { meta: { uwi: "100061203421W400" } }] }, name: "x.pdf" }),
   { text: "100061203421W400", how: "read" }, "read off the charts");
eq(fileUwi({ well: { stages: [{ meta: {} }] }, name: "00012-100061203421W400_0012345_COMP.pdf" }),
   { text: "100061203421W400", how: "file name" }, "from the file name");
eq(fileUwi({ well: { stages: [] }, name: "report.pdf" }), { text: "", how: "typed" }, "nothing to go on");

// the record: stand-ins for what fracRecord leans on in the page
const CANON = ["Tr Press", "Slurry Rate", "WH Prop Conc", "BH Prop Conc"];
const settings = { colDrop: { Canyon: { "Slurry Rate": true } } };
let modelDrop = null;
function wellModel() {
  modelDrop = JSON.stringify(settings.colDrop);
  const head = ["UWI", "STAGE", "DATETIME", "ELAPSED", "TIMESTAMP", "LABEL", ...CANON];
  const row = (s, t, lbl, p, r) => ["100061203421W400", s, t, 0, 0, lbl, p, r, null, null];
  const rows1 = [row("1", "2019-06-14 09:12:05", "7", null, null), row("1", "2019-06-14 09:12:06", "7", 41.123456789, 2.5),
                 row("1", "2019-06-14 09:12:07", "7", null, null)];
  rows1.forEach((r, i) => { r[3] = i; });
  return { head, unitRow: ["Units", "", "", "secs", "secs", "", "MPa", "m3/Min", "Kg/m3", "Kg/m3"],
           blocks: [{ stage: "1", label: "7", rows: rows1 }] };
}
const stageNameGet = () => null, stageDisplay = k => String(k), fromImage = s => /scan/.test(s);
const wellProviderOf = () => "Canyon", baseName = p => String(p).split(/[\/\\]/).pop();
const localInfo = { version: "2.6.5" };
const entry = { name: "C:\\reports\\example.pdf", notes: ["Stage 7 clock from the daily report"],
  _tables: [{ title: "Stage summary", well: "EXAMPLE HZ", columns: ["Stage", "ISIP"], rows: [["7", 18.2]] }],
  well: { stages: [{ meta: { stage: "7", uwi: "100061203421W400" }, page: 41, source: "canyon" },
                   { meta: { stage: "7" }, page: 42, source: "canyon" }] } };
const rec = fracRecord(entry, { key: "100061203421W400", display: "100/06-12-034-21W4/00" }, "100/06-12-034-21W4/0", "read");
eq(modelDrop, "{}", "every column goes into the record, whatever the export leaves out");
eq(settings.colDrop, { Canyon: { "Slurry Rate": true } }, "and the export setting is put back");
eq([rec.format, rec.version, rec.kind, rec.approval], ["fracview-record", 1, "frac", null], "envelope");
eq(rec.uwi, { key: "100061203421W400", display: "100/06-12-034-21W4/00", as_read: "100/06-12-034-21W4/0", how: "read" }, "uwi");
eq([rec.well.name, rec.well.province], ["EXAMPLE HZ", null], "well");
eq(rec.source, { file: "example.pdf", sha256: null, bytes: null, type: "frac-report-pdf", pages: [41, 42], provider: "Canyon" },
   "source: the file name only, never its folder");
eq(rec.tool, { app: "Frac2CSV", version: "2.6.5", reader: "canyon" }, "tool");
const s = rec.data.stages[0];
eq([s.label, s.number, s.seq, s.start, s.duration_s, s.step_s, s.page, s.template],
   ["7", 7, 1, "2019-06-14T09:12:05", 3, 1, 41, "canyon"], "stage: the chart's own clock, no offset");
eq(s.channels.map(c => [c.name, c.unit, c.values]),
   [["Tr Press", "MPa", [null, 41.12346, null]], ["Slurry Rate", "m3/Min", [null, 2.5, null]]],
   "channels with readings; empty ones left out; gaps stay null");
eq(rec.data.tables, [{ title: "Stage summary", columns: ["Stage", "ISIP"], units: [], rows: [["7", 18.2]] }], "tables");
eq(rec.checks, [{ severity: "info", kind: "note", text: "Stage 7 clock from the daily report" }], "notes travel as checks");
eq(fracRecord({ ...entry, well: { stages: [{ meta: { stage: "7" }, page: 3, source: "step-scan" }] } },
              { key: "200B045C093P0700", display: "" }, "", "typed").source.type, "scanned", "a scanned report says so");

// a log's UWI and what its record will hold
eval(lift("logUwi"));
eval(lift("logSummary"));
const escHtml = v => String(v == null ? "" : v).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const logEntry = p => ({ name: p.file, ws: { id: "x", payload: p } });
eq(logUwi(logEntry({ uwi: "191/03-07-012-09W2/0", file: "0001--LAT.hlg" })), { text: "191/03-07-012-09W2/0", how: "read" }, "log: the header's UWI");
eq(logUwi(logEntry({ uwi: "", file: "191030701209W200 LAT.hlg" })), { text: "191030701209W200", how: "file name" }, "log: from the file name");
eq(logUwi(logEntry({ uwi: "n/a", file: "bld-00050.pdf" })), { text: "", how: "typed" }, "log: nothing to go on");
const full = logSummary(logEntry({ file: "bld-00050.pdf", source: "pdf", top: 75, bottom: 930, axis: "MD",
  curves: [{ mnemonic: "ROP" }, { mnemonic: "GAMMA" }], slide: { column: "SLIDE" }, rocks: [{}, {}],
  descriptions: { samples: [{}], tops: [{}, {}] } }));
eq(full.empty, false, "log summary: something to approve");
eq(/2<\/b> curves \(ROP, GAMMA\)/.test(full.html) && /SLIDE/.test(full.html) && /read off its printout/.test(full.html) && /75\.0–930\.0 m MD/.test(full.html),
   true, "log summary: curves, slide, where it came from, its depth range");
eq(logSummary(logEntry({ file: "x.slg", curves: [], descriptions: {} })).empty, true, "log summary: nothing read");
console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
