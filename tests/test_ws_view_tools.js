// The Lab's WellSight view tools: a curve's printed scale for the Scales
// panel, and a note's text wrapped to its box.
//
//   node tests/test_ws_view_tools.js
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
eval(lift("wsPrinted"));
eval(lift("wsWrapText"));

let pass = 0, fail = 0;
function eq(got, want, what) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g === w) { pass++; return; }
  fail++;
  console.log(`FAIL ${what}\n  got:  ${g}\n  want: ${w}`);
}

// the printed scale, low end first, whichever way it is printed
eq(wsPrinted({ scale: [[810, 50, 150]] }), [50, 150], "a gamma printed 50 to 150");
eq(wsPrinted({ scale: [[null, 10, 0]] }), [0, 10], "a ROP printed 10 to 0: low end first");
eq(wsPrinted({ scale: [[null, 5, 5], [1200, 0, 2000]] }), [0, 2000], "a scale of no width is passed over");
eq(wsPrinted({ scale: null }), null, "no printed scale: none");
eq(wsPrinted({}), null, "no scale at all: none");

// a note wrapped to its box (a stand-in for the canvas: 6 px a letter)
const g = { measureText: t => ({ width: t.length * 6 }) };
eq(wsWrapText(g, "Gas detector out from 1200 m", 100), ["Gas detector out", "from 1200 m"], "words wrap at the box's width");
eq(wsWrapText(g, "one\ntwo", 100), ["one", "two"], "a new line the writer typed is kept");
eq(wsWrapText(g, "Supercalifragilistic", 30), ["Supercalifragilistic"], "a word longer than the box stays whole");

console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
