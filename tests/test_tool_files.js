// The tool windows' file list and PDF pane (#856): Clear all, a × on each
// file, Open PDF and the PDF under the readings, as the Lab has them, in the
// Directional Survey and Geology windows (survey.html, geology.html) through
// the one shared helper (toolfiles.js).
//
//   node tests/test_tool_files.js
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert/strict");
const P = f => path.join(__dirname, "..", "lab", "public", f);
const lab = fs.readFileSync(P("index.html"), "utf8");
const survey = fs.readFileSync(P("survey.html"), "utf8");
const geology = fs.readFileSync(P("geology.html"), "utf8");
const helper = fs.readFileSync(P("toolfiles.js"), "utf8");

function lift(src, name, where) {
  const at = src.indexOf("function " + name + "(");
  if (at < 0) throw new Error(`${name} is gone from ${where}`);
  let d = 0;
  for (let i = src.indexOf("{", at); i < src.length; i++) {
    if (src[i] === "{") d++; else if (src[i] === "}" && --d === 0) return src.slice(at, i + 1);
  }
}

// ---- the helper's pure parts, loaded as node has it (no document) ----
const bare = {};
vm.runInNewContext(helper, bare);
const F = bare.F2CFiles;
assert.equal(typeof F.isPdf, "function");
assert.equal(F.pane, undefined, "no document: the pure parts only");

// a PDF by its name or its type; a table is not one
assert.equal(F.isPdf("report.pdf"), true);
assert.equal(F.isPdf("REPORT.PDF"), true);
assert.equal(F.isPdf({ name: "scan", type: "application/pdf" }), true);
assert.equal(F.isPdf({ name: "stations.csv", type: "text/csv" }), false);
assert.equal(F.isPdf("stations.txt"), false);
assert.equal(F.isPdf("report.pdf.csv"), false);
assert.equal(F.isPdf(null), false);
// the line the pane shows instead, for a file that is not a PDF
assert.equal(F.noPdf({ name: "a.pdf" }), null);
assert.equal(F.noPdf({ name: "stations.csv", type: "text/csv" }), "No PDF for this file (a .csv table).");
assert.equal(F.noPdf("stations.TXT"), "No PDF for this file (a .txt table).");
assert.equal(F.noPdf(null), "No file picked.");
// the picked row once one is taken out: the Lab's deleteEntry empties the
// preview when the open file goes, and the rows below move up one
assert.equal(F.afterRemove(2, 2), -1, "the picked file out: nothing picked");
assert.equal(F.afterRemove(2, 0), 1, "a file above it out: it moves up one");
assert.equal(F.afterRemove(0, 2), 0, "a file below it out: it stays");
assert.equal(F.afterRemove(-1, 0), -1, "nothing picked stays so");

// ---- the browser parts, on a stand-in for the page ----
const opened = [], blobs = [], listeners = {};
const page = {
  Blob,
  setTimeout: () => 0,
  URL: { createObjectURL: b => { blobs.push(b); return "blob:made-up/1"; }, revokeObjectURL() {} },
  open: (url, target) => { opened.push([url, target]); return {}; },
  document: {
    head: { append() {}, appendChild() {} },
    createElement: tag => ({ tag, style: {}, addEventListener(t, fn) { listeners[t] = fn; } }),
  },
};
page.window = page;
vm.runInNewContext(helper, page);
const W = page.F2CFiles;
// Open PDF: only a PDF, opened in a tab of its own at the page shown, from a
// URL typed as a PDF (one without the type downloads instead)
assert.equal(W.openPdf({ name: "stations.csv" }, 1), null, "no Open PDF for a CSV");
assert.equal(opened.length, 0);
W.openPdf({ name: "report.pdf" }, 3);
assert.deepEqual(opened, [["blob:made-up/1#page=3", "_blank"]]);
assert.equal(blobs[0].type, "application/pdf");
W.openPdf({ name: "report.pdf" }, 1);
assert.equal(opened[1][0], "blob:made-up/1", "page 1: no page anchor");
// the × on a row: the Lab's, and a click on it is not a click on the row
let removed = 0, stopped = 0;
const x = W.del(() => removed++);
assert.equal(x.textContent, "×");
assert.equal(x.title, "Remove this file");
assert.equal(x.className, "f2c-del");
listeners.click({ stopPropagation: () => stopped++ });
assert.equal(removed, 1);
assert.equal(stopped, 1, "the row under it is not picked as well");

// ---- both tool windows use it ----
// (ok + test, not match: a failure names what is missing, not the whole page)
const has = (src, re, what) => assert.ok(re.test(src), what);
for (const [src, page_] of [[survey, "survey.html"], [geology, "geology.html"]]) {
  has(src, /<script src="flagwindow.js"><\/script>\s*<script src="toolfiles.js"><\/script>/, `${page_} loads toolfiles.js`);
  has(src, /class="f2c-filehdr"><span>Files<\/span>\s*<button type="button" class="f2c-clr" id="clearall" hidden>Clear all<\/button>/,
               `${page_}: the Files heading with Clear all, hidden until there is a file`);
  has(src, /\$\("clearall"\)\.hidden = !\w+\.length;/, `${page_}: Clear all shown once there is a file`);
  has(src, /\$\("clearall"\)\.addEventListener\("click", clearAll\)/, `${page_}: Clear all wired`);
  has(src, /F2CFiles\.del\(\(\) => remove\w+\(i\)\)/, `${page_}: a × on each row`);
  has(src, /id="content"[\s\S]*<div id="pdfpane" hidden><\/div>/, `${page_}: the PDF pane under the readings`);
  has(src, /const pdf = F2CFiles\.pane\(\$\("pdfpane"\)\);/, `${page_}: the shared pane`);
  has(src, /pdf\.show\(w \? w\._f : null,/, `${page_}: the picked file's PDF, none when nothing is picked`);
}
// the pane hides its bar (Open PDF with it) for a file that is not a PDF
has(helper, /const why = noPdf\(file\);\s*bar\.hidden = !!why;/, "the pane's bar (Open PDF) is hidden for a file that is not a PDF");
// the Lab keeps its own list and source-page view: it does not load the helper
assert.ok(!/toolfiles\.js/.test(lab), "the Lab does not load toolfiles.js");
for (const id of ["clearall", "origopen", "sumopen"]) has(lab, new RegExp(`id="${id}"`), `the Lab's ${id} is still there`);
has(lab, /<button class="del" title="Remove this file">×<\/button>/, "the Lab's own ×");

// ---- × and Clear all on each window's list, lifted out and run ----
function listOf(src, where, arr, remove) {
  return new Function("F2CFiles",
    `const ${arr} = []; let sel = -1; const picks = [];
     function pick(i) { sel = i; picks.push(i); }
     ${lift(src, remove, where)}
     ${lift(src, "clearAll", where)}
     return { list: ${arr}, picks, remove: ${remove}, clearAll,
              get sel() { return sel; }, set sel(v) { sel = v; } };`)(F);
}
for (const [src, where, arr, remove] of [[survey, "survey.html", "wells", "removeWell"],
                                         [geology, "geology.html", "reports", "removeReport"]]) {
  const t = listOf(src, where, arr, remove);
  t.list.push({ file: "a.pdf" }, { file: "b.csv" }, { file: "c.pdf" });
  t.sel = 2;
  t.remove(0);                                   // × on a file above the picked one
  assert.deepEqual(t.list.map(w => w.file), ["b.csv", "c.pdf"], `${where}: × takes out that file only`);
  assert.equal(t.sel, 1, `${where}: the picked file stays picked`);
  t.remove(1);                                   // × on the picked file
  assert.deepEqual(t.list.map(w => w.file), ["b.csv"], `${where}: the rest are kept`);
  assert.equal(t.sel, -1, `${where}: the open file out, nothing open (as the Lab)`);
  t.remove(5);                                   // a row that is gone already
  assert.equal(t.list.length, 1);
  t.list.push({ file: "d.pdf" });
  t.sel = 0;
  t.clearAll();
  assert.equal(t.list.length, 0, `${where}: Clear all empties the list`);
  assert.equal(t.sel, -1, `${where}: and nothing is open`);
}
// a file taken out while it is being read does not come back when its answer does
has(survey, /w\.busy = false;\s*if \(!wells\.includes\(w\)\) return;/);
has(geology, /r0\.busy = false;\s*if \(!reports\.includes\(r0\)\) return;/);

console.log("PASS: tool windows' Clear all, ×, Open PDF and PDF pane (toolfiles.js)");
