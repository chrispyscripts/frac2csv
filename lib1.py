"""Liberty Energy chart template (Lib-1 in Carmine's codes).

Rotated per-stage pages, one stage per page: each series has a COLORED
name span ("Treating Pressure (MPa)") and a matching colored tick row
(value along x). Time labels are date+HH:MM pairs along y, so absolute
time needs no midnight unwrapping. Structure is the Leucrotta family;
this template supplies Liberty's detection, metadata and time axis.
"""
import re
from collections import defaultdict

import fitz
import numpy as np

from frac_core import PageMeta, _resample
import aliases
import ocr_labels
import daily_ops
from leucrotta import _fit, _close, _spans as _text_spans

# Max seconds a time label may disagree with the gridline/frame-edge fit
# before that fit is rejected. Labels are minute-rounded and their gridline
# spacing is uneven by up to a minute, so this has to sit above 60.
FRAME_FIT_TOL = 75

# How far a clock label may sit from the gridline it names, as a fraction of
# the gridline spacing. A label in the body of the axis is centred on its line;
# the two outermost are clamped INWARD so their text stays on the sheet. See
# _time_axis for the measurement both bounds come from. Neither reaches the
# half-step at which a label would be nearer some other line.
GRID_SNAP_TOL = 0.2
EDGE_SNAP_TOL = 0.45

# How far past its plot's frame, along the value axis, a curve's ink may lie
# and still be read: a pen pinned to the frame is centred on it and is under
# two points wide.
FRAME_INK_SLACK = 2.0


# Liberty writes the stage token two ways: "Stage 13" on most filings and
# "STG 1" on the newer ones (01397/01398 title theirs "Upper Montney - STG 1").
# Only the spelling differs — same PRC/Chem Plot template underneath — so
# matching one and not the other cost those files every chart they had.
# The KEYWORD is case-insensitive; the capture groups that follow are not, on
# purpose — the second pattern below reads a trailing ALL-CAPS token as part of
# the stage name ("1A HRF"), so it cannot simply be given re.I. ARC's Alberta
# filings print "MIDDLE MONTNEY - STAGE 2" in caps and matched neither spelling,
# which left 32 of 56 charts on 00269 with no stage at all: they collapsed under
# one blank key and showed as a single "Stage ?" (#346).
_STAGE = r"(?i:Stage|STG)"

# The whole stage token as Liberty prints it, in one place: the module reads
# it and tests/test_lib1_refrac_letter.py asserts on it, and a second copy
# would drift the moment either changed.
_STAGE_TOKEN = (rf"{_STAGE}\s+((?:[A-Z]{{2,4}}\s+)?\d+[A-Za-z]?"
                r"(?:\s*-\s*[A-Z]{2,4})?(?:[ \t]*[A-Z]{2,4})?)\b()")


# The CHART's title, as against the report's page header. A Liberty sheet
# prints the stage twice: the report header across the top in small type
# ("<well> Stage N") and the chart's own title in large type ("<zone> - Stage
# N <tag>"). The header comes first in the text, so the stage was read off it
# and whatever the title adds was lost — and with it the difference between
# two charts of one stage: 00517 p181 (#844) and p163 (#843), 00521 p166
# (#835), 01409 p127 (#541) all lost their tag. Where the second chart's
# header ALSO says plain "Stage N" while its title says "Stage NA", both
# charts filed under "N" and fused into one, which is how 00519 p166 (#832)
# and 00521 p162 (#834) "did not get" their A charts at all.
#
# The title's whole tail after the number belongs to the name, as printed —
# spaced or not, capitals or words ("N <Two Words>", "N<TAG>"): on the title
# line there is nothing else for it to be. Words only, a short run of them,
# and at most a closing number ("Attempt 2"); a decimal ("N.1") or a long run
# is not a name and the bare token stands.
_TITLE_STAGE = re.compile(
    rf"{_STAGE}\s+((?:[A-Z]{{2,4}}\s+)?(\d+)[A-Za-z]?)(.*)$")
_TITLE_TAIL = re.compile(r"[ \t]*-?[ \t]*[A-Za-z][A-Za-z\-]*"
                         r"(?:[ \t]+[A-Za-z][A-Za-z\-]*)*(?:[ \t]+\d{1,2})?[ \t]*")
_TITLE_OF_N = re.compile(rf"{_STAGE}\s+[A-Za-z0-9][A-Za-z0-9\- ]*?\s+of\s+\d+",
                         re.I)
# A title that names no stage at all, only what the stage was — 00517 p147
# titles its stage "<zone> - <TAG WORDS>" under a header that says "Stage N"
# (#842). Read as a tag in the stage's place, and held to the shape of one:
# capitals only, as the module's other tags are ("HRF", "PW"), so ordinary
# words in a title can never become part of a stage name.
_TITLE_TAG = re.compile(r"[A-Z]{2,8}(?: [A-Z]{2,8}){0,2}")


def _attempt(part):
    """'II' / '2' -> 'Attempt 2' — Carmine's naming for a Part I/II chart."""
    roman = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}
    n = roman.get(part.lower()) or (int(part) if part.isdigit() else None)
    return f"Attempt {n}" if n else f"Attempt {part}"


def _text_lines(page):
    """[(size, text)] — each line the page prints, and how big.

    From the text layer, a line's size is its largest span's font size, and
    pieces of one line at one size are joined: 00523 p142 prints its title as
    "<zone> - Stage 7" and a separate "-HRF" run on the same baseline. From
    OCR (a page with no text of its own) the size is the height of the words'
    boxes in the render, which ranks lines the same way.
    """
    try:
        if len(page.get_text().strip()) > _OCR_TEXT_MIN:
            return _layer_lines(page)
        if ocr_labels.available():
            return _ocr_lines(page)
    except Exception:
        pass
    return []


def _layer_lines(page):
    pieces = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            size = round(max(s["size"] for s in spans), 1)
            # spans with a gap between them are words apart: PyMuPDF 1.28
            # (the build's) returns 00523 p142's "-HRF" run as a second span
            # of the title's line, where 1.26 gave it a line of its own, and
            # glued on with no space it read "7-HRF" instead of "7 -HRF"
            text = spans[0]["text"]
            for a, b in zip(spans, spans[1:]):
                gap = b["bbox"][0] - a["bbox"][2]
                text += (" " if gap > 0.2 * max(a["size"], b["size"]) else "") + b["text"]
            text = " ".join(text.split())
            dx, dy = line.get("dir", (1.0, 0.0))
            x0, y0, x1, y1 = line["bbox"]
            if abs(dx) >= abs(dy):
                sg = 1 if dx >= 0 else -1
                a0, a1, lo, hi = sorted((x0 * sg, x1 * sg)) + [y0, y1]
            else:
                sg = 1 if dy >= 0 else -1
                a0, a1, lo, hi = sorted((y0 * sg, y1 * sg)) + [x0, x1]
            pieces.append([size, (round(dx), round(dy)), a0, a1, lo, hi, text])
    pieces.sort(key=lambda p: p[2])
    lines = []
    for p in pieces:
        for q in lines:
            over = min(q[5], p[5]) - max(q[4], p[4])
            if q[0] == p[0] and q[1] == p[1] and \
                    over >= 0.5 * min(q[5] - q[4], p[5] - p[4]) and \
                    -1.0 <= p[2] - q[3] <= p[0]:
                q[3], q[6] = p[3], q[6] + " " + p[6]
                break
        else:
            lines.append(list(p))
    return [(q[0], q[6]) for q in lines]


def _ocr_lines(page):
    groups = defaultdict(list)
    for w in ocr_labels.words(page):
        if (w.get("text") or "").strip():
            groups[w["line"]].append(w)
    out = []
    for ws in groups.values():
        ws.sort(key=lambda w: w["i"])
        boxes = [w["rbox"] for w in ws]
        cx = [(b[0] + b[2]) / 2 for b in boxes]
        cy = [(b[1] + b[3]) / 2 for b in boxes]
        along_x = len(ws) < 2 or max(cx) - min(cx) >= max(cy) - min(cy)
        hs = sorted((b[3] - b[1]) if along_x else (b[2] - b[0]) for b in boxes)
        if len(ws) == 1:
            hs = [min(boxes[0][2] - boxes[0][0], boxes[0][3] - boxes[0][1])]
        out.append((round(hs[len(hs) // 2], 1),
                    " ".join(w["text"].strip() for w in ws)))
    return out


def _stage_from_title(lines, stage):
    """The stage as read off the whole page -> the chart title's name for it.

    Only ever ADDS to what was read: the title's suffix or prefix on the same
    stage number, or a tag the title prints in the stage's place. Where the
    header and the title disagree on the NUMBER, or the title is the "Stage N
    of M" form the page read already, the stage is left exactly as it was.
    The number keeps the form it was read in ("1" against a title's "01").
    """
    if not stage or not lines:
        return stage
    # the title is the BIGGEST text on the sheet — the header names a stage
    # too, and is exactly what must not be taken for it
    top = max(sz for sz, _ in lines)
    title = [ln for sz, ln in sorted(lines, key=lambda sl: -sl[0])
             if sz >= 0.8 * top]
    found = None
    for line in title:
        if _TITLE_OF_N.search(line):
            return stage
        found = _TITLE_STAGE.search(line)
        if found:
            break
    if found is None:
        for line in title:
            if " - " in line:
                tag = line.rsplit(" - ", 1)[1].strip()
                if _TITLE_TAG.fullmatch(tag):
                    return f"{stage} {tag}"
        return stage
    head, num, tail = found.group(1), found.group(2), found.group(3)
    read = re.search(r"\d+", stage)
    if read is None or int(read.group()) != int(num):
        return stage
    if not (_TITLE_TAIL.fullmatch(tail) and len(tail.split()) <= 4
            and len(tail.strip()) <= 30):
        tail = ""
    part = re.fullmatch(r"\s*Part\s+(\w+)\s*", tail, re.I)
    if part:
        tail = " " + _attempt(part.group(1))
    name = " ".join((head + tail).split())
    if not re.search(r"[A-Za-z]", name):
        return stage                       # the title adds nothing
    return name.replace(num, read.group(), 1)


# The company renamed. Filings before it print "Liberty Oilfield Services LLC"
# and nothing else identifies them, so requiring "Liberty Energy" left 85 chart
# pages on 00313 unread and the whole file reporting no extractable data
# (#372-#375, and the same across the ARC Liberty set). Same template either
# way — only the name on the sheet changed.
_LIBERTY = re.compile(r"Liberty\s+(?:Energy|Oilfield)", re.I)


# Below this many characters the page is drawing its labels rather than
# writing them, and every gate in this module has to be asked of the render.
_OCR_TEXT_MIN = 40


def _page_text(page):
    """The page's text, OCR'd when it has none of its own.

    00913 is 198 pages of Liberty charts — "ARCRES HZ DOE 16-15-080-15 Stage
    10", four chemical concentrations, the time axis printed 2022/04/28 01:36
    to 02:16 — and 195 of those pages carry NOT ONE readable character. detect
    fired on 0 of 198 while the chart sat there in saturated vector art, so
    the whole file reported "no extractable data".
    """
    t = page.get_text()
    if len(t.strip()) > _OCR_TEXT_MIN or not ocr_labels.available():
        return t
    try:
        return ocr_labels.page_text(page) or t
    except Exception:
        return t


def _outline_colour(page):
    """[(rect, int_rgb)] for the filled paths that DRAW the glyphs.

    A Liberty legend is keyed by colour exactly as an IFS one is — the series
    name is printed in its own curve's ink — and OCR returns words with no
    colour. An outlined glyph is a filled path that still carries the colour
    the text had, so the word's colour is the dominant fill inside its box.
    """
    out = []
    for d in page.get_drawings():
        c = d.get("fill") or d.get("color")
        if c is None:
            continue
        try:
            rgb = (int(round(c[0] * 255)) << 16 | int(round(c[1] * 255)) << 8
                   | int(round(c[2] * 255)))
        except Exception:
            continue
        out.append((fitz.Rect(d["rect"]), rgb))
    return out


def _black(c):
    """Near-black and grey-balanced counts as black. Black, here, is what
    tells the clock and the axis captions from a series' coloured ticks
    (`color == 0` throughout this module), and the 2026 Petronas sheets
    print it as #231F20 — the (35, 31, 32) "rich black" of a print
    workflow — so 00068 (#792, #793, #798) found no time labels on any of
    its 52 chart pages. A dark series colour is not grey: navy and maroon
    are far from balanced, and keep their colour."""
    if not c:
        return True
    r, g, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
    return max(r, g, b) <= 0x40 and max(r, g, b) - min(r, g, b) <= 0x18


def _spans(page):
    """Text spans, from the page or — when it has none — from OCR."""
    out = [dict(s, color=0) if s.get("color") and _black(s["color"]) else s
           for s in _text_spans(page)]
    if out or not ocr_labels.available():
        return out
    try:
        words = ocr_labels.words(page)
    except Exception:
        return out
    fills = _outline_colour(page)
    for w in words:
        t = (w.get("text") or "").strip()
        if not t:
            continue
        r = fitz.Rect(w["rect"])
        tally = defaultdict(int)
        for rect, rgb in fills:
            # CONTAINED in the word, not merely touching it. Legend entries
            # sit close together and a glyph from the neighbour overlaps the
            # box: sampling on intersection gave "CONC" of the green XE363
            # entry a RED colour and the red J475 entry a green one, which is
            # the difference between naming a channel and mislabelling it.
            inter = rect & r
            area = max(rect.width, 0.01) * max(rect.height, 0.01)
            iarea = max(inter.width, 0.0) * max(inter.height, 0.0)
            if iarea / area < 0.7:
                continue
            if rect.width > r.width or rect.height > r.height * 1.2:
                continue
            tally[rgb] += 1
        out.append({"t": t, "cx": (r.x0 + r.x1) / 2, "cy": (r.y0 + r.y1) / 2,
                    "color": (max(tally.items(), key=lambda kv: kv[1])[0]
                              if tally else 0),
                    "ocr": True, "rbox": w.get("rbox")})
    return out


# OCR mangles the superscript and the brackets: "(kg/m³)" comes back
# "(kg/m?)", "(L/m³)" as "{ Lim?)" or "(Lim". These are the only two units a
# Liberty chemical legend prints, so the repair is a lookup, not a guess.
def _fix_unit(txt):
    low = txt.lower()
    if "kg" in low:
        return "kg/m3"
    # A rate, before the L/m3 test — "m?/min" contains an m and no l, but
    # "(m?/min" from OCR is the same lost superscript that "kg/m?" has, and
    # it was reaching the legend verbatim.
    if "/min" in low:
        return "m3/min"
    if "l" in low and "m" in low:
        return "L/m3"
    return txt.strip("()[]{} ")


# OCR welds the end of the gridline onto the tick label beside it. 01004 p157
# prints 100/80/60/40/20/0 down its Treating Pressure axis and reads back
# "100.0", "80.00}", "60.00}", "40.00)", "20.00" and "oo" — while the four
# other axes on the same page read cleanly, which is why the page looked fine
# and silently carried no pressure at all. A fullmatch on a bare number kept
# two of the six. Two is not a ladder, the fit was refused, and the channel
# never reached the CSV: Carmine, "No Tr Pressure" (#713), on three
# consecutive stages of that file.
#
# One bracket class is dropped from the END and what remains must be the whole
# label. Nothing is added and nothing is inferred — "oo" is not a number and
# stays refused, because five ticks of six is already a ladder and inventing
# the sixth would be guessing at the one the page did not give us.
_TICK = re.compile(r"(-?[\d,]+(?:\.\d+)?)[)\]}|]*")


def _tick_num(text):
    """The value a tick label prints, or None when it is not a tick.

    '+ 0.0' normalises the charting tool's negative zero, which Liberty
    prints as '-0' on the zero tick of several axes.
    """
    m = _TICK.fullmatch(text)
    return float(m.group(1).replace(",", "")) + 0.0 if m else None


def _is_tick(text):
    return _TICK.fullmatch(text) is not None


def _ocr_legend_spans(spans):
    """Rebuild one 'NAME (unit)' span per colour from OCR words.

    lib1 keys the legend by COLOUR — a series' name is printed in its own
    curve's ink — and matches a single span shaped "NAME (unit)". OCR returns
    the words separately, so nothing matched and 00913's 88 charts came back
    "no extractable data".

    Colour is trustworthy here only because the sampler was fixed to count
    fills CONTAINED in a word rather than merely touching it. Before that the
    green entry's "CONC" came back red and the red entry's words came back
    green, and joining on colour would have swapped two channel names.

    ORIENTATION-FREE, and it has to be: extract_page swaps cx and cy for a
    chart whose time runs along X, so any rule phrased as "the legend sits
    above the ladders" reads the wrong axis on half the corpus and returned
    nothing at all. A legend word is simply a coloured span that is NOT part
    of a tick ladder — a ladder member has same-coloured numeric siblings
    lined up with it, and a legend word does not, whichever way the page is
    turned. That also recovers "475": OCR drops the J from "J475 CONC", and
    the bare number is a legend word precisely because no ladder claims it.
    """
    # A ladder the sibling count cannot see. Two labels leave each other one
    # neighbour instead of two, so the pair falls through to `by` and is read
    # as part of the legend NAME — which is not a small mistake, because those
    # two numbers then vote on where the legend line is. 00918 p159 prints the
    # rate axis 20/16/12/8/4/0, squeezed between the pressure and GORV axes
    # 6pt away on either side, and OCR gets 16 and 12 off it (#707).
    #
    # extract_page already has the page's answer to this — a pair one whole
    # gridline apart, stepping evenly — so ask the same question here rather
    # than a weaker one.
    #
    # Measured: this alone recovers no page of 00914/00915/00918/00919, because
    # the line rule below already keeps the entry on every one of them. It is
    # here so the two readers cannot disagree about what a ladder is, and
    # because on p159 those two numbers ARE a line of two — one more word lost
    # off a three-word name and they would be the majority.
    _pair_ok = _pair_ladders(spans)

    def _ladder(s_):
        if not _is_tick(s_["t"]):
            return False
        if s_["color"] in _pair_ok:
            return True
        return sum(1 for o in spans
                   if o is not s_ and o["color"] == s_["color"]
                   and _is_tick(o["t"])
                   and (abs(o["cx"] - s_["cx"]) <= 12
                        or abs(o["cy"] - s_["cy"]) <= 12)) >= 2

    by = defaultdict(list)
    for s_ in spans:
        if s_["color"] == 0 or _ladder(s_):
            continue
        by[s_["color"]].append(s_)
    out = []
    unitless = []
    for colour, items in by.items():
        if len(items) < 2:
            continue
        # A legend entry's words sit on ONE line. Anything else in the same
        # ink is not part of the name, and letting it in does more than add a
        # word: OCR turns a stroke of chart ink into "|" three hundred points
        # below the legend row, that outlier makes the vertical spread the
        # larger one, and the words get sorted DOWN the page instead of along
        # it. On a row they all share a coordinate, so that sort is a tie and
        # falls back to whatever order the spans arrived in — which is how
        # "475 CONC" reaches the CSV as "CONC 475" on 28 pages, and as a bare
        # "CONC" where the code word is lost with it.
        #
        # So find the line first and read along it. Whichever coordinate the
        # words agree on is the one they are lined up on.
        #
        # The line is the one holding the MOST words, not the one through the
        # median position. A median is a position, and one word in the wrong
        # place moves it onto itself. Liberty stacks its legend rows 14pt
        # apart, and on 00918 p159 tesseract welds the "ry" of the blue
        # "Slurry" to the "V" of the magenta "GORV" underneath into a single
        # box 31.8pt tall (against 16-20pt for an ordinary word) whose centre
        # lands BETWEEN the two rows — cx 132.3, against 119.5/124.2/125.6 for
        # the blue row and 137.7 for the magenta one — and which the fill
        # sampler scores blue. The median picked that one word, both candidate
        # lines came back holding only it, and the blue entry was dropped: the
        # rate was traced, had no name, and never reached the CSV (#707).
        # p157 is the same sheet with the same two-label rate axis and no such
        # weld, and read correctly throughout.
        #
        # Counting instead makes an intruder what it is: a line of one. It
        # also subsumes the "|" of chart ink three hundred points below the
        # legend that the median was introduced for.
        def _line(k):
            best = []
            for anchor in items:
                grp = [x for x in items if abs(x[k] - anchor[k]) <= 6]
                if len(grp) > len(best):
                    best = grp
            return best

        # Decided BEFORE the sort, and it has to be. `items` IS `row` here,
        # and CPython empties a list while list.sort() runs so that mutation
        # during the sort is caught — so a key function that asks len(row)
        # gets 0, takes the else branch, and silently sorts by the wrong
        # coordinate. That reads a legend row DOWN the page, where every word
        # shares a coordinate and the sort is a tie.
        row, col = _line("cy"), _line("cx")
        along_x = len(row) >= len(col)
        items = row if along_x else col
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x["cx"] if along_x else x["cy"])
        words = [x["t"] for x in items]
        cut = next((i for i, w in enumerate(words)
                    if any(ch in w for ch in "(){}[]/")), None)
        if cut is None:
            unitless.append((colour, items, words))
            continue
        if cut == 0:
            continue
        name = " ".join(words[:cut]).strip()
        unit = _fix_unit(" ".join(words[cut:]))
        if len(name) < 3 or not unit:
            continue
        out.append({"t": f"{name} ({unit})", "cx": items[0]["cx"],
                    "cy": items[0]["cy"], "color": colour, "ocr": True,
                    "rboxes": [x.get("rbox") for x in items]})
    # An entry whose UNIT did not read. 01004 p157 and p179 print "GORV
    # Pressure (MPa)" and OCR returns the name on its row and the bracket as
    # two letters of junk a line off it, so the row had no bracket to cut at
    # and the entry was dropped: the curve was traced and never named, and
    # GORV never reached the CSV (#691, #713). The page says what the unit
    # is — another entry of the same KIND, "Treating Pressure (MPa)", printed
    # whole in the same legend — so the name takes that entry's unit. Only a
    # name that is one of the printed channel names, and only when every
    # entry of its kind agrees on one unit; anything else stays dropped.
    for colour, items, words in unitless:
        name = _snap_name(" ".join(words).strip())
        if name not in _CANON_NAMES:
            continue
        kind = name.split()[-1].lower()
        units = set()
        for o in out:
            m = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", o["t"])
            if m and (_snap_name(m.group(1)).split() or [""])[-1].lower() == kind:
                units.add(m.group(2))
        if len(units) != 1:
            continue
        out.append({"t": f"{name} ({units.pop()})", "cx": items[0]["cx"],
                    "cy": items[0]["cy"], "color": colour, "ocr": True,
                    "rboxes": [x.get("rbox") for x in items]})
    return out


# A first read at a resolution good enough to rule a page OUT, and no better.
# 60 dpi loses the word "Liberty" off a page that has it; 100 keeps it.
_SCOUT_DPI = 100


def _worth_ocr(page):
    """Could this page be a Liberty chart at all?

    detect OCRs every page that has no text of its own, at 200 dpi, and that
    is the single largest cost in reading a textless filing — 3 seconds a
    page, on documents that run to 800 pages. It is paid on EVERY textless
    page of EVERY textless document, including the 136 Halliburton filings
    that contain no Liberty chart at all, because the only way to know is to
    read the page.

    But it does not have to be read well to be ruled out. A cheap read finds
    the two things detect needs — the vendor and a stage token — on any page
    that has them, and a page missing either cannot be a Liberty chart at any
    resolution. So this only ever says NO; anything it is unsure of goes on to
    pay full price exactly as before, and that full-price read is cached and
    reused by extract_page, so nothing is read twice.

    Measured against every chart page the corpus is known to contain: at 100
    dpi, 0 of 1,254 would have been skipped. An OCR failure returns True —
    a page is never skipped because the scout broke.

    NOT a substitute for the real read. It was tried the other way first: a
    count of coloured vector ink looked like a clean separator on eight files
    (chart pages 3,267 and up, everything else 3,095 and down) and fell apart
    on twenty-two — two chart pages carry no saturated ink at all and other
    pages reach 3,710. Nothing here decides what a page IS.
    """
    try:
        txt = " ".join(w.get("text", "")
                       for w in ocr_labels.words(page, dpi=_SCOUT_DPI))
    except Exception:
        return True
    return _LIBERTY.search(txt) is not None and re.search(
        rf"{_STAGE}\s+(?:[A-Z]{{2,4}}\s+)?\d", txt, re.I) is not None


def detect(page):
    # Only a page that would otherwise be OCR'd is scouted; one with a text
    # layer of its own costs nothing to read and takes the path it always did.
    if len(page.get_text().strip()) <= _OCR_TEXT_MIN \
            and ocr_labels.available() and not _worth_ocr(page):
        return False
    t = _page_text(page)
    if _LIBERTY.search(t) is None or \
            re.search(rf"{_STAGE}\s+(?:[A-Z]{{2,4}}\s+)?\d", t, re.I) is None:
        return False
    # The OPERATOR's daily sheet names the service company and the stage it
    # fracced, which is both of the things above, so it came through here as a
    # Liberty chart and then failed for having no time axis — 00915 p50 is an
    # ARC Resources daily completion report reported as a broken chart page.
    # A page with a time LOG on it is not a page with a time AXIS on it, and
    # an honest "no chart here" beats a failure on a chart that never existed.
    return not daily_ops.is_daily_report(t)


def _parse_date(txt):
    """'YYYY/MM/DD', 'MM/DD/YYYY' or 'MM/DD/YY' (2025 Vermilion-operated
    filings use the short US form) -> (year, month, day)."""
    a, b, c = (int(x) for x in txt.split("/"))
    if a > 1900:
        return a, b, c
    if c > 1900:
        return c, a, b
    return 2000 + c, a, b


def _day_repair(rows):
    """Make the DAYS agree with the clock they are printed beside.

    A chart is a contiguous recording, so between two labels the day advances
    exactly when the clock wraps past midnight and not otherwise. The repair
    that was here needed three readable date labels and a strict majority
    among them; OCR routinely leaves two, because the third is mangled into a
    year like 9929 and thrown out before this — so on the pages that needed it
    most it never ran. 00915 p123 prints 2022/04/29 three times, reads the
    last as 2022/04/28, and the clock beside them runs 20:40, 21:10, 21:40 —
    no wrap anywhere, so no day may change. It died with "implausible duration
    161320s". p107 is the same fault with a real wrap in it: 23:17, 00:22,
    01:27 against days 23, 24, 20.

    Direction is NOT inferred from a wrap count. Counting rollovers picks the
    wrong order — read backwards, 01:27, 00:22, 23:17 never steps backwards
    and so scores zero against the correct order's one. That mistake is
    already written up in _walk below; making it here turned p106, a page that
    worked, into an implausible-duration failure.

    So no direction is chosen at all. Both walks are built, the labels as READ
    are kept as a third candidate, and the one that spans the least time wins.
    A frac chart is minutes to hours long; every wrong day assignment adds a
    whole day to the span, so the shortest consistent reading is the chart's.
    Where the labels are already right, they span the least and are returned
    untouched.
    """
    if len(rows) < 2:
        return rows
    import datetime as _dt

    def _span(days):
        secs = [(d - _dt.date(2000, 1, 1)).days * 86400 + r[4]
                for d, r in zip(days, rows)]
        return max(secs) - min(secs)

    def _walk_days(seq):
        """Anchor on seq's first label and let the clock place the rest."""
        out, cur = {}, _dt.date(seq[0][1], seq[0][2], seq[0][3])
        out[id(seq[0][0])] = cur
        for prev, row in zip(seq, seq[1:]):
            if row[4] < prev[4]:                  # the clock wrapped
                cur = cur + _dt.timedelta(days=1)
            out[id(row[0])] = cur
        return [out[id(r[0])] for r in rows]

    fwd = sorted(rows, key=lambda r: r[0]["cy"])
    cands = [[_dt.date(r[1], r[2], r[3]) for r in rows],   # exactly as read
             _walk_days(fwd), _walk_days(list(reversed(fwd)))]
    best = min(cands, key=_span)
    return [(r[0], d.year, d.month, d.day, r[4]) for d, r in zip(best, rows)]


# "Time (min)" — the caption that says the axis is elapsed minutes, not a
# clock. Required: a bare numeric ladder is otherwise indistinguishable from a
# value axis, and guessing wrong would put a chart on an invented timeline.
_MIN_CAPTION = re.compile(r"\bTime\s*\(\s*min", re.I)


def _minute_ticks(spans):
    """The elapsed-minute ladder as [(minutes, cy)], sorted, or [].

    Clustered on the ladder's OWN column rather than a window around the
    caption. A value axis can start close enough to the caption to be swept in
    — 00628 p101's concentration axis puts its "0.0" 17 points from the minute
    ladder — and one stray tick breaks the even-step test that tells a time
    ladder from a value one, which is how the chemical plot of every stage
    stayed unread while the treatment plot beside it was fixed.
    """
    cap = _min_caption(spans)
    if cap is None:
        return []
    near = [s for s in spans
            if s["color"] == 0 and re.fullmatch(r"-?\d+(\.\d+)?", s["t"])
            and abs(s["cx"] - cap[0]) <= 40]
    if not near:
        return []
    # the column the most of them share, to within a couple of points
    cols = {}
    for s in near:
        cols.setdefault(round(s["cx"] / 3.0), []).append(s)
    best = max(cols.values(), key=len)
    return sorted((float(s["t"]), s["cy"]) for s in best)


def _minute_axis(spans):
    """Fit an ELAPSED-MINUTES time axis -> ((a, b), "", None) in seconds.

    Same contract as _time_axis: seconds = a + b*cy, and the empty string
    because these sheets print no date at all. Only fires when the page
    captions the axis "Time (min)" AND a black numeric ladder sits beside
    that caption — the caption alone is not enough, and a ladder alone could
    be any value axis.
    """
    ticks = _minute_ticks(spans)
    _need = 2 if any(x.get("ocr") for x in spans) else 3
    if not _even_ladder(ticks, _need):
        return None, "", None
    a, b = _fit([(v * 60.0, cy) for v, cy in ticks])
    if abs(b) < 1e-12:
        return None, "", None
    return (a, b), "", None


def _time_axis(spans, time_frame=None, time_grid=None):
    """date + 'HH:MM' span pairs -> abs seconds = a + b*cy. Label anchors
    snap to the time gridlines when the page provides them — edge labels
    shift inward from their gridline, which skews a label-only fit."""
    dates = [s for s in spans if s["color"] == 0 and
             re.fullmatch(r"\d{2,4}/\d{2}/\d{2,4}", s["t"])]
    times = [s for s in spans if s["color"] == 0 and
             re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", s["t"])]
    # Three clock labels, or TWO on a page whose labels came from OCR. Two
    # points determine the line; the third is a consistency check, and on an
    # outlined page the choice is two points or nothing at all — 00914, 01074,
    # 01075 and 01077 print three and OCR returns two, so all four files came
    # back "time labels not found". The implausible-duration check downstream
    # still refuses a fit built on a misread label.
    _need = 2 if any(x.get("ocr") for x in spans) else 3
    if len(times) < _need:
        # Not every Liberty chart carries a wall clock. One variant plots
        # ELAPSED MINUTES and captions the axis "Time (min)": 00628 p100 runs
        # 0.00, 11.00, 22.00, 33.00, 44.00, 55.00 down a single column with no
        # clock and no date anywhere on the sheet. There is nothing wrong with
        # those pages — every curve and every value axis reads — and the whole
        # page was being thrown away for want of a clock it never had. 27 of
        # the 36 "time labels not found" failures in a 199-file sweep are this.
        #
        # The chart is returned on its own elapsed axis with NO date, which is
        # the truth about it; pipeline's daily-report fill can date it
        # afterwards from the operator's sheet, which is what that exists for.
        return _minute_axis(spans)
    import datetime as dt
    # Drop a misread date BEFORE pairing, not after. 00913 p140 prints
    # "2022/04/28" three times and OCR returns one as "9929/04/28"; that bad
    # label sits nearest in y to every clock on the axis, so pairing first and
    # validating second threw away all three points and left the chart with no
    # date at all.
    def _sane(dsp):
        try:
            y, mo, dd = _parse_date(dsp["t"])
        except (ValueError, TypeError):
            return False
        return 1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= dd <= 31
    sane = [x for x in dates if _sane(x)]
    # When every readable label agrees on the day, a misread one is a misread
    # of THAT day — the axis here spans forty minutes. So repair it rather
    # than drop it: dropping left the first clock with no label within reach,
    # two points instead of three, and the chart fell through to the undated
    # path. 00913 p140 prints 2022/04/28 three times and OCR returns one as
    # "9929/04/28".
    # A misread DAY passes the sanity check above — 00915 p118 prints
    # 2022/04/28 three times and OCR returns the last as 2022/04/20. Eight
    # days across an eighty-minute chart is what "implausible duration
    # 708316s" was. A stage runs for hours and may legitimately cross
    # midnight, so a label within a day of the majority is kept and one
    # further out is a misread of the majority's day.
    if len(sane) >= 3:
        import collections as _c
        import datetime as _dt
        days = [_parse_date(x["t"]) for x in sane]
        top, n = _c.Counter(days).most_common(1)[0]
        if n > len(days) / 2:
            ref = _dt.date(*top)
            good = next(x for x, dd in zip(sane, days) if dd == top)
            sane = [x if abs((_dt.date(*_parse_date(x["t"])) - ref).days) <= 1
                    else {**x, "t": good["t"]} for x in sane]
            dates = [x if _sane(x) else x for x in sane]
    if sane and len(sane) < len(dates):
        days = {_parse_date(x["t"]) for x in sane}
        if len(days) == 1:
            good = sane[0]["t"]
            dates = [x if _sane(x) else {**x, "t": good} for x in dates]
        else:
            dates = sane
    else:
        dates = sane
    pts = []
    date0 = None
    _first = (float("inf"), "")
    _rows = []              # (ts, y, mo, dd, tod_secs) before the day repair
    for ts in times:
        # nearest date label
        best = min(dates, key=lambda d: abs(d["cy"] - ts["cy"])) if dates else None
        if best is None or abs(best["cy"] - ts["cy"]) > 40:
            continue
        try:
            y, mo, dd = _parse_date(best["t"])
        except (ValueError, TypeError):
            continue
        # OCR misreads a digit in the year and the chart lands in the year
        # 9929: 00913 p140 prints "2022/04/28" three times and one comes back
        # "9929/04/28", which made the fit report a duration of 250,886,258,313
        # seconds. A date label outside living memory is a misread, not a date.
        if not (1990 <= y <= 2100 and 1 <= mo <= 12 and 1 <= dd <= 31):
            continue
        parts = [int(p) for p in ts["t"].split(":")]
        tod = parts[0] * 3600 + parts[1] * 60 + \
            (parts[2] if len(parts) > 2 else 0)
        _rows.append((ts, y, mo, dd, tod))
    _rows = _day_repair(_rows) if any(x.get("ocr") for x in spans) else _rows
    for ts, y, mo, dd, tod in _rows:
        # absolute days (fixed epoch), NOT day-of-year — a stage crossing
        # Dec 31 -> Jan 1 must keep increasing (Carmine: day/month/year can
        # all change inside one chart)
        secs = (dt.date(y, mo, dd) - dt.date(2000, 1, 1)).days * 86400 + tod
        pts.append((secs, ts["cy"]))
        # The chart's date is the date it STARTS on, which is the earliest
        # label's — not whichever label happened to come first out of the span
        # list. On a chart that crosses midnight those are different days, and
        # taking the wrong one dates the whole stage a day late: 00915 p107
        # runs 23:17 -> 01:27 and came back 2022-04-24, putting stage 2 after
        # stage 3 on a well whose stages are in order.
        if date0 is None or secs < _first[0]:
            _first = (secs, f"{y:04d}-{mo:02d}-{dd:02d}")
            date0 = _first[1]
    if len(pts) < _need and len(times) >= _need:
        # No usable date labels. Liberty's 2021 vintage prints a bare "Time"
        # axis — 00928/00929/00930 carry twelve clock labels a page and no
        # date anywhere on the sheet, in any format — and every one of those
        # labels was being skipped for want of a date partner, so the page
        # raised "time labels not found" when the times were right there.
        #
        # The clock alone fixes the axis, provided midnight is unwrapped:
        # 00930 p115 runs 22:56 -> 00:10. Direction is not assumed — a
        # rotated sheet can run time either way down the page — so both
        # orders are unwrapped and judged.
        #
        # Judged on MONOTONICITY, not on rollover count. Counting rollovers
        # picks the wrong order here: read backwards the labels are 00:10,
        # 23:55, 23:40 … which never steps backwards by an hour, so it scores
        # ZERO rollovers against the correct order's one, wins, and fits a
        # negative slope — p115 came out as a 926-minute stage against 18-95
        # for every other stage on the well. Whichever order is chronological
        # is non-decreasing once unwrapped; the reverse is not.
        def _walk(seq):
            out, day, prev, bad = [], 0, None, 0
            for ts in seq:
                q = [int(x) for x in ts["t"].split(":")]
                sod = q[0] * 3600 + q[1] * 60 + (q[2] if len(q) > 2 else 0)
                if prev is not None and sod < prev - 3600:
                    day += 1                      # midnight
                v = day * 86400 + sod
                if out and v < out[-1][0]:
                    bad += 1                      # went backwards anyway
                prev = sod
                out.append((v, ts["cy"]))
            span = (out[-1][0] - out[0][0]) if out else 0
            return out, bad, span

        by_cy = sorted(times, key=lambda s: s["cy"])
        fwd = _walk(by_cy)
        rev = _walk(list(reversed(by_cy)))
        # fewest backward steps, then the tighter span — a wrongly ordered
        # read inflates the span rather than shortening it
        pts = min((fwd, rev), key=lambda r: (r[1], r[2]))[0]
        # date stays unknown: it is not printed on these sheets, and the file
        # name carries the REPORT date, which is not the stage's.
        date0 = ""
    if len(pts) < _need:
        return None, "", None
    # Liberty prints the first/last time labels AT the plot frame edges, but
    # the label TEXT sits several points inside the frame — a label-only fit
    # maps the first ~1-2 minutes of ink to negative time, which the export
    # window then cuts (Carmine's missing ramp starts). When the frame's
    # time extent is known, calibrate on the two edges and keep that fit only
    # if every label still lands on a gridline or edge under it.
    if time_frame:
        lo_e, hi_e = time_frame
        anchors = list(time_grid or []) + [lo_e, hi_e]
        by_cy = sorted(pts, key=lambda p: p[1])
        first, last = by_cy[0], by_cy[-1]
        span_lbl = abs(last[1] - first[1])
        if span_lbl > 1 and \
                abs(first[1] - lo_e) < span_lbl * 0.1 and \
                abs(last[1] - hi_e) < span_lbl * 0.1:
            a2, b2 = _fit([(first[0], lo_e), (last[0], hi_e)])
            if abs(b2) > 1e-12:
                # every label must sit on a gridline/edge under this fit.
                # Labels are minute-rounded and their spacing is uneven by
                # up to a minute, so judge at that scale — a tighter bound
                # rejects good fits and the window falls back to the label
                # span, which clips the stage's opening ramp.
                ok = all(abs(a2 + b2 * min(anchors, key=lambda g: abs(g - cy))
                             - secs) <= FRAME_FIT_TOL for secs, cy in pts)
                if ok:
                    win = tuple(sorted((a2 + b2 * lo_e, a2 + b2 * hi_e)))
                    return (a2, b2), (date0 or ""), win
        # The two edges need a label AT each of them, and OCR does not always
        # return the last one. 00918 p159 prints 08:25, 08:55 and 09:25 along a
        # frame that runs the full hour, ruled every six minutes; OCR reads the
        # first two, the test above finds the last label it got 301pt short of
        # the far edge and refuses the fit, and the window falls back to the
        # 1800s BETWEEN THOSE TWO LABELS — half the sheet. Every channel on that
        # page traces ink out to 3217s and everything past 1800 was thrown away.
        #
        # The gridlines are still printed and the labels still sit on them, so
        # calibrate on the GRIDLINE each label names and take the window from
        # the frame as before. That also repairs the SLOPE, which is the wider
        # damage: a fit through the raw label boxes ran 00914 p154 4.65% fast
        # (9.5609 s/pt against the 9.1355 the ruled geometry gives), so every
        # timestamp on the page drifted, not just the window's end.
        #
        # Snapping is what makes two labels enough, and the reason it is sound
        # is that Liberty's raw label positions are NOT evenly spaced while its
        # gridlines are. An interior label is centred on its line; the two
        # OUTERMOST are clamped inward so their text stays on the sheet, which
        # is the whole of that 4.65%. Measured over 1,319 clock labels on the
        # 334 chart pages of 00627/00914/00915/00918/00919/00949: interior
        # labels sit within 0.115 of a gridline spacing of their line on an
        # OCR'd page and 0.106 on one with a text layer, while the clamp on an
        # outermost label reaches 0.346 — 20.4pt of a 59.2pt step on 00914 p154
        # and 00915 p125. Hence two bounds, both under the half-step at which a
        # label could belong to a different line at all.
        #
        # Those bounds are also what refuses a ladder carrying a line the chart
        # never drew: 00949 p106 collects a spurious one at 462.21, 14.7pt
        # after a ladder stepping 36.7, and its last label snaps to that
        # instead of to the frame edge it belongs to — 0.266 of a step away,
        # so the page keeps the fit it had. Then the fit is judged the way the
        # frame-edge fit above is judged, every label read at the line it
        # snapped to having to give back its own printed time, which is the
        # consistency check once there are more labels than the two a line
        # needs.
        ladder = sorted(set(anchors))
        gaps = [hi - lo for lo, hi in zip(ladder, ladder[1:])]
        # the MEDIAN gap, not the smallest: a gridline is reported rounded to
        # a hundredth of a point while the frame edge is not, so the line that
        # IS an edge shows up twice, a few thousandths apart
        step = sorted(gaps)[len(gaps) // 2] if gaps else 0.0
        snapped = []
        for secs, cy in pts if step > 0 else ():
            g = min(ladder, key=lambda a: abs(a - cy))
            clamped = min(abs(g - lo_e), abs(g - hi_e)) < 1.0
            if abs(cy - g) > (EDGE_SNAP_TOL if clamped else GRID_SNAP_TOL) * step:
                snapped = []
                break
            snapped.append((secs, g))
        lines = sorted({g for _s, g in snapped})
        # two distinct lines, and far enough apart to be a baseline: the
        # corpus above never puts them closer than five gridlines
        if len(lines) >= 2 and lines[-1] - lines[0] >= 2 * step:
            a2, b2 = _fit(snapped)
            if abs(b2) > 1e-12 and all(
                    abs(a2 + b2 * g - secs) <= FRAME_FIT_TOL
                    for secs, g in snapped):
                win = tuple(sorted((a2 + b2 * lo_e, a2 + b2 * hi_e)))
                return (a2, b2), (date0 or ""), win
    a, b = _fit(pts)
    if abs(b) < 1e-12:
        return None, "", None
    return (a, b), (date0 or ""), None


def _min_caption(spans):
    """Where the "Time (min)" caption sits, as (cx, cy), or None.

    OCR hands the caption back as two spans — "Time" and "(min)" — so a
    pattern that wants both in one string finds nothing, and every page that
    needed the elapsed axis was already a page whose text had to be OCR'd.
    """
    for s in spans:
        if _MIN_CAPTION.search(s["t"]):
            return s["cx"], s["cy"]
    heads = [s for s in spans if re.fullmatch(r"Time", s["t"].strip(), re.I)]
    for w in heads:
        for o in spans:
            if o is w:
                continue
            if not re.match(r"\(\s*min", o["t"].strip(), re.I):
                continue
            dx, dy = o["cx"] - w["cx"], o["cy"] - w["cy"]
            # Adjacent along EITHER axis. extract_page swaps cx and cy on a
            # landscape page, and this is called on both the swapped and the
            # unswapped spans, so a test written for one orientation finds
            # the caption exactly half the time.
            if (abs(dy) <= 8 and 0 < dx <= 60) or (abs(dx) <= 8 and 0 < dy <= 60):
                return (w["cx"] + o["cx"]) / 2.0, (w["cy"] + o["cy"]) / 2.0
    return None


def _minute_ladder(spans, along_x):
    """The elapsed-minute ladder read along X (landscape) or along Y (the
    rotated pages), as [(minutes, position)] sorted, or [].

    Same rule as _minute_ticks, with the two coordinates swapped: the ladder
    SHARES one coordinate with its caption and varies in the other.
    """
    cap = _min_caption(spans)
    if cap is None:
        return []
    cap_x, cap_y = cap
    across = (lambda s: s["cy"]) if along_x else (lambda s: s["cx"])
    cap_across = cap_y if along_x else cap_x
    along = (lambda s: s["cx"]) if along_x else (lambda s: s["cy"])
    near = [s for s in spans
            if s["color"] == 0 and re.fullmatch(r"-?\d+(\.\d+)?", s["t"])
            and abs(across(s) - cap_across) <= 40]
    if not near:
        return []
    cols = {}
    for s in near:
        cols.setdefault(round(across(s) / 3.0), []).append(s)
    best = max(cols.values(), key=len)
    return sorted((float(s["t"]), along(s)) for s in best)


def _even_ladder(ticks, need=3):
    """True when [(value, pos)] ascends in even steps — a time ladder rather
    than a pressure axis that happens to sit near the caption.

    `need` drops to two on an OCR'd page: two points determine the line, and
    OCR loses edge labels to whatever sits beside them — 01004 p202 prints
    9 / 52 / 95 and the 9 comes back merged into the orange axis label next
    to it as "0.09", leaving two. Evenness cannot be checked on two, so the
    implausible-duration guard downstream is what refuses a bad fit.
    """
    if len(ticks) < max(2, need):
        return False
    if len(ticks) == 2:
        return ticks[1][0] > ticks[0][0]
    step = ticks[1][0] - ticks[0][0]
    if step <= 0:
        return False
    return not any(abs((b[0] - a[0]) - step) > 0.05 * step
                   for a, b in zip(ticks, ticks[1:]))


def _horizontal(spans):
    """True when the time axis runs along X (landscape charts, page rotation 0)
    rather than Y (the rotated pages this template was first built for)."""
    tl = [s for s in spans if s["color"] == 0 and
          re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", s["t"])]
    # TWO labels are enough to say which way they spread, and on an OCR'd page
    # two is often all there are. Requiring three sent 00914, 01074, 01075 and
    # 01077 down the rotated path on a landscape chart: their clocks pair on a
    # CONSTANT coordinate, the fit degenerates, and the page died with
    # "implausible duration 487965257s" — fifteen years across eighty minutes.
    if len(tl) < 2:
        # No wall clock to spread, so ask the ELAPSED ladder which way it runs.
        #
        # Returning False here means "rotated", and that was being said about
        # landscape pages purely because they print no clock. Liberty's
        # chemical plot is exactly that page: same sheet, same orientation as
        # the treatment plot beside it, but captioned "Time (min)" with 9 / 52
        # / 95 along the bottom. The spans were then never swapped, the minute
        # ladder was looked for down a column that does not exist, and the
        # page died with "time labels not found" — 26 of 100 charts on 01004
        # (#691), every one of them a chemical plot, while all 50 treatment
        # plots read perfectly.
        #
        # Both readings are tried and the one that yields a real ladder wins,
        # so a genuinely rotated elapsed page still reads as it did.
        _need = 2 if any(x.get("ocr") for x in spans) else 3
        return _even_ladder(_minute_ladder(spans, True), _need) and \
            not _even_ladder(_minute_ladder(spans, False), _need)
    cxs = [s["cx"] for s in tl]
    cys = [s["cy"] for s in tl]
    return (max(cxs) - min(cxs)) > (max(cys) - min(cys))


def _axis_column(pts):
    """True when [(value, cx, cy)] is a printed value axis rather than stray
    black text. A tick column is one row along the time axis, monotonic in
    position, and evenly stepped in BOTH value and position — a page number,
    a well name's digits or a stage number satisfies none of those."""
    if len(pts) < 4:
        return False
    order = sorted(pts, key=lambda p: p[1])
    xs = [p[1] for p in order]
    vals = [p[0] for p in order]
    cys = [p[2] for p in pts]
    # "One row" is not one COORDINATE. The labels are aligned on their left
    # edge and their centres are what we hold, so a short "0.0" sits ~2.1pt
    # off a "0.200" beside it — and the flat 2.0 tolerance this used to carry
    # threw out every Liberty black ladder by a tenth of a point. 00949 p97's
    # Dry FR Conc then had no axis of its own and borrowed a coloured one
    # printed 0..1000 against its own 0..1.0; 00974 p129's B596 Conc borrowed
    # 0..1.0 against its own 0..2.4. Scale with the column instead: an axis is
    # tight across the time axis RELATIVE to the span it covers in value,
    # which holds at any font size. The scattered black numerics this rejects
    # are tens of points apart, not a fraction of one.
    if max(cys) - min(cys) > max(2.0, 0.05 * (max(xs) - min(xs))):
        return False
    if vals != sorted(vals) and vals != sorted(vals, reverse=True):
        return False
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    steps = [abs(b - a) for a, b in zip(vals, vals[1:])]
    if min(gaps) <= 0 or min(steps) <= 0:
        return False
    return (max(gaps) - min(gaps)) <= 0.06 * max(gaps) and \
           (max(steps) - min(steps)) <= 1e-6 * max(steps)


# The channel names a Liberty treatment chart prints. Chemical additives
# (XE363, J475, AQUGAR, B702) are NOT here and are never snapped: their names
# are arbitrary product codes, so a near-match to one of these would be a
# coincidence, not a correction.
_CANON_NAMES = ("Treating Pressure", "Backside Pressure", "GORV Pressure",
                "Slurry Rate", "Clean Rate", "Prop Conc", "BH Prop Conc",
                "Btm Prop Conc", "WH Prop Conc")


def _snap_name(name):
    """Pull an OCR'd channel name back to the one the chart meant.

    OCR returns "Treatin Foressure", "Slurry ate", "H Prop Conc",
    "en GORV Pressure" — close enough to read by eye and useless to an alias
    table, which has to enumerate each variant (alias_table.txt already
    carries a hand-added "Treatin Pressure"). A column named
    "Prop Bint Con Sn" reaches the CSV as its own channel and no downstream
    mapping will ever claim it.

    Only for names that are ALREADY close to a printed one — the cutoff is
    high enough that an additive's product code cannot be dragged onto a
    treatment channel, which would be a mislabel rather than a repair.
    """
    import difflib
    bare = re.sub(r"[^A-Za-z ]", " ", name)
    bare = re.sub(r"\s+", " ", bare).strip()
    if not bare:
        return name
    # Compared in ONE case, because the vocabulary is not written in one.
    # This titled the OCR'd name and matched it against the printed list, so
    # "GORV Pressure" — the only entry that is not title case — could not be
    # reached by any variant of itself: "Gorv Pressure" is not "GORV
    # Pressure", and "en GORV Pressure" scored nothing at all. Lowering both
    # sides also recovers the rate on pages where OCR eats more than one
    # letter ("Slur ate", "§lurr ate" -> 0.84 against "slurry rate", where
    # titling scored below the cutoff and left them as their own channels).
    #
    # It does not loosen what the cutoff protects: every additive code on
    # this template — B702 CONC, 475 CONC, AQUGAR CONC, XE363 CONC — still
    # matches nothing at all, measured, even at 0.70.
    low = {c.lower(): c for c in _CANON_NAMES}
    key = bare.lower()
    hits = difflib.get_close_matches(key, list(low), n=2, cutoff=0.78)
    if not hits:
        return name
    # Two plausible answers means no answer. OCR drops a letter from
    # "BH Prop Conc" and the remains sit exactly as close to "WH Prop Conc" —
    # bottomhole and wellhead are different measurements, and guessing which
    # one a curve is would be a mislabel, not a repair.
    if len(hits) > 1:
        r = [difflib.SequenceMatcher(None, key, h).ratio() for h in hits]
        if abs(r[0] - r[1]) < 0.08:
            return name
    return low[hits[0]]


# "Prop Conc" with its first letter eaten. _snap_name refuses this one on
# purpose — "H Prop Conc" is one edit from "BH Prop Conc" and one from
# "WH Prop Conc", which are different measurements — and so does the alias
# table, so the curve is traced, placed on its own ladder, and then dropped
# for want of a name it could be exported under (#707, #708).
_LOST_LETTER = re.compile(r"h\s*prop\s*conc", re.I)


def _resolve_lost_letter(named):
    """Name a "H Prop Conc" from the entry printed BESIDE it, in place.

    The page settles what the name alone cannot. A Liberty treatment chart
    prints the two proppant concentrations as SEPARATE series, in separate
    ink, against their own ladders — 00918 p159 stage 14 draws the dark-green
    "Prop Conc (kg/m3)" on a ladder at cx 142..400 and the light-green one on
    a second ladder at cx 154..413, 12pt to its right. So when one of the pair
    was read whole, the mangled one is the OTHER one: the sibling reads
    "Prop Conc" -> WH Prop Conc, therefore this is the bottom-hole curve, and
    the sheet does print "BH Prop Conc (kg/m3)".

    That is an identification, not a guess, and it is made from the page. The
    rule runs both ways — a sibling that is already the bottom-hole entry
    names this one wellhead — so nothing here prefers one answer.

    NOT decided, and left exactly as OCR read it, when the page does not say:
    no sibling concentration, both of them already present, a unit that does
    not match, or more than one mangled entry. A wrong number that looks
    plausible is worse than a missing one.
    """
    amb = [c for c, v in named.items()
           if _LOST_LETTER.fullmatch(v["name"].strip())]
    if len(amb) != 1:
        return
    unit = named[amb[0]]["unit"]
    sibs = {aliases.canon(v["name"]) for c, v in named.items()
            if c not in amb and v["unit"] == unit}
    wh, bh = "WH Prop Conc" in sibs, "BH Prop Conc" in sibs
    if wh == bh:                  # neither sibling, or both: nothing is said
        return
    named[amb[0]]["name"] = "BH Prop Conc" if wh else "WH Prop Conc"


# A legend word OCR did not return at all. 00915 p110 and p114 print "BH Prop
# Conc (kg/m3)" in light green under the dark-green "Prop Conc (kg/m3)", and
# the whole-page read never returns the "BH": light green on white is nearly
# white once the page is grey, and a two-letter word is the first thing
# tesseract gives up. Both entries then read "Prop Conc", and the second
# reached the CSV as "Prop Conc #2" (#694, #706).
#
# The word is on the page, and it reads at once when the entry's line is
# rendered alone in the entry's OWN ink — every other colour, the faint
# gridlines and the neighbouring rows dropped to white. So when two entries
# of one plot come out with the same name, each is read again that way, and
# a name that then reads as a different printed channel name is the one the
# sheet prints. Nothing is inferred: what is not read stays as it was, and
# the clash is still numbered below.
_REREAD_DPI = 400
_REREAD_INK = 60          # per-channel distance from the entry's colour


def _reread_entry(page, colour, rboxes):
    """The legend entry's line read alone in its own ink -> its NAME, or ''.

    `rboxes` are the entry's words in the OCR render (ocr_labels.DPI), where
    the page is upright. A line that does not run along the render's x is
    left alone rather than read sideways."""
    boxes = [b for b in (rboxes or []) if b]
    if len(boxes) < 2 or not ocr_labels.available():
        return ""
    cx = [(b[0] + b[2]) / 2 for b in boxes]
    cy = [(b[1] + b[3]) / 2 for b in boxes]
    if max(cx) - min(cx) < max(cy) - min(cy):
        return ""
    y0 = sorted(b[1] for b in boxes)[len(boxes) // 2]
    y1 = sorted(b[3] for b in boxes)[len(boxes) // 2]
    h = y1 - y0
    # a lost word can only be BEFORE the first one read or after the last;
    # three line-heights is room for a short one either side
    x0 = min(b[0] for b in boxes) - 3 * h
    x1 = max(b[2] for b in boxes) + h
    try:
        pix = page.get_pixmap(dpi=_REREAD_DPI)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n)[..., :3].astype(int)
        k = _REREAD_DPI / ocr_labels.DPI
        crop = img[max(0, int(y0 * k)):int(y1 * k),
                   max(0, int(x0 * k)):int(x1 * k)]
        rgb = np.array([(colour >> 16) & 255, (colour >> 8) & 255,
                        colour & 255])
        ink = np.abs(crop - rgb).max(axis=2) < _REREAD_INK
        if not ink.any():
            return ""
        im = np.full((ink.shape[0] + 60, ink.shape[1] + 60, 3), 255, np.uint8)
        im[30:-30, 30:-30][ink] = 0
        txt = ocr_labels.ar.ocr_line(im.astype(int), psm=7)
    except Exception:
        return ""
    words = []
    for w in txt.split():
        if any(ch in w for ch in "(){}[]/"):
            break
        if re.fullmatch(r"[A-Za-z]+", w):
            words.append(w)
    return " ".join(words)


def _reread_clashes(page, named):
    """Re-read, in place, entries of one plot that came out with one name."""
    seen = defaultdict(list)
    for key, v in named.items():
        seen[(key[1], v["name"])].append(key)
    for (_pi, name), keys in seen.items():
        if len(keys) < 2:
            continue
        for key in keys:
            got = _snap_name(_reread_entry(page, key[0],
                                           named[key].get("rboxes")))
            taken = {v["name"] for k, v in named.items() if k[1] == _pi}
            if got in _CANON_NAMES and got != name and got not in taken:
                named[key]["name"] = got


def _clean_name(name):
    """Drop a leading wellbore/leg prefix like 'B: ' or 'B :' so the curve
    name matches Carmine's alias table (e.g. 'B: Treating Pressure')."""
    return re.sub(r"^[A-Za-z]\s*:\s*", "", name).strip()


def _grid_step(ticks):
    """The spacing the page's tick ladders share, or None.

    Every value axis on a Liberty chart is printed against the same
    gridlines, so a ladder's POSITION step is a property of the page, not of
    the channel. Taken from the colours that have enough labels to be certain
    of, it is evidence a short ladder can be checked against — evidence that
    does not come from the short ladder's own labels.
    """
    steps = []
    for pts in ticks.values():
        if len(pts) < 3:
            continue
        xs = sorted(p[1] for p in pts)
        d = [b - a for a, b in zip(xs, xs[1:])]
        if d:
            steps.append(sorted(d)[len(d) // 2])
    if not steps:
        return None
    return sorted(steps)[len(steps) // 2]


def _pair_on_the_grid(pts, grid):
    """Is a TWO-label ladder corroborated by the page's own gridlines?

    Two points determine a line and prove nothing on their own — any two
    same-coloured numbers would pass, which is why four was the bar and three
    the OCR exception. But the page offers a second opinion: 00914 p185 reads
    the rate axis as [16, 12] alone and every other axis on the sheet steps
    65.0 points, which is exactly what those two are apart. OCR does not
    invent two numbers that land on the page's grid with an even value step
    between them.

    Without that corroboration this returns False and the channel is dropped,
    which is what happened to Slurry Rate on every treatment chart of that
    file (#692).
    """
    if len(pts) != 2 or not grid or grid <= 0:
        return False
    q = sorted(pts, key=lambda p: p[1])
    dv = q[1][0] - q[0][0]
    dx = q[1][1] - q[0][1]
    if abs(dv) < 1e-9 or abs(dx) < 1e-9:
        return False
    # one gridline apart, or a whole number of them
    n = dx / grid
    if abs(n - round(n)) > 0.08 or not 1 <= round(n) <= 4:
        return False
    # and the value step must divide evenly across those gridlines
    per = dv / round(n)
    return abs(per) > 1e-9 and abs(per - round(per, 6)) < 1e-9


def _pair_ladders(spans):
    """Colours whose axis OCR read as a corroborated TWO-label ladder.

    Factored out because BOTH readers of the legend need the same answer, and
    they were only ever given it in one place. extract_page used it to keep a
    two-label axis; _ocr_legend_spans did not, so the same two numbers it
    accepted as an axis were also collected as words of that colour's NAME —
    00918 p159 (#707). One list, one rule, no drift.
    """
    raw = defaultdict(list)
    for s in spans:
        if s["color"] != 0 and s.get("ocr") and _is_tick(s["t"]):
            raw[s["color"]].append((_tick_num(s["t"]),
                                    s["cx"], s["cy"]))
    grid = _grid_step({c: v for c, v in raw.items() if len(v) >= 3})
    out = set()
    for c, v in raw.items():
        if len(v) != 2:
            continue
        if abs(v[0][2] - v[1][2]) > 12 and abs(v[0][1] - v[1][1]) > 12:
            continue                      # not on one line: not a ladder
        if _pair_on_the_grid(v, grid):
            out.add(c)
    return out


def _arith_ladder(pts):
    """Is a THREE-label tick row a real ladder, or three OCR misreads?

    Four labels is the safe minimum on a page whose text was guessed at, and
    it costs whole channels. 00915 p108 reads the rate ladder as [12, 16, 20]
    — evenly stepped, evenly spaced, unmistakably an axis — gets no fit, and
    Slurry Rate is dropped from the page entirely. Twenty-two of that file's
    twenty-four treatment charts lose it the same way, and nothing in the
    output says a channel went missing.

    Two points already determine a line; the fourth label was never about the
    arithmetic, it was about not trusting OCR. So ask for the evidence
    directly instead: three labels whose VALUES step evenly and whose
    POSITIONS step evenly, in the same direction, are an axis. Three bad reads
    do not land on both grids at once.
    """
    if len(pts) != 3:
        return False
    q = sorted(pts, key=lambda p: p[1])          # by position along the axis
    v = [p[0] for p in q]
    x = [p[1] for p in q]
    dv1, dv2 = v[1] - v[0], v[2] - v[1]
    dx1, dx2 = x[1] - x[0], x[2] - x[1]
    if abs(dv1) < 1e-9 or abs(dx1) < 1e-9 or abs(dx2) < 1e-9:
        return False
    if (dv1 > 0) != (dv2 > 0):                   # values must not turn around
        return False
    return (abs(dv2 - dv1) <= 0.05 * abs(dv1)          # even in value
            and abs(dx2 - dx1) <= 0.05 * abs(dx1))     # and even in position


def _even_run(pts):
    """Does [(value, pos, _)] step evenly in BOTH value and position?

    _arith_ladder's test, asked of any length. It is what a printed value
    axis looks like and what a set of misreads does not.
    """
    if len(pts) < 3:
        return False
    q = sorted(pts, key=lambda p: p[1])
    dv = [b[0] - a[0] for a, b in zip(q, q[1:])]
    dx = [b[1] - a[1] for a, b in zip(q, q[1:])]
    if any(abs(d) < 1e-9 for d in dv + dx):
        return False
    if any((d > 0) != (dv[0] > 0) for d in dv):          # values turn around
        return False
    return (max(dv) - min(dv) <= 0.05 * max(abs(d) for d in dv)
            and max(dx) - min(dx) <= 0.05 * max(dx))


def _drop_a_lost_digit(pts, grid):
    """Drop the ONE tick label that lost characters to OCR -> pts unchanged.

    00919's rate axis prints 20/16/12/8/4/0, and its 20 is printed hard
    against the magenta 75 of the axis stacked 6pt below it. Tesseract loses
    the trailing zero on ten of that file's nineteen treatment charts and
    returns "2": p129 (stage 12, one of the two charts Carmine reported) reads
    [2, 16, 12], and p143 reads [3, 24, 18, 12] off an axis printed
    30/24/18/12/6/0.

    Neither survives the rules above — [2, 16, 12] turns around, so it is not
    an arithmetic ladder, and it is three labels, so it is not a pair the
    gridlines can vouch for. p143 is worse: four labels are accepted without
    question, so the 3 goes into the fit and drags the whole axis with it.

    The page decides WHICH label is wrong, and it is not a majority vote —
    each of the three pairs on p129 sits on the grid with an even step, so any
    one of the three could be dropped and leave something that looks like an
    axis. What only one of them does is EXPLAIN the label it dropped: read the
    remaining ladder at the suspect's own position and it predicts 20 there,
    and "2" is "20" with a character lost. The other two drops predict 7 and
    30 against labels reading 16 and 12, which nothing turns into.

    So: exactly one removal that both leaves a ladder the existing rules
    accept AND accounts for the removed text as a truncation of the value
    predicted in its place. Anything less certain returns pts untouched — a
    missing rate beats a rate read off a scale no one printed.
    """
    if not (3 <= len(pts) <= 4) or _even_run(pts):
        return pts
    keep = []
    for i in range(len(pts)):
        rest = pts[:i] + pts[i + 1:]
        if not (_even_run(rest) or _pair_on_the_grid(rest, grid)):
            continue
        a, b = _fit([(v, x) for v, x, _ in rest])
        if abs(b) < 1e-9:
            continue
        pred = a + b * pts[i][1]
        # a tick label is a round number, and both it and the reading it is
        # supposed to be a truncation of are positive
        if pred <= 0 or pts[i][0] <= 0 or abs(pred - round(pred)) > 0.02 * pred:
            continue
        want, got = "%d" % round(pred), "%g" % pts[i][0]
        if len(got) < len(want) and want.startswith(got):
            keep.append(rest)
    return keep[0] if len(keep) == 1 else pts


def _drop_a_misread(pts):
    """Drop the ONE tick label OCR misread outright -> pts unchanged.

    01004 p157 prints its proppant ladder stepping evenly down to 0, and OCR
    returns that bottom 0 as a two-digit number (#713). Five or more labels
    go into the fit unquestioned, so the misread was fitted at the axis zero
    and became the axis' floor: the whole curve was clipped up to it where
    the chart draws it flat on zero.

    The other labels are the evidence, as in _drop_a_lost_digit: they step
    evenly in value and in position, so they are an axis, and the label left
    out is not a rung of it — it falls a quarter of a step off the ladder.
    Exactly one such label, or nothing changes. A label that IS a rung (the
    zero printed a little off its line, as every bottom label is) is kept.
    """
    if len(pts) < 5 or _even_run(pts):
        return pts
    keep = []
    for i in range(len(pts)):
        rest = pts[:i] + pts[i + 1:]
        if not _even_run(rest):
            continue
        q = sorted(rest, key=lambda p: p[1])
        dv = sorted(b[0] - a[0] for a, b in zip(q, q[1:]))
        step = dv[len(dv) // 2]
        k = (pts[i][0] - q[0][0]) / step
        if abs(k - round(k)) > 0.1:
            keep.append(rest)
    return keep[0] if len(keep) == 1 else pts


def _ocr_floor(vals, lo_v):
    """The floor of an OCR'd ladder whose lowest label read is lo_v > 0.

    If the ladder's step divides the lowest label, zero is on this axis and
    its label was simply not read (see the call site) -> 0.0, else lo_v.

    ...and the same when OCR has blurred the labels by a fraction: 01004
    p157's concentration ladder reads two of its labels with a trailing 0
    read as 6, so no step divides the lowest label exactly, though every one
    of them sits on the ladder's step to within a third of a percent (#713).
    """
    steps = sorted({round(abs(vals[i] - vals[i - 1]), 6)
                    for i in range(1, len(vals))} - {0.0})
    if not steps:
        return lo_v
    if abs(lo_v % steps[0]) < 1e-6:
        return 0.0
    r = lo_v / steps[len(steps) // 2]
    if round(r) >= 1 and abs(r - round(r)) <= 0.02:
        return 0.0
    return lo_v


def _stamp(t):
    """Absolute seconds -> ('YYYY-MM-DD', 'HH:MM:SS'), ROUNDED to the second.

    t is a fit through label centroids and lands a hair either side of the
    second it means — 35099.9997 for a chart the sheet labels 09:45. Truncating
    that gave 09:44:59, and every Liberty start time came out a second short:
    19:59:59 for a printed 20:00, 01:49:59 for 01:50.

    A second is nothing until the chart starts at MIDNIGHT. Then 00:00:00
    truncates to 23:59:59 on the day before, the date follows it back, and a
    chart whose clock is perfect trips the backwards-clock warning. Carmine
    found it on 00269 stage 15: the axis reads 2023/01/17 00:00, we reported
    Jan 16, and the flag pointed at stage 16 for stage 15's date.

    Both halves come from the SAME rounded instant, so they cannot disagree.
    """
    import datetime as _dt
    n = int(round(t))
    d = _dt.date(2000, 1, 1) + _dt.timedelta(days=n // 86400)
    s = n % 86400
    return (f"{d.year:04d}-{d.month:02d}-{d.day:02d}",
            f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}")


def _ruled(d):
    """True for a drawing that can be a RULE — a gridline or a frame edge —
    rather than a curve.

    The gridline tests in extract_page ask only for a stroke that is thin one
    way and long the other, and a curve that holds a value for a while passes
    that test too: a flat Hydr Pressure or GORV trace, a proppant curve lying
    on zero, a pressure falling straight down at shut-in. Every rule the
    template draws is ONE segment (checked over every Liberty chart page in
    the flag set: frame and grid alike are single-item paths), while a curve
    is a polyline of hundreds. A curve taken for a gridline sits a few points
    from a real one, collapses the snap tolerance (which is taken off the
    SMALLEST gap) to nothing, and every tick label on the page is then fitted
    where it is printed rather than on its line: on 01803 p440 four of six
    axes came out a few percent off their printed range, every curve shifted
    with them (Carmine, #523), and 00494 p223 the same (#571)."""
    return len(d.get("items") or ()) <= 2


# How far apart, in points, the label-to-gridline offsets of one ladder may
# be and still count as ONE offset. See _snap_ladder.
LADDER_SNAP_SPREAD = 2.0


def _snap_ladder(anchors, grid, tol):
    """[(value, pos)] tick labels -> the same, each moved onto its gridline.

    A label is snapped to the nearest gridline within `tol` — the original
    rule, label by label. That is not enough where Liberty STACKS the labels
    of several axes on one gridline: 01803 p440 prints three colours of
    label at every line, the middle one on it and the other two pushed a
    whole text row above and below. The outer rows sit just under half a
    grid step off their line, at the very edge of the tolerance, so some of
    a row's labels snapped and some did not — and a ladder half-snapped is
    worse than one not snapped at all.

    A stacked row is still offset from its lines by ONE constant amount, so
    when every label of the ladder lands the same distance from its nearest
    line (within LADDER_SNAP_SPREAD), the whole ladder is snapped together.
    The nearest line is always under half a grid step away, so a ladder that
    sits halfway between lines (nearest flipping above and below) disagrees
    with itself and is left alone.

    The result is kept only when it stays one-to-one and ordered."""
    if not grid or tol <= 0:
        return anchors
    near = [min(grid, key=lambda g: abs(g - x)) for _v, x in anchors]
    snapped = [(v, g if abs(g - x) <= tol else x)
               for (v, x), g in zip(anchors, near)]
    offs = [g - x for (_v, x), g in zip(anchors, near)]
    if len(anchors) >= 3 and any(abs(o) > tol for o in offs) and \
            max(offs) - min(offs) <= LADDER_SNAP_SPREAD:
        snapped = [(v, g) for (v, _x), g in zip(anchors, near)]
    xs = [x for _, x in snapped]
    if len(set(xs)) == len(xs) and \
            (sorted(xs) == xs or sorted(xs, reverse=True) == xs):
        return snapped
    return anchors


# A one-vertex excursion at least this many points tall is a spike worth
# asking _hidden_spikes about; anything smaller is ordinary curve noise.
SPIKE_MIN_PT = 8.0


def _hidden_spikes(draws, di, color_int, horizontal):
    """{(value_pos, time_pos)} — the vertices of draws[di] that are one-sample
    spikes PAINTED OVER by a later stroke in another colour.

    A logger dropout writes one zero into every channel at once, and Liberty
    draws each channel's dropout as a one-vertex spike to the axis floor. The
    page paints its series in legend order, so where a later curve carries
    the same dropout, its spike lands exactly on top of the earlier one and
    hides it: 00313 p198 draws Treating Pressure, then the rate, then GORV,
    and GORV's drop to zero is the only one a reader can see. The red one
    under it was still read, and Treating Pressure came out falling to zero
    and back for a few seconds on a chart that shows nothing of the kind,
    exactly where the GORV spike stands (Carmine, #544).

    The rule is the page's own: what is painted over is not on the sheet. A
    vertex is dropped only when it is a spike (both neighbouring segments
    leave it the same way, SPIKE_MIN_PT or more) and BOTH of those segments
    lie, end to end, under a later stroke of another colour — within half
    that stroke's pen width along the time axis, across the full height of
    the spike. The curve is then read straight across, which is what the
    page shows. A spike the page leaves visible is never touched."""
    d = draws[di]
    if d.get("color") is None or d["type"] not in ("s", "fs"):
        return set()
    its = d["items"]

    def vt(p):                        # (value position, time position)
        return (p.y, p.x) if horizontal else (p.x, p.y)

    cands = []
    for k in range(len(its) - 1):
        a, b = its[k], its[k + 1]
        if a[0] != "l" or b[0] != "l":
            continue
        p0, p1, q1, p2 = vt(a[1]), vt(a[2]), vt(b[1]), vt(b[2])
        if abs(p1[0] - q1[0]) > 0.01 or abs(p1[1] - q1[1]) > 0.01:
            continue                  # not one polyline here
        d1, d2 = p1[0] - p0[0], p1[0] - p2[0]
        if d1 * d2 > 0 and min(abs(d1), abs(d2)) >= SPIKE_MIN_PT:
            cands.append((p0, p1, p2))
    if not cands:
        return set()
    covers = []
    for e in draws[di + 1:]:
        c = e.get("color")
        if c is None or e["type"] not in ("s", "fs") or _close(c, color_int):
            continue
        half = (e.get("width") or 0) / 2
        for it in e["items"]:
            if it[0] != "l":
                continue
            u, v = vt(it[1]), vt(it[2])
            if abs(u[0] - v[0]) >= SPIKE_MIN_PT:
                covers.append((u, v, half))

    def under(p, q):
        """segment p-q lies under one cover stroke, end to end"""
        for u, v, half in covers:
            lo, hi = min(u[0], v[0]), max(u[0], v[0])
            if not (lo - 0.5 <= min(p[0], q[0]) and max(p[0], q[0]) <= hi + 0.5):
                continue
            ok = True
            for w in (p, q):
                f = (w[0] - u[0]) / (v[0] - u[0])
                if abs(u[1] + f * (v[1] - u[1]) - w[1]) > half:
                    ok = False
                    break
            if ok:
                return True
        return False

    out = set()
    for p0, p1, p2 in cands:
        if under(p0, p1) and under(p1, p2):
            out.add((round(p1[0], 3), round(p1[1], 3)))
    return out


def _value_panels(page, horizontal):
    """The plot frames stacked on one page, as (lo, hi) bands along the VALUE
    axis -> [] when the page holds a single plot.

    Liberty prints TWO plots per stage page: the Treatment Plot on top and a
    Chemicals Plot under it. Both draw a curve in pure red — Treating Pressure
    above, J475 Conc below — and a page's series are grouped by COLOUR, over
    every drawing on the page. So the chemical curve was being concatenated
    into the pressure: 36 red paths where every other colour has exactly 18.

    The chemical curve sits far below the pressure frame, so it clips to the
    bottom of the pressure axis, and the series alternates between a real
    pressure and ~0 once per x-slice. That is the red comb Carmine reported
    on seven files (#682-#687, 00949/00950/00951/00748/00749/00750), and it
    is on EVERY stage of them, not just stage 1 — stage 2 of 00949 is worse
    than stage 1 (83.5% of samples jumping a quarter of the range, against
    56.7%). Stage 1 is simply the one you look at first.

    Found from the value gridlines, which run the full time width of their own
    plot and nothing else: their positions cluster tightly inside a frame
    (~20 units apart here) and jump the frame gap between plots (~140).
    """
    pos = []
    for d in page.get_drawings():
        if d.get("color") is None or d["type"] not in ("s", "fs"):
            continue
        r = d["rect"]
        v0, v1, t0, t1 = (r.y0, r.y1, r.x0, r.x1) if horizontal \
            else (r.x0, r.x1, r.y0, r.y1)
        if abs(v1 - v0) < 0.5 and (t1 - t0) > 100:
            pos.append(round(v0, 1))
    pos = sorted(set(pos))
    if len(pos) < 4:
        return []
    steps = sorted(pos[i] - pos[i - 1] for i in range(1, len(pos)))
    within = steps[len(steps) // 2]          # the usual gridline spacing
    # A frame gap is several gridlines wide. Taken off the page's own spacing
    # rather than fixed, because a plot with four gridlines and one with
    # twenty are both ordinary.
    gap = max(40.0, within * 3.0)
    bands, cur = [], [pos[0]]
    for v in pos[1:]:
        if v - cur[-1] > gap:
            bands.append(cur)
            cur = []
        cur.append(v)
    bands.append(cur)
    bands = [(b[0], b[-1]) for b in bands if len(b) >= 2]
    return bands if len(bands) > 1 else []


def _panel_clocks(page, spans, horizontal, panels):
    """{panel: ((ta, tb), (t_lo, t_hi))} — each stacked plot's own time axis,
    or {} when the page holds one plot or its plots share one clock.

    _value_panels separates two plots' INK, but the time axis was still read
    off every clock label on the page at once. FracPro's two-plot Liberty
    sheet does not share a clock between them: on 00748 p156 the chemicals
    plot starts half an hour after the treatment plot above it and ends a
    few minutes later, the two label rows sit at the same positions along
    the time axis, and one fit through both put every curve several minutes
    late and moved the window's start off the frame (Carmine, #685).

    Each plot is read the way a one-plot page is — its own clock labels (the
    row under its frame), its own frame edges and its own time gridlines —
    and the answer is used only when EVERY plot gets a clock with a window,
    and they disagree. Plots that agree keep the page-wide fit they had."""
    if len(panels) < 2:
        return {}
    vrules, trules = [], []
    for d in page.get_drawings():
        if d.get("color") is None or d["type"] not in ("s", "fs") \
                or not _ruled(d):
            continue
        r = d["rect"]
        gx0, gy0, gx1, gy1 = (r.y0, r.x0, r.y1, r.x1) if horizontal \
            else (r.x0, r.y0, r.x1, r.y1)
        if abs(gx1 - gx0) < 0.5 and (gy1 - gy0) > 100:
            vrules.append(((gx0 + gx1) / 2, gy0, gy1))
        if abs(gy1 - gy0) < 0.5 and (gx1 - gx0) > 100:
            trules.append((round((gy0 + gy1) / 2, 2), (gx0 + gx1) / 2))
    out = {}
    for i in range(len(panels)):
        own = [s for s in spans if _panel_of(s.get("cx"), panels) == i]
        edges = [(g0, g1) for x, g0, g1 in vrules
                 if _panel_of(x, panels) == i]
        frame = (min(e[0] for e in edges), max(e[1] for e in edges)) \
            if edges else None
        grid = sorted({t for t, v in trules if _panel_of(v, panels) == i})
        fit, _date, win = _time_axis(own, frame, grid)
        if fit is None or win is None:
            return {}
        out[i] = (fit, win)
    wins = [w for _f, w in out.values()]
    if all(abs(w[0] - wins[0][0]) <= FRAME_FIT_TOL and
           abs(w[1] - wins[0][1]) <= FRAME_FIT_TOL for w in wins):
        return {}
    return out


def _panel_of(v, panels):
    """Which panel a value-axis position belongs to — the nearest one, so ink
    running past the outermost gridline to the frame edge still counts.

    None for a position we do not have, so a legend span with no coordinate
    keys the same way a single-plot page does instead of raising."""
    if not panels or v is None:
        return None
    return min(range(len(panels)),
               key=lambda i: 0.0 if panels[i][0] <= v <= panels[i][1]
               else min(abs(v - panels[i][0]), abs(v - panels[i][1])))


def extract_page(page, sample_sec=1.0):
    """-> (meta, samples, {name: values}, {name: unit})"""
    spans = _spans(page)
    text = _page_text(page)
    # landscape charts run time along X; swap axes so the (rotated) logic below
    # — which expects time along Y — applies unchanged
    horizontal = _horizontal(spans)
    if horizontal:
        spans = [{**s, "cx": s["cy"], "cy": s["cx"]} for s in spans]
    # frame time extent: the value gridlines run the full time width of the
    # plot, so their span along the time axis marks the frame edges
    t_edges = []
    for d in page.get_drawings():
        c = d.get("color")
        if c is None or d["type"] not in ("s", "fs") or not _ruled(d):
            continue
        r = d["rect"]
        gx0, gy0, gx1, gy1 = (r.y0, r.x0, r.y1, r.x1) if horizontal \
            else (r.x0, r.y0, r.x1, r.y1)
        if abs(gx1 - gx0) < 0.5 and (gy1 - gy0) > 100:
            t_edges.append((gy0, gy1))
    time_frame = None
    if t_edges:
        time_frame = (min(e[0] for e in t_edges), max(e[1] for e in t_edges))
    # time gridlines (constant along time coord, long across values) anchor
    # the interior labels when validating the frame fit
    time_grid = []
    frame_edges = []
    plot_rules = []
    for d in page.get_drawings():
        c = d.get("color")
        if c is None or d["type"] not in ("s", "fs") or not _ruled(d):
            continue
        r = d["rect"]
        gx0, gy0, gx1, gy1 = (r.y0, r.x0, r.y1, r.x1) if horizontal \
            else (r.x0, r.y0, r.x1, r.y1)
        if abs(gy1 - gy0) < 0.5 and (gx1 - gx0) > 100:
            time_grid.append(round((gy0 + gy1) / 2, 2))
            # ...and each one is drawn the full HEIGHT of its own plot, so its
            # ends are that plot's frame edges. _value_panels' bands are the
            # outermost GRIDLINES, which is a different pair: there is no
            # gridline at the axis zero, and the frame edge is the line the
            # zero label belongs to.
            frame_edges.append(round(gx0, 2))
            frame_edges.append(round(gx1, 2))
            plot_rules.append((gx0, gx1))
    time_grid = sorted(set(time_grid))
    frame_edges = sorted(set(frame_edges))
    tfit, date, frame_win = _time_axis(spans, time_frame, time_grid)
    if tfit is None:
        raise ValueError("lib1: time labels not found")
    ta, tb = tfit
    # One clock per PLOT where the page stacks two. See _panel_clocks.
    panel_clock = _panel_clocks(page, spans, horizontal,
                                _value_panels(page, horizontal))

    # Two plots on one page share the red pen, so colour alone does not say
    # which curve a path is. _value_panels already stopped the chemical plot's
    # ink being concatenated into the pressure — but only the INK. The legend,
    # the tick ladders and the axis fits were all still keyed by colour alone,
    # and on 00949 that is three more defects:
    #
    #   * J475 Conc was never named. setdefault kept "Treating Pressure" for
    #     red, so the chemical channel is not dropped from the chart, it is
    #     dropped from the export — silently, with the comb gone.
    #   * Treating Pressure was fitted through BOTH red ladders, the 0..100
    #     MPa one and the chemical plot's 0..0.3. Stage 1 reports 34.9..60.0
    #     against a chart that runs 0..77.
    #   * the same on 00619, where green collides with DR42430 CONC: BH Prop
    #     Conc ships 3.1..3.8 kg/m3 where the chart draws 409. No comb there
    #     to give it away.
    #
    # So every key below is (colour, panel). A page holding one plot has no
    # bands at all, _panel_of answers 0 for everything, and the keys collapse
    # to the plain colour they were.
    panels = _value_panels(page, horizontal)

    # colored series: name span "<Name> (<unit>)" + same-color numeric ticks
    named = {}
    legend_spans = spans
    if any(x.get("ocr") for x in spans) and not any(
            re.fullmatch(r"(.+?)\s*\(([^)]+)\)", x["t"]) for x in spans
            if x["color"] != 0):
        legend_spans = list(spans) + _ocr_legend_spans(spans)
    for s in legend_spans:
        if s["color"] == 0:
            continue
        m = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", s["t"])
        if m and len(m.group(1)) > 3:
            _nm = _clean_name(m.group(1).strip())
            if s.get("ocr"):
                _nm = _snap_name(_nm)
            # cx is the VALUE-axis position of the legend entry (the spans
            # are already swapped on a landscape page), which is what says
            # WHICH plot on the page this series belongs to.
            named.setdefault((s["color"], _panel_of(s.get("cx"), panels)),
                             {"name": _nm, "unit": m.group(2).strip(),
                              "at": s.get("cx"), "rboxes": s.get("rboxes")})
    # OCR pages only: a page with a text layer reads the leading letter it
    # prints, so there is nothing here to resolve and nothing may move.
    if any(x.get("ocr") for x in spans):
        _resolve_lost_letter(named)
        _reread_clashes(page, named)
    # a black series (e.g. a chemical CONC drawn in black) shares ink with
    # axes/grid, so all black curves are indistinguishable — accept one only
    # when the page has EXACTLY one black-named series (else they'd merge into
    # garbage) and its unit matches a colored series' axis (shared via unit_fit).
    colored_units = defaultdict(set)
    for (_c, _pi), v in named.items():
        colored_units[_pi].add(v["unit"])
    black = defaultdict(list)
    for s in spans:
        if s["color"] != 0:
            continue
        m = re.fullmatch(r"(.+?)\s*\(([^)]+)\)", s["t"])
        _pi = _panel_of(s.get("cx"), panels)
        if m and len(m.group(1)) > 3 and m.group(2).strip() in colored_units[_pi]:
            cand = {"name": _clean_name(m.group(1).strip()),
                    "unit": m.group(2).strip(), "at": s.get("cx")}
            # dedup on the NAME, never on the position: the same black entry
            # printed twice used to collapse to one, and comparing whole
            # dicts would leave two and refuse the series outright.
            if not any(c["name"] == cand["name"] and c["unit"] == cand["unit"]
                       for c in black[_pi]):
                black[_pi].append(cand)
    for _pi, _cands in black.items():
        if len(_cands) == 1:
            named[(0, _pi)] = _cands[0]
    # Which colours print only TWO ticks that the page's own grid vouches for.
    #
    # The kin>=2 rule below is what stops a stray legend word being collected
    # as a tick, and it costs a channel whenever OCR reads only two labels off
    # an axis: 00914 p185 gets [16, 12] for the rate and nothing else, each
    # with one sibling instead of two, so both are dropped, the axis has no
    # fit, and Slurry Rate is gone from the page. 35 of that file's 45
    # treatment charts lose it the same way (#692).
    #
    # A pair is exempted only when the page corroborates it: the two sit on
    # one line, a whole number of the page's gridlines apart, stepping evenly
    # in value. That evidence comes from the OTHER axes, not from the pair.
    _pair_ok = _pair_ladders(spans)

    ticks = defaultdict(list)
    for s in spans:
        # Liberty prints the zero tick of several axes as '-0' (the charting
        # tool's negative zero). Without the optional sign that tick was
        # dropped, so e.g. Treating Pressure came out 15..75 instead of 0..75
        # and Slurry Rate 4..20 instead of 0..20 — every curve on those axes
        # was then placed against the wrong range. '+ 0.0' normalises -0.0.
        if s["color"] != 0 and _is_tick(s["t"]):
            # On an OCR'd page a tick has to LOOK like one: aligned with at
            # least two same-coloured siblings. OCR drops the "J" from the
            # legend's "J475 CONC" and the bare "475" was collected as a tick
            # on the red axis — [475, 1.0, 0.8, 0.6, 0.4, 0.2, 0.0] — which
            # destroys the fit and left the page with no axes at all. A
            # printed tick always has a ladder around it; a legend word does
            # not.
            if s.get("ocr") and s["color"] not in _pair_ok:
                kin = sum(1 for o in spans
                          if o is not s and o["color"] == s["color"]
                          and _is_tick(o["t"])
                          and (abs(o["cx"] - s["cx"]) <= 12
                               or abs(o["cy"] - s["cy"]) <= 12))
                if kin < 2:
                    continue
            ticks[(s["color"], _panel_of(s["cx"], panels))].append(
                (_tick_num(s["t"]), s["cx"], s["cy"]))
    # A black series with its OWN printed tick column. Black numerics are
    # excluded above because axis, grid and title ink is black too, so a black
    # series borrows a colored axis of the same unit (unit_fit below). That
    # borrow is only right when the two axes agree, and on 01397 they do not:
    # Hydr Pressure prints 10..110 running DOWNWARD beside a red 0..100
    # running upward, so reading it off red put a ~14 MPa curve at 90-100 MPa
    # and pinned it to the axis top. Accept a black column only when it looks
    # like a printed axis — see _axis_column — and leave the borrow in place
    # otherwise.
    black_ticks = defaultdict(list)
    for s in spans:
        if s["color"] == 0 and _is_tick(s["t"]):
            black_ticks[_panel_of(s["cx"], panels)].append(
                (_tick_num(s["t"]), s["cx"], s["cy"]))
    for _pi, _bt in black_ticks.items():
        if (0, _pi) in named and _axis_column(_bt):
            ticks[(0, _pi)] = _bt
    # value gridlines: long constant-x strokes. Tick LABELS sit ~12pt off
    # the gridline they annotate (left-aligned text), which biased every
    # value by a constant few units — snap each label to its gridline and
    # fit on true geometry (Carmine's 0422 comparison caught this).
    grid_xs = []
    for d in page.get_drawings():
        c = d.get("color")
        if c is None or d["type"] not in ("s", "fs") or not _ruled(d):
            continue
        r = d["rect"]
        gx0, gy0, gx1, gy1 = (r.y0, r.x0, r.y1, r.x1) if horizontal \
            else (r.x0, r.y0, r.x1, r.y1)
        if abs(gx1 - gx0) < 0.5 and (gy1 - gy0) > 100:
            grid_xs.append(round((gx0 + gx1) / 2, 2))
    grid_xs = sorted(set(grid_xs))
    snap_tol = min((b - a for a, b in zip(grid_xs, grid_xs[1:])),
                   default=0) * 0.45
    # The axis ZERO has no gridline of its own: the plot's bottom edge IS that
    # line and the template does not draw it twice. So the zero label was the
    # one anchor that never snapped, and its raw offset tilted every fit on
    # the page — both proppant concentrations on 00949 p97 report 12 and 23
    # kg/m3 through the third of the stage the chart draws flat on the axis,
    # and the same fit puts the pressure baseline at -1.9 (clipped to 0, so
    # invisible). The panel bands carry those edges; snap to them like any
    # other gridline.
    #
    # snap_tol is taken BEFORE they go in. An edge that coincides with a drawn
    # gridline would otherwise leave a hair-width gap in the ladder and
    # collapse the tolerance to nothing, silently turning snapping off for the
    # whole page — so a coincident edge is dropped instead.
    for _e in frame_edges:
        if all(abs(_e - g) > snap_tol for g in grid_xs):
            grid_xs.append(_e)
    grid_xs = sorted(grid_xs)

    fits = {}
    # OCR pages only. A text-layer page reads every label it prints, so it
    # never needs this — and the v1.5.0 release was gated on those files
    # coming back bit-identical.
    _ocr_page = any(x.get("ocr") for x in spans)
    _grid = _grid_step(ticks) if _ocr_page else None
    if _ocr_page:
        # ...and before any of them is fitted, throw out a label OCR
        # truncated. It is not enough to let the rules below refuse the
        # ladder: on a four-label axis they do not refuse it, they fit
        # through the bad label (00919 p143, #708).
        ticks = {c: _drop_a_misread(_drop_a_lost_digit(v, _grid))
                 for c, v in ticks.items()}
    for _key, pts in ticks.items():
        if len(pts) < 4 and not (_ocr_page and (_arith_ladder(pts)
                                                or _pair_on_the_grid(pts, _grid))):
            continue
        cys = sorted(p[2] for p in pts)
        split = (cys[0] + cys[-1]) / 2
        side = [p for p in pts if p[2] < split] or pts
        if len(side) < 3:
            side = pts
        anchors = _snap_ladder([(v, x) for v, x, _ in side], grid_xs,
                               snap_tol)
        a, b = _fit(anchors)
        if abs(b) > 1e-9:
            vals = [v for v, _, _ in pts]
            lo_v, hi_v = min(vals), max(vals)
            # The clip below uses these as the axis' own range, and on an
            # OCR'd page the ladder is missing ticks — almost always the ZERO,
            # which is the smallest and sits hard against the frame. 00919
            # p111 found [10,15,20,25] for the rate and [300..1500] for the
            # concentrations, so a curve correctly traced FLAT AT ZERO was
            # clipped UP to 300 and reported as 300 kg/m3 of proppant that the
            # chart plainly does not show.
            #
            # An arithmetic ladder says where it starts: if the step divides
            # the lowest label, zero is on this axis and the labels for it
            # were simply not read. Extend to it rather than clip against a
            # floor the chart does not have.
            if any(x.get("ocr") for x in spans) and lo_v > 0:
                lo_v = _ocr_floor(vals, lo_v)
            fits[_key] = (a, b, lo_v, hi_v)
    if not named or not fits:
        raise ValueError("lib1: legend or tick rows not found")
    # share an axis by unit for series without their own tick row (black series).
    # Colored axes only: a black fit is the borrower's own axis, never a donor,
    # so a colored series missing its ticks cannot inherit the black range.
    unit_fit = {}
    for (color, _pi), f in fits.items():
        if color == 0:
            continue
        u = named.get((color, _pi), {}).get("unit", "")
        if u and (_pi, u) not in unit_fit:
            unit_fit[(_pi, u)] = f

    meta = PageMeta()
    # stage labels carry re-frac suffixes/prefixes ("4A", "5B", "HRF 5A",
    # "14A - HRF") — capture the whole token, not just the leading digits,
    # or distinct treatments collide into one stage. The "Stage X of N"
    # chart title is the most explicit form; fall back to a bare token.
    # keep a "Part I/II" continuation tag distinct — same-key charts merge
    # by sample index, which would silently drop the later part. Carmine's
    # naming: "Part I/II" (roman or arabic) -> "Attempt 1/2".
    m = (re.search(rf"{_STAGE}\s+([A-Za-z0-9][A-Za-z0-9\- ]*?)\s+of\s+\d+"
                   r"(?:\s+Part\s+(\w+))?", text, re.I)
         # A trailing ALL-CAPS token belongs to the stage name — Liberty
         # prints "Stage 1A HRF" and "Stage 6A PW", and dropping it merged
         # distinct stages under one label. Uppercase-only and 2-4 letters, so
         # the lowercase "of" in "Stage 01 of 47" (handled above) and ordinary
         # words after the name are not swallowed.
         # The re-frac letter is printed in either case: "Stage 4A" and, on
         # 01732 p207, "Middle Montney Stage 3a" — which this pattern
         # refused, so the re-plug frac of stage 3 filed as no stage (#649).
         #
         # The trailing tag is not always spaced off the number. 01004 p171
         # and p207 print "LMA - Stage 10HRF" and "LMA - Stage 25HRF" with
         # nothing between, and requiring the space refused the whole token:
         # both pages filed as no stage at all and reached Carmine as
         # "Stage ?" (#714). [ \t]* rather than [ \t]+, which is the only
         # difference — checked against every label shape this module has
         # had to read, "Stage 4A HRF", "Stage 6A PW", "Stage 14A - HRF",
         # "Stage HRF 5A", "Stage 3a", "Stage 01 of 47", "Stage 12 MPa" and
         # "Stage 3 Part II" all still read exactly as before.
         or re.search(_STAGE_TOKEN, text))
    if m:
        stage = " ".join(m.group(1).split())
        part = m.group(2)
        if part:
            stage += " " + _attempt(part)
        # ...and then what the chart's own title adds to it (see
        # _TITLE_STAGE): the header is matched first above, and on a page
        # whose header says "Stage N" and whose title says "Stage N <tag>"
        # that was the whole of the label.
        try:
            stage = _stage_from_title(_text_lines(page), stage)
        except Exception:
            pass
        meta.stage = stage
    first = text.strip().splitlines()[0].strip() if text.strip() else ""
    m = re.search(r"^(.*?)\s+Stage\s+", first, re.I)
    meta.title = (m.group(1) if m else first)[:60]
    meta.date = date

    tick_x = [x for pts in ticks.values() for _, x, _ in pts]
    panel_x = defaultdict(list)
    for (_c, _pi), pts in ticks.items():
        panel_x[_pi].extend(x for _, x, _ in pts)
    x_lo, x_hi = min(tick_x) - 10, max(tick_x) + 10
    # Smaller cx is a HIGHER value, so that -10 admits ink ten points above
    # the topmost tick — above the axis maximum by construction. On a page
    # with a text layer that slack is harmless padding. On an OCR'd one it is
    # where the legend's colour swatch and the frame's own top edge live, and
    # it is the whole of the remaining overshoot: 00919 p111 put Slurry Rate's
    # peak at 26.63, which is exactly the value this bound maps to (cx 125.4),
    # against a chart that peaks at 14. Btm Prop Conc reached 1598 the same
    # way while its curve lies flat on zero.
    #
    # Nothing real is lost. Curve ink above the top tick was being clipped to
    # the top tick anyway, so dropping it changes a reported "axis maximum"
    # into the true peak inside the axis.
    if any(x.get("ocr") for x in spans):
        x_lo = min(tick_x)
    tl_cy = [s["cy"] for s in spans if s["color"] == 0 and
             re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", s["t"])]
    if not tl_cy:
        # An elapsed-minutes chart has no clock labels, so the ladder that
        # marks the time axis is the minute ladder instead. Everything below
        # uses these positions to bound the ink and to size the window; with
        # an empty list they raise "min() arg is an empty sequence", which is
        # how a page that now HAS a time axis still came back a failure.
        tl_cy = [cy for _v, cy in _minute_ticks(spans)]
    # Clip curve ink to the plot FRAME, not to the time-LABEL span. The last
    # label sits inside the frame, so a label-span clip threw away every point
    # after it while the export window (taken from the frame) still ran to the
    # frame edge — the stage's last minutes came out empty. Measured on 00374:
    # 110-220s lost off the tail of every stage, 0 off the head, which is
    # exactly what Carmine reported ("the start looks ok").
    if time_frame:
        y_lo, y_hi = time_frame[0] - 10, time_frame[1] + 10
    else:
        y_lo, y_hi = min(tl_cy) - 10, max(tl_cy) + 10

    # each plot's value extent, off the ends of its own time gridlines. The
    # MEDIAN ends, as halliburton_ifs takes them: every gridline runs the
    # frame's full height, and one rule that does not (a border, a marker
    # stem) must not move it.
    _by_plot = defaultdict(list)
    for _g0, _g1 in plot_rules:
        _by_plot[_panel_of((_g0 + _g1) / 2, panels)].append((_g0, _g1))
    plot_ext = {}
    for _k, _rs in _by_plot.items():
        _tops = sorted(r[0] for r in _rs)
        _bots = sorted(r[1] for r in _rs)
        plot_ext[_k] = (_tops[len(_tops) // 2], _bots[len(_bots) // 2])

    _draws = page.get_drawings()
    series = {}
    units = {}
    axes = {}          # name -> (axis_min, axis_max) from the printed ticks
    axis_fit = {}      # name -> (a, b) so the axis can be read AT the frame
    panel_of_name = {}
    for (color_int, panel_i), info in named.items():
        fit = fits.get((color_int, panel_i)) or \
            unit_fit.get((panel_i, info["unit"]))
        if fit is None:
            continue
        a, b, v_lo_ax, v_hi_ax = fit
        my_panel = panel_i if panels else None
        pts = []
        for di, d in enumerate(_draws):
            c = d.get("color")
            if c is None and d["type"] in ("f", "fs"):
                # The 2025-era filings stroke nothing: each curve is a FILLED
                # ribbon — the pen outline as a closed path, fill set and
                # color None. Reading only stroked ink skipped every curve and
                # the whole file reported no data (Carmine's 197 "No
                # extractable data" reports; 01103 draws 6 curves this way,
                # 88,613 items, all six fills matching the legend exactly).
                c = d.get("fill")
            if c is None or d["type"] not in ("s", "fs", "f"):
                continue
            if not _close(c, color_int):
                continue
            if my_panel is not None:
                r = d["rect"]
                mid = ((r.y0 + r.y1) / 2) if horizontal else ((r.x0 + r.x1) / 2)
                if _panel_of(mid, panels) != my_panel:
                    continue          # another plot's curve in the same ink
            # curves are dense polylines (hundreds of items per drawing); an
            # isolated 1-2 item drawing that is one long axis-aligned line is
            # axis/marker ink in the series color — it puts phantom spikes on
            # the curve (Carmine's 00374 rate spikes). Real flat stretches
            # live inside the dense drawings, so they survive this filter.
            sparse = len(d["items"]) <= 2
            hidden = _hidden_spikes(_draws, di, color_int, horizontal)
            for item in d["items"]:
                if item[0] == "l":
                    x1, y1, x2, y2 = item[1].x, item[1].y, item[2].x, item[2].y
                    if horizontal:            # match the swapped span coords
                        x1, y1, x2, y2 = y1, x1, y2, x2
                    aligned = abs(x1 - x2) < 0.01 or abs(y1 - y2) < 0.01
                    seg = max(abs(x1 - x2), abs(y1 - y2))
                    if color_int == 0:
                        # black series shares ink with axes/grid: drop long
                        # axis-aligned segments (frame + gridlines)
                        if aligned and seg > 5:
                            continue
                    elif sparse and aligned and seg > 10:
                        continue
                    for _p in ((x1, y1), (x2, y2)):
                        if not hidden or \
                                (round(_p[0], 3), round(_p[1], 3)) not in hidden:
                            pts.append(_p)
                elif item[0] == "c":
                    ax, ay, bx, by = item[1].x, item[1].y, item[4].x, item[4].y
                    if horizontal:
                        ax, ay, bx, by = ay, ax, by, bx
                    pts.append((ax, ay)); pts.append((bx, by))
        if len(pts) < 40:
            continue
        arr = np.array(pts)
        # x_lo is the GLOBAL top tick across every colour, so ink above THIS
        # series' own top still gets in — GORV read 80.22 against a printed
        # 0..75 because magenta's own 75 sits below the page's highest tick.
        # Each series is bounded by its own ladder: the position its maximum
        # tick occupies, with a point of slack for pen width.
        # ...and by its own PLOT. The extent above is the page's, and on a
        # two-plot page it reaches across the gap into the other chart.
        _xs = panel_x.get(panel_i) or tick_x
        x_lo_c, x_hi_c = min(_xs) - 10, max(_xs) + 10
        if _ocr_page:
            x_lo_c = min(_xs)
        # ...but where the page RULES its plot, the frame is the bound. The
        # slack above is ten points past the outermost tick label of ANY
        # colour in the plot, which is a guess at the frame from where text
        # happens to sit, and it is wrong both ways:
        #   * FracPro's sheet stacks three labels at the top gridline, the
        #     highest well above the frame, with the legend's swatches drawn
        #     just above that. 00748 p156 read each dashed swatch into its
        #     series: both proppant concentrations spiked to their axis top
        #     where the curves run far below it (Carmine, #685).
        #   * a plot whose only ladder is the TOP row of a stack has every
        #     label ~11pt above its line, the zero's too, and ten points under
        #     it stops short of the frame's bottom edge: a curve lying on
        #     zero was cut off.
        # The time gridlines are ruled the full height of their own plot, so
        # their ends ARE the frame; two points of slack hold a pen pinned to
        # it. Ink past the frame is clipped off the sheet anyway.
        _ext = plot_ext.get(panel_i)
        if _ext:
            x_lo_c = _ext[0] - FRAME_INK_SLACK
            x_hi_c = _ext[1] + FRAME_INK_SLACK
        if any(x.get("ocr") for x in spans) and abs(b) > 1e-9:
            x_lo_c = max(x_lo_c, (v_hi_ax - a) / b - 1.0)
            # ...and the same at the BOTTOM, which was missing.
            #
            # x_hi stops ten points below the lowest tick anyone READ, and on
            # an outlined page the tick nobody reads is almost always the
            # zero: 00913 p133 prints 0 on all five ladders and OCR returns
            # none of them, so red comes back [16..80] and the greens
            # [300..1500]. The axis is already extended down to zero — that
            # is what the step-divides-the-lowest-label rule above does — but
            # the INK was still cut off a step higher, so every curve lost its
            # bottom. Treating Pressure bottomed at 13.5 on a chart that
            # starts at 2, and both proppant concentrations read a floor of
            # ~193 kg/m3 through the third of the stage where the sheet plainly
            # draws them flat at zero.
            #
            # So bound each series at the position its own axis MINIMUM
            # occupies, the mirror of the line above. Ink below that is still
            # clipped to v_lo_ax, so the frame edge cannot push a curve
            # negative.
            x_hi_c = max(x_hi_c, (v_lo_ax - a) / b + 1.0)
        keep = ((arr[:, 0] >= x_lo_c) & (arr[:, 0] <= x_hi_c) &
                (arr[:, 1] >= y_lo) & (arr[:, 1] <= y_hi))
        arr = arr[keep]
        if len(arr) < 40:
            continue
        _ta, _tb = (panel_clock[panel_i][0] if panel_i in panel_clock
                    else (ta, tb))
        t = _ta + _tb * arr[:, 1]
        # clamp to the axis' own tick range: ink at the frame edge maps a
        # hair outside the scale and shows up as impossible negatives in
        # the CSV (Carmine's 0422 sample never goes below the axis)
        v = np.clip(a + b * arr[:, 0], v_lo_ax, v_hi_ax)
        order = np.argsort(t, kind="stable")
        # Two colours can arrive under ONE name when OCR drops a word: 00915
        # p108 reads both greens as "Prop Conc" because the second one's "Btm"
        # was never read, and this dict silently kept one of them. A whole
        # traced channel disappeared with nothing to say it had.
        #
        # The missing word is read back where the page allows it (see
        # _reread_clashes); where it does not, this module refuses to guess a
        # name it cannot see ("H Prop Conc" stays ambiguous rather than being
        # called BH).
        # So keep the data and number the clash: a channel Carmine can see and
        # rename beats one he never learns existed. OCR pages only, so a
        # text-layer file cannot change.
        _name = info["name"]
        if _name in series and (_ocr_page or len(panels) > 1):
            _k = 2
            while f"{_name} #{_k}" in series:
                _k += 1
            _name = f"{_name} #{_k}"
        series[_name] = (t[order], v[order])
        units[_name] = info["unit"]
        # This channel is one the black-axis fix changed. Say so ON the chart,
        # because the correction reaches data the client already has: builds
        # before 1.0.0 read a black series off a coloured axis of the same
        # unit, so any CSV exported earlier carries wrong numbers for it. The
        # value being shown NOW is right — it is the old export that is not,
        # The chart's OWN axis range for this curve, straight off its printed
        # tick labels. The Lab plots against this instead of guessing a top
        # from the data, so our y axis reads the same as the source report.
        axes[_name] = (float(v_lo_ax), float(v_hi_ax))
        axis_fit[_name] = (float(a), float(b))
        panel_of_name[_name] = panel_i
    if not series:
        raise ValueError("lib1: no curves matched")

    # window = the labeled time span, matching Carmine's own exports: his
    # sample starts exactly at the first time label, not at the first ink
    if frame_win:
        t_lo, t_hi = frame_win
    else:
        label_ts = [ta + tb * cy for cy in tl_cy]
        t_lo, t_hi = min(label_ts), max(label_ts)
    if panel_clock:
        # Each plot's own frame, and the window is the span of all of them:
        # the chemicals plot on 00748 p156 starts later than the treatment
        # plot above it and runs past its end.
        _used = [panel_clock[p][1] for p in set(panel_of_name.values())
                 if p in panel_clock]
        if _used:
            t_lo = min(w[0] for w in _used)
            t_hi = max(w[1] for w in _used)
    n = int(t_hi - t_lo)
    if not (60 < n < 100000):
        t_lo = min(t.min() for t, _ in series.values())
        t_hi = max(t.max() for t, _ in series.values())
        n = int(t_hi - t_lo)
    if not (60 < n < 100000):
        raise ValueError(f"lib1: implausible duration {n}s")
    meta.duration_min = n / 60.0
    # The date and the clock now come from the SAME instant.
    #
    # start_time has always been read off t_lo, the window's own start, while
    # the date came from whichever label the axis fit happened to anchor on.
    # On a chart that crosses midnight those are different days: 00915 p107
    # runs 23:17 -> 01:27, its 23:17 label has no date beside it, and the page
    # came back "2022-04-24 23:16" — a day after the chart it belongs to, and
    # after the stage that follows it. t_lo is absolute seconds on the same
    # epoch the labels were converted into, so the day is simply read back
    # out of it and the two can no longer disagree.
    # ROUNDED to the second, not truncated.
    #
    # t_lo is a fit through label centroids and lands a hair either side of
    # the second it means — 35099.9997 for a chart the sheet labels 09:45.
    # Truncating that gives 09:44:59, and every Liberty start time came out a
    # second short: 19:59:59 for a printed 20:00, 01:49:59 for 01:50.
    #
    # A second is nothing until the chart starts at midnight. Then 00:00:00
    # truncates to 23:59:59 on the day BEFORE, the date moves back with it,
    # and the stage looks like it begins a day early — which trips the
    # backwards-clock warning on a chart whose clock is perfect. Carmine
    # found it on 00269 stage 15: the axis reads 2023/01/17 00:00 and we
    # reported Jan 16, so the flag pointed at stage 16 for stage 15's date.
    _d0, _clk = _stamp(t_lo)
    if date:
        meta.date = _d0
    meta.start_time = _clk
    # chart geometry in PAGE coordinates for the synced original-chart view:
    # elapsed seconds e -> page coord along `axis` = (t_lo + e - ta) / tb;
    # v0/v1 span the plot across the other dimension. (For landscape pages
    # the swapped span coords mean the time map applies to page-x and the
    # tick extent to page-y — which is exactly what axis/v0/v1 encode.)
    # Ghost/compare stretches the page so v0..v1 fills our plot rect, and the
    # Lab draws each curve against its printed tick range. Those only agree if
    # v0/v1 are the page coords where the axis READS those tick values.
    # min/max of the gridlines is not that: there is no gridline at the axis
    # zero, so the lowest one sits ~11% of the span above it and the backdrop
    # rode up by that much. Invert each series' own fit instead and take the
    # median, so one noisy axis can't drag the frame.
    # geom puts the ORIGINAL PAGE behind our plot, and one rectangle cannot
    # stand for two charts sitting one above the other. Quote the FIRST plot —
    # the treatment chart, which is the one the ghost view exists for — and
    # leave the other plot's channels without a frame, exactly as
    # halliburton_ifs leaves a channel whose axis it drops. The Lab draws
    # those against their printed tick range (meta.axes) instead.
    _prim = min((v for v in panel_of_name.values() if v is not None),
                default=None)
    edges_lo, edges_hi = [], []
    for _n, (fa, fb) in axis_fit.items():
        if abs(fb) < 1e-12 or panel_of_name.get(_n) != _prim:
            continue
        lo_v, hi_v = axes[_n]
        edges_lo.append((lo_v - fa) / fb)
        edges_hi.append((hi_v - fa) / fb)
    if edges_lo and edges_hi:
        edges_lo.sort(); edges_hi.sort()
        p_lo = edges_lo[len(edges_lo) // 2]
        p_hi = edges_hi[len(edges_hi) // 2]
        v_lo_f, v_hi_f = min(p_lo, p_hi), max(p_lo, p_hi)
    else:
        v_lo_f = min(grid_xs) if grid_xs else x_lo
        v_hi_f = max(grid_xs) if grid_xs else x_hi
    if _prim in panel_clock:
        # the ghost view backs the FIRST plot, so it runs on that plot's clock
        (ta, tb), _w = panel_clock[_prim]
    meta.geom = {"axis": "x" if horizontal else "y",
                 "ta": float(ta - t_lo), "tb": float(tb),
                 "v0": float(v_lo_f), "v1": float(v_hi_f)}
    samples = np.arange(int(n / sample_sec)) * sample_sec
    # diagnostic: where each curve's INK actually starts/ends relative to the
    # export window, so truncated heads/tails can be measured rather than eyeballed
    meta.ink = {name: (float(t.min() - t_lo), float(t.max() - t_lo))
                for name, (t, _v) in series.items()}
    meta.window = float(n)
    data = {name: _resample(t - t_lo, v, samples) for name, (t, v) in series.items()}
    # The plot frame runs a little past the last recorded point, and the window
    # is taken from the frame so the opening ramp is never clipped. That left
    # 1-3 minutes of EMPTY rows at the end of every stage — what Carmine saw as
    # "not getting the ends of the pressure and rates". Trim to the last sample
    # any channel actually reaches. The head is deliberately untouched: t=0
    # must stay at the frame edge or the ramp start comes back off.
    if data:
        fin = np.zeros(len(samples), dtype=bool)
        for v in data.values():
            fin |= np.isfinite(np.asarray(v, dtype=float))
        if fin.any():
            last = int(np.nonzero(fin)[0][-1]) + 1
            if last < len(samples):
                samples = samples[:last]
                data = {k: np.asarray(v)[:last] for k, v in data.items()}
                meta.duration_min = (last * sample_sec) / 60.0
                meta.window = float(last)
    # printed axis range per curve; the Lab plots against these so its y
    # axis matches the source report instead of a value-derived guess.
    # axes_frame is the same axis read AT the plot-frame edges (what geom
    # v0/v1 spans) — ghost mode stretches the page between those edges, so
    # this is the range our curves must be placed against to sit on the ink.
    meta.axes = axes
    meta.axes_frame = {n: (af[0] + af[1] * v_lo_f, af[0] + af[1] * v_hi_f)
                       for n, af in axis_fit.items()
                       if panel_of_name.get(n) == _prim}
    return meta, samples, data, units
