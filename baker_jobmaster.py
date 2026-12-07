"""Baker Hughes JobMaster charts (BAKER-1 in Carmine's alias table).

The 2015 Baker Hughes filings (00065, 00066) close with a JobMaster chart
book: "Baker Hughes JobMaster Program Version 4.xx" in the banner, Job
Number / Customer / Well Name under it, "Job Start: <weekday>, <Month> <d>,
<yyyy>" in the footer, and two vector charts per stage —

  * a treatment chart titled "<customer> - <well id> - ... - Frac #N":
    WH Press, Comb Rate, WH Density, Density at Perfs, N2 Std Rate
  * a "Chemical Additives" chart over the same minutes: one pen per additive
    (00065 p56; p92 is the whole job's)

— then the same pair again for the whole job ("... - All Fracs", or the
title with no stage at all). Every chart plots "Elapsed Time (min)" from the
job's start: Frac #2 is drawn at 60-90 min, not from zero.

There is no legend. Each value axis is a column of tick labels printed in its
pen's colour, with the pen's name and unit beside it, turned on its side, in
the same colour. An axis can carry two or three pens: their titles stack
outward of the one tick column — the column takes the colour of the first,
and a title that will not fit beside it goes to a second title column
further out ("N2 Std Rate" shares the density axis on 00065 p55). So a pen is
paired with its axis by colour first and by position second.

The book prints the job's start DATE and no clock (Carmine, #666, #719: "No
extractable data" on both books). A chart is left unclocked, and says so,
rather than given a time the page does not print; where a time is printed
after the date it is used. The DAY is the book's own: its Fracture Summary
prints each zone's Pump Start date, and the chart footer's "Job Start" is a
day later than that on both books seen (see summary_dates). The footer's
date is used only where the book prints no summary.

Chemical charts are emitted the way STEP's and Trican's are: a series of
their own, source "... chemical chart", title "... (chemical)", under the
stage of the treatment chart that plots the same minutes. The whole-job
charts re-plot every stage end to end; like Trican's CONTINUOUS pages they
are never exported as a stage when the stage charts are there.
"""
import datetime
import re

import fitz
import numpy as np

from frac_core import PageMeta, _resample

SOURCE = "Baker Hughes JobMaster chart"
CHEM_SOURCE = "Baker Hughes JobMaster chemical chart"

_BANNER = re.compile(r"JobMaster\s+Program\s+Version", re.I)
_BANNERED = re.compile(r"\bBaker\s+Hughes\s+JobMaster\s+Program", re.I)
_FOOTER = re.compile(r"^\s*Baker\s+Hughes\s*$", re.I | re.M)
_ELAPSED = re.compile(r"Elapsed\s+Time", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"])}
# "Job Start:  Thursday, <Month> <d>, <yyyy>" — and a clock after it, if a
# build ever prints one ("..., 2015 19:45" / "7:45 PM")
_START = re.compile(r"Job\s+Start:\s*(?:[A-Za-z]+,\s*)?([A-Za-z]+)\.?\s+(\d{1,2}),?\s+(\d{4})"
                    r"(?:[ ,]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?)?")
_NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+")
# the stage token at the end of a treatment chart's title: "... - Frac #1"
_STAGE = re.compile(r"\b(?:Frac|Stage|Zone|Interval)\s*#?\s*(\d{1,3}[A-Za-z]?)\b\s*"
                    r"([A-Za-z][A-Za-z0-9 .]{0,30})?\s*$", re.I)
_WHOLE = re.compile(r"\bAll\s+(?:Fracs|Stages|Zones|Intervals)\b", re.I)
_CHEM = re.compile(r"\bChemical|\bAdditive", re.I)
# a well id in the title: NTS ("200/A-001-B/094-C-01/00") or DLS
_UWI = re.compile(r"\b\d{3}/[A-D][-/]\d{3}[-/][A-L][-/]\d{3}[-/][A-P][-/]\d{2}(?:/\d{2})?"
                  r"|\b\d{3}/\d{2}-\d{2}-\d{3}-\d{2}W\d(?:/\d{2})?")

# The gridlines' grey. A pen in this colour could not be told from the grid.
_GRID = (0.5, 0.5, 0.5)
# Two inks are one colour within this (the title's #008000 is the stroke's
# 0.502 green, rounded)
_SAME = 0.06


def detect(page, text=None):
    """Is this a Baker Hughes JobMaster chart page? From the text alone: the
    JobMaster banner under the vendor's name — "Baker Hughes JobMaster
    Program Version", or the banner with "Baker Hughes" as a line of its own
    (the footer) — and an elapsed-time axis. BJ's own JobMaster books (bj1)
    print the banner without the name and a "BJ Services" footer."""
    t = page.get_text() if text is None else text
    if not (_BANNER.search(t) and _ELAPSED.search(t)):
        return False
    return bool(_BANNERED.search(t) or _FOOTER.search(t))


def _rgb(c):
    try:
        c = int(c)
    except (TypeError, ValueError):
        return (0.0, 0.0, 0.0)
    return tuple(round(((c >> sh) & 255) / 255.0, 2) for sh in (16, 8, 0))


def _same(a, b, tol=_SAME):
    return max(abs(x - y) for x, y in zip(a, b)) <= tol


def _black(c):
    return max(c) < 0.25


def _spans(page):
    """Text pieces in the frame the viewer shows: one entry per run of one
    colour on one line, so a title and its unit stay one string."""
    M = page.rotation_matrix if page.rotation else None
    R = fitz.Matrix(M.a, M.b, M.c, M.d, 0, 0) if M is not None else None
    out = []
    for b in page.get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            d = fitz.Point(line.get("dir", (1.0, 0.0)))
            if R is not None:
                d = d * R
            runs = []
            for s in line["spans"]:
                c = _rgb(s.get("color", 0))
                if runs and _same(runs[-1][1], c, 0.01):
                    runs[-1][0].append(s)
                else:
                    runs.append(([s], c))
            for ss, c in runs:
                t = "".join(s["text"] for s in ss).replace("\xad", "-").strip()
                if not t:
                    continue
                r = fitz.Rect(ss[0]["bbox"])
                for s in ss[1:]:
                    r |= fitz.Rect(s["bbox"])
                if M is not None:
                    r = (r * M).normalize()
                out.append({"t": t, "x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1,
                            "cx": (r.x0 + r.x1) / 2, "cy": (r.y0 + r.y1) / 2,
                            "color": c, "size": max(s["size"] for s in ss),
                            "upright": abs(d.x) >= abs(d.y)})
    return out


def _segments(page):
    """Every stroked straight segment -> [(colour, x1, y1, x2, y2)], upright,
    and the white-filled boxes wider than a third of the page (the plot's
    background, a fallback for its frame)."""
    M = page.rotation_matrix if page.rotation else None
    out, fills = [], []
    for d in page.get_drawings():
        f = d.get("fill")
        if f is not None and min(f[:3]) > 0.97 and d["rect"].width > page.rect.width / 3:
            r = fitz.Rect(d["rect"])
            fills.append((r * M).normalize() if M is not None else r)
        c = d.get("color")
        if c is None or d.get("type") not in ("s", "fs"):
            continue
        c = tuple(round(float(v), 2) for v in c[:3])
        for it in d["items"]:
            if it[0] == "l":
                p, q = it[1], it[2]
            elif it[0] == "c":
                p, q = it[1], it[4]
            else:
                continue
            if M is not None:
                p, q = p * M, q * M
            out.append((c, p.x, p.y, q.x, q.y))
    return out, fills


def _mins(sec):
    """Seconds as minutes for a note, without a "-0.0"."""
    m = round(sec / 60.0, 1)
    return f"{m + 0.0:.1f}"


def _fit(pairs):
    v = np.array([p[0] for p in pairs], float)
    x = np.array([p[1] for p in pairs], float)
    A = np.vstack([np.ones_like(x), x]).T
    (a, b), *_ = np.linalg.lstsq(A, v, rcond=None)
    return float(a), float(b), float(np.max(np.abs(a + b * x - v)))


def _num(t):
    if not _NUM.fullmatch(t):
        return None
    try:
        return float(t.replace(",", ""))
    except ValueError:
        return None


def _time_axis(spans):
    """The "Elapsed Time (min)" caption's label row -> (a, b) with
    minutes = a + b * x, and the row's y."""
    cap = next((s for s in spans if s["upright"] and _ELAPSED.search(s["t"])), None)
    if cap is None:
        raise ValueError("no Elapsed Time axis")
    rows = {}
    for s in spans:
        v = _num(s["t"])
        if v is None or not s["upright"]:
            continue
        if cap["cy"] - 30 < s["cy"] < cap["cy"] - 2 and \
                cap["x0"] - 400 < s["cx"] < cap["x1"] + 400:
            key = next((k for k in rows if abs(k - s["cy"]) <= 2.5), None)
            rows.setdefault(s["cy"] if key is None else key, []).append((v, s))
    rows = [r for r in rows.values() if len({v for v, _s in r}) >= 2]
    if not rows:
        raise ValueError("elapsed-time labels not found")
    # the labels are the row nearest the caption — the value axes' "0"s
    # sit higher, each in its own column
    row = min(rows, key=lambda r: cap["cy"] - r[0][1]["cy"])
    a, b, res = _fit([(v, s["cx"]) for v, s in row])
    span = max(v for v, _s in row) - min(v for v, _s in row)
    if b <= 0 or res > 0.02 * span + 1e-9:
        raise ValueError("elapsed-time labels are not on one straight axis")
    return a, b, min(s["y0"] for _v, s in row)


def _ticks(segs):
    """Black horizontal tick marks -> [(y, x0, x1)]."""
    out = []
    for c, x1, y1, x2, y2 in segs:
        if _black(c) and abs(y1 - y2) < 0.01 and 2.5 <= abs(x2 - x1) <= 16:
            out.append((y1, min(x1, x2), max(x1, x2)))
    return out


def _columns(spans, below_y, ticks):
    """Value-axis tick-label columns -> [{x0, x1, cx, color, a, b, vals, ys}]
    with value = a + b * y.

    A label's box centre sits about a point above the tick it names (00065
    p55), which is a quarter of a percent of full scale on every reading.
    Each label is put on its own tick mark where one sits beside it, and the
    rest are moved by the same amount.
    """
    nums = []
    for s in spans:
        v = _num(s["t"])
        if v is None or not s["upright"] or s["cy"] >= below_y - 2:
            continue
        nums.append((v, s))
    snap = []
    for v, s in nums:
        best = None
        for y, x0, x1 in ticks:
            gap = max(x0 - s["x1"], s["x0"] - x1, 0.0)
            if abs(y - s["cy"]) <= 2.5 and gap <= 14:
                if best is None or abs(y - s["cy"]) < abs(best - s["cy"]):
                    best = y
        snap.append(best)
    offs = [y - s["cy"] for (v, s), y in zip(nums, snap) if y is not None]
    off = float(np.median(offs)) if offs else 0.0
    groups = []
    for (v, s), y in zip(nums, snap):
        y = s["cy"] + off if y is None else y
        g = next((g for g in groups if _same(g["color"], s["color"], 0.01)
                  and (abs(g["x0"] - s["x0"]) < 3 or abs(g["x1"] - s["x1"]) < 3)), None)
        if g is None:
            g = {"color": s["color"], "x0": s["x0"], "x1": s["x1"], "pts": []}
            groups.append(g)
        g["x0"], g["x1"] = min(g["x0"], s["x0"]), max(g["x1"], s["x1"])
        g["pts"].append((v, y))
    cols = []
    for g in groups:
        pts = g["pts"]
        vals = sorted({v for v, _y in pts})
        ys = [y for _v, y in pts]
        if len(vals) < 2 or max(ys) - min(ys) < 30:
            continue
        a, b, res = _fit(pts)
        span = vals[-1] - vals[0]
        if abs(b) < 1e-12 or res > 0.015 * span + 1e-9:
            continue
        cols.append({"x0": g["x0"], "x1": g["x1"], "cx": (g["x0"] + g["x1"]) / 2,
                     "color": g["color"], "a": a, "b": b, "vals": vals,
                     "ys": (min(ys), max(ys))})
    return cols


def _frame(segs, fills, tx, ty):
    """The plot frame (x0, y0, x1, y1): the smallest box of long black rules
    — a top and a bottom that run between the same two x, with a side
    standing at each end — around the time labels' x range and the value
    ticks' y range; else the white plot background; else None.

    Sides alone are not enough: a black pen's jump can run most of the
    axis's height, and as the "rightmost long line left of the labels" it
    became the frame's edge on 00066 p61 and moved the chart's window by
    two minutes.
    """
    (tx0, tx1), (ty0, ty1) = tx, ty
    horz, vert = [], []
    for c, x1, y1, x2, y2 in segs:
        if not _black(c):
            continue
        if abs(y1 - y2) < 0.01 and abs(x2 - x1) > 0.6 * (tx1 - tx0):
            horz.append((y1, min(x1, x2), max(x1, x2)))
        elif abs(x1 - x2) < 0.01 and abs(y2 - y1) > 0.6 * (ty1 - ty0):
            vert.append((x1, min(y1, y2), max(y1, y2)))

    def side(x, y0, y1):
        return any(abs(vx - x) <= 1.5 and vy0 <= y0 + 1.5 and vy1 >= y1 - 1.5
                   for vx, vy0, vy1 in vert)
    best = None
    for yt, a0, a1 in horz:
        if yt > ty0 + 3 or a0 > tx0 + 2 or a1 < tx1 - 2:
            continue
        for yb, b0, b1 in horz:
            if yb < ty1 - 3 or abs(b0 - a0) > 1.5 or abs(b1 - a1) > 1.5:
                continue
            if not (side(a0, yt, yb) and side(a1, yt, yb)):
                continue
            box = (a0, yt, a1, yb)
            if best is None or (a1 - a0) * (yb - yt) < \
                    (best[2] - best[0]) * (best[3] - best[1]):
                best = box
    if best is not None:
        return best
    for r in fills:
        if r.x0 <= tx0 + 2 and r.x1 >= tx1 - 2 and r.y0 <= ty0 + 3 and r.y1 >= ty1 - 3:
            return (r.x0, r.y0, r.x1, r.y1)
    return None


def _title(spans, frame_top):
    """The chart's own title: the largest upright line just above the frame."""
    cands = [s for s in spans if s["upright"] and frame_top - 30 < s["cy"] < frame_top + 1
             and s["size"] >= 9 and re.search(r"[A-Za-z]{3}", s["t"])]
    if not cands:
        return ""
    big = max(s["size"] for s in cands)
    cands = [s for s in cands if s["size"] >= big - 0.5]
    return min(cands, key=lambda s: frame_top - s["cy"])["t"]


def parse_title(title):
    """-> (kind, stage, label): kind "chemical", "treatment" or "whole";
    stage the printed stage ("1", "3 Re-frac") or ""; label the title's own
    words for it ("Frac #1"), or ""."""
    t = " ".join(str(title or "").split())
    if _CHEM.search(t):
        return "chemical", "", ""
    tail = t.rsplit(" - ", 1)[-1]
    m = _STAGE.search(tail) or _STAGE.search(t)
    if m and not _WHOLE.search(tail):
        n = m.group(1)
        n = str(int(n)) if n.isdigit() else n
        qual = " ".join((m.group(2) or "").split())
        return "treatment", (f"{n} {qual}" if qual else n), \
            " ".join(m.group(0).split())
    return "whole", "", ""


def parse_uwi(title):
    m = _UWI.search(str(title or "").replace("\xad", "-"))
    if not m:
        return ""
    u = re.sub(r"[^0-9A-Za-z]", "", m.group(0)).upper()
    # the event sequence ("/00") is printed on some titles, not all
    return u if re.search(r"/\d{2}$", m.group(0)) else u + "00"


def parse_start(text):
    """The footer's "Job Start:" -> (YYYY-mm-dd, seconds after midnight or
    None when the page prints no clock), or ("", None)."""
    m = _START.search(text or "")
    if not m:
        return "", None
    mon = _MONTHS.get(m.group(1)[:3].lower())
    if not mon:
        return "", None
    date = f"{int(m.group(3)):04d}-{mon:02d}-{int(m.group(2)):02d}"
    if m.group(4) is None:
        return date, None
    h, mi, se = int(m.group(4)), int(m.group(5)), int(m.group(6) or 0)
    ap = (m.group(7) or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59 or se > 59:
        return date, None
    return date, h * 3600 + mi * 60 + se


def _black_pen_ok(x1, y1, x2, y2, frame):
    """A black segment that is the frame, a gridline or a tick mark, not the
    black pen: axis-aligned and either long, or short and standing on the
    frame (the inner tick marks of the axes drawn at the frame's edges, and
    of the time axis along its top and bottom). A curve is drawn a point at
    a time, and where one of its vertical jumps starts at an edge it shares
    both ends with the segments either side, so dropping it loses nothing."""
    fx0, fy0, fx1, fy1 = frame
    if abs(y1 - y2) < 0.01:
        L = abs(x2 - x1)
        if L > 0.25 * (fx1 - fx0):
            return False
        lo, hi = min(x1, x2), max(x1, x2)
        if L >= 2.5 and (abs(lo - fx0) <= 1.6 or abs(hi - fx1) <= 1.6):
            return False
    elif abs(x1 - x2) < 0.01:
        L = abs(y2 - y1)
        if L > 0.25 * (fy1 - fy0):
            return abs(x1 - fx0) > 1.6 and abs(x1 - fx1) > 1.6
        lo, hi = min(y1, y2), max(y1, y2)
        if 2.5 <= L <= 13 and (abs(lo - fy0) <= 1.6 or abs(hi - fy1) <= 1.6):
            return False
    return True


def _columns_of(x, y):
    """A pen's vertices (in the order stroked) -> the same in x order, and
    the pixel columns that hold three or more of them: [(first, end, next
    column's x)].

    JobMaster draws a pen a pixel column at a time, and where the data moves
    within one column it strokes the whole excursion up and down that column
    before going on: 00066 p60 climbs to a pressure spike and falls back at
    one x. All of those vertices share an instant, and resampling keeps an
    instant's arriving and leaving levels only, so the top of the spike — the
    peak of the column — was lost (_retime puts it back on the time axis).
    A column of two is a plain step and stays one instant."""
    if len(x) == 0:
        return x, y, []
    keep = np.ones(len(x), bool)
    keep[1:] = (np.abs(np.diff(x)) > 1e-6) | (np.abs(np.diff(y)) > 1e-6)
    x, y = x[keep], y[keep]
    xr = np.round(x, 3)
    o = np.argsort(xr, kind="stable")
    x, y, xr = x[o], y[o], xr[o]
    starts = np.flatnonzero(np.r_[True, xr[1:] != xr[:-1]])
    ends = np.r_[starts[1:], len(x)]
    nxt = np.r_[xr[starts][1:], np.nan]
    if len(starts) > 1:
        nxt[-1] = xr[starts][-1] + float(np.median(np.diff(xr[starts])))
    else:
        nxt[-1] = xr[starts][-1] + 1.0
    groups = [(int(a), int(b), float(n)) for a, b, n in zip(starts, ends, nxt) if b - a >= 3]
    return x, y, groups


def _retime(t, groups, t_lo, sec):
    """Each many-vertex column's vertices, in stroke order, onto successive
    sample instants from the column's own — so every level the pen reached
    in that column is a sample — or, where the column is too narrow for that,
    spread over the first half of it. (t, groups' next-column x already in
    seconds.)"""
    t = t.copy()
    for a, b, t_next in groups:
        k = b - a
        first = t_lo + np.ceil((t[a] - t_lo) / sec - 1e-9) * sec
        if first + (k - 1) * sec < t_next - 0.5 * sec:
            t[a:b] = first + sec * np.arange(k)
        else:
            t[a:b] = t[a] + 0.5 * (t_next - t[a]) * np.arange(k) / (k - 1)
    return t


def _pair(titles, cols, mid_x):
    """Each axis title -> its tick column: on the plot side of the title, the
    column printed in the title's colour, else the nearest."""
    out = {}
    for s in titles:
        left = s["cx"] < mid_x
        inner = [c for c in cols if (c["cx"] < mid_x) == left and
                 (c["x0"] >= s["x1"] - 2 if left else c["x1"] <= s["x0"] + 2)]
        if not inner:
            continue

        def gap(c):
            return c["x0"] - s["x1"] if left else s["x0"] - c["x1"]
        same = [c for c in inner if _same(c["color"], s["color"])]
        out[s["t"]] = min(same or inner, key=gap)
    return out


def extract_page(page, sample_sec=1.0):
    """One JobMaster chart page -> dict(meta, samples, data, units, geom,
    scales, frames, kind, label, t0_s, window_s, source): t0_s is where
    sample 0 sits on the job's elapsed axis, window_s the frame's two sides
    on it, both in seconds."""
    spans = _spans(page)
    text = "\n".join(s["t"] for s in spans)
    ta, tb, time_y = _time_axis(spans)
    segs, fills = _segments(page)
    cols = _columns(spans, time_y, _ticks(segs))
    if not cols:
        raise ValueError("no value axis with readable tick labels")
    tlab = [s for s in spans if s["upright"] and _num(s["t"]) is not None
            and abs(s["y0"] - time_y) < 2.5]
    tx = (min(s["cx"] for s in tlab), max(s["cx"] for s in tlab))
    ty = (min(c["ys"][0] for c in cols), max(c["ys"][1] for c in cols))
    frame = _frame(segs, fills, tx, ty)
    if frame is None:
        raise ValueError("no plot frame found")
    fx0, fy0, fx1, fy1 = frame
    mid_x = (fx0 + fx1) / 2

    title = _title(spans, fy0)
    kind, stage, label = parse_title(title)

    # axis titles: turned on their side, a name and a unit, beside the frame
    titles = [s for s in spans if not s["upright"] and sum(ch.isalpha() for ch in s["t"]) >= 2
              and (s["x1"] <= fx0 + 1 or s["x0"] >= fx1 - 1)
              and fy0 - 20 <= s["cy"] <= fy1 + 20]
    axis_of = _pair(titles, cols, mid_x)
    meta = PageMeta()
    warnings = []
    # a pen is found by its title's colour; two titles in one colour, or one
    # in the grid's grey, cannot be told apart on the page
    pens = {}
    for s in titles:
        if s["t"] not in axis_of:
            warnings.append(f"{s['t']}: no tick column beside its title — not read")
            continue
        if _same(s["color"], _GRID, 0.02) or \
                sum(_same(o["color"], s["color"]) for o in titles) > 1:
            warnings.append(f"{s['t']}: its colour is shared on the page, so its "
                            f"line cannot be told apart — not read")
            continue
        pens[s["t"]] = (s["color"], axis_of[s["t"]])
    if not pens:
        raise ValueError("no pen paired with an axis")

    tol = 0.6
    series, units, scales, frames, offscale = {}, {}, {}, {}, {}
    for name, (color, col) in pens.items():
        black = _black(color)
        xs, ys = [], []
        for c, x1, y1, x2, y2 in segs:
            if not _same(c, color):
                continue
            if black and not _black_pen_ok(x1, y1, x2, y2, frame):
                continue
            xs += [x1, x2]
            ys += [y1, y2]
        if len(xs) < 20:
            warnings.append(f"{name}: no line drawn in its colour")
            continue
        x = np.asarray(xs, float)
        y = np.asarray(ys, float)
        keep = (x >= fx0 - tol) & (x <= fx1 + tol)
        x, y = x[keep], y[keep]
        if len(x) < 20:
            warnings.append(f"{name}: its line is outside the plot")
            continue
        x, y, groups = _columns_of(x, y)
        v = col["a"] + col["b"] * y
        # above or below the frame the page clips the pen away: the value is
        # off the printed axis, and is left blank rather than read as the
        # axis' end (the way STEP leaves a curve off the top of its axis, #97)
        off = (y < fy0 - tol) | (y > fy1 + tol)
        v[off] = np.nan
        t = (ta + tb * x) * 60.0
        groups = [(a, b, (ta + tb * xn) * 60.0) for a, b, xn in groups]
        mn = re.match(r"(.+?)\s*\(([^)]*)\)\s*$", name)
        lab = mn.group(1).strip() if mn else name
        if lab in series:
            continue
        series[lab] = (t, v, groups)
        units[lab] = mn.group(2).strip() if mn else ""
        scales[lab] = (float(col["vals"][0]), float(col["vals"][-1]))
        frames[lab] = (col["a"] + col["b"] * fy0, col["a"] + col["b"] * fy1)
        if off.any():
            offscale[lab] = True
    if not series:
        raise ValueError("no pen line found")

    t_lo = min(float(np.min(t)) for t, _v, _g in series.values())
    t_hi = max(float(np.max(t)) for t, _v, _g in series.values())
    span = t_hi - t_lo
    if not (60.0 <= span <= 7 * 86400):
        raise ValueError(f"implausible chart length {span / 60:.1f} min")
    n = int(span / sample_sec) + 1
    samples = np.arange(n) * float(sample_sec)
    data = {}
    for lab, (t, v, groups) in series.items():
        t = _retime(t, groups, t_lo, float(sample_sec))
        order = np.argsort(t, kind="stable")
        data[lab] = _resample(t[order] - t_lo, v[order], samples)
        if lab in offscale:
            own = (samples >= t.min() - t_lo) & (samples <= t.max() - t_lo)
            gone = int(np.sum(~np.isfinite(data[lab]) & own))
            if gone:
                warnings.append(f"{lab} runs off its printed axis on the page for "
                                f"about {gone * sample_sec / 60:.1f} min; those "
                                f"samples are left blank")

    date, clock = parse_start(text)
    meta.uwi = parse_uwi(title)
    meta.stage = stage
    meta.title = (f"{label} (chemical)" if kind == "chemical" and label
                  else label or ("Whole job (continuous)" if kind == "whole"
                                 else title[:60]))
    meta.duration_min = n * sample_sec / 60.0
    if clock is not None and date:
        at = datetime.datetime.fromisoformat(date) + \
            datetime.timedelta(seconds=clock + t_lo)
        meta.date = at.strftime("%Y-%m-%d")
        meta.start_time = at.strftime("%H:%M:%S")
        meta.clock_chart = True
        warnings.append(f"clock: the footer's Job Start plus the {_mins(t_lo)} "
                        f"elapsed minutes where this chart opens")
    else:
        meta.date = date
        meta.start_time = "00:00:00"
        warnings.append(
            ("date: the footer's Job Start, which prints a date and no clock, so "
             "no start time is given" if date else
             "no Job Start date on the page and no clock")
            + f"; this chart opens {_mins(t_lo)} min into the job on its "
              f"Elapsed Time axis")
    meta.warnings = warnings
    geom = {"axis": "x", "ta": float(ta * 60.0 - t_lo), "tb": float(tb * 60.0),
            "v0": float(fy0), "v1": float(fy1)}
    return {"meta": meta, "samples": samples, "data": data, "units": units,
            "geom": geom, "scales": scales, "frames": frames, "kind": kind,
            "label": label, "t0_s": t_lo,
            "window_s": ((ta + tb * fx0) * 60.0, (ta + tb * fx1) * 60.0),
            "source": CHEM_SOURCE if kind == "chemical" else SOURCE}


def result_extra(got):
    """What pipeline keeps on the series beside the standard fields: where
    sample 0 sits on the printed elapsed axis (as STEP's axis_t0_s), and the
    chart's kind and window for follow()."""
    return {"axis_t0_s": float(got["t0_s"]),
            "_baker": {"kind": got["kind"], "label": got["label"],
                       "window": tuple(got["window_s"])}}


def _rate_channel(r):
    try:
        import aliases
    except Exception:
        return None
    for k in r.get("data") or {}:
        if aliases.canon(k) == "Slurry Rate":
            return k
    return None


_SUMMARY = re.compile(r"Fracture (?:Through Coil )?Summary", re.I)
_ZONE = re.compile(r"#(\d+)\s+Zone")
_PUMP_START = re.compile(r"Pump Start Time\s+(\d{4})-([A-Za-z]{3})-(\d{1,2})")


def summary_dates(doc):
    """The book's own frac day for each zone -> {zone number: YYYY-mm-dd}.

    The chart footer's "Job Start" is not the day the zone was fracked: on
    both JobMaster books on hand it is the day AFTER the frac day their own
    Fracture Summary and chronology give (00065: the summary's zones pump on
    Sep 16 from the evening, into Sep 17; the footer says Sep 17 for all).
    The summary prints, per "#N Zone", a "Pump Start Time <yyyy-Mon-dd hh:mm>"
    — that date is the stage's day."""
    out = {}
    if doc is None:
        return out
    for page in doc:
        text = page.get_text()
        if not _SUMMARY.search(text):
            continue
        rows = {}
        for w in page.get_text("words"):
            rows.setdefault(round(w[1] / 2), []).append(w)
        zone = None
        for k in sorted(rows):
            line = " ".join(w[4] for w in sorted(rows[k], key=lambda w: w[0]))
            m = _ZONE.search(line)
            if m:
                zone = int(m.group(1))
                continue
            m = _PUMP_START.search(line)
            if m and zone is not None and zone not in out:
                mon = _MONTHS.get(m.group(2).lower())
                if mon:
                    out[zone] = f"{int(m.group(1)):04d}-{mon:02d}-{int(m.group(3)):02d}"
    return out


def _frac_days(mine, doc, notes):
    """Each unclocked treatment chart dated from the book's Fracture Summary
    (see summary_dates): its own zone's day, or the day of the zone nearest
    before it that prints one. The footer's date stands where the book has
    no summary."""
    days = summary_dates(doc)
    if not days:
        return
    moved = 0
    for r in mine:
        if r["_baker"]["kind"] not in ("treatment", "whole"):
            continue
        md = r["meta"]
        if md.get("clock_chart"):
            continue
        st = str(md.get("stage") or "")
        n = int(st) if st.isdigit() else None
        if n is not None and n in days:
            day, how = days[n], f"zone {n}'s Pump Start in the book's Fracture Summary"
        else:
            before = [z for z in days if n is not None and z < n]
            z = max(before) if before else min(days)
            day, how = days[z], f"the book's Fracture Summary (zone {z}, the nearest that prints one)"
        if day != md.get("date"):
            moved += 1
            md.setdefault("warnings", []).append(
                f"date: {day}, from {how}; the chart footer's Job Start says "
                f"{md.get('date') or 'nothing'}")
            md["date"] = day
    if moved:
        notes.append(f"{moved} Baker Hughes JobMaster chart(s) dated from the book's "
                     f"Fracture Summary, not the chart footer's Job Start (a day "
                     f"later on the books seen)")


def follow(results, notes, doc=None):
    """Document pass over the JobMaster charts, after every page is read.

    * Each chart is dated from the book's own Fracture Summary where it
      prints one (see _frac_days), before the chemical charts copy it.

    * A "Chemical Additives" chart takes the stage of the treatment chart
      that plots the same minutes (the page before it, in these books), and
      that chart's sample grid, so the two line up sample for sample.
    * A whole-job chart is not a stage. Where stage charts were read it is
      dropped and said so, with the pumping minutes on it that no stage chart
      carries; where none were it is the only copy and stays, named as the
      whole job (as Trican's CONTINUOUS charts are named).
    """
    mine = [r for r in results if r.get("type") == "series" and r.get("_baker")]
    if not mine:
        return
    _frac_days(mine, doc, notes)
    sec_of = {}
    for r in mine:
        s = r.get("samples")
        sec_of[id(r)] = float(s[1] - s[0]) if s is not None and len(s) > 1 else 1.0

    def same_window(a, b):
        (a0, a1), (b0, b1) = a["_baker"]["window"], b["_baker"]["window"]
        tol = max(30.0, 0.01 * max(a1 - a0, b1 - b0))
        return abs(a0 - b0) <= tol and abs(a1 - b1) <= tol

    treats = [r for r in mine if r["_baker"]["kind"] in ("treatment", "whole")]
    orphan = 0
    for r in mine:
        if r["_baker"]["kind"] != "chemical":
            continue
        cands = [t for t in treats if same_window(t, r)]
        if not cands:
            orphan += 1
            r["meta"].setdefault("warnings", []).append(
                "no treatment chart in this file plots the same minutes, so no "
                "stage is named for it")
            continue
        before = [t for t in cands if (t.get("page") or 0) <= (r.get("page") or 0)]
        tw = max(before, key=lambda t: t.get("page") or 0) if before else cands[0]
        twm = tw["meta"]
        r["_baker"]["kind"] = "whole" if tw["_baker"]["kind"] == "whole" else "chemical"
        md = r["meta"]
        md["stage"] = twm.get("stage", "")
        md["title"] = f"{twm.get('title') or 'Stage'} (chemical)"
        md["date"], md["start_time"] = twm.get("date", ""), twm.get("start_time", "")
        if twm.get("clock_chart"):
            md["clock_chart"] = True
        if twm.get("uwi") and not md.get("uwi"):
            md["uwi"] = twm["uwi"]
        # onto the treatment chart's samples: both are on one elapsed axis
        sec = sec_of[id(tw)]
        k = int(round((r["axis_t0_s"] - tw["axis_t0_s"]) / sec))
        n = len(tw["samples"])
        regrid = {}
        for lab, v in r["data"].items():
            v = np.asarray(v, float)
            out = np.full(n, np.nan)
            lo, hi = max(0, k), min(n, k + len(v))
            if hi > lo:
                out[lo:hi] = v[lo - k:hi - k]
            regrid[lab] = out
        r["data"] = regrid
        r["samples"] = np.array(tw["samples"], float)
        if r.get("geom"):
            r["geom"] = dict(r["geom"], ta=r["geom"]["ta"] + k * sec)
        r["axis_t0_s"] = tw["axis_t0_s"]
        md["duration_min"] = twm.get("duration_min", n * sec / 60.0)
        md.setdefault("warnings", []).append(
            f"stage and samples from the treatment chart on p{tw.get('page')}, "
            f"which plots the same elapsed minutes")
    if orphan:
        notes.append(f"{orphan} Baker Hughes JobMaster chemical chart(s) with no "
                     f"treatment chart over the same minutes — kept, with no stage")

    stages = [r for r in mine if r["_baker"]["kind"] == "treatment"]
    wholes = [r for r in mine if r["_baker"]["kind"] == "whole"]
    if wholes and stages:
        cover = [(r["axis_t0_s"], r["axis_t0_s"] + len(r["samples"]) * sec_of[id(r)])
                 for r in stages]
        said = []
        for r in wholes:
            if r.get("source") == CHEM_SOURCE:
                said.append((r, None))
                continue
            rk = _rate_channel(r)
            miss = None
            if rk is not None:
                v = np.asarray(r["data"][rk], float)
                t = r["axis_t0_s"] + np.asarray(r["samples"], float)
                pumping = np.isfinite(v) & (v > 0.1)
                on = np.zeros(len(t), bool)
                for a, b in cover:
                    on |= (t >= a) & (t <= b)
                miss = float(np.sum(pumping & ~on)) * sec_of[id(r)] / 60.0
            said.append((r, miss))
        gone = {id(r) for r, _m in said}
        results[:] = [x for x in results if id(x) not in gone]
        pages = ", ".join(f"p{r.get('page')}" for r, _m in said)
        miss = [m for _r, m in said if m is not None]
        extra = ("" if not miss else
                 " Every pumping minute on it is on a stage chart." if max(miss) < 1.0
                 else f" {max(miss):.0f} pumping min on it are on no stage chart.")
        notes.append(f"{len(said)} Baker Hughes JobMaster whole-job chart(s) not "
                     f"exported ({pages}): the job re-plotted end to end with no "
                     f"stage number, at a fraction of the stage charts' "
                     f"resolution.{extra}")
    elif wholes:
        for r in wholes:
            md = r["meta"]
            md["continuous"] = True
            md["stage"] = ""
            if r.get("source") == CHEM_SOURCE:
                md["title"] = "Whole job (continuous) (chemical)"
            else:
                md["title"] = "Whole job (continuous)"
    for r in mine:
        r.pop("_baker", None)
    if stages:
        unclocked = sum(1 for r in stages if not r["meta"].get("clock_chart"))
        notes.append(f"{len(stages)} Baker Hughes JobMaster stage chart(s) read on "
                     f"the job's Elapsed Time axis"
                     + (f"; {unclocked} of them dated from the footer's Job Start, "
                        f"which prints a date and no clock, so they are given no "
                        f"start time" if unclocked else ""))
