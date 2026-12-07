"""Frac2CSV auto-calibrating raster mode.

Extracts time-series curves from scanned/unknown-template chart images with
no manual configuration, when the chart follows the common industry layout:
a rectangular plot area, colored series curves, color-matched numeric tick
columns left of the plot, and time labels (HH:MM:SS or minutes) underneath.

Requires the tesseract OCR binary. Techniques (validated on scanned PSC
charts, 74% page yield): frame from long dark-line runs, tick numbers
assigned to series by pixel color, RANSAC calibration that tolerates heavy
OCR noise, midnight-unwrapped time axis.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import difflib
import math
import numpy as np

import curve_trace as ct

HUE_NAMES = ["red", "orange", "yellow", "green", "cyan", "blue", "purple", "magenta"]
# how far a faint pixel must stay clear of crimson ink to count as orange —
# see hue_masks
HALO_PX = 3
HUE_HEX = {"red": "#c8372d", "orange": "#d07a1f", "yellow": "#a89a17",
           "green": "#1e7a34", "cyan": "#118a8a", "blue": "#1d5bd8",
           "purple": "#6d3bb0", "magenta": "#b0329b"}

# How much taller than the pen a column's ink must be before it is read as a
# SWEPT column — one where the curve moved through a range inside that column —
# and reported at the end of the run rather than its middle. See
# curve_positions. Lower keeps more detail; the reducer never invents a value,
# because both ends of a run are ink the page actually printed, so the cost of
# lowering it is only that a heavy flat line reports alternate edges of its own
# pen. The client's instruction is explicit: less smooth the better.
SWEPT_FACTOR = 1.4

# How many consecutive columns of ink must sit on the frame's top edge before
# the trace is treated as CLIPPED there rather than as a peak touching its
# axis. See the edge_blank block in curve_positions.
EDGE_RUN = 4

# How far off a rolling median of its own trace a column may read, as a
# fraction of the plot height, and how tall its run may be, before it is
# blanked as a stray rather than kept as a near-vertical move. These were
# curve_positions' spike_tol/spike_run defaults and still are; they are named
# here because hal1 re-applies the SAME test to a track its own orphan pass
# has cleaned, and a second copy of the numbers would be a second thing to
# keep in step. See the spike block in curve_positions and hal1._drop_strays.
SPIKE_TOL = 0.12
SPIKE_RUN = 8


def tesseract_path():
    """Locate tesseract: bundled (PyInstaller) first, then PATH."""
    if getattr(sys, "_MEIPASS", None):
        cand = os.path.join(sys._MEIPASS, "tesseract", "tesseract.exe")
        if os.path.exists(cand):
            return cand
    return shutil.which("tesseract")


def _tess_env(binpath):
    env = os.environ.copy()
    d = os.path.join(os.path.dirname(binpath), "tessdata")
    if os.path.isdir(d):
        env["TESSDATA_PREFIX"] = d
    # Tesseract links OpenMP and takes one thread per core unless told not to.
    # On ONE page that is a loss, not a win: the app OCRs a page at a time
    # (the GUI runs extraction in a single worker thread), so the threads
    # contend for one page's work and the setup costs more than it saves.
    # Measured on this corpus: 9.9s to 9.0s over six pages from three vendors,
    # with the reading BIT-IDENTICAL — same words, same boxes, same SHA1.
    #
    # It matters much more when several pages are read at once, which is what
    # the validation sweeps do: N workers each spawning a ten-thread tesseract
    # on a ten-core machine drove the load average to 276 and everything
    # crawled. Whole documents now go through OCR — Halliburton textless,
    # Liberty outlined, IFS v6, CalFrac MView — so this is on the hot path.
    #
    # setdefault, so anyone who has deliberately set it keeps their value.
    env.setdefault("OMP_THREAD_LIMIT", "1")
    return env


def available():
    return tesseract_path() is not None


# ---------- color discovery ----------

def _grow(mask, k):
    """Spread a boolean mask k pixels in every direction."""
    out = mask
    for _ in range(k):
        o = out.copy()
        o[1:] |= out[:-1]
        o[:-1] |= out[1:]
        o[:, 1:] |= out[:, :-1]
        o[:, :-1] |= out[:, 1:]
        out = o
    return out


def _faint_orange(r, g, b, sat, s_min, red):
    """Orange ink too faint for the absolute red/orange margin to see.

    hue_masks splits warm ink on `g > b + m3`, an ABSOLUTE margin, and printed
    ink fades. On 01396 p292 (STEP, Btm Prop Conc) a third of the trace runs at
    saturation 30-60, where genuine orange pixels — (205,174,146), (194,159,132),
    (167,118,92) — carry g only 27-28 above b, land under m3 = 31.5 and are
    filed as RED. Over that file's 112 charts the channel's ink covered a median
    52% of the plot columns, against 93% for the green Prop Conc beside it.

    The hue itself does not fade; only its amplitude does. Blending ink toward
    white scales (g-b) and (r-b) by the same factor, so their RATIO is what
    survives: measured on that page, orange holds (g-b)/(r-b) at 0.46-0.68 in
    every saturation band while crimson sits at -0.45..+0.06. A 0.30 cut
    separates them at any strength, where a fixed 31.5 only works while the ink
    is strong. The upper bound keeps yellow-ish ink (g approaching r) out, which
    is what the r > g + m1 term used to do.

    The ratio alone is not enough. A crimson stroke on a JPEG-compressed scan
    is fringed with tan — (255,229,214) sits one pixel from (228,29,41) — which
    reads as orange by hue and by ratio. One such pixel in a column with no
    other ink would put a Btm Prop Conc reading on the Treating Pressure trace,
    which is worse than the gap it fills, so faint ink within HALO_PX of crimson
    is not eligible. Measured on 16 charts of 01396: without that guard 292
    recovered columns land on the pressure trace, with it 5.

    The result is ADDED to "orange" and NOT removed from "red". hal1 splits
    crimson from chocolate inside the red family itself (b >= g for Treating
    Pressure, g > b + 15 for Slurry Prop Conc); moving the chocolate out would
    empty Halliburton's concentration channel. Red is left bit-for-bit as it
    was and the two families simply overlap in the faint band.
    """
    gb = g - b
    rb = r - b
    # b <= g < r, so rb is this pixel's saturation and gb its position along
    # the ramp from blue to red — the hue, expressed without a division.
    warm = (sat > s_min) & (r > g) & (g >= b)
    hue = warm & (gb * 100 > 30 * rb) & (gb * 100 < 78 * rb)
    crimson = red & (gb * 100 <= 30 * rb)
    return hue & ~_grow(crimson, HALO_PX)


def hue_masks(img):
    """Series colors as broad families. Scans smear hue badly (a series'
    digits and curve can sit 60 deg apart), so tight clustering separates a
    series from its own tick numbers; broad channel-dominance rules keep
    them together. Validated on scanned PSC charts.

    The cut-offs adapt to how saturated the page actually is. They were fixed
    at sat>60 with 40-point channel margins, which suits a vivid scan but not
    a faded one: on 00273 the tick ink peaks at saturation 66 and averages 30,
    so 3 pixels out of 1736 qualified, no family was found, no ticks were
    assigned to any series, and the file reported no extractable data. The
    reference page (00183) sits at saturation 255 and is unaffected.
    """
    r = img[..., 0].astype(int); g = img[..., 1].astype(int); b = img[..., 2].astype(int)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    sat = mx - mn
    # how colourful is the ink on this page? measure only non-white pixels, so
    # the white background does not drag the estimate down
    ink = (r + g + b) < 600
    strength = float(np.percentile(sat[ink], 90)) if ink.any() else 255.0
    k = min(1.0, max(0.28, strength / 255.0))
    s_min = max(16.0, 60.0 * k)          # saturation floor
    m1 = max(12.0, 40.0 * k)             # dominant-channel margin
    m2 = max(14.0, 45.0 * k)
    m3 = max(16.0, 60.0 * k)
    m4 = max(10.0, 35.0 * k)             # cyan's green/blue closeness
    m5 = max(9.0, 30.0 * k)
    m6 = max(6.0, 20.0 * k)
    # rules validated on scanned/rendered charts; red vs orange split on the
    # green channel (orange carries mid green, true red does not)
    families = {
        "red":     (sat > s_min) & (r > g + m1) & (r > b + m1) & (g < b + m3),
        "orange":  (sat > s_min) & (r > g + m1) & (r > b + m2) & (g > b + m3),
        "green":   (sat > s_min * 0.83) & (g > r + m5) & (g > b + m6),
        "magenta": (sat > s_min) & (r > g + m1) & (b > g + m1),
        "blue":    (sat > s_min) & (b > g + m1) & (b > r + m1),
        "cyan":    (sat > s_min) & (g > r + m1) & (b > r + m1) & (np.abs(g - b) < m4),
    }
    families["green"] = families["green"] & ~families["cyan"]
    min_px = max(400, img.shape[0] * img.shape[1] // 5000)
    # The faint pass only COMPLETES an orange series this page already shows;
    # it never introduces one, and it may not become most of one. STEP's
    # chemical chart draws its additives in a tan the faint rule reads as
    # orange — 01396 p340 "Secure BIO 108 (L/m3)" at 0.09 — and step1 maps
    # orange to Btm Prop Conc, so an additive trace would ship as a proppant
    # concentration in kg/m3. Two conditions keep the recovery on the curves it
    # was measured on: the strict rule must already have found a family here,
    # and the recovery may not add more than 1.5x the ink that family holds.
    # Across the 182 STEP surface charts of six files the faint pass takes
    # orange to 1.01-2.46x its original size; on the five chemical charts that
    # carry any orange at all it takes it to 2.97-7.30x, because there it is
    # drawing a curve rather than filling the gaps in one.
    base_px = int(families["orange"].sum())
    if base_px >= min_px:
        add = (_faint_orange(r, g, b, sat, s_min, families["red"])
               & ~families["orange"])
        if int(add.sum()) <= 1.5 * base_px:
            families["orange"] = families["orange"] | add
    return {k2: m for k2, m in families.items() if m.sum() >= min_px}


# ---------- geometry ----------

def _max_run(v):
    best = cur = 0
    for x in v:
        cur = cur + 1 if x else 0
        if cur > best:
            best = cur
    return best


def find_plot_area(img, masks):
    H, W, _ = img.shape
    dark = img.sum(axis=2) < 430
    any_series = np.zeros((H, W), bool)
    for m in masks.values():
        any_series |= m
    ys, xs = np.where(any_series)
    if len(xs) < 500:
        raise ValueError("no series curves found")
    x_med, y_med = int(np.median(xs)), int(np.median(ys))
    v_lines = [x for x in range(W)
               if dark[:, x].sum() > 0.3 * H and _max_run(dark[:, x]) > 0.25 * H]
    h_lines = [y for y in range(H)
               if dark[y, :].sum() > 0.3 * W and _max_run(dark[y, :]) > 0.25 * W]
    left = [x for x in v_lines if x < x_med - 200]
    right = [x for x in v_lines if x > x_med + 200]
    top = [y for y in h_lines if y < y_med - 150]
    sx0, sx1 = np.percentile(xs, [1, 99.5]).astype(int)
    sy0, sy1 = np.percentile(ys, [1, 99.5]).astype(int)
    x0 = max(left) if left else sx0
    x1 = min(right) if right else sx1
    y0 = max(top) if top else sy0
    y1 = None
    for y in range(y_med + 150, H - 40):
        row = dark[y, x0:x1]
        if row.mean() > 0.10 and _max_run(row) < 100:
            y1 = y - 6
            break
    if y1 is None:
        bot = [y for y in h_lines if y > y_med + 150]
        y1 = min(bot) if bot else sy1
    if x1 - x0 < 400 or y1 - y0 < 250:
        raise ValueError("no plausible plot frame")
    return int(x0), int(y0), int(x1), int(y1)


# ---------- OCR ----------

def ocr_boxes(img_arr, psm=6, whitelist="0123456789:.-"):
    """Tesseract's TSV for one image -> one dict per word.

    Keys: text, x0/y0/x1/y1 (pixels in `img_arr`), conf (0-100), and the
    block/par/line triple tesseract groups by — which is what lets a caller
    rebuild whole LINES. A legend entry has to be matched to its swatch as
    one label, not as the four separate words it OCRs into.

    An empty whitelist means "no restriction", which is what full-page label
    OCR wants; the numeric callers pass their own.
    """
    binpath = tesseract_path()
    if binpath is None:
        return []
    from PIL import Image
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        Image.fromarray(img_arr.astype(np.uint8)).save(f.name)
        path = f.name
    cmd = [binpath, path, "stdout", "--psm", str(psm)]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    cmd.append("tsv")
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120,
            # Tesseract writes UTF-8. Without saying so, Python decodes with
            # the locale codepage (cp1252 on a Canadian Windows box) and a
            # single stray byte raises UnicodeDecodeError inside the worker
            # thread, losing the whole page silently.
            encoding="utf-8", errors="replace",
            env=_tess_env(binpath)).stdout
    finally:
        os.unlink(path)
    words = []
    for line in out.splitlines()[1:]:
        p = line.split("\t")
        if len(p) >= 12 and p[11].strip():
            try:
                blk, par, ln = int(p[2]), int(p[3]), int(p[4])
                x, y, w, h = int(p[6]), int(p[7]), int(p[8]), int(p[9])
                conf = float(p[10])
            except ValueError:
                continue
            words.append({"text": p[11].strip(), "x0": x, "y0": y,
                          "x1": x + w, "y1": y + h, "conf": conf,
                          "line": (blk, par, ln)})
    return words


def ocr_words(img_arr, psm=6, whitelist="0123456789:.-"):
    """[(text, centre_x, centre_y)] — the long-standing shape."""
    return [(w["text"], (w["x0"] + w["x1"]) / 2, (w["y0"] + w["y1"]) / 2)
            for w in ocr_boxes(img_arr, psm=psm, whitelist=whitelist)]


def fit_ticks(pts, min_inliers=5):
    """RANSAC linear fit value = a + b*coord; tolerates heavy OCR junk."""
    if len(pts) < 4:
        return None
    vals = np.array([p[0] for p in pts], float)
    coords = np.array([p[1] for p in pts], float)
    n = len(pts)
    best = (0, None)
    for i in range(n):
        for j in range(i + 1, n):
            dc = coords[j] - coords[i]
            if abs(dc) < 60 or vals[i] == vals[j]:
                continue
            b = (vals[j] - vals[i]) / dc
            a = vals[i] - b * coords[i]
            tol = max(abs(b) * 20, (vals.max() - vals.min()) * 0.015 + 1e-9)
            inl = np.abs(a + b * coords - vals) < tol
            if inl.sum() > best[0]:
                best = (int(inl.sum()), inl)
    if best[1] is None or best[0] < min_inliers:
        return None
    inl = best[1]
    A = np.vstack([np.ones(inl.sum()), coords[inl]]).T
    (a, b), *_ = np.linalg.lstsq(A, vals[inl], rcond=None)
    if abs(b) < 1e-12:
        return None
    return (float(a), float(b), int(inl.sum()))


def _hue(rgb):
    import colorsys
    r, g, b = (float(c) / 255.0 for c in rgb)
    return colorsys.rgb_to_hsv(r, g, b)[0] * 360.0


def _pen_hues(img, masks):
    """Each family's pen colour as a hue (degrees): the median of its most
    saturated pixels on the page."""
    out = {}
    a = np.asarray(img)
    for k, m in masks.items():
        px = a[m]
        if len(px) < 50:
            continue
        sat = px.max(axis=1) - px.min(axis=1)
        px = px[sat >= np.percentile(sat, 70)]
        out[k] = _hue(np.median(px, axis=0))
    return out


def _nearest_pen_family(label_img, masks, pen_hue, exclude=(), margin=8.0):
    """The family whose pen hue is nearest the label's own saturated ink, if
    it beats every excluded family by `margin` degrees; else None."""
    px = np.asarray(label_img).reshape(-1, 3).astype(float)
    sat = px.max(axis=1) - px.min(axis=1)
    px = px[sat >= 60]
    if len(px) < 8 or not pen_hue:
        return None
    h = _hue(np.median(px, axis=0))
    dist = {k: min(abs(h - v), 360.0 - abs(h - v)) for k, v in pen_hue.items()}
    free = [k for k in dist if k not in exclude]
    if not free:
        return None
    best = min(free, key=dist.get)
    held = [dist[k] for k in exclude if k in dist]
    if held and dist[best] + margin > min(held):
        return None
    return best


def _label_pen(label_img, palette):
    """The pen (`palette`: {key: rgb}) a tick label is printed in -> key, or
    None: the median of the label's inkiest third, nearest pen, and within
    half the way from that pen to white. The text is rendered with colour
    fringes — a dark green (0,128,64) label on 00278 p52 carries (32,176,208)
    and (240,224,176) at its glyph edges — so counting a pen's pixels around
    it handed green's labels to the blue and the orange pens."""
    px = np.asarray(label_img).reshape(-1, 3).astype(float)
    ink = ((px - 255.0) ** 2).sum(axis=1)
    chroma = px.max(axis=1) - px.min(axis=1)
    sel = chroma >= 40
    if int(sel.sum()) < 8:
        return None
    px, ink = px[sel], ink[sel]
    core = np.median(px[ink >= np.percentile(ink, 67)], axis=0)
    best = min(palette, key=lambda k: float(((core - palette[k]) ** 2).sum()))
    rgb = np.asarray(palette[best], float)
    if float(((core - rgb) ** 2).sum()) > 0.25 * float(((rgb - 255.0) ** 2).sum()):
        return None
    return best


def _tick_value(text):
    """One OCR'd tick label -> its value as a string, or None.

    A ladder never prints a leading zero; a lost decimal point does. 00278
    p60's maroon 1.0 .. 0.0 read "10", "08", "06", "04", "0.2", "0.0" and
    fitted 0..10, Econo at 3.1 L/m3 where the page draws 0.31. Put back,
    five labels fit 0..1 and the "10" is an outlier _repaired_ladder mends."""
    t = text.replace(",", "").strip("-.")
    if not re.fullmatch(r"\d+(\.\d+)?", t):
        return None
    if re.fullmatch(r"0\d+", t):
        t = t[0] + "." + t[1:]
    return t


def ocr_tick_strip(img, masks, xa, xb, out=None, in_strip=False, rows=None,
                   palette=None):
    """OCR a vertical tick-label strip; assign numbers to series by color.

    palette ({key: rgb}, the pens of `masks`): a label goes to the pen its
    own core is printed in (_label_pen) rather than to the mask with the
    most pixels round it.

    in_strip=True counts a label's colour inside the strip only. The window
    reaches 40 px either side of the label, and for a label printed just
    right of the frame that is 40 px of PLOT: on 00208 p24 the green pen's
    spikes at the chart's right edge outweighed the dark red of the Aqucar
    ladder beside them, its 0.375 / 0.25 / 0.125 / 0.0 were handed to green,
    and Aqucar 742 Conc was dropped as "axis ticks unreadable" (stages 3 and
    4). Off by default: only the STEP reader has been measured with it."""
    from PIL import Image
    xa = max(0, xa)
    strip = img[:, xa:xb]
    if out is None:
        out = {k: [] for k in masks}
    if strip.size == 0:
        return out
    SCALE = 3
    # (in_strip) the families that already have a ladder of their own in a
    # strip read before this one
    # (rows: the chart's own rows — the strip runs the page's whole height,
    # and the chart above's pressure ladder is no ladder of this one's)
    ra, rb = rows if rows else (-1e9, 1e9)

    def ladder(pts):
        # a ladder, not three stray labels: on 00272 p32 the brown Clean Rate
        # labels 10 / 4 / 4 counted red and made red "laddered", and the real
        # red Aqucar labels went to orange
        own = [p for p in pts if p[2] and ra <= p[1] <= rb]
        if len(own) < 3:
            return False
        fit = _fit_ticks_guarded(own)
        return bool(fit) and _ladder_inliers([(v, y) for v, y, _s in own], fit) >= 3
    laddered = ({k for k, pts in out.items() if ladder(pts)} if in_strip else set())
    pen_hue = _pen_hues(img, masks) if laddered else {}
    pil = Image.fromarray(strip.astype(np.uint8))
    pil = pil.resize((pil.width * SCALE, pil.height * SCALE), Image.LANCZOS)
    words = ocr_words(np.array(pil).astype(int), psm=6, whitelist="0123456789.-")
    for text, cx, cy in words:
        t = _tick_value(text)
        if t is None:
            continue
        px, py = int(cx / SCALE) + xa, int(cy / SCALE)
        y0, y1 = max(0, py - 12), py + 13
        x0, x1 = max(0, px - 40), px + 41
        if in_strip:
            x0, x1 = max(x0, xa), min(x1, xb)
        if palette:
            k = _label_pen(img[max(0, py - 5):py + 6,
                               max(x0, px - 20):min(x1, px + 21)], palette)
            # a label no pen owns is kept aside, under "?": a ladder of
            # them is a pen the palette lacks (step1._read_by_legend)
            out.setdefault(k if k is not None else "?", []).append((float(t), py, True))
            continue
        counts = {k: int(m[y0:y1, x0:x1].sum()) for k, m in masks.items()}
        bestk = max(counts, key=counts.get)
        twin = {"cyan": "green", "red": "orange"}.get(bestk)
        if (in_strip and twin and bestk in laddered
                and twin not in laddered and counts.get(twin, 0) > 30
                and counts[twin] >= 0.4 * counts[bestk]):
            # Cyan, whose ladder is on the other side of the plot, has no
            # second one here: 00247 p23's DARK green Prop Conc labels are
            # teal enough at their edges to count as cyan, whose 0..16 rate
            # ladder is on the left, and Prop Conc was dropped as "axis ticks
            # unreadable". Red likewise: 00278's light orange Btm Prop Conc
            # labels count as red, whose pressure ladder is on the left, on
            # pages where the red family's own ink is orange-ish too and hue
            # cannot tell them apart (p53, p55-p59). Only these pairs, and
            # only beside a ladder in THIS chart's rows (see `rows`).
            bestk = twin
        elif in_strip and bestk in laddered:
            # The same for any family laddered on the other side, decided by
            # the label's own hue against the pens': 00278's light orange Btm
            # Prop Conc labels, (218,148,119), fall in the RED family, whose
            # 0..100 pressure ladder is on the left, and Btm Prop Conc was
            # dropped from every surface chart. The label goes to the family
            # whose pen it is nearest in hue, if that is clearly not bestk's.
            near = _nearest_pen_family(img[y0:y1, x0:x1], masks, pen_hue,
                                       exclude=laddered)
            if near and counts.get(near, 0) >= 10:
                bestk = near
        if counts[bestk] > 30 or (bestk != max(counts, key=counts.get)
                                  and counts[bestk] >= 10):
            out[bestk].append((float(t), py, True))
            # ambiguous color (scan fringe): runner-up gets a borrowed vote
            for k, c in counts.items():
                if k != bestk and c > 30 and c >= 0.4 * counts[bestk]:
                    out[k].append((float(t), py, False))
    return out


def ocr_left_ticks(img, masks, x_hi):
    return ocr_tick_strip(img, masks, 0, x_hi)


def snap_axis(top, bot, tick_vals=None, tol_frac=0.03):
    """Pull fitted frame-edge values onto round numbers.

    Scanned charts print round axis bounds sitting on the frame edges. The fit
    is built from OCR'd label centroids, which sit a little off their tick, so
    it lands near-but-not-on those bounds — measured 0.6-2.0% against a page
    read by eye, an error that otherwise rides into the exported values.

    Deliberately does NOT use the tick values to infer a step: that strip
    carries junk (a dropped decimal turns "12.00" into 1200, and a neighbouring
    scale bleeds in), which made a true step of 12 estimate as 36. The span
    alone gives a reliable unit, and a bound is only moved when it is already
    within `tol_frac` of a round multiple.

    -> (top, bot, snapped_bool)
    """
    span = abs(top - bot)
    if not np.isfinite(span) or span <= 0:
        return top, bot, False
    base = 10.0 ** math.floor(math.log10(span))
    tol = tol_frac * span
    # Coarsest grid first, so a 0..60 axis snaps on tens rather than being
    # dragged onto a finer multiple. Axis bounds are not always a power of ten
    # — STEP prints rate as 0..16 — so step down to halves, fifths and tenths
    # before giving up. Both bounds must fit the SAME grid or the axis is left
    # alone; snapping one end only would skew the scale.
    for mult in (1.0, 0.5, 0.2, 0.1):
        unit = base * mult
        t2 = round(top / unit) * unit
        b2 = round(bot / unit) * unit
        if abs(top - t2) <= tol and abs(bot - b2) <= tol and t2 != b2:
            return t2, b2, (t2 != top or b2 != bot)
    return top, bot, False


def printed_bounds(pts, a, b, y0, y1, tol=0.06):
    """The axis's printed end labels, when they sit on the frame edges.

    -> (value at y0, value at y1), or None.

    A chart that stacks several axes' labels at each gridline prints them one
    above another, centred on the line: 00248's offset chart puts four at
    every gridline (Surface Pressure's red 80.00 over two black 30.00s over a
    green 30.00), so a colour's labels sit up to 30 px off their gridlines —
    every one of them, by the same amount. A fit through their centroids is
    then right in slope and shifted as a whole: red read 3.1 MPa low at the
    frame's top, and snap_axis, finding that too far from 80 to snap on tens,
    snapped it on fives to 75..-5 instead.

    But the printed labels themselves say where the axis ends, and on these
    charts the top and bottom labels name the frame's top and bottom edges.
    So where the fit puts the lowest and highest labels it explains within a
    few percent of the two edges — closer than half a tick step, so an axis
    whose last label stops a tick short of the frame is left alone — those
    labels ARE the edges.
    """
    top, bot = a + b * y0, a + b * y1
    span = abs(top - bot)
    if not np.isfinite(span) or span <= 0:
        return None
    vals = sorted({float(v) for v, y, st in pts
                   if st and abs(a + b * y - v) <= 0.04 * span})
    if len(vals) < 3:
        return None
    step = float(np.median(np.diff(vals)))
    lim = min(tol * span, 0.45 * step)
    want_top, want_bot = ((vals[-1], vals[0]) if top > bot
                          else (vals[0], vals[-1]))
    if abs(top - want_top) <= lim and abs(bot - want_bot) <= lim:
        return want_top, want_bot
    return None


def ocr_line(img_arr, psm=7):
    """OCR a small crop as plain text (letters allowed, unlike ocr_words)."""
    binpath = tesseract_path()
    if binpath is None:
        return ""
    from PIL import Image
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        Image.fromarray(img_arr.astype(np.uint8)).save(f.name)
        path = f.name
    try:
        out = subprocess.run(
            [binpath, path, "stdout", "--psm", str(psm)],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace",
            env=_tess_env(binpath)).stdout
    except Exception:
        return ""
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return " ".join(out.split())


_LEGEND_UNITS = ["m3/min", "kg/m3", "L/m3", "MPa", "kPa", "m3", "kg"]


def _legend_unit(raw):
    """OCR'd unit text -> a known unit, or ''. Scans mangle the superscript
    and the slash badly ('kg/m*}', '(Lim3)'), so match loosely."""
    if not raw:
        return ""
    u = raw.strip(" ()[]{}")
    u = (u.replace("*", "3").replace("^", "3").replace("\u00b3", "3")
          .replace("\u2019", "").replace("|", "/"))
    u = re.sub(r"[^A-Za-z0-9/]", "", u)
    if not u:
        return ""
    low = u.lower().replace("lim", "l/m")      # '(L/m3)' often reads '(Lim3)'
    best = difflib.get_close_matches(
        low, [x.lower() for x in _LEGEND_UNITS], n=1, cutoff=0.62)
    if not best:
        return ""
    return _LEGEND_UNITS[[x.lower() for x in _LEGEND_UNITS].index(best[0])]


def _legend_name(raw):
    """Strip the rule sample, the trailing unit and OCR speckle."""
    s = re.sub(r"[\u2014\u2013_=~]+", " ", raw)
    s = re.sub(r"\([^)]*\)|\{[^}]*\}|\[[^\]]*\]", " ", s)
    s = re.sub(r"[^A-Za-z0-9 .\-/+]", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .-/")
    toks = [t for t in s.split()
            if re.search(r"[A-Za-z]{2}", t) or re.fullmatch(r"[\d.\-]{2,}", t)]
    return " ".join(toks).strip()


def _col_groups(mask, gap=40, min_w=55):
    """Column runs of a mask, merged across small gaps -> [(x0, x1)].
    The legend prints two columns; one bounding box over both would feed
    tesseract two unrelated labels as a single line."""
    cols = np.where(mask.any(axis=0))[0]
    if len(cols) == 0:
        return []
    groups, start, prev = [], cols[0], cols[0]
    for c in cols[1:]:
        if c - prev > gap:
            groups.append((start, prev))
            start = c
        prev = c
    groups.append((start, prev))
    return [(a, b) for a, b in groups if b - a >= min_w]


def _col_groups(mask, gap=45, min_w=55):
    """Column runs of a mask, merged across small gaps -> [(x0, x1)].
    The legend prints two columns; one bounding box over both would hand
    tesseract two unrelated labels as a single line."""
    cols = np.where(mask.any(axis=0))[0]
    if len(cols) == 0:
        return []
    groups, a, prev = [], cols[0], cols[0]
    for c in cols[1:]:
        if c - prev > gap:
            groups.append((a, prev))
            a = c
        prev = c
    groups.append((a, prev))
    return [(x, y) for x, y in groups if y - x >= min_w]


# What a legend entry is allowed to be called. A scanned legend OCRs roughly
# ("Aqucar" -> "Aaqucar", "Conc" -> "Cone"), so a raw read is not trustworthy
# enough to name a column in a deliverable. Only a confident match against
# this vocabulary is accepted; anything else leaves the caller's own naming
# alone, so a bad read can never rename a channel to something wrong.
LEGEND_VOCAB = [
    "Surface Pressure", "Surface BU", "Treating Pressure", "Hydr Pressure",
    "Slurry Rate", "Combined Slurry Rate", "Combined Clean Rate", "Clean Rate",
    "Prop Conc", "Btm Prop Conc", "Bottom Prop Conc",
    "Surf Total Proppant Conc", "Total Proppant Conc",
    # a coiled-tubing stage's own pair (00248 p91 legends "COIL #1 FLUID RATE
    # (m3/min)" in magenta beside the slurry rate, #826)
    "Coil Fluid Rate", "Coil Pressure",
]
# ...whose units have one reading only, for when the superscript in "(m³/min)"
# does not OCR
_VOCAB_UNIT = {"Coil Fluid Rate": "m3/min", "Coil Pressure": "MPa"}


def match_legend_name(raw, cutoff=0.78):
    """OCR'd legend text -> a canonical name from LEGEND_VOCAB, or ''."""
    if not raw or len(raw) < 4:
        return ""
    key = re.sub(r"[^a-z ]", " ", raw.lower())
    key = re.sub(r"\s+", " ", key).strip()
    if not key:
        return ""
    best, score = "", 0.0
    for cand in LEGEND_VOCAB:
        r = difflib.SequenceMatcher(None, key, cand.lower()).ratio()
        if r > score:
            best, score = cand, r
    return best if score >= cutoff else ""


# Names that cannot legitimately appear on a chemical-analysis chart. Used to
# reject a legend that names the wrong thing — see read_chart_title.
TREATMENT_ONLY = {
    "Surface Pressure", "Surface BU", "Treating Pressure", "Hydr Pressure",
    "Prop Conc", "Btm Prop Conc", "Bottom Prop Conc",
    "Surf Total Proppant Conc", "Total Proppant Conc",
}


def read_chart_title(img, box):
    """The chart's own title line ('... Treatment Analysis' / '... Chemical
    Analysis'), lowercased.

    Large dark text on a plain bar, so it OCRs far more reliably than the
    coloured legend — reliable enough to decide what KIND of chart this is,
    which position-in-page cannot: a page's second chart is not always the
    chemical one.
    """
    x0, y0, x1, y1 = box
    band = int(min(130, max(35, (y1 - y0) * 0.10)))
    t0 = max(0, y0 - band - 95)
    t1 = max(t0 + 1, y0 - band)
    if t1 - t0 < 12:
        return ""
    strip = img[t0:t1, x0:x1]
    try:
        grey = np.asarray(strip).sum(axis=2) / 3.0
    except Exception:
        return ""
    canvas = np.where(grey < 150, 0, 255).astype(np.uint8)   # dark text only
    from PIL import Image
    pil = Image.fromarray(canvas)
    pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
    return ocr_line(np.array(pil), psm=6).lower()


def read_legend(img, box):
    """{colour family: (name, unit)} read off the legend above the plot.

    The colour -> series mapping is NOT fixed, so it cannot be hardcoded: in
    one PSC report Surface Pressure is red on the first chart and cyan on the
    second, where Slurry Rate is magenta — and that second chart is a
    treatment chart sitting where the chemical one usually goes. The legend is
    the only place the pairing is actually stated.

    Names are returned only when they match LEGEND_VOCAB confidently, so a
    poor scan degrades to "no opinion" rather than to a wrong label.
    """
    x0, y0, x1, y1 = box
    band = int(min(130, max(35, (y1 - y0) * 0.10)))
    top = max(0, y0 - band)
    if y0 - 3 - top < 12:
        return {}
    strip = img[top:y0 - 3, x0:x1]
    try:
        masks = hue_masks(strip)
    except Exception:
        return {}
    from PIL import Image
    out = {}
    for key, m in masks.items():
        best = None
        for gx0, gx1 in _col_groups(m):
            sub = m[:, gx0:gx1 + 1]
            rows = np.where(sub.any(axis=1))[0]
            if len(rows) < 4:
                continue
            crop = sub[rows.min():rows.max() + 1]
            canvas = np.where(crop, 0, 255).astype(np.uint8)
            pil = Image.fromarray(canvas)
            # LANCZOS on the binary mask restores anti-aliased edges, which
            # tesseract reads far better than hard pixel steps
            pil = pil.resize((pil.width * 6, pil.height * 6), Image.LANCZOS)
            raw = ocr_line(np.array(pil), psm=7)
            name = match_legend_name(_legend_name(raw))
            if not name:
                continue
            mu = re.search(r"[\(\{\[]([^\)\}\]]*)[\)\}\]]\s*$", raw)
            unit = (_legend_unit(mu.group(1) if mu else "")
                    or _VOCAB_UNIT.get(name, ""))
            score = len(name)
            if best is None or score > best[2]:
                best = (name, unit, score)
        if best:
            out[key] = (best[0], best[1])
    return out


# A rotated value-axis title names the QUANTITY it measures. Only these three
# appear on a frac chart's value axes, and each maps to one unit family, which
# is what lets a colour be matched to an axis.
# "cone" is not a typo: tesseract reads the axis title "Chem Conc (L/m3)" as
# "Chem Cone (Uim\")" on every one of these pages, and "cone" scores 0.75
# against "conc" — just under the cutoff that keeps "rate"/"pressure" honest.
_AXIS_QTY = {"pressure": "pressure", "rate": "rate",
             "concentration": "conc", "conc": "conc", "cone": "conc"}


def axis_qty(word):
    """One word of a rotated axis title -> 'pressure' | 'rate' | 'conc' | ''."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if len(w) < 4:
        return ""
    best, score = "", 0.0
    for cand, qty in _AXIS_QTY.items():
        r = difflib.SequenceMatcher(None, w, cand).ratio()
        if r > score:
            best, score = qty, r
    return best if score >= 0.8 else ""


def read_axis_titles(img, xa, xb, ccw=True, merge=25):
    """Rotated value-axis titles in a vertical strip -> [(qty, x)] by x.

    Charts that stack several value axes on one side print, for each axis, a
    column of tick numbers and then — on the far side of them, away from the
    plot — that axis's own rotated title. Position alone cannot say which
    column measures what: STEP's new-format surface chart prints Concentration
    as the INNER right column and Rate as the OUTER one, the opposite of the
    order the code assumed. The title says it outright, and because it sits
    just outside its own numbers it also delimits that column from the next.

    `ccw` rotates the strip counter-clockwise (right-hand axes, which read
    bottom-to-top); clockwise suits a left-hand axis.
    """
    from PIL import Image
    xa = max(0, xa)
    strip = img[:, xa:xb]
    if strip.size == 0:
        return []
    wc = strip.shape[1]
    pil = Image.fromarray(strip.astype(np.uint8)).rotate(90 if ccw else -90,
                                                         expand=True)
    scale = 3
    pil = pil.resize((pil.width * scale, pil.height * scale), Image.LANCZOS)
    hits = []
    for text, _cx, cy in ocr_words(np.array(pil).astype(int), psm=6,
                                   whitelist=""):
        qty = axis_qty(text)
        if not qty:
            continue
        c = int(cy / scale)
        hits.append((qty, (wc - 1 - c if ccw else c) + xa))
    hits.sort(key=lambda t: t[1])
    # a title is several words on one line ("Chem Conc (L/m3)") and OCRs as
    # separate boxes a few pixels apart — collapse them into one axis
    out = []
    for qty, x in hits:
        if out and abs(x - out[-1][1]) <= merge:
            continue
        out.append((qty, x))
    return out


def plausible_pressure_axis(v0, v1):
    """Could (v0, v1) be the two ends of a treating-pressure axis?

    A miscalibrated pressure channel is the worst thing this tool can export:
    a dropped channel is visible, "0.19 MPa" is not. Two shapes of axis are
    flatly impossible and both were being exported —

      - a span under 5 units. A frac chart's pressure axis is drawn 0..40 at
        the very least; a [0.0, 2.0] axis is a chemical concentration scale
        that got mistaken for one.
      - a floor well below zero. [-60, 90] exported -51 MPa. The small
        negative that a fit on OCR'd label centroids leaves behind (00183
        reads -1.18 on a 0..80 axis) is fine and is judged against the span,
        not against zero.
    """
    lo, hi = min(float(v0), float(v1)), max(float(v0), float(v1))
    span = hi - lo
    if not np.isfinite(span) or span < 5:
        return False
    return lo >= -0.05 * span


def plausible_floor_axis(v0, v1):
    """Could (v0, v1) be the two ends of an axis for a quantity that cannot
    go below zero — a concentration or a pump rate?

    Same reasoning as plausible_pressure_axis, minus the span test: a
    chemical axis really is drawn 0..2, so only the floor can be judged.
    Nothing pumped downhole has a negative concentration or a negative
    rate, so an axis whose bottom end sits well under zero has been fitted
    to the wrong ticks — 00269 p70 reads Btm Prop Conc off an (800, -150)
    axis and exports -147 kg/m3. The small negative a fit on OCR'd label
    centroids leaves behind is fine and is judged against the span.
    """
    lo, hi = min(float(v0), float(v1)), max(float(v0), float(v1))
    span = hi - lo
    if not np.isfinite(span) or span <= 0:
        return False
    return lo >= -0.05 * span


def _ladder_inliers(pts, fit):
    """How many DIFFERENT labels [(value, y)] lie on `fit`, each within 12 px
    of its own height on the line — a label read twice (two page modes)
    counts once. The tolerance is in pixels, not in the values' spread: one
    slipped "3200" among 0..80 widened fit_ticks' own tolerance to 48 and
    every label sat on every line (00186 p63)."""
    if not fit or not pts:
        return 0
    a, b, _n = fit
    tol = abs(b) * 12
    return len({(round(v, 6), int(round(y / 8.0))) for v, y in pts
                if abs(a + b * y - v) < tol})


def _repaired_ladder(strict, fit):
    """A better line through the labels with two of OCR's misreadings undone,
    or None. Asked only on request (fit_ticks_guarded(repairs=True)).

      - a lost decimal point, three places or fewer. 00208 p22's clean-rate
        ladder (10.000, 7.500, 5.000, 2.500, 0.0) read 10.0, 7500, 5000,
        2500, 0: the four slipped labels made a straight 0..10000 ladder of
        their own and the one intact "10.0" was thrown out — Clean Rate went
        out at 1821 m3/min. The intact label is the evidence: it lands on that
        line at exactly 10^k times its value, and the labels offered at
        1/10^k make the ladder it belongs to.
      - a "1" read as "4". 00272 p66's rate ladder (15, 12, 9, 6, 3) read 45,
        42, 9, 3, and 45 / 42 fitted a 0..45 axis by themselves. Every label
        that begins with 4 is offered with a 1 instead.

      - a ladder printed to fewer places than its steps. 00278 p70's
        1.00 / 0.75 / 0.50 / 0.25 / 0.00 prints as 1.0, 0.8, 0.5, 0.3, 0.0,
        two labels sit 34 px off any line through the others, and no fit
        held four: SSI-1 was dropped as "axis ticks unreadable". Its end
        labels are exact, and every label between lies on the line through
        them to within half its own last printed digit.

      - two ladders printed in one ink, which come as one set of labels for
        the fit to run between. 00269 p100's 0..10 rate and 0..2.00
        chemical ladders made Aqucar -0.2..3.8, and 00250 p100's grey and
        black wells at 0..30 took the green F Well off its own 20, 15, 10, 5,
        0. A ladder of four labels or more that lie on one line to the pixel
        is taken where the line in hand holds fewer.

    The repaired line is taken only where it carries more different labels
    than the line as read, and three at least."""
    if not strict:
        return None
    sets = []
    if fit:
        a, b, _n = fit
        vals = [v for v, _y in strict]
        tol = max(abs(b) * 20, (max(vals) - min(vals)) * 0.015 + 1e-9)
        # A label is evidence of a lost point only where no label as read
        # already says v x 10^k there. 00007 p136 (2026 STEP) read its "50"
        # twice, whole and as a "5" 14 px under it; the fragment lands on the
        # 0..100 line at ten times its value, and the pressure went out on
        # 0..10, ten times low on 7 charts.
        def whole_there(v, k):
            return any(abs(w - v * 10 ** k) < tol and abs(a + b * yw - w) < tol
                       for w, yw in strict)
        # ...and only where it lands on a rung of the ladder as read: the
        # intact label is one of the ladder's own labels. 00208 p22's "10.0"
        # is 10000 on the 0, 2500, 5000, 7500 ladder, its top rung. 00047
        # p213 (2026 STEP) prints 100, 80, 60, 40, 20; a stray "5" between 60
        # and 40 lands near 50, which a ladder in steps of 20 never prints,
        # and the pressure went out ten times low on 7 charts in 4 files.
        on_line = sorted({w for w, yw in strict if abs(a + b * yw - w) < tol})
        steps = [q - p for p, q in zip(on_line, on_line[1:]) if q - p > tol]
        step = min(steps) if steps else None

        def on_rung(x):
            if not step:
                return True
            n = round((x - on_line[0]) / step)
            return abs(on_line[0] + n * step - x) < tol
        for k in (1, 2, 3):
            if any(v and abs(a + b * y - v * 10 ** k) < tol
                   and not whole_there(v, k) and on_rung(v * 10 ** k)
                   for v, y in strict):
                # the slipped labels at their true size, the intact as read
                sets.append([(v / 10 ** k if abs(v) >= 10 ** k else v, y)
                             for v, y in strict])
    ones = [(float("1" + ("%g" % v)[1:]), y) for v, y in strict
            if v >= 10 and ("%g" % v)[0] == "4"]
    if ones:
        sets.append(list(strict) + ones)
    best, best_n = None, max(2, _ladder_inliers(strict, fit))
    for offered in sets:
        alt = fit_ticks(offered, min_inliers=max(4, len(strict) // 2))
        if not alt or alt[1] >= 0:
            continue
        got = _ladder_inliers(offered, alt)
        if got > best_n:
            best, best_n = alt, got
    # ...offered to the end-to-end line with the end labels' own slips
    # undone too: p70's maroon top label read "10" and its violet one "4.0"
    mags = [abs(v) for v, _y in strict if v]
    med = float(np.median(mags)) if mags else 0.0
    shrunk = [(v / 10 ** k, y) for v, y in strict for k in (1, 2, 3)
              if med and abs(v) > 3 * med and abs(v) / 10 ** k <= 3 * med]
    fours = [(float("1" + ("%g" % v)[1:]), y) for v, y in strict
             if ("%g" % v)[0] == "4"]
    # ...and it must explain more of the labels than the line in hand does,
    # counted to the same half digit. Not on the lost-point sets: every label
    # at a tenth is as straight a ladder as the labels as read, and 00247
    # p70's 0..30 offset ladder (three wells, stacked) went out as 0..3.
    # Only for a ladder no line holds four labels of: 00273 p45's 15, 12, 9,
    # 6, 3 fit exactly, and a stray "55" offered as 0.55 under them made an
    # end-to-end line that rounding to a whole number let through — Slurry
    # Rate on 15..1.
    held = best or fit
    if held and _ladder_inliers(strict, held) >= 4:
        return best
    floor = max(best_n, _rounded_count(held, strict) if held else 0)
    alt, got = _rounded_ladder(list(strict) + shrunk + fours)
    # Nor where its own labels hold no more of the ladder as read than a
    # line through them holds to the pixel: 00198 p41's 16, 12 and 4 lie on
    # 0..16 exactly, and a "55" under the frame offered as 0.55 made a line
    # that let 12 and 4 through at half a digit — Slurry Rate on 16..1;
    # 00201 p95's 5, 4, 3 and a "30" went out 5..0.5 the same way.
    exact, n_exact = _exact_line(strict)
    if alt and got > floor and _rounded_count(alt, strict) > n_exact:
        return alt
    # ...and a ladder read exactly over one the line in hand does not hold
    if exact and n_exact >= 4 and n_exact > best_n:
        return exact
    return best


def _exact_line(pts, px=3):
    """The falling line through two labels [(value, y)] that holds the most
    different labels to within `px` pixels -> (fit, count), or (None, 0):
    how much of a ladder reads exactly. Where two lines hold as many (00269
    p94's 10, 6, 4, 2, 0 and 2.0, 1.6, 0.8, 0.4, 0, both brown), the count
    stands and the fit is None: nothing says whose ladder is whose."""
    best, best_n, sets = None, 0, set()
    for i, (v1, y1) in enumerate(pts):
        for v2, y2 in pts[i + 1:]:
            if y2 == y1:
                continue
            b = (v2 - v1) / float(y2 - y1)
            if b >= 0:
                continue
            a = v1 - b * y1
            held = [(v, y) for v, y in pts if abs(a + b * y - v) <= abs(b) * px]
            got = frozenset((round(v, 6), int(round(y / 8.0))) for v, y in held)
            if len(got) > best_n:
                b, a = np.polyfit([y for _v, y in held], [v for v, _y in held], 1)
                best, best_n, sets = (float(a), float(b), len(got)), len(got), {got}
            elif len(got) == best_n:
                sets.add(got)
    return (best if len(sets) == 1 else None), best_n


def _rounded_count(fit, pts):
    """How many different labels [(value, y)] lie on `fit` to within half
    their own last printed digit — at most 6% of the span they cover — and
    6 px."""
    a, b = fit[0], fit[1]
    ys = [y for _v, y in pts]
    span = abs(b) * (max(ys) - min(ys)) if ys else 0.0

    def half(v):
        s = "%g" % v
        return min(0.5 * 10.0 ** -(len(s.split(".")[1]) if "." in s else 0),
                   0.06 * span)
    return len({(round(v, 6), int(round(y / 8.0))) for v, y in pts
                if abs(a + b * y - v) <= half(v) + abs(b) * 6})


def _rounded_ladder(pts):
    """The line through a ladder's two end labels, and how many different
    labels lie on it to within half their own last printed digit -> (fit,
    count), or (None, 0). The ends are the labels at the top and the bottom
    of the column, whichever reading of each explains the most; see
    _repaired_ladder."""
    if len(pts) < 4:
        return None, 0
    top = min(y for _v, y in pts)
    bot = max(y for _v, y in pts)
    if bot - top < 60:
        return None, 0

    best, best_n = None, 0
    for hv, hy in [p for p in pts if p[1] <= top + 3]:
        for lv, ly in [p for p in pts if p[1] >= bot - 3]:
            if hv <= lv:
                continue
            b = (lv - hv) / float(ly - hy)
            a = hv - b * hy
            got = _rounded_count((a, b), pts)
            if got > best_n:
                best, best_n = (float(a), float(b), got), got
    if best_n < 4:
        return None, 0
    return best, best_n


def fit_ticks_guarded(pts, tenths=False, repairs=False):
    """fit_ticks_guarded as below; repairs=True also undoes two OCR
    misreadings of a ladder where that explains more of it (see
    _repaired_ladder)."""
    fit = _fit_ticks_guarded(pts, tenths=tenths)
    if repairs:
        strict = [(v, y) for v, y, s in pts if s]
        alt = _repaired_ladder(strict, fit)
        if alt:
            return alt
    return fit


def _fit_ticks_guarded(pts, tenths=False):
    """Fit on a family's own (strict) ticks; borrowed votes only rescue a
    fit when the family has real ticks of its own, so one series' axis
    can't masquerade as another's.

    Every fit here is a VALUE axis, read down the page, and its values rise
    up it: a line whose values grow downward is a misreading. 00248 p91's
    rate ladder (16.00, 12.00, 8.000, 4.000, 0.0) came back as 16, 1200,
    1200, 8, 4000, 0, and RANSAC found a line through 1200 and 4000 rising
    DOWN the page — the slurry rate exported against a 0..5400 axis, 4311
    m3/min where the page draws 5 (#826). Refused, the decimal repair below
    gets its turn and reads the ladder 0..16."""
    def upright(fit):
        return fit if fit and fit[1] < 0 else None
    strict = [(v, y) for v, y, s in pts if s]
    # One wild value spoils the RANSAC tolerance, which scales with the
    # spread of the values: 00095 p119's 0..20 clean-rate ladder came back
    # with a "1678" among its labels, every reading fell within tolerance of
    # every line, and the fit landed on 18..-2 — which the floor check then
    # refused, losing the channel. A ladder spans nothing like twenty times
    # its own median; such a value sits out the first fit, and the decimal
    # repair below still gets it.
    mags = [abs(v) for v, _ in strict if v]
    med = float(np.median(mags)) if mags else 0.0
    sane = [(v, y) for v, y in strict if not (med > 0 and abs(v) > 20 * med)]
    fit = upright(fit_ticks(sane, min_inliers=max(4, len(sane) // 2)))
    # A ladder read twice can come back with one label both with its decimal
    # point and without: 00182 p218's rate axis (0, 2.5, 5, 7.5, 10) read as
    # 0, 2.5 AND 25 at one height, 5, 75 and 100 — and the slipped labels
    # make a straight 0..100 ladder of their own that outvotes the true one,
    # so the slurry rate went unread (no rate reaches 100). Losing a point is
    # what OCR does; inventing one it does not. Where one height carries a
    # value and ten times it, every label is also offered at a tenth, and the
    # line that explains more of them is the axis. Only on request
    # (tenths=True): STEP asks it of a rate axis the numbers would otherwise
    # refuse, because a pair 20 / 2 is as often a dropped zero as a dropped
    # point, and offered everywhere it read 00095's 0..20 clean rate as 0..2.
    slipped = tenths and any(v2 and abs(v1 - 10 * v2) <= 1e-6 * abs(v1) and abs(y1 - y2) <= 3
                  for v1, y1 in strict for v2, y2 in strict)
    if slipped:
        offered = list(sane) + [(v / 10, y) for v, y in sane if v]
        tenth = upright(fit_ticks(offered, min_inliers=max(4, len(sane) // 2)))
        if tenth and (not fit or tenth[2] > fit[2]):
            return tenth
    if fit:
        return fit
    if len(strict) >= 4:
        # OCR drops decimal points ("7.500" -> 7500): shrink magnitude
        # outliers by powers of ten; a wrong repair still fails RANSAC
        repaired = []
        for i, (v, y) in enumerate(strict):
            others = [abs(w) for j, (w, _) in enumerate(strict) if j != i]
            m = float(np.median(others)) if others else 0
            m = m or 1
            if abs(v) > 3 * m:
                good = [c for c in (v / 10, v / 100, v / 1000)
                        if abs(c) <= 3 * m]
                if good:
                    v = max(good, key=abs)
            repaired.append((v, y))
        fit = upright(fit_ticks(repaired, min_inliers=max(4, len(repaired) // 2)))
        if fit:
            return fit
    if len(strict) >= 2:
        fit = upright(fit_ticks([(v, y) for v, y, _ in pts]))
        if fit:
            a, b, _ = fit
            vals = np.array([v for v, _ in strict])
            ys = np.array([y for _, y in strict])
            tol = max(abs(b) * 20, (vals.max() - vals.min()) * 0.02 + 1e-9)
            # a borrowed fit must still explain this family's own ticks,
            # else it's another series' axis wearing the wrong color
            need = 3 if len(strict) >= 3 else len(strict)
            if (np.abs(a + b * ys - vals) < tol).sum() >= need:
                return fit
    return None


def _label_band(strip):
    """The first row band of text under the plot -> that band's rows, or None.

    The time labels are always the first thing under the axis, so the first
    band of ink is them and nothing else — see time_calibration for why that
    matters. A sparse leading band is a row of tick marks rather than text and
    is skipped.
    """
    w = strip.shape[1]
    ink = (strip.sum(axis=2) < 400).sum(axis=1)
    # a row that is dark right across is the frame rule, not a line of text —
    # the window starts one pixel under the axis (see time_calibration) and on
    # a thick scan that pixel is still the rule
    on = (ink > max(2, w * 0.004)) & (ink < 0.5 * w)
    bands, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            bands.append((start, i)); start = None
    if start is not None:
        bands.append((start, len(on)))
    for b0, b1 in bands:
        if b1 - b0 >= 3 and ink[b0:b1].max() > w * 0.02:
            return max(0, b0 - 3), min(len(on), b1 + 3)
    return None


def time_calibration(img, x0, x1, y1):
    """OCR time labels under the plot -> (t0_seconds, seconds_per_pixel).

    Kept for the callers that only want the scale; time_calibration_ex adds
    which LABEL FORMAT the fit came from, which is what decides whether t0 is
    a wall clock or an elapsed origin (see _time_fit).
    """
    got = time_calibration_ex(img, x0, x1, y1)
    return None if got is None else (got[0], got[1])


# What the labels under the axis turned out to be. The number itself cannot
# say: "03:30" is 3h30 into the job on one vendor's chart and half past three
# in the morning on another's, and reading the second as the first (or worse,
# the other way round) invents a date. Only the format the labels were PRINTED
# in distinguishes them, so it travels with the fit.
CLOCK_SOD = "sod"          # HH:MM / HH:MM:SS — seconds of day, no date
CLOCK_DAY_SOD = "day_sod"  # "DD HH:MM" or "MM-DD HH" — day*86400 + sod
CLOCK_ELAPSED = "elapsed"  # bare minutes from the start of the job


def time_calibration_ex(img, x0, x1, y1):
    """time_calibration plus the label format -> (t0, sec_per_px, kind)."""
    H, W, _ = img.shape
    xa, xb = max(0, x0 - 60), min(W, x1 + 60)
    hi = min(y1 + 95, H)
    # Two candidate windows, tried in order.
    #
    # First, just the row band the labels occupy, measured from ONE pixel under
    # the axis rather than five. Both parts matter at the 880x680 render that
    # 01396 files some of its pages at: five pixels take the tops off every
    # digit ("08:05" OCRs as ":0"), and the fixed 90px window — sized for the
    # ~920px-tall render — reaches past the labels into the LEGEND, whose long
    # entries bridge the gaps between them so the column clustering returns one
    # 900px blob. Stages 25 and 26 had no time axis at all because of it.
    #
    # Then the original window, unchanged, so any page that already read
    # cleanly reads exactly the same way. A candidate only counts if it
    # survives the duration test every caller applies (120s..100000s): on
    # 00269 p43/45/73 the band crop fits a 55-second treatment, which is not a
    # reading, and returning it hid the fit those pages have always had.
    tight = img[min(y1 + 1, H - 1):hi, xa:xb]
    band = _label_band(tight) if tight.size else None
    cands = ([tight[band[0]:band[1]]] if band else []) + \
            [img[min(y1 + 5, H - 1):hi, xa:xb]]
    for strip in cands:
        got = _time_fit(strip, xa, x0, x1)
        if got and 120 < got[1] * (x1 - x0) < 100000:
            return got
    return None


def _time_fit(strip, xa, x0, x1):
    """One candidate label strip -> (t0, seconds-per-pixel, kind), or None."""
    if strip.size == 0:
        return None
    # small renders leave labels below OCR size: upscale 3x
    from PIL import Image as _Im
    _pil = _Im.fromarray(strip.astype(np.uint8))
    _pil = _pil.resize((_pil.width * 3, _pil.height * 3), _Im.LANCZOS)
    strip = np.array(_pil).astype(int)
    dark = strip.sum(axis=2) < 400
    # drop gridline/frame rows so labels don't weld into one cluster
    line_rows = dark.mean(axis=1) > 0.5
    dark[line_rows, :] = False
    colhit = dark.any(axis=0)
    clusters, start, gap = [], None, 0
    for i, v in enumerate(colhit):
        if v:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap > 30:
                clusters.append((start, i - gap)); start = None
    if start is not None:
        clusters.append((start, len(colhit) - 1))
    pts_day, pts_hms, pts_mms, pts_num = [], [], [], []
    for c0, c1 in clusters:
        if c1 - c0 < 40:
            continue
        crop = strip[:, max(0, c0 - 8):c1 + 9]
        # "-" is in the whitelist for the "MM-DD HH" render (see _md_hour).
        # It can only ever be stripped back off again below, so no label that
        # read cleanly without it reads differently with it.
        for raw, _, _ in ocr_words(crop, psm=7, whitelist="0123456789:.-"):
            cx = (c0 + c1) / 6.0 + xa   # cluster coords are in 3x space
            text = raw.strip("-")
            m = re.fullmatch(r"(\d{1,2}):(\d{2}):(\d{2})", text)
            if m:
                pts_hms.append((int(m.group(1)) * 3600 + int(m.group(2)) * 60
                                + int(m.group(3)), cx))
                break
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
            if m:
                pts_mms.append((int(m.group(1)) * 60 + int(m.group(2)), cx))
                break
            m = re.fullmatch(r"(\d{2})(\d{2}):(\d{2})", text)
            if m:   # "DD HH:MM" with the space lost in OCR
                pts_day.append((int(m.group(1)) * 86400
                                + int(m.group(2)) * 3600
                                + int(m.group(3)) * 60, cx))
                break
            v = _md_hour(text)
            if v is not None:   # "MM-DD HH"
                pts_day.append((v, cx))
                break
            t = text.strip(".")
            if re.fullmatch(r"\d+(\.\d+)?", t):
                pts_num.append((float(t) * 60, cx))   # assume minutes
                break
    # dated labels win, then strict HH:MM:SS; the looser formats only when
    # those are absent (mixing truncated misreads across formats poisons the
    # fit). The kind travels out with the fit because it, not the number, is
    # what says whether t0 is a wall clock.
    for pts, kind in ((pts_day, CLOCK_DAY_SOD), (pts_hms, CLOCK_SOD),
                      (pts_mms, CLOCK_SOD), (pts_num, CLOCK_ELAPSED)):
        if len(pts) < 4:
            continue
        vals = np.array([p[0] for p in pts], float)
        coords = np.array([p[1] for p in pts], float)
        order = np.argsort(coords)
        vals, coords = vals[order], coords[order]
        if pts is pts_hms or pts is pts_day:
            # unwrap midnight — and, for the dated labels, a month rollover
            # too: 31 -> 01 is a 30-DAY drop, and adding one day to it left
            # the series still running backwards.
            for i in range(1, len(vals)):
                for _ in range(32):
                    if vals[i] >= vals[i - 1] - 20000:
                        break
                    vals[i:] += 86400
        fit = fit_ticks(list(zip(vals, coords)),
                        min_inliers=max(4, int(len(vals) * 0.5)))
        if pts is pts_mms:
            # "A:B" is ambiguous: MM:SS or HH:MM. Prefer the reading whose
            # plot-wide duration is plausible for a treatment.
            dur = fit[1] * (x1 - x0) if fit else 0
            if not (600 <= dur <= 100000):
                v2 = vals * 60
                for i in range(1, len(v2)):           # unwrap midnight
                    if v2[i] < v2[i - 1] - 20000:
                        v2[i:] += 86400
                fit2 = fit_ticks(list(zip(v2, coords)),
                                 min_inliers=max(4, int(len(v2) * 0.5)))
                if fit2 and 600 <= fit2[1] * (x1 - x0) <= 100000:
                    fit, vals = fit2, v2
            else:
                # read as MM:SS it IS elapsed time, not a time of day
                kind = CLOCK_ELAPSED
        # A first label of zero is the signature of an elapsed axis, whatever
        # punctuation it wears: "0:00" and "0:00:00" are the start of a job,
        # never a clock anyone prints. Refusing them here is what stops a
        # 3-hour stage being dated to midnight.
        if kind != CLOCK_ELAPSED and float(vals.min()) <= 0.0:
            kind = CLOCK_ELAPSED
        if fit and fit[1] > 0:
            return fit[0], fit[1], kind
    return None


# "MM-DD HH": the hourly render of the Halliburton time axis. It is not a
# variant anyone would design for — it is what the plot prints when a stage is
# long enough that matplotlib picks hour ticks — and until the dash reached
# the whitelist the label arrived as the bare digits "081518", which fell
# through to the plain-number branch and was read as 81,518 MINUTES. Every one
# of those pages then reported a ~6-minute treatment for a job the event log
# times in hours (7 of 187 treatment plots sampled across 134 filings), and
# the curves were resampled onto that fictional axis before export.
_MD_HOUR = re.compile(r"(\d{2})-?(\d{2})-?(\d{2})$")


def _md_hour(text):
    """'08-15 18' (or '081518' with the dash lost) -> day*86400 + hour*3600.

    Same units as the "DD HH:MM" branch — day of month, not a calendar
    ordinal — because hal1_tables reads event-log stamps into exactly that
    frame to check the axis against. Returns None unless all three fields are
    real, which is what keeps a genuine six-digit number out of the clock.
    """
    m = _MD_HOUR.fullmatch(text)
    if not m:
        return None
    mo, dd, hh = (int(g) for g in m.groups())
    if not (1 <= mo <= 12 and 1 <= dd <= 31 and 0 <= hh <= 23):
        return None
    return dd * 86400 + hh * 3600


# ---------- printed graphics inside the plot ----------

# A chart's plot area is not always curves and gridlines. FracPro prints its
# own logo INSIDE the frame — on STEP's tiled reports it lands in the top 6% of
# the plot, and its lettering is drawn in the same inks the series use:
# 00184 p37 carries 2,048 red pixels (the "PRO"), 2,421 cyan ("FRAC") and 366
# green (the swoosh) between rows 12 and 43 of a 672-row plot. Orange is the
# one series colour absent from the logo, and orange was the one channel on
# that page the client did not report as wrong.
#
# It defeats curve_positions outright. That routine keeps the run nearest a
# rolling median of the trace, which is the right rule for a second blob a few
# columns wide — but this blob spans 400 columns against a 70-column window, so
# the median itself moves into the logo and then every run near it looks
# correct. Measured on 00184 stage 17: Tr Press exported 78.51 MPa against
# 58.34 filed with the regulator, Prop Conc 965 kg/m3 on a 0..1000 axis, and
# Combined Clean Rate 15.69 on a 0..16 axis — three channels reading ~98% of
# full scale because the logo sits just under the frame's top edge.
#
# Shape tells the two apart, and position does not. Components, measured on
# that page:
#
#   curve       w 55-99.6% of the plot, fill 0.013-0.016
#   logo glyph  w 2.3-7.0%,             fill 0.185-0.600
#
# A pen stroke fills ~1.5% of its own bounding box; a letter fills a third of
# it. But DENSITY ALONE IS NOT ENOUGH, and this is the trap: a genuine
# near-vertical move is also narrow and solid — the end-of-job pressure drop on
# that same page is 6 columns wide with fill 0.361, and the client asked
# explicitly for those spikes to survive (see the reducer in curve_positions).
# What separates them is that a spike belongs to its curve and a logo does not:
# the drop's rows meet the trace's rows where they share columns, while the
# logo sits ~180 rows clear of the pressure curve beneath it. So density only
# nominates a candidate; distance from the trace convicts it.
#
# A curve that runs THROUGH the logo merges with it into one wide component and
# is left alone — no test fires, and the contamination survives on that page.
# That is deliberate: splitting a merged component means guessing where the
# curve goes under the ink, and inventing it is worse than reporting it.
GLYPH_WIDTH = 0.12       # of plot width: wider than this is a curve, not a mark
GLYPH_FILL = 0.15        # lit / bounding box; curves measured <= 0.094
GLYPH_NEAR = 0.05        # of plot height: how close to the trace still belongs
GLYPH_PAD = 0.03         # of plot width: how far to look sideways for the trace
GLYPH_TOP = 0.10         # of plot height: the band the logo prints in (6% measured)
GLYPH_TALL = 0.04        # of plot height: a piece this tall past the end is a fall
GLYPH_STROKE = 8         # columns: a piece this wide (and two rows tall) is a stretch of pen


def _components(sub):
    """8-connected components of a boolean mask -> [(cols, rows, count)].

    numpy has no labeller and scipy is not a dependency of this project, but
    the ink is sparse — a plot column holds one or two runs — so union-find
    over column runs settles it in a few thousand operations instead of a
    million-pixel flood fill.
    """
    H, W = sub.shape
    runs = []                       # (col, row0, row1)
    per_col = []
    for c in range(W):
        ys = np.flatnonzero(sub[:, c])
        idx = []
        if len(ys):
            for r in np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1):
                idx.append(len(runs))
                runs.append((c, int(r[0]), int(r[-1])))
        per_col.append(idx)
    if not runs:
        return []
    parent = list(range(len(runs)))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for c in range(1, W):
        for i in per_col[c]:
            _, a0, a1 = runs[i]
            for j in per_col[c - 1]:
                _, b0, b1 = runs[j]
                if a0 <= b1 + 1 and b0 <= a1 + 1:      # 8-connected
                    ra, rb = find(i), find(j)
                    if ra != rb:
                        parent[rb] = ra
    agg = {}
    for i, (c, y0, y1) in enumerate(runs):
        k = find(i)
        a = agg.get(k)
        if a is None:
            agg[k] = [c, c, y0, y1, y1 - y0 + 1, [i]]
        else:
            a[0] = min(a[0], c)
            a[1] = max(a[1], c)
            a[2] = min(a[2], y0)
            a[3] = max(a[3], y1)
            a[4] += y1 - y0 + 1
            a[5].append(i)
    return [{"c0": v[0], "c1": v[1], "y0": v[2], "y1": v[3], "n": v[4],
             "runs": v[5]} for v in agg.values()], runs


def drop_glyph_islands(sub, ends=True):
    """Clear printed marks (a logo, a stamp) from a plot-cropped colour mask.

    Returns a copy with the offending pixels cleared, or the input untouched
    when nothing qualifies — which is the overwhelming majority of charts.
    See the note above for what qualifies and why a spike does not.
    """
    sub = np.asarray(sub, bool)
    H, W = sub.shape
    if H < 8 or W < 8 or not sub.any():
        return sub
    found = _components(sub)
    if not found:
        return sub
    comps, runs = found
    if len(comps) < 2:
        return sub                      # one blob is the curve, whatever it is
    cand, keep = [], []
    for cp in comps:
        w = cp["c1"] - cp["c0"] + 1
        h = cp["y1"] - cp["y0"] + 1
        fill = cp["n"] / float(w * h)
        if w <= GLYPH_WIDTH * W and fill >= GLYPH_FILL:
            cand.append(cp)
        else:
            keep.append(cp)
    if not cand or not keep:
        return sub                      # nothing to judge, or nothing to judge against
    # Per-column extent of the ink we are sure about, so a candidate can be
    # asked whether the trace passes anywhere near it.
    lo = np.full(W, np.nan)
    hi = np.full(W, np.nan)
    for cp in keep:
        for i in cp["runs"]:
            c, y0, y1 = runs[i]
            lo[c] = y0 if not np.isfinite(lo[c]) else min(lo[c], y0)
            hi[c] = y1 if not np.isfinite(hi[c]) else max(hi[c], y1)
    have = np.flatnonzero(np.isfinite(lo))
    if not len(have):
        return sub
    pad = max(4, int(GLYPH_PAD * W))
    near = max(4.0, GLYPH_NEAR * H)

    # Reprieve chains, not just single components. A steep move is torn into
    # several narrow dense pieces by anti-aliasing — the opening pressure drop
    # on 00184 p37 arrives as rows 289-349 over cols 1-23 and rows 356-470 over
    # cols 20-25, with the curve proper not starting until col 28. Judged once
    # each, the lower piece touches the curve and the upper piece is 151 rows
    # clear of it and would be destroyed, taking the top of the transient with
    # it. So a candidate that is cleared joins the trace and the rest are asked
    # again, until nothing more is reprieved: ink that chains back to the curve
    # IS the curve. The logo never chains — nothing bridges the ~180 rows
    # between it and the pressure trace — so the loop settles with it still
    # condemned.
    def reprieve(pending):
        nonlocal have
        while pending:
            spared = []
            for cp in pending:
                a = max(0, cp["c0"] - pad)
                b = min(W - 1, cp["c1"] + pad)
                cols = have[(have >= a) & (have <= b)]
                # No trace beside it at all: fall back to the nearest columns
                # that do carry one, so a real spike standing off on its own —
                # the green needles at the left of 00184 p37 — is still
                # measured against the curve it belongs to rather than
                # condemned for being alone.
                if len(cols):
                    sides = [cols]
                else:
                    j = int(np.argmin(np.abs(have - (cp["c0"] + cp["c1"]) // 2)))
                    sides = [have[j:j + 1]]
                # A stretch of pen, though, is also measured against the
                # nearest trace on each side the window finds none on. A
                # curve that comes back into view after running hidden under
                # another pen picks up where it went under, on its left: on
                # 00200 p153 Btm Prop Conc goes under Prop Conc at 10:01, and
                # when Prop Conc drops away at 10:25 it shows again, at the
                # same 245 kg/m3, until its own fall at 10:31. The only trace
                # in reach of that stretch was the foot of the fall, 167 rows
                # below it, and the stretch was cleared as a mark — the curve
                # read 0 from 10:01 (Carmine, #651). Only a stretch of pen:
                # GLYPH_STROKE columns and two rows at least. A row of
                # one-pixel orange flecks — 00053 p141 has one along 156
                # kg/m3, under the yellow line, with the curve at 68 — lines
                # up with the curve somewhere if every side is asked, and
                # one of them was read as a spike. Measured against the
                # window's columns as before, so nothing that was spared is
                # condemned now.
                if (cp["c1"] - cp["c0"] + 1 >= GLYPH_STROKE
                        and cp["y1"] - cp["y0"] + 1 >= 2):
                    if not len(cols) or cols[0] > cp["c0"]:
                        sides.append(have[have < cp["c0"]][-1:])
                    if not len(cols) or cols[-1] < cp["c1"]:
                        sides.append(have[have > cp["c1"]][:1])
                gap = min((max(float(np.nanmin(lo[s])) - cp["y1"],
                               cp["y0"] - float(np.nanmax(hi[s])), 0.0)
                           for s in sides if len(s)), default=np.inf)
                if gap <= near:
                    spared.append(cp)
            if not spared:
                break
            for cp in spared:
                pending.remove(cp)
                for i in cp["runs"]:
                    c, y0, y1 = runs[i]
                    lo[c] = y0 if not np.isfinite(lo[c]) else min(lo[c], y0)
                    hi[c] = y1 if not np.isfinite(hi[c]) else max(hi[c], y1)
            have = np.flatnonzero(np.isfinite(lo))

        return pending

    pending = reprieve(list(cand))

    # A shutdown is the curve finishing, not a logo.
    #
    # At shutdown the pressure falls near-vertically, and that stroke is a
    # one-pixel anti-aliased line the colour mask largely misses. What is left
    # — the fall's lower part, the brief hold, the drop to the floor — arrives
    # as tall, narrow, dense pieces with nothing joining them back to the
    # trace, which is exactly what condemns a logo glyph. On 00100 p197 the
    # pressure ink runs to column 831 and the trace stopped at 748: the whole
    # shutdown, where ISIP is read, was deleted, 641 s of a 94-minute chart
    # (Carmine: "we lose a lot of data on the ends of the charts").
    #
    # So, once the reprieve above has settled where the curve ends, a TALL
    # piece (at least GLYPH_TALL of the plot's height — a fall, not a fleck)
    # that starts within `pad` columns after that end and lies below the logo
    # band is the curve's own, and so is the next one after it. The logo
    # prints across the top 6% of the plot and through its middle, never as a
    # tall stroke past the end. Then the reprieve runs once more, so the pen
    # resting along the floor after the fall joins too.
    #
    # Measured and backed out on the way here: walking past the end without
    # the height test, and before the reprieve, stepped across 215 columns of
    # scraps on 00005 p150 — other curves' fringe among them — and moved the
    # trace 149 px at column 36; sparing pieces before the trace's START took
    # flecks for a late-starting concentration curve and cost 117 channels
    # samples mid-chart.
    #
    # And a shutdown only goes down. A piece past the end has to start no
    # higher than the curve stood as it stopped (its top row over its last
    # three columns, less `near`). On 00163 p195 the orange Btm Prop Conc is
    # on the floor from 08:23, and where the red and yellow pressures fall
    # together at 08:27 their anti-aliased overlap is orange: a 38-row piece
    # 86 rows above the curve's end, which read as 300 kg/m³ of proppant
    # after the job had stopped.
    if pending and ends:
        last = int(have.max()) if len(have) else -1
        end0 = last                      # where the curve's own trace stopped
        tall = GLYPH_TALL * H
        stood = float(np.nanmin(lo[have[have >= last - 2]])) - near
        grew = True
        while grew:
            grew = False
            for cp in list(pending):
                if (cp["y0"] > GLYPH_TOP * H and cp["y0"] >= stood
                        and cp["y1"] - cp["y0"] + 1 >= tall
                        and last < cp["c0"] <= last + pad):
                    pending.remove(cp)
                    for i in cp["runs"]:
                        c, y0, y1 = runs[i]
                        lo[c] = y0 if not np.isfinite(lo[c]) else min(lo[c], y0)
                        hi[c] = y1 if not np.isfinite(hi[c]) else max(hi[c], y1)
                    last = max(last, cp["c1"])
                    grew = True
        have = np.flatnonzero(np.isfinite(lo))
        # Only what lies PAST the old end is asked again. Asked of everything,
        # the falls just spared widened the trace's reach back over its own
        # span, and on 00005 p150 that reprieved some thirty slivers of the
        # orange curve lying under the pressure trace at columns 628-799.
        later = [cp for cp in pending if cp["c0"] > end0]
        if later:
            kept_back = [cp for cp in pending if cp["c0"] <= end0]
            pending = kept_back + reprieve(later)

    if not pending:
        return sub
    out = sub.copy()
    for cp in pending:
        for i in cp["runs"]:
            c, y0, y1 = runs[i]
            out[y0:y1 + 1, c] = False
    return out


def off_top(sub, t_cols, samples):
    """The samples a curve spends off the top of its axis -> [(first, last)
    sample index, ...], empty when it never leaves.

    curve_positions(edge_blank=True) blanks a run of EDGE_RUN or more columns
    whose ink lies along the frame's top row: the plotter's clip, not a
    reading, and blank is what the client asked for there (#97). The STEP
    gap bridging (pipeline._bridge_step_gaps) joins every other gap with a
    straight line, and joined this one too — 00183 chart 31's pressure leaves
    a 0..60 axis at 966 min and came back as a line from 32 to 38 MPa across
    the seven minutes it was off the top. This is how it learns which gaps
    those are. `t_cols` is each column's time on the samples' clock."""
    sub = np.asarray(sub, bool)
    if sub.ndim != 2 or sub.shape[0] <= 2:
        return []
    idx = np.flatnonzero(sub[0])
    if not len(idx):
        return []
    samples = np.asarray(samples, float)
    t_cols = np.asarray(t_cols, float)
    out = []
    for grp in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
        if len(grp) < EDGE_RUN:
            continue
        i0 = int(np.searchsorted(samples, t_cols[grp[0]], side="left"))
        i1 = int(np.searchsorted(samples, t_cols[grp[-1]], side="right")) - 1
        if i1 >= i0:
            out.append((i0, i1))
    return out


# ---------- per-column curve position ----------

def _rolling_median(v, k):
    """Rolling median that ignores NaN (windows shrink at the ends)."""
    n = len(v)
    out = np.full(n, np.nan)
    h = k // 2
    for i in range(n):
        w = v[max(0, i - h):i + h + 1]
        w = w[np.isfinite(w)]
        if len(w):
            out[i] = np.median(w)
    return out


TURN_REACH = 4      # columns either side a turn is judged against


def _unbracketed(notch, py, ref, cols, spike_run, touch=3):
    """The notch columns that are NOT a real excursion of the pen.

    A notch is a stretch read far off the trace through pen-thin ink only, and
    curve_positions drops it as contaminant. But the pen draws exactly that
    when the curve dips (or jumps) and stays a while: 01289 p202's treating
    pressure falls from 44 to 27 MPa, runs flat there for 90 seconds and climbs
    back (#829). Its flat bottom is 12 columns of pen-thin ink a fifth of the
    plot below the 31-column trend, and it was dropped and bridged with a
    slanted line straight across the dip.

    What a contaminant does not have is the pen's own fall into it and climb
    out. So keep a stretch whose ends are each JOINED to a tall run in the
    column beside it — a vertical stroke that overlaps the stretch's ink and
    covers at least half the way back to the trend. A legend swatch or a
    neighbour's fringe sits apart from the curve and is dropped as before.
    """
    notch = sorted(notch)
    keep = set()
    i = 0
    while i < len(notch):
        j = i
        while j + 1 < len(notch) and notch[j + 1] == notch[j] + 1:
            j += 1
        c0, c1 = notch[i], notch[j]
        if all(_joined(cols, py, ref, c, side, spike_run, touch)
               for c, side in ((c0, -1), (c1, 1))):
            keep.update(range(c0, c1 + 1))
        i = j + 1
    return [c for c in notch if c not in keep]


def _joined(cols, py, ref, c, side, spike_run, touch, reach=6):
    """Is notch column c joined, on `side`, by the pen's own stroke back
    toward the trend? See _unbracketed.

    A steep fall is drawn over a few columns, each a tall run that overlaps
    the next (01289 p202's: rows 170-249, 176-256, 240-256, 245-256 into a
    flat bottom at 251-257). So walk outward through tall runs that touch,
    for up to `reach` columns, and ask whether together they climb at least
    half the way from the notch to the trend.
    """
    run = next((r for r in cols[c] if r[0] == py[c]), None) if cols[c] else None
    if run is None:
        return False
    lo, hi = run[2], run[3]
    up = ref[c] < py[c]                 # rows grow downward: the trend is above
    goal = py[c] + (ref[c] - py[c]) * 0.5
    nb = c
    for _ in range(reach):
        nb += side
        if nb < 0 or nb >= len(cols) or not cols[nb]:
            return False
        nxt = [r for r in cols[nb] if r[1] > spike_run
               and r[2] - touch <= hi and r[3] + touch >= lo]
        if not nxt:
            return False
        lo = min(r[2] for r in nxt)
        hi = max(r[3] for r in nxt)
        if (lo <= goal) if up else (hi >= goal):
            return True
    return False


def curve_positions(sub, gap=2, win=None, iters=3, spike_tol=SPIKE_TOL,
                    spike_run=SPIKE_RUN, glyphs=False, envelope=True,
                    swept_factor=None, edge_blank=False, bracketed=False):
    """One colour mask cropped to the plot -> the curve's row in each column,
    NaN where the curve is not on the page.

    This was a plain median over EVERY masked pixel in the column, which is
    only right when the column holds the curve and nothing else. Charts
    routinely put a second blob of the same colour in the same column:

      - a second series of the same hue. 00183 p40 legends both
        "Surface BU (MPa)" and "O Well (MPa)" in red, and O Well runs flat on
        the axis under the left 69% of the plot;
      - an in-plot legend swatch (00244 p20 draws its key inside the frame);
      - the anti-aliased fringe of a NEIGHBOURING curve, which lands on the
        wrong side of the hue split. On 00244 p20 the washed-out edge of the
        orange step risers, (200,173,143), reads as red.

    With two blobs the median lands BETWEEN them, halfway down the plot, and
    in the few columns where the curve itself is missing it lands on the
    contaminant alone -- the narrow plunge-to-zero notches seen on exported
    STEP charts.

    So split the column into contiguous runs and keep the run nearest a
    rolling median of the trace, re-derived from the chosen runs. The
    reference is global, so there is no seed column to get wrong: seeding on
    column 0 pins the trace to whatever the frame put there and it never
    recovers. A column holding a single run -- the overwhelming majority on
    every template -- comes out bit-identical to before.
    """
    sub = np.asarray(sub, bool)
    H, W = sub.shape
    if H == 0 or W == 0:
        return np.full(W, np.nan)
    # A printed mark inside the frame is not a second blob to choose against —
    # it is wider than the window that does the choosing. Clear it first.
    #
    # Off by default, and deliberately so. It is measured on STEP's tiled
    # reports and nowhere else: run over Halliburton 00784 it also clears 38%
    # of the magenta mask (anti-aliased flecks of the dashed pressure line,
    # the contamination hal1's own _drop_orphans exists for) and moves one
    # stage's BH Prop Conc peak by 2.8%, which may well be an improvement but
    # has not been scored against that template's printed tables. Templates
    # opt in one at a time, each with its own validation.
    if glyphs:
        # The shutdown pieces drop_glyph_islands now keeps past the curve's
        # end are tall runs, and a few tall runs among a few hundred columns
        # nudge this routine's whole-chart statistics (the pen height, the
        # rolling reference): measured over 13 STEP files, 8 channels moved by
        # about half an MPa from start to finish when they were simply traced
        # together. So trace both ways and take the recovered ink ONLY in the
        # columns the old trace gave no reading: everywhere the curve was
        # already read it reads bit-identical, and the end is added, not
        # re-read. "No reading", not "no ink": the old trace carries a curve
        # across columns it has no ink in, and on 00163 p167 it rightly held
        # the Btm Prop Conc on the floor through 17:30, where the red and
        # yellow pressures fall together and their overlap reads as orange;
        # judged by ink, the new pass took that overlap for the curve and
        # put 300 kg/m³ of proppant there. On 00119 p141 it re-drew a fall
        # the old trace had read as a step.
        base = drop_glyph_islands(sub, ends=False)
        full = drop_glyph_islands(sub, ends=True)
        if not np.array_equal(base, full):
            kw = dict(gap=gap, win=win, iters=iters, spike_tol=spike_tol,
                      spike_run=spike_run, glyphs=False, envelope=envelope,
                      swept_factor=swept_factor, edge_blank=edge_blank,
                      bracketed=bracketed)
            py0 = curve_positions(base, **kw)
            py1 = curve_positions(full, **kw)
            return np.where(np.isfinite(py0), py0, py1)
        sub = base
    cols = []                    # per column: ((run median, run height), ...)
    py = np.full(W, np.nan)
    for cx in range(W):
        ys = np.flatnonzero(sub[:, cx])
        if not len(ys):
            cols.append(())
            continue
        py[cx] = np.median(ys)
        cuts = np.flatnonzero(np.diff(ys) > gap) + 1
        # The run's REAL first and last row travel with it. The envelope step
        # below used to rebuild them as median ± height/2, which is only the
        # true extent when the run is filled evenly. At a step down it is not:
        # the ink is dense at the level the curve held and sparse through the
        # fall, so the median sits high and the rebuilt end lands OUTSIDE the
        # ink — on a 61 px run measured here, 11.5 px past it. That is a row
        # the pen never touched, and it is the spike at the right-hand drop
        # off that #656, #658 and #660 all report.
        cols.append(tuple((float(np.median(r)), int(r[-1] - r[0] + 1),
                           int(r[0]), int(r[-1]))
                          for r in np.split(ys, cuts)))
    k = win or (max(31, W // 20) | 1)
    for _ in range(iters):
        ref = _rolling_median(py, k)
        moved = False
        for cx, rs in enumerate(cols):
            if len(rs) < 2 or not np.isfinite(ref[cx]):
                continue
            best = min(rs, key=lambda t: abs(t[0] - ref[cx]))[0]
            if best != py[cx]:
                py[cx] = best
                moved = True
        if not moved:
            break
    # A column whose only ink is contaminant -- the curve has a gap there --
    # still reads far off the trace; that is the notch. Drop it and let the
    # caller's interpolation bridge the hole, which is what the eye reads off
    # the page. A genuine near-vertical move is a TALL run, so spike_run
    # keeps it.
    ref = _rolling_median(py, 31)
    notch = []
    for cx, rs in enumerate(cols):
        if not rs or not np.isfinite(py[cx]) or not np.isfinite(ref[cx]):
            continue
        hgt = next((h for m, h, _lo, _hi in rs if m == py[cx]), 1)
        if hgt <= spike_run and abs(py[cx] - ref[cx]) > spike_tol * H:
            notch.append(cx)
    if bracketed and notch:
        notch = _unbracketed(notch, py, ref, cols, spike_run)
    py[notch] = np.nan

    # Ink pinned to the TOP of the frame is a reading the chart did not make.
    #
    # When a curve leaves the top of its axis the plotting software clips it and
    # draws a flat line along the frame instead. Tracing that faithfully exports
    # the axis maximum as though it were data: on 00183 chart 31 the surface
    # pressure runs off a 0..60 axis around 968 min and we reported a dead-level
    # 60.00 MPa for 453 consecutive seconds. The client asked for exactly this —
    # "Data appears to go off the charts, exctracted data caps a straight line.
    # return as blank instead" (#97) — and he is right: off-scale is unknown,
    # and a flat cap is a number nobody measured.
    #
    # Only the top, and only a RUN of columns. The bottom edge is where a curve
    # legitimately rests at zero — proppant concentration sits there for most of
    # a stage — and blanking that would delete real data, which is the mistake
    # step_vec had to be rescued from. A single column grazing the top is a peak
    # that just touches its axis, so a clipped stretch has to last EDGE_RUN
    # columns before it is treated as a cap; the excursion above is ~75.
    if edge_blank and H > 2:
        lit = sub[0].copy()
        if lit.any():
            idx = np.flatnonzero(lit)
            for grp in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
                if len(grp) >= EDGE_RUN:
                    py[grp] = np.nan

    # Report the EXTREME of a swept column, not its middle.
    #
    # A column's ink is a run of pixels. Where the run is only as tall as the
    # pen, its middle IS the curve. But where the curve moved through a range
    # inside that column — a pressure transient, the oscillation at a step
    # down — the run spans the whole excursion, and taking its median reports
    # the centre of a swing the chart never sat at. On 00183 chart 32 the page
    # shows a band of red several MPa wide through the 21.3-minute transition
    # and we drew a smooth line down its middle. The client's instruction is
    # explicit: he wants the spikes, not the averaging.
    #
    # So a run taller than the pen is read at whichever END lies further from
    # the local trend — the top on the way up, the bottom on the way down —
    # which traces the envelope of the excursion instead of its centre. The
    # pen's own width is measured from this trace's own runs rather than
    # assumed, so a heavy line does not turn into a spike generator.
    #
    # envelope="turns" reads the extreme only where the curve TURNS. Plain
    # envelope=True takes it wherever a run is taller than the pen, and a
    # steady steep rise or fall is tall in every column: the curve enters at
    # one end and leaves at the other, the 31-column reference lags it, and
    # the end "further from the trend" flips between top and bottom from one
    # column to the next. Trican 1 (layout B) 47477 stage 43's pressure, a
    # rise that runs 1.8 -> 17.8 MPa, came out 0.6, 4.5, 10.2, 7.9, 3.0, 11.1,
    # 21.3, 18.6 — a small spike every few seconds that the chart never drew
    # (Carmine: "when the TR pressure goes up and down, the program is
    # hallucinating small spikes"). Under "turns" a swept column takes its top
    # only when that top reaches past both neighbours' (a peak), its bottom
    # only when that reaches past both of theirs (a trough), and otherwise
    # keeps the run's middle, which on a ramp IS the curve. The peak keeps
    # the height the envelope was added for.
    heights = [h for rs in cols for _m, h, _lo, _hi in rs] if envelope else []
    if heights:
        pen = float(np.median(heights))
        swept = max(3.0, (SWEPT_FACTOR if swept_factor is None
                          else swept_factor) * pen)
        turns = envelope == "turns"
        if turns:
            mid = py.copy()                 # each column's chosen run, middle
        out = py.copy() if turns else py
        for cx, rs in enumerate(cols):
            if not rs or not np.isfinite(py[cx]) or not np.isfinite(ref[cx]):
                continue
            run = next((r for r in rs if r[0] == py[cx]), None)
            if run is None or run[1] < swept:
                continue
            lo, hi = float(run[2]), float(run[3])
            if not turns:
                py[cx] = lo if abs(lo - ref[cx]) > abs(hi - ref[cx]) else hi
                continue
            # Judged against the curve's MIDDLE line a few columns either
            # side, not the next column's run: on a real, slightly noisy
            # climb single columns keep looking like tiny peaks and troughs
            # against their immediate neighbours (measured over 251 Trican 1
            # pages that cut the hallucinated spikes by only a fifth). A real
            # peak stands above the line on BOTH sides; a climb keeps going
            # higher on one of them.
            left = [mid[j] for j in range(cx - TURN_REACH, cx)
                    if 0 <= j and np.isfinite(mid[j])]
            right = [mid[j] for j in range(cx + 1, cx + 1 + TURN_REACH)
                     if j < len(mid) and np.isfinite(mid[j])]
            if not left or not right:
                continue
            peak = lo < min(left) and lo < min(right)       # rows grow downward
            trough = hi > max(left) and hi > max(right)
            if peak and not trough:
                out[cx] = lo
            elif trough and not peak:
                out[cx] = hi
            elif peak and trough:                          # a lone spike column
                out[cx] = lo if abs(lo - ref[cx]) > abs(hi - ref[cx]) else hi
        if turns:
            py = out
    return py


# ---------- main entry ----------

def extract(img, sample_sec=1.0, plot=None, glyphs=False,
            edge_blank=False, ticks_in_strip=False, tick_repairs=False,
            masks=None, palette=None):
    """Auto-calibrated extraction from a chart image (HxWx3 uint8/int array).

    Returns (samples, channels, info):
      channels = [{key,label,unit,color,values,ticks,coverage}], values np.array
      info = {plot, t0_seconds, duration_s, notes[]}
    Raises ValueError with a reason when the page can't be auto-calibrated.

    `masks` ({key: whole-image bool mask}) replaces the hue families when the
    caller knows the chart's pens better — step1 builds them from a legend's
    own colours (step1._legend_masks) — and `palette` ({key: rgb}) then says
    each one's colour, for its tick labels to be matched by (_label_pen).
    """
    img = np.asarray(img).astype(int)
    if masks is None:
        masks = hue_masks(img)
    if not masks:
        raise ValueError("no saturated series colors found")
    x0, y0, x1, y1 = plot if plot is not None else find_plot_area(img, masks)
    tcal = time_calibration(img, x0, x1, y1)
    if tcal is None:
        raise ValueError("time-axis labels could not be read")
    ta, tb = tcal
    t_start = ta + tb * x0
    n = int((ta + tb * x1) - t_start)
    if not (120 < n < 100000):
        raise ValueError(f"implausible duration {n}s from time axis")
    samples = np.arange(int(n / sample_sec)) * sample_sec

    # ticks_in_strip: see ocr_tick_strip's in_strip
    ticks = ocr_tick_strip(img, masks, 0, x0, in_strip=ticks_in_strip,
                           rows=(y0 - 25, y1 + 25), palette=palette)
    ticks = ocr_tick_strip(img, masks, x1 + 3, min(img.shape[1], x1 + 160), out=ticks,
                           in_strip=ticks_in_strip, rows=(y0 - 25, y1 + 25),
                           palette=palette)
    # the end labels of a stack sit further out than the fit may look (see
    # printed_bounds): 00248 p24's green 0.0 is 26 px under the frame
    wide = {k: [(v, y, st) for v, y, st in pts if y0 - 45 <= y <= y1 + 45]
            for k, pts in ticks.items()}
    ticks = {k: [(v, y, st) for v, y, st in pts if y0 - 25 <= y <= y1 + 25]
             for k, pts in ticks.items()}
    unowned = len(ticks.pop("?", ()))
    channels, notes = [], []
    for key, mask in masks.items():
        # tick_repairs: see _repaired_ladder
        cal = fit_ticks_guarded(ticks.get(key, []), repairs=tick_repairs)
        sub = mask[y0:y1, x0:x1]
        n_cols = sub.shape[1]
        cov = float(sub.any(axis=0).mean())
        if cov < 0.01:
            # The families come from the whole image, and a STEP page is two
            # charts: the chemical chart's magenta and the logo's blue have
            # no ink at all inside the surface chart's frame, yet every
            # surface chart of 00184/00186/00208 said "series 'magenta' /
            # 'blue': axis ticks unreadable — channel skipped" (179 lines on
            # 00208). A colour this chart does not draw is not its channel.
            continue
        if cal is None:
            notes.append(f"series '{key}': axis ticks unreadable — channel skipped")
            continue
        if cov < 0.1:
            notes.append(f"series '{key}': too sparse ({cov:.0%}) — skipped")
            continue
        a, b, ntick = cal
        # The axis bounds are printed round and sit on the frame edges. The fit
        # comes from OCR'd label centroids and lands ~1-2% off them, an error
        # that otherwise rides straight into the exported values. Snap the two
        # edges onto the tick grid and re-derive the line through them —
        # onto the printed end labels where those are plainly the edges (see
        # printed_bounds), and onto round numbers otherwise.
        pb = printed_bounds(wide.get(key, []), a, b, y0, y1)
        if pb:
            _vt, _vb, _snapped = pb[0], pb[1], True
        else:
            _vt, _vb, _snapped = snap_axis(a + b * y0, a + b * y1)
        if _snapped and abs(y1 - y0) > 1:
            # re-derive through the snapped edges so the correction reaches the
            # exported values, not just the drawing
            b = (_vb - _vt) / float(y1 - y0)
            a = _vt - b * y0
        py = curve_positions(sub, glyphs=glyphs, edge_blank=edge_blank) + y0
        vals = a + b * py
        t_cols = (ta + tb * (np.arange(n_cols) + x0)) - t_start
        if np.isfinite(vals).sum() < 50:
            continue
        # No ink means no reading: np.interp with no left/right clamps to the
        # edge value, so every gap and both tails carried a flat invented line.
        # ct.resample blanks them instead (see curve_trace.resample).
        v = ct.resample(samples, t_cols, vals)
        channels.append({"key": f"series-{key}", "label": f"Series ({key})",
                         "unit": "", "color": HUE_HEX.get(key.rstrip("2"), "#555577"),
                         "values": v, "ticks": ntick, "coverage": cov,
                         # the axis read AT the frame edges (top, bottom).
                         # Same idea as lib1's axes_frame: the Lab positions
                         # against this so a curve lands on its own ink in
                         # ghost mode instead of on a guessed 0..peak scale.
                         "axis_frame": (float(a + b * y0), float(a + b * y1))})
        if edge_blank:
            top = off_top(sub, t_cols, samples)
            if top:
                channels[-1]["off_top"] = top
    if not channels:
        raise ValueError("no channel could be calibrated; " + "; ".join(notes[:3]))
    info = {"plot": (x0, y0, x1, y1), "t0_seconds": float(t_start),
            "duration_s": int(n), "notes": notes}
    if palette:
        info["unowned_ticks"] = unowned
    return samples, channels, info
