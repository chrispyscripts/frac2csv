// The printout window (printout.html): the stitched printout in a window of
// its own, as one straight run, stacked in rows that fit the window, or
// depth down beside a bigger window; and the tile drawing it shares with
// the Lab (wstiles.js).
//
//   node tests/test_printout_window.js
const fs = require("fs");
const path = require("path");
const P = f => path.join(__dirname, "..", "lab", "public", f);
const page = fs.readFileSync(P("printout.html"), "utf8");
const lab = fs.readFileSync(P("index.html"), "utf8");

function lift(src, name) {
  const at = src.indexOf("function " + name + "(");
  if (at < 0) throw new Error(`${name} is gone`);
  let d = 0;
  for (let i = src.indexOf("{", at); i < src.length; i++) {
    if (src[i] === "{") d++; else if (src[i] === "}" && --d === 0) return src.slice(at, i + 1);
  }
}
const W = new Function(["acrossOf", "stackRows", "stackFitK", "dockRect", "gridStep"]
  .map(n => lift(page, n)).join("\n") + "\nreturn { acrossOf, stackRows, stackFitK, dockRect, gridStep };")();

let pass = 0, fail = 0;
function ok(cond, what) { if (cond) pass++; else { fail++; console.log("FAIL " + what); } }
function eq(got, want, what) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g === w) { pass++; return; }
  fail++;
  console.log(`FAIL ${what}\n  got:  ${g}\n  want: ${w}`);
}

// ---- which columns: the whole printout, or the curve track ----
const info = { top: 1000, bottom: 2500, pt_per_m: 11.811, width_pt: 140, full_width_pt: 576,
               curves_pt: [210.5, 350.5] };
eq(W.acrossOf(info, "all"), [0, 576], "the whole printout: every track");
eq(W.acrossOf(info, "curves"), [210.5, 350.5], "the curve track alone");
eq(W.acrossOf({ ...info, curves_pt: null, full_width_pt: undefined, width_pt: 500 }, "curves"), [0, 500],
   "no curve track found: the whole strip");

// ---- stacked: rows as wide as the window ----
{
  const r = W.stackRows(1500, 11.811, 0.5, 1000);       // 5.9 px a metre: 169.3 m a row
  ok(Math.abs(r.perRow - 1000 / (0.5 * 11.811)) < 1e-9, "a row holds its width in metres");
  eq(r.n, 9, "1500 m in rows of 169.3 m: nine rows");
  eq(W.stackRows(100, 10, 1, 1000).n, 1, "a log shorter than a row: one row");
  eq(W.stackRows(100, 10, 1, 500).n, 2, "exactly two rows long: two rows, not three");
}
{
  // Fit: the closest zoom at which every row is in the window
  const len = 1500, ptm = 11.811, wpt = 576, row = 1368, H = 800, R = 24, G = 14, PAD = 16;
  const need = k => PAD + W.stackRows(len, ptm, k, row).n * (R + wpt * k + G);
  const k = W.stackFitK(len, ptm, wpt, row, H, R, G, PAD);
  ok(need(k) <= H, `fitted rows fit the window (${need(k).toFixed(1)} <= ${H})`);
  ok(need(k * 1.02) > H, "and 2% closer they would not");
  // a short log in a wide, low window: one row, as tall as the window
  const k1 = W.stackFitK(50, ptm, 140, 1368, 300, R, G, PAD);
  eq(W.stackRows(50, ptm, k1, 1368).n, 1, "a short log fitted: one row");
  ok(Math.abs(PAD + R + 140 * k1 + G - 300) < 0.5, "the one row fills the window's height");
  // in a tall window the same log goes closer in two rows than it could in one
  const k2 = W.stackFitK(50, ptm, 140, 1368, 800, R, G, PAD);
  eq(W.stackRows(50, ptm, k2, 1368).n, 2, "a tall window: two rows, closer");
  ok(k2 > 1368 / (50 * ptm), "closer than the one row that holds it all");
}

// ---- vertical: down the side of the screen away from the Lab ----
{
  const scr = { availLeft: 0, availTop: 25, availWidth: 1920, availHeight: 1055 };
  eq(W.dockRect(scr, 0, 1000, 700, ""), { x: 1220, y: 25, w: 700, h: 1055, side: "right" },
     "the Lab on the left: down the right side");
  eq(W.dockRect(scr, 1000, 900, 700, "").side, "left", "the Lab on the right: down the left side");
  eq(W.dockRect(scr, 0, 1920, 700, "").side, "right", "the Lab fills the screen: the right side");
  eq(W.dockRect(scr, 0, 1000, 700, "left").x, 0, "asked for the left: the left");
  eq(W.dockRect(scr, 0, 1000, 5000, "").w, 768, "at most 40% of the screen wide");
  eq(W.dockRect(scr, 0, 1000, 100, "").w, 320, "at least 320 wide");
  const two = { availLeft: 1920, availTop: 0, availWidth: 2560, availHeight: 1400 };
  eq(W.dockRect(two, 1920, 1200, 600, ""), { x: 3880, y: 0, w: 600, h: 1400, side: "right" },
     "a second screen: its own left edge");
}

// ---- rulers ----
eq(W.gridStep(15.75, 64), 5, "printed size, 1:240: a label every 5 m");
eq(W.gridStep(0.5, 64), 200, "far out: every 200 m");

// ---- the tiles: an upright band, and each band kept to its box ----
{
  global.Image = function () { this.naturalWidth = 0; this.naturalHeight = 0; };
  eval(fs.readFileSync(P("wstiles.js"), "utf8").replace('"use strict";', ""));
  const calls = [];
  const g = new Proxy({}, { get: (t, k) => k === "fillStyle" ? "" : (...a) => calls.push([k, ...a]),
                            set: () => true });
  const T = WsTiles(() => {});
  const Pi = { top: 1000, bottom: 1100, file: "x", height_pt: 1181 };
  T.drawMany(g, [
    { id: "a", P: Pi, d0: 1000, d1: 1050, pxPerM: 2, dpr: 1, w: 0, across: [0, 576], h: 300,
      upright: true, left: 56, Y: d => 16 + (d - 1000) * 2, clip: [56, 16, 300, 200] },
    { id: "a", P: Pi, d0: 1050, d1: 1100, pxPerM: 2, dpr: 1, w: 0, across: [0, 576], h: 300,
      X: d => 16 + (d - 1050) * 2, top: 400 },
  ]);
  const fills = calls.filter(c => c[0] === "fillRect");
  eq(fills[0], ["fillRect", 56, 16, 300, 100], "upright: the band is h wide, depth down from Y(d0)");
  eq(fills[1], ["fillRect", 16, 400, 100, 300], "turned: depth across from X(d0), h tall");
  eq(calls.filter(c => c[0] === "rect"), [["rect", 56, 16, 300, 200]], "the clipped band is clipped to its box");
  eq(calls.filter(c => c[0] === "rotate").length, 0, "nothing turned while no picture has come");
  ok(typeof T.draw === "function", "draw() is still there for the Lab and the stacked window");
}

// ---- the Lab opens it and keeps it on the log it shows ----
ok(/id="wsprintwin"[^>]*>Printout ↗<\/button>/.test(lab), "a Printout ↗ button by the printed log");
ok(lab.includes('window.open("printout.html?id=" + encodeURIComponent(wsv.id),\n                           winName("printout")'),
   "it opens printout.html as one Lab's own window");
ok(/\$\("wsprintwin"\)\.hidden = !has;/.test(lab), "shown only when there is a printout");
ok(/d\.type === "printout:ready"/.test(lab) && /d\.type === "printout:nav"/.test(lab),
   "the window's ready and arrow-key messages are heard");
ok(/wsStackPost\(\);\n  wsPrintPost\(\);/.test(lab), "told about each log the Lab shows");
ok(page.includes('"printout:show"') && page.includes('"printout:ready"') && page.includes('"printout:nav"'),
   "the window speaks the same messages");
for (const v of ["run", "stack", "vertical"])
  ok(page.includes(`data-v="${v}"`), `the ${v} view has its button`);

console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
