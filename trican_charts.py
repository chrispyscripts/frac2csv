"""Trican treatment charts — both report layouts.

Trican filings DO carry treatment charts; the charts are embedded raster
images rather than vector art, which is why the corpus survey's vector
detector recorded "NO charts" for the whole Trican corpus and why the Lab
showed only trican2's STAGE INFORMATION tables.  704 documents carry the
"trican" marker; 347 of them (341 wells) hold charts, in two layouts:

  * layout A — "POST-FRAC SUMMARY" (2015-2016), 82 documents / 76 wells /
    2,524 chart pages.  These are the same files trican2.py reads, so the
    STAGE INFORMATION table on the next page is a per-stage answer key.
    Read by detect()/extract_page().
  * layout B — "Stage # N" (2024-2025), 265 documents / 265 wells / 10,387
    chart pages.  Each page prints its own Pressure / Wellhead Rate /
    Proppant Conc average and maximum, which is the answer key here.
    Read by detect_b()/extract_page_b().

No existing template reads either.  auto_raster.extract cannot: its hue
families split layout A's maroon BH Pressure between "red" and "orange" and
fold both of layout A's greens into one, and on layout B they miss both
olives outright (olive's green channel is 5 above its red, the green rule
wants 30) while its time-axis reader finds nothing at all (layout B's clock
labels sit around ink-sum 620, every ink test in the tree is written for
<450).  hal1/step1 are close cousins structurally and their helpers
(_frame_bbox, hue-free tick fitting, curve_positions, ct.resample) are
reused here, but their axis and time layouts are not these.

LAYOUT A (one template, 2015-2016, pixel-identical across all 82 documents):

  * per-stage page: title "Stage N: <top> - <bottom> m", then two 977x483
    images — "PRESSURES, RATES, AND CONCENTRATIONS" above, "CHEMICAL
    CONCENTRATIONS" below.  Whole-job pages repeat both at 1265x720 under
    "CONTINUOUS ...".
  * main chart: plot frame in black, light-grey gridlines, five colour-keyed
    series, legend above the frame.  Time runs along x, twice: clock time
    (HH:MM) above the frame, elapsed minutes below it.  Value ticks sit
    OUTSIDE the frame — pressure on the left, a shared rate/concentration
    scale on the right.
  * the left axis is titled "Pressure (MPa)" but its ticks are kPa
    (0..80000); the right axis is "Rate (m3/min) / Conc (100kg/m3)", so
    concentrations are read at 100x.  Both are corrected here, which is what
    makes the numbers line up with the STAGE INFORMATION table on the very
    next page.

LAYOUT B is documented at the section break further down.

Both layouts also file a chemical-concentration chart, whose pens are
job-specific additives, one of which is always drawn in black or near-black.
Layout A's is read pen by pen from its own legend (extract_chem_page, at the
end of the layout-A section); layout B's is not read.

Both layouts return chart geometry in PAGE units (info["geom"]) and each
channel's axis read at the plot-frame edges (channel["axis_frame"]), so the
Lab can lay the source page behind the curves. See _attach_geom for the two
conventions that are easy to get wrong here.
"""
import re

import fitz
import numpy as np

import aliases
import auto_raster as ar
import curve_trace as ct
from step1 import _frame_bbox, _page_geom

MAIN_TITLE = "PRESSURES, RATES, AND CONCENTRATIONS"
CHEM_TITLE = "CHEMICAL CONCENTRATIONS"

# Longest plausible SINGLE STAGE. Every other raster template rejects an
# implausible duration; this one could not use their flat cap, because layout
# A files whole-job CONTINUOUS pages that really do run half a day (00024 p123
# spans 51,300 s). So the cap is applied to per-stage pages only, and whole-job
# pages — which the page text names — are exempt.
#
# trican2's STAGE INFORMATION tables are the answer key for the number: across
# 2,253 stages the longest as-pumped Total Time is 416 min (24,984 s) and
# 99.9% finish inside 255 min. 30,000 s clears anything real by 20% and still
# catches 00430 p140, the mildest of that report's three misread axes at
# 33,569 s. A within-document ratio test was measured and rejected instead:
# real reports run a stage up to 11.5x their own median (00081), so no ratio
# tight enough to catch a misread is loose enough to spare a long stage.
STAGE_MAX_S = 30000
B_STAGE_MAX_S = 86400      # layout B: one stage on a wall clock, at most a day


def detect(page):
    t = page.get_text()
    if MAIN_TITLE not in t.upper():
        return False
    if "trican" not in t.lower():
        return False
    return any(im[2] >= 700 and im[3] >= 400
               for im in page.get_images(full=True))


def scanned_title(page, band=0.2, dpi=110):
    """The title of a Trican page printed as ONE picture -> its OCR, or None.

    00327 (AER Duvernay, #807) files its whole post-frac summary as scans: a
    stage page per stage, "HVFR Stage 1: 4998.4 - 5013.8 m / PRESSURES,
    RATES, AND CONCENTRATIONS" over two plots, and no text layer at all —
    detect() reads the title from the text layer, found none on 105 pages,
    and the file reported no extractable data. The scanned-page path below
    reads these plots once it is handed the page; this is what hands it
    over.

    Only for a page with no text, a single image filling it, and a plot
    frame on that image — so an unrecognised scan costs a frame search, and
    only a page that looks like a chart pays for the OCR of its top band.
    Cached per document."""
    doc = getattr(page, "parent", None)
    store = getattr(doc, "_trican_scan_titles", None) if doc is not None else None
    if store is None and doc is not None:
        store = {}
        try:
            doc._trican_scan_titles = store
        except Exception:
            store = None
    if store is not None and page.number in store:
        return store[page.number]
    out = None
    try:
        if not page.get_text().strip():
            ims = page.get_images(full=True)
            if len(ims) == 1 and ims[0][2] >= 700 and ims[0][3] >= 700:
                rects = page.get_image_rects(ims[0][0])
                pr = page.rect
                if rects and rects[0].width * rects[0].height >= 0.7 * pr.width * pr.height:
                    arr = np.asarray(_pixmap(page.parent, ims[0])).astype(int)
                    if scan_frames(arr):
                        pix = page.get_pixmap(dpi=dpi, clip=fitz.Rect(
                            0, 0, pr.width, pr.height * band))
                        top = np.frombuffer(pix.samples, np.uint8).reshape(
                            pix.height, pix.width, pix.n)[..., :3]
                        out = ar.ocr_line(np.ascontiguousarray(top), psm=6) or None
    except Exception:
        out = None
    if store is not None:
        store[page.number] = out
    return out


def detect_scanned(page):
    """A scanned Trican stage page (see scanned_title) -> its title's OCR,
    which stands in for the text layer; or None. Only a STAGE page: the
    whole-job CONTINUOUS pages are re-plots and stay out (see
    pipeline._trican_continuous)."""
    t = scanned_title(page)
    if not t:
        return None
    up = t.upper()
    if not re.search(r"PRESSURES,?\s+RATES", up) or "CONTINUOUS" in up:
        return None
    return t


_MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
# "Start Time: Nov 08, 04:52 PM" as the OCR gives it: "Nov 08, 0452 PM",
# "Nov 09, 09 35 AM", "Nov 10,0903 AM", "Nov 12, 1134PM"
_SCAN_START = re.compile(r"Start\s*Time:?\s*([A-Za-z]{3})\s*(\d{1,2})\s*,\s*"
                         r"(\d{1,2})\s*:?\s*(\d{2})\s*([AP])\.?\s*M", re.I)
# a section cover: "ARTIS HZ HUXLEY 100/03-29-035-24W4, STAGE 2-7, NOV 9, 2019"
_SCAN_COVER = re.compile(r"STAGE\s+\d+(?:\s*-\s*\d+)?\s*,\s*([A-Za-z]{3})\s+"
                         r"(\d{1,2})\s*,\s*(\d{4})", re.I)


def _band_ocr(page, a, b, dpi=110):
    pr = page.rect
    pix = page.get_pixmap(dpi=dpi, clip=fitz.Rect(0, pr.height * a, pr.width, pr.height * b))
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[..., :3]
    return ar.ocr_line(np.ascontiguousarray(arr), psm=6) or ""


def scanned_sheet_clock(doc, chart_page, look_back=12):
    """A scanned stage page's STAGE INFORMATION sheet -> {"date", "start"},
    or None. The sheet is the page after the chart, its As-Pumped Start Time
    in the OCR of its top band; the sheet prints no year, and the section's
    cover a few pages back does ("..., STAGE 2-7, NOV 9, 2019"). The same
    shape as trican2.stage_clock, for _trican_clock. `chart_page` 1-based."""
    if chart_page >= doc.page_count:
        return None
    sheet = doc[chart_page]                      # the next page, 0-based
    if sheet.get_text().strip():
        return None
    top = _band_ocr(sheet, 0.0, 0.25)
    if "INFORMATION" not in top.upper():
        return None
    m = _SCAN_START.search(top)
    if not m:
        return None
    mon = _MONTHS.get(m.group(1).upper())
    day, hh, mm = int(m.group(2)), int(m.group(3)), int(m.group(4))
    if not mon or not (1 <= day <= 31 and 1 <= hh <= 12 and mm < 60):
        return None
    hh = hh % 12 + (12 if m.group(5).upper() == "P" else 0)
    year = None
    for p in range(chart_page - 2, max(-1, chart_page - 2 - look_back), -1):
        pg = doc[p]
        if pg.get_text().strip():
            continue
        c = _SCAN_COVER.search(_band_ocr(pg, 0.35, 0.75))
        if c:
            year = int(c.group(3))
            # a stage pumped in the new year under a December cover
            if _MONTHS.get(c.group(1).upper(), mon) > mon:
                year += 1
            break
    return {"date": f"{year:04d}-{mon:02d}-{day:02d}" if year else "",
            "start": f"{hh:02d}:{mm:02d}:00"}


def page_meta(page, text=None):
    if text is None:
        text = page.get_text()
    meta = {"stage": None, "uwi": "", "wa": "", "top_m": None, "base_m": None,
            "continuous": bool(re.search(r"\bCONTINUOUS\b", text))}
    m = re.search(r"\bStage\s+(\d+)\s*:\s*([\d.]+)\s*-\s*([\d.]+)\s*m", text)
    if m:
        meta["stage"] = int(m.group(1))
        meta["top_m"] = float(m.group(2))
        meta["base_m"] = float(m.group(3))
    m = re.search(r"(\d{4,5})\s*:\s*(\d{3}/[\dA-Z-]+W\d(?:/\d\d)?)", text)
    if m:
        meta["wa"] = m.group(1)
        meta["uwi"] = m.group(2)
    return meta


def sheet_after_chart(doc):
    """Each layout-A chart page's own STAGE INFORMATION sheet -> {chart page
    (1-based): that sheet's number as trican2 numbers sheets}.

    The sheet carries no stage number, so trican2 numbers sheets 1, 2, 3 in
    document order, and a join on THAT number is only right where the book
    prints every stage from 1 up, once, in order. 19 of the 200 layout-A
    books on hand do not: 00266 jumps ahead in its stage numbers after its
    third chart, so every stage after the jump was joined to another
    stage's sheet and the last of them to none, and exported with no date;
    others print a section out of order (00284), skip stages (00005),
    print a stage late (00041) or print one number twice (00057).

    What does hold on every one of them is the page order: a chart page,
    then its sheet. So the sheet is the next one printed after the chart,
    before any other chart page; a chart with no sheet before the next
    chart has none here. The number returned is trican2's own (the
    sheet's place among the document's sheets), so it keys straight into
    trican2.stage_clock."""
    import trican2
    out, chart, n = {}, None, 0
    for pno in range(len(doc)):
        page = doc[pno]
        if trican2.detect(page):
            n += 1
            if chart is not None:
                out[chart] = n
            chart = None
        elif MAIN_TITLE in page.get_text().upper():
            chart = pno + 1
    return out


# ---------------------------------------------------------------- masks

def series_masks(img):
    """Exact-palette masks for the five plotted series.

    These are renders, not scans, so the curve cores land on their palette
    colour and everything else is a blend towards white.  auto_raster's broad
    hue families are the wrong tool here: they put the maroon BH Pressure
    trace half in "red" and half in "orange" (its blends carry g > b), and
    they fold both greens together.  Narrow rules keyed to this one palette
    separate all five, and the blend tails are simply left out — a curve one
    core pixel wide per column is all curve_positions needs.
    """
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    # The two concentrations are both green and were split by two INDEPENDENT
    # threshold rules, which left a gap between them: forest green demanded
    # |r-b| <= 30 and yellow-green demanded r-b >= 38, so ink sitting at r-b
    # around 36 answered to neither and was dropped. Measured on 00005 p75,
    # 564 of 1,736 greenish pixels — 32% — matched no rule, and not merely the
    # antialiased fringe: solid (72,156,36) and (156,204,120) both fall in the
    # dead zone. That is why the client reports pressure and rate good and
    # "conc having issues" (#105, #109) on a chart where WH Prop Conc came out
    # 73% blank and DH Prop Conc 51% against 0.3% for every other channel.
    #
    # So make the two a PARTITION rather than two filters. The confident cores
    # keep their original rules, bit for bit; everything else that is plainly
    # green ink is then handed to whichever of the two reference colours it
    # sits nearer. A partition cannot have a gap, and cannot double-count.
    _wh = (g - r >= 25) & (g - b >= 25) & (np.abs(r - b) <= 30)
    _dh = (g - b >= 55) & (r - b >= 38) & (g >= r)
    _green = (g > r + 8) & (g > b + 8) & ((r + g + b) < 700)
    _spare = _green & ~_wh & ~_dh
    if _spare.any():
        # distance to (34,139,34) forest vs (154,205,50) yellow-green
        d_wh = (r - 34) ** 2 + (g - 139) ** 2 + (b - 34) ** 2
        d_dh = (r - 154) ** 2 + (g - 205) ** 2 + (b - 50) ** 2
        _wh = _wh | (_spare & (d_wh <= d_dh))
        _dh = _dh | (_spare & (d_dh < d_wh))
    # The SIXTH curve. The legend prints six series and this returned five:
    # "Annulus Pressure (kPa)" is drawn in orange and had no rule of its own.
    #
    # It was not merely unread. Orange satisfies the maroon test — (156,72,0)
    # has r < 190, r-g = 84 and r-b = 156 — so the annulus trace was being
    # collected as BOTTOM-HOLE pressure. Measured on 00233 p48: 409 of the
    # 6,709 pixels claimed as bh, 6.1%, were orange, and 60 more of
    # (255,69,0) were landing in surface. Wherever the annulus ran, the
    # exported BH Pressure was reading the wrong curve.
    #
    # Maroon and bright red both sit on the red axis with g and b together;
    # orange does not. g - b is the whole separation, and it is wide: 0 for
    # (116,0,0) and (255,0,0), 116 for (191,116,0).
    _orange = (g - b >= 30) & (r > g) & (g > b)
    return {
        # (255,0,0) bright red, blends stay at r=255
        "surface": (r >= 200) & (r - g >= 90) & (r - b >= 90) & ~_orange,
        # (116,0,0) maroon; never reaches the bright-red band
        "bh": (r < 190) & (r >= 55) & (r - g >= 33) & (r - b >= 33) & ~_orange,
        # (191,116,0) orange — the annulus trace, previously read as bh
        "annulus": _orange & (r >= 90) & (r - b >= 60),
        # (0,116,191) medium blue
        "rate": (b - r >= 40) & (b - g >= 12),
        # (34,139,34) forest green
        "wh_conc": _wh,
        # (154,205,50) yellow-green
        "dh_conc": _dh,
    }


# key -> (label, unit, axis, factor applied to the axis reading).  The right
# axis is shared: it is titled "Rate (m3/min) / Conc (100kg/m3)", so the two
# concentration traces are read at 100x and the rate straight off.
SERIES = [
    ("bh", "BH Pressure", "MPa", "press", 1.0),
    ("surface", "Surface Pressure", "MPa", "press", 1.0),
    ("annulus", "Annulus Pressure", "MPa", "press", 1.0),
    ("rate", "WH Rate", "m3/min", "rate", 1.0),
    ("wh_conc", "WH Prop Conc", "kg/m3", "rate", 100.0),
    ("dh_conc", "DH Prop Conc", "kg/m3", "rate", 100.0),
]


def _snap_zero(fit, y0, y1):
    """Pull a fitted axis onto round bounds, but only when its bottom lands
    on zero — which every scale on this template does.

    The guard is what makes auto_raster.snap_axis safe to use here: left to
    itself it snapped a 0.34 zero up to 0.5 on the 0..10 rate axis (34 kg/m3
    of bias), because 0.5 is a legal multiple.  Requiring the bottom to snap
    to exactly zero rejects that and still fixes the case this is for: a top
    label OCR'd as "0" instead of "100000", which drops the top tick from the
    fit and leaves the axis reading 100138.
    """
    if fit is None:
        return None
    a, b, n = fit
    top, bot = a + b * y0, a + b * y1
    t2, b2, changed = ar.snap_axis(top, bot)
    if not changed or b2 != 0 or t2 == b2:
        return fit
    b_new = (t2 - b2) / (y0 - y1)
    return (b2 - b_new * y1, b_new, n)


def _plausible(fit, y0, y1, top_range, alt_range=None):
    """Drop an axis fit whose bounds cannot be what the chart printed.

    Both scales start at zero on this template, so a fit is only kept when
    the bottom rule reads near zero and the top rule lands in the range the
    axis is known to use (in either of its two units, where it has two).
    """
    if fit is None:
        return None
    a, b, n = fit
    bot = a + b * y1
    top = a + b * y0
    span = abs(top - bot)
    if span <= 0 or abs(bot) > 0.04 * span:
        return None
    for lo, hi in [r for r in (top_range, alt_range) if r]:
        if lo <= top <= hi:
            return fit
    return None


def _first_row_band(strip):
    """The first band of TEXT rows under the axis -> (row_from, row_to).

    Two things sit between the frame and the labels: the second row of a
    2px-thick frame rule, and the row of tick marks.  The rule is dropped as
    a rule (it runs right across), and the ticks on height — a handful of 1px
    marks is five rows tall at most, a row of digits is ten or more.  Taking
    the first band regardless read the ticks and returned no numbers at all.
    """
    w = strip.shape[1]
    dark = (strip.sum(axis=2) < 450).sum(axis=1)
    on = (dark > max(2, w * 0.004)) & (dark < 0.25 * w)
    bands, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            bands.append((start, i)); start = None
    if start is not None:
        bands.append((start, len(on)))
    for b0, b1 in bands:
        if b1 - b0 >= 6 and dark[b0:b1].max() > w * 0.015:
            return max(0, b0 - 2), min(len(on), b1 + 2)
    return None


def _fix_dropped_points(pts, dotted):
    """Put back the decimal point OCR lost. -> pts

    This vintage prints one decimal place on every elapsed-time tick — "394.0",
    "404.0", "414.0". When tesseract loses the point the label comes back as
    "4140": exactly ten times its own value, and it does that to some labels on
    a row and not others.

    00016 p48 is the case, and it cost a whole stage. Five of its eight labels
    read 4140, 4240, 4340, 4440 and 4540 while 394.0, 404.0 and 467.2 survived
    intact. RANSAC then had a five-point MAJORITY agreeing on a slope ten times
    too steep, so the misreads became the inliers and the correct labels the
    outliers. The frame anchor below could not rescue it either, because it
    takes its two ends from the inliers and those no longer reached the frame.
    The stage came out at 732 minutes against its neighbours' 64 to 84, tripped
    the implausible-duration guard, and Trican stage 6 left the export entirely
    with one line in the notes to say why.

    The mix is the evidence. A row that prints decimals prints them on every
    tick, so a label WITHOUT one sitting among labels WITH one has lost it, and
    dividing by ten is not a guess — it is the inverse of what happened. Left
    alone: a row where nothing carries a decimal, which is an integer axis with
    nothing to repair, and any dotless value that is not a multiple of ten,
    which cannot have come from a lost point.
    """
    if len(pts) != len(dotted) or not any(dotted) or all(dotted):
        return pts
    return [(v, cx) if has_dot or v % 10 else (v / 10.0, cx)
            for (v, cx), has_dot in zip(pts, dotted)]


def time_axis(img, x0, x1, y1):
    """Read the "Elapsed Time (min)" labels -> (minutes at x0, min/px).

    auto_raster.time_calibration can read this row — the labels are plain
    decimal minutes — but it rejects any fit longer than 100000 s, and the
    whole-job charts run to 2336 minutes (39 h).  Reading it here also lets
    the fit be anchored on the frame: the first and last labels are printed
    against the frame rules, so two exact points beat a least-squares line
    through six OCR centroids.
    """
    from PIL import Image
    H, W, _ = img.shape
    strip = img[min(y1 + 1, H - 1):min(y1 + 46, H), :]
    if strip.size == 0:
        return None
    band = _first_row_band(strip)
    if band is None:
        return None
    lab = strip[band[0]:band[1], :]
    pts = []
    dotted = []                 # did this label's OCR keep its decimal point?
    for ca, cb in _ink_columns(lab, gap=8):
        if cb - ca < 8:
            continue
        cx = (ca + cb) / 2.0
        if not (x0 - 60 <= cx <= x1 + 60):
            continue
        crop = lab[:, max(0, ca - 4):cb + 4]
        pil = Image.fromarray(crop.astype(np.uint8))
        pil = pil.resize((pil.width * 4, pil.height * 4), Image.LANCZOS)
        for text, _wx, _wy in ar.ocr_words(np.array(pil).astype(int), psm=7,
                                           whitelist="0123456789."):
            t = text.strip(".")
            if re.fullmatch(r"\d+(\.\d+)?", t):
                pts.append((float(t), cx))
                dotted.append("." in t)
                break
    if len(pts) < 3:
        return None
    pts = _fix_dropped_points(pts, dotted)
    fit = _ransac(pts, x0, x1)
    if fit is None:
        return None
    a, b, inl = fit
    edge = max(6.0, 0.03 * (x1 - x0))
    lo = min((pts[k] for k in inl), key=lambda p: p[1])
    hi = max((pts[k] for k in inl), key=lambda p: p[1])
    if abs(lo[1] - x0) <= edge and abs(hi[1] - x1) <= edge and lo[0] != hi[0]:
        b = (hi[0] - lo[0]) / (x1 - x0)
        a = lo[0] - b * x0
    if b <= 0:
        return None
    return a, b


def _ink_columns(strip, gap=4):
    """Column runs of dark ink in a tick strip -> [(x_from, x_to)]."""
    dark = strip.sum(axis=2) < 450
    col = dark.sum(axis=0) > 0
    out, start, run = [], None, 0
    for i, v in enumerate(col):
        if v:
            if start is None:
                start = i
            run = 0
        elif start is not None:
            run += 1
            if run >= gap:
                out.append((start, i - run + 1)); start = None
    if start is not None:
        out.append((start, len(col)))
    return out


def _ocr_column(img, xa, xb, y0, y1, side):
    """OCR the tick numbers in one vertical strip -> [(value, row)].

    The numbers are isolated by ink geometry before OCR, not after.  Each
    strip also carries a rotated axis title, and "Rate (m3/min) / Conc
    (100kg/m3)" hands the fit a "100" and a "3" that are not ticks — enough
    on its own to fit the right-hand scale as 12..100 on a 0..10 axis.  The
    title always sits farther from the frame than the numbers and is
    separated by clear whitespace, so the run of ink nearest the frame is the
    tick column.
    """
    from PIL import Image
    xa = max(0, xa)
    if xb <= xa:
        return []
    ya, yb = max(0, y0 - 18), min(img.shape[0], y1 + 18)
    runs = _ink_columns(img[ya:yb, xa:xb])
    if not runs:
        return []
    pick = max(runs, key=lambda r: r[1]) if side == "left" \
        else min(runs, key=lambda r: r[0])
    ca, cb = max(0, xa + pick[0] - 3), min(img.shape[1], xa + pick[1] + 3)
    strip = img[:, ca:cb]
    if strip.size == 0:
        return []
    pil = Image.fromarray(strip.astype(np.uint8))
    pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
    words = ar.ocr_words(np.array(pil).astype(int), psm=6,
                         whitelist="0123456789.-")
    pts = []
    for text, _cx, cy in words:
        t = text.replace(",", "").strip("-.")
        if re.fullmatch(r"\d+(\.\d+)?", t):
            py = int(cy / 3)
            if y0 - 18 <= py <= y1 + 18:
                pts.append((float(t), py))
    return pts


# ------------------------------------------------- the chart's own clock
#
# Every layout-A chart prints a second time axis ABOVE the frame, titled
# "Clock Time (hour:min)", in 24-hour time: 00041 p73 reads 21:38 .. 22:48
# over an elapsed axis of 861.0 .. 930.2 min. Until now the template read
# the elapsed strip only and took the clock from the STAGE INFORMATION
# table that follows each chart, which is (a) a 12-hour clock with no AM/PM
# on the 2015 sheets and (b) the STAGE's start, not the chart's: p73's table
# says 21:40, and p117's says 12:00 under a chart whose axis runs 06:22 ..
# 07:25 (the day sheet's "End Time 7:24 am" agrees with the chart). Reading
# the strip makes the chart clock itself.

CLOCK_TOL_S = 60.0          # a label is printed to the minute, at a tick ±2 px


def _row_bands(strip):
    """All bands of text rows in a strip -> [(row_from, row_to)], the same
    on-rule as _first_row_band."""
    w = strip.shape[1]
    dark = (strip.sum(axis=2) < 450).sum(axis=1)
    on = (dark > max(2, w * 0.004)) & (dark < 0.25 * w)
    bands, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            bands.append((start, i)); start = None
    if start is not None:
        bands.append((start, len(on)))
    return [(b0, b1) for b0, b1 in bands
            if b1 - b0 >= 6 and dark[b0:b1].max() > w * 0.015]


def clock_labels(img, x0, x1, y0):
    """OCR the "Clock Time (hour:min)" labels above the frame -> [(seconds
    since midnight, x)], left to right.

    The strip is walked from the frame upward. The row of tick marks sits
    flush against the frame rule and is 6-7 rows tall on the larger
    (1265 px) whole-job render, which is exactly the height test that tells
    ticks from digits on the 977 px stage pages — so any band touching the
    frame is the ticks and is skipped, and the labels are the first band
    after it. The axis title is farther up still and never reached.
    """
    from PIL import Image
    H, W, _ = img.shape
    k = max(46, int(0.055 * (x1 - x0)))
    top = max(0, y0 - k)
    if y0 - top < 12:
        return []
    strip = img[top:y0][::-1]                    # row 0 is nearest the frame
    bands = [b for b in _row_bands(strip) if b[0] > 2]
    if not bands:
        return []
    b0, b1 = bands[0]
    lab = strip[max(0, b0 - 2):b1 + 2][::-1]
    pts = []
    for ca, cb in _ink_columns(lab, gap=8):
        if cb - ca < 12:
            continue
        cx = (ca + cb) / 2.0
        if not (x0 - 40 <= cx <= x1 + 40):
            continue
        crop = lab[:, max(0, ca - 4):cb + 4]
        pil = Image.fromarray(crop.astype(np.uint8))
        pil = pil.resize((pil.width * 4, pil.height * 4), Image.LANCZOS)
        for text, _wx, _wy in ar.ocr_words(np.array(pil).astype(int), psm=7,
                                           whitelist="0123456789:"):
            # the colon drops out now and then ("2221" on 00041 p111); the
            # last two digits are the minutes either way
            m = re.fullmatch(r"(\d{1,2}):?(\d{2})", text.strip())
            if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
                pts.append((int(m.group(1)) * 3600 + int(m.group(2)) * 60, cx))
                break
    pts.sort(key=lambda p: p[1])
    return pts


def _clock_origin(pts, x0, tb, tol=CLOCK_TOL_S):
    """[(seconds, x)] left to right + the elapsed axis's sec/px -> (seconds
    at x0, labels agreeing, labels read), or None.

    The two axes are the same pixels: a minute of clock time is a minute of
    elapsed time, so the elapsed fit's slope is the clock's slope too and
    every label is an independent reading of where the frame's left edge
    sits on the clock. The median of the readings that agree is the origin;
    one misread hour moves one reading twelve hours and loses the vote.
    A label earlier than the one before it by more than an hour is the next
    day (23:42 .. 00:47 on 00041 p77).
    """
    if len(pts) < 3 or not tb or tb <= 0:
        return None
    vals, shift = [], 0.0
    for i, (v, cx) in enumerate(pts):
        if i and v + shift < vals[-1] - 3600:
            shift += 86400.0
        vals.append(v + shift)
    origins = [v - tb * (cx - x0) for v, (_, cx) in zip(vals, pts)]
    med = float(np.median(origins))
    agree = [o for o in origins if abs(o - med) <= tol]
    if len(agree) < 3 or len(agree) * 2 < len(origins):
        return None
    return float(np.median(agree)) % 86400.0, len(agree), len(origins)


def clock_axis(img, x0, x1, y0, tb):
    """-> (seconds since midnight at x0, labels agreeing, labels read) from
    the Clock Time strip above the frame, or None when it cannot be read."""
    try:
        pts = clock_labels(img, x0, x1, y0)
    except Exception:                            # pragma: no cover - OCR
        return None
    return _clock_origin(pts, x0, tb)


def grid_rows(img, x0, x1, y0, y1):
    """Rows carrying a gridline or a frame rule, inside the plot only.

    The template draws its horizontal ticks as full-width light-grey rules
    (211,211,211) with the black frame at both ends, so the tick ROWS are
    exact even though the OCR'd label centroids are not.  A row counts only
    when most of its pixels are neutral grey: a long flat pressure trace also
    fills a row right across, and a brightness test alone would call it a tick.
    """
    band = img[y0:y1 + 1, x0 + 2:x1 - 1]
    if band.size == 0:
        return []
    mx = band.max(axis=2)
    mn = band.min(axis=2)
    grey = (mx - mn < 20) & (mx < 240)
    hit = grey.mean(axis=1) > 0.6
    rows, run = [], []
    for i, v in enumerate(hit):
        if v:
            run.append(i)
        elif run:
            rows.append(y0 + int(np.mean(run)))
            run = []
    if run:
        rows.append(y0 + int(np.mean(run)))
    return rows


def _ransac(pts, y0, y1, tol_frac=0.012):
    """pts [(value, row)] -> (a, b, inlier indices) for value = a + b*row."""
    n = len(pts)
    best = (0, None)
    for i in range(n):
        for j in range(i + 1, n):
            (vi, ci), (vj, cj) = pts[i], pts[j]
            if abs(cj - ci) < 20 or vi == vj:
                continue
            b = (vj - vi) / (cj - ci)
            a = vi - b * ci
            tol = max(1e-9, tol_frac * abs(b) * (y1 - y0))
            inl = [k for k in range(n)
                   if abs(a + b * pts[k][1] - pts[k][0]) <= tol]
            if len(inl) > best[0]:
                best = (len(inl), inl)
    if best[1] is None or best[0] < 3:
        return None
    inl = best[1]
    coords = np.array([pts[k][1] for k in inl], float)
    vals = np.array([pts[k][0] for k in inl], float)
    A = np.vstack([np.ones(len(inl)), coords]).T
    (a, b), *_ = np.linalg.lstsq(A, vals, rcond=None)
    if abs(b) < 1e-12:
        return None
    return float(a), float(b), inl


def _axis_fit(pts, rows, y0, y1):
    """Tick readings -> (value = a + b*row, n_inliers).

    Fitting the OCR'd label centroids alone lands 1-2% high at the top of the
    axis and, worse, several units off at zero: the right-hand scale fitted
    0.34 for its zero, which is 34 kg/m3 of pure bias on every concentration
    reading, and auto_raster.snap_axis cannot rescue it (0.34 snaps to 0.5 on
    a 0..10 axis, not to 0).

    So the fit is anchored on the frame instead.  This template prints its
    first and last tick ON the frame rules, top and bottom, which is exact —
    unlike a centroid.  Gridline snapping is only the fallback, and is
    deliberately NOT applied to the right-hand axis by default: the whole-job
    charts scale the two sides differently (left 0..80000 in five steps,
    right 0..10 in six), so half the right-hand labels sit between gridlines
    and snapping them drags the top of the scale from 10 down to 8.
    """
    if len(pts) < 3:
        return None
    fit = _ransac([(v, float(y)) for v, y in pts], y0, y1)
    if fit is None:
        return None
    a, b, inl = fit
    edge = max(8.0, 0.06 * (y1 - y0))
    top = min((pts[k] for k in inl), key=lambda p: p[1])
    bot = max((pts[k] for k in inl), key=lambda p: p[1])
    if abs(top[1] - y0) <= edge and abs(bot[1] - y1) <= edge \
            and top[0] != bot[0]:
        b2 = (top[0] - bot[0]) / (y0 - y1)
        return (bot[0] - b2 * y1, b2, len(inl))
    if rows:                                   # fallback: pull onto gridlines
        snapped = []
        for v, py in pts:
            near = min(rows, key=lambda r: abs(r - py))
            if abs(near - py) <= max(6, 0.04 * (y1 - y0)):
                snapped.append((v, float(near)))
        got = _ransac(snapped, y0, y1, tol_frac=0.004) if len(snapped) >= 3 \
            else None
        if got:
            return got[0], got[1], len(got[2])
    return a, b, len(inl)


# (hidden, cover): the cover is painted later and over the hidden curve.
# Walked in this order so a fill through a cover uses the cover's own
# filled trace. Legend order on the page: BH Pressure, Surface Pressure,
# Annulus Pressure, WH Rate, WH Conc, DH Conc.
#
# The two conc curves are the exception. Legend order says DH is painted over
# WH and on every template seen before this it is, but not on all of them: a
# report can lay the wellhead trace down last, and then it is the DOWNHOLE
# curve that disappears for most of the job and exports as a flat line. Both
# directions cannot be registered statically — the pair would fill FROM EACH
# OTHER's filled traces, and the walk order rather than the ink would decide
# which. So the direction is read off this chart's own pixels; see _conc_under.
_UNDER_PAIRS = (("surface", "rate"), ("surface", "wh_conc"), ("surface", "dh_conc"),
                ("bh", "surface"), ("bh", "rate"), ("bh", "wh_conc"), ("bh", "dh_conc"))
_CONC_PAIR = ("wh_conc", "dh_conc")


def _conc_under(traced):
    """Which conc curve is painted under the other on THIS chart.
    -> (hidden, cover); legend order when neither is clearly hidden.

    Rests on the same reasoning as fill_under: a curve with no ink in a
    column inside its OWN drawn span is under something, and the only thing
    it can be under is the other curve's stroke. So count, for each of the
    pair, the columns inside its own span where it has no ink and the other
    does. The curve that goes blank under the other far more often is the
    hidden one. A clear margin is required — twice as many, and at least 20
    columns — so a handful of stray columns cannot flip a chart that the
    legend already describes correctly.
    """
    a, b = _CONC_PAIR
    if a not in traced or b not in traced:
        return None

    def blanks(x, y):
        ix = traced[x][0].any(axis=0)
        iy = traced[y][0].any(axis=0)
        if not ix.any():
            return 0
        lo = int(np.argmax(ix))
        hi = int(len(ix) - np.argmax(ix[::-1]))
        return int((~ix[lo:hi] & iy[lo:hi]).sum())

    na, nb = blanks(a, b), blanks(b, a)
    if nb > na * 2 and nb >= 20:
        return (b, a)
    return (a, b)


def _deduce_under(traced, notes, pairs=_UNDER_PAIRS, labels=None):
    """Fill each hidden curve's trace from under its cover, in paint order.

    `traced` is {series key: (mask crop, traced rows)}; the rows are filled
    in place and a note per pair says how many columns.
    -> {hidden: set of the columns that were deduced rather than traced},
    which the caller turns into a per-sample flag so a chart can show the
    deduced stretches as deduced instead of passing them off as read.

    `pairs` and `labels` default to layout A's. Layout B paints a different
    set of series in a different order and passes its own (B_UNDER_PAIRS);
    the conc pair is read off the pixels either way, since _conc_under keys
    on wh_conc/dh_conc and both layouts call those two by the same names.
    """
    if labels is None:
        labels = {k: l for k, l, _u, _a, _f in SERIES}
    conc = _conc_under(traced)
    pairs = ([conc] if conc else []) + list(pairs)
    out, covers = {}, {}
    for hidden, cover in pairs:
        if hidden in traced and cover in traced:
            (hs, hp), (cs, cp) = traced[hidden], traced[cover]
            got = ct.fill_under(hs, hp, cs, cp, islands=False)
            if got:
                out.setdefault(hidden, set()).update(int(c) for c in got)
                covers.setdefault(hidden, []).append(labels[cover])
    for hidden, cols in out.items():
        over = " and ".join(covers[hidden])
        notes.append(f"{labels[hidden]}: {len(cols)} columns read from under "
                     f"{over} where the page paints {over} over it and the "
                     f"two coincide — deduced, not traced")
    return out


# A ROUNDED TOP ON A STEEP CLIMB is the other shape the spike guard takes for
# contamination. 00015 p35 (Carmine, #104 "gaps in data for TR Pressure"):
# both pressures climb hard, round over, and drop straight down a minute
# later. The rounded tops are pen-thin — two to four rows a
# column — and sit 50-60 rows above a 31-column median the climb has not yet
# pulled up, so curve_positions blanked them: six columns of BH Pressure and
# eight of Surface, which the export left as a hole across both peaks —
# neither peak was read at all.
#
# What the guard is for — a column whose only ink is a stray, a legend
# swatch or another curve's fringe — is ink APART from the curve. These
# columns are the curve: their ink runs as one 8-connected chain, one run per
# column, from the run the trace was read at in the column before the gap
# to the column after it. So a blanked stretch is read again when that chain
# holds on BOTH sides, where "the other side" is the run the trace was read
# at there, or a tall run (a stroke falling or climbing away, taller than
# the guard's SPIKE_RUN) — 00015 p35's tops end on the vertical drop, which
# the tracer reads at its foot. Any column offering two runs to continue
# into, or none, ends the chain and the stretch stays blank.
#
# A chain held on ONE side is read only when it is also a level line (see
# _level). 00138 p49 (#779) ends its stage with both pressures falling,
# running on for seven columns at the new level, and stepping back up in the
# frame's last column: that column is read, so the seven are not a tail at
# the end of the trace but a stretch inside it — and the fall into them is
# drawn too pale for the mask, so nothing chains them to the left. They
# chain to the right, run for run, and lie within a row of each other. A
# one-sided chain is read as far as it holds, so Surface Pressure's, whose
# first column there is the pale fall itself, is read from the second on.
REJOIN_MAX = 30           # columns: the longest stretch re-read this way


def _rejoin_notches(sub, py):
    """Re-read the inked columns curve_positions blanked where their ink
    chains, run to touching run, between the trace on both sides (in
    place). -> columns read."""
    n = len(py)
    occ = sub.any(axis=0)

    def runs(c):
        ys = np.flatnonzero(sub[:, c])
        return [(int(r[0]), int(r[-1])) for r in
                np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1)] if len(ys) else []

    def touch(a, b):
        return a[0] <= b[1] + 1 and b[0] <= a[1] + 1

    def anchors(c):
        """The runs of column c the chain may attach to."""
        here = float(py[c])
        return [r for r in runs(c)
                if r[0] - 0.5 <= here <= r[1] + 0.5
                or r[1] - r[0] + 1 > ar.SPIKE_RUN]

    def chain(cols, ends):
        """One run per column, each touching the last, as far as it goes
        before it forks or breaks."""
        out = []
        for c in cols:
            nxt = [r for r in runs(c) if any(touch(r, e) for e in ends)]
            if len(nxt) != 1:
                break
            out.append(nxt[0])
            ends = nxt
        return out

    got, i = 0, 0
    while i < n:
        if np.isfinite(py[i]) or not occ[i]:
            i += 1
            continue
        j = i
        while j < n and not np.isfinite(py[j]) and occ[j]:
            j += 1
        if j - i > REJOIN_MAX:
            i = j
            continue
        left = i > 0 and np.isfinite(py[i - 1])
        right = j < n and np.isfinite(py[j])
        read = {}
        if left:
            fw = chain(range(i, j), anchors(i - 1))
            if len(fw) == j - i and right and \
                    any(touch(fw[-1], r) for r in anchors(j)):
                read = dict(zip(range(i, j), fw))   # held on both sides
            elif _level(fw):
                read = dict(zip(range(i, i + len(fw)), fw))
        if right:
            bw = chain(range(j - 1, i - 1, -1), anchors(j))
            if _level(bw):
                for c, r in zip(range(j - 1, j - 1 - len(bw), -1), bw):
                    read.setdefault(c, r)
        for c, r in read.items():
            py[c] = (r[0] + r[1]) / 2.0
        got += len(read)
        i = j
    return got


def _level(chain):
    """A chain held on ONE side only is read when it is a line: at least
    EDGE_TAIL_MIN columns, each within EDGE_TAIL_STEP rows of the next."""
    mid = [(r[0] + r[1]) / 2.0 for r in chain]
    return len(mid) >= EDGE_TAIL_MIN and \
        float(np.abs(np.diff(mid)).max()) <= EDGE_TAIL_STEP


# THE LAST FEW COLUMNS OF A CURVE, after it falls at shutdown, are exactly
# what curve_positions' spike guard is built to drop: a short stretch of
# pen-thin ink far from a 31-column median. Mid-chart a step down moves that
# median within half a window, but at the end of the curve there is no
# second half — the window is cut off by the end of the ink, the plateau
# before the fall holds the majority, and the tail is blanked as a notch.
#
#   00056 p77 (layout A, Carmine #679 "still truncating at the end of a
#   stage/chart right hand side by a small amount"): BH Pressure, Surface
#   Pressure and WH Rate all fall on the last gridline and run on at their
#   new level for seven columns to the frame; all seven were dropped on all
#   three, and the export ended at the top of the fall, short of the frame.
#   01697 p82 (layout B, #725 "just not getting the last few points of the
#   TR pressure"): Mainline falls to a third of its plateau under the WH
#   Slurry Rate's own fall and runs on for six columns; same six columns,
#   same guard.
#
# So once the trace is made, look past its last reading. If the mask's own
# ink carries on from there without a break to the END OF THAT MASK'S INK —
# so it is this curve's ending and nothing else's — and finishes on a level
# (its last EDGE_TAIL_MIN columns within EDGE_TAIL_STEP rows of each other),
# those columns are read: each at the middle of the run nearest the column
# before, the fall included. Both ends of the trace are asked the same
# question. A stretch wider than EDGE_TAIL_MAX columns is not a tail the
# window could have hidden, and is left to the tracer.
EDGE_TAIL_MIN = 3         # columns of level ink the tail must end on
EDGE_TAIL_STEP = 3        # rows between neighbouring columns of that level
EDGE_TAIL_MAX = 15        # columns: half the tracer's 31-column window
EDGE_TAIL_GAP = 2         # inkless columns allowed between trace and tail


def _edge_tail(sub, py):
    """Read the short tail a curve ends (or starts) on past its last (first)
    reading, when the spike guard blanked it (in place). -> columns read."""
    n = sub.shape[1]
    fin = np.flatnonzero(np.isfinite(py))
    if not len(fin):
        return 0
    occ = sub.any(axis=0)
    lit = np.flatnonzero(occ)
    got = 0
    for edge, step, ink_end in ((int(fin[-1]), 1, int(lit[-1])),
                                (int(fin[0]), -1, int(lit[0]))):
        if (ink_end - edge) * step <= 0:
            continue                                    # nothing past the trace
        cols = list(range(edge + step, ink_end + step, step))
        if len(cols) > EDGE_TAIL_MAX + EDGE_TAIL_GAP:
            continue
        # the ink must run on from the trace: a gap only right at the start,
        # where the fall can lie under another curve
        empty = [c for c in cols if not occ[c]]
        if empty and (len(empty) > EDGE_TAIL_GAP
                      or any(abs(c - edge) > EDGE_TAIL_GAP for c in empty)):
            continue
        last = float(py[edge])
        rows = {}
        for c in cols:
            if not occ[c]:
                continue
            ys = np.flatnonzero(sub[:, c])
            runs = np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1)
            run = min(runs, key=lambda r: min(abs(r[0] - last),
                                              abs(r[-1] - last)))
            last = float(np.median(run))
            rows[c] = last
        level = [rows[c] for c in cols[-EDGE_TAIL_MIN:] if c in rows]
        if len(level) < EDGE_TAIL_MIN or \
                np.abs(np.diff(level)).max() > EDGE_TAIL_STEP:
            continue
        for c, r in rows.items():
            if not np.isfinite(py[c]):
                py[c] = r
                got += 1
    return got


def _frame_floor(img, box):
    """The row of the plot frame's bottom RULE, which is where both value
    axes read zero -> row; the box's own bottom where no rule is found.

    Not the box's bottom: on this render the frame's side rules run on past
    the bottom rule as elapsed-time ticks, and _frame_bbox ends the box
    where THEY end — row 423 for a rule on row 419 on the 977 px stage
    render (00047 p56), 626 for 620 on the 1265 px whole-job one. The page
    prints its zero tick on the rule (and the pens resting at zero on it),
    so an axis anchored on the box's bottom put zero four rows under the
    ink and every reading of the chart about 1.4% of full scale high near
    zero: WH and DH Prop Conc at rest never read zero on #50, #104 and #581
    (00047 p56, 00015 p35, 00016 p46).

    The rule is a row dark right across the frame. A dark pen lying at zero
    darkens the row under it too (the pen is two pixels and straddles the
    rule), so of the lowest run of such rows the TOP one is the rule. A
    scanned page's frame (scan_frames) already ends on its rule, and comes
    back as it went in."""
    x0, y0, x1, y1 = box
    a = np.asarray(img)
    y1 = min(y1, a.shape[0] - 1)
    dark = (a[y0 + 1:y1 + 1, x0:x1 + 1].astype(int).sum(axis=2) < 400).mean(axis=1)
    rows = np.flatnonzero(dark >= 0.9) + y0 + 1
    if not len(rows):
        return y1
    floor = int(rows[-1])
    while floor - 1 in rows:
        floor -= 1
    return floor


def extract_image(img, sample_sec=1.0, box=None):
    """-> (samples, channels, info) for one main Trican chart image.
    `box` gives the plot frame when the caller already knows it (a scanned
    page, where the frame is found on the whole page — see scan_frames)."""
    img = np.asarray(img).astype(int)
    if box is None:
        box = _frame_bbox(img)
    if box is None:
        raise ValueError("trican: no plot frame")
    x0, y0, x1, y1 = box
    if x1 - x0 < 300 or y1 - y0 < 120:
        raise ValueError("trican: frame too small")

    mcal = time_axis(img, x0, x1, y1)
    if mcal is not None:
        ta, tb = mcal[0] * 60.0, mcal[1] * 60.0     # minutes -> seconds
    else:
        tcal = ar.time_calibration(img, x0, x1, y1)
        if tcal is None:
            raise ValueError("trican: time axis unreadable")
        ta, tb = tcal
    t_start = ta + tb * x0
    n = int((ta + tb * x1) - t_start)
    if not (60 < n < 400000):
        raise ValueError(f"trican: implausible duration {n}s")
    clock = clock_axis(img, x0, x1, y0, tb)

    # From here on y1 is the frame's bottom RULE, the row both value axes
    # read zero on, and no longer the box's bottom, which on this render is
    # the end of the side rules' tick marks four rows under it (see
    # _frame_floor). The elapsed-time strip above was read under the box,
    # under those ticks, as it always was. The mask crops below end one row
    # under the rule again too, which puts curve_trace.fill_under's "at the
    # floor" band (2% of the crop, from its bottom) back on the axis: with
    # four blank rows under the rule it reached 0.6% of the axis, and WH
    # Prop Conc at rest under DH Prop Conc through the pad was left blank.
    y1 = _frame_floor(img, box)
    rows = grid_rows(img, x0, x1, y0, y1)
    press = _axis_fit(_ocr_column(img, 0, x0 - 1, y0, y1, "left"),
                      rows, y0, y1)
    rate = _axis_fit(_ocr_column(img, x1 + 2, img.shape[1], y0, y1, "right"),
                     rows, y0, y1)
    press = _plausible(_snap_zero(press, y0, y1), y0, y1,
                       (20.0, 250.0), (15000.0, 250000.0))
    rate = _plausible(_snap_zero(rate, y0, y1), y0, y1, (1.5, 60.0), None)
    fits = {"press": press, "rate": rate}
    # The left axis is titled MPa but ticked in kPa on every document seen;
    # decide per chart rather than trusting the title, since the title is
    # demonstrably wrong.
    press_scale = 0.001 if press and abs(press[0] + press[1] * y0) > 1000 \
        else 1.0

    masks = series_masks(img)
    samples = np.arange(int(n / sample_sec)) * sample_sec
    channels, notes = [], []
    # WH Conc is painted first and DH Conc over it, on this layout as on
    # layout B: two staircases, the second delayed, and wherever the delayed
    # one catches up the page shows light green and no dark green at all.
    # 00016 p76 (#642): of 187 columns with no WH ink inside its span, 117
    # have DH's ink exactly at WH's row. Traced first, then deduced from
    # DH's own trace — see curve_trace.fill_under; islands=False because
    # this tracer keeps every column it reads.
    traced = {}
    for key, _l, _u, _a, _f in SERIES:
        mask = masks.get(key)
        if mask is None or not mask.any():
            continue
        y_end = min(y1 + 2, mask.shape[0])
        sub = mask[y0 + 1:y_end, x0 + 1:x1]
        py = ar.curve_positions(sub)
        _rejoin_notches(sub, py)
        _edge_tail(sub, py)
        traced[key] = (sub, py)
    # The page paints the series in legend order, each over the ones before
    # it, so a curve that coincides with a later one is hidden under it. WH
    # Conc under DH Conc was the first pair (#642); 00026 p84 (#646) has
    # Surface Pressure under WH Rate for 30 of its 44 minutes — the two sit on
    # the same rows at 56 MPa and 9.9 m3/min — and p70 has BH Pressure under
    # WH Rate the same way. Deduced in paint order so a chain (BH under
    # Surface under Rate) is walked through a cover that has itself been
    # filled. The names are the legend's, so the note reads like the page.
    deduced_cols = _deduce_under(traced, notes)
    for key, label, unit, axis, factor in SERIES:
        scale = factor * (press_scale if axis == "press" else 1.0)
        cal = fits.get(axis)
        mask = masks.get(key)
        if mask is None or not mask.any():
            continue
        # Read one row PAST the frame, and pull anything found there back onto
        # it.  A curve resting at zero is drawn ON the bottom frame line, and
        # the frame is painted over it: the pen is 2px, so it straddles y1 and
        # y1+1, the black frame takes y1, and the only surviving green is the
        # row a [y0+1:y1] crop throws away.  That is the whole of the client's
        # "conc having issues" (#105, #109) — the tracer was discarding
        # nothing, the mask simply never saw the ink.  Measured on 00005 p75,
        # 311 of the 327 blank columns have conc ink at y1+1; corpus-wide over
        # 103 chart pages, 22,262 of 23,311 (95.5%).
        #
        # Safe for the other three series because they put nothing there.
        # Counting every masked pixel below the frame across those 103 pages:
        # BH Pressure, Surface Pressure and WH Rate score 0 on every row from
        # y1 to y1+4, while WH Prop Conc has 9,582 and DH Prop Conc 24,476 —
        # all of them on y1+1 exactly, none on y1+2 or beyond.  So this widens
        # by one row, not by a guess, and only the two conc traces can move.
        sub, py_rel = traced[key]
        cov = float(sub.any(axis=0).mean())
        if cov < 0.05:
            continue
        if cal is None:
            notes.append(f"{label}: {axis} axis unreadable")
            continue
        a, bb, ntick = cal
        # Clamp to the frame rather than reading the row literally: y1 is the
        # axis zero, so a value taken at y1+1 would export a small NEGATIVE
        # concentration for ink the chart drew to mean zero.  The clamp only
        # bites where the pen fell below the frame; a curve inside the plot is
        # untouched.
        py = np.minimum(py_rel + y0 + 1, float(y1))
        vals = (a + bb * py) * scale
        n_cols = sub.shape[1]
        t_cols = (ta + tb * (np.arange(n_cols) + x0 + 1)) - t_start
        if np.isfinite(vals).sum() < 30:
            continue
        v = ct.resample(samples, t_cols, vals)
        # This channel's axis read AT the plot frame's top and bottom edges —
        # the same two rows geom's v0/v1 quote, in the same units the values
        # are exported in. Ghost mode stretches the page between those edges,
        # so a curve drawn against this pair lands on its own ink; drawn
        # against the tick range alone it sits a constant fraction of the plot
        # away, because the outermost tick is not the frame.
        chan = {"key": key, "label": label, "unit": unit,
                "color": "", "values": v, "ticks": ntick,
                "coverage": cov,
                "axis_frame": (float((a + bb * y0) * scale),
                               float((a + bb * y1) * scale))}
        # Which of this channel's samples were deduced from under a covering
        # curve rather than traced from its own ink, on the same grid as
        # `values`. A deduced stretch is a real reading in the sense that the
        # column forced it, but it was never drawn, so it travels labelled
        # and the Lab draws it differently rather than letting it pass for
        # ink. Resampled with the values so the two cannot drift apart.
        cols = deduced_cols.get(key)
        if cols:
            flag = np.zeros(n_cols, dtype=float)
            flag[np.fromiter(sorted(cols), dtype=int)] = 1.0
            chan["deduced"] = np.nan_to_num(
                ct.resample(samples, t_cols, flag)) >= 0.5
        channels.append(chan)
    if not channels:
        raise ValueError("trican: no channel calibrated; " + "; ".join(notes[:3]))
    # t0_seconds is the chart's own elapsed-time origin, kept because these
    # per-stage windows are cut out of ONE job-long clock: stage 5 starts at
    # 415 min, not at 0, and the exported samples restart at 0.
    # the plot's bottom is the rule (y1 above), so the page geometry's v1 and
    # every channel's axis_frame quote the same row and the ghost lines up
    info = {"plot": (x0, y0, x1, y1), "t0_seconds": float(t_start),
            "duration_s": int(n),
            "notes": notes, "press_scale": press_scale,
            # the elapsed axis as read (seconds = ta + tb * column), so the
            # chemical chart under this one can be put on the same clock
            "time_cal": (float(ta), float(tb)),
            # the chart's own wall clock at sample 0, from the Clock Time
            # strip above the frame; None when that strip could not be read
            "clock_s": None if clock is None else clock[0],
            "clock_labels": None if clock is None else (clock[1], clock[2]),
            "press_axis": None if press is None else
            (press[0] + press[1] * y1, press[0] + press[1] * y0),
            "rate_axis": None if rate is None else
            (rate[0] + rate[1] * y1, rate[0] + rate[1] * y0)}
    return samples, channels, info


def _main_image(page):
    """The PRESSURES/RATES/CONC image on this page.

    Chosen by the printed title rather than by size or order: the chemical
    chart is the same 977x483 render and sits directly below, so "first" or
    "biggest" picks it whenever the page order flips.
    """
    imgs = [im for im in page.get_images(full=True)
            if im[2] >= 700 and im[3] >= 400]
    if not imgs:
        raise ValueError("trican: no chart image")
    rects = []
    for im in imgs:
        try:
            rs = page.get_image_rects(im[0])
        except Exception:
            rs = []
        if rs:
            rects.append((rs[0].y0, im))
    if not rects:
        return imgs[0]
    rects.sort()
    hits = page.search_for(MAIN_TITLE)
    if hits:
        ty = min(h.y0 for h in hits)
        below = [(y, im) for y, im in rects if y >= ty - 4]
        if below:
            return below[0][1]
    return rects[0][1]


def _pixmap(doc, im):
    pix = fitz.Pixmap(doc, im[0])
    if pix.colorspace is None:
        raise ValueError("trican: mask image")
    if pix.alpha or pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, 3)


def _attach_geom(page, im, img, info):
    """Chart geometry in PAGE units, so the Lab can lay the source page
    behind our curves (ghost mode) instead of showing a blank overlay.

    Everything above works in IMAGE pixels; the page embeds that image at a
    known rect, so the conversion is a plain scale + offset — exactly
    step1/hal1's raster case, and it uses their converter to inherit their
    convention. Two things that convention gets right and are easy to get
    wrong here:

      - `ta` comes out relative to the STAGE start. It has to: layout A's
        elapsed axis is CUMULATIVE OVER THE WHOLE JOB (stage 5 of 00041 runs
        415.0-477.9 min) while the exported samples restart at 0.
        _page_geom subtracts info["t0_seconds"], which is that stage's
        origin on the job clock.
      - v0/v1 are the frame's top and bottom rows, and each channel's
        axis_frame is its axis read at those SAME two rows. Quote them at
        different rows and every curve sits a constant distance off its ink.
    """
    try:
        r = page.get_image_rects(im[0])[0]
    except Exception:
        return
    if r.width <= 1 or r.height <= 1:
        return
    h, w = img.shape[:2]
    info["geom"] = _page_geom(info, w / r.width, h / r.height, r.x0, r.y0)


# A scanned page (00006-00008, Trican 2018 Spirit River: the layout-A page
# photocopied, one image per page with an OCR layer) has no chart image of
# its own — the "main image" is the whole page — and its frame edges are
# jpeg-soft: the left edge is not dark for 60% of the page's height, so
# _frame_bbox finds nothing. The edges ARE the longest dark runs on the
# page, and a frame is a pair of them one above the other.
# 00006 p48's top edge is only 0.47 of the width under 380 and 0.70 under
# 450: the photocopy thins the rule. 450 still excludes the grey gridlines.
SCAN_ROW_FRAC = 0.45     # a frame edge spans at least this much of the width
SCAN_DARK = 450          # R+G+B under this is the frame's ink on a scan
SCAN_MARGIN = (160, 100, 170, 90)   # left, top, right, bottom: room for the
                                    # tick ladders and the clock strip


def _longest_run(row):
    """(length, first, last) of the longest run of True in a 1-D mask."""
    best = (0, 0, 0)
    cur = start = 0
    for i, v in enumerate(row):
        if v:
            if cur == 0:
                start = i
            cur += 1
            if cur > best[0]:
                best = (cur, start, i)
        else:
            cur = 0
    return best


def scan_frames(img):
    """The plot frames on a scanned page -> [(x0, y0, x1, y1)], top first.

    Rows whose longest dark run spans SCAN_ROW_FRAC of the width are frame
    edges (00006 p42: rows 457 and 770 for the treatment chart, 1102 and
    1376 for the chemical one, nothing else). Consecutive edge rows are one
    edge; edges are paired top-to-bottom where their runs line up in x,
    and the frame's columns are the run's own extent.
    """
    arr = np.asarray(img).astype(int)
    H, W = arr.shape[:2]
    dark = arr.sum(axis=2) < SCAN_DARK
    cand = np.where(dark.sum(axis=1) >= SCAN_ROW_FRAC * W)[0]
    edges = []
    for y in cand:
        n, a, b = _longest_run(dark[y])
        if n < SCAN_ROW_FRAC * W:
            continue
        if edges and y - edges[-1][-1][0] <= 3:
            edges[-1].append((int(y), a, b))
        else:
            edges.append([(int(y), a, b)])
    frames, i = [], 0
    while i + 1 < len(edges):
        top = edges[i]
        j = i + 1
        while j < len(edges):
            bot = edges[j]
            if abs(top[0][1] - bot[0][1]) < 0.1 * W and abs(top[0][2] - bot[0][2]) < 0.1 * W:
                break
            j += 1
        if j >= len(edges):
            i += 1
            continue
        bot = edges[j]
        y0, y1 = top[0][0], bot[-1][0]
        x0 = min(min(a for _, a, _ in top), min(a for _, a, _ in bot))
        x1 = max(max(b for _, _, b in top), max(b for _, _, b in bot))
        if y1 - y0 >= 0.08 * H and x1 - x0 >= 0.4 * W:
            frames.append((int(x0), int(y0), int(x1), int(y1)))
        i = j + 1
    return frames


def extract_page(page, sample_sec=1.0, text=None):
    """-> (meta, samples, channels, info). `text` stands in for the page's
    own text layer on a scanned page (see detect_scanned)."""
    im = _main_image(page)
    img = _pixmap(page.parent, im)
    meta = page_meta(page, text)
    arr = np.asarray(img).astype(int)
    box = _frame_bbox(arr)
    if box is not None:
        samples, channels, info = extract_image(arr, sample_sec, box=box)
    else:
        frames = scan_frames(arr)
        if not frames:
            raise ValueError("trican: no plot frame")
        x0, y0, x1, y1 = frames[0]              # the treatment chart is the upper one
        H, W = arr.shape[:2]
        ml, mt, mr, mb = SCAN_MARGIN
        cx0, cy0 = max(0, x0 - ml), max(0, y0 - mt)
        crop = arr[cy0:min(H, y1 + mb), cx0:min(W, x1 + mr)]
        samples, channels, info = extract_image(
            crop, sample_sec, box=(x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0))
        px = info.get("plot")
        if px:
            info["plot"] = (px[0] + cx0, px[1] + cy0, px[2] + cx0, px[3] + cy0)
        info.setdefault("notes", []).append(
            "scanned page: the plot frame was found on the page image and the "
            "chart read from a crop around it; the scan's colours are softer "
            "than a rendered page's")
    if not meta.get("continuous") and info["duration_s"] > STAGE_MAX_S:
        raise ValueError("trican: implausible stage duration "
                         f"{info['duration_s']}s")
    _attach_geom(page, im, img, info)
    return meta, samples, channels, info


# ------------------------------------------ layout A: the chemical chart
#
# Under every stage's treatment chart a layout-A page prints a second render
# of the same size, "CHEMICAL CONCENTRATIONS", and it was never read: the
# additive pens a tester flagged missing on eight books (Carmine, #50, #104,
# #581, #679, #680, #777, #778, #779) are all on it. It is the treatment
# chart's twin: the same frame, the same Clock Time strip above it and the
# same Elapsed Time strip below it, over the same minutes. What differs:
#
#   * one value axis, on the left, titled "Chemical Conc." with its unit in
#     brackets (often 0..1 or 0..5, but auto-scaled — 00041 p91 prints
#     0, 0.328, ... 1.64 — so it is read, never snapped to a round number);
#   * the pens are the job's own additives, two to three a book, each a
#     colour of its own, and the legend above the plot is the only place
#     they are named: a short rule in the pen's colour, then the name.
#     Black is one of the colours on every book seen, so the frame and the
#     legend's own text share a pen's ink.
#
# So the legend is read first (chem_legend), each pen traced in its own
# colour (_chem_masks), the value axis fitted like the treatment chart's
# and anchored on the frame, and the elapsed axis read exactly as the
# treatment chart's is — and where it lands where the treatment chart's
# does, which on this template it always should, the chemical pens take the
# treatment chart's clock outright, so the two charts of a page export on
# one grid.
#
# The plot frame's bottom RULE is the zero row here as on the treatment
# chart (_frame_floor), not the bottom of _frame_bbox's box: the side rules
# run four pixels past the rule as tick marks, and a chemical pen resting at
# zero would read a few hundredths of the axis above it.

CHEM_SWATCH_MIN = 15       # px: a legend rule is at least this long ...
CHEM_SWATCH_MAX = 0.2      # ... and at most this share of the image width
CHEM_SWATCH_TOL = 24       # a rule is one colour: no channel moves further
# Two pens closer than this (RGB distance) cannot be told apart pixel by
# pixel once the renderer has blended them into the white page; nor can a
# pen this close to the page or to the grid's grey (and see _too_close for
# the same hue lighter or darker). On the books seen the pens are black,
# cyan, red and a dark green; the nearest two are black and the green, 128
# apart, and the nearest pen to the grid is black, 365.
CHEM_PEN_NEAR = 80.0
CHEM_TOP_RANGE = (0.05, 1000.0)    # what the value axis's top can be
CHEM_ALPHA = 0.35          # a pen's ink is at least this far from white to it
CHEM_RESID = 20.0          # ... and this close to a mixture of pen, page and black
CHEM_OCCLUDE = 10          # rows of another pen's ink that can break a stroke
_PAGE_RGB = (255.0, 255.0, 255.0)
_GRID_RGB = (211.0, 211.0, 211.0)


def _chem_image(page):
    """The CHEMICAL CONCENTRATIONS image on this page -> image tuple, or
    None. Chosen by its printed title, like _main_image, and never the
    treatment chart's own image."""
    hits = page.search_for(CHEM_TITLE)
    if not hits:
        return None
    try:
        main = _main_image(page)
    except ValueError:
        return None
    ty = min(h.y0 for h in hits)
    cands = []
    for im in page.get_images(full=True):
        if im[0] == main[0] or im[2] < 700 or im[3] < 400:
            continue
        try:
            rs = page.get_image_rects(im[0])
        except Exception:
            rs = []
        if rs and rs[0].y0 >= ty - 4:
            cands.append((rs[0].y0, im))
    if not cands:
        return None
    return min(cands, key=lambda c: c[0])[1]


def _chem_swatches(img, box):
    """The legend's rules above the plot -> [{"rgb", "x": (from, to), "y"}].

    A rule is a run of one colour CHEM_SWATCH_MIN px or longer, one to
    three rows thick, with page above and below it: a line of text has ink
    over and under any run in it, and its glyphs are never this long. The
    frame's top rule is excluded by stopping short of it, and a rule's
    colour is its own (median) ink — black included."""
    x0, y0, x1, y1 = box
    a = np.asarray(img).astype(int)
    reg = a[:max(0, y0 - 2)]
    H, W = reg.shape[:2]
    if H < 6:
        return []
    longest = max(CHEM_SWATCH_MIN, int(CHEM_SWATCH_MAX * W))
    runs = []
    for y in range(H):
        row = reg[y]
        ink = row.min(axis=1) < 235
        xs = np.flatnonzero(ink)
        if len(xs) < CHEM_SWATCH_MIN:
            continue
        x = int(xs[0])
        while x < W:
            if not ink[x]:
                x += 1
                continue
            c = row[x]
            e = x
            while e + 1 < W and ink[e + 1] and \
                    np.abs(row[e + 1] - c).max() <= CHEM_SWATCH_TOL:
                e += 1
            if CHEM_SWATCH_MIN <= e - x + 1 <= longest:
                runs.append([y, y, x, e])
            x = e + 1
    ents = []
    for r in runs:
        for e in ents:
            if abs(e[2] - r[2]) <= 2 and abs(e[3] - r[3]) <= 2 \
                    and r[0] - e[1] <= 1:
                e[1] = r[0]
                break
        else:
            ents.append(list(r))
    out = []
    for ya, yb, xa, xb in ents:
        if yb - ya > 2:
            continue
        m0, m1 = xa + (xb - xa) // 4, xb - (xb - xa) // 4 + 1
        above = reg[max(0, ya - 2), m0:m1].min(axis=1) < 200
        below = reg[min(H - 1, yb + 2), m0:m1].min(axis=1) < 200
        if above.mean() > 0.2 or below.mean() > 0.2:
            continue
        rgb = np.median(reg[ya:yb + 1, xa:xb + 1].reshape(-1, 3), axis=0)
        out.append({"rgb": tuple(int(v) for v in rgb), "x": (int(xa), int(xb)),
                    "y": (ya + yb) / 2.0})
    # reading order: column by column, top to bottom
    cols = []
    for e in sorted(out, key=lambda e: e["x"][0]):
        if not cols or e["x"][0] - cols[-1] > 8:
            cols.append(e["x"][0])
        e["col"] = len(cols) - 1
    return sorted(out, key=lambda e: (e["col"], e["y"]))


def _ocr_text(crop, scale=4):
    from PIL import Image
    pil = Image.fromarray(np.pad(np.asarray(crop).astype(np.uint8), 8,
                                 constant_values=255))
    pil = pil.resize((pil.width * scale, pil.height * scale), Image.LANCZOS)
    try:
        return ar.ocr_line(np.array(pil), psm=7)
    except Exception:                            # pragma: no cover - OCR
        return ""


def _chem_entry_text(img, e, ents):
    """OCR the name printed after one legend rule -> text ('' if none).

    The name runs from just past the rule to the next column's rule, and
    stops at the first wide stretch of page — the legend sits on its own,
    but a long blank keeps a stray mark further along out of the name."""
    a = np.asarray(img).astype(int)
    yc = int(round(e["y"]))
    xa = e["x"][1] + 4
    right = [o["x"][0] for o in ents
             if o is not e and o["x"][0] > e["x"][1] and abs(o["y"] - e["y"]) < 8]
    xb = (min(right) - 8) if right else a.shape[1]
    if xb - xa < 6:
        return ""
    crop = a[max(0, yc - 10):yc + 11, xa:xb].min(axis=2)
    ink = np.flatnonzero((crop < 160).any(axis=0))
    if not len(ink):
        return ""
    g = np.split(ink, np.flatnonzero(np.diff(ink) > 25) + 1)[0]
    if g[0] > 12:                    # nothing printed right after the rule
        return ""
    crop = crop[:, max(0, g[0] - 3):g[-1] + 4]
    rows = np.flatnonzero((crop < 160).any(axis=1))
    crop = crop[max(0, rows[0] - 3):rows[-1] + 4]
    return _ocr_text(crop)


_CHEM_UNIT = re.compile(r"[({]\s*([^)}]*?)\s*[)}]?\s*$")


def _chem_units(raw):
    """A printed unit, OCR'd -> 'L/m3', 'kg/m3', 'L/m3 or kg/m3' or ''.
    The superscript three comes back as '?', '*', '^' or a quote."""
    s = re.sub(r"\s+", "", str(raw or "").lower())
    s = s.replace("lim", "l/m").replace("|", "/").replace("\\", "/")
    got = []
    for m in re.finditer(r"(kg|l)/m(in)?", s):
        u = ("L/min" if m.group(2) else "L/m3") if m.group(1) == "l" else "kg/m3"
        if u not in got:
            got.append(u)
    return " or ".join(got)


def _chem_name(text):
    """A legend line -> (name as printed, unit or ''), or None when no name
    reads. The name is kept as the legend prints it — only OCR speckle at
    either end goes — and a bracketed unit after it is split off."""
    text = " ".join(str(text or "").split())
    unit = ""
    m = _CHEM_UNIT.search(text)
    if m and _chem_units(m.group(1)):
        unit = _chem_units(m.group(1))
        text = text[:m.start()]
    name = re.sub(r"[^A-Za-z0-9 .,\-#@/+&%()]", "", text)
    name = " ".join(name.split()).strip(" .,-")
    if len(re.findall(r"[A-Za-z0-9]", name)) < 2 or not re.search(r"[A-Za-z]", name):
        return None
    return name, unit


def _chem_axis_unit(img, box, floor):
    """The unit in the rotated value-axis title ("Chemical Conc. (l/m3)")
    -> as _chem_units, or ''. The title is the ink left of the tick
    labels, which are the column of ink nearest the frame."""
    x0, y0, _x1, _y1 = box
    a = np.asarray(img).astype(int)
    strip = a[y0:floor + 1, :max(0, x0 - 2)]
    if strip.size == 0:
        return ""
    dark = strip.min(axis=2) < 160
    cols = np.flatnonzero(dark.any(axis=0))
    if not len(cols):
        return ""
    groups = np.split(cols, np.flatnonzero(np.diff(cols) > 4) + 1)
    if len(groups) < 2:
        return ""
    xa, xb = int(groups[0][0]), int(groups[-2][-1])
    crop = strip[:, max(0, xa - 3):xb + 4].min(axis=2)
    rows = np.flatnonzero((crop < 160).any(axis=1))
    if not len(rows):
        return ""
    crop = crop[max(0, rows[0] - 3):rows[-1] + 4]
    from PIL import Image
    pil = Image.fromarray(np.pad(crop.astype(np.uint8), 8, constant_values=255))
    pil = pil.rotate(-90, expand=True)
    pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
    try:
        text = ar.ocr_line(np.array(pil), psm=6)
    except Exception:                            # pragma: no cover - OCR
        return ""
    m = re.search(r"[({]([^)}]*)[)}]?", text)
    return _chem_units(m.group(1)) if m else ""


def chem_legend(img, box):
    """The chemical chart's legend -> [{"rgb", "name", "unit", "text"}] in
    legend order; "name" is None for an entry whose text did not read."""
    ents = _chem_swatches(img, box)
    out = []
    for e in ents:
        text = _chem_entry_text(img, e, ents)
        nu = _chem_name(text)
        out.append({"rgb": e["rgb"], "text": text,
                    "name": nu[0] if nu else None,
                    "unit": nu[1] if nu else ""})
    return out


def _neutral(p):
    p = np.asarray(p, float)
    return p.max() - p.min() < 40


def _pen_fit(px, p):
    """How a pixel is made of pen `p` -> (pen share, residual), per pixel.

    The page is a render, so a pen's ink is its colour laid over white at
    full strength in the stroke's core and at part strength at its edges,
    and where it runs along the frame or under the black pen, part black as
    well: px = s * pen + w * white (+ the rest black). The pen's share `s`
    and how far the pixel lies from every such mixture are fitted by least
    squares. A black or grey pen mixes only along the grey axis, so for it
    the share is how dark the pixel is and the residual its colour."""
    p = np.asarray(p, np.float32)
    if _neutral(p):
        m = px.mean(axis=-1)
        share = 1.0 - m / 255.0
        res = np.sqrt(((px - m[..., None]) ** 2).sum(axis=-1))
        return share, res
    w = np.asarray(_PAGE_RGB, np.float32)
    a11, a12, a22 = float(p @ p), float(p @ w), float(w @ w)
    det = a11 * a22 - a12 * a12
    b1, b2 = px @ p, px @ w
    s = (a22 * b1 - a12 * b2) / det
    t = (a11 * b2 - a12 * b1) / det
    # a negative share is a pixel off the mixture's edge: fit the edge
    neg_t = t < 0
    s = np.where(neg_t, b1 / a11, s)
    t = np.where(neg_t, 0.0, t)
    neg_s = s < 0
    t = np.where(neg_s, np.maximum(b2 / a22, 0.0), t)
    s = np.maximum(s, 0.0)
    fit = s[..., None] * p + t[..., None] * w
    return s, np.sqrt(((px - fit) ** 2).sum(axis=-1))


def _too_close(pens):
    """Legend colours -> the indices of the pens that cannot be told apart:
    from each other, or from the page or the grid behind them.

    Two pens are one to the eye of _pen_fit when either is a mixture of the
    other with white and black — the same hue, lighter or darker (two greys,
    or a green and a dark green) — or when they are simply near. A pen that
    is grey but not near-black is the grid's own colour."""
    bad = set()
    P = [np.asarray(p, np.float32) for p in pens]
    for i, p in enumerate(P):
        if min(np.linalg.norm(p - np.asarray(_PAGE_RGB)),
               np.linalg.norm(p - np.asarray(_GRID_RGB))) < CHEM_PEN_NEAR:
            bad.add(i)
        if _neutral(p) and p.mean() > 90:
            bad.add(i)
        for j in range(i + 1, len(P)):
            q = P[j]
            # (black and white are a mixture of every colour, so the hue
            # test is between two coloured pens only)
            hued = not _neutral(p) and not _neutral(q)
            same = (_neutral(p) and _neutral(q)) or \
                np.linalg.norm(p - q) < CHEM_PEN_NEAR or \
                (hued and min(float(_pen_fit(q[None], p)[1][0]),
                              float(_pen_fit(p[None], q)[1][0])) < CHEM_RESID)
            if same:
                bad.update((i, j))
    return bad


def _chem_masks(img, box, floor, pens):
    """Each legend colour's ink inside the plot -> [mask], one per pen.

    A pixel is a pen's when it is a mixture of that pen with the page (and
    black — see _pen_fit) within CHEM_RESID, holding at least CHEM_ALPHA of
    the pen: a near-vertical stroke, a spike, is drawn at about half
    strength in each of the two columns it straddles, which is why the bar
    is no higher. Where two pens claim a pixel the one it fits better takes
    it. Nothing else is anyone's: the grid's grey is 17% black, and a blend
    of two pens fits neither.

    The frame's rules are nobody's ink — they are black, and so is a pen on
    every book seen. One row under the bottom rule is kept: a pen at zero
    straddles the rule and only that row shows it.

    A pen's stroke in one column is one unbroken stretch — the pen moved
    through it — so a break in it that another pen's ink fills, up to
    CHEM_OCCLUDE rows, is that pen painted across it and is closed."""
    x0, y0, x1, _y1 = box
    a = np.asarray(img).astype(np.float32)
    H, W = a.shape[:2]
    ya, yb = y0, min(H, floor + 2)
    reg = a[ya:yb, x0:x1 + 1]
    owner = np.full(reg.shape[:2], -1, int)
    best = np.full(reg.shape[:2], np.inf, np.float32)
    for k, p in enumerate(pens):
        share, res = _pen_fit(reg, p)
        ok = (share >= CHEM_ALPHA) & (res <= CHEM_RESID) & (res < best)
        owner[ok] = k
        best[ok] = res[ok]
    owner[0, :] = -1                              # top rule
    owner[floor - ya, :] = -1                     # bottom rule
    owner[:, 0] = -1                              # side rules
    owner[:, -1] = -1
    inked = owner >= 0
    masks = []
    for k in range(len(pens)):
        own = owner == k
        other = inked & ~own
        for c in np.flatnonzero(own.any(axis=0)):
            rows = np.flatnonzero(own[:, c])
            for r0, r1 in zip(rows[:-1], rows[1:]):
                if 1 < r1 - r0 <= CHEM_OCCLUDE + 1 and other[r0 + 1:r1, c].all():
                    own[r0 + 1:r1, c] = True
        m = np.zeros((H, W), bool)
        m[ya:yb, x0:x1 + 1] = own
        masks.append(m)
    return masks


def _pair_under(traced, a, b):
    """(hidden, cover) for two pens: legend order (b painted over a) unless
    the pixels say clearly that a is painted over b — see _conc_under."""
    def blanks(x, y):
        ix = traced[x][0].any(axis=0)
        iy = traced[y][0].any(axis=0)
        if not ix.any():
            return 0
        lo = int(np.argmax(ix))
        hi = int(len(ix) - np.argmax(ix[::-1]))
        return int((~ix[lo:hi] & iy[lo:hi]).sum())
    na, nb = blanks(a, b), blanks(b, a)
    if nb > na * 2 and nb >= 20:
        return (b, a)
    return (a, b)


def extract_chem_image(img, samples, ref, box=None):
    """-> (channels, info) for one CHEMICAL CONCENTRATIONS image, on the
    sample grid of the treatment chart above it; None where its legend
    names no pen (an empty chart prints none).

    `ref` is that treatment chart's info (its plot box, t0_seconds and
    time_cal). Raises ValueError where the legend reads but the chart
    cannot be calibrated."""
    img = np.asarray(img).astype(int)
    if box is None:
        box = _frame_bbox(img)
    if box is None:
        raise ValueError("no plot frame")
    x0, y0, x1, y1 = box
    if x1 - x0 < 300 or y1 - y0 < 120:
        raise ValueError("frame too small")
    floor = _frame_floor(img, box)
    legend = chem_legend(img, box)
    if not any(e["name"] for e in legend):
        return None
    notes = []

    # -- time: the treatment chart's axis, wherever the two share a frame.
    # The page prints them on one frame over the same minutes, and read
    # separately (time_axis on each) their elapsed axes agreed to within a
    # pixel and a half at both edges on all 282 chemical charts of the
    # eleven layout-A books on hand, so the treatment chart's reading is
    # taken as it is — the chemical pens land on its sample grid, and the
    # page's labels are not OCR'd a second time.
    rta, rtb = ref["time_cal"]
    t_start = float(ref["t0_seconds"])
    rbox = ref.get("plot") or (None,) * 4
    if rbox[0] == x0 and rbox[2] == x1:
        ta, tb = rta, rtb
    else:
        mcal = time_axis(img, x0, x1, y1)
        if mcal is None:
            raise ValueError("elapsed time axis unreadable")
        ta, tb = mcal[0] * 60.0, mcal[1] * 60.0
        notes.append("framed apart from the treatment chart above it; timed "
                     "from its own elapsed axis, on the same job clock")

    # -- value axis: left only, anchored on the frame's top and bottom rules
    rows = grid_rows(img, x0, x1, y0, floor)
    fit = _axis_fit(_ocr_column(img, 0, x0 - 1, y0, floor, "left"),
                    rows, y0, floor)
    fit = _plausible(fit, y0, floor, CHEM_TOP_RANGE)
    if fit is None:
        raise ValueError("value axis unreadable")
    a, b, ntick = fit

    # -- pens: traced in their own colours, the inseparable ones left out
    pens = [e["rgb"] for e in legend]
    close = _too_close(pens)
    masks = _chem_masks(img, box, floor, pens)
    axis_unit = None
    labels, traced, order = {}, {}, []
    seen = set()
    for k, e in enumerate(legend):
        hexc = "#%02x%02x%02x" % e["rgb"]
        if not e["name"]:
            notes.append(f"legend entry {k + 1} (pen {hexc}) did not read; "
                         f"that pen is left out")
            continue
        if aliases.canon(e["name"]):
            notes.append(f"{e['name']}: a treatment channel's name in the "
                         f"chemical legend; left out")
            continue
        if k in close:
            continue
        name = e["name"]
        while name in seen:
            name += " (2)"
        seen.add(name)
        key = f"chem{k}"
        labels[key] = name
        sub = masks[k][y0 + 1:floor + 2, x0 + 1:x1]
        py = ar.curve_positions(sub)
        _rejoin_notches(sub, py)
        _edge_tail(sub, py)
        traced[key] = (sub, py)
        order.append((key, k, e))
    if close:
        names = [legend[k]["name"] or f"entry {k + 1}" for k in sorted(close)]
        rgbs = ", ".join("#%02x%02x%02x" % legend[k]["rgb"] for k in sorted(close))
        notes.append(f"{' and '.join(names)}: drawn in colours too close to "
                     f"tell apart ({rgbs}), so not read rather than guessed")
    keys = [k for k, _i, _e in order]
    pairs = []
    for hi in range(len(keys) - 2, -1, -1):        # the last painted first
        for ci in range(hi + 1, len(keys)):
            pairs.append(_pair_under(traced, keys[hi], keys[ci]))
    deduced_cols = _deduce_under(traced, notes, pairs=pairs, labels=labels) \
        if len(keys) > 1 else {}

    channels = []
    for key, k, e in order:
        sub, py_rel = traced[key]
        cov = float(sub.any(axis=0).mean())
        if cov < 0.05:
            notes.append(f"{labels[key]}: no ink of its own on the plot")
            continue
        py = np.minimum(py_rel + y0 + 1, float(floor))
        vals = a + b * py
        if np.isfinite(vals).sum() < 30:
            continue
        n_cols = sub.shape[1]
        t_cols = (ta + tb * (np.arange(n_cols) + x0 + 1)) - t_start
        v = ct.resample(samples, t_cols, vals)
        unit = e["unit"]
        if not unit:
            if axis_unit is None:
                axis_unit = _chem_axis_unit(img, box, floor)
            unit = axis_unit
        chan = {"key": key, "label": labels[key], "unit": unit,
                "color": "#%02x%02x%02x" % e["rgb"], "values": v,
                "ticks": ntick, "coverage": cov,
                "axis_frame": (float(a + b * y0), float(a + b * floor))}
        cols = deduced_cols.get(key)
        if cols:
            flag = np.zeros(n_cols, dtype=float)
            flag[np.fromiter(sorted(cols), dtype=int)] = 1.0
            chan["deduced"] = np.nan_to_num(
                ct.resample(samples, t_cols, flag)) >= 0.5
        channels.append(chan)
    info = {"plot": (x0, y0, x1, floor), "notes": notes,
            "time_cal": (float(ta), float(tb)), "t0_seconds": t_start,
            "chem_axis": (float(a + b * floor), float(a + b * y0)),
            "legend": [(e["name"], e["rgb"]) for e in legend]}
    return channels, info


def extract_chem_page(page, ref, samples):
    """A layout-A stage page's CHEMICAL CONCENTRATIONS chart -> (channels,
    info) on the treatment chart's sample grid, or None where the page has
    no such chart or its legend names no pen. `ref` is the treatment
    chart's info from extract_page."""
    im = _chem_image(page)
    if im is None:
        return None
    img = _pixmap(page.parent, im)
    got = extract_chem_image(img, samples, ref)
    if got is None:
        return None
    channels, info = got
    x0, y0, x1, floor = info["plot"]
    ta, tb = info["time_cal"]
    try:
        r = page.get_image_rects(im[0])[0]
    except Exception:
        r = None
    if r is not None and r.width > 1 and r.height > 1:
        h, w = np.asarray(img).shape[:2]
        # _page_geom quotes `ta` from the chart's own left edge; the samples
        # count from the treatment chart's, which is the same instant
        # wherever the two share a frame
        own0 = ta + tb * x0
        g = _page_geom({"plot": info["plot"], "t0_seconds": own0,
                        "duration_s": tb * (x1 - x0)},
                       w / r.width, h / r.height, r.x0, r.y0)
        if g is not None:
            g["ta"] = g["ta"] + own0 - info["t0_seconds"]
            info["geom"] = g
    return channels, info


# ===================================================================
# Layout B — the 2024/2025 "Stage # N" reports
# ===================================================================
#
# A completely different render: 900x500 (main) + 900x300 (chemical) per
# stage page, no plot frame, dotted grey gridlines, legend UNDER the plot,
# clock-time x axis, and THREE value axes — pressure on the left, wellhead
# rate and proppant concentration stacked on the right, each printed in its
# series' own colour.  Nothing in the tree reads it: auto_raster.extract
# fails on the time axis (the labels are too pale for its <400 ink test) and
# its hue families miss both olives outright (olive has g only 5 above r,
# and the green rule wants 30).
#
# The page text carries its own answer key — "Pressure Average .. Maximum ..",
# "Wellhead Rate ..", "Proppant Conc .." — which is what the numbers below
# were checked against.

B_SERIES = [
    ("mainline", (255, 0, 0), "Mainline Pressure", "MPa", "press"),
    ("monitor", (189, 153, 153), "Monitor Pressure", "MPa", "press"),
    ("wh_rate", (78, 173, 228), "WH Slurry Rate", "m3/min", "rate"),
    ("wh_conc", (92, 97, 5), "WH Prop Conc", "kg/m3", "conc"),
    ("dh_conc", (199, 204, 51), "DH Prop Conc", "kg/m3", "conc"),
]
# Layout B paints in B_SERIES order, each curve over the ones before it, so
# one that coincides with a later curve is hidden under it — layout A's rule
# over a different set of series.
#
# Measured over 27 chart pages in 9 filings, counting the columns inside each
# curve's OWN drawn span where it has no ink and another curve does: DH Prop
# Conc never goes blank at all; WH Prop Conc does on 19 of 26 pages, worst 41%
# of its span, and that is the single pair this path already filled; Monitor
# Pressure on 9 of 27, worst 45%; WH Slurry Rate on 4 of 27, worst 72%. The
# last two were never recovered here at all. Mainline Pressure peaks at 4%,
# which is ink noise, but it is the deepest curve and costs nothing to walk.
#
# Layout A leaves its rate curve out of _UNDER_PAIRS; this table keeps it,
# because 00584 p28 draws WH Slurry Rate across 552 columns and leaves 395 of
# them to whatever is on top. fill_under decides every column against the
# cover's own trace, so a pair that never fires costs only the walk.
B_UNDER_PAIRS = (("mainline", "monitor"), ("mainline", "wh_rate"),
                 ("mainline", "wh_conc"), ("mainline", "dh_conc"),
                 ("monitor", "wh_rate"), ("monitor", "wh_conc"),
                 ("monitor", "dh_conc"),
                 ("wh_rate", "wh_conc"), ("wh_rate", "dh_conc"))
B_RADIUS = 42
# how far toward white a series' fringe still counts as its ink (0 = the
# colour itself, 1 = the page). (255,157,157) is 0.62 of the way; (255,201,201)
# is 0.79 and is left to the page.
B_BLEND_MAX = 0.8
# …and never nearer the page than this, in RGB distance: the page's own
# smudges are pale and they are nobody's ink
B_WHITE_MARGIN = 80.0


def b_masks(img):
    """Nearest-palette masks, cores only.

    The palette is byte-identical on every layout-B document sampled, so a
    radius test on the exact colours beats any hue rule — and it has to,
    because Monitor Pressure (189,153,153) is only 67 away from the grey the
    axis labels are printed in, and the two olives are 6 apart in hue.
    """
    flat = img.reshape(-1, 3).astype(float)
    # A stroke's anti-aliased fringe is the series colour BLENDED WITH THE
    # PAGE, and on a steep stroke the fringe is most of the ink: 01433 p177's
    # Mainline Pressure falls 43 → 30 MPa in nine columns and leaves
    # (254,163,163), (253,114,115) — 140 and more from pure red, outside
    # the radius, so the export had a 25-second hole where the page has a
    # line (#636). So each series claims the segment from its colour toward
    # white, up to B_BLEND_MAX of the way — still visibly coloured, never
    # the background — and a pixel belongs to the nearest segment within
    # B_RADIUS of it. Pure colours score exactly as before; Monitor's own
    # pink (189,153,153) stays 60+ from red's blend line and a grey label
    # is no nearer any segment than it was to the point.
    white = np.array([255.0, 255.0, 255.0])
    d = []
    for _k, c, _l, _u, _a in B_SERIES:
        c = np.array(c, float)
        v = white - c
        # the segment stops B_WHITE_MARGIN short of the page, whatever the
        # colour: for red that is 78% of the way, for Monitor's light pink
        # only 50% — a fixed fraction let (255,236,236) into Monitor's mask
        t_max = min(B_BLEND_MAX, 1.0 - B_WHITE_MARGIN / float(np.sqrt(v @ v)))
        t = ((flat - c) @ v) / float(v @ v)
        t = np.clip(t, 0.0, max(0.0, t_max))
        near = c + t[:, None] * v
        d.append(((flat - near) ** 2).sum(axis=1))
    d = np.stack(d, axis=1)
    best = d.argmin(axis=1)
    ok = d[np.arange(len(flat)), best] <= B_RADIUS ** 2
    out = {}
    for i, (key, _c, _l, _u, _a) in enumerate(B_SERIES):
        out[key] = ((best == i) & ok).reshape(img.shape[:2])
    return out


def _b_row_groups(mask_counts, thresh):
    groups, run = [], []
    for i, v in enumerate(mask_counts > thresh):
        if v:
            run.append(i)
        elif run:
            groups.append(run); run = []
    if run:
        groups.append(run)
    return groups


def b_box(img):
    """-> (x0, y0, x1, y1, gridline rows).

    There is no frame to find.  The baseline is the densest near-full-width
    row in the lower half — the axis rule, drawn solid where the gridlines
    are dotted — and the plot's left and right edges are the median span of
    the gridlines above it, which run the full width of the plot.
    """
    H, W = img.shape[:2]
    nw = img.sum(axis=2) < 720
    cnt = nw.sum(axis=1)
    lower = cnt.copy()
    lower[:H // 2] = 0
    y1 = int(np.argmax(lower))
    if cnt[y1] < 0.35 * W:
        raise ValueError("trican-B: no axis rule")
    rows = [g[len(g) // 2] for g in _b_row_groups(cnt[:y1 - 2], 0.28 * W)]
    if len(rows) < 3:
        raise ValueError("trican-B: no gridlines")
    # The longest near-solid run in the row, NOT the row's ink extent: every
    # tick label is printed centred on its own gridline, so the extent runs
    # out past the axis titles and puts the plot's right edge 60px inside the
    # label block.  A dotted gridline breaks by 2-3px; the gap to the first
    # label is far wider, so a 3px tolerance separates them cleanly.
    spans = []
    for r in rows + [y1]:
        xs = np.where(nw[r])[0]
        if len(xs) < 10:
            continue
        best = cur = (xs[0], xs[0])
        for x in xs[1:]:
            cur = (cur[0], x) if x - cur[1] <= 3 else (x, x)
            if cur[1] - cur[0] > best[1] - best[0]:
                best = cur
        spans.append(best)
    if not spans:
        raise ValueError("trican-B: no gridline span")
    x0 = int(np.median([sp[0] for sp in spans]))
    x1 = int(np.median([sp[1] for sp in spans]))
    if x1 - x0 < 300:
        raise ValueError("trican-B: plot too narrow")
    return x0, rows[0], x1, y1, rows + [y1]


def _b_darken(a, cut=700):
    """Pale grey label ink -> black on white, so OCR and the band finder can
    see it.  The clock labels sit around sum 620; every ink test in the tree
    is written for sum < 400-450 text and finds nothing at all."""
    m = a.sum(axis=2) < cut
    out = np.full(a.shape, 255, dtype=np.uint8)
    out[m] = 0
    return out.astype(int)


def _b_group_class(img, ca, cb, ya, yb):
    """Colour class of one ink column: press / rate / conc, or None."""
    crop = img[ya:yb, ca:cb]
    ink = crop.sum(axis=2) < 690
    if ink.sum() < 12:
        return None
    r, g, b = [float(crop[..., i][ink].mean()) for i in range(3)]
    if r > g + 35 and r > b + 35:
        return "press"
    if b > r + 35 and b > g + 10:
        return "rate"
    if g > b + 35 and g > r - 25:
        return "conc"
    # Olive: red and green together, well above blue. The 2026 sheets print
    # the Concentration (kg/m³) axis in full, 0 to 800, in a pale olive that
    # comes out about (147, 148, 122) — 26 above blue, short of the test
    # above — so the column was read (700, 500, 400, 100 on the right rows)
    # and thrown away, the axis was "derived" from the rate axis at 100 to 1
    # when these sheets run 50 to 1, and the printed-maximum check rightly
    # dropped both conc channels: 25 of 33 stages on 00036, 32 of 41 on
    # 00035 (#794, #795).
    if min(r, g) > b + 18 and abs(r - g) < 30:
        return "conc"
    return None


def _b_read_rotated(col, y0, y1):
    """Read one rotated tick column, trying both quarter turns.

    The three columns are not turned the same way — the pressure labels read
    one way and the concentration labels the other, so a fixed rotation gets
    half of them mirrored: "200" comes back as "002" and "600" as "006", which
    still parse as numbers and still land on the right rows.  Both turns are
    OCR'd and the one whose readings actually fall on a straight line wins.
    """
    from PIL import Image
    h_s = col.shape[0]
    best_pts, best_score = [], 0
    for k in (-1, 1):
        turned = np.rot90(col, k=k)
        pil = Image.fromarray(turned.astype(np.uint8))
        pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
        pts = []
        for text, cx, _cy in ar.ocr_words(np.array(pil).astype(int), psm=6,
                                          whitelist="0123456789.-"):
            t = text.replace(",", "").strip("-.")
            if re.fullmatch(r"\d+(\.\d+)?", t):
                px = int(cx / 3)
                py = (h_s - 1 - px) if k == -1 else px
                if y0 - 14 <= py <= y1 + 14:
                    pts.append((float(t), py))
        fit = _ransac(pts, y0, y1) if len(pts) >= 3 else None
        score = len(fit[2]) if fit else 0
        if score > best_score:
            best_pts, best_score = pts, score
    return best_pts


B_LABEL_EDGE_TRIM = 4      # px taken off a label column's plot-facing side on a retry


def b_tick_points(img, x0, x1, y0, y1):
    """-> {axis: [(value, row)]} from the three coloured tick columns.

    Layout B prints its value-axis labels ROTATED 90 degrees, reading bottom
    to top, so each strip is turned upright before OCR and the word's x in
    the turned image maps back to a row in the original.  Read flat they come
    back as "3" and "2" at random rows, which is what the first pass did.
    """
    from PIL import Image
    H, W = img.shape[:2]
    ya, yb = max(0, y0 - 14), min(H, y1 + 14)
    out = {}
    for xa, xb, side in ((0, max(1, x0 - 3), "left"),
                         (min(W - 1, x1 + 3), W, "right")):
        runs = _ink_columns(_b_darken(img[ya:yb, xa:xb]), gap=5)
        for ca, cb in runs:
            if cb - ca < 5:
                continue
            cls = _b_group_class(img, xa + ca, xa + cb, ya, yb)
            if cls is None:
                continue
            # the axis TITLE is printed in the same colour as its numbers and
            # sits outside them, so colour alone cannot tell them apart —
            # the column nearest the plot is the numbers
            dist = (x0 - (xa + cb)) if side == "left" else ((xa + ca) - x1)
            prev = out.get(cls)
            if prev is not None and prev[0] <= dist:
                continue
            col = _b_darken(img[:, max(0, xa + ca - 3):xa + cb + 3])
            pts = _b_read_rotated(col, y0, y1)
            if len(pts) < 3 and cb - ca >= 10:
                # A curve that runs a few pixels past the frame lands in the
                # label column nearest it: on 00036 p68 the rate curve's last
                # columns sit at x 794-796 beside labels at 797-807, and the
                # stub took the whole 0..16 ladder with it ("rate axis
                # unreadable", #794). Read again without the side that faces
                # the plot.
                cut = B_LABEL_EDGE_TRIM
                crop = (img[:, xa + ca + cut:xa + cb + 3] if side == "right"
                        else img[:, max(0, xa + ca - 3):xa + cb - cut])
                pts = _b_read_rotated(_b_darken(crop), y0, y1)
            if len(pts) >= 3:
                out[cls] = (dist, pts)
    return {k: v[1] for k, v in out.items()}


def b_time_axis(img, x0, x1, y1, start_hint=None):
    """Clock-time labels under the plot -> (seconds at x0, sec/px).

    `start_hint` is the Start Time the page prints in text, in seconds,
    when it has one — see _b_clock_fit for what it settles."""
    from PIL import Image
    H, W = img.shape[:2]
    strip = _b_darken(img[min(y1 + 2, H - 1):min(y1 + 46, H), :])
    band = _first_row_band(strip)
    if band is None:
        return None
    lab = strip[band[0]:band[1], :]
    pts = []
    for ca, cb in _ink_columns(lab, gap=8):
        if cb - ca < 12:
            continue
        cx = (ca + cb) / 2.0
        if not (x0 - 40 <= cx <= x1 + 40):
            continue
        crop = lab[:, max(0, ca - 4):cb + 4]
        pil = Image.fromarray(crop.astype(np.uint8))
        pil = pil.resize((pil.width * 4, pil.height * 4), Image.LANCZOS)
        for text, _wx, _wy in ar.ocr_words(np.array(pil).astype(int), psm=7,
                                           whitelist="0123456789:"):
            m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
            if m:
                pts.append((int(m.group(1)) * 3600 + int(m.group(2)) * 60, cx))
                break
    if len(pts) < 3:
        return None
    pts.sort(key=lambda p: p[1])
    fit = _b_clock_fit(pts, x0, x1, start_hint)
    # An axis may span days and be right — 00028 p180 plots 16:00 "7. Jul"
    # 08:00 16:00 "8. Jul" 08:00 16:00 around a 139-minute stage that the
    # printed window then cuts out — and such a fit explains every label it
    # read. A multi-day fit that leaves labels unexplained is the misread.
    if fit is None or (fit[1] * (x1 - x0) > B_STAGE_MAX_S
                       and _b_explained(fit, pts) < len(pts) - 1):
        # The 2026 sheets print the clock in a thin grey face the OCR loses
        # whole digits of: 00036 p83's 15:45 16:00 16:15 16:30 16:45 17:00
        # come back 5:45 1:00 16:15 16:39 1:45 17:00, and p79's 11:00-11:40
        # as 7:00 13:10 (unread) 7:39 11:40 — one label right in five. The
        # fit above then either finds nothing or lines up the misreads as
        # midnight crossings and fits a stage of four days (#794, #795).
        # The minutes survive where the hours do not; read the ladder off
        # them instead.
        fit = _b_minute_ladder(pts, x0, x1, start_hint) or fit
    return fit


def _b_explained(fit, pts, tol_s=90.0):
    """How many labels does the line read to their own time of day?"""
    a, b = fit
    return sum(1 for v, c in pts
               if abs((a + b * c - v + 43200) % 86400 - 43200) <= tol_s)


def _b_minute_ladder(pts, x0, x1, start_hint=None, min_match=3):
    """[(seconds, x)] as OCR'd -> (seconds at x=0, sec/px) from the MINUTES.

    The labels sit on evenly spaced gridlines one fixed step apart, so label
    k reads m0 + k*step (mod 60) in its minutes whatever the OCR made of its
    hour. The step and m0 that explain the most minutes are taken (at least
    `min_match` labels, and more than half of those read). The hour then
    comes from the labels: the one that the most readings agree on, and
    among equals the one that puts the chart's start nearest the printed
    Start Time — on p79 only 11:40 reads whole, and it says 11.
    """
    if len(pts) < min_match:
        return None
    xs = np.array([c for _v, c in pts], float)
    gaps = np.diff(np.sort(xs))
    gaps = gaps[gaps > 5]
    if not len(gaps):
        return None
    dx = float(np.min(gaps))
    k = np.round((xs - xs.min()) / dx).astype(int)
    if np.any(np.abs((xs - xs.min()) / dx - k) > 0.2):
        return None                            # not one evenly spaced ladder
    mins = np.array([int(v // 60) % 60 for v, _c in pts])
    best = None
    for step in (1, 2, 5, 10, 15, 20, 30, 60):
        for m0 in range(0, 60):
            pred = (m0 + k * step) % 60
            hit = int(np.sum(pred == mins))
            if hit < min_match or hit * 2 <= len(pts):
                continue
            if best is None or hit > best[0] or (hit == best[0] and step < best[1]):
                best = (hit, step, m0)
    if best is None:
        return None
    hit, step, m0 = best
    b = step * 60.0 / dx
    # the hour of the first label: the most readings agree on it, and the
    # printed start breaks a tie. Only a label whose minutes are on the
    # ladder votes — p79's "7:39" is 11:30 with two digits gone, and its
    # hour is no better than its minutes
    votes = {}
    for (v, _c), kk in zip(pts, k):
        if (m0 + kk * step) % 60 != int(v // 60) % 60:
            continue
        h_first = (int(v // 3600) * 60 + int(v // 60) % 60 - kk * step) // 60 % 24
        votes[h_first] = votes.get(h_first, 0) + 1
    def start_of(h):
        a = (h * 60 + m0) * 60.0 - b * xs.min()
        return a + b * x0
    def near(h):
        if start_hint is None:
            return 0.0
        return -abs((start_of(h) - start_hint + 43200) % 86400 - 43200)
    # The printed Start Time first: the OCR loses the same leading digit on
    # label after label — 00034 p77's "20:xx" come back "2:xx" — and enough
    # of them outvote the ones that read whole, which put that stage at
    # 02:35 against a page printing 20:35. Votes only where nothing is
    # printed.
    if start_hint is not None:
        hour = max(range(24), key=near)
    elif votes:
        hour = max(votes, key=lambda h: votes[h])
    else:
        return None
    a = (hour * 60 + m0) * 60.0 - b * xs.min()
    return float(a), float(b)


def _swap_hours(seq, delta):
    """The 3<->9 misread as a whole-ladder hypothesis: +6 h on every label
    whose hour reads 3 or 13, or -6 h on every 9 or 19."""
    out = []
    for v, c in seq:
        h = (int(v) // 3600) % 24
        if (delta > 0 and h in (3, 13)) or (delta < 0 and h in (9, 19)):
            v = v + delta
        out.append((v, c))
    return out


def _b_clock_fit(pts, x0, x1, start_hint=None, as_read_first=False):
    """[(seconds, x)] as OCR'd -> (seconds at x=0, sec/px), misreads and all.

    Two things go wrong with a label ladder, and together they were killing
    whole stages on "implausible stage duration" (#625, #640 — seven pages
    across 01433, 01421 and 01350):

      * This font's 9 reads as 3. 19:00 comes back 13:00 and 09:45 as 03:45,
        on the same page as neighbours read correctly, and the MINUTES are
        always right. A label six hours off the line but on the right minute
        is a misread hour, not a different time; it is put back on the line
        and counted.
      * The midnight unwrap — a label more than an hour EARLIER than the one
        before is taken as the next day — fired on exactly those misreads,
        added 86 400 s to every label after, and the fit through the wrapped
        cluster gave 86400·k plus a stage. Six of the seven dead pages were
        that shape: 132 681, 138 573, 148 011, 191 129, 240 455, 251 614 s.

    So fit the labels unwrapped AND as read, put the misread hours back on
    whichever line they land near, and keep the fit that explains more
    labels. A genuine midnight crossing still wins — because unwrapping
    explains it and reading raw does not — and on a tie the unwrapped fit
    is kept, so a chart that never crosses midnight is read as before.

    When the misread is the MAJORITY the minute ladder cannot say which
    hour is true: 01421 p178 reads 09:25 03:30 03:35 03:40 09:45 03:50
    09:55, and a line through the 03s explains every label as well as one
    through the 09s. The page prints "Start Time 09:25" in text beside the
    chart, and that is `start_hint`: among fits that explain equally many
    labels, the one that starts nearest the printed start wins. Each
    whole-ladder swap (every 3 read as 9, every 9 read as 3) is tried as
    its own hypothesis so that case has a candidate to choose.
    """
    def unwrap(seq):
        vals = [v for v, _ in seq]
        for i in range(1, len(vals)):
            if vals[i] < vals[i - 1] - 3600:
                for j in range(i, len(vals)):
                    vals[j] += 86400
        return [(v, c) for v, (_, c) in zip(vals, seq)]

    def hint_term(a, b):
        if start_hint is None:
            return 0.0
        d = abs((a + b * x0 - start_hint + 43200) % 86400 - 43200)
        return -d

    # `pref` ranks the hypotheses for the case where everything else ties.
    # Without a printed start, "every 3 is really a 9" and "every 9 is really
    # a 3" explain the same seven labels equally well and score IDENTICALLY —
    # same inliers, same recovered count, hint_term 0.0, and a slope equal to
    # the last bit. The winner was then whichever the list happened to hold
    # first, which is not a decision, and it flipped on CI where a different
    # LAPACK rounds the slope differently: 01350 p186's third ladder came back
    # 03:21 instead of 09:21.
    #
    # The asymmetry is in the font, and is stated at the top of this
    # docstring: a 9 reads as 3, never a 3 as a 9. So recovering 3 -> 9 is the
    # documented direction and 9 -> 3 is only a hypothesis kept so the hint
    # has something to choose. Ranked below hint_term, so a page that prints
    # its start still overrules this, and below the inlier counts, so a true
    # ladder still wins on the evidence (01350's own first ladder does).
    # A caller whose font has no 3/9 confusion asks for the labels as read to
    # win the tie instead: STEP's 2024 charts (00935 p41, #810) print 03:04 ..
    # 03:32, read every one right, and were clocked at 09:02.
    best = None
    cands = []
    for pref, swapped in ((2 if as_read_first else 0, list(pts)),
                          (1, _swap_hours(pts, 6 * 3600)),
                          (-1, _swap_hours(pts, -6 * 3600))):
        cands += [(pref, unwrap(swapped)), (pref, list(swapped))]
    for pref, cand in cands:
        fit = _ransac(cand, x0, x1, tol_frac=0.02)
        if fit is None or fit[1] <= 0:
            continue
        a, b, inl = fit
        keep = list(inl)
        for k in range(len(cand)):
            if k in inl:
                continue
            v, cx = cand[k]
            pred = a + b * cx
            # minutes the label is off the line, folded into (-30, 30]:
            # on the right minute means the hour was the misread
            dm = ((v - pred) / 60.0 + 30.0) % 60.0 - 30.0
            if abs(dm) <= 1.5:
                cand[k] = (pred + dm * 60.0, cx)
                keep.append(k)
        cols = np.array([cand[k][1] for k in keep], float)
        vals = np.array([cand[k][0] for k in keep], float)
        A = np.vstack([np.ones(len(keep)), cols]).T
        (a2, b2), *_ = np.linalg.lstsq(A, vals, rcond=None)
        if b2 <= 0:
            continue
        # Labels explained BEFORE any misread is put back come first: a
        # hypothesis that needs the recovery step to tie one that does not
        # is the weaker reading. 01350 p186 reads 12:50 13:00 … 13:50 and
        # they are true; "every 13 is a 19" explains the 13s only by
        # rewriting them, and 12:50 only by dragging it to 18:50. Ranked on
        # raw inliers the true ladder wins 7 to 6 and the printed start is
        # never consulted. The hint decides only genuine ties.
        # For a caller that asked for the labels as read (STEP), a tighter
        # line wins a tie before that preference does: 00053 (2026) p131
        # reads 03:30 as "03:20", the as-read candidate's RANSAC kept it, and
        # the chart ran 360 minutes where the clean six labels say 340. In
        # 30 s steps, so a whole-ladder 3/9 swap (00935 p41), which fits
        # exactly as tightly, still falls to the preference.
        tight = 0.0
        if as_read_first:
            res = vals - (a2 + b2 * cols)
            tight = -round(float(np.sqrt(np.mean(res * res))) / 30.0)
        score = (len(inl), len(keep), hint_term(a2, b2), tight, pref, -b2 * (x1 - x0))
        if best is None or score > best[0]:
            best = (score, (float(a2), float(b2)))
    return None if best is None else best[1]


B_AXIS_RANGE = {"press": (10.0, 250.0), "rate": (1.5, 60.0),
                "conc": (50.0, 5000.0)}

# Concentration per unit of the rate axis. Layout A hard-codes the same 100 in
# its SERIES table ("concentration traces are read at 100x and the rate
# straight off"); layout B prints only the zero on its conc axis for the same
# reason — the two axes are one.
CONC_PER_RATE = 100.0
# How far the traced maximum may sit from the one the page prints before the
# derivation is refused. 0.6% is the worst of three measured pages, so 8%
# leaves room for a curve clipped at the frame or a peak one pixel wide
# without ever letting a wrong scale through.
CONC_CHECK_TOL = 0.08


# How far either side of a reported gridline to look for its ink.
#
# ONE. Every offset measured is one pixel, and the erase is already r-1..r+1
# around whatever row matches, so a band of 1 reaches three rows either side
# of the reported line. Two looked harmless and was not: on page 226 of 01350
# it took 45% of wh_rate's samples with it, because that stage pumps a flat
# ~14 m3/min whose curve lies within the widened band. The rule being removed
# is one pixel out of place; reaching further only finds curves.
# How far either side of a reported gridline to look for its ink.
#
# b_box reports where the gridline is; the ink is not always on that row. On
# 00981 the same rule is reported at 60, 61, 62 and 63 across four pages while
# the ink sits at 61 every time, so p120 is off by two and a narrower search
# exported its gridline as 698.3 kg/m3 against a printed 352.5 (#634).
#
# Reaching further is only safe because _is_rule_row got strict: at the old
# definition a search of 2 cost Mainline Pressure five points of samples across
# 142 pages, since its dotted trace answered to "dozens of short runs" as
# readily as a rule did.
_RULE_SEARCH = 3

# What fraction of a dotted line's dashes must fall on its own regular beat.
#
# Measured over 40 candidate rows on 00981 pp120/149/153: every real gridline
# scores 0.85 to 1.00, every dotted CURVE scores 0.09 to 0.29. Three times the
# margin either side of 0.6, and the test never asks what the period IS, only
# that there is one — so a 2-on-2-off rule elsewhere still passes.
_RULE_REGULARITY = 0.6


def _is_rule_row(mask, r, x0, x1):
    """Does this row of the mask hold a dotted RULE rather than a curve?

    Two questions, and the second one matters more than it looks.

    A dotted rule is dozens of one-pixel dashes spread across the plot; a
    curve crossing or lying along the row is a handful of long runs. On
    00583 p33 the rule rows carry ~360 runs of median length 1 and the curve
    row carries 8 of median 22, so on THAT page the two are not close.

    They are close on others, and the run test alone cannot separate them:
    this template draws Mainline Pressure dotted too. On 00981 p120 seven
    consecutive rows of the mainline trace each pass the run test — 60 to 230
    short runs apiece — and blanking them cost the channel samples across the
    corpus. The rule is not merely dashed, it is REGULAR: its dashes repeat on
    a fixed beat all the way across, and a dotted curve's do not, because the
    curve is only near the row where it happens to be near it.

    So measure the beat. Of 40 candidate rows on pp120/149/153, every gridline
    puts 0.85 to 1.00 of its dashes on the modal interval and every dotted
    curve manages 0.09 to 0.29.
    """
    v = np.asarray(mask[r, x0 + 5:x1 - 5], bool)
    idx = np.flatnonzero(v)
    if len(idx) < 20:
        return False
    cuts = np.flatnonzero(np.diff(idx) > 1) + 1
    groups = np.split(idx, cuts)
    if len(groups) < 20 or float(np.median([len(g) for g in groups])) > 3.0:
        return False
    step = np.diff(np.array([g[0] for g in groups]))
    if not len(step):
        return False
    _v, counts = np.unique(step, return_counts=True)
    return counts.max() / len(step) >= _RULE_REGULARITY


def _strip_rules(masks, rows, x0, y0, x1, y1):
    """Blank the dotted gridlines out of the series masks they collide with.

    The rules are drawn in (92,97,5) — the SAME colour as the WH Prop Conc
    trace — so that series' mask arrives with eight full-width rules in it and
    the trace reads 499 kg/m3 (a gridline) instead of 162. A curve loses 3px
    where it crosses a rule, which curve_positions bridges.

    Three things have been wrong here, and all three were the same mistake:
    asking one sample to describe a row that holds two different things.

    First the rule colour was read from the middle row alone and applied to
    every row — but this template tints each axis's rules to match that axis's
    curve, so the top rule is Prop Conc olive while the rest are Slurry Rate
    blue, and one sample cannot describe both.

    Then every row in `rows` was blanked across the FULL WIDTH whether it held
    a rule or not. On 00583 p33 rows 132 and 136 are adjacent and only 132 is
    a rule: 136 is the rate curve. Blanking it took the curve out for its whole
    horizontal extent, and WH Slurry Rate went from 96.6% of columns carrying
    ink to 59.9%. That is the "interpolation" everyone was looking at — the
    interpolator was fine, what it was handed was not.

    Last, the row's DOMINANT dark colour decided which series a rule belonged
    to. A row holding a rule of one colour and a curve of another has no
    dominant colour worth the name: on 00981 p153 row 61 carries the olive
    conc rule as 117 one-pixel dashes and a blue curve besides, the blue wins
    the count, the distance to the olive is 236 against a radius of 42, and
    nothing is stripped. It reached the export as 698.3 kg/m3 against a report
    printing 456.2 (Carmine, #634). The gate never added anything either —
    _is_rule_row is asked per series against that series' OWN mask, so it
    already knows whose rule it is. So ask every series, and let the mask
    answer.

    A rule and a curve do not look alike along a row. Measured on 00583 p33: a
    rule is ~360 runs of ONE pixel, a 1-on-1-off dotted line; the curve at row
    136 is 8 runs with a median of 22 and a longest of 46.

    Each gridline is looked for in a small BAND, not on the exact row, because
    b_box reports where the gridline is and the ink is not always on that row.
    On 00981 the same rule is reported at 60, 61, 62 and 63 across four pages
    while the ink sits at 61 every time.
    """
    found = {}
    for r0 in rows:
        for r in range(max(y0, r0 - _RULE_SEARCH), min(y1, r0 + _RULE_SEARCH) + 1):
            for key, _col, _l, _u, _a in B_SERIES:
                m = masks.get(key)
                if m is None or not _is_rule_row(m, r, x0, x1):
                    continue          # no rule of this colour on this row
                found.setdefault(key, set()).add(r)
                # Take the dashes and leave the curve. Blanking the row whole
                # took every HOLD that sat on a gridline with it: a proppant
                # schedule steps 100, 200, 300 kg/m3 and holds each for
                # minutes, exactly on the rules drawn at 100, 200, 300 in the
                # curve's own colour. On 01350 p187, 214 of WH Prop Conc's
                # 637 inked columns lost everything here and 2 at the
                # tracer; 364 of that file's 384 mid-chart gaps began and
                # ended on one level (#638, #635, #641). A dash is 1 px
                # (361 runs, median 1, longest 1, on 00583 and 01350); a
                # curve along the row is one run of tens.
                for rr in range(max(0, r - 1), min(m.shape[0], r + 2)):
                    _drop_short_runs(m[rr], _RULE_DASH_MAX)
    return found


# Monitor Pressure is drawn in (189,153,153), a greyed pink, and that is the
# colour two other pens make where they cross. Where the red Mainline falls
# through the blue WH Slurry Rate at shutdown, or crosses it on the way up,
# the anti-aliased overlap comes out (162,123,152), (182,117,140),
# (186,127,149) — inside Monitor's B_RADIUS, and in a column of its own. On
# 01569 p84 that left four single pixels where the two pens cross on the
# way up, against a Monitor trace lying flat on the floor, and a 25-row
# stroke at the shutdown. Each became a Monitor reading; the four single
# pixels then seeded the deduction, which walked Monitor up along the WH
# Slurry Rate it took for a cover and exported a plateau on a chart whose
# Monitor never leaves zero (Carmine, #742 "a very minor spike issue with
# TRICAN-1"; #725, and the same spike at the shutdown on 01350, 01433,
# 01841, 01034, 00625, 01216, 00296, 01697). 01433 p159's walked on along
# WH Slurry Rate for minutes.
#
# A blend has no CORE. These are renders: wherever Monitor is drawn, on a
# flat stretch or a steep one, some pixel of the stroke lands on its exact
# palette colour, and the blends of two other pens do not — the nearest any
# of them comes is 14.2, one pixel such as (190,144,164) in the shutdown
# strokes on 01569 p84, 01697 p82 and 01841 p122, while every component of
# the real Monitor traces on 00430 p118, 00625 p120 and 00470 p123 holds a
# pixel within 10 of it (all but 2, 92 and 16 of their 2,865, 1,989 and
# 2,505 pixels are kept, and what goes is blends on their own falls). So a
# Monitor component — 8-connected ink — with no pixel within B_CORE_TOL of
# the palette colour is not Monitor's.
#
# ...except on the floor. Where Monitor rests at zero under a concentration
# pen, the pen covers its core and what is left is the pale fringe a row
# above it: 01835 p120 opens with 17 columns of (227,211,211) on the row over
# DH Prop Conc's (199,204,51), 15.5 from the palette. That is Monitor at
# zero, hidden, and a reading of zero is what it should give; a component
# lying wholly in the floor band is kept. Every blend this is for floats.
#
# Monitor only: the other four pens are saturated, and the blend of two of
# them does not land on a third.
B_CORE_KEYS = ("monitor",)
B_CORE_TOL = 10.0


def _drop_coreless(masks, img, x0, y0, x1, y1, keys=B_CORE_KEYS,
                   tol=B_CORE_TOL):
    """Clear, inside the plot, every 8-connected piece of a series' mask
    that holds no pixel of the series' own palette colour (in place).
    -> {key: pixels cleared}."""
    colour = {k: np.array(c, float) for k, c, _l, _u, _a in B_SERIES}
    out = {}
    for key in keys:
        m = masks.get(key)
        if m is None:
            continue
        sub = m[y0:y1, x0 + 1:x1]
        if not sub.any():
            continue
        crop = np.asarray(img[y0:y1, x0 + 1:x1], float)
        core = ((crop - colour[key]) ** 2).sum(axis=2) <= tol * tol
        comps, runs = ar._components(sub)
        floor = sub.shape[0] - 1 - max(3.0, ct.FLOOR_FRAC * sub.shape[0])
        cleared = 0
        for comp in comps:
            if comp["y0"] >= floor:
                continue                    # at rest on the floor: see above
            if any(core[r0:r1 + 1, c].any()
                   for c, r0, r1 in (runs[i] for i in comp["runs"])):
                continue
            for c, r0, r1 in (runs[i] for i in comp["runs"]):
                sub[r0:r1 + 1, c] = False
            cleared += comp["n"]
        out[key] = cleared
    return out


def _drop_lone_dots(py, sub, jump=4.0, width=2, dot=2, near=6):
    """Blank a one- or two-column excursion made of nothing but stray dots.
    -> columns blanked.

    Where a conc curve is hidden under the other one, the only ink its mask
    has left in that column can be a dot or two of a gridline close to its
    colour, and the tracer takes it. On 00036 p82 WH Prop Conc holds 500
    under DH Prop Conc and jumps to ~600 for one column nine times (#794):
    one pixel on the 600 rule, or a pixel a few rows off it, or four lone
    pixels on four rules. A real spike is a STROKE — a tall run in its column
    from the curve up to the peak — and a curve that holds along a rule is a
    long run of columns there; neither is touched. Blanked, the column is
    filled from the covering curve like any other hidden one.
    """
    n = len(py)
    if not n:
        return 0
    # the tallest vertical run of ink in each column
    tallest = np.zeros(n, int)
    for c in range(n):
        ys = np.flatnonzero(sub[:, c])
        if len(ys):
            cuts = np.flatnonzero(np.diff(ys) > 1)
            tallest[c] = int(np.max(np.diff(np.r_[-1, cuts, len(ys) - 1])))
    cand = np.isfinite(py) & (tallest <= dot)
    c, dropped = 0, 0
    while c < n:
        if not cand[c]:
            c += 1
            continue
        e = c + 1               # one blip: candidate columns at one height
        while e < n and cand[e] and abs(py[e] - py[c]) <= 2:
            e += 1
        if e - c <= width:
            # the nearest reading either side: the column beside a blip is
            # often blank, the curve being hidden there too (00036 p82 col 456)
            lft = [py[k] for k in range(c - 1, max(-1, c - 1 - near), -1) if np.isfinite(py[k])]
            rgt = [py[k] for k in range(e, min(n, e + near)) if np.isfinite(py[k])]
            sides = ([lft[0]] if lft else []) + ([rgt[0]] if rgt else [])
            mid = np.nanmean(py[c:e])
            if (sides and all(abs(mid - v) > jump for v in sides)
                    and (len(sides) < 2 or abs(sides[0] - sides[1]) <= jump)):
                py[c:e] = np.nan
                dropped += e - c
        c = e
    return dropped


# A run on a rule row no longer than this is a dash (or the anti-aliased
# halo of one on the rows either side); longer is the curve lying along it.
# A curve CROSSING the rule leaves a run of 2-4 px on the row and loses it,
# which is the 3-px gap curve_positions has always bridged.
_RULE_DASH_MAX = 4


def _drop_short_runs(row, max_len):
    idx = np.flatnonzero(row)
    if not len(idx):
        return
    cuts = np.flatnonzero(np.diff(idx) > 1) + 1
    for g in np.split(idx, cuts):
        if len(g) <= max_len:
            row[g] = False


def extract_image_b(img, sample_sec=1.0, start_hint=None):
    img = np.asarray(img).astype(int)
    x0, y0, x1, y1, rows = b_box(img)
    tcal = b_time_axis(img, x0, x1, y1, start_hint)
    if tcal is None:
        raise ValueError("trican-B: time axis unreadable")
    ta, tb = tcal
    t_start = ta + tb * x0
    n = int((ta + tb * x1) - t_start)
    if not (60 < n < 400000):
        raise ValueError(f"trican-B: implausible duration {n}s")

    pts = b_tick_points(img, x0, x1, y0, y1)
    fits = {}
    for axis, rng in B_AXIS_RANGE.items():
        f = _axis_fit(pts.get(axis, []), rows, y0, y1)
        fits[axis] = _plausible(_snap_zero(f, y0, y1), y0, y1, rng)

    # The concentration axis usually prints ONE label, and it is "0".
    #
    # Rendering 00583 p33's right margin and reading it: the Wellhead Rate
    # axis prints ten ticks, 0 through 9, and the Concentration (kg/m³) axis
    # prints a single 0. A fit needs three, so there was never an axis to
    # find and both conc channels were dropped on every page of the file —
    # which is #564, and which read as a tracing failure when it is not one.
    #
    # It is not missing, it is SHARED. Layout A says so already, in its own
    # SERIES table: its two conc traces are read against the "rate" axis with
    # a factor of 100. Same vendor, same chart family — rate 0..10 is conc
    # 0..1000, which is why the concentration axis bothers to print only its
    # zero.
    #
    # Derived, never assumed: the caller checks the result against the
    # "Conc Average .. Maximum .." line the page prints for itself, and drops
    # the channels if the two disagree. Against that answer key on three
    # pages this lands within 0.6% — 480.4 against a printed 483.1, 539.1
    # against 537.0, 553.8 against 552.2.
    # Whether this page prints its own concentration axis. The gridline and
    # stray-dot clean-up for the conc masks below is measured on pages that
    # do — the 2026 sheets, and the 2024-25 ones (01433, 00397, 00470) that
    # print 0..480 or 0..1000, where it changed no printed maximum for the
    # worse and turned 01433 p194's DH spike from a false double peak into
    # the single one the page draws. Pages that print only the zero and
    # share the rate axis (00583) are left exactly as they were.
    conc_printed = fits.get("conc") is not None
    if fits.get("conc") is None and fits.get("rate") is not None:
        ra, rb, rn = fits["rate"]
        fits["conc"] = (ra * CONC_PER_RATE, rb * CONC_PER_RATE, rn)
        info_conc_derived = True
    else:
        info_conc_derived = False

    masks = b_masks(img)
    _strip_rules(masks, rows, x0, y0, x1, y1)
    _drop_coreless(masks, img, x0, y0, x1, y1, keys=B_CORE_KEYS)
    # The conc curves are solid lines, so on the gridline rows b_box reports
    # a dash in their masks is a dash, whether or not enough of the rule
    # matched their colour for _is_rule_row to call it theirs. The 2026
    # sheets draw their rules a shade off WH Prop Conc's olive: 26 of the 600
    # rule's dots land in its mask on 00036 p89, too few to be a rule, and
    # once the curve has dropped they are the only ink left, so the trace ran
    # along them at 598.5 kg/m3 (#794). Short runs only — a curve holding on
    # a rule is one long run, and one crossing it loses what the tracer
    # already bridges.
    for key, _c, _l, _u, axis in B_SERIES:
        m = masks.get(key)
        if m is None or axis != "conc" or not conc_printed:
            continue
        for r0 in rows:
            for rr in range(max(y0, r0 - 1), min(y1, r0 + 1) + 1):
                _drop_short_runs(m[rr, x0 + 1:x1], _RULE_DASH_MAX)

    samples = np.arange(int(n / sample_sec)) * sample_sec
    channels, notes = [], []
    # Trace every series that has ink, before any axis or coverage test. A
    # curve that is mostly hidden has low coverage BECAUSE it is hidden, and
    # dropping it here is half of why layout B never recovered one; it also
    # has to survive to serve as another curve's cover. Layout A has always
    # built its traced dict this way. The cal and coverage tests move below
    # the deduction, where they can see what it recovered.
    traced = {}
    for key, _c, label, unit, axis in B_SERIES:
        mask = masks.get(key)
        if mask is None or not mask.any():
            continue
        sub = mask[y0:y1, x0 + 1:x1]
        if not sub.any():
            continue
        py = ar.curve_positions(sub, envelope="turns")
        _rejoin_notches(sub, py)
        _edge_tail(sub, py)
        if axis == "conc" and conc_printed:
            _drop_lone_dots(py, sub)
        traced[key] = {"label": label, "unit": unit, "axis": axis,
                       "cal": fits.get(axis), "sub": sub,
                       "cov": float(sub.any(axis=0).mean()),
                       "py": py, "filled": 0}
    # The other half: this path recovered exactly one pair of the nine, WH
    # Prop Conc from under DH Prop Conc, hard-coded in that direction. Monitor
    # Pressure and WH Slurry Rate were never recovered at all, and the conc
    # direction was never read off the page — a report that lays the wellhead
    # trace down last hides the DOWNHOLE curve instead, which is what
    # _conc_under is for. Same walk as layout A now, over B_UNDER_PAIRS, so a
    # chain is filled through a cover that has itself been filled.
    #
    # The tuples below share their `py` arrays with `traced`, which is how
    # fill_under's in-place work lands back on it.
    deduced_cols = _deduce_under(
        {k: (v["sub"], v["py"]) for k, v in traced.items()}, notes,
        pairs=B_UNDER_PAIRS,
        labels={k: l for k, _c, l, _u, _a in B_SERIES})
    for key, cols in deduced_cols.items():
        traced[key]["filled"] = len(cols)
    for key, tr in traced.items():
        label, unit, axis, cal, sub, cov = (tr["label"], tr["unit"], tr["axis"],
                                            tr["cal"], tr["sub"], tr["cov"])
        # A curve that is nearly all cover is a reading now, so the coverage
        # floor lets through whatever the deduction filled.
        if cov < 0.05 and not tr["filled"]:
            continue
        if cal is None:
            notes.append(f"{label}: {axis} axis unreadable")
            continue
        a, bb, ntick = cal
        py = tr["py"] + y0
        vals = a + bb * py
        t_cols = (ta + tb * (np.arange(sub.shape[1]) + x0 + 1)) - t_start
        if np.isfinite(vals).sum() < 30:
            continue
        chan = {"key": key, "label": label, "unit": unit, "color": "",
                "values": ct.resample(samples, t_cols, vals),
                "ticks": ntick, "coverage": cov,
                "axis_frame": (float(a + bb * y0), float(a + bb * y1)),
                "filled_cols": tr["filled"]}
        # Which samples were deduced from under a covering curve rather than
        # traced from this curve's own ink, on the same grid as `values` and
        # resampled with them so the two cannot drift apart. Layout A ships
        # the same flag and the Lab draws these stretches as deduced rather
        # than letting them pass for ink.
        cols = deduced_cols.get(key)
        if cols:
            flag = np.zeros(sub.shape[1], dtype=float)
            flag[np.fromiter(sorted(cols), dtype=int)] = 1.0
            chan["deduced"] = np.nan_to_num(
                ct.resample(samples, t_cols, flag)) >= 0.5
        channels.append(chan)
        # A sparse channel is not necessarily a broken one, and on this
        # template it usually is not. Say where the absence is, because "WH
        # Prop Conc is 31% empty" reads as a fault and "it is not drawn until
        # a third of the way in" reads as the chart.
        #
        # Measured over all 23 chart pages of 00583: WH Prop Conc has 109
        # blank runs totalling 8,148 columns, and 6,882 of those columns —
        # 84% — are before its first reading or after its last. That is the
        # pad and the flush, where the wellhead concentration has not started
        # or has finished, and ct.resample is right to hand back nothing
        # rather than extend the curve into them.
        if cov < 0.9:
            lit = np.flatnonzero(sub.any(axis=0))
            drawn = (lit[0] / sub.shape[1], (lit[-1] + 1) / sub.shape[1])
            inner = sub[:, lit[0]:lit[-1] + 1].any(axis=0)
            holes = int(np.count_nonzero(np.diff(np.concatenate(
                ([True], inner, [True]))) == -1))
            notes.append(
                f"{label}: drawn from {drawn[0]*100:.0f}% to {drawn[1]*100:.0f}% "
                f"of the chart's width, with {holes} gap(s) inside that span. "
                f"Outside it the chart draws no curve, so nothing is exported "
                f"there rather than the trace being extended")
    if not channels:
        raise ValueError("trican-B: no channel calibrated; "
                         + "; ".join(notes[:3]))
    info = {"plot": (x0, y0, x1, y1), "t0_seconds": float(t_start),
            "duration_s": int(n), "notes": notes,
            "conc_derived": info_conc_derived,
            "axes": {k: None if v is None else (v[0] + v[1] * y1,
                                                v[0] + v[1] * y0)
                     for k, v in fits.items()}}
    return samples, channels, info


B_STAGE = re.compile(r"Stage\s*#\s*(\d+)")


def _b_images(page):
    return [im for im in page.get_images(full=True)
            if 850 <= im[2] <= 1400 and 440 <= im[3] <= 620]


def detect_b(page):
    t = page.get_text()
    if not B_STAGE.search(t) or "trican" not in t.lower():
        return False
    if MAIN_TITLE in t.upper():             # layout A, read by detect()
        return False
    return bool(_b_images(page))


# The stage's clock, which layout B prints as ordinary text beside the chart:
#
#     Interval Date   02/26/25(m/d/y)
#     Start Time      05:01(hh:mm)
#
# The order marker is REQUIRED, not decoration. The report states its own
# convention and a filing that ever printed d/m/y would be read a month wrong
# in silence; refusing an unmarked date costs a clock, believing the wrong one
# costs the stage. Measured over 487 chart pages in 14 filings: every one
# carries both fields, every date says (m/d/y), every time says (hh:mm).
_B_DATE = re.compile(r"Interval Date\s*(\d{1,2})/(\d{1,2})/(\d{2})\s*\(m/d/y\)")
_B_START = re.compile(r"Start Time\s*(\d{1,2}):(\d{2})\s*\(hh:mm\)")
_B_ELAPSED = re.compile(r"Elapsed Time\s*(\d{1,2}):(\d{2}):(\d{2})\s*\(h:mm:ss\)")
_B_PUMPING = re.compile(r"Pumping Time\s*(\d{1,2}):(\d{2}):(\d{2})\s*\(h:mm:ss\)")


def page_meta_b(page):
    """Stage id, the stage's clock, and the report's own printed maxima —
    all of it printed as text on the page beside the chart."""
    text = page.get_text()
    meta = {"stage": None, "uwi": "", "depth_m": None, "continuous": False,
            "date": "", "start_time": "", "printed": {}}
    m = _B_DATE.search(text)
    if m:
        mo, dy, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            meta["date"] = f"20{yr:02d}-{mo:02d}-{dy:02d}"
    m = _B_START.search(text)
    if m:
        hh, mi = int(m.group(1)), int(m.group(2))
        if hh < 24 and mi < 60:
            meta["start_time"] = f"{hh:02d}:{mi:02d}:00"
    m = _B_ELAPSED.search(text)
    if m:
        meta["elapsed_s"] = (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                             + int(m.group(3)))
    m = _B_PUMPING.search(text)
    if m:
        meta["pumping_s"] = (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                             + int(m.group(3)))
    m = B_STAGE.search(text)
    if m:
        meta["stage"] = int(m.group(1))
    m = re.search(r"Depth\s+([\d.]+)\s*m", text)
    if m:
        meta["depth_m"] = float(m.group(1))
    m = re.search(r"(\d{3}/[a-zA-Z0-9-]+/[0-9A-Za-z-]+/\d{2})", text)
    if m:
        meta["uwi"] = m.group(1)
    else:
        m = re.search(r"(\d{3}/\d{2}-\d{2}-\d{3}-\d{2}W\d(?:/\d{2})?)", text)
        if m:
            meta["uwi"] = m.group(1)
    for key, pat in (
            ("press_max", r"Pressure\s+Average\s+[\d.]+MPa\s+Maximum\s+([\d.]+)MPa"),
            ("press_avg", r"Pressure\s+Average\s+([\d.]+)MPa"),
            ("rate_max", r"Rate\s+Average\s+[\d.]+m³/min\s+Maximum\s+([\d.]+)m³/min"),
            ("rate_avg", r"Rate\s+Average\s+([\d.]+)m³/min"),
            ("conc_max", r"Conc\s+Average\s+[\d.]+kg/m³\s+Maximum\s+([\d.]+)kg/m³"),
            ("conc_avg", r"Conc\s+Average\s+([\d.]+)kg/m³")):
        mm = re.search(pat, text)
        if mm:
            meta["printed"][key] = float(mm.group(1))
    return meta


def _b_main_image(page):
    """The pressures/rate/conc render: the taller of the two on the page.

    The chemical chart is 900x300 against the main chart's 900x500 and is
    always second, but height is what actually separates them.
    """
    imgs = _b_images(page)
    if not imgs:
        raise ValueError("trican-B: no chart image")
    return max(imgs, key=lambda im: im[3])


def _crop_to_printed_window(meta, samples, channels, info, slack_s=60.0):
    """The chart window is often wider than the stage, and the page says by
    how much.

    01433 p155 plots the job's first 13.5 hours around a one-hour stage 1
    (printed: Start Time 11:05, Elapsed Time 1:00:02), and the 8.3-hour cap
    threw the stage away. p213's two-hour window holds a 34-minute stage 60;
    exported whole, the stage "ran" until 08:23 and stage 61 at 08:04 was
    flagged as starting before it finished (#640). Same file, same cause.

    Trimmed to [Start Time, Start Time + Elapsed] plus a minute of slack at
    the end, so sample 0 IS the printed start. Only when that window sits
    inside the chart's own clock axis: 01350 p186 prints Start Time 02:41
    under a chart whose axis runs 12:50-13:58, and which of the two is
    wrong is not knowable here — that page is left whole and noted.
    """
    el, st = meta.get("elapsed_s"), meta.get("start_time") or ""
    if not el or not st:
        return samples, channels, info, meta
    t0, n = float(info["t0_seconds"]), float(info["duration_s"])
    if n <= el + 2 * slack_s + 120:
        return samples, channels, info, meta         # the window is the stage
    printed = int(st[:2]) * 3600 + int(st[3:5]) * 60
    s = None
    for shift in (0, 86400, -86400):                # the axis clock may be unwrapped
        cand = printed + shift - t0
        if -slack_s <= cand <= n - 60:
            s = cand
            break
    notes = list(info.get("notes") or [])
    if s is None:
        notes.append("the page prints a Start Time outside the chart's own "
                     "clock axis; the window is kept whole and the printed "
                     "time stays on the export")
        return samples, channels, dict(info, notes=notes), meta
    a, b = max(0.0, s), min(n, s + el + slack_s)
    if b - a < 60:
        return samples, channels, info, meta
    # The window has to be able to hold the pumping the page prints for the
    # stage. 00396 p125 (#800) prints Start Time 21:10 and Pumping Time
    # 3:56:52 under a chart that pumps 12:10-13:05 and 19:20-21:43: from
    # 21:10 the chart has 31 minutes left, and the trim exported those and
    # nothing else. A start that leaves less room than the stage pumped is
    # not this chart's, and the window is kept whole.
    pump = float(meta.get("pumping_s") or 0.0)
    if pump and b - a < 0.9 * pump:
        notes.append(f"the page prints a Start Time {st[:5]} that leaves "
                     f"{(b - a) / 60:.0f} min of chart for a stage that pumped "
                     f"{pump / 60:.0f} min; the window is kept whole and the "
                     f"printed time stays on the export")
        return samples, channels, dict(info, notes=notes), meta
    sel = (samples >= a) & (samples < b)
    out = samples[sel] - samples[sel][0]
    # Cut every per-sample array, not just `values`: `deduced` is one flag per
    # sample, and a crop that moved one and not the other would mark the wrong
    # stretches as deduced. This window is layout B's alone, which is why it
    # never had to carry the flag before.
    chans = [dict(c, **{k: np.asarray(c[k])[sel]
                        for k in ("values", "deduced") if k in c})
             for c in channels]
    x0, y0, x1, y1 = info["plot"]
    pps = (x1 - x0) / n
    notes.append("chart window wider than the stage; trimmed to the Start "
                 "Time and Elapsed Time the page prints")
    info = dict(info, t0_seconds=t0 + a, duration_s=int(round(b - a)),
                plot=(x0 + a * pps, y0, x0 + b * pps, y1),
                window_s=int(round(n)), notes=notes)
    if s < 0:
        # the window opens after the printed start: sample 0 is the window's
        # edge, so the export's clock has to say so too
        w = int(round(t0)) % 86400
        meta = dict(meta, start_time=f"{w // 3600:02d}:{w % 3600 // 60:02d}:{w % 60:02d}")
    return out, chans, info, meta


CLOCK_B_HEAD_S = 600.0     # a window may open this long BEFORE the printed start and be the stage's


def _clock_from_axis(meta, info):
    """The chart's own clock axis names sample 0; the printed Start Time
    names the STAGE. Where they differ and the page's own numbers allow it,
    the export takes the axis. -> (meta, info)

    00910 p90 (#648): Start Time 12:16, Elapsed Time 1:14:27, Pumping Time
    0:33:20 — and a clock axis running 12:57:39 to 13:32. The plot is the
    last 34 minutes of a 74-minute stage; the first 41 were not pumped and
    are not plotted. Stamped 12:16, the window sat 41 minutes early on the
    well and the pump-up of stage 22 that the page shows at 13:31 landed at
    12:50, forty minutes before stage 22 — the "wrap around". The same rule
    layout A settled on: the axis is the chart's clock, the sheet is the
    stage's, and the stage says both.

    Allowed only inside the envelope the sheet itself prints — a window
    opening up to ten minutes before the Start Time, or any time up to
    Start + Elapsed — so 01350 p186 (Start Time 02:41 under an axis reading
    12:50) is still left as printed and noted.
    """
    st = meta.get("start_time") or ""
    t0 = info.get("t0_seconds")
    if not st or t0 is None:
        return meta, info
    printed = int(st[:2]) * 3600 + int(st[3:5]) * 60
    el = float(meta.get("elapsed_s") or 0.0)
    d = (float(t0) - printed + 43200.0) % 86400.0 - 43200.0
    if abs(d) <= 60.0:
        return meta, info                        # the same minute: as printed
    w = int(round(float(t0))) % 86400
    axis = f"{w // 3600:02d}:{w % 3600 // 60:02d}:{w % 60:02d}"
    notes = list(info.get("notes") or [])
    if -CLOCK_B_HEAD_S <= d <= (el + 60.0 if el else CLOCK_B_HEAD_S):
        mins = abs(d) / 60.0
        if d > 0 and el:
            why = (f"the stage's first {mins:.0f} min of its {el / 60:.0f} "
                   f"elapsed are not plotted")
        else:
            why = "the window opens ahead of the stage"
        notes.append(f"clock: the plot window opens at {axis}, {mins:.0f} min "
                     f"{'after' if d > 0 else 'before'} the Start Time {st[:5]} "
                     f"the page prints — {why}; sample 0 is on the chart's own "
                     f"clock axis")
        return (dict(meta, start_time=axis, clock_chart=True,
                     printed_start=st[:5]),
                dict(info, notes=notes))
    if not any("outside the chart's own" in n for n in notes):
        notes.append(f"the page prints a Start Time {st[:5]} that its own clock "
                     f"axis ({axis}) cannot hold; the printed time stays on "
                     f"the export")
    return meta, dict(info, notes=notes)


def extract_page_b(page, sample_sec=1.0):
    """-> (meta, samples, channels, info)"""
    im = _b_main_image(page)
    img = _pixmap(page.parent, im)
    meta = page_meta_b(page)
    st = meta.get("start_time") or ""
    hint = int(st[:2]) * 3600 + int(st[3:5]) * 60 if st else None
    samples, channels, info = extract_image_b(img, sample_sec, start_hint=hint)
    samples, channels, info, meta = _crop_to_printed_window(
        meta, samples, channels, info)
    meta, info = _clock_from_axis(meta, info)
    # Layout B has no whole-job page — detect_b requires a "Stage # N"
    # caption — so every page here is a single stage, on a wall clock. A
    # stage that screens out and restarts runs long: 00396's stages 7, 12
    # and 13 (#800) chart 9.6, 10.4 and 13.9 hours, each one stage start to
    # finish, and STAGE_MAX_S (8.3 h) threw all three away. What the cap is
    # for here is a misread axis, and one of those reads in days (#794's
    # 409,655 s), so a layout-B chart may run up to B_STAGE_MAX_S.
    if info["duration_s"] > B_STAGE_MAX_S:
        raise ValueError("trican-B: implausible stage duration "
                         f"{info['duration_s']}s")
    _attach_geom(page, im, img, info)
    if info.get("conc_derived"):
        channels = _check_derived_conc(channels, meta, info)
    return meta, samples, channels, info


def _check_derived_conc(channels, meta, info):
    """Believe the borrowed conc axis only if the page's own numbers agree.

    The scale came from the rate axis rather than from ticks of its own, so it
    is a derivation and has to answer to something. The page prints its own
    "Conc Average .. Maximum .. kg/m³" for the stage, and that is the check:
    the traced maximum has to land on the printed one.

    Refused rather than shipped when it does not. A concentration on a
    borrowed scale that disagrees with the sheet is a plausible wrong number,
    and those are the ones that reach a CSV and get believed.
    """
    printed = (meta.get("printed") or {}).get("conc_max")
    conc = [c for c in channels if c.get("key") in ("wh_conc", "dh_conc")]
    if not conc:
        return channels
    if not printed:
        info["notes"].append(
            "Prop Conc: axis read from the rate axis, and this page prints no "
            "Conc Maximum to check it against")
        return [c for c in channels if c not in conc]
    best, hit = None, False
    for c in conc:
        v = np.asarray(c["values"], float)
        v = v[np.isfinite(v)]
        if not v.size:
            continue
        peak = float(v.max())
        if best is None or abs(peak - printed) < abs(best - printed):
            best = peak
        if abs(peak - printed) <= CONC_CHECK_TOL * max(1.0, printed):
            hit = True
    if hit:
        info["notes"].append(
            f"Prop Conc: no ticks on the concentration axis, so it is read "
            f"from the rate axis x{CONC_PER_RATE:g} — the same scale layout A "
            f"uses. Checked against this page's printed Conc Maximum "
            f"{printed:g} kg/m3 (traced {best:.1f}).")
        return channels
    info["notes"].append(
        f"Prop Conc: axis read from the rate axis x{CONC_PER_RATE:g} did not "
        f"agree with the page's printed Conc Maximum {printed:g} kg/m3 "
        f"(traced {best if best is None else round(best, 1)}) — dropped rather "
        f"than exported on a scale that does not hold")
    return [c for c in channels if c not in conc]
