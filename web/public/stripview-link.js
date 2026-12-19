// StripView from the other views: is it here, open it, and keep it with the
// well section -- the same well, and one cursor between them.
//
// StripView (stripview.html) shows a well's original mud-log printout,
// stitched by the local FracView server (scripts/strips.py). The printouts are
// not public data and are never on the live site, so the buttons appear only
// where /api/strips/status answers -- a local server given the printouts.
//
//   StratumStrip.ready            Promise<boolean>: StripView is here
//   StratumStrip.button(wa, md?)  a "StripView ↗" button, shown once ready;
//                                 md: a number, or a function giving one
//   StratumStrip.open(wa, md?)    open (or bring forward) the StripView window,
//                                 wide and short across the foot of the screen
//   StratumStrip.at(wa, md)       the section's cursor is at this MD (null: off)
//   StratumStrip.well(wa)         the section now shows this well
//   StratumStrip.onStrip(fn)      fn(wa, md) when StripView's cursor moves (md null: off it)
//
// Messages on BroadcastChannel 'fracview-strip':
//   {type:'well', wa}                       a section loaded a well
//   {type:'cursor', from:'section'|'strip', wa, md}
(() => {
'use strict';
if (window.StratumStrip) return;
const ready = fetch('/api/strips/status').then(r => (r.ok ? r.json() : null)).then(d => !!(d && d.ok)).catch(() => false);
const ch = 'BroadcastChannel' in window ? new BroadcastChannel('fracview-strip') : null;
const NAME = 'stratum-strip';

function open(wa, md) {
  const q = new URLSearchParams({ wa });
  if (md != null && isFinite(md)) q.set('md', String(Math.round(md)));
  // across the foot of the screen: the strip runs left to right, as the section does
  const sw = (screen.availWidth || 1440), sh = (screen.availHeight || 900);
  const h = Math.max(360, Math.min(560, Math.round(sh * 0.42)));
  const w = window.open('stripview.html?' + q.toString(), NAME,
    `popup,width=${sw},height=${h},left=${screen.availLeft || 0},top=${(screen.availTop || 0) + sh - h}`);
  if (w) w.focus();
  return w;
}
let last = 0;
function at(wa, md) {
  if (!ch || !wa) return;
  const now = Date.now();
  if (md != null && now - last < 50) return;          // the cursor moves faster than a strip needs
  last = now;
  ch.postMessage({ type: 'cursor', from: 'section', wa, md: md == null || !isFinite(md) ? null : +md });
}
function well(wa) { if (ch && wa) ch.postMessage({ type: 'well', wa: String(wa) }); }
function onStrip(fn) {
  if (!ch) return;
  ch.addEventListener('message', e => {
    const d = e.data || {};
    if (d.type === 'cursor' && d.from === 'strip') fn(d.wa, d.md == null ? null : +d.md);
  });
}
function button(wa, md, cls) {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = cls || '';
  b.textContent = 'StripView ↗';
  b.title = 'The original mud-log printout, its pages stitched into one long strip, in a wide window that keeps with the well section (from this computer: the printouts are not on the live site)';
  b.hidden = true;
  ready.then(ok => { b.hidden = !ok; });
  b.addEventListener('click', () => open(wa, typeof md === 'function' ? md() : md));
  return b;
}
window.StratumStrip = { ready, open, at, well, onStrip, button };
})();
