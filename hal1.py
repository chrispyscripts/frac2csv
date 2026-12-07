"""Halliburton treatment-plot template (Hal-1 in Carmine's codes).

Each "TREATMENT PLOT : Treatment Interval N" page carries one raster
chart image (matplotlib-style render). Fixed layout: rate ticks left of
the frame (green Slurry Rate), concentration ticks just inside the left
frame (chocolate Slurry Prop Conc + purple Bottom-Hole Prop Conc),
pressure ticks right of the frame (crimson Treating Pressure). Time axis
is "DD HH:MM" labels. Crimson and chocolate share auto_raster's red
family, so they are split on the g-vs-b channel inside hal1; crimson
also reaches into the magenta family the purple pen uses, so that one
is cut against red (see _bh_conc).

Because the concentration axis lives INSIDE the plot, its decoration — tick
stubs and the rotated "Conc. [kg/m3]" title, both drawn in the series' own
chocolate — is ink inside the plot rect, and reading it as a curve is the
one mistake this template invites. See _furniture_cols.
"""
import re

import fitz
import numpy as np

import auto_raster as ar
import curve_trace as ct
import ocr_labels
from step1 import _frame_bbox, _page_geom, impossible_axis

# Below this many characters a page is treated as having no text of its own.
_OCR_TEXT_MIN = 40


def _page_text(page):
    """The page's text, OCR'd when it has none of its own.

    A whole class of Halliburton filings prints every character as vector
    outlines — 126 of them on the two drives, 37,000 pages — so get_text()
    returns nothing and this template could not find a single chart on any of
    them. The chart itself was never the problem: the curve is a raster image
    and extract_image already OCRs its own axes. Only the two text lookups
    here stood in the way, and both strings are printed ON the image anyway
    ("TREATMENT PLOT : Treatment Interval 3", and the UWI above it).

    ocr_labels caches per document, so the second read of a page is free.
    """
    t = page.get_text()
    if len(t.strip()) > _OCR_TEXT_MIN or not ocr_labels.available():
        return t
    try:
        return ocr_labels.page_text(page) or t
    except Exception:
        return t


def detect(page):
    # The image test FIRST, because it is nearly free and OCR is not: this is
    # called on every page of every document, and a page with no big raster on
    # it cannot be a treatment plot whatever its text says.
    if not any(im[2] >= 500 and im[3] >= 400
               for im in page.get_images(full=True)):
        return False
    return "TREATMENT PLOT" in _page_text(page).upper()


def page_meta(page):
    text = _page_text(page)
    meta = {"stage": None, "uwi": ""}
    m = re.search(r"Treatment\s+Interval\s+(\d+)", text, re.I)
    if m:
        meta["stage"] = int(m.group(1))
    m = re.search(r"(\d{3})/(\d{2})-(\d{2})-(\d{3})-(\d{2})W(\d)", text)
    if m:
        meta["uwi"] = "{}{}{}{}{}W{}00".format(*m.groups())
    return meta


# How far outside the frame a y-axis tick label's OCR centre may still land.
# Matplotlib draws no tick beyond the axes limits, so the only slack a real
# label needs is the OCR's own centroid error, which on this 3x strip measures
# under 1.5 px against ticks whose true rows are known (25/20/15/10/5/0 come
# back at 74/213/351/490/629/767 against 74.0/213.1/352.1/491.2/630.3/767.0).
TICK_PAD_FRAC = 0.012


def _ocr_column(img, xa, xb, y0, y1):
    """OCR numerals in a vertical strip -> [(value, cy, True)].

    The strip is CUT to the plot's own rows before OCR. Read over the full page
    height instead — as this did — and the row of time labels under the chart
    arrives as extra ticks: they sit only 15 px below the bottom rule, inside
    the +-25 px window this used to allow, and "17:30" comes back through the
    digits-only whitelist as 1730, or 17, or 7230. On 01242 p267 that put
    (17.0, 782) in the concentration column, and RANSAC preferred the line
    through it — 7 inliers against the 6 real ticks give — so the axis fitted
    21.34 at the frame's bottom instead of 0 and every concentration in the
    export came out up to 21 kg/m3 high (Carmine, #73/#74: "conc seems
    elevated", "biasing the output ... shifting up a bit"). The junk also
    widens fit_ticks' tolerance, which is scaled to the value range it is
    handed, so one wild read makes the gate loose enough for the next one.
    """
    from PIL import Image
    xa = max(0, xa)
    pad = max(4, int(round(TICK_PAD_FRAC * (y1 - y0))))
    ya, yb = max(0, y0 - pad), min(img.shape[0], y1 + pad + 1)
    strip = img[ya:yb, xa:xb]
    if strip.size == 0:
        return []
    # Some of these charts rule the plot with vertical gridlines, and on a
    # rotated page the value labels are printed INSIDE the frame, so the rules
    # run straight through the tick column. 01367 p188 has 38 such rules in
    # its 118px concentration strip, and tesseract returned NOTHING from it —
    # the ladder is printed perfectly legibly, the bars just destroy the
    # layout analysis. Both concentration channels were then dropped for want
    # of an axis, on a page whose curves are drawn and traceable: Carmine,
    # "Missing both conc data sets" (#715, #716).
    #
    # A gridline is a column of ink running the WHOLE height of the plot. A
    # digit cannot be — the tallest label on that page covers 3% of the strip
    # — so columns that are more than half ink are blanked before the read. On
    # p188 that turns nothing at all into 1400/1200/1000/800/600/400/200 at
    # dead-even 92.5px spacing; on p266, the clean render of the same chart,
    # one column qualifies, the real ticks come back identical and two noise
    # reads go away.
    strip = strip.copy()
    _ink = (strip.sum(2) < 640)
    if _ink.shape[0] > 40:
        strip[:, _ink.mean(0) > 0.5] = 255
    pil = Image.fromarray(strip.astype(np.uint8))
    pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
    words = ar.ocr_words(np.array(pil).astype(int), psm=6,
                         whitelist="0123456789.-")
    out = []
    for text, cx, cy in words:
        t = text.replace(",", "").strip("-.")
        if re.fullmatch(r"\d+(\.\d+)?", t):
            py = int(cy / 3) + ya
            if y0 - pad <= py <= y1 + pad:
                out.append((float(t), py, True))
    return out


# Under the time axis the plot prints its own caption, and on every one of the
# 187 treatment plots sampled across 134 filings it reads
#   "Pump Time (Start Date: YYYY-MM-DD)"
# That string is the only place the DATE of a raster treatment plot appears:
# the page's text layer carries the well name, the UWI and the interval
# number and nothing else, which is why every one of these charts has been
# exported dated 2000-01-01 (Carmine, #368: "can we now add in smarts to get
# the times and dates at least on ones like this that have it on the image").
#
# It is read as a whole phrase, not as a loose date: "Start Date:" followed by
# an ISO date and a closing bracket is long enough that OCR noise cannot
# counterfeit it, and a bare date floating anywhere under the axis could just
# as easily be a tick label.
_START_DATE = re.compile(r"Start\s*Date\s*[:.]?\s*"
                         r"(\d{4})\s*-\s*(\d{1,2})\s*-\s*(\d{1,2})\s*\)")
_CAPTION_WL = ("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
               "0123456789:()-. ")


def axis_caption_date(img, x0, x1, y1):
    """The plot's printed "Start Date" as (y, m, d), or None.

    Read from the band under the time axis, which holds the tick labels and
    the caption and nothing else. Nothing here is inferred: a date that does
    not parse as a real calendar date is thrown away rather than repaired.
    """
    from PIL import Image
    H, W = img.shape[0], img.shape[1]
    strip = img[min(y1 + 1, H - 1):min(y1 + 140, H),
                max(0, x0 - 80):min(W, x1 + 80)]
    if strip.size == 0:
        return None
    pil = Image.fromarray(strip.astype(np.uint8))
    pil = pil.resize((pil.width * 3, pil.height * 3), Image.LANCZOS)
    words = ar.ocr_words(np.array(pil).astype(int), psm=6,
                         whitelist=_CAPTION_WL)
    m = _START_DATE.search(" ".join(w[0] for w in words))
    if not m:
        return None
    y, mo, d = (int(g) for g in m.groups())
    try:
        import datetime
        return datetime.date(y, mo, d)
    except ValueError:
        return None


# The concentration axis is drawn INSIDE the frame (see the module docstring),
# and matplotlib colours an axis's furniture to match its series — so the tick
# stubs hard against the left rule and the rotated "Conc. [kg/m3]" title a
# little further in are BOTH chocolate, the same ink as Slurry Prop Conc, and
# both land in that channel's mask. Measured over 140 treatment plots on three
# wells (00784, 01242, 00382) the stubs sit at x0+3..x0+7 on 92 of them and
# the title at x0+51..x0+64 on 94; the earliest column any real concentration
# ink ever reaches is x0+68. They are what Carmine reported as
#   #70 "units for conc inside graph are getting extracted as data"
#   #71 "picking up data on data on the far left for wh conc"
# and they are why the peak on those pages reads ~800 kg/m3 when the trace
# itself never passes 460: the phantom, not the job, sets the maximum.
#
# Only the LEFTMOST few percent of the plot can hold this, and decoration is
# ink that is not a stroke: a curve column is a solid run three or four pixels
# tall, while a column through the stubs spans 555 rows of 693 holding ~16 lit
# pixels, and one through the rotated title spans 92 holding a third of them.
# Both fail "solid", every real column passes it (99th percentile span 17 px),
# and requiring the whole island to sit inside the band keeps a curve that
# merely starts early — it runs on past the band and is never a candidate.
#
# On the SIDEWAYS render (see extract_page) the same title is printed at
# roughly half that size, and counting columns stops working. 00413 p247
# (Treatment Interval 18) and 00423 p359 (Treatment Interval 20) are both
# turned pages: the title lands in plot columns 55..60 (55..61 on 00423), and
# only 57, 58 and 59 run its full height — the rest clip a single letter and
# read as a solid four-pixel stroke. Three hollow columns of six is not a
# majority, and neither is three of seven, so the island survived by exactly
# one column and Slurry Prop Conc peaked at 828.67 and 828.65 kg/m3 on two
# unrelated wells: the SAME number twice, a glyph at a fixed place on the
# template rather than anything either job did. The printed trace plateaus
# just under 600 on both, and with the title cleared they read 575.8 and
# 569.6.
#
# So when the columns do not carry the vote, weigh them by ink instead. The
# hollow columns of a title ARE the title — they cross every letter, and hold
# 34 of the island's 48 lit pixels on 00413 p247 — while the hollow columns of
# a curve are the strays it leaves behind, a handful of pixels beside a solid
# stroke. That second vote is only offered to an island that floats: real ink
# this early in a stage sits on the bottom rule, because the job starts at
# zero and climbs, and the trace that rises out of it keeps a foot there (on
# 00423 p314 the BH concentration climbs from row 692 to row 153 inside the
# band, 72% of its ink in hollow columns, and must not be touched). Printed
# decoration hangs in clear air. Both votes still require the island to sit
# wholly inside the band, so neither can reach a curve that runs on past it.
#
# THE SAME TITLE ON A LIGHT RENDER arrives in pieces, and both votes are then
# counting the wrong thing. 01367 pages 188, 200, 221 and 260 (Treatment
# Intervals 1, 5, 12 and 25) print it in the same pale chocolate at the same
# place on the template as page 266 does — plot columns 51..64, rows 300..392,
# the pixel at column 52 row 307 is on all five — but page 266 renders it
# cleanly and the other four do not: 188 lays grey vertical gridlines over the
# whole chart and the other three run the crimson pressure pen straight down
# through the lettering, and either way most of the glyph blends out of the
# chocolate cut. What is left is not one island but four (51..52, 54..59,
# 62..62, 64..64 on page 188), twenty lit pixels over ten columns, half of
# them holding a single one. A column with one pixel has a span of one, so it
# is never "hollow"; page 188 raises ONE sparse column of ten and page 221
# raises none, and both votes fail however the fragments are cut — merging
# them and asking again does not help either, because 1 of 10 columns and 3 of
# 20 pixels are not majorities of anything. Page 188's Slurry Prop Conc peaked
# at 835.65 kg/m3 on a 44-sample island where the rest of that channel never
# passes 224, and 200, 221 and 260 at 906.86, 832.81 and 850.13 against a BH
# Prop Conc on the same charts that peaks between 252 and 464. That is the
# rest of #716, left standing by f8ae686 (#715): THAT change is what got
# p188's ruled tick ladder read at all, so the channel exists to be wrong;
# this one stops it being wrong.
#
# So do not ask those pieces what they are. Ask what they add up to. Merge the
# band's ink across gaps a light render can open inside one glyph and weigh the
# whole group's ink against the rows it reaches: a pen that travels 78 rows
# lays down at least 78 pixels, because a stroke is connected, and the group on
# page 188 holds 20. Fewer than one pixel for every two rows crossed is not a
# pen; it is lettering with the white of the page between the letters. This
# vote takes the floor test with it — the group must hang clear of the bottom
# rule, exactly as the ink vote does — so 00423 p314's rise is out of reach of
# this one too, and it keeps the whole-island-inside-the-band rule, so a curve
# that merely starts early is never a candidate.
#
# WHERE IT STOPS, said plainly, because the boundary is tight and the next
# person should not have to rediscover it. Ink per row reached, over the 17
# groups this clears on 01366, 01367, 00413 and 00423: 0.08 to 0.45. Over the
# three titles the ink vote already clears: 0.59 on 00413 p248, 0.59 on 01367
# p266, 0.66 on 00423 p360. And over the titles NO vote here reaches — the
# same glyph on pages where more of it survived the colour cut, so the pieces
# are bigger but still scattered: 0.50 on 01366 p147, 0.54 on 00423 p321, 0.57
# on 01367 p263, 0.59 on 00423 p348, 0.60 on 01366 p177 and 00413 p239, 0.74
# on 01366 p144 — and 01366 p153, where so little of the glyph is left (eight
# pixels over ten rows) that the group is not even tall enough to be asked,
# and the peak is set by that one pixel at column 52 row 307, which survives
# _drop_orphans only because four more fragments keep it company. That
# population OVERLAPS the pages this must not touch — 0.59 against 0.59 — so
# the threshold cannot be raised to take them in, and they are left reporting
# a phantom rather than risked against the pen. Of the 109 treatment plots on
# those four files, 21 read a Slurry Prop Conc above 650 kg/m3 with the BH pen
# beside it under 500; 8 still do.
FURNITURE_BAND = 0.08          # of the plot width, from the left frame edge
FURNITURE_SPAN = 0.05          # of the plot height: taller than any stroke
FURNITURE_FILL = 0.5           # lit pixels / span: below this it is not a run
FURNITURE_GAP = 3              # empty columns a light render leaves in a glyph


def _furniture_cols(sub):
    """Columns of a plot-cropped mask that hold axis decoration, not a curve.

    Returns a boolean array over the mask's columns. Empty (all False) is the
    normal answer for every channel whose axis is drawn in the gutters.
    """
    H, W = sub.shape
    if H < 20 or W < 20:
        return np.zeros(W, bool)
    band = max(4, int(FURNITURE_BAND * W))
    tall = max(8.0, FURNITURE_SPAN * H)
    sparse = np.zeros(W, bool)
    for cx in range(band):
        ys = np.flatnonzero(sub[:, cx])
        if len(ys) < 2:
            continue
        span = float(ys[-1] - ys[0] + 1)
        if span > tall and len(ys) < FURNITURE_FILL * span:
            sparse[cx] = True
    out = np.zeros(W, bool)
    occ = sub.any(axis=0)
    idx = np.flatnonzero(occ)
    if not len(idx):
        return out
    ink = sub.sum(axis=0)
    # Neither of the first two votes can carry a run without a sparse column
    # in it, so a mask holding none skips them; the reach vote below is asked
    # of every mask, because 01367 p221's title raises none.
    islands = np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1) \
        if sparse.any() else []
    for run in islands:
        # an island that reaches past the band is a curve that started early
        if run[-1] >= band:
            continue
        if sparse[run].sum() * 2 > len(run):
            out[run] = True
            continue
        # a small glyph splits into stroke-shaped columns and the count vote
        # fails; the ink vote does not, but only for an island that hangs
        # clear of the bottom rule, where no trace this early in a job is.
        rows = np.flatnonzero(sub[:, run[0]:run[-1] + 1].any(axis=1))
        if rows[-1] >= H - tall:
            continue
        if ink[run][sparse[run]].sum() * 2 > ink[run].sum():
            out[run] = True
    # THE REACH VOTE. Merge across the gaps a light render opens inside one
    # glyph and ask the group how far it gets for the ink it spends.
    for grp in np.split(idx, np.flatnonzero(np.diff(idx) > FURNITURE_GAP) + 1):
        if grp[0] >= band:
            break
        if grp[-1] >= band:
            continue
        rows = np.flatnonzero(sub[:, grp[0]:grp[-1] + 1].any(axis=1))
        if rows[-1] >= H - tall:
            continue
        reach = float(rows[-1] - rows[0] + 1)
        if reach > tall and ink[grp].sum() < FURNITURE_FILL * reach:
            out[grp] = True
    return out


# A stray no wider than this, with no ink of its own colour for this many
# columns either side, is not a reading. Crimson is anti-aliased into tan
# where the pressure trace plunges at the end of a job, and a few of those
# pixels clear hal1's chocolate cut — 01242 p267 x1017 and x1019, 00784 p282
# x1049..1051, p294 x1051..1052, each landing 300-700 kg/m3 above a
# concentration trace that has already gone to zero (#72 "a random set of data
# points or leaking from slurry", #74 "the leakage of values"). The export
# already shows them detached: curve_trace.resample blanks any hole wider than
# six columns, so nothing here was bridging to real data — the island simply
# stood on its own, and being the highest thing on the page it also set the
# channel's reported peak.
ORPHAN_COLS = 4
ORPHAN_GAP = 8


def _drop_orphans(py):
    """Blank isolated slivers in a per-column curve track (in place).

    Columns closer together than ORPHAN_GAP are one cluster — 01242 p267 leaks
    two single columns two apart, and judged one at a time each is "next to"
    the other and neither looks isolated.
    """
    idx = np.flatnonzero(np.isfinite(py))
    if not len(idx):
        return py
    for run in np.split(idx, np.flatnonzero(np.diff(idx) > ORPHAN_GAP) + 1):
        if len(run) <= ORPHAN_COLS:
            py[run] = np.nan
    return py


# _drop_orphans judges a sliver by the company it keeps along x and nothing
# else, and that is not enough when the sliver happens to stand near real
# ink. What is left of the crimson pressure pen after _bh_conc is its palest
# anti-aliased fringe — (255, 216, 242) and (255, 218, 241) on 00423 p308,
# one and two rows off a core of (155, 27, 62) — which is not red enough for
# the red family and stays in the BH mask. On that page (Treatment Interval
# 3) fourteen such columns reach _drop_orphans; twelve are isolated and go,
# and plot columns 190 and 194 do not, because 194 is seven columns from 201
# where the purple pen's own ink resumes, so the whole stretch from 190 to
# 261 reads as one long cluster and the run-length test never sees them.
#
# curve_positions' spike guard misses them for the mirror-image reason. It
# blanks a short run lying more than SPIKE_TOL of the plot height off a
# rolling median of its own trace, and through the pad the purple pen is
# drawing nothing but the bottom rule, so of the seven finite columns its
# 31-wide window holds around column 190, FOUR are strays — the reference it
# computes is 186, a stray's own row, where the trace is at 692. The stray
# then sits 27 rows from its reference and the guard wants 83, so it stays,
# and being the highest thing in the channel it sets the channel's reported
# peak: a 31-second island at 1155.9 kg/m3 on a chart whose treating
# pressure is 77.3 MPa, which is the same stroke at fifteen times its value
# (both axes come off the same two frame rows, 1500.0..0.46 against
# 100.0..0.07).
#
# So look again once the obvious orphans are gone. This is not a new test
# and it invents no new threshold: it is auto_raster's spike test, with
# auto_raster's own SPIKE_TOL and SPIKE_RUN, run on a track the orphan pass
# has already cleaned — and by then the window at column 190 holds
# 159, 162, 691.5, 692, 692, the reference is 692, and the stray is 533 rows
# off it. The two passes feed each other, since blanking a stray can leave
# its neighbour isolated and dropping an orphan can uncover a stray, so they
# alternate until neither has anything left to say.
#
# What it costs, over every treatment plot of the two files the client
# reported — 00413 pages 196..265 and 00423 pages 302..374, 47 that read and
# two (00413 p244, 00423 p329) that fail on the time axis before and after.
# The same 187 channels come back, holding 934368 finite samples against
# 935021: 653 fewer, 0.070%, spread 0.094% / 0.080% / 0.049% / 0.048% over
# Treating Pressure, Slurry Rate, Slurry Prop Conc and BH Prop Conc, worst
# single chart 00413 p262 at 1.21% of its BH samples. One peak moves in the
# whole corpus, 00423 p308's, from 1155.90 to 407.16 kg/m3.
#
# What was rejected, and why, so it is not re-tried blind. Cutting the
# fringe out of the MASK by ADJACENCY — dilating the red family by one
# pixel before subtracting it — does clear this island, but measured over
# the same 47 charts it costs a mean 2.89% of the BH channel's samples,
# worst 7.37% on 00413 p259, 7080 against the 118 above: sixty times the
# real ink for the same one repair. It also moves eight charts' peaks, and
# seven of those charts had nothing wrong with them — four go UP, by as
# much as 8.4 kg/m3 on 00423 p365, and 00423 p338 drops 93. Cutting on
# PALENESS does not separate the populations at all: pooled over six of
# these charts a min-channel > 150 rule takes 29.8% of the ink touching
# the crimson, but 22.0% of the purple away from it. And a THINNESS rule,
# which looks obvious because these columns hold one or two pixels against
# a six-pixel pen, would delete the very thing it is meant to protect —
# through the pad the purple pen rests ON the bottom rule and is clipped
# to one or two pixels itself, 47 of the 53 columns it draws there on this
# page, and 26.1% of every column the BH mask holds over the same six.
STRAY_WIN = 31        # columns: the window curve_positions' own guard uses


def _drop_strays(sub, py):
    """auto_raster's spike test, re-applied to an already-thinned track.

    `sub` is the plot-cropped mask `py` was traced from, which is where the
    height of the run a column was read at comes from — a genuine
    near-vertical move is a TALL run and SPIKE_RUN keeps it, exactly as in
    curve_positions.
    """
    H = sub.shape[0]
    ref = ar._rolling_median(py, STRAY_WIN)
    cand = []
    for cx in np.flatnonzero(np.isfinite(py) & np.isfinite(ref)):
        if abs(py[cx] - ref[cx]) <= ar.SPIKE_TOL * H:
            continue
        ys = np.flatnonzero(sub[:, cx])
        if not len(ys):
            continue
        runs = np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1)
        here = py[cx]
        run = min(runs, key=lambda q: abs(float(np.median(q)) - here))
        if int(run[-1] - run[0] + 1) <= ar.SPIKE_RUN:
            cand.append(int(cx))
    if cand:
        # ...except the flat top of an excursion the pen climbs into and
        # falls out of: see _run_table.
        cand = ar._unbracketed(cand, py, ref, _run_table(sub, py),
                               ar.SPIKE_RUN)
        py[cand] = np.nan
    return py


# THE FLAT TOP OF A NARROW EXCURSION is exactly what the spike test above
# exists to remove, judged by its shape alone: a few columns of pen-thin ink
# far from a 31-column median that the excursion is too short to move. On
# 01242 p267 the pressure test climbs from the floor to its peak, holds there
# for a few columns and falls back (Carmine, #107: "a small miss at the
# pressure test portion at the very top"). The top is seven columns of a
# 3-px pen at row 214 while the median sits on the floor near row 680, so
# both curve_positions' guard and this one blanked all seven; the rise and
# the fall are tall runs and survived, and the export drew the right peak
# with a hole across its top — wider than ct.resample will bridge.
#
# auto_raster already tells the two apart (_unbracketed, #829): a stretch
# whose ends are each JOINED to a tall run in the next column — the pen's
# own climb into it and fall out of it — is an excursion the chart drew. A
# stray has no such stroke beside it. hal1 asks curve_positions for that
# (bracketed=True) and asks it again here, with this pass's own reference,
# so the second look does not take back what the first one kept.
def _run_table(sub, py, gap=2):
    """curve_positions' per-column run table, (key, height, lo, hi) per run,
    keyed by the row the track was read at so _unbracketed can find it."""
    cols = []
    for cx in range(sub.shape[1]):
        ys = np.flatnonzero(sub[:, cx])
        if not len(ys):
            cols.append(())
            continue
        here = py[cx]
        rs = []
        for r in np.split(ys, np.flatnonzero(np.diff(ys) > gap) + 1):
            lo, hi = int(r[0]), int(r[-1])
            key = (float(here) if np.isfinite(here) and lo - 0.5 <= here <= hi + 0.5
                   else float(np.median(r)))
            rs.append((key, hi - lo + 1, lo, hi))
        cols.append(tuple(rs))
    return cols


# A grey vertical rule laid over the chart blends every pen that crosses it
# out of its colour family for a column, and what is left in that column is
# whatever stray pixel still passes — 00785 p229 col 74: the crimson trace at
# plot row 680 is gone and a single purple-grey blend at row 691, on the
# floor, passes the crimson rule (b >= g). One column of one pixel, 11 rows
# off the trace on both sides: under curve_positions' spike tolerance (83
# rows), so it stayed, and the export dipped toward zero and back
# exactly on the rule (Carmine, #108: "small tiny spike on TR pressure seems
# to coincide with the gray backside pressure line").
#
# A pen is never one pixel tall where it moves, so a reading made of a
# one- or two-pixel dot that departs from the trace on BOTH sides, while
# the two sides agree with each other, is not the pen. Both sides are
# required: a pale climb on a light render (01366 p141's Slurry Rate leaving
# the floor) arrives as single dots a few rows apart with nothing yet to its
# left, and those are the curve. This is trican_charts._drop_lone_dots' test
# with that one condition made strict.
LONE_JUMP = 4.0       # rows off both sides
LONE_DOT = 2          # rows: the tallest ink a dot may hold
LONE_WIDTH = 2        # columns
LONE_NEAR = 6         # columns either side to look for the trace


def _drop_lone_dots(py, sub):
    """Blank one- or two-column dots off a trace that agrees with itself on
    both sides of them (in place). -> columns blanked."""
    n = len(py)
    tallest = np.zeros(n, int)
    for c in np.flatnonzero(np.isfinite(py)):
        ys = np.flatnonzero(sub[:, c])
        if len(ys):
            tallest[c] = max(len(r) for r in
                             np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1))
    cand = np.isfinite(py) & (tallest <= LONE_DOT) & (tallest > 0)
    c = dropped = 0
    while c < n:
        if not cand[c]:
            c += 1
            continue
        e = c + 1
        while e < n and cand[e] and abs(py[e] - py[c]) <= 2:
            e += 1
        if e - c <= LONE_WIDTH:
            lft = [py[k] for k in range(c - 1, max(-1, c - 1 - LONE_NEAR), -1)
                   if np.isfinite(py[k])]
            rgt = [py[k] for k in range(e, min(n, e + LONE_NEAR))
                   if np.isfinite(py[k])]
            mid = float(np.nanmean(py[c:e]))
            if (lft and rgt and abs(lft[0] - rgt[0]) <= LONE_JUMP
                    and abs(mid - lft[0]) > LONE_JUMP
                    and abs(mid - rgt[0]) > LONE_JUMP):
                py[c:e] = np.nan
                dropped += e - c
        c = e
    return dropped


# A COLUMN HOLDS ONE READING, and a turn the pen makes inside one column has
# nowhere to go. curve_positions reads a swept column at whichever end of its
# run lies further from a 31-column median, which keeps the excursion a
# column is part of — and drops the other end when the pen turned there.
# 00784 p282 ends its stage with both concentrations jumping from their
# plateau to a thin spike and straight down to zero (#72 "missing the step
# down"): BH Prop Conc's spike is two columns of one run each, rows 466..691
# and 466..692, both read at the bottom, and the export stopped at the
# plateau, well short of the spike the page draws. 00785 p229's spikes
# (#108) are the same shape.
#
# So where a column's ink reaches a turn the reading does not hold, that end
# is read too, as an extra point a fraction of a column before or after the
# column's own reading: before it when the reading continues into the next
# column (the pen turned on the way in), after it when it continues from the
# last. Nothing already read moves; the turn is ADDED.
#
# A turn is judged by the INK around it, not by the neighbours' readings:
# those are themselves one end of a swept run, and on a steep climb every
# column's reading sits at the bottom while its ink reaches higher than the
# last — 00785 p229's pressure leaving the floor at the start is four such
# columns, and a reading-based test put a tip on each. Here the tip's row is
# followed sideways through the columns whose ink reaches the same row (the
# spike's own width, at most TIP_PLATEAU columns), and it is a turn only if
# the column on EACH side of that stretch stops short of it. A climb fails
# at once: the next column's ink goes higher still.
#
# The ink considered in the column itself is the run the reading sits in,
# joined across gaps of up to TIP_GAP rows — how far a turn's anti-aliasing
# opens between the stroke up and the stroke down (00784 p282's slurry spike
# arrives as 465..493 and 497..692).
#
# What this does NOT reach: 00785 p229's water-hammer bounce at shutdown
# (#108), where the pressure falls to plot row 562, bounces to 486 and
# settles at 517. The bounce top is 486..487 in two columns, and the column
# before them holds the fall from above passing through the same rows, so
# by ink alone it is not a turn; it still reads a few MPa under the page's
# bounce top.
# And a turn must stand clear of the ink either side of it: the columns
# beyond the stretch must stop short of the tip by more than the tallest run
# the spike guard still calls pen-thin (auto_raster.SPIKE_RUN). A purple
# pen's own wobble on 00423 p309, a tick five rows over the ink beside it,
# is ink, but it is the pen's thickness and not a move of the job, and
# reading it moved that chart's peak for nothing.
TIP_GAP = 4           # rows: a turn's two strokes may part by this much
TIP_MARGIN = 3        # rows: closer than this is the same level
TIP_REACH = 3         # columns either side to find a neighbour's reading
TIP_PLATEAU = 6       # columns: widest spike top followed sideways
TIP_OFFSET = 0.4      # of a column: where the extra point is placed


def _turn_tips(sub, py):
    """-> [(column, row, side)] the turns a single reading per column lost.

    `side` is -1 when the turn comes before the column's own reading, +1
    when it comes after. Only columns whose reading sits on their own ink
    are asked: a column the deduction fills is read off another curve.
    """
    H, n = sub.shape
    occ = sub.any(axis=0)
    top = np.where(occ, sub.argmax(axis=0), H)
    bot = np.where(occ, H - 1 - sub[::-1].argmax(axis=0), -1)
    fin = np.isfinite(py)
    out, seen = [], set()

    def near(c, step):
        for k in range(1, TIP_REACH + 1):
            j = c + step * k
            if 0 <= j < n and fin[j]:
                return float(py[j])
        return None

    def plateau(c, end, peak):
        """The stretch of columns whose ink reaches `end`, or None when the
        ink on either side reaches past it or the stretch runs on."""
        ext = top if peak else bot
        lo = hi = c
        for step in (-1, 1):
            j = c
            while True:
                j += step
                if j < 0 or j >= n or not occ[j]:
                    return None
                past = ext[j] < end - TIP_MARGIN if peak \
                    else ext[j] > end + TIP_MARGIN
                if past:
                    return None
                if abs(float(ext[j]) - end) > TIP_MARGIN:
                    if abs(float(ext[j]) - end) <= ar.SPIKE_RUN:
                        return None             # the pen's own thickness
                    break                       # stops short: the tip ends here
                lo, hi = min(lo, j), max(hi, j)
                if hi - lo + 1 > TIP_PLATEAU:
                    return None
        return lo, hi

    for c in np.flatnonzero(fin):
        ys = np.flatnonzero(sub[:, c])
        if len(ys) < 2 * TIP_MARGIN:
            continue
        here = float(py[c])
        runs = np.split(ys, np.flatnonzero(np.diff(ys) > TIP_GAP) + 1)
        run = next((r for r in runs if r[0] - 0.5 <= here <= r[-1] + 0.5),
                   None)
        if run is None:
            continue
        L, R = near(c, -1), near(c, +1)
        for end, peak in ((float(run[0]), True), (float(run[-1]), False)):
            if abs(end - here) <= TIP_MARGIN:
                continue
            span = plateau(c, end, peak)
            if span is None or (span, peak) in seen:
                continue
            if any(fin[k] and abs(float(py[k]) - end) <= TIP_MARGIN
                   for k in range(span[0], span[1] + 1)):
                continue                        # the stretch already reads it
            seen.add((span, peak))
            side = -1 if (L is not None and R is not None
                          and abs(here - L) > abs(here - R)) else 1
            if L is None and R is not None:
                side = -1
            out.append((int(c), end, side))
    return out


def _clean_track(sub, py):
    """Drop slivers, then look again with the reference they were poisoning.

    Runs to a fixed point, which needs no iteration limit of its own: a
    round either blanks a column or is the last one, so the loop cannot
    outlast the columns. Over every channel of the 47 charts of 00413 and
    00423 it settles in one round 74 times and two 109 times, six at worst.
    """
    for _ in range(sub.shape[1] + 1):
        before = int(np.isfinite(py).sum())
        _drop_strays(sub, _drop_orphans(py))
        if int(np.isfinite(py).sum()) == before:
            break
    return py


# Crimson is a RED that carries a blue shoulder, and auto_raster's magenta rule
# — (r > g + m1) & (b > g + m1) — asks only that blue beat GREEN, never that it
# beat red. Halliburton draws Treating Pressure in about (184, 27, 70), whose
# blue clears green by 43, so the whole pressure trace lands in the magenta
# family next to the purple Bottom-Hole Prop Conc pen it was never meant to
# share. On the three charts the client reported, half the magenta mask is
# pressure ink: 3960 px of 8152 on 00413 p247 (Treatment Interval 18), 3932 of
# 8362 on 00413 p250 (interval 19), 4229 of 8810 on 00423 p359 (interval 20).
#
# Where the purple pen is on the page the tracer's continuity mostly holds it,
# but a BOTTOM-HOLE concentration does not exist until proppant reaches the
# perforations — on interval 18 the purple pen rests on zero for the first
# 20 minutes of a 77-minute chart — so through the pad the mask holds the
# pressure stroke and nothing else, and the tracer follows the only ink there
# is. Both axes are read off the same two frame rows, 1500.0..0.46 for conc
# against 100.0..0.07 for pressure, so what ships is the pressure curve at
# fifteen times its value: BH Prop Conc peaked at 1139.69 kg/m3 on interval 18,
# where the purple pen plateaus below 600. That is #702 "BH prop con
# misbehaving on first half of x axis", #703 and #704 "prop con appears to
# overlap with TR pressure data".
#
# The cut is auto_raster's own red family, which already demands r > b + m1 —
# what crimson has and purple cannot. The two pens are nowhere near the line:
# across the three charts the pixels this removes run r-b = +97..+110 on the
# median and the ones it keeps -6..-5, so nothing is being judged on a margin.
# Measuring the samples that read ON the pressure stroke (both channels within
# 1% of the plot height of each other, each mapped back through its own
# axis_frame), the first half of the record goes 21.4% -> 0.0%, 31.6% -> 0.0%
# and 28.5% -> 0.0%, and the peaks come back to 565.22, 591.19 and 560.75
# kg/m3 against a purple pen that plateaus just under 600 on all three.
#
# What this does NOT reach is the palest fringe of the crimson stroke —
# (255, 216, 242) and its neighbours — which is not red enough for the red
# family and stays in the mask. Nothing separates those from the purple pen's
# own anti-aliased edge: pooled over six of these charts the two sit in the
# same r-b band, and a paleness cut at min-channel > 150 takes 29.6% of the ink
# touching the crimson but 21.2% of the purple away from it. Cutting instead on
# ADJACENCY to the crimson does clear them, and costs 2.9% of the BH channel's
# samples on average across all 47 charts of these two files (worst 7.4%) to
# mend two — real ink deleted for a phantom — so it is not done here.
#
# The phantom that therefore survived this cut, said plainly rather than
# guessed at: on 00423 p308 (interval 3) a 31-second island read 1155.9 kg/m3,
# 15x that chart's 77.3 MPa, and being the highest thing in the channel it set
# the channel's reported peak. That is 31 samples of 5547, on the only one of
# the 47 charts where it happened — where before this change all 47 peaked
# between 1117 and 1235 kg/m3, and 46 then peaked between 4.8 and 781.2. It is
# taken on the TRACK rather than in the mask, by _clean_track above, which
# brings that last chart to 407.16.
#
# ON THE UPRIGHT VARIANT THIS IS NOT A NO-OP, which is worth saying because it
# is tempting to assume it is. 00615 draws its pressure in a pen the red family
# takes whole, so no pressure stroke is in the mask to begin with — and the cut
# still removes 20-36 px a page, 0.6-1.2% of the magenta mask, one pixel per
# column scattered over 20-36 columns. Their mean colour is (168, 74, 121):
# anti-aliased BLEND pixels where the two curves cross or run close, part
# pressure and part conc by construction. Over 55 charts that leaves 52 with a
# bit-identical peak and moves three — p316 +0.01%, p412 -0.45%, p334 -4.13% —
# each one a chart whose peak sample happened to sit on a crossing. Excluding
# an ambiguous blend pixel from the conc trace is the defensible reading, but
# it is a behaviour change on a file this fix was not aimed at, not an
# invariant. On-pressure fraction is 0.0% before and after on all 55.
def _bh_conc(masks):
    """The purple BH Prop Conc mask with the crimson pressure ink cut out."""
    mag = masks.get("magenta")
    if mag is None:
        return None
    red = masks.get("red")
    # hue_masks drops a family that holds too few pixels, so a page with no red
    # at all is a real case and not a guard: there is then no crimson to cut.
    return mag if red is None else (mag & ~red)


def _slurry_conc(masks, g, b):
    """The chocolate Slurry Prop Conc mask: chocolate ink from the red family
    AND the orange family, wherever auto_raster's red/orange cut put it.

    hue_masks splits warm ink into red and orange on g - b against a margin
    (m3) that scales with how colourful the PAGE is. The chocolate pen sits
    close to that line — its core carries g - b = 37 on the common render,
    where m3 is 40.7 — and on a page whose colour is mostly washed out the
    margin drops to its floor of 16.8 and the pen goes over it. 01367 p188
    lays grey vertical gridlines over the whole chart, its ink measures a
    saturation of 12, and of the 1,713 chocolate pixels in the plot 1,588 came
    back orange: Slurry Prop Conc read 18% of the chart in short fragments
    while the curve is drawn from first proppant to flush (Carmine, #715:
    "Missing both conc data sets"). Lighter renders of the same template
    (01366, 01537, 00274) lose 25-30% of the pen the same way.

    Nothing else on this template is orange: the crimson pressure carries
    b > g, the purple, green and grey pens are not warm at all. So the
    chocolate is whatever warm ink is not crimson, on either side of the cut.
    """
    red, ora = masks.get("red"), masks.get("orange")
    out = None if red is None else (red & (g > b + 15))
    if ora is not None:
        out = ora if out is None else (out | ora)
    return out


# The chocolate pen's END, where it falls to zero at the end of the
# proppant and runs on along the floor until the flush is done. 01367 p188
# (Carmine, #715) reads Slurry Prop Conc to the top of that fall and no
# further: the fall is drawn over a grey gridline and the floor stretch along
# the black bottom rule, and the pen's ink, darkened by both, keeps its hue
# but not its margin — every pixel of them measures g - b = 15 exactly, where
# the mask asks for more than 15 on the red side. The chocolate's own core on
# that page is g - b 16-56.
#
# The margin itself is not lowered. Taken down to 9 everywhere it does read
# the fall, but along the Treating Pressure trace 471 warm pixels on 89
# charts measure 10-15 too (crimson where it crosses another pen), and on
# 01367 p260 and 00413 p248 they lent the chocolate trace a top it never
# draws (the peaks tests/test_hal_light_title and test_hal_turned_title
# pin). So the darker ink is read only where nothing else can be: at the
# trace's very end, as ONE stroke running from the last reading down into
# the floor band, and then along the floor band, column after column, until
# the BH pen comes down onto the floor over it (from there the page shows
# no chocolate, and the deduction says what is under it, labelled as such).
CHOC_DARK_MARGIN = 9      # g - b: the chocolate darkened by a rule or gridline
FALL_REACH = 4            # columns either side of the last reading for the fall
FLOOR_GAP = 2             # columns without floor ink that do not end the stretch
FALL_GAP = 8              # rows: another pen crossing the fall (01367 p188's BH
                          #   pen crosses it in six) does not break it


def _slurry_conc_dark(masks, g, b):
    """The chocolate mask with its darkened ink in: _slurry_conc's, with the
    red-side margin at CHOC_DARK_MARGIN. For _fall_to_floor only."""
    red, ora = masks.get("red"), masks.get("orange")
    out = None if red is None else (red & (g > b + CHOC_DARK_MARGIN))
    if ora is not None:
        out = ora if out is None else (out | ora)
    return out


def _fall_to_floor(sub, py, dark, warm=None, cover=None):
    """The fall to zero and the floor stretch after a trace that stops in
    mid-air (in place) -> the columns read.

    `dark` is the darkened-ink mask on the same crop as `sub`. Read only
    where its ink runs, in one stroke (another pen may cross it), from the
    last reading (within three rows) down into the floor band, within
    FALL_REACH columns of it either side; then each later column whose
    floor band holds warm ink (`warm`, the red and orange families; `dark`
    where it is not given) is read at the lowest run there, until
    FLOOR_GAP + 1 columns in a row hold none, or until `cover` (the BH
    pen's traced rows, painted over this one) lies in the floor band too:
    from there the page shows the BH pen and no chocolate, and what is
    under it is for the deduction to say. Warm, not dark, on the floor:
    pressed into the black rule the pen's ink loses its green altogether on
    some charts (01367 p200, p227 measure b > g there), and the fall it
    runs on from is what says whose ink it is. The columns read take that
    ink into `sub` too, so the coverage and the deduction that follow see
    them."""
    H, n = sub.shape
    f = np.flatnonzero(np.isfinite(py))
    if not len(f) or dark is None:
        return []
    last = int(f[-1])
    floor_from = int(H - 1 - max(3.0, ct.FLOOR_FRAC * H))
    top = float(py[last])
    if top >= floor_from:
        return []                           # already on the floor
    fall = None
    for c in range(max(0, last - FALL_REACH), min(n, last + FALL_REACH + 1)):
        ys = np.flatnonzero(dark[:, c])
        for run in np.split(ys, np.flatnonzero(np.diff(ys) > FALL_GAP) + 1):
            if len(run) and run[0] <= top + 3 and run[-1] >= floor_from:
                fall = c
                break
        if fall is not None:
            break
    if fall is None:
        return []
    floor = dark if warm is None else warm
    got, gap = [], 0
    for c in range(max(fall, last + 1), n):
        if cover is not None and np.isfinite(cover[c]) and cover[c] >= floor_from:
            break
        ys = np.flatnonzero(floor[floor_from:, c])
        if not len(ys):
            gap += 1
            if gap > FLOOR_GAP:
                break
            continue
        gap = 0
        runs = np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1)
        py[c] = float(floor_from + np.mean(runs[-1]))
        sub[floor_from:, c] |= floor[floor_from:, c]
        got.append(c)
    return got


SERIES = [  # (label, unit, axis, mask_fn)
    # None, not False, when the page has no red family: False has no .any()
    ("Treating Pressure", "MPa", "press",
     lambda m, g, b: None if m.get("red") is None else (m["red"] & (b >= g))),
    ("Slurry Prop Conc", "kg/m3", "conc", _slurry_conc),
    ("BH Prop Conc", "kg/m3", "conc",
     lambda m, g, b: _bh_conc(m)),
    ("Slurry Rate", "m3/min", "rate",
     lambda m, g, b: m.get("green") if m.get("green") is not None
     else m.get("cyan")),
]


_CONC_PAIR = ("Slurry Prop Conc", "BH Prop Conc")


def _deduce_conc(traced, notes):
    """The concentration curve the page paints the other one over.

    Wellhead and bottom-hole concentration are drawn on the SAME 0..1500 axis
    and, once proppant reaches the perfs, at very nearly the same value. Where
    they coincide the page shows one line, and the pen underneath is simply not
    in the picture. Measured over 24 stages of 00411: Slurry Prop Conc loses
    13,772 samples in 205 mid-flight runs, none shorter than 11 samples, with
    the curve either side of them at a median 492 kg/m3 -- these are not
    dropout at zero, they are the middle of the job. Through every one of them
    BH Prop Conc is present 99.5% of the time and reads a median 488 where WH
    is blank. On the page itself, of 428 plot columns carrying no chocolate
    ink, 273 carry purple.

    So it is occlusion, and the ink is genuinely gone -- there is no threshold
    to relax. What is recoverable is the DEDUCTION, which curve_trace.fill_under
    already makes for STEP and Trican: a curve with no ink in a column inside
    its own drawn span is under something, and the only thing it can be under
    is the other curve's stroke. See fill_under for why this is not a fill from
    a neighbour, and for the guard that cannot work (matching the donor at both
    edges of the gap can never fire on real occlusion, because the donor
    leaving is what makes the hidden curve reappear).

    Which one is hidden is read off THIS chart's pixels rather than assumed:
    count, for each of the pair, the columns inside its own drawn span where it
    has no ink and the other does. Stricter than the Trican version this is
    taken from -- that one falls back to legend order when neither is clearly
    hidden, and here neither being clearly hidden means the pair does not
    behave this way on this chart and nothing is deduced at all.
    """
    a, b = _CONC_PAIR
    if a not in traced or b not in traced:
        return {}

    def blanks(x, y):
        ix = traced[x][0].any(axis=0)
        iy = traced[y][0].any(axis=0)
        if not ix.any():
            return 0
        lo = int(np.argmax(ix))
        hi = int(len(ix) - np.argmax(ix[::-1]))
        return int((~ix[lo:hi] & iy[lo:hi]).sum())

    na, nb = blanks(a, b), blanks(b, a)
    if na > nb * 2 and na >= 20:
        hidden, cover = a, b
    elif nb > na * 2 and nb >= 20:
        hidden, cover = b, a
    else:
        return {}
    hs, hp = traced[hidden][0], traced[hidden][1]
    cs, cp = traced[cover][0], traced[cover][1]
    # islands=False: this must only ADD. With islands on, fill_under also
    # blanks one-to-three-column islands in the hidden trace, and _clean_track
    # has already made that judgement for this template -- an island that
    # survives it is one hal1 decided to keep. Left on, it took 01367 p260's
    # Slurry Prop Conc peak from 467.69 to 465.69, which is a traced reading
    # moving because of a deduction pass that is supposed to leave traced
    # readings alone (tests/test_hal_light_title pins those five peaks).
    got = ct.fill_under(hs, hp, cs, cp, islands=False)      # fills hp in place
    if not got:
        return {}
    notes.append(f"{hidden}: {len(got)} columns read from under {cover} where "
                 f"the page paints {cover} over it and the two coincide — "
                 f"deduced, not traced")
    return {hidden: set(int(c) for c in got)}


# The rate pen is painted FIRST: the legend runs Slurry Rate, Treating
# Pressure, Backside Pressure, Slurry Proppant Concentration, Bottom-Hole
# Proppant Concentration, and each is drawn over the ones before it. Through
# the pad the rate is at zero on the floor, and so are both concentrations,
# drawn over it — on 01242 p267 the green pen is not in the picture at all
# through the whole pad, and Slurry Rate came out half empty where the page
# reads zero (Carmine, #73/#74/#107). It is the same occlusion _deduce_conc
# deduces for the conc pair, and the same deduction: curve_trace.fill_under,
# whose walk past a hidden curve's drawn span runs only along a cover that
# lies ON the floor, from an edge of the hidden curve that is on the floor
# itself, so it can only ever put the rate at zero where a conc pen sits on
# zero over it. The concentrations are the only covers asked; the pressure
# pen also crosses the rate, but never rests on the floor through a pad.
_RATE_COVERS = ("BH Prop Conc", "Slurry Prop Conc")


def _deduce_rate(traced, notes):
    """Slurry Rate from under the concentration pens at the floor.
    -> {"Slurry Rate": set of deduced columns} or {}."""
    hidden = "Slurry Rate"
    if hidden not in traced:
        return {}
    hs, hp = traced[hidden][0], traced[hidden][1]
    got, over = set(), []
    for cover in _RATE_COVERS:
        if cover not in traced:
            continue
        cs, cp = traced[cover][0], traced[cover][1]
        cols = ct.fill_under(hs, hp, cs, cp, islands=False)   # fills hp in place
        if cols:
            got.update(int(c) for c in cols)
            over.append(cover)
    if not got:
        return {}
    notes.append(f"{hidden}: {len(got)} columns read from under "
                 f"{' and '.join(over)} where the page paints them over it "
                 f"and the two coincide — deduced, not traced")
    return {hidden: got}


def extract_image(img, sample_sec=1.0):
    """-> (samples, channels, info) from the treatment-plot image."""
    img = np.asarray(img).astype(int)
    box = _frame_bbox(img)
    if box is None:
        raise ValueError("hal1: no frame")
    x0, y0, x1, y1 = box
    tcal = ar.time_calibration_ex(img, x0, x1, y1)
    if tcal is None:
        raise ValueError("hal1: time axis unreadable")
    ta, tb, axis_kind = tcal
    t_start = ta + tb * x0
    n = int((ta + tb * x1) - t_start)
    if not (120 < n < 100000):
        raise ValueError(f"hal1: implausible duration {n}s")

    fits = {
        "rate": ar.fit_ticks(
            [(v, y) for v, y, _ in _ocr_column(img, 0, x0, y0, y1)],
            min_inliers=4),
        "conc": ar.fit_ticks(
            [(v, y) for v, y, _ in _ocr_column(img, x0 + 2, x0 + 120, y0, y1)],
            min_inliers=4),
        "press": ar.fit_ticks(
            [(v, y) for v, y, _ in _ocr_column(img, x1 + 3, img.shape[1],
                                               y0, y1)],
            min_inliers=4),
    }

    masks = ar.hue_masks(img)
    g, b = img[..., 1], img[..., 2]
    samples = np.arange(int(n / sample_sec)) * sample_sec
    channels, notes = [], []
    # Trace every series FIRST, so the concentration pair can be compared
    # column by column before any of it is turned into readings — which is
    # what says which of the two the page paints over the other. See
    # _deduce_conc.
    traced, tips, junks = {}, {}, {}
    for label, unit, axis, mask_fn in SERIES:
        cal = fits.get(axis)
        mask = mask_fn(masks, g, b)
        if mask is None or not mask.any():
            continue
        if cal is None:
            notes.append(f"{label}: axis unreadable")
            continue
        sub = mask[y0:y1, x0:x1].copy()
        junk = _furniture_cols(sub)
        if junk.any():
            sub[:, junk] = False
        cov = float(sub.any(axis=0).mean())
        if cov < 0.05:
            continue
        py = _clean_track(sub, ar.curve_positions(sub, bracketed=True))
        _drop_lone_dots(py, sub)
        traced[label] = (sub, py, cov)
        tips[label] = _turn_tips(sub, py)
        junks[label] = junk
    # The chocolate's fall to zero and its floor stretch, read once every
    # pen is traced: the stretch ends where the BH pen, painted over it,
    # comes down onto the floor too (see _fall_to_floor).
    _choc = "Slurry Prop Conc"
    if _choc in traced:
        dark = _slurry_conc_dark(masks, g, b)
        if dark is not None:
            sub, py, cov = traced[_choc]
            warm = dark
            for fam in ("red", "orange"):
                if masks.get(fam) is not None:
                    warm = warm | masks[fam]
            dark = dark[y0:y1, x0:x1].copy()
            warm = warm[y0:y1, x0:x1].copy()
            if junks[_choc].any():
                dark[:, junks[_choc]] = False
                warm[:, junks[_choc]] = False
            cover = traced.get("BH Prop Conc")
            if _fall_to_floor(sub, py, dark, warm,
                              None if cover is None else cover[1]):
                traced[_choc] = (sub, py, float(sub.any(axis=0).mean()))
                tips[_choc] = _turn_tips(sub, py)
    deduced_cols = _deduce_conc(traced, notes)
    for k, v in _deduce_rate(traced, notes).items():
        deduced_cols.setdefault(k, set()).update(v)
    for label, unit, axis, mask_fn in SERIES:
        if label not in traced:
            continue
        a, bb, ntick = fits[axis]
        sub, py_local, cov = traced[label]
        n_cols = sub.shape[1]
        py = py_local + y0
        vals = a + bb * py
        t_cols = (ta + tb * (np.arange(n_cols) + x0)) - t_start
        if np.isfinite(vals).sum() < 50:
            continue
        # No ink means no reading: np.interp with no left/right clamps to the
        # edge value, so every gap and both tails carried a flat invented line.
        # ct.resample blanks them instead (see curve_trace.resample).
        # Each turn the column's one reading could not hold goes in beside
        # it, a fraction of a column early or late (see _turn_tips), and ON a
        # sample: between two samples the resample would shave the top off
        # the very turn it is there to keep.
        t_in, v_in = t_cols, vals
        if tips.get(label):
            step = float(tb)
            t_in = np.concatenate([t_cols, [
                np.round((t_cols[c] + side * TIP_OFFSET * step) / sample_sec)
                * sample_sec for c, _r, side in tips[label]]])
            v_in = np.concatenate([vals, [a + bb * (r + y0)
                                          for _c, r, _s in tips[label]]])
        v = ct.resample(samples, t_in, v_in)
        # This channel's axis read AT the plot frame's top and bottom edges —
        # the same two rows geom's v0/v1 quote. Ghost stretches the page
        # between those edges, so a curve drawn against this pair lands on its
        # own ink; drawn against the tick range alone it sits a constant
        # fraction of the plot away, because the outermost tick is not the
        # frame. Both ends must come off the SAME rows as v0/v1.
        ch = {"key": label.lower().replace(" ", "-"),
              "label": label, "unit": unit, "color": "",
              "values": v, "ticks": ntick, "coverage": cov,
              "axis_frame": (float(a + bb * y0), float(a + bb * y1))}
        # Which samples were deduced from under a covering curve rather than
        # traced from this channel's own ink, on the same grid as `values`.
        # The column forced the reading, but the page never drew it, so it
        # travels labelled and the Lab draws it differently instead of letting
        # it pass for ink. Resampled with the values so the two cannot drift.
        _cols = deduced_cols.get(label)
        if _cols:
            _flag = np.zeros(n_cols, dtype=float)
            _flag[np.fromiter(sorted(_cols), dtype=int)] = 1.0
            ch["deduced"] = np.nan_to_num(
                ct.resample(samples, t_cols, _flag)) >= 0.5
        # An axis that cannot be this channel's own axis is normally a refusal
        # — a dropped channel is visible in the Lab, a wrong one is not — and
        # step1 does refuse. Hal-1 only WARNS, deliberately.
        #
        # It warned constantly, because the concentration tick fit was
        # systematically ~110 kg/m3 low on the common render: 885 channels
        # across 30 of 40 documents (12.5%) failed the floor test, 715 of them
        # sharing the identical frame (1381.4, -111.2). That was never the
        # OCR's fault. _ocr_column was reading the whole page height and taking
        # the time labels under the chart for ticks; cut the strip to the plot
        # and the fits land on the printed axis. Over 140 treatment plots on
        # three wells the concentration frame now reads 0.46..0.62 at the
        # bottom rule and 1500.0..1500.2 at the top, against a printed 0..1500,
        # where before it was out by up to 151; pressure and rate agree to
        # 0.05 MPa and 0.012 m3/min on every page. Every one of the 50 axis
        # warnings those files used to raise is gone, so a warning here now
        # means something and is worth reading.
        bad = impossible_axis(ch)
        if bad:
            notes.append(bad)
            ch["axis_suspect"] = True
        channels.append(ch)
    if not channels:
        raise ValueError("hal1: no channel calibrated; " + "; ".join(notes[:3]))
    info = {"plot": box, "t0_seconds": float(t_start),
            "duration_s": int(n), "notes": notes,
            # what the time axis was printed in, and the date printed beside
            # it — everything hal1_tables.chart_datetime needs to turn this
            # chart's own origin into a wall clock.
            "axis_kind": axis_kind,
            "start_date": axis_caption_date(img, x0, x1, y1)}
    return samples, channels, info


def _turned_geom(info, width, height, matrix):
    """Chart geometry for an image read through np.rot90(img, -1), in step1's
    convention: elapsed second e sits at page coord (e - ta) / tb along `axis`,
    and v0/v1 are the frame's top and bottom across it, on the unrotated page.

    The turn sends a stored pixel (col, row) to (height - row, col), and the
    page's image matrix takes the stored image's unit square to the page. Time
    runs along whichever side of the page that lands on: up the page for the
    sideways filings, but the matrix decides rather than an assumption.
    """
    box = info.get("plot")
    dur = float(info.get("duration_s") or 0)
    if not box or dur <= 0:
        return None
    x0, y0, x1, y1 = box

    def on_page(x, y):
        return fitz.Point(y / float(width), (height - x) / float(height)) * matrix
    origin, later, below = on_page(x0, y0), on_page(x1, y0), on_page(x0, y1)
    axis = "y" if abs(later.y - origin.y) > abs(later.x - origin.x) else "x"
    start, end = (origin.y, later.y) if axis == "y" else (origin.x, later.x)
    if abs(end - start) < 1e-6:
        return None
    tb = dur / (end - start)
    v0, v1 = (origin.x, below.x) if axis == "y" else (origin.y, below.y)
    return {"axis": axis, "ta": float(-tb * start), "tb": float(tb),
            "v0": float(v0), "v1": float(v1)}


def extract_page(page, sample_sec=1.0):
    """-> (meta, samples, channels, info)"""
    doc = page.parent
    im = max((im for im in page.get_images(full=True)
              if im[2] >= 500 and im[3] >= 400),
             key=lambda im: im[2] * im[3])
    pix = fitz.Pixmap(doc, im[0])
    if pix.colorspace is None:
        raise ValueError("hal1: mask image")
    if pix.alpha or pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
        pix.height, pix.width, 3)
    # A whole class of these filings renders the plot SIDEWAYS: the same
    # matplotlib chart turned 90 degrees, so "Pump Time" runs down the page
    # and the value axes run across it. Everything below the frame — the tick
    # ladders, the time calibration, the series masks — is written for time
    # along x, and on a turned page the time axis simply is not where it
    # looks.
    #
    # The orientation is not guessed at. A page that is the right way up
    # reads on the first try and never reaches the rotation, so nothing that
    # works today can change; a turned one fails to find a time axis, which
    # is the evidence, and is then turned clockwise and read again.
    rotated = False
    try:
        samples, channels, info = extract_image(img, sample_sec)
    except ValueError as e:
        if "time axis" not in str(e):
            raise
        samples, channels, info = extract_image(np.rot90(img, -1), sample_sec)
        rotated = True
    # Chart geometry in PAGE units, so the Lab can lay the source page behind
    # the curves. Everything above works in IMAGE pixels; the page embeds that
    # image at a known rect, which makes the conversion a plain scale +
    # offset — exactly step1's raster case, so it uses step1's converter and
    # inherits its convention (ta relative to the STAGE start, v0/v1 the
    # frame's top and bottom in mupdf y-down page units).
    # A turned page's frame is in the turned image's pixels, and _turned_geom
    # carries it back through the turn; without geometry the Lab can only show
    # the sheet as printed, sideways under an upright graph.
    try:
        r, m = page.get_image_rects(im[0], transform=True)[0]
        if rotated:
            info["geom"] = _turned_geom(info, pix.width, pix.height, m)
        elif r.width > 1 and r.height > 1:
            info["geom"] = _page_geom(info, pix.width / r.width,
                                      pix.height / r.height, r.x0, r.y0)
    except Exception:
        pass
    return page_meta(page), samples, channels, info
