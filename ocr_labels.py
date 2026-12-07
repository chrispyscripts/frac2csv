"""Chart labels read off the rendered page, for filings whose text layer lies.

A chart page can be perfectly drawn and still say nothing. Two shapes of it
turn up in the BCER/AER corpus:

  - the SCAN. No text layer at all: every page is a picture. The raster
    templates (step1, hal1, trican_charts, slb) already handle those — they
    OCR the axes themselves.

  - the TYPE3 FILING, which is the one this module is for. The page is
    ordinary vector artwork — the curves are real strokes, the frame is a
    real rectangle — but every string on it is set in an embedded Type3 font
    with no ToUnicode map. `page.get_text()` hands back the raw glyph codes,
    so the page LOOKS fine and extracts as control characters (00035, 00051
    on the Paramount well: 45 chart pages, 326 of 468 characters unprintable
    on the first of them). Nothing names the zone, the date, the axes or the
    curves, so frac_core drops the page and the whole file reports "no
    extractable data" — 45 charts of real vector curves, thrown away for
    want of a legend.

The geometry on those pages is exact and must stay that way: this module
reads LABELS ONLY. The page is rendered, tesseract is run over it, and the
word boxes are mapped back into the page's own coordinates so that the same
frac_core code that matches a PDF span to a legend swatch or a tick column
matches an OCR'd one. The curves themselves are never touched.

OCR output is not trusted anywhere it can become a number in a CSV. Words
below a confidence floor are dropped, and a tick column that does not fall on
a straight line is refused outright rather than repaired — see
axis_column_ok. A chart that comes back with no axis is a chart the client
sees is missing; a chart with an axis off by a factor of ten is one they do
not.
"""
import re

import fitz
import numpy as np

import auto_raster as ar

# Rendering resolution. 200 dpi puts a 6pt label at ~17px tall, which is
# comfortably above tesseract's floor, and costs ~0.15s to render and ~0.5s
# to read for a whole page — worth paying only on the pages that need it,
# which is why every entry point here is gated on `garbled`.
DPI = 200

# Page segmentation: 11 is "sparse text, no particular order", which is what
# a chart is — a title, a legend, two columns of tick numbers and a caption,
# with white space everywhere between. The paragraph modes weld the tick
# columns into running text.
PSM = 11

# Confidence floors. A misread NAME costs nothing: it fails the alias table
# and the curve is reported unnamed. A misread NUMBER becomes an axis full
# scale and rides into every value in the column, so it is held to a much
# higher bar and then still has to lie on the axis's own straight line.
TEXT_CONF = 30.0
NUMBER_CONF = 70.0

# Ink box -> line box: how much of its own height a word's box grows by at
# the top and at the bottom. Digits carry no descender and most caps no
# ascender, so their ink is about 0.7em against a 1.2em line; 0.25 each side
# lands on 1.5x the ink, close enough to make OCR'd boxes abut where PDF
# spans do without letting two lines of a legend touch.
_LINE_BOX_PAD = 0.25

# What counts as an unusable text layer. The same test frac_core's caller
# uses to explain an empty file (pipeline._why_nothing), kept in one place:
# more than a token amount of text, and more of it printable than not.
_MIN_PRINTABLE = 20


def available():
    """True when there is a tesseract to run (bundled, or on PATH)."""
    return ar.available()


def _cache(page):
    """Per-document store, so a 382-page filing renders each page once."""
    doc = getattr(page, "parent", None)
    if doc is None:
        return None
    try:
        store = doc._ocr_label_cache
    except AttributeError:
        store = {}
        try:
            doc._ocr_label_cache = store
        except Exception:
            return None
    return store


def garbled(page):
    """True when this page's text layer cannot be read as text.

    Both the empty case and the Type3 case: no printable characters worth
    the name, or more control characters than printable ones. Asked several
    times per page by the callers below, so the answer is cached with the
    OCR itself.
    """
    store = _cache(page)
    key = ("garbled", getattr(page, "number", None))
    if store is not None and key in store:
        return store[key]
    try:
        text = page.get_text() or ""
    except Exception:
        return False
    good = sum(1 for ch in text if ch.isprintable() and not ch.isspace())
    bad = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\r\t")
    out = not (good > _MIN_PRINTABLE and good > bad)
    if store is not None:
        store[key] = out
    return out


def words(page, dpi=DPI):
    """[{text, rect, conf, line}] for the page, in PAGE coordinates.

    `rect` is a fitz.Rect in the same space `page.get_text` and
    `page.get_drawings` report — which for a /Rotate 90 page is NOT the space
    the render is in, so every box is put back through the page's own
    derotation matrix. Get that wrong and every label lands on the far side
    of the sheet from the thing it names.
    """
    store = _cache(page)
    key = (page.number, dpi)
    if store is not None and key in store:
        return store[key]
    out = []
    if available():
        try:
            out = _render_and_read(page, dpi)
        except Exception:
            out = []
    if store is not None:
        store[key] = out
    return out


# A page can be drawn sideways without saying so. /Rotate 90 is honoured by
# the renderer and handled by the derotation below, but Halliburton's IFS
# report lays its charts out rotated INSIDE an upright page — 00971 p119 is
# a landscape chart on a portrait sheet — and tesseract reads a column of
# turned letters as "Us Ze Ga =o Ox aO". Three passes, and the turn that
# reads best wins; only garbled pages pay for it, and only the good pass's
# boxes are kept.
_TURNS = (0, 1, 3)
# what "reads best" means: total confidence over words that are actually
# words. A page of turned text still returns plenty of one-character noise.
_SCORE_MIN_CONF = 60.0
_SCORE_MIN_LEN = 3
# ...and when the upright pass has already read this many real words, the
# page is upright and the other two turns are not worth their second and
# third of a second on every chart page of a 382-page filing.
_UPRIGHT_ENOUGH = 8


def _words_read(boxes):
    return sum(1 for b in boxes
               if b["conf"] >= _SCORE_MIN_CONF and len(b["text"]) >= _SCORE_MIN_LEN)


def _score(boxes):
    return sum(b["conf"] for b in boxes
               if b["conf"] >= _SCORE_MIN_CONF and len(b["text"]) >= _SCORE_MIN_LEN)


def _unturn(box, k, w, h):
    """A box read off np.rot90(img, k) -> the same box in img's pixels."""
    x0, y0, x1, y1 = box
    if k == 0:
        return x0, y0, x1, y1
    if k == 1:      # counter-clockwise: rotated (x, y) came from (w-1-y, x)
        pts = [(w - 1 - y, x) for x in (x0, x1) for y in (y0, y1)]
    else:           # k == 3, clockwise: rotated (x, y) came from (y, h-1-x)
        pts = [(y, h - 1 - x) for x in (x0, x1) for y in (y0, y1)]
    xs = [q[0] for q in pts]
    ys = [q[1] for q in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _render_and_read(page, dpi):
    pix = page.get_pixmap(dpi=dpi)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    if pix.n == 4:
        img = img[..., :3]
    elif pix.n == 1:
        img = np.repeat(img, 3, axis=2)
    h, w = img.shape[0], img.shape[1]
    # No whitelist: these are chart titles, legends and captions, and
    # restricting the alphabet on running text costs more than it buys.
    boxes = ar.ocr_boxes(img.astype(int), psm=PSM, whitelist="")
    best_k = 0
    if _words_read(boxes) < _UPRIGHT_ENOUGH:
        best = _score(boxes)
        for k in _TURNS[1:]:
            alt = ar.ocr_boxes(np.rot90(img, k).astype(int), psm=PSM,
                               whitelist="")
            got = _score(alt)
            if got > best:
                best_k, best, boxes = k, got, alt
    for b in boxes:
        # Tesseract reports the INK; a PDF span reports the LINE BOX, which
        # is taller by the ascent and descent the glyphs happen not to use.
        # The difference is not cosmetic: frac_core groups tick labels into
        # rows by whether their boxes abut, and this chart stacks its three
        # value axes 6.1pt apart — spans overlap there, bare digit ink sits
        # 2.2pt clear, and the three axes came back as one column of 900
        # with the rate axis reading 900 m3/min. Restore the line box, in
        # the pass's OWN orientation, where the text runs left to right.
        pad = _LINE_BOX_PAD * (b["y1"] - b["y0"])
        b["y0"] -= pad
        b["y1"] += pad
        if best_k:
            b["x0"], b["y0"], b["x1"], b["y1"] = _unturn(
                (b["x0"], b["y0"], b["x1"], b["y1"]), best_k, w, h)
    scale = 72.0 / dpi
    derot = page.derotation_matrix
    out = []
    for b in boxes:
        r = fitz.Rect(b["x0"] * scale, b["y0"] * scale,
                      b["x1"] * scale, b["y1"] * scale)
        r = r * derot
        r.normalize()
        out.append({"text": b["text"], "rect": r, "conf": b["conf"],
                    "line": b["line"], "i": len(out),
                    # the box in the RENDER, kept because reading order and
                    # "the next word to the right" only exist there: on a
                    # /Rotate 90 page a line runs UP the page's own y axis
                    "rbox": (b["x0"], b["y0"], b["x1"], b["y1"])})
    return out


def _lines(page, dpi=DPI, min_conf=TEXT_CONF):
    """Words grouped back into the lines tesseract found them on."""
    groups = {}
    for w in words(page, dpi):
        if w["conf"] >= min_conf:
            groups.setdefault(w["line"], []).append(w)
    out = []
    for ws in groups.values():
        # Reading order is the order tesseract emitted the words in, and
        # nothing else. Sorting by position spelt every title on a /Rotate 90
        # page in reverse ("Surface ... (Surf: Paramount"), and on a page
        # whose content is drawn sideways inside an upright sheet there is no
        # page-space axis that runs the right way at all.
        ws.sort(key=lambda w: w["i"])
        xs = [w["rect"] for w in ws]
        rect = fitz.Rect(min(r.x0 for r in xs), min(r.y0 for r in xs),
                         max(r.x1 for r in xs), max(r.y1 for r in xs))
        out.append((rect, " ".join(w["text"] for w in ws)))
    return out


# A leading apostrophe or bullet is the commonest OCR artefact on a legend
# entry drawn hard against its colour swatch ("'Combined Slurry Rate
# (m*/min)"), and it is enough to miss the alias table by.
_EDGE_JUNK = re.compile(r"^[^0-9A-Za-z(]+|[^0-9A-Za-z)%³]+$")


# ---- one span at a time: the page's own boxes, our reading of the ink ----
#
# A Type0 font with no ToUnicode map (00575, BJ JobMaster 2018) gives every
# span its true box and colour and a text of control characters. The whole-
# page OCR above misses those pages' tick digits and rotated axis titles,
# but a crop of one span's box, rendered five times over and stood upright
# when the line runs vertically, reads as a single line of text. Five
# seconds a page for thirty spans.
SPAN_SCALE = 5.0
SPAN_PAD = 1.5


def span_text(page, bbox, direction=(1.0, 0.0)):
    """The text inside one PDF span's box, by OCR of its rendering.
    `direction` is the line's `dir` from page.get_text("dict"); vertical
    text is turned to read left to right. '' when nothing reads."""
    if not available():
        return ""
    store = _cache(page)
    key = ("span", getattr(page, "number", None),
           tuple(round(v, 1) for v in bbox), tuple(round(v, 2) for v in direction))
    if store is not None and key in store:
        return store[key]
    out = ""
    try:
        r = fitz.Rect(bbox) + (-SPAN_PAD, -SPAN_PAD, SPAN_PAD, SPAN_PAD)
        pix = page.get_pixmap(matrix=fitz.Matrix(SPAN_SCALE, SPAN_SCALE), clip=r)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)
        img = img[..., :3] if pix.n >= 3 else np.repeat(img, 3, axis=2)
        if abs(direction[0]) < 0.5:
            # text running up the page (dir (0, -1)) is turned clockwise to
            # read; running down, counter-clockwise
            img = np.rot90(img, 3 if direction[1] < 0 else 1)
        out = ar.ocr_line(np.ascontiguousarray(img).astype(int), psm=7).strip()
        # the superscript in "m³/min" and "kg/m³" reads as *, ? or ³
        out = re.sub(r"(?<=m)[*?\u00b3](?=/|\)|$)", "3", out)
    except Exception:
        out = ""
    if store is not None:
        store[key] = out
    return out


def span_texts(page, spans):
    """[(bbox, direction), ...] -> [text, ...], read in ONE tesseract call.

    span_text costs a tesseract start per span, a quarter second each: a
    JobMaster chart page in a character-less font has sixty spans and
    took 15 s to read, and 00584's 108 chart pages ran past the batch
    runner's budget. Here every span's crop is stacked into one tall
    image with white gutters between, read once, and the words handed
    back to the crop whose band they fell in — so a line tesseract
    merges or splits still lands on the right span.
    """
    if not available() or not spans:
        return [""] * len(spans)
    store = _cache(page)
    keys = [("span", getattr(page, "number", None), tuple(round(v, 1) for v in b),
             tuple(round(v, 2) for v in d)) for b, d in spans]
    out = [store.get(k) if store is not None else None for k in keys]
    todo = [i for i, t in enumerate(out) if t is None]
    if not todo:
        return out
    crops = []
    for i in todo:
        bbox, direction = spans[i]
        try:
            r = fitz.Rect(bbox) + (-SPAN_PAD, -SPAN_PAD, SPAN_PAD, SPAN_PAD)
            pix = page.get_pixmap(matrix=fitz.Matrix(SPAN_SCALE, SPAN_SCALE), clip=r)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
                pix.height, pix.width, pix.n)
            img = img[..., :3] if pix.n >= 3 else np.repeat(img, 3, axis=2)
            if abs(direction[0]) < 0.5:
                img = np.rot90(img, 3 if direction[1] < 0 else 1)
            crops.append((i, np.ascontiguousarray(img)))
        except Exception:
            crops.append((i, None))
    gutter = 40
    W = max((c.shape[1] for _, c in crops if c is not None), default=0) + 2 * gutter
    H = sum((c.shape[0] + gutter for _, c in crops if c is not None), gutter)
    texts = {i: "" for i, _ in crops}
    if W > 2 * gutter and H > gutter:
        sheet = np.full((H, W, 3), 255, np.uint8)
        bands = []
        y = gutter
        for i, c in crops:
            if c is None:
                continue
            sheet[y:y + c.shape[0], gutter:gutter + c.shape[1]] = c
            bands.append((i, y, y + c.shape[0]))
            y += c.shape[0] + gutter
        words = {i: [] for i, _, _ in bands}
        try:
            boxes = ar.ocr_boxes(sheet.astype(int), psm=6, whitelist="")
        except Exception:
            boxes = []
        for b in boxes:
            t = (b.get("text") or "").strip()
            if not t:
                continue
            cy = (b["y0"] + b["y1"]) / 2.0
            for i, y0, y1 in bands:
                if y0 - gutter / 2 <= cy < y1 + gutter / 2:
                    words[i].append((b["x0"], t))
                    break
        for i in words:
            t = " ".join(t for _x, t in sorted(words[i]))
            texts[i] = re.sub(r"(?<=m)[*?\u00b3](?=/|\)|$)", "3", t)
    for i in todo:
        out[i] = texts.get(i, "")
        if store is not None:
            store[keys[i]] = out[i]
    return out


# ---- labels drawn as glyph OUTLINES: no text layer, no span boxes ----
#
# The third shape of a lying page. 01247-01254 (Ovintiv's 2025 Tower Lake pad,
# BJ) and 00730 print their BJ charts with every character converted to a
# filled path: no font, no span, `page.get_text()` empty on the chart and on
# nearly every other page of the filing. span_texts has no boxes to crop, and
# the whole-page pass reads the title and legend but not the slanted clock
# labels or the turned axis titles (#774: nine files, every chart skipped,
# all nine "No extractable data").
#
# The page's own drawing order puts the strings back together. Each glyph is
# one path, a string's glyphs are drawn one after another, so a run of
# consecutive paths of the same ink, each beside the last, IS a string — its
# box, its colour and its direction come straight from the geometry. Only the
# characters are unknown, and those are read by redrawing each string ALONE
# onto a scratch page, stood upright, and reading the whole stack in one
# tesseract call. Nothing else on the page is in the image: no tick mark
# welded to a digit, no gridline through a slanted label.
OUTLINE_GLYPH_MAX = 16.0      # pt; no glyph box is bigger than this
OUTLINE_SCALE = 5.0           # same magnification span_texts reads at
OUTLINE_MAX_GROUPS = 300      # past this the page is a table, not a chart
_OUTLINE_SNAP_DEG = 10.0      # a string this close to a right angle is one
_OUTLINE_GAP = 1.0            # break when the next glyph is this many glyph
                              # sizes clear of the last


def _cd_rect(d):
    return fitz.Rect(d["rect"])


def _glyph_box_ok(r):
    if r.width > OUTLINE_GLYPH_MAX or r.height > OUTLINE_GLYPH_MAX:
        return False
    # a degenerate sliver
    return not (min(r.width, r.height) < 0.05 or max(r.width, r.height) < 0.4)


# The flattening that outlined 00956-00959's labels (#311-#313, #354) MERGED
# a run of glyphs that are plain rectangles into one path: the "ll" of
# "Well", a well letter "I" and the dash after it are one path of four
# rectangles, 16.8pt wide (00956 p193), so it failed the glyph-size test, the
# title broke in two around the hole ("<id> - We" and "Stage 01") and detect,
# which wants the well id and the stage on one line, saw no chart. Such a
# path is split back into its rectangles, each its own glyph, but only when
# it sits IN a string: few rectangles, each glyph-sized, on one line, each
# beside the last, and a glyph of the same ink drawn right before or after
# it. A dashed gridline (dozens of dashes, no glyph beside it) and a frame
# side (too big) stay out.
_BAR_RUN_MAX = 8


def _bar_run(d):
    """The rectangles of a merged run of bar glyphs, or None."""
    items = d.get("items") or []
    if not 2 <= len(items) <= _BAR_RUN_MAX or any(it[0] != "re" for it in items):
        return None
    rects = [fitz.Rect(it[1]).normalize() for it in items]
    if not all(_glyph_box_ok(r) for r in rects):
        return None
    box = _cd_rect(d)
    if min(box.width, box.height) > OUTLINE_GLYPH_MAX:
        return None                           # not one line of text
    size = max(max(max(r.width, r.height) for r in rects), 2.0)
    for a, b in zip(rects, rects[1:]):
        gap = max(b.x0 - a.x1, a.x0 - b.x1, b.y0 - a.y1, a.y0 - b.y1, 0.0)
        if gap > _OUTLINE_GAP * size:
            return None
    return rects


def _glyph_paths(page):
    """The filled paths small enough to be glyphs, in drawing order.

    A merged run of bar glyphs (see _bar_run) comes back as one entry per
    rectangle, all carrying the path's seqno, in the order they are drawn.
    """
    out, runs = [], []
    for d in page.get_cdrawings():
        if d.get("type") != "f" or d.get("fill") is None:
            continue
        fill = tuple(d["fill"])
        if len(fill) == 3 and min(fill) > 0.9:
            continue                          # white: a mask, not ink
        r = _cd_rect(d)
        if not _glyph_box_ok(r):
            if r.width > OUTLINE_GLYPH_MAX or r.height > OUTLINE_GLYPH_MAX:
                rects = _bar_run(d)
                if rects:
                    runs.append((d.get("seqno", 0), r, fill, d, rects))
            continue
        out.append((d.get("seqno", 0), r, fill, d))
    if runs:
        near = {g[0]: g for g in out}
        for seq, box, fill, d, rects in runs:
            nb = [near.get(seq - 1), near.get(seq + 1)]
            reach = 2.0 * max(max(max(q.width, q.height) for q in rects), 2.0)
            if not any(g is not None and g[2] == fill
                       and fitz.Rect(g[1].x0 - reach, g[1].y0 - reach,
                                     g[1].x1 + reach, g[1].y1 + reach).intersects(box)
                       for g in nb):
                continue
            for k, q in enumerate(rects):
                e = dict(d)
                e["items"] = [d["items"][k]]
                e["rect"] = q
                out.append((seq, q, fill, e))
    out.sort(key=lambda g: g[0])          # stable: a run keeps its order
    return out


def _direction(rects):
    """The unit vector a string of glyph boxes runs along, first to last.

    The boxes' centres weighted by their area, so a period or a hyphen —
    small and off the line the digits sit on — cannot tilt "0.00" off the
    horizontal. Snapped to a right angle when within _OUTLINE_SNAP_DEG.
    """
    if len(rects) < 2:
        return (1.0, 0.0)
    c = np.array([((r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0) for r in rects])
    w = np.array([max(r.width * r.height, 1e-3) for r in rects])
    m = (c * w[:, None]).sum(axis=0) / w.sum()
    d = c - m
    cov = (d * w[:, None]).T @ d
    vals, vecs = np.linalg.eigh(cov)
    u = vecs[:, int(np.argmax(vals))]
    if np.dot(u, c[-1] - c[0]) < 0:
        u = -u
    ang = np.degrees(np.arctan2(u[1], u[0]))
    for snap in (-180.0, -90.0, 0.0, 90.0, 180.0):
        if abs(ang - snap) <= _OUTLINE_SNAP_DEG:
            ang = snap
    rad = np.radians(ang)
    ux, uy = float(np.cos(rad)), float(np.sin(rad))
    return (0.0 if abs(ux) < 1e-9 else ux, 0.0 if abs(uy) < 1e-9 else uy)


def outline_groups(page):
    """[{rect, dir, n, color, paths}] — the page's outlined strings, unread.

    Geometry only, no OCR: cheap enough to ask of every textless page, which
    is what lets a template decide whether the page is worth reading.
    """
    groups, cur = [], []

    def close():
        if cur:
            rects = [g[1] for g in cur]
            box = fitz.Rect(rects[0])
            for r in rects[1:]:
                box |= r
            groups.append({"rect": box, "dir": _direction(rects),
                           "n": len(cur), "color": cur[0][2],
                           "paths": [g[3] for g in cur]})

    for g in _glyph_paths(page):
        if cur:
            seq, r, fill = g[0], g[1], g[2]
            pseq, pr, pfill = cur[-1][0], cur[-1][1], cur[-1][2]
            size = max(max(x[1].width, x[1].height) for x in cur[-3:])
            size = max(size, r.width, r.height, 2.0)
            gap = max(r.x0 - pr.x1, pr.x0 - r.x1, r.y0 - pr.y1, pr.y0 - r.y1, 0.0)
            # the same seqno twice is one merged path split back into its
            # glyphs (_glyph_paths), so those are consecutive too
            if seq not in (pseq, pseq + 1) or fill != pfill \
                    or gap > _OUTLINE_GAP * size \
                    or _off_the_line(cur, r, size):
                close()
                cur = []
        cur.append(g)
    close()
    return groups


def _off_the_line(cur, r, size):
    """Does glyph box `r` fail to CONTINUE the string so far?

    A table cell prints "Type" over "Sand" 1.2pt apart and draws them one
    after the other, so they pass the adjacency test; joined, they made one
    string running 21 degrees downhill, and on 01116's report pages three of
    those looked like a slanted clock axis. The next glyph of a string lies
    AHEAD of the last along the line the string already runs, and not far
    off that line.
    """
    # The line is drawn through the FULL-SIZE glyphs only. A period or a
    # hyphen sits off the centre line of the digits around it, so "5." alone
    # points 35 degrees downhill, and judged against that "5.00" broke after
    # its period on every additive-page tick of 01247.
    area = lambda q: q.width * q.height                        # noqa: E731
    big = max(area(g[1]) for g in cur)
    ref = [g[1] for g in cur if area(g[1]) >= 0.25 * big]
    if len(ref) < 2:
        return False
    c = lambda q: ((q.x0 + q.x1) / 2.0, (q.y0 + q.y1) / 2.0)   # noqa: E731
    (fx, fy), (px, py), (nx, ny) = c(ref[0]), c(ref[-1]), c(r)
    ux, uy = px - fx, py - fy
    norm = (ux * ux + uy * uy) ** 0.5
    if norm < 0.5 * size:
        return False
    ux, uy = ux / norm, uy / norm
    vx, vy = nx - px, ny - py
    along = vx * ux + vy * uy
    perp = abs(vx * uy - vy * ux)
    return along < -0.3 * size or perp > 0.6 * size


def _draw_upright(groups, scale):
    """Every string redrawn alone and upright, one band each -> (img, bands).

    Bands are (index, y0, y1) in the image's pixels. The glyphs are the
    page's own paths, rotated so the string reads left to right; the fill
    rule is the path's own, so the counters of 0, 6, 8 and 9 stay open.
    """
    tmp = fitz.open()
    placed, bands = [], []
    gutter = 8.0
    y, width = gutter, 0.0
    for gi, g in enumerate(groups):
        ux, uy = g["dir"]
        nx, ny = -uy, ux                     # the reading frame's "down"
        xs, ys = [], []
        for d in g["paths"]:
            r = _cd_rect(d)
            for p in (r.tl, r.tr, r.bl, r.br):
                xs.append(p.x * ux + p.y * uy)
                ys.append(p.x * nx + p.y * ny)
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        M = fitz.Matrix(ux, nx, uy, ny, gutter - x0, y - y0)
        placed.append((g, M))
        bands.append((gi, y, y + (y1 - y0)))
        width = max(width, (x1 - x0) + 2 * gutter)
        y += (y1 - y0) + gutter
    page = tmp.new_page(width=max(width, 20.0), height=y + gutter)
    for g, M in placed:
        for d in g["paths"]:
            sh = page.new_shape()
            for it in d["items"]:
                k = it[0]
                if k == "l":
                    sh.draw_line(fitz.Point(it[1]) * M, fitz.Point(it[2]) * M)
                elif k == "c":
                    sh.draw_bezier(*(fitz.Point(p) * M for p in it[1:5]))
                elif k == "re":
                    sh.draw_quad(fitz.Rect(it[1]).quad * M)
                elif k == "qu":
                    sh.draw_quad(fitz.Quad(it[1]) * M)
            sh.finish(fill=(0, 0, 0), color=None,
                      even_odd=bool(d.get("even_odd")),
                      closePath=bool(d.get("closePath")))
            sh.commit()
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    img = img[..., :3] if pix.n >= 3 else np.repeat(img, 3, axis=2)
    return (np.ascontiguousarray(img),
            [(gi, y0 * scale, y1 * scale) for gi, y0, y1 in bands],
            gutter * scale)


def _read_bands(img, bands, gutter, psm):
    """{band index: [(x0, text, conf)]} — one tesseract call over a stack."""
    try:
        boxes = ar.ocr_boxes(img.astype(int), psm=psm, whitelist="")
    except Exception:
        boxes = []
    words = {gi: [] for gi, _a, _b in bands}
    for b in boxes:
        t = (b.get("text") or "").strip()
        if not t:
            continue
        cy = (b["y0"] + b["y1"]) / 2.0
        for gi, y0, y1 in bands:
            if y0 - gutter / 2 <= cy < y1 + gutter / 2:
                words[gi].append((b["x0"], t, b["conf"]))
                break
    return words


def _string_of(ws):
    """(text, conf) of one string's words."""
    ws = sorted(ws)
    t = " ".join(w[1] for w in ws)
    t = re.sub(r"(?<=m)[*?\u00b3](?=/|\)|$)", "3", t)
    t = t.replace("\u2014", "-").replace("\u2013", "-")
    # The string is as sure as its least sure WORD — but a lone symbol is
    # not a word anyone keys on. BJ titles its wells "Well Ø", tesseract
    # reads the Ø as "@" at confidence 15 on some pages and 83 on others,
    # and the minimum over every word threw away 01247 p222's whole title.
    alnum = [w[2] for w in ws if any(ch.isalnum() for ch in w[1])]
    conf = min(alnum) if alnum else min((w[2] for w in ws), default=-1.0)
    return t, conf


# A string the stacked read is unsure of is read again ON ITS OWN. Tesseract
# reads a stack as one block, so what it makes of one line depends on the
# lines around it: 01250 p305's title came back "...-17Wé6 - Well C" at 51
# once its neighbours' tick labels read whole, and "...-17W6" at 92 when they
# did not. Alone, as a single line, it reads the same every time.
_OUTLINE_REREAD_BELOW = 80.0
_OUTLINE_REREAD_MAX = 12          # per page: a bound on the extra calls


def outline_spans(page, accept=None):
    """[{text, rect, dir, n, color, conf}] for a page whose labels are outlines.

    `rect` is the INK box of the string in page space (unrotated, as
    get_drawings reports it) — tighter than a PDF span's line box, which
    callers that place labels on gridlines must allow for. `conf` is the
    lowest confidence of any word in the string that holds a letter or a
    digit, -1 when nothing read.

    `accept(groups)` is the caller's own cheap look at the geometry before
    any OCR is paid for; a page it refuses comes back [] and is remembered.
    """
    store = _cache(page)
    key = ("outline", getattr(page, "number", None),
           getattr(accept, "__name__", None))
    if store is not None and key in store:
        return store[key]
    out = []
    try:
        groups = outline_groups(page)
        if groups and len(groups) <= OUTLINE_MAX_GROUPS and available() \
                and (accept is None or accept(groups)):
            img, bands, gutter = _draw_upright(groups, OUTLINE_SCALE)
            words = _read_bands(img, bands, gutter, psm=6)
            read = [_string_of(words[gi]) for gi in range(len(groups))]
            # longest first: a title outranks a stray tick when the bound bites
            again = sorted((gi for gi, (t, c) in enumerate(read)
                            if c < _OUTLINE_REREAD_BELOW and groups[gi]["n"] >= 2),
                           key=lambda gi: -groups[gi]["n"])
            for gi in again[:_OUTLINE_REREAD_MAX]:
                im1, b1, g1 = _draw_upright([groups[gi]], OUTLINE_SCALE)
                t1, c1 = _string_of(_read_bands(im1, b1, g1, psm=7)[0])
                if c1 > read[gi][1]:
                    read[gi] = (t1, c1)
            for g, (t, conf) in zip(groups, read):
                out.append({"text": t, "rect": fitz.Rect(g["rect"]),
                            "dir": g["dir"], "n": g["n"],
                            "color": g["color"], "conf": conf})
    except Exception:
        out = []
    if store is not None:
        store[key] = out
    return out


def outline_numeric_spans(page):
    """numeric_spans' answer read off the page's outlined strings instead.

    [(bbox, value)] for every string that is a bare number, held to the same
    NUMBER_CONF. The box is the string's ink box grown to a line box across
    the direction it runs, by the same _LINE_BOX_PAD the page pass adds, so
    a tick run's labels abut as they do there: 00228 p74 prints "15" in red
    and "500" in teal 3.2pt apart at one tick, and as bare ink the two were
    two columns.
    """
    out = []
    for s in outline_spans(page):
        t = (s["text"] or "").strip().replace(",", "")
        if s["conf"] < NUMBER_CONF or not _NUMBER.fullmatch(t):
            continue
        r = fitz.Rect(s["rect"])
        ux, uy = s["dir"]
        if abs(ux) >= abs(uy):
            pad = _LINE_BOX_PAD * r.height
            r.y0, r.y1 = r.y0 - pad, r.y1 + pad
        else:
            pad = _LINE_BOX_PAD * r.width
            r.x0, r.x1 = r.x0 - pad, r.x1 + pad
        out.append((tuple(r), float(t)))
    return out


def text_spans(page):
    """[(bbox, text)] for every OCR'd line carrying a letter.

    The same shape frac_core._text_spans returns from the PDF, and at the
    same grain: a legend entry is ONE label, not the four words it OCRs
    into, because it has to be matched to the swatch beside it as a whole.
    """
    out = []
    for rect, text in _lines(page):
        t = _EDGE_JUNK.sub("", text).strip()
        if t and any(c.isalpha() for c in t):
            out.append((tuple(rect), t))
    return out


_NUMBER = re.compile(r"-?\d{1,7}(?:\.\d{1,3})?$")


def numeric_spans(page):
    """[(bbox, value)] for every OCR'd word that is a bare number.

    Word grain, not line grain: a tick label is one number, and the axis
    fitting downstream needs each one's own position.
    """
    out = []
    for w in words(page):
        if w["conf"] < NUMBER_CONF:
            continue
        t = w["text"].strip().replace(",", "")
        if _NUMBER.fullmatch(t):
            out.append((tuple(w["rect"]), float(t)))
    return out


# "Zone 1" is the single most valuable string on a CalFrac chart and the one
# the full-page pass is worst at: a lone "1" beside a word, in a proportional
# serif face, at 200 dpi, comes back as "|" or "I" about as often as as
# itself. Guessing at it is not an option — "Zone I" read as zone 1 is right
# until the day it is zone 7 — so the caption is READ AGAIN, from its own
# strip at 600 dpi, WITH the word in front of it.
#
# Keeping "Zone" in the crop is the whole trick. Cropped to the digit alone
# and given a digits-only alphabet, tesseract read "Zone 1" as 7 and "Zone
# 17" as 7 (and "Zone 3B" as 38, which would have invented a stage 38); with
# the word for company it read all 11 captions on the well correctly,
# suffix and all. Two page-segmentation modes must agree before the number
# is used at all.
_STAGE_WORD = re.compile(r"(?:zone|stage|interval)$", re.I)
# how far right of the caption word the number can be, in multiples of the
# word's own height
_STAGE_REACH = 4.0
_STAGE_DPI = 600
_STAGE_WL = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 ")
_STAGE_RE = re.compile(r"(?:zone|stage|interval)\s*[:.]?\s*(\d{1,2})", re.I)


def stage_number(page, dpi=DPI):
    """The zone/stage number the page captions itself with, as a string.

    Digits only, dropping any re-treat letter, because that is exactly what
    frac_core.detect_text_meta takes off a readable page — an OCR'd chart
    and its vector twin must not disagree about what a stage is called.
    """
    ws = words(page, dpi)
    heads = [w for w in ws if _STAGE_WORD.fullmatch(w["text"].strip(" :."))]
    scale = 72.0 / dpi
    for head in heads[:3]:
        # The number is the next word or two ON THE SAME LINE. Taking "the
        # box to the right" instead only works while the page is upright,
        # and IFS draws its charts sideways inside a portrait sheet.
        mates = sorted((w for w in ws if w["line"] == head["line"]
                        and w["i"] > head["i"]), key=lambda w: w["i"])[:2]
        x0, y0, x1, y1 = head["rbox"]
        h = max(1.0, y1 - y0)
        for m in mates:
            mx0, my0, mx1, my1 = m["rbox"]
            x0, y0 = min(x0, mx0), min(y0, my0)
            x1, y1 = max(x1, mx1), max(y1, my1)
        if not mates:
            x1 += h * _STAGE_REACH
        pad = h * 0.4
        clip = fitz.Rect((x0 - pad) * scale, (y0 - pad) * scale,
                         (x1 + pad) * scale, (y1 + pad) * scale)
        try:
            img = _clip_image(page, clip, _STAGE_DPI)
        except Exception:
            continue
        seen = set()
        for psm in (6, 7):
            got = " ".join(w[0] for w in ar.ocr_words(img, psm=psm,
                                                      whitelist=_STAGE_WL))
            m = _STAGE_RE.search(got)
            if m:
                seen.add(str(int(m.group(1))))
        # A mode that read no number at all has not contradicted anything —
        # "Zone l" is a failure, not a second opinion. A mode that read a
        # DIFFERENT number has, and then neither is used.
        if len(seen) == 1:
            return seen.pop()
    return None


def _clip_image(page, clip, dpi):
    """One region of the page, rendered large and matted on white.

    The white margin is not cosmetic: tesseract's layout analysis needs
    somewhere to put a page and reads a glyph flush to the edge of its
    image far less reliably.
    """
    pix = page.get_pixmap(dpi=dpi, clip=clip)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)
    if pix.n == 4:
        img = img[..., :3]
    elif pix.n == 1:
        img = np.repeat(img, 3, axis=2)
    pad = np.full((img.shape[0] + 80, img.shape[1] + 80, 3), 255, np.uint8)
    pad[40:40 + img.shape[0], 40:40 + img.shape[1]] = img
    return pad.astype(int)


def page_text(page):
    """The page's text — OCR'd when the real one cannot be read.

    Line order follows the RENDER, top to bottom, so the first line is the
    chart's title exactly as a reader sees it. Templates key on that.
    """
    if not garbled(page):
        try:
            return page.get_text() or ""
        except Exception:
            return ""
    rot = page.rotation_matrix
    lines = [(rect * rot, text) for rect, text in _lines(page)]
    lines.sort(key=lambda lt: (round(lt[0].y0, 1), lt[0].x0))
    return "\n".join(text for _r, text in lines)


# A tick ladder printed SIDEWAYS, read by standing the strip up.
#
# The MView portrait sheets print their time axis rotated: "0 5 10 15 20 25"
# runs bottom-to-top up the right-hand side of the plot. The full-page pass
# reads those digits unreliably — on 00339 it got 6 of them on page 61 and 2
# on page 238 — and the reason it does not simply retry rotated is
# _UPRIGHT_ENOUGH: these pages read plenty of OTHER numbers upright, so the
# rotated retry never fires.
#
# Two ticks is not an axis. Page 238's stage came out with no duration at all
# and was thrown away, and 97 of 00339's chart pages failed the same way —
# more than three times every other cause put together.
#
# Cropping the strip and rotating it so the digits stand up reads the ladder
# whole: 5 ticks on p238 where the page pass found 2, 8 on p61 where it found
# 6, and the durations it fits agree exactly with the ones the page pass gets
# right (40 on p61, 120 on p86).
_TICK_STRIP_DPI = 260
_TICK_STRIP_PAD = 40           # _clip_image's own white matting
_TICK_NUM = re.compile(r"-?\d{1,4}")


def rotated_tick_column(page, clip, dpi=_TICK_STRIP_DPI, turn=3):
    """[(page-axis position, value)] for a tick ladder printed sideways.

    `clip` is the strip the ticks sit in. `turn` is the np.rot90 count that
    stands the digits up — 3 for a ladder reading bottom-to-top, which is
    what these sheets print.

    Positions come back in PAGE units along the clip's long axis, so the
    caller fits them exactly as it fits the ones read from the page itself.
    """
    if not available():
        return []
    try:
        img = np.asarray(_clip_image(page, clip, dpi), dtype=np.uint8)
    except Exception:
        return []
    if turn % 2 == 0:
        return []                       # a half turn leaves them sideways
    height = img.shape[0]
    try:
        boxes = ar.ocr_boxes(np.rot90(img, turn).astype(int), psm=6,
                             whitelist="0123456789")
    except Exception:
        return []
    scale = 72.0 / dpi
    out = []
    for b in boxes:
        text = b["text"].strip()
        if not _TICK_NUM.fullmatch(text) or b["conf"] < NUMBER_CONF:
            continue
        # rot90(.., 3) sends original row r to rotated column height-1-r
        mid = (b["x0"] + b["x1"]) / 2.0
        row = height - 1 - mid if turn == 3 else mid
        out.append((clip.y0 + (row - _TICK_STRIP_PAD) * scale, float(text)))
    out.sort()
    return out


# A CLOCK ladder printed sideways, read the same way.
#
# rotated_tick_column's sibling, for a time axis rather than a value one.
# The full-page pass reads a chart at 200 dpi, at whatever turn won the whole
# sheet, with the axis DATE printed 7pt below the clock row in the same band.
# On 00973 p107 — "Interval 1 - Entire Treatment", four labels printed — it
# returned "06:20" and "06:40", turned "06:00" into "00-0" and lost "07:00"
# altogether, which is one label short of the three an axis needs. Cropping
# the label band alone, standing it up and reading it at 300 dpi returns all
# four at confidence 96+; on p112 the same crop reads 10:20/10:40/11:00/11:20
# where the page pass had "10:40" and "41:00" — a misread hour that would
# have fitted a clock 30 hours wide.
_CLOCK_STRIP_DPI = 300
_CLOCK_TEXT = re.compile(r"\d{1,2}:\d{2}(:\d{2})?")


def rotated_clock_strip(page, clip, dpi=_CLOCK_STRIP_DPI, turn=3):
    """[(page x, page y, "HH:MM")] for a clock row printed sideways.

    `clip` is the band the labels sit in and `turn` the np.rot90 count that
    stands them up, exactly as in rotated_tick_column. Positions come back in
    the page's own coordinates — the caller knows which way its chart is
    drawn, this does not.

    Held to NUMBER_CONF, not TEXT_CONF: a clock label becomes the timestamp
    on every row this chart exports, so it is a number in the sense that
    matters here.
    """
    if not available() or turn % 2 == 0:
        return []
    try:
        img = np.asarray(_clip_image(page, clip, dpi), dtype=np.uint8)
    except Exception:
        return []
    height = img.shape[0]
    try:
        # psm 6 — "a single uniform block" — because a cropped ladder IS one,
        # and the sparse mode the full-page pass uses is what let the date
        # line below merge into the label above it.
        boxes = ar.ocr_boxes(np.rot90(img, turn).astype(int), psm=6,
                             whitelist="")
    except Exception:
        return []
    scale = 72.0 / dpi
    out = []
    for b in boxes:
        text = b["text"].strip()
        if not _CLOCK_TEXT.fullmatch(text) or b["conf"] < NUMBER_CONF:
            continue
        # rot90(.., 3) sends original row r to rotated column height-1-r, and
        # original column c to rotated row c
        row = height - 1 - (b["x0"] + b["x1"]) / 2.0
        col = (b["y0"] + b["y1"]) / 2.0
        out.append((clip.x0 + (col - _TICK_STRIP_PAD) * scale,
                    clip.y0 + (row - _TICK_STRIP_PAD) * scale, text))
    return out


# ------------------------------------------------------------ axis guards

# How far off its own straight line a tick label may sit and still be
# believed. The ticks on these charts are evenly spaced by construction, so
# a reading that misses the line is a misread digit, not an unusual axis.
_AXIS_TOL_FRAC = 0.02


# One axis's tick labels, picked out of a band of several by their COLOUR.
#
# The rotated MView Surface sheets of 00228 and 00234 print three value axes
# above the plot, every tick a run of three labels: slurry rate in red, N2
# rate in dark red, concentration in green. The page pass reads the N2 and
# concentration labels, but the rate labels are single red digits turned on
# their side ("8", "6", "4") and it reads none of them, so the rate axis
# had no scale and Slurry Rate was dropped on every such sheet — or, on
# 00234 p76, took a stray "9" for its full scale against a printed 10.
#
# Rendered at 400 dpi with only the red ink kept and the strip stood up,
# each label is a lone upright number on white, and tesseract reads all six
# ("10 8 6 4 2 0") on every sheet tried. Two page-segmentation modes must
# agree on a label before it is used, and the column still has to pass
# axis_column_ok.
_LADDER_DPI = 400
_LADDER_GAP_PX = 12           # rows apart that start a new label
_LADDER_MIN_PX = 8            # a label is at least this tall, stood up


def red_tick_ladder(page, clip, turn=3, dpi=_LADDER_DPI):
    """[(page position along the clip's long axis, value)] for the pure-red
    tick labels in `clip`, read stood up (`turn` as np.rot90). Positions are
    page x for a strip laid along x."""
    if not available():
        return []
    try:
        pix = page.get_pixmap(dpi=dpi, clip=clip)
    except Exception:
        return []
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, pix.n)[..., :3].astype(int)
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    ink = np.rot90((r > 190) & (g < 90) & (b < 90), turn)
    rows = np.flatnonzero(ink.any(axis=1))
    if not rows.size:
        return []
    bands, st, prev = [], rows[0], rows[0]
    for y in rows[1:]:
        if y - prev > _LADDER_GAP_PX:
            bands.append((st, prev))
            st = y
        prev = y
    bands.append((st, prev))
    scale = dpi / 72.0
    out = []
    for a, z in bands:
        if z - a < _LADDER_MIN_PX:
            continue
        cols = np.flatnonzero(ink[a:z + 1].any(axis=0))
        crop = ink[a:z + 1, cols[0]:cols[-1] + 1]
        im = np.full((crop.shape[0] + 60, crop.shape[1] + 60, 3), 255,
                     np.uint8)
        im[30:-30, 30:-30][crop] = 0
        reads = set()
        for psm in (7, 8):
            t = "".join(w[0] for w in ar.ocr_words(im.astype(int), psm=psm,
                                                     whitelist="0123456789"))
            if t:
                reads.add(t)
        if len(reads) != 1:
            continue
        t = reads.pop()
        if not _TICK_NUM.fullmatch(t):
            continue
        out.append((clip.x0 + (a + z) / 2.0 / scale, float(t)))
    return out


def axis_column_ok(pts):
    """Is this OCR'd tick column a real axis? -> the readings that are.

    `pts` is [(position, value)] for ONE column of tick labels, position in
    page units along the axis. Returns the subset lying on the column's own
    line, or None when no line fits at all.

    This is the guard that stands between a dropped digit and a client's
    CSV. "900" read as "9000" at the top of a concentration axis does not
    look wrong in a list of numbers — it looks like the axis maximum, which
    is exactly what the caller is about to use it as — but it does not sit
    on the line the other ticks make, and here it is thrown away.
    """
    pts = [(float(p), float(v)) for p, v in pts]
    if len(pts) < 3:
        return None
    fit = ar.fit_ticks([(v, p) for p, v in pts], min_inliers=3)
    if fit is None:
        return None
    a, b, _n = fit
    span = max(v for _p, v in pts) - min(v for _p, v in pts)
    tol = max(abs(b) * 4.0, span * _AXIS_TOL_FRAC, 1e-9)
    keep = [(p, v) for p, v in pts if abs(a + b * p - v) <= tol]
    return keep if len(keep) >= 3 else None
