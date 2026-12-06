// The printout under a WellSight log's curves, drawn in pieces ("tiles").
// Shared by the Lab's log pane, the stacked window (logstack.html) and the
// printout window (printout.html).
//
// The stitched printout is one long page; the app renders the piece a view
// needs at the scale it needs. Zooming used to grey it out: every step of
// the slider asked for a fresh set of tiles at its own scale, they queued
// behind each other, and nothing was drawn until they came. So:
//   - one picture of the whole printout comes first and is drawn under
//     everything, so a tile that is not here yet shows a softer copy, never
//     grey; when it is sharp enough for the view, no tiles are asked for;
//   - scales are rounded up to steps of a quarter-octave, so a small zoom
//     reuses the tiles it has, drawn a little smaller;
//   - at most three are fetched at once, and a tile no longer on screen is
//     dropped from the queue, so the scale the zoom stopped at comes first;
//   - a tile that fails is asked for again, after a pause.
"use strict";
function WsTiles(onload) {
  const tiles = new Map();
  const queue = [];
  const MAX_INFLIGHT = 3, KEEP = 48, OV_LEN = 6000, OV_W = 480;
  let inflight = 0;

  function pump() {
    while (inflight < MAX_INFLIGHT && queue.length) {
      const t = queue.shift();
      if (!t.want) { tiles.delete(t.key); continue; }
      inflight++;
      t.img.onload = () => { inflight--; t.ok = true; t.busy = false; onload(); pump(); };
      t.img.onerror = () => {
        inflight--; t.busy = false; t.failed = Date.now();
        pump(); setTimeout(onload, 3100);         // draw again; the next frame retries
      };
      t.busy = true;
      t.img.src = t.url;
    }
  }
  function get(key, url, front) {
    let t = tiles.get(key);
    if (t && t.failed && Date.now() - t.failed > 3000) { tiles.delete(key); t = null; }
    if (!t) {
      t = { key, url, img: new Image(), ok: false, busy: false, failed: 0, want: true };
      tiles.set(key, t);
      if (front) queue.unshift(t); else queue.push(t);
    }
    t.want = true;
    tiles.delete(key); tiles.set(key, t);            // most recently used last
    return t;
  }
  function trim() {
    if (tiles.size <= KEEP) return;
    for (const [k, t] of tiles) {
      if (tiles.size <= KEEP) break;
      if (!t.want && !t.busy) tiles.delete(k);
    }
  }
  // the scale a tile is fetched at: the next quarter-octave up
  function level(ppm) { return Math.pow(2, Math.ceil(Math.log2(Math.max(ppm, 0.05)) * 4 - 1e-9) / 4); }

  // o: { id, P, d0, d1, X(depth) -> x, top, h, pxPerM, dpr, w, across }
  //   P is the printout info; the band runs depth across from X(d0) to X(d1)
  //   and is h tall; w is the band's height in device pixels when the
  //   printout is stretched to it, else 0 (its own proportions). across is
  //   [x0, x1], the column of the printout to show (points across the
  //   strip); without it, the curve track.
  //   upright: depth runs down, as printed, from Y(d0) to Y(d1), the band h
  //   wide from left (Y and left in place of X and top).
  // A draw marks the tiles it needs and drops the rest from the queue, so
  // the bands of one frame go in one call: drawMany (the printout window's
  // rows); two draw() calls on one manager would undo each other.
  function draw(g, o) { drawMany(g, [o]); }
  function drawMany(g, list) {
    for (const t of tiles.values()) t.want = false;
    for (const o of list) {
      // clip: [x, y, w, h], the band's own box, so a tile that runs past
      // the band's ends (tiles are cut on their own grid) stays inside it
      if (!o.clip) { band(g, o); continue; }
      g.save(); g.beginPath(); g.rect(o.clip[0], o.clip[1], o.clip[2], o.clip[3]); g.clip();
      band(g, o);
      g.restore();
    }
    finish();
  }
  function band(g, o) {
    const P = o.P, top = P.top, bot = P.bottom;
    const a0 = Math.max(o.d0, top), b0 = Math.min(o.d1, bot);
    if (!(b0 > a0) || !(o.pxPerM > 0)) return;
    const part = o.across ? `&x0=${o.across[0]}&x1=${o.across[1]}` : "";
    const base = `/api/wellsight-strip?id=${encodeURIComponent(o.id)}${part}`;
    const rev = (P.file || "") + ":" + P.height_pt + ":" + (o.across ? o.across.join("-") : "c");
    // the whole printout, once: the long side at most OV_LEN pixels; a narrow
    // column needs fewer across
    const ovW = o.ovW || OV_W;
    const ovPpm = Math.min(400, OV_LEN / Math.max(1, bot - top));
    const ov = get(`${o.id}:${rev}:ov`, `${base}&d0=${top}&d1=${bot}&ppm=${ovPpm.toFixed(4)}&w=${ovW}`, true);
    // a picture covering depths a..b: as printed (upright), or turned a
    // quarter left, depth running across
    const blit = (img, a, b, sy0, sy1) => {
      g.save();
      if (o.upright) g.translate(o.left, o.Y(a));
      else { g.translate(o.X(a), o.top + o.h); g.rotate(-Math.PI / 2); }
      if (sy0 == null) g.drawImage(img, 0, 0, o.h, (b - a) * o.pxPerM);
      else g.drawImage(img, 0, sy0, img.naturalWidth, sy1 - sy0, 0, 0, o.h, (b - a) * o.pxPerM);
      g.restore();
    };
    if (ov.ok) {
      const H = ov.img.naturalHeight, f = d => (d - top) / (bot - top) * H;
      blit(ov.img, a0, b0, f(a0), f(b0));
    } else {
      g.fillStyle = "#f4f5f7";
      if (o.upright) g.fillRect(o.left, o.Y(a0), o.h, (b0 - a0) * o.pxPerM);
      else g.fillRect(o.X(a0), o.top, (b0 - a0) * o.pxPerM, o.h);
    }
    const ppmDev = o.pxPerM * o.dpr;
    const acrossDev = o.w || o.h * o.dpr;
    // sharp enough already: no tiles
    if (ov.ok && ppmDev <= ovPpm * 1.05 && acrossDev <= ovW * 1.05) return;
    const L = level(ppmDev);
    const T = 1024 / L;                                   // metres per tile, ~1024 px long
    const wq = o.w ? `&w=${Math.round(o.w)}` : "";
    for (let k = Math.floor((a0 - top) / T); top + k * T < b0; k++) {
      const a = top + k * T, b = Math.min(a + T, bot);
      const t = get(`${o.id}:${rev}:${L}:${o.w || 0}:${k}`,
                    `${base}&d0=${a.toFixed(3)}&d1=${b.toFixed(3)}&ppm=${L.toFixed(4)}${wq}`);
      if (t.ok) blit(t.img, a, b);
    }
  }
  function finish() {
    // queued tiles nobody wants any more go; the rest are fetched in order
    for (let i = queue.length - 1; i >= 0; i--)
      if (!queue[i].want) { tiles.delete(queue[i].key); queue.splice(i, 1); }
    trim();
    pump();
  }
  return { draw, drawMany };
}
