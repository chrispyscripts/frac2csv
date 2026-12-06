"""A mudlog read from its PDF printout alone, with the printout's own legend.

    import mudlog_pdf
    reading = mudlog_pdf.read("log.pdf")

The reading has the mudlog answer key's fields (mudlog_key.py), so it can
be marked against the key of a log whose file we have:

  depth    the depth labels down the log give the range and map every log
           page to depth (wellsight_print.stitch); pages run on from one to
           the next
  header   the pages before the log, and the first log page above the log:
           rows of "Label: value", named by log_vocab ("Company:" under
           OPERATOR is the operator)
  text     every line of text on the log pages, at the depth of its top
  rocks    each picture on the log that is one of the legend's rock
           patterns, at its depths; where several are drawn at one depth
           (a percentage column beside the rock column, a cross-section)
           the rock drawn widest wins
  symbols  each picture that is one of the legend's symbols, at the depth
           of its top edge (a symbol hangs from its depth)
  intervals the pictures of the legend's intervals, slide / rotate and
           reservoir quality, as the runs they draw down their column
  tracks   the log's columns: between the long lines down the log, titled
           by the header row over them
  slide    where the log marks the hole as slid rather than rotated (its
           Slide / Rotate column, or slide symbols): the record and values
           the converter keeps for a log's SLIDE curve (read_slide)
  curves   each curve caption (a name, in the curve's colour, between the
           scale's two ends; again lower down where the scale changes)
           names the lines of its colour in the track between the long lines
           either side of it. Their position across the track is the
           reading. LogViewer draws each curve twice: a main line held inside
           the track and a thin line one scale width off it that the PDF
           keeps whole past the track's edge, so a reading past its scale is
           read exactly (read_line). With one line only, a line that runs off
           one end and comes back in from the other has wrapped
           (wellsight_scales.read_drawn)

Nothing here knows one program's patterns, symbols or colours: those come
from the legend and the captions. A picture the printout's legend leaves
out can be looked up in a library of other printouts' legends
(validation-tools/pdf_legend_library.py). The printouts read so far are
WellSight LogViewer's; the legend and caption reading is the part meant to
carry over to others.

Needs PyMuPDF.
"""
import bisect
import collections
import math
import re
import statistics

import log_vocab as V
import pdf_legend as L
import wellsight_scales as wscale

READER = "frac2csv mudlog_pdf 1"
STEP = 0.1              # m: curves are read at this spacing
GAP_PT = 12.0           # header words further apart than this on a row are separate fields
CAPTION_M = 0.1         # m: a scale starts this far above its caption's top
FILL_M = 1.5            # a gap in a curve's line (a dashed line) up to this long is filled straight


# ---------------------------------------------------------------- depth

def _depth_range(doc):
    """(top, bottom, metres per point) as the printout's depth labels give
    them, widened by one label step each way (the log runs on past its first
    and last label), or None"""
    import wellsight_print as wp
    lines = []
    for pg in doc:
        ax = wp.page_axis(pg, 1, 99999, whole=len(doc) == 1)
        if ax and len(ax[3]) >= 5:
            lines.append((abs(ax[1]), [d for _c, d in ax[3]]))
    if not lines:
        return None
    # the log's pages share one scale; a header page's numbers do not (the
    # scale most labels are on: a log stitched into one long page has a
    # page of its own labels and maybe more header pages than that)
    scale = wp.common_scale([(s, len(on)) for s, on in lines])
    ds = sorted({d for s, on in lines if abs(s - scale) <= 0.02 * scale for d in on})
    if not ds:
        return None
    gaps = sorted(b - a for a, b in zip(ds, ds[1:]) if b > a)
    step = gaps[len(gaps) // 2] if gaps else 0.0
    # a page whose best row of numbers is some other (three stray numbers
    # can span more depth than its labels): its depth labels are a row of
    # the log's scale whose numbers step by the log's label step
    if step > 0:
        more = set()
        for pg in doc:
            for _axis, _key, a, _b, on in wp.page_lines(pg, 1, 99999):
                vs = sorted(d for _c, d in on)
                if len(vs) >= 4 and abs(abs(a) - scale) <= 0.02 * scale \
                        and all(abs(v / step - round(v / step)) < 0.01 for v in vs):
                    more.update(vs)
        ds = sorted(set(ds) | more)
    return ds[0] - step, ds[-1] + step, scale


def depth_range(doc):
    """the log's range as its printout's depth labels give it: (top,
    bottom) or None"""
    r = _depth_range(doc)
    return r[:2] if r else None


def _labelled_range(doc, pages, rng):
    """the range again, from every depth label that sits at its own depth
    on the pages as stitched: the first and last pages of a log carry too
    few labels to be counted on their own"""
    import wellsight_print as wp
    lo, hi = rng
    found = []
    for P in pages:
        for v, x, y in wp._labels(doc[P.page - 1], lo - 1000, hi + 1000):
            if abs(P.depth(x, y) - v) < 0.3:
                found.append(v)
    found = sorted(set(found))
    if len(found) < 2:
        return rng
    gaps = sorted(b - a for a, b in zip(found, found[1:]))
    step = gaps[len(gaps) // 2]
    return min(lo, found[0] - step), max(hi, found[-1] + step)


class Page:
    """one log page's map to the stitched log: depth down, across"""

    def __init__(self, pl):
        self.page = pl["page"]
        self.lo, self.hi = pl["from"], pl["to"]
        dm, ac = pl["depth"], pl["across"]
        self.a, self.b, self.dc = dm["a"], dm["b"], dm["coord"]
        self.origin, self.sign = ac["origin"], ac["sign"]

    def depth(self, x, y):
        return self.a * (x if self.dc == "x" else y) + self.b

    def across(self, x, y):
        return self.sign * ((y if self.dc == "x" else x) - self.origin)

    def on(self, d, pad=0.0):
        return self.lo - pad <= d <= self.hi + pad

    def extent(self, rect):
        """the depths at the page's two edges"""
        e0, e1 = (rect.x0, rect.x1) if self.dc == "x" else (rect.y0, rect.y1)
        return tuple(sorted((self.a * e0 + self.b, self.a * e1 + self.b)))


# ---------------------------------------------------------------- header and text

def rows_of(pg, keep=None, whole=False):
    """the page's words in rows, top to bottom, each row left to right;
    keep(word) chooses the words, if given. whole: also the letters a box
    clips (a value longer than its box is read to its end)"""
    found = _words(pg) if whole else pg.get_text("words")
    words = sorted((w for w in found if keep is None or keep(w)),
                   key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows = []
    for w in words:
        yc = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - yc) < 3:
            rows[-1][1].append(w)
        else:
            rows.append([yc, [w]])
    return [sorted(r[1], key=lambda w: w[0]) for r in rows]


def _words(pg):
    """the page's words as get_text("words") gives them, but also with the
    letters a box clips, and cut where the letters of a word stand apart
    (two fields printed with no space between them: "2692.00mTotal")"""
    import fitz
    out = []
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_MEDIABOX_CLIP
    for bi, b in enumerate(pg.get_text("rawdict", flags=flags)["blocks"]):
        for li, ln in enumerate(b.get("lines", [])):
            k = 0
            for sp in ln["spans"]:
                word, prev = [], None
                for ch in sp["chars"] + [None]:
                    gap = 0.0
                    if ch is not None and prev is not None:
                        r = ch["bbox"]
                        gap = max(r[0] - prev[2], prev[0] - r[2], r[1] - prev[3], prev[1] - r[3])
                    if ch is None or ch["c"].isspace() or (word and gap > 0.25 * sp["size"]):
                        if word:
                            x0 = min(c["bbox"][0] for c in word)
                            y0 = min(c["bbox"][1] for c in word)
                            x1 = max(c["bbox"][2] for c in word)
                            y1 = max(c["bbox"][3] for c in word)
                            out.append((x0, y0, x1, y1, "".join(c["c"] for c in word), bi, li, k))
                            k += 1
                        word = []
                    if ch is not None and not ch["c"].isspace():
                        word.append(ch)
                        prev = ch["bbox"]
    return out


def _chunk_words(row):
    """a row's words in runs, split where they stand apart"""
    out, cur = [], [row[0]]
    for w in row[1:]:
        if w[0] - cur[-1][2] > GAP_PT:
            out.append(cur)
            cur = [w]
        else:
            cur.append(w)
    out.append(cur)
    return out


def chunks(row):
    """a row's words split where they stand apart"""
    return [" ".join(w[4] for w in c) for c in _chunk_words(row)]


def _labelled(words, box):
    """a run of words -> [(label or None, value words)]: a label ends with
    ":", and is the longest run of words before it that log_vocab knows
    (else the one word). A colon log_vocab does not know after other words,
    or a label straight after the label, is part of the value ("Acme
    Energy Ltd.: Attn ...", "Location: Surface: 01-02-3-4W5")"""
    out, label, start, field = [], None, 0, None
    # "WELL LICENCE No. 99X003": a label ending in "No." or "#" with no
    # colon, its value straight after it, at the start of the run (also
    # "NO.99X001" in one word, and "NO," with a comma)
    split = []
    for w in words:
        m = re.match(r"(?i)^(no[.,]|#)(\w.*)$", w[4])
        split += [w[:4] + (m.group(1),) + w[5:], w[:4] + (m.group(2),) + w[5:]] if m else [w]
    if split and not any(":" in w[4] for w in split):
        for n in range(min(6, len(split) - 1), 0, -1):
            t = " ".join(w[4] for w in split[:n])
            if re.search(r"(?i)(\bno[.,]?|#)$", t) and V.header(t, box)["key"]:
                return [(t, split[n:])]
    for j, w in enumerate(words):
        if not w[4].endswith(":") or len(w[4]) < 2:
            continue
        n, known = 1, False
        for k in range(min(6, j + 1), 0, -1):
            t = " ".join(x[4] for x in words[j - k + 1:j + 1])
            h = V.header(t, box)["key"]
            if h is None and field == "logged_interval_top":
                h = V.header(t, "LOGGED INTERVAL")["key"]      # "Logged Interval: 865 m To: 2607 m"
            if h:
                n, known, field = k, True, h
                break
        lo = max(start, j - n + 1)
        if label is not None and (not known or lo == start):
            continue
        if label is None and not known and lo > start:
            continue                # "Acme Energy Ltd.: Attn": a colon inside a value
        if lo > start or label is not None:
            out.append((label, words[start:lo]))
        label, start = " ".join(x[4] for x in words[lo:j + 1]), j + 1
    out.append((label, words[start:]))
    return [(l, v) for l, v in out if l is not None or v]


def pieces(text, box):
    """a row's text -> [(label or None, value)] (see _labelled)"""
    words = [(i, 0, i + 1, 1, t) for i, t in enumerate(text.split())]
    return [(l, " ".join(w[4] for w in v)) for l, v in _labelled(words, box)]


def _wrapped(run, nxt, box):
    """a label printed over two lines: this run of words starts it ("Bottom
    Hole 294.90 m NORTH ...") and a run on the next line ends it
    ("Coordinates: OR 692.6 m ..."), the two parts of the label ending
    at one place across, the values right of it. -> (index of the run in nxt, label, the first line's value words) or
    None"""
    for k, other in enumerate(nxt):
        found = _labelled(other, box)
        if not found or found[0][0] is None:
            continue
        end = other[len(found[0][0].split()) - 1][2]     # the label's right end: the first line's label ends by it
        lead = [w for w in run if w[2] <= end + 6]
        rest = [w for w in run if w[2] > end + 6]
        if (not lead or any(w[0] <= end for w in rest) or other[0][0] > lead[-1][2]
                or any(w[4].endswith(":") for w in lead)):
            continue
        label = " ".join(w[4] for w in lead) + " " + found[0][0]
        if V.header(label, box)["key"]:
            return k, label, rest
    return None


def read_header(pages):
    """pages: [page or (page, keep)], keep choosing the page's words that
    are header (the part of the first log page above the log).

    A field is read where its label first is: a label met again later (the
    licence on two pages) adds nothing. A value may stand apart from its
    label, go on onto the next lines that start where it did, and a label
    may be printed over two lines."""
    out, done = {}, set()
    text = lambda ws: " ".join(w[4] for w in ws)

    def put(field, unit, value, sep):
        if field is None or not value:
            return
        out[field] = out[field] + sep + value if out.get(field) else value
        if unit and re.search(r"\d$", out[field]):
            out[field] += " " + unit

    for pg in pages:
        pg, keep = pg if isinstance(pg, tuple) else (pg, None)
        box, prev, prev_y = None, {}, None
        rows = rows_of(pg, keep, whole=True)
        early = {}                                   # (row, run) -> (label, value words) begun on the row above
        for i, row in enumerate(rows):
            runs = _chunk_words(row)
            whole = text(row).strip()
            y = (row[0][1] + row[0][3]) / 2
            if prev_y is not None and y - prev_y > 2.2 * max(w[3] - w[1] for w in row):
                prev = {}                            # a gap: the lines above are done
            prev_y = y
            if len(runs) == 1 and ":" not in whole and V.key("header box", whole):
                box, prev = whole, {}
                continue
            cur, dangling, last = {}, None, None     # dangling: (field, unit) of a label still waiting for its value
            for ci, run in enumerate(runs):
                hit = next((f for vx, f in prev.items() if abs(vx - run[0][0]) <= 4), None)
                if hit and (i, ci) not in early and last is None:   # no label before it on its line
                    put(hit, None, text(run), "\n")         # the next line of a value (whatever it holds)
                    cur[run[0][0]] = hit
                    continue
                found = _labelled(run, box)
                if (len(found) == 1 and found[0][0] is None and ci + 1 < len(runs)
                        and V.header(text(run), box)["key"]):
                    found = [(text(run), [])]                # a label with no colon, its value apart: "RIG No.   11"
                elif dangling and found[0][0] is not None and not V.header(found[0][0], box)["key"]:
                    found = [(None, run)]                    # "Location:   Surface: 01-02-3-4W5": all the value
                begun = early.get((i, ci))
                if begun and found[0][0] is not None:
                    found = [(begun[0], found[0][1])] + found[1:]
                elif found[0][0] is None and i + 1 < len(rows):
                    w = _wrapped(run, _chunk_words(rows[i + 1]), box)
                    if w:
                        early[(i + 1, w[0])] = (w[1], w[2])
                        continue
                for j, (label, vw) in enumerate(found):
                    if label is None:
                        if dangling:
                            put(dangling[0], dangling[1], text(vw), "\n")
                            cur[vw[0][0]] = dangling[0]
                            dangling = None
                        continue
                    h = V.header(label, box)
                    if h["key"] is None and last == "logged_interval_top":
                        h = V.header(label, "LOGGED INTERVAL")         # "Logged Interval: 865 m   To: 2607 m"
                    field, dangling, last = h["key"], None, h["key"]
                    if field is None or (field in done and out.get(field)):
                        continue
                    done.add(field)
                    value = text(vw)
                    if begun and j == 0:
                        value = "\n".join(v for v in (text(begun[1]), value) if v)
                    put(field, h["unit"], value, " ")
                    if vw:
                        cur[vw[0][0]] = field
                    else:
                        dangling = (field, h["unit"])
            prev = cur
    return out


def read_text(doc, pages):
    text = []
    for P in pages:
        pg = doc[P.page - 1]
        for b in pg.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                s = "".join(sp["text"] for sp in ln["spans"]).strip()
                if not s:
                    continue
                x0, y0, x1, y1 = ln["bbox"]
                d = min(P.depth(x0, y0), P.depth(x1, y1))
                if P.on(d, 0.5):
                    a0, a1 = sorted((P.across(x0, y0), P.across(x1, y1)))
                    text.append({"depth": round(d, 3), "text": s, "across": [round(a0, 1), round(a1, 1)],
                                 "height": round(abs(P.depth(x1, y1) - P.depth(x0, y0)), 3)})
    return text


# ---------------------------------------------------------------- descriptions
# What the wellsite geologist wrote along the log: the sample descriptions
# ("972 - 1000m Shale (70%): lt - m gy ...; SS (30%): ...", or a description
# placed at its depth: "SH med-dk gy, sbblky ...") and other remarks ("Landing
# point reached @ 6:15 hrs", "Drill out: 147.0m MD"). A description's depths
# are the range it starts with, else where it sits along the log.

DESC_RANGE = re.compile(r"^\s*(\d{2,5}(?:\.\d+)?)\s*(?:m\b\.?)?\s*(?:-|–|—|to)\s*(\d{2,5}(?:\.\d+)?)\s*(?:m\b\.?)?[\s:,]*", re.I)
# a rock as wellsite geologists write it; the first word of a description or
# of one of its parts ("...; SS (30%): ...")
LITH_WORDS = [
    (r"sh(?:ale)?|shl", "shale"), (r"ss|sst|s(?:and)?st(?:one)?|sandstone", "sandstone"),
    (r"slt?st(?:one)?|siltstone|silt", "siltstone"), (r"ls|lst|l(?:ime)?st(?:one)?|limestone", "limestone"),
    (r"dol(?:o|omite)?", "dolomite"), (r"cly(?:st)?|clst|clay(?:stone)?", "claystone"),
    (r"mdst|mudst(?:one)?|mudstone", "mudstone"), (r"anhy(?:d|drite)?", "anhydrite"), (r"coal", "coal"),
    (r"bent(?:onite)?", "bentonite"), (r"cgl|congl(?:omerate)?", "conglomerate"), (r"salt", "salt"),
    (r"chert|cht", "chert"), (r"marl(?:stone)?", "marlstone"), (r"gyp(?:sum)?", "gypsum"),
]
# (not a depth by it: "SS -27.3m" is sub-sea, "TVD 740.2m" a depth)
# (a share can come first: "60 Shale dark gray", "60% SH", or a range of
# them, "14-29 Claystone", which is not taken as the share)
_LITH = re.compile(r"^\s*(?:(?P<pre>\d{1,3})\s*%?\s+|\d{1,3}\s*-\s*\d{1,3}\s*%?\s+)?(?P<rock>" + "|".join(w for w, _r in LITH_WORDS)
                   + r")\b(?!\s*:?\s*[-+]?\d+(?:\.\d+)?\s*m\b)(?!\s*:?\s*[-+]\s*\d)\.?\s*:?\s*(?:\(\s*~?\s*(?P<p1>\d{1,3})\s*%\s*\)|~?\s*(?P<p2>\d{1,3})\s*%)?", re.I)
_CAPTIONS = re.compile(r"\((?:API|gAPI|units?|min/m|m/hr|m/h|cps|kdaN|kPa|%|ppm)\)", re.I)
_SURVEY_NOTE = re.compile(r"\b(?:DS|INC|INCL|AZ|AZI|AZM)\s*:?\s*[\d.]+\s*°?|\bMD\s*:?\s*[\d.]+\s*m?\s*(?:TVD|INC)|\bTVD\s*:?\s*[\d.]+\s*m?\s*(?:SSL|SS|VS)\b"
                          r"|\bsub\s*sea\s*\(|\bTVD\s*\(m\)", re.I)


# a header box's fields ("Well Name: ...", "Spud Date: ...", "Bottom Hole
# Coordinates:"): the well's particulars, not a remark along it
_HEADER_FIELD = re.compile(r"^\s*(?:well\s*name|location|surface\s*location|licen[cs]e(?:\s*(?:number|no\.?|#))?|spud(?:\s*date)?|"
                           r"drilling\s*(?:completed|commenced|fluid)|type\s*of\s*drilling\s*fluid|rig(?:\s*release)?|company|operator|"
                           r"formation|ground\s*elev\w*|g\.?l\.?|k\.?b\.?(?:\s*elev\w*)?|elevations?|logged\s*interval|logged\s*by|"
                           r"(?:surface|bottom\s*hole|bh|lp|landing\s*point)\s*coord\w*|region|field|pool|area|province|contractor|"
                           r"(?:wellsite\s*)?geologists?|mud\s*loggers?|loggers?|uwi|total\s*depth|td|date|scale|units|"
                           r"(?:hole|casing|bit)\s*size|mud\s*type|cwi)\b[^:]{0,24}:", re.I)


def keep_remark(t):
    """a remark worth keeping: not a header field, a label with nothing after
    it, a survey station's label or curves' captions"""
    t = t.strip()
    if _HEADER_FIELD.match(t) or t.endswith(":") or re.search(r"\b(?:spud|g\.l\.|k\.b\.|licen[cs]e\s*(?:no\.?|number|#)?)\s*:", t, re.I):
        return False
    if _SURVEY_NOTE.search(t) or len(re.findall(r"[A-Za-z]", t)) < 12:
        return False
    return not (len(_CAPTIONS.findall(t)) >= 2 or (_CAPTIONS.search(t) and len(t) < 40))


def classify_comment(t):
    """(kind, rocks) for a piece of the geologist's text, or None to leave
    it out: a description names a rock; anything else is a remark if
    keep_remark keeps it"""
    rocks = lith_mix(t)
    if rocks and _SURVEY_NOTE.search(t) and len(t) < 80:
        rocks = {}                         # "SS +3.75 INC 90.48 AZ 90.44 MD ...": a station's label
    if rocks:
        return "description", rocks
    return ("note", {}) if keep_remark(t) else None


def _rock_of(word):
    for w, r in LITH_WORDS:
        if re.fullmatch(w, word, re.I):
            return r
    return None


def lith_mix(text):
    """the rocks a description names, each with its share: {rock: %}. Parts
    ("; SS (30%): ...") each start with a rock; one rock named with no share
    is all of it. Rocks named with no shares besides others get None: what
    each is of the rest is not said (the first named is taken as the main)"""
    t = DESC_RANGE.sub("", text, count=1)
    parts = [x for x in re.split(r";|(?<=\.)\s+(?=[A-Z])|\s{3,}", t) if x.strip()]
    got, loose = {}, []
    for part in parts:
        m = _LITH.match(part)
        if not m:
            continue
        r = _rock_of(m.group("rock"))
        pct = m.group("p1") or m.group("p2") or m.group("pre")
        if not r:
            continue
        if pct and 0 < int(pct) <= 100:
            got[r] = got.get(r, 0) + int(pct)
        elif r not in got and r not in loose:
            loose.append(r)
    loose = [r for r in loose if r not in got]
    if len(loose) == 1 and sum(got.values()) < 100:
        got[loose[0]] = 100 - sum(got.values())          # the one rock left: the rest of it
    else:
        for r in loose:
            got[r] = None
    return got


def main_rock(mix):
    """the rock a description is mostly: the largest share, else the first named"""
    if not mix:
        return None
    shared = [(v, r) for r, v in mix.items() if v is not None]
    return max(shared)[1] if shared else next(iter(mix))


def _lines_on(doc, pages):
    """the log pages' lines of text: {page, text, d0, d1, a, h, step},
    depths along the log, the place across it, the line's height, and the
    step across to the next line of its block in the PDF (0: none)"""
    out = []
    for P in pages:
        pg = doc[P.page - 1]
        for b in pg.get_text("dict")["blocks"]:
            ls = []
            for ln in b.get("lines", []):
                t = "".join(sp["text"] for sp in ln["spans"]).strip()
                if not t:
                    continue
                x0, y0, x1, y1 = ln["bbox"]
                d0, d1 = sorted((P.depth(x0, y0), P.depth(x1, y1)))
                a0, a1 = sorted((P.across(x0, y0), P.across(x1, y1)))
                ls.append({"page": P.page, "text": re.sub(r"\s{2,}", "   ", t), "d0": d0, "d1": d1,
                           "a": (a0 + a1) / 2, "h": a1 - a0, "step": 0.0, "on": P.on(d0, 0.5)})
            for k in range(len(ls) - 1):
                ls[k]["step"] = ls[k + 1]["a"] - ls[k]["a"]
            out += [l for l in ls if l["on"]]
    return out


def _starts(t):
    return bool(DESC_RANGE.match(t) and re.search(r"[A-Za-z]", t[:40])) or bool(_LITH.match(t))


def _paragraphs(lines):
    """lines one paragraph's: they start at one depth (set flush along the
    log) and lie a line apart across it. Read from the end whose line starts
    a description (a range, a rock), else the way the PDF's own blocks go"""
    if not lines:
        return []
    steps = [l["step"] for l in lines if l["step"] and len(l["text"]) > 20]
    doc_sign = 1.0 if sum(1 for x in steps if x > 0) >= sum(1 for x in steps if x < 0) else -1.0
    lines = sorted(lines, key=lambda l: (l["page"], l["d0"]))
    groups, cur = [], []
    for l in lines:                                    # lines starting at one depth
        if cur and (l["page"] != cur[0]["page"] or l["d0"] - cur[0]["d0"] > 0.6):
            groups.append(cur)
            cur = []
        cur.append(l)
    if cur:
        groups.append(cur)
    paras = []
    for g in groups:
        g.sort(key=lambda l: l["a"])
        run = [g[0]]
        for l in g[1:]:
            if l["a"] - run[-1]["a"] <= 1.6 * max(l["h"], run[-1]["h"], 1.0):
                run.append(l)
            else:
                paras.append(run)
                run = [l]
        paras.append(run)
    out = []
    for run in paras:
        lo, hi = _starts(run[0]["text"]), _starts(run[-1]["text"])
        if hi and not lo:
            run = run[::-1]
        elif not (lo and not hi):
            inner = [l["step"] for l in run if l["step"]]
            sign = (1.0 if sum(inner) > 0 else -1.0) if inner else doc_sign
            if sign < 0:
                run = run[::-1]
        out.append({"page": run[0]["page"], "d0": min(l["d0"] for l in run), "d1": max(l["d1"] for l in run),
                    "lines": [l["text"] for l in run]})
    return out


def _join_lines(ls):
    t = ""
    for l in ls:
        t = t[:-1] + l if t.endswith("-") and not t.endswith(" -") else (t + " " + l if t else l)
    return re.sub(r"\s{2,}", " ", t).strip()


_SPLIT_AT = re.compile(r"(?:(?<=[.;])|(?<=^))\s*(?=\d{2,5}(?:\.\d+)?\s*(?:m\b\.?)?\s*(?:-|–|—|to)\s*\d{2,5}(?:\.\d+)?\s*(?:m\b\.?)?[\s:,]+[A-Za-z])")


def read_descriptions(doc, pages, top=None, bottom=None):
    """-> [{top, base, text, kind, rocks, at}]: kind "description" (it names a
    rock) or "note"; at "range" (its depths written at its start) or
    "position" (where it sits along the log)"""
    out = []
    lo = (top if top is not None else min(P.lo for P in pages)) - 50
    hi = (bottom if bottom is not None else max(P.hi for P in pages)) + 50
    for para in _paragraphs(_lines_on(doc, pages)):
        whole = _join_lines(para["lines"])
        # a paragraph that holds several ranged descriptions, one after another
        pieces = [x.strip() for x in _SPLIT_AT.split(whole) if x and x.strip()]
        for t in pieces:
            if len(t) < 20 or not re.search(r"[A-Za-z]{3}", t):
                continue
            got = classify_comment(t)
            if got is None:
                continue      # a header field, a survey station's label, curves' captions: not a remark
            kind, rocks = got
            m = DESC_RANGE.match(t)
            if m:
                a, z = float(m.group(1)), float(m.group(2))
                if not (lo <= a < z <= hi and z - a <= 500):
                    m = None
            if m:
                at, td, bd = "range", a, z
            else:
                at, td, bd = "position", round(para["d0"], 2), round(max(para["d1"], para["d0"] + 0.1), 2)
            out.append({"top": td, "base": bd, "text": t, "kind": kind, "rocks": rocks, "at": at})
    out.sort(key=lambda d: (d["top"], d["base"]))
    # one text read twice (a page's overlap with the next): kept once
    seen, keep = set(), []
    for d in out:
        k = (d["text"], round(d["top"]))
        if k not in seen:
            seen.add(k)
            keep.append(d)
    return keep


# ---------------------------------------------------------------- pictures

def legend_of(doc, pages):
    """the legend: pictures with labels on the pages that are not the log,
    or on a log page outside the part of it that is the log"""
    by_page = {P.page: P for P in pages}
    look = []
    for i in range(len(doc)):
        P = by_page.get(i + 1)
        if P is not None:
            e0, e1 = P.extent(doc[i].rect)
            if P.lo <= e0 + 0.5 and P.hi >= e1 - 0.5:
                continue                     # all log: no legend here
        look.append(i)
    out = []
    for s in L.legend(doc, look):
        P = by_page.get(s.page)
        if P is not None:
            x0, y0, x1, y1 = s.bbox
            if P.on(P.depth((x0 + x1) / 2, (y0 + y1) / 2), 0.0):
                continue
        out.append(s)
    return out


RUNS = ("interval", "directional", "quality")    # groups drawn as runs down a column, not marks


def read_pictures(doc, pages, lib, seen=None):
    """-> (tiles [(d0, d1, width, term, group, across0, across1, page, xref)]: rock patterns and the runs
    of the interval, slide / rotate and reservoir-quality columns; symbols
    [{depth, group, term}]; pictures not in the legend). seen: a list that
    gets every picture on the log, named or not, as a Mark (read_slide)"""
    tiles, symbols, unknown = [], [], 0
    for P in pages:
        pg = doc[P.page - 1]
        for im in pg.get_image_info(hashes=True, xrefs=True):
            x0, y0, x1, y1 = im["bbox"]
            d0, d1 = sorted((P.depth(x0, y0), P.depth(x1, y1)))
            a0, a1 = sorted((P.across(x0, y0), P.across(x1, y1)))
            mid = (d0 + d1) / 2
            if not P.on(mid, 0.0):
                continue
            s = lib.find(im.get("digest"), im.get("xref"), (im["width"], im["height"]))
            if seen is not None:
                seen.append(Mark(P, d0, d1, a0, a1, s, im.get("xref") or 0, im["bbox"]))
            if s is None:
                unknown += 1
                continue
            if s.group == "rock" or s.group in RUNS:
                d0, d1 = max(d0, P.lo), min(d1, P.hi)
                if d1 > d0:
                    # (where it sits across the log too: on a horizontal
                    # log's cross-section, the hole's path picks the rock)
                    tiles.append((d0, d1, a1 - a0, s.term, s.group, a0, a1, P.page, im.get("xref") or 0))
            else:
                # a symbol hangs from its depth: LogViewer draws it from
                # there down (a stringer's bar runs a metre or more below)
                symbols.append({"depth": round(max(d0, P.lo), 3), "group": s.group, "term": s.term,
                                "across": round((a0 + a1) / 2, 1)})
    symbols.sort(key=lambda s: (s["depth"], s["group"]))
    return tiles, symbols, unknown


def rocks_from_tiles(tiles, step=0.05):
    """the rock drawn widest at each depth, as intervals {top, base, rock}"""
    tiles = [t for t in tiles if t[4] == "rock"]
    if not tiles:
        return []
    top = min(t[0] for t in tiles)
    n = int(math.ceil((max(t[1] for t in tiles) - top) / step)) + 1
    bins = [None] * n
    for tile in tiles:
        d0, d1, w, term = tile[:4]
        i0, i1 = int((d0 - top) / step + 0.5), int((d1 - top) / step + 0.5)
        for i in range(max(0, i0), min(n, i1)):
            b = bins[i]
            if b is None:
                b = bins[i] = collections.Counter()
            b[term] += w
    out = []
    for i, b in enumerate(bins):
        if not b:
            continue
        rock = b.most_common(1)[0][0]
        d0, d1 = round(top + i * step, 3), round(top + (i + 1) * step, 3)
        if out and out[-1]["rock"] == rock and abs(out[-1]["base"] - d0) < 1e-6:
            out[-1]["base"] = d1
        else:
            out.append({"top": d0, "base": d1, "rock": rock})
    return out


def intervals_from_tiles(tiles, join_m=0.05):
    """the interval, slide / rotate and quality runs: {top, base, group,
    term}, touching pictures of one term joined"""
    out = []
    for d0, d1, _w, term, g in (t[:5] for t in sorted((t for t in tiles if t[4] in RUNS), key=lambda t: (t[4], t[3], t[0]))):
        if out and out[-1]["group"] == g and out[-1]["term"] == term and d0 <= out[-1]["base"] + join_m:
            out[-1]["base"] = round(max(out[-1]["base"], d1), 3)
        else:
            out.append({"top": round(d0, 3), "base": round(d1, 3), "group": g, "term": term})
    out.sort(key=lambda r: (r["top"], r["group"]))
    return out


# ---------------------------------------------------------------- the hole's path
# A horizontal log's rock column is a cross-section: the beds above and below
# the hole, each in its TVD band, with the hole's path drawn through them along
# MD. The rock the hole drilled is the bed under the path, not the bed drawn
# widest (a thick bed beside the hole is drawn wider than a thin one it runs
# through). The converter takes a horizontal log's rock the same way, from the
# grid cell the drilled path crosses. The path is found two ways:
#   stations  the "MD … TVD … INC … AZ …" labels printed along the path, put
#             on the section's own TVD scale: a row of TVD values printed
#             across it ("700.00 TVD  705.00  710.00"), printed again where
#             the section's TVD window steps
#   line      the line drawn clearly thicker than every other line in the
#             section (printouts that print no stations draw the path so)
SECTION_WORDS = ("cross", "section", "bore")
_STATION = re.compile(r"\bMD\s+(\d+(?:\.\d+)?)\s+TVD\s+(-?\d+(?:\.\d+)?)")
_NUM = re.compile(r"^-?\d+(?:\.\d+)?$")
SNAP_PT = 12.0          # how far the stations' place may be from the drawn path


def section_track(tracks):
    """the cross-section column of a horizontal log, or None"""
    rt = [t for t in tracks or [] if "rock" in t["keys"] and any(w in t["title"].lower() for w in SECTION_WORDS)]
    return max(rt, key=lambda t: t["x1"] - t["x0"]) if rt else None


def _section_words(doc, P, sec):
    """the page's words in the section, in the PDF's reading order: (word, depth, across)"""
    out = []
    for w in doc[P.page - 1].get_text("words"):
        x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        a, d = P.across(x, y), P.depth(x, y)
        if sec["x0"] < a < sec["x1"] and P.lo - 1 <= d <= P.hi + 1:
            out.append((w[4], d, a, (w[5], w[6], w[7])))
    out.sort(key=lambda r: r[3])
    return out


def _scale_rows(words):
    """the TVD scale rows on a page: [(depth, slope, intercept)], across =
    slope * TVD + intercept, from rows of evenly spaced TVD values"""
    rows = []
    nums = []
    for i, (w, d, a, _k) in enumerate(words):
        prev = words[i - 1][0].upper() if i else ""
        # a station's values follow MD, TVD, INC and AZ; a scale's own
        # "700.00 TVD 705.00 710.00" has values after its TVD too
        station = prev in ("MD", "INC", "AZ") or (prev == "TVD" and i >= 3 and words[i - 3][0].upper() == "MD")
        if _NUM.match(w) and not station:
            nums.append((d, a, float(w), i))
    # a row is placed by the value printed before its "TVD" (the labels are
    # often printed sideways, the word "TVD" then lower down the log than
    # the row of values it names)
    tvd_rows = [words[i - 1][1] for i, (w, d, a, _k) in enumerate(words)
                if w.upper() == "TVD" and i and _NUM.match(words[i - 1][0])
                and (i < 2 or words[i - 2][0].upper() != "MD")]
    for d0 in tvd_rows:
        pts = [(v, a) for d, a, v, _i in nums if abs(d - d0) < 0.6]
        pts = sorted(set(pts))
        if len(pts) < 3:
            continue
        n = len(pts)
        mv = sum(v for v, _a in pts) / n
        ma = sum(a for _v, a in pts) / n
        sxx = sum((v - mv) ** 2 for v, _a in pts)
        if sxx <= 0:
            continue
        k = sum((v - mv) * (a - ma) for v, a in pts) / sxx
        b = ma - k * mv
        if abs(k) < 1e-6 or max(abs(a - (k * v + b)) for v, a in pts) > 3.0:
            continue
        rows.append((d0, k, b))
    return rows


def _interp(pts, x):
    """linear interpolation in [(x, y)] sorted by x; None outside"""
    if not pts or x < pts[0][0] or x > pts[-1][0]:
        return None
    lo, hi = 0, len(pts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if pts[mid][0] <= x:
            lo = mid
        else:
            hi = mid
    (x0, y0), (x1, y1) = pts[lo], pts[hi]
    return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _section_lines(doc, pages, sec):
    """the lines drawn down the section (not its grey grid, not its edges),
    by (colour, width): {key: [(d0, d1, across at d0, across at d1)]}"""
    groups = collections.defaultdict(list)
    for P in pages:
        for d in doc[P.page - 1].get_drawings():
            col = d.get("color")
            if not col:
                continue
            if min(col) > 0.55 and max(col) - min(col) < 0.15:
                continue                                    # grid lines are grey
            key = (tuple(round(c, 2) for c in col), round(d.get("width") or 0, 2))
            for it in d["items"]:
                if it[0] not in ("l", "c"):
                    continue
                p, q = it[1], it[-1]
                ap, aq = P.across(p.x, p.y), P.across(q.x, q.y)
                if not (sec["x0"] + 1.5 < ap < sec["x1"] - 1.5 and sec["x0"] + 1.5 < aq < sec["x1"] - 1.5):
                    continue
                dp, dq = P.depth(p.x, p.y), P.depth(q.x, q.y)
                if not (P.lo - 0.5 <= (dp + dq) / 2 <= P.hi + 0.5) or abs(dq - dp) < 1e-3:
                    continue
                groups[key].append((dp, dq, ap, aq) if dp <= dq else (dq, dp, aq, ap))
    return {k: sorted(v) for k, v in groups.items()}


def _on_segments(segs, md):
    """where the lines of one kind cross depth md: [across]"""
    return [a0 + (a1 - a0) * (md - d0) / (d1 - d0) for d0, d1, a0, a1 in segs if d0 <= md <= d1]


def _path_from_stations(doc, pages, sec, lines):
    stations, rows = {}, []
    for P in pages:
        words = _section_words(doc, P, sec)
        text = " ".join(w for w, _d, _a, _k in words)
        for m in _STATION.finditer(text):
            stations[round(float(m.group(1)), 2)] = float(m.group(2))
        rows += _scale_rows(words)
    st = sorted(stations.items())
    if len(st) < 5 or not rows:
        return None
    rows.sort()

    def placed(md):
        tvd = _interp(st, md)
        if tvd is None:
            return None
        row = rows[0]
        for r in rows:
            if r[0] <= md + 0.5:
                row = r
        a = row[1] * tvd + row[2]
        return a if sec["x0"] - 2 <= a <= sec["x1"] + 2 else None
    # The scale's values are printed beside their grid lines, so the place
    # the stations give is a few points off the drawn path: they say which
    # drawn line is the path (the kind of line nearest them, station after
    # station), and the path is that line.
    votes = collections.Counter()
    for md, _tvd in st:
        a = placed(md)
        if a is None:
            continue
        best = min(((min(abs(x - a) for x in xs_), k) for k, segs in lines.items()
                    for xs_ in [_on_segments(segs, md)] if xs_), default=None)
        if best and best[0] <= SNAP_PT:
            votes[best[1]] += 1
    drawn = lines.get(votes.most_common(1)[0][0]) if votes and votes.most_common(1)[0][1] >= len(st) / 3 else None

    def at(md):
        a = placed(md)
        if a is None or not drawn:
            return a
        xs_ = _on_segments(drawn, md)
        near = min(xs_, key=lambda x: abs(x - a)) if xs_ else None
        return near if near is not None and abs(near - a) <= SNAP_PT else a
    return {"how": "stations", "at": at, "top": st[0][0], "base": st[-1][0],
            "stations": len(st), "scales": len(rows), "drawn": bool(drawn)}


def _path_from_line(lines, span):
    groups = {k: {"along": sum(s[1] - s[0] for s in segs), "segs": segs} for k, segs in lines.items()}
    cands = sorted(((k, g) for k, g in groups.items() if g["along"] >= 0.3 * span), key=lambda kg: -kg[0][1])
    if not cands:
        return None
    (key, g) = cands[0]
    if len(cands) > 1 and key[1] < 1.4 * cands[1][0][1]:
        return None                                         # no line stands out as the path
    if g["along"] > 1.6 * span:
        return None                                         # more than one line of that kind
    segs = g["segs"]

    def at(md):
        hits = _on_segments(segs, md)
        if not hits:
            return None
        hits.sort()
        return hits[len(hits) // 2]
    return {"how": "line", "at": at, "top": segs[0][0], "base": max(s[1] for s in segs),
            "stations": 0, "scales": 0, "width": key[1]}


def read_path(doc, pages, sec, top, bottom):
    """where the hole runs through a horizontal log's cross-section: {how,
    at(md) -> across or None, top, base, stations, scales}, or None"""
    if not sec:
        return None
    lines = _section_lines(doc, pages, sec)
    return _path_from_stations(doc, pages, sec, lines) or _path_from_line(lines, max(1.0, bottom - top))


class Shown:
    """what a printout shows at a point of its log: the page rendered once,
    and the colour around the point matched to the pictures placed there.
    A cross-section paints each bed by filling a rectangle with its rock's
    picture, clipped to the bed's outline, so several rocks' pictures can sit
    at one place on the page and only the colour tells which one shows."""
    ZOOM = 2.0

    def __init__(self, doc, pages):
        self.doc, self.pages = doc, {P.page: P for P in pages}
        self.pix, self.means = {}, {}

    def _page(self, n):
        if n not in self.pix:
            import fitz
            pg = self.doc[n - 1]
            pm = pg.get_pixmap(matrix=fitz.Matrix(self.ZOOM, self.ZOOM), alpha=False)
            self.pix[n] = (pm, pg.rotation_matrix)
        return self.pix[n]

    def mean(self, xref):
        """a picture's own average colour (dark pixels left out)"""
        if xref not in self.means:
            import fitz
            try:
                pm = fitz.Pixmap(self.doc, xref)
                if pm.n - pm.alpha != 3:
                    pm = fitz.Pixmap(fitz.csRGB, pm)
                self.means[xref] = self._avg(pm.samples, pm.n)
            except Exception:  # noqa: BLE001 -- a picture that cannot be read is not chosen by colour
                self.means[xref] = None
        return self.means[xref]

    @staticmethod
    def _avg(samples, n):
        s = [0, 0, 0]
        k = 0
        for i in range(0, len(samples) - 2, n):
            r, g, b = samples[i], samples[i + 1], samples[i + 2]
            if max(r, g, b) < 90:
                continue                            # the path line, black ink
            s[0] += r; s[1] += g; s[2] += b
            k += 1
        return tuple(v / k for v in s) if k else None

    def at(self, page, depth, across, half_pt=2.5):
        """the average colour on the page around (depth, across), dark ink left out"""
        P = self.pages.get(page)
        if not P:
            return None
        import fitz
        cd = (depth - P.b) / P.a
        ca = across / P.sign + P.origin
        x, y = (cd, ca) if P.dc == "x" else (ca, cd)
        pm, rot = self._page(page)
        q = fitz.Point(x, y) * rot * self.ZOOM
        r = int(half_pt * self.ZOOM)
        x0, x1 = max(0, int(q.x) - r), min(pm.width - 1, int(q.x) + r)
        y0, y1 = max(0, int(q.y) - r), min(pm.height - 1, int(q.y) + r)
        s, k = [0, 0, 0], 0
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                c = pm.pixel(xx, yy)
                if max(c[:3]) < 90:
                    continue
                s[0] += c[0]; s[1] += c[1]; s[2] += c[2]
                k += 1
        return tuple(v / k for v in s) if k else None

    def pick(self, cands, page, depth, across):
        """the term of the picture (of cands: [(term, xref)]) whose colour is
        nearest what the page shows there, or None"""
        seen = self.at(page, depth, across)
        if seen is None:
            return None
        best = None
        for term, xref in cands:
            m = self.mean(xref)
            if m is None:
                continue
            dist = sum((a - b) ** 2 for a, b in zip(m, seen)) ** 0.5
            if best is None or dist < best[0]:
                best = (dist, term)
        return best[1] if best and best[0] <= SHOWN_MAX else None


SHOWN_MAX = 60.0        # the farthest (RGB distance) a picture's colour may be from what shows


CELL_M = 0.5            # the rock under the path is weighed over this much each way
BAND_PT = 10.0          # half the width of the band along the hole a rock is weighed in


def rocks_from_path(tiles, path, sec, step=0.05, near_pt=6.0, shown=None, band_pt=None):
    """the rock picture under the hole's path at each depth, as intervals
    {top, base, rock}: where no picture lies under it (or within near_pt
    of it), no rock"""
    rock_tiles = [t for t in tiles if t[4] == "rock" and len(t) >= 7
                  and t[5] >= sec["x0"] - 1 and t[6] <= sec["x1"] + 1]
    if not rock_tiles:
        return []
    rock_tiles.sort()
    top = max(path["top"], rock_tiles[0][0])
    bottom = min(path["base"], max(t[1] for t in rock_tiles))
    out = []
    i0 = 0
    n = int(math.ceil((bottom - top) / step))
    for i in range(max(0, n)):
        d0, d1 = top + i * step, top + (i + 1) * step
        mid = (d0 + d1) / 2
        a = path["at"](mid)
        if a is None:
            continue
        while i0 < len(rock_tiles) and rock_tiles[i0][1] < mid - 50:
            i0 += 1
        # a cell of mixed rock is drawn as rows of each rock's picture: the
        # rock filling most of the cell around this depth is the one taken
        w0, w1 = mid - CELL_M, mid + CELL_M
        here = [t for t in rock_tiles[i0:] if t[0] < w1 and t[1] > w0] if i0 < len(rock_tiles) else []
        under = collections.Counter()
        for t_ in here:
            if band_pt is not None:
                # the band drawn along the hole: each rock by how much of the
                # band around the path its pictures fill
                across = min(t_[6], a + band_pt) - max(t_[5], a - band_pt)
                if across > 0:
                    under[t_[3]] += across * (min(t_[1], w1) - max(t_[0], w0))
            elif t_[5] - 0.5 <= a <= t_[6] + 0.5:
                under[t_[3]] += min(t_[1], w1) - max(t_[0], w0)
        if shown is not None and len(under) > 1:
            # several rocks' pictures under the path: the one that shows
            cands = {(t_[3], t_[8]) for t_ in here if len(t_) > 8 and t_[0] <= mid <= t_[1] and t_[5] - 0.5 <= a <= t_[6] + 0.5}
            pages_ = {t_[7] for t_ in here if len(t_) > 8 and t_[0] <= mid <= t_[1] and t_[5] - 0.5 <= a <= t_[6] + 0.5}
            seen = shown.pick(sorted(cands), min(pages_), mid, a) if cands and pages_ else None
            if seen:
                under = collections.Counter({seen: 1})
        if not under:
            near = sorted((min(abs(a - t_[5]), abs(a - t_[6])), t_[3]) for t_ in here if t_[0] <= mid <= t_[1])
            if near and near[0][0] <= near_pt:
                under[near[0][1]] += 1
        if not under and band_pt is None:
            # no picture at the path itself: the band around it
            for t_ in here:
                across = min(t_[6], a + BAND_PT) - max(t_[5], a - BAND_PT)
                if across > 0:
                    under[t_[3]] += across * (min(t_[1], w1) - max(t_[0], w0))
        if not under:
            continue
        rock = under.most_common(1)[0][0]
        d0, d1 = round(d0, 3), round(d1, 3)
        if out and out[-1]["rock"] == rock and abs(out[-1]["base"] - d0) < 1e-6:
            out[-1]["base"] = d1
        else:
            out.append({"top": d0, "base": d1, "rock": rock})
    return out


# ---------------------------------------------------------------- slide / rotate

class Mark:
    """a picture or filled box on a log page, on the stitched log: depths
    d0 < d1, across a0 < a1; swatch: its legend entry (pictures only, None
    when the legend does not name it); fill: a box's colour (r, g, b)"""
    __slots__ = ("P", "d0", "d1", "a0", "a1", "swatch", "xref", "bbox", "fill")

    def __init__(self, P, d0, d1, a0, a1, swatch=None, xref=0, bbox=None, fill=None):
        self.P, self.d0, self.d1, self.a0, self.a1 = P, d0, d1, a0, a1
        self.swatch, self.xref, self.bbox, self.fill = swatch, xref, bbox, fill


SLIDE_TERMS = re.compile(r"SLID|ORIENT", re.I)       # as the converter names a slide symbol
WHITE = 0.9            # a box this light in every colour is a label's ground, not a mark
INKED = 0.2            # a picture with this share of its pixels inked is a fill (a slide bar's)


def _fills(doc, P):
    """the filled boxes on a log page that are not near white, each box its
    own Mark: LogViewer draws a column's boxes (slides, porosity cells) as
    one path of many rectangles, whose outline runs from the first box to
    the last, so the path's outline would mark everything between them. A
    path of lines or curves (a shape, not boxes) is taken whole."""
    out = []
    for dr in doc[P.page - 1].get_drawings():
        f = dr.get("fill")
        if f is None or min(f[:3]) >= WHITE:
            continue
        items = dr.get("items") or []
        boxes = [it[1] for it in items if it[0] == "re"] + [it[1].rect for it in items if it[0] == "qu"]
        if not boxes or len(boxes) < len(items):
            boxes = [dr["rect"]]
        for r in boxes:
            d0, d1 = sorted((P.depth(r.x0, r.y0), P.depth(r.x1, r.y1)))
            a0, a1 = sorted((P.across(r.x0, r.y0), P.across(r.x1, r.y1)))
            d0, d1 = max(d0, P.lo), min(d1, P.hi)
            if d1 - d0 > 0.005:
                out.append(Mark(P, d0, d1, a0, a1, fill=tuple(round(c, 3) for c in f[:3])))
    return out


# ---------------------------------------------------------------- porosity

# The Porosity column: a grid of cells (most often eight, 0 to 24 %, 3 % a
# cell, labelled "24% 18% 12% 6%"), a row every 0.5 m (or 1, 0.25, 0.1 m),
# each row filled as a bar from the 0 % end as far as the porosity it shows
# (wellsight_cells.py reads the same cells out of a log file). LogViewer
# draws the filled cells as dark boxes, a run of rows with the same cells as
# one tall box, so the bar at a depth is every box there together.
POR_TITLE = re.compile(r"^\s*(?:est(?:imated|\.)?\s+|vis(?:ual|\.)?\s+)?poros", re.I)
ASSUMED_PER_CELL = 3.0     # % a cell where a Porosity column prints no scale (94 % of logs)
POR_CELLS = (8, 6, 7, 10, 5, 4, 12, 9, 16, 3)   # tried in this order: eight is most logs'
POR_CELL_FIT = 0.12      # boxes' edges this far (of a cell) from the cell lines on average: that many cells
POR_CELL_WORST = 0.35    # ... and none further than this
POR_ROW_STEPS = (1.0, 0.5, 0.25, 0.2, 0.1)       # m: the rows a column can have
POR_ROW_NEAR = 0.07      # m: a box's end this close to a row line is on it (pages are placed to a few cm),
                         # or under half a row's length on rows closer than that


def porosity_columns(tracks):
    """the log's Porosity columns (not Porosity Type, nor a porosity curve's)"""
    out = []
    for t in tracks or []:
        low = (t.get("title") or "").lower()
        if POR_TITLE.match(low) and not re.search(r"type|log\b|lith|curve", low) and "curves" not in (t.get("keys") or []):
            out.append(t)
    return out


def porosity_scale(words):
    """[(across, text)] printed over the column -> (largest porosity, the
    side of the column its 0 % end is on: "low" or "high" across), or None
    when it prints no porosities (grades: Excellent ... Very Poor). The
    largest is the far end of the scale ("24% 18% 12% 6%", "21-24+ ... 0-3");
    the 0 % end is the other side from it."""
    nums = []
    for a, text in words:
        t = (text or "").strip()
        if not re.fullmatch(r"[<>]?\d+(?:\.\d+)?\s*%?(?:\s*[-–]\s*\d+(?:\.\d+)?\s*[%+]*)?", t):
            continue
        v = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", t)]
        if v and max(v) <= 100:
            nums.append((a, max(v)))
    if len(nums) < 2:
        return None
    top = max(v for _a, v in nums)
    low = min(v for _a, v in nums)
    if top <= 0 or top == low:
        return None
    at_top = statistics.mean(a for a, v in nums if v == top)
    at_low = statistics.mean(a for a, v in nums if v == low)
    return top, ("high" if at_top < at_low else "low")


def porosity_label_cells(words):
    """the cell count the labels say, when they step evenly ("24% 21% ...
    3%": eight cells of 3 %; "24% 18% 12% 6%": four steps of 6 %, so four
    cells or eight), else None"""
    vals = sorted({max(float(n) for n in re.findall(r"\d+(?:\.\d+)?", t)) for _a, t in words
                   if re.search(r"\d", t or "") and re.fullmatch(r"[<>]?\d+(?:\.\d+)?\s*%?(?:\s*[-–]\s*\d+(?:\.\d+)?\s*[%+]*)?",
                                                                (t or "").strip())})
    if len(vals) < 3:
        return None
    steps = [b - a for a, b in zip(vals, vals[1:])]
    d = statistics.median(steps)
    if d <= 0 or any(abs(x - d) > 0.1 * d for x in steps):
        return None
    k = vals[-1] / d
    return int(round(k)) if abs(k - round(k)) < 0.05 and 2 <= round(k) <= 16 else None


def _porosity_cells(dists, width, labelled=None):
    """how many cells across the column, from how far its boxes' edges are
    from its 0 % end (pt): the count whose cell lines the edges sit on,
    the labels' own count (or twice it, a label every other cell) first.
    (Two counts a multiple apart fit alike, and give the same porosities.)"""
    # an edge on the 0 % end fits every count: only the others say which
    dists = [e for e in dists or [] if e > 0.5]
    if not dists or width <= 0:
        return labelled or POR_CELLS[0]
    best = None
    first = [labelled, 2 * labelled] if labelled else []
    for k in first + [k for k in POR_CELLS if k not in first]:
        c = width / k
        misses = [abs(e / c - round(e / c)) for e in dists]
        miss = statistics.mean(misses)
        if miss <= POR_CELL_FIT and max(misses) <= POR_CELL_WORST:
            return k
        if best is None or miss < best[0]:
            best = (miss, k)
    return best[1]


def _row_lines(ends):
    """(step, snap) for the boxes' top and bottom depths: the coarsest row
    step nine in ten of them sit on, and a function that puts a depth on it
    when it is that close"""
    for s in POR_ROW_STEPS:
        near = min(POR_ROW_NEAR, 0.45 * s)
        on = sum(1 for d in ends if abs(d / s - round(d / s)) * s <= near)
        if ends and on >= 0.9 * len(ends):
            return s, (lambda d, s=s, near=near: round(round(d / s) * s, 4) if abs(d / s - round(d / s)) * s <= near else d)
    return None, (lambda d: d)


def read_porosity(doc, pages, tracks, row, top, bottom, step=STEP):
    """The Porosity column, as the converter reads a log file's (its POR
    curve): {column, labels, largest, cells, per_cell, zero, row_m, top,
    step, values, rows}, or None when the log has no such column or nothing
    is filled in it. values are on top + i * step: the porosity (%) where
    the bar ends at that depth, the cells it fills times the largest
    printed porosity over the cell count (as the converter counts them);
    None where no box is drawn. A column printed in grades, with no
    porosity on its cells, gives {column, labels, note} and no values."""
    cols = porosity_columns(tracks)
    if not cols or not pages:
        return None
    P0 = min(pages, key=lambda q: q.page)
    lo = (row[0] - 0.05) if row else P0.lo - 15.0
    hi = row[1] if row and row[1] else P0.lo + 0.2
    words = _header_pieces(doc[P0.page - 1], P0, lo, hi)
    fills = None
    for t in cols:
        x0, x1 = t["x0"], t["x1"]
        w = x1 - x0
        if w <= 2:
            continue
        mine = sorted((p for p in words if x0 < p[1] < x1), key=lambda p: p[0])
        labels = [p[2] for p in mine if p[3] < max(q[3] for q in mine)] if mine else []
        if fills is None:
            fills = [m for P in pages for m in _fills(doc, P)]
        boxes = [m for m in fills if m.a0 >= x0 - 1 and m.a1 <= x1 + 1 and m.a1 - m.a0 > 0.3]
        if not boxes:
            continue
        sc = porosity_scale([(p[1], p[2]) for p in mine])
        assumed = False
        if sc is None and not labels:
            # no scale printed at all: the bars say which end is 0 % (where
            # they start), and a cell is taken as 3 %, as on 94 % of the
            # logs whose files say (1,497 of 1,591; most others 2.25 %)
            near = w / 16
            hi = sum(1 for m in boxes if abs(m.a1 - x1) <= near)
            lo = sum(1 for m in boxes if abs(m.a0 - x0) <= near)
            if max(hi, lo) >= 3 and max(hi, lo) >= 2 * min(hi, lo):
                sc, assumed = (None, "high" if hi > lo else "low"), True
        if sc is None:
            return {"column": t["title"], "labels": labels,
                    "note": "the %s column's cells are not printed as porosities (%s): not read"
                            % (t["title"], " ".join(labels) or "no labels")}
        largest, zero = sc
        # each page's own 0 % edge: where its bars start (pages are placed
        # across the strip to a point or two, so one column's cells can sit
        # a little to one side on one page and the other on the next)
        by_page = collections.defaultdict(list)
        for m in boxes:
            by_page[m.P.page].append(m)
        z = {}
        for pg_, ms in by_page.items():
            if zero == "high":
                e = max(m.a1 for m in ms)
                z[pg_] = e if x1 - w / 6 <= e <= x1 + 1 else x1
            else:
                e = min(m.a0 for m in ms)
                z[pg_] = e if x0 - 1 <= e <= x0 + w / 6 else x0
        far = (lambda m: z[m.P.page] - m.a0) if zero == "high" else (lambda m: m.a1 - z[m.P.page])
        near = (lambda m: z[m.P.page] - m.a1) if zero == "high" else (lambda m: m.a0 - z[m.P.page])
        k = _porosity_cells([max(0.0, f(m)) for m in boxes for f in (far, near)], w,
                            porosity_label_cells([(p[1], p[2]) for p in mine]))
        cell = w / k
        # A page whose bars are drawn as ranges (two cells filled a cell or
        # two in, none from 0 %) has no box at its 0 % edge: its nearest box
        # end is a cell in, and was taken for the edge, every reading on the
        # page a cell short. An edge more than half a cell off the column's
        # is the cell lines' place on that page nearest the column's edge.
        edge = x1 if zero == "high" else x0
        for pg_, ms in by_page.items():
            if abs(z[pg_] - edge) <= cell / 2:
                continue
            offs = []
            for m in ms:
                for a in (m.a0, m.a1):
                    v = (edge - a) if zero == "high" else (a - edge)
                    offs.append(v - cell * round(v / cell))
            o = statistics.median(offs)
            z[pg_] = edge - o if zero == "high" else edge + o
        # (a box cut where its page ends is cut at the page, not at a row line)
        row_m, snap = _row_lines([e for m in boxes for e in (m.d0, m.d1)
                                  if abs(e - m.P.lo) > 0.02 and abs(e - m.P.hi) > 0.02])
        n = int(math.floor((bottom - top) / step + 1e-6)) + 1
        most = [0] * n                              # cells filled at each depth, the bar's far end
        for m in boxes:
            c = int(round(far(m) / cell))
            if c <= 0:
                continue
            d0, d1 = snap(m.d0), snap(m.d1)
            i0 = max(0, int(math.ceil((d0 - top) / step - 1e-6)))
            i1 = min(n, int(math.ceil((d1 - top) / step - 1e-6)))
            for i in range(i0, i1):
                if c > most[i]:
                    most[i] = c
        if assumed:
            largest = ASSUMED_PER_CELL * k
        per = largest / k
        values = [round(c * per, 4) if c else None for c in most]
        out = {"column": t["title"], "labels": labels, "largest": largest, "cells": k, "per_cell": round(per, 4),
               "zero": zero, "row_m": row_m, "top": top, "step": step, "values": values,
               "rows": sum(1 for v in values if v is not None)}
        if assumed:
            out["assumed"] = "the column prints no scale: %g %% a cell assumed, as on most logs" % ASSUMED_PER_CELL
        return out
    return None


def _inked(doc, m, cache):
    """the share of a picture's pixels that are not near white"""
    import fitz
    key = m.xref or (m.P.page, tuple(round(v, 1) for v in m.bbox))
    if key not in cache:
        try:
            if m.xref:
                pix = fitz.Pixmap(doc, m.xref)
                if pix.alpha or pix.n != 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix, 0)
            else:                                   # drawn in the page itself: look at where it is
                pix = doc[m.P.page - 1].get_pixmap(clip=fitz.Rect(m.bbox), dpi=72, alpha=False)
            s, n = pix.samples, pix.n
            px = len(s) // n
            dark = sum(1 for i in range(0, px * n, n) if min(s[i], s[i + 1], s[i + 2]) < 200)
            cache[key] = dark / px if px else 0.0
        except Exception:  # noqa: BLE001 -- a picture that does not decode counts as a fill
            cache[key] = 1.0
    return cache[key]


def _runs(marks, join_m=0.05):
    """[(d0, d1)] -> touching or overlapping ones joined, depth order"""
    out = []
    for d0, d1 in sorted(marks):
        if out and d0 <= out[-1][1] + join_m:
            out[-1][1] = max(out[-1][1], d1)
        else:
            out.append([d0, d1])
    return [(a, b) for a, b in out]


def read_slide(doc, pages, tracks, pictures, top, bottom, step=STEP):
    """Where the printout marks the hole as slid (oriented, motor steering)
    rather than rotated: the record the converter keeps for a log's SLIDE
    curve (wellsight.slide_record), {column, category, how, step_m,
    first_m, last_m, slide_m, intervals [{top_m, base_m}], values,
    other_columns}, or None when nothing is marked. values are on top +
    i * step: 1 = sliding, 0 = not, from the column's first mark to its
    last; None outside that.

    A printout marks slides in one of these ways:
      - a column titled for them ("Slide / Rotate", "SLIDE", "SLIDES",
        "Orient/Slide"): any box filled across most of its width (black,
        red, a lithology fill) is a slide. A white box is a label's ground
        and a white picture an empty cell: not slides;
      - legend pictures named SLIDE, ORIENT SLIDE or ROTATE, in a column
        of their own or an intervals column that also holds cores.
    When more than one column marks them, the one with the most sliding is
    read, as the converter does. pictures: read_pictures' seen list."""
    cache = {}
    found = []
    titled = [t for t in tracks or [] if "directional" in t["keys"]]
    fills = [m for P in pages for m in _fills(doc, P)] if titled else []
    for t in titled:
        w = t["x1"] - t["x0"]
        if w <= 0:
            continue

        def inside(m, t=t, w=w):
            a0, a1 = max(m.a0, t["x0"]), min(m.a1, t["x1"])
            return a1 - a0 >= 0.5 * w and t["x0"] - 1 <= (m.a0 + m.a1) / 2 <= t["x1"] + 1

        slid, marked = [], []
        for m in fills:
            if inside(m):
                slid.append((m.d0, m.d1))
        for m in pictures:
            if not inside(m):
                continue
            s = m.swatch
            if s is not None and s.group == "directional":
                on = bool(SLIDE_TERMS.search(s.term or "")) or bool(SLIDE_TERMS.search(s.label or ""))
            elif s is not None and (s.term or "").lower() in ("blank", "none", "nothing"):
                on = False
            else:
                on = _inked(doc, m, cache) >= INKED
            (slid if on else marked).append((m.d0, m.d1))
        if slid:
            found.append((t["title"] or "Slide / Rotate", "Slide / rotate", slid, marked,
                          "boxes or pictures filled across the column; a filled one means sliding"))
    # slide symbols from the legend in other columns, by the column they are in
    by_col = collections.defaultdict(lambda: ([], [], set()))
    for m in pictures:
        s = m.swatch
        if s is None or s.group != "directional":
            continue
        mid = (m.a0 + m.a1) / 2
        t = next((t for t in tracks or [] if t["x0"] <= mid <= t["x1"]), None)
        if t is not None and "directional" in t["keys"]:
            continue                                # read with its titled column above
        slid, marked, names = by_col[t["title"] if t and t["title"] else "Intervals"]
        name = s.label or s.term or ""
        names.add(name)
        on = bool(SLIDE_TERMS.search(s.term or "")) or bool(SLIDE_TERMS.search(name))
        (slid if on else marked).append((m.d0, m.d1))
    for col, (slid, marked, names) in by_col.items():
        if slid:
            found.append((col, "Intervals", slid, marked, "slide symbols (%s)" % ", ".join(sorted(names))))
    if not found:
        return None
    runs = [(_runs(f[2]), f) for f in found]
    runs.sort(key=lambda r: -sum(b - a for a, b in r[0]))
    ivs, (col, cat, slid, marked, how) = runs[0]
    every = ivs + [(a, b) for a, b in marked]
    first, last = max(top, min(a for a, _ in every)), min(bottom, max(b for _, b in every))
    n = int(math.floor((bottom - top) / step + 1e-6)) + 1
    values = []
    for i in range(n):
        d = top + i * step
        if d + 1e-6 < first or d >= last - 1e-6:
            values.append(None)
            continue
        mid = d + step / 2                          # a value holds from its depth down to the next
        values.append(1 if any(a <= mid < b for a, b in ivs) else 0)
    ivs = [(max(a, top), min(b, bottom)) for a, b in ivs if b > top and a < bottom]
    return {"column": col, "category": cat, "how": how, "step_m": step,
            "first_m": round(first, 3), "last_m": round(last, 3),
            "slide_m": round(sum(b - a for a, b in ivs), 3),
            "intervals": [{"top_m": round(a, 3), "base_m": round(b, 3)} for a, b in ivs],
            "values": values, "other_columns": [r[1][0] for r in runs[1:]]}


# ---------------------------------------------------------------- curves

def _grid_lines(doc, pages):
    """the light lines straight down the log (a curve track's grid), across
    in points, from the first two log pages"""
    out = collections.Counter()
    for P in sorted(pages, key=lambda q: q.page)[:2]:
        for d in doc[P.page - 1].get_drawings():
            c = d.get("color")
            if not c or min(c[:3]) <= 0.35 or max(c[:3]) - min(c[:3]) > 0.1:
                continue                           # a grey line only
            for it in d["items"]:
                if it[0] != "l":
                    continue
                p, q = it[1], it[2]
                a0, a1 = P.across(p.x, p.y), P.across(q.x, q.y)
                if abs(a0 - a1) < 0.3 and abs(P.depth(p.x, p.y) - P.depth(q.x, q.y)) > 1.0:
                    out[round(a0 * 2) / 2] += 1
    return sorted(out)


def _grid_edges(grid, lines_pt, x0, x1):
    """a curve track's edges from its grid: evenly spaced grey lines across
    the track, its edges one spacing outside the outer ones (a slide bar's
    strip beside the track can be inside it, its line no edge of the
    scale). (x0, x1) as they were where the grid does not say"""
    def even(inner):
        if len(inner) < 4:
            return None
        gaps = [b - a for a, b in zip(inner, inner[1:])]
        sp = sorted(gaps)[len(gaps) // 2]
        return None if sp < 2 or any(abs(g - sp) > 0.2 * sp for g in gaps) else sp

    # the grid a little past the edges (they can be a line out), else the
    # grid inside them only (the next track's grid close by)
    inner = [g for g in grid if x0 - 12 < g < x1 + 12]
    sp = even(inner)
    if sp is None:
        inner = [g for g in grid if x0 < g < x1]
        sp = even(inner)
    if sp is None:
        return x0, x1

    def snap(x):
        near = min(lines_pt, key=lambda l: abs(l - x))
        return near if abs(near - x) <= 1.5 else None

    a, b = snap(inner[0] - sp), snap(inner[-1] + sp)
    # an edge with no line of its own (the page's edge, the track cut off
    # by it) is where the grid puts it
    if a is None and x0 not in lines_pt:
        a = inner[0] - sp
    if b is None and x1 not in lines_pt:
        b = inner[-1] + sp
    return (a if a is not None else x0), (b if b is not None else x1)


def _widen(segs, lines_pt, x0, x1):
    """a curve's track widened past a line of the log while the curve's own
    line runs on across it: it crosses the line again and again, and much of
    it lies beyond (at a real edge the line only pokes past it where a
    reading runs off the scale). segs: the curve's strokes, across in
    points. -> (x0, x1)"""
    def length(sg):
        return max(abs(sg[2] - sg[0]), 0.01)

    def inside(lo, hi):
        return sum(length(sg) for sg in segs if lo - 0.5 <= min(sg[1], sg[3]) and max(sg[1], sg[3]) <= hi + 0.5)

    lines = sorted(lines_pt)
    most = 1.5 * (x1 - x0)                     # a band is not much wider than its caption block's column
    for side in (0, 1):
        while True:
            edge = x0 if side == 0 else x1
            if edge not in lines:
                break
            i = lines.index(edge)
            j = i - 1 if side == 0 else i + 1
            if not 0 <= j < len(lines):
                break
            nxt = lines[j]
            if (x1 - nxt if side == 0 else nxt - x0) > most:
                break
            lo, hi = (nxt, edge) if side == 0 else (edge, nxt)
            beyond = inside(lo, hi)
            cross = sum(1 for sg in segs if min(sg[1], sg[3]) < edge - 0.5 and max(sg[1], sg[3]) > edge + 0.5)
            # the curve is in one place at a depth: past the line where it is
            # not in the track. Another column's drawing of the colour sits
            # there at the same depths as the curve
            here, there = set(), set()
            for sg in segs:
                a = (sg[1] + sg[3]) / 2
                bins = range(int(sg[0] // 0.25), int(sg[2] // 0.25) + 1)
                if x0 + 0.5 < a < x1 - 0.5:
                    here.update(bins)
                elif lo + 0.5 < a < hi - 0.5:
                    there.update(bins)
            alone = len(there - here) >= 3 * len(there & here) and len(there - here) >= 0.05 * len(here)
            if cross >= 10 and beyond >= 0.05 * inside(x0, x1) and alone:
                if side == 0:
                    x0 = nxt
                else:
                    x1 = nxt
            else:
                break
    return x0, x1


def _nice(v):
    """v as a scale's end would print it (1, 2, 2.5 or 5 of a power of ten),
    or None when it is no such number"""
    if v <= 0:
        return None
    e = math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        n = m * 10 ** e
        if abs(v - n) <= 0.06 * n:
            return round(n, 6)
    return None


def _ends_from_decades(c, x0, x1):
    """a caption's scale ends. A log scale can print its decades where they
    lie on the scale (1 10 100 under its name, the ends 0.2 and 200 at the
    track's edges unprinted): numbers well inside the track a whole number
    of decades apart give the ends at the edges, where those come out as a
    scale's numbers. -> (left, right)"""
    lv, rv = c.left, c.right
    if not (lv > 0 and rv > 0) or abs(math.log10(rv / lv)) < 0.99:
        return lv, rv
    dec = math.log10(rv / lv)
    if abs(dec - round(dec)) > 0.01 or x1 <= x0:
        return lv, rv
    w = x1 - x0
    inside = min(c.left_at, c.right_at) > x0 + 0.08 * w or max(c.left_at, c.right_at) < x1 - 0.08 * w
    if not inside or not (x0 - 1 <= min(c.left_at, c.right_at) and max(c.left_at, c.right_at) <= x1 + 1):
        return lv, rv
    per = (c.right_at - c.left_at) / dec              # points per decade, signed
    if abs(per) < 5:
        return lv, rv
    l_ = _nice(10 ** (math.log10(lv) + (x0 - c.left_at) / per))
    r_ = _nice(10 ** (math.log10(lv) + (x1 - c.left_at) / per))
    return (l_, r_) if l_ and r_ and (l_, r_) != (lv, rv) else (lv, rv)


def _log_ends_from_grid(grid, x0, x1, v, at):
    """a log scale's ends at a track's edges x0, x1 from its grid: lines at
    each whole number of each decade (2 3 4 ... 9 10, or some of them),
    closer together toward each decade's top, the number v printed by its
    line near `at`. -> (left, right) where the grid plainly is such and
    the ends come out as a scale's numbers spanning whole decades, else
    None"""
    g = sorted(x for x in grid if x0 + 0.5 < x < x1 - 0.5)
    if len(g) < 4:                                  # (every other number's line: 4 6 8 10)
        return None

    def fits(X, D, sign):
        n = 0
        for z in g:
            t = sign * (z - X) / D                   # decades from v
            k = math.floor(t + 1e-9)
            mi = round(10 ** (t - k))
            if 1 <= mi <= 10 and abs(sign * D * (k + math.log10(mi)) - (z - X)) <= 1.0:
                n += 1
        return n

    for X in sorted((x for x in g if abs(x - at) <= 8), key=lambda x: abs(x - at)):
        cand = []                                   # (lines fitted, per decade, way)
        for z in g:
            if z == X:
                continue
            for mi in range(2, 10):
                for k in (-1, 0):
                    lv = k + math.log10(mi)
                    for sign in (1, -1):
                        D = sign * (z - X) / lv
                        if D >= 20:
                            cand.append((fits(X, D, sign), D, sign))
        most = max((n for n, _D, _s in cand), default=0)
        if most < max(4, 0.8 * len(g)):
            continue
        # of the fits that take the most lines, the first whose ends are a
        # scale's numbers spanning whole decades
        for _n, D, sign in (t for t in cand if t[0] == most):
            l_ = _nice(v * 10 ** (sign * (x0 - X) / D))
            r_ = _nice(v * 10 ** (sign * (x1 - X) / D))
            if not (l_ and r_ and l_ != r_):
                continue
            dec = math.log10(max(l_, r_) / min(l_, r_))
            if abs(dec - round(dec)) < 0.01 and round(dec) >= 1:     # (a log scale spans whole decades)
                return l_, r_
    return None


def _past_decade_lines(c, lines_pt, x0, x1):
    """a log scale's track whose edges were taken from its decade lines
    (its numbers 1 and 1000 on two of them, the track running on to 0.2 and
    2000 past them): out to the next line each side within a decade, where
    that is no line of the decades. -> (x0, x1)"""
    lv, rv = c.left, c.right
    if not (lv > 0 and rv > 0) or abs(math.log10(rv / lv)) < 0.99:
        return x0, x1
    dec = math.log10(rv / lv)
    if abs(dec - round(dec)) > 0.01:
        return x0, x1
    per = abs(c.right_at - c.left_at) / dec
    if per < 5 or abs(min(c.left_at, c.right_at) - x0) > 1.5 or abs(max(c.left_at, c.right_at) - x1) > 1.5:
        return x0, x1
    inner = [l for l in lines_pt if x0 - 1 <= l <= x1 + 1]
    if not all(abs((l - x0) / per - round((l - x0) / per)) < 0.05 for l in inner):
        return x0, x1                            # (the lines between are not every decade's)
    lo = [l for l in lines_pt if x0 - per + 1 < l < x0 - 1]
    hi = [l for l in lines_pt if x1 + 1 < l < x1 + per - 1]
    return (max(lo) if lo else x0), (min(hi) if hi else x1)


def _reread_after_short_gaps(got, read_from, past, levels):
    """a line back after a short gap a width off (a null between, the
    reading under the scale after it): each stretch between gaps of 3 or
    more that is mostly past the scale is read again, from its start (or
    from the stretch before's, where the line went off the scale's far
    edge on its way in) to the end, from each wrap level in `levels`;
    kept where that halves what is past the scale in the stretch and is
    no worse from there on. read_from(start, k0) -> readings from start
    to the end; past(readings) -> the share past the scale. Only where
    the line is read past its scale most of the way (a curve is printed on
    its scale: one really past it for a while is left so). got is changed
    in place"""
    if past(got) <= 0.5:
        return
    parts = _stretches(got, gap=3)
    for m_, (a_, b_) in enumerate(parts):
        if b_ - a_ < 20 or past(got[a_:b_]) <= 0.5:
            continue
        for s_ in ([a_, parts[m_ - 1][0]] if m_ else [a_]):
            alt = next((alt for alt in (read_from(s_, k0) for k0 in levels)
                        if past(alt[a_ - s_:b_ - s_]) < 0.5 * past(got[a_:b_]) and past(alt) < past(got[s_:])),
                       None)
            if alt is not None:
                got[s_:] = alt
                break


_GAS_KINDS = {"total_gas", "methane", "ethane", "propane", "butane", "pentane", "heavy_gas", "co2", "h2s"}


def _reread_past_runs(got, read_from, past, lo, hi, run=50, follow=False):
    """a line a width off from where it crossed an edge, to the end: each
    run of `run` or more readings past the scale is read again afresh from
    its start (the crossing read the wrong way: a reading under the scale
    drawn wrapped, not one over it), where the line is read past its scale
    most of the way, or where the run is over the scale straight after a
    reading under it (a line back from a dive to the null cannot have gone
    over the top on the way); kept where that halves what is past the
    scale from there on. With follow (gas, which can be over its scale
    most of a lateral for real), the first way only where read afresh the
    line also follows on from the reading before the run at least as
    closely: a line that went over the top for real, by the edge just
    before, follows on as it was read and would jump the track's width
    read afresh. got is changed in place"""
    over = lambda r: r is not None and r[1] and r[0] > hi
    under = lambda r: r is not None and r[0] < lo            # (a dive pinned at the null too)
    i = 0
    while i < len(got):
        if got[i] is None or not past([got[i]]):
            i += 1
            continue
        j = i
        while j < len(got) and (got[j] is None or past([got[j]])):
            j += 1
        back = over(got[i]) and any(under(r) for r in got[max(0, i - 10):i])
        if j - i >= run and (past(got) > 0.5 or back):
            alt = read_from(i, 0)
            if past(alt) < 0.5 * past(got[i:]):
                before = next((got[x][0] for x in range(i - 1, max(-1, i - 11), -1) if got[x] is not None), None)
                first = next((r[0] for r in alt if r is not None), None)
                if (back or not follow or before is None or first is None
                        or abs(first - before) <= abs(got[i][0] - before)):
                    got[i:] = alt
        i = j
    # a run over the scale straight after a gap, the reading before the gap
    # only just over the top (not gas): whether the line was still wrapped
    # after the gap was a guess (unless it goes on where it left off). Read
    # again afresh from there, kept where that halves what is past the
    # scale from there on
    g = 3
    while g < len(got) and not follow:
        if over(got[g]) and all(r is None for r in got[g - 3:g]):
            prior = next((x for x in range(g - 1, max(-1, g - 31), -1) if got[x] is not None), None)
            j = g
            while j < len(got) and (got[j] is None or past([got[j]])):
                j += 1
            # (where the line was going: on from the reading before the gap
            # along the line's slope there, a dashed line's gap)
            prior2 = next((x for x in range(prior - 1, max(-1, prior - 6), -1) if got[x] is not None), None) \
                if prior is not None else None
            going = got[prior][0] if prior is not None else None
            if prior2 is not None:
                going += (got[prior][0] - got[prior2][0]) * (g - prior) / (prior - prior2)
            if prior is not None and over(got[prior]) and got[prior][0] <= hi + 0.15 * (hi - lo) and j - g >= run \
                    and abs(got[g][0] - going) > 0.05 * (hi - lo):          # (not on where it was going)
                alt = read_from(g, 0)
                if past(alt) < 0.5 * past(got[g:]):
                    got[g:] = alt
            g = max(g + 1, j)
            continue
        g += 1


def _stretches(got, gap=30):
    """[(start, end)] of the stretches of readings between gaps of `gap`
    or more with nothing read"""
    out, start, empty = [], None, 0
    for i, r in enumerate(got):
        if r is None:
            empty += 1
            continue
        if start is None:
            start = i
        elif empty >= gap:
            out.append((start, i - empty))
            start = i
        empty = 0
    if start is not None:
        out.append((start, len(got)))
    return out


def _track_edges(lines_pt, a_left, a_right):
    """the long lines either side of a caption's two numbers"""
    lo = [x for x in lines_pt if x <= a_left + 1.0]
    hi = [x for x in lines_pt if x >= a_right - 1.0]
    if not lo or not hi:
        return None
    return max(lo), min(hi)


class Strokes:
    """every coloured or dark stroke on the log pages, on the stitched log:
    by colour, then by line width, [(d0, a0, d1, a1)] with d depth and a
    across, d0 <= d1. A stroke straight across at one depth is left out: it
    says nothing between depths."""

    def __init__(self, doc, pages):
        self.by = collections.defaultdict(lambda: collections.defaultdict(list))
        self.flats = collections.defaultdict(lambda: collections.defaultdict(list))
        for P in pages:
            for dr in doc[P.page - 1].get_drawings():
                c = dr.get("color")
                if c is None:
                    continue
                key = tuple(round(v, 2) for v in c[:3])
                w = round(dr.get("width") or 0.0, 2)
                out = self.by[key][w]
                for it in dr["items"]:
                    if it[0] == "l":
                        p, q = it[1], it[2]
                    elif it[0] == "c":
                        p, q = it[1], it[4]
                    else:
                        continue
                    da, db = P.depth(p.x, p.y), P.depth(q.x, q.y)
                    if not (P.on(da, 0.01) or P.on(db, 0.01)):
                        continue
                    aa, ab = P.across(p.x, p.y), P.across(q.x, q.y)
                    if abs(da - db) < 1e-4:
                        # straight across at one depth: kept apart (a step's
                        # flat, which says a reading moved and did not wrap)
                        self.flats[key][w].append((da, min(aa, ab), da, max(aa, ab)))
                        continue
                    out.append((da, aa, db, ab) if da < db else (db, ab, da, aa))

    def of(self, colour, flats=False):
        want = L.rgb(colour)
        for key, groups in (self.flats if flats else self.by).items():
            if max(abs(a - b) for a, b in zip(key, want)) <= 0.02:
                return groups
        return {}


def _relative(segs, x0, x1):
    """strokes with across as a share of the track, 0 at x0 and 1 at x1;
    the track's borders (straight down it, long, at an edge) left out"""
    w = x1 - x0
    out = []
    for da, aa, db, ab in segs:
        pa, pb = (aa - x0) / w, (ab - x0) / w
        if abs(pa - pb) < 1e-4 and db - da > 3.0 and (abs(pa) < 0.01 or abs(pa - 1) < 0.01):
            continue
        out.append((da, pa, db, pb))
    return out


def _inside(segs):
    """how far the strokes run inside the track, in metres down it"""
    return sum(db - da for da, pa, db, pb in segs if -0.005 <= pa <= 1.005 and -0.005 <= pb <= 1.005)


def _inside_drawn(segs):
    """_inside without straight runs down the track over 3 m: a grid's
    lines in the curve's colour (a grey curve on a grey grid) say nothing"""
    return _inside([sg for sg in segs if not (abs(sg[1] - sg[3]) < 1e-4 and sg[2] - sg[0] > 3.0)])


def _series(segs, top, n, step):
    """for each depth top + i * step, the positions where the strokes cross it
    (a corner on the depth once, not once for each stroke that meets there)"""
    series = [[] for _ in range(n)]
    for da, pa, db, pb in segs:
        i0 = max(0, int(math.ceil((da - top) / step - 1e-9)))
        i1 = min(n - 1, int(math.floor((db - top) / step + 1e-9)))
        for i in range(i0, i1 + 1):
            d = top + i * step
            p = pa + (pb - pa) * (d - da) / (db - da)
            if not any(abs(p - q) < 1e-9 for q in series[i]):
                series[i].append(p)
    return series


ROW_PT = 0.72        # LogViewer draws on a grid of 0.01 in: every corner on it
SNAP_M = 2.5         # corners judged together over this much of a page


def _dash_unit(segs, inside):
    """for a dashed line (a fifth or more of the ends of its strokes in the
    track meet no other stroke): the unit of its drawing across the track
    (the smallest move across it its strokes make, as a share of the
    track); None for a line drawn whole"""
    ends = collections.Counter()
    for sg in segs:
        ends[(sg[0], sg[1])] += 1
        ends[(sg[2], sg[3])] += 1
    pts = [(sg[0], sg[1]) for sg in inside] + [(sg[2], sg[3]) for sg in inside]
    if not pts or sum(1 for p in pts if ends[p] == 1) < 0.2 * len(pts):
        return None
    moves = collections.Counter(round(abs(sg[1] - sg[3]), 4) for sg in inside if abs(sg[1] - sg[3]) > 1e-4)
    return min((v for v, n in moves.items() if n >= 5), default=None)


def _bent_fit(ps, t0, S):
    """the least-squares line through points ps (depth, place), straight
    between knots t0 + k S and bending only at them -> its root mean
    square miss"""
    lo = math.floor((ps[0][0] - t0) / S)
    n = math.ceil((ps[-1][0] - t0) / S) - lo + 1
    if n < 2:
        return 0.0
    a, b, c, y = [1e-6] * n, [0.0] * n, [0.0] * n, [0.0] * n      # the normal equations: tridiagonal
    rows = []
    for d, p in ps:
        u = (d - t0) / S - lo
        i = min(int(math.floor(u)), n - 2)
        w1 = u - i
        w0 = 1.0 - w1
        a[i] += w0 * w0
        a[i + 1] += w1 * w1
        c[i] += w0 * w1
        b[i + 1] += w0 * w1
        y[i] += w0 * p
        y[i + 1] += w1 * p
        rows.append((i, w0, w1, p))
    cc, yy = [0.0] * n, [0.0] * n
    for i in range(n):
        m = a[i] - (b[i] * cc[i - 1] if i else 0.0)
        cc[i] = c[i] / m if i < n - 1 else 0.0
        yy[i] = (y[i] - (b[i] * yy[i - 1] if i else 0.0)) / m
    x = [0.0] * n
    x[-1] = yy[-1]
    for i in range(n - 2, -1, -1):
        x[i] = yy[i] - cc[i] * x[i + 1]
    return math.sqrt(sum((p - w0 * x[i] - w1 * x[i + 1]) ** 2 for i, w0, w1, p in rows) / len(rows))


def _dash_step(segs, top, row):
    """the step a dashed line was recorded at: between its readings'
    corners (half a step up, on the row above: LogViewer's) the line runs
    straight, so its dashes' ends lie on a line bending only every step,
    at one place in it down the log (readings on whole steps from 0 m, as
    _hold has them). Of 1, 0.5 and 0.2 m, the coarsest that, over 20 m
    stretches, the dashes fit about as well as the next finer, the place
    it bends at in each stretch much the same and half a step up ->
    (that step, how far its readings are below where it bends: half a step
    and about half a row); None for a line drawn whole or in steps"""
    if not row:
        return None
    inside = [sg for sg in segs if -0.005 <= sg[1] <= 1.005 and -0.005 <= sg[3] <= 1.005]
    if len(inside) < 40 or sum(1 for sg in inside if abs(sg[1] - sg[3]) < 1e-4) > 0.5 * len(inside):
        return None
    q = _dash_unit(segs, inside)
    if not q:
        return None
    blocks = collections.defaultdict(set)
    for sg in inside:
        blocks[int((sg[0] - top) // 20.0)].add((sg[0], sg[1] / q))
        blocks[int((sg[0] - top) // 20.0)].add((sg[2], sg[3] / q))
    # judged on the stretches the line stays in the track through: where
    # it runs out its copy a scale width over comes in (a jump across)
    blocks = [ps for ps in map(sorted, blocks.values())
              if len(ps) >= 20 and all(abs(b[1] - a[1]) * q <= 0.35 for a, b in zip(ps, ps[1:]))]
    if len(blocks) < 3 or row > 0.7 * 0.2:
        return None
    tried = []
    for S in (1.0, 0.5, 0.2):
        k = max(1, int(round(2 * S / row)))
        got = [min((_bent_fit(ps, j * S / k, S), j * S / k) for j in range(k)) for ps in blocks]
        misses = sorted(m for m, _ph in got)
        x = sum(math.cos(2 * math.pi * ph / S) for _m, ph in got) / len(got)
        y = sum(math.sin(2 * math.pi * ph / S) for _m, ph in got) / len(got)
        at = math.atan2(y, x) / (2 * math.pi) * S
        off = abs((at - (S / 2 - row / 2) + S / 2) % S - S / 2)
        tried.append((S, misses[len(misses) // 2], math.hypot(x, y) >= 0.6 and off <= 0.15 * S,
                      (S - at + S / 4) % S - S / 4))
    # (where it bends within 0.15 of a step of LogViewer's place: a finer
    # step's line can bend about as steadily a fifth of a coarser step off;
    # the miss a unit and a half over the next finer step's at most: a
    # step coarser than the line's misses the corners between its bends)
    for i, (S, miss, steady, down) in enumerate(tried):
        if steady and miss <= 1.5 + (tried[i + 1][1] if i + 1 < len(tried) else 0.0):
            return S, down
    return None


def _solid(inside):
    """whether a line with many strokes straight down the track was drawn
    whole, reading to reading, its straight strokes readings repeated: not
    in steps (a step's strokes run straight, the jump across to the next
    left out, so they end where no stroke starts) nor dashed (its pieces
    apart). Nearly every stroke runs on into another, and those straight
    down are on the whole no longer than those across (a reading to the
    next, either way: a step drawn with its jump across a row has strokes
    straight down the step long, across a row)"""
    starts = {(round(sg[0], 5), round(sg[1], 5)) for sg in inside}
    joined = sum(1 for sg in inside if (round(sg[2], 5), round(sg[3], 5)) in starts)
    across = sorted(sg[2] - sg[0] for sg in inside if abs(sg[1] - sg[3]) >= 1e-4)
    down = sorted(sg[2] - sg[0] for sg in inside if abs(sg[1] - sg[3]) < 1e-4)
    return bool(across and down and joined >= 0.9 * len(inside)
                and down[len(down) // 2] <= 1.5 * across[len(across) // 2])


def _onto_readings(segs, top, step, row, cuts=(), like=None):
    """-> ({corner depth: the depth of the reading it was drawn for}, the
    step the readings were recorded at (None where the corners were left on
    the grid of `step`, below), how each stretch was found drawn). like: how
    the curve's main line was
    found drawn, for another line of it (the thin line one scale width
    off: its corners are moved with the main line's, stretch by stretch).

    LogViewer draws a line's corner for each reading, half its recorded
    step shallower than the reading (as _recorded_step's caller says), on
    the grid row (`row`, in metres) next above that; read where it crosses
    the readings' depths, a steep line is read off the peaks it draws, and
    between corners a row apart a reading's depth cannot be told from the
    strokes' lengths. So: where nearly all the corners in a stretch stand
    within a row of one place in a step (of 1, 0.5 or 0.2 m, or `step`; the
    page's depth scale can be a little off, so the place drifts down the
    log, and jumps at a page's edge: `cuts`, the depths the pages meet at),
    each is put on its reading. The rest of the line's corners are moved
    down half the step it was found recorded at. A line its strokes say was
    recorded coarser (_recorded_step) but whose corners fit only the grid of
    `step` (they stand wider than a row in the coarser step) has its corners
    left on the nearest point of that grid, for the caller to move half its
    recorded step as it moves a line not put back. Not
    where the line has a corner on every row (readings closer than the
    step), or most strokes straight down the track (a step drawn: its
    corners are where one reading gives way to the next, not readings)"""
    if not row:
        return {}, None, None
    inside = [sg for sg in segs if -0.005 <= sg[1] <= 1.005 and -0.005 <= sg[3] <= 1.005]
    if like is None and (len(inside) < 40 or
                         (sum(1 for sg in inside if abs(sg[1] - sg[3]) < 1e-4) > 0.3 * len(inside)
                          and not _solid(inside))):
        return {}, None, None
    cuts = sorted(cuts)
    # judged over stretches holding a dozen corners or so: a line its
    # strokes say was recorded every 0.5 or 1 m has five or two and a half
    # in SNAP_M, too few to tell
    rec0 = _recorded_step(inside) if like is None else None
    span = like[3] if like is not None else SNAP_M * max(1.0, (rec0 or 0.0) / 0.2)

    def block(d):
        k = bisect.bisect_right(cuts, d)
        return k, int((d - (cuts[k - 1] if k else top)) // span)

    blocks = collections.defaultdict(list)          # judged from the corners inside the track
    for d in {x for sg in inside for x in (sg[0], sg[2])}:
        blocks[block(d)].append(d)
    every = collections.defaultdict(list)           # and all the line's corners moved (past the edge too)
    for d in {x for sg in segs for x in (sg[0], sg[2])}:
        every[block(d)].append(d)
    half = 0.55 * row
    # a line its strokes say was recorded coarser than `step`, fit only on
    # the grid of `step`: its corners stay on the nearest point of that grid
    # (moved half its recorded step after, as a line not fit is)
    coarse = like is None and (_recorded_step([sg for sg in segs if -0.02 <= sg[1] <= 1.02 and -0.02 <= sg[3] <= 1.02])
                               or 0.0) > step + 1e-9
    def place(ds, S, h, origin):
        """(how many of a stretch's corners stand within a row of one place
        in the step, that place)"""
        rs = sorted(((d + h - origin) / S - round((d + h - origin) / S)) * S for d in ds)
        ring = rs + [r + S for r in rs]                      # the place in the step goes round
        best, j = (0, 0.0), 0
        for i in range(len(ring)):
            while ring[i] - ring[j] > 2 * half or i - j >= len(rs):
                j += 1
            if i - j + 1 > best[0]:
                best = (i - j + 1, (ring[i] + ring[j]) / 2)
        n, c = best
        return n, (c + S / 2) % S - S / 2

    def fit(coarse):
        found = {}
        for key, ds in blocks.items():
            if len(ds) < 12:
                continue
            for S in (1.0, 0.5, 0.2, step):
                # (not finer than its strokes say it was recorded, but for
                # the grid of `step`: a line recorded every metre has its
                # corners on the 0.2 m grid too, and the odd corners of a
                # stretch's few readings fit that by chance)
                if row > 0.7 * S or (rec0 and S < rec0 - 1e-9 and S != step):
                    continue
                h, origin = (S / 2, 0.0) if S > step + 1e-9 else (0.0 if coarse else S / 2, top)
                n, c = place(ds, S, h, origin)
                # where it was drawn: half a step up, then onto the row above,
                # half a row up on the whole (a coarser line on the grid of
                # `step`: on a point of it, either way)
                want = -row / 2 if h else 0.0
                if n >= 0.85 * len(ds) and abs(c - want) <= (0.3 * S if h else 0.35 * S):
                    found[key] = (S, h, origin, c)
                    break
        return found
    found = fit(coarse) if like is None else {}
    if like is None and found and not coarse and \
            collections.Counter(f[0] for f in found.values()).most_common(1)[0][0] <= step + 1e-9:
        # readings `step` apart whose corners stand, down the log on the
        # whole, nearer the readings' own depths than half a step up (some
        # logs' do: drawn there, or the page's scale off by that much):
        # left on the nearest point of the grid, as a coarser line's are
        xs = []
        for ds in blocks.values():
            if len(ds) >= 12:
                n, c = place(ds, step, step / 2, top)
                if n >= 0.85 * len(ds):
                    xs.append(2 * math.pi * c / step)
        if xs and abs(math.atan2(sum(map(math.sin, xs)), sum(map(math.cos, xs)))) * step / (2 * math.pi) > step / 4:
            coarse = True
            found = fit(True)
    if like is not None:
        found, rec, coarse, _span = like
    elif not found:
        return {}, None, None
    else:
        rec = collections.Counter(f[0] for f in found.values()).most_common(1)[0][0]
        if coarse and rec <= step + 1e-9 and (rec0 or 0.0) > 0.2 + 1e-9:
            # a line recorded every 0.5 or 1 m found mostly on the grid of
            # `step` only: its stretches' corners too few in its own step,
            # the grid's points by them a chance (0.2 m readings' corners
            # stand on the grid of 0.1 m steps, as drawn)
            return {}, None, None
    out = {}
    for key, ds in every.items():
        f = found.get(key)
        if f and f[0] == rec:
            S, h, origin, c = f
            for d in ds:
                r = ((d + h - origin) / S - round((d + h - origin) / S)) * S
                r = c + ((r - c + S / 2) % S - S / 2)        # its place nearest the stretch's
                out[d] = d + h - r if abs(r - c) <= half else d + h
        elif rec > step + 1e-9 or not coarse:
            for d in ds:
                out[d] = d + rec / 2
    whole = rec > step + 1e-9 or not coarse
    return out, (rec if whole else None), (found, rec, coarse, span)


def _moved(segs, onto):
    """the strokes with their corners put back on the readings (onto, from
    _onto_readings): those left with no depth between their ends go"""
    if not onto:
        return segs
    out = []
    for da, pa, db, pb in segs:
        a, b = onto.get(da, da), onto.get(db, db)
        if b - a > 1e-9:
            out.append((a, pa, b, pb))
    return out


def _jumps(segs, onto):
    """the strokes _moved lets go (both ends put on one reading: the line
    jumping there, out of the track maybe), as flat strokes just above
    that reading, for _moves (the step it drew arriving at the reading)"""
    out = []
    for da, pa, db, pb in segs:
        a, b = onto.get(da, da), onto.get(db, db)
        if b - a <= 1e-9 and (da, db) != (a, b) and abs(pa - pb) > 1e-4:
            out.append((b - 1e-6, pa, b - 1e-6, pb))
    return out


def _fill(values, top, step, most_m=FILL_M):
    """short gaps (a dashed line's) filled straight between their ends"""
    out = list(values)
    n = len(out)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        if 0 < i and j < n and (j - i) * step <= most_m:
            a, b = out[i - 1], out[j]
            for k in range(i, j):
                out[k] = a + (b - a) * (k - i + 1) / (j - i + 1)
        i = j
    return out


def read_line(main, wrap, left, right):
    """a curve's readings from its lines, down the log. LogViewer draws a
    reading twice: the main line, held inside the track (it lies along the
    scale's end, or folds back in from the other end, past it), and a thin
    line one scale width off it, which the PDF keeps whole where the page
    cuts it off: one width lower where readings run past the scale's high
    end, one width higher where they run below its low end. main[i],
    wrap[i]: where each crosses depth i, as a share of the track.
    -> [(value, exact) or None]

    A thin line is the reading, one scale width on, where the main line
    bears it out: the same reading inside the scale, or the main line along
    the end the reading is past. Where the two lie together (the main line
    folded back in, or the reading itself) the one that carries on from the
    reading above is taken. Elsewhere the main line inside the track is the
    reading; one along an end of the scale says only that the reading is
    past it (not exact)."""
    if right == left:
        return [None] * len(main)                 # a scale of no width (its ends read alike): no readings
    lo, hi = min(left, right), max(left, right)
    span = hi - lo
    tol = wscale.EDGE * span
    agree = 0.01 * span
    together = 0.025 * span                        # (two lines drawn in different widths cross a
    out, last = [], None                           #  depth a little apart)

    def val(p):
        return left + p * (right - left)

    def near(cands):
        return min(cands, key=lambda u: abs(u - last)) if last is not None else cands[0]

    for ms, ws in zip(main, wrap):
        vm = [val(p) for p in ms]
        mid = [u for u in vm if lo + tol < u < hi - tol]
        at_hi = any(u >= hi - tol for u in vm)
        at_lo = any(u <= lo + tol for u in vm)
        sure, either = [], []
        for u in (val(p) for p in ws):
            up, down = u + span, u - span          # the reading, were the thin line below it / above it
            # (the main line by an end too: a reading just inside it, the
            # thin line a width off on the far side)
            if any(abs(m - up) < agree or abs(m - down) < agree for m in vm):
                sure += [c for c in (up, down) if any(abs(m - c) < agree for m in vm)]
            elif (at_hi and up >= hi - tol) or (at_lo and down <= lo + tol):
                # the main line along the end the reading is past; where it
                # lies on both ends, or folded back in on the thin line too,
                # the one that carries on from the reading above
                sure += [c for c, ok in ((up, at_hi and up >= hi - tol), (down, at_lo and down <= lo + tol)) if ok]
                if any(abs(m - u) < together for m in vm):
                    sure.append(down if last is not None and last < lo else up)
            elif any(abs(m - u) < together for m in vm):
                # together: the main line folded back in on the thin one,
                # one width off the reading (past the high end, or past the
                # low end where the reading already is)
                either.append(down if last is not None and last < lo else up)
            elif not vm and last is not None:
                sure += [c for c in (up, down) if abs(c - last) < span / 4]
        r = None
        if sure:
            r = (near(sure), True)
        elif either:
            r = (near(either), True)
        elif mid:
            r = (near(mid), True)
        elif at_hi:
            r = (hi, False)
        elif at_lo:
            r = (lo, False)
        out.append(r)
        if r is not None:
            last = r[0]
    return out


def _moves(segs, top, n, step):
    """for each depth i, the stretches across the track the line covers
    between depth i - 1 and i: [(lo, hi)] (a step drawn flat across the
    track between two readings shows here, missed by the crossings)"""
    out = [[] for _ in range(n)]
    for da, pa, db, pb in segs:
        if db < da:
            da, pa, db, pb = db, pb, da, pa
        i0 = max(1, int(math.floor((da - top) / step + 1e-9)) + 1)
        i1 = min(n - 1, int(math.ceil((db - top) / step - 1e-9)))
        for i in range(i0, i1 + 1):
            a, b = top + (i - 1) * step, top + i * step
            u, v = max(da, a), min(db, b)
            if v < u - 1e-9:
                continue
            if db - da < 1e-9:
                xs = (pa, pb)
            else:
                xs = tuple(pa + (pb - pa) * (d - da) / (db - da) for d in (u, v))
            out[i].append((min(xs), max(xs)))
    return out


def _joined(ms):
    """a row's moves (from _moves) with those that meet joined: a line
    drawn in a few strokes between two readings covers them all"""
    out = []
    for a0, a1 in sorted(ms):
        if out and a0 <= out[-1][1] + 1e-3:
            out[-1] = (out[-1][0], max(out[-1][1], a1))
        else:
            out.append((a0, a1))
    return out


NULL = -999.25
JUNK = -99.99          # a mudlog's own "no reading", drawn as one too


def _junk_dives(line, top, step, left, right):
    """the readings where junk under a scale from nothing (-368 on gas
    0 - 1000) is drawn: the line dives well under the track and back up
    within 0.5 m, its bottom cut off the page. A wrapped line dips the
    same way where the reading falls under the scale's top for a moment:
    read_one_line takes these as junk only where the reading was in the
    scale. -> {index}"""
    out = set()
    if left != 0 or right == left:
        return out
    down = sorted(db for da, pa, db, pb in line if pb < -0.15 and pa > pb + 0.15)
    up = sorted(da for da, pa, db, pb in line if pa < -0.15 and pb > pa + 0.15)
    for d1 in down:
        d2 = next((u for u in up if 0 < u - d1 <= 0.5), None)
        if d2 is not None:
            out.update(range(int(round((d1 - top) / step)) - 3, int(round((d2 - top) / step)) + 4))
    return out


def _null_dips(line, top, step, left, right):
    """the readings where LogViewer drew the log's null (-999.25, no
    reading) as if it were one: on a wide scale its place is just past the
    low edge, and the line turns there (and its copy one width on). ->
    {index}"""
    if right == left:
        return set()
    out = set()
    for junk in (NULL,):
        pn = (junk - left) / (right - left)
        if -wscale.EDGE <= pn <= 1 + wscale.EDGE or abs(pn) > 3:
            continue
        # (a place on an edge is no sign: a reading of nothing is drawn there)
        at = [q for q in (pn - 1, pn, pn + 1) if -1.5 < q < 2.5 and min(abs(q), abs(q - 1)) > 0.02]
        outside, inside = [], []
        # the other ends of the strokes at each corner: a line that turns
        # at the null's place comes back the way it went; one running
        # straight through it (a steep rise), or the copy one width on of
        # a line running straight through, only passes it
        ends = collections.defaultdict(lambda: collections.defaultdict(list))
        for da, pa, db, pb in line:
            ends[round(da, 3)][pa].append(pb)
            ends[round(db, 3)][pb].append(pa)

        def passes(d, p):
            for p2, o in ends.get(round(d, 3), {}).items():
                if min(abs(p2 - p), abs(abs(p2 - p) - 1)) < 0.01 \
                        and any(a < p2 - 0.01 for a in o) and any(a > p2 + 0.01 for a in o):
                    return True
            return False
        # drawn flat along it (or its copy) for a stretch, in one stroke or
        # a stroke from each null to the next: no reading there all along
        # (a steady reading does not sit on it)
        flat = sorted((round(pa, 4), da, db) for da, pa, db, pb in line
                      if abs(pa - pb) < 1e-4 and any(abs(pa - q) < 0.004 for q in at))
        runs = []
        for p, da, db in flat:
            if runs and runs[-1][0] == p and da - runs[-1][2] < 1e-3:
                runs[-1][2] = max(runs[-1][2], db)
                runs[-1][3].add((da, db))
            else:
                runs.append([p, da, db, {(da, db)}])
        in_runs = set()
        # (a steady reading where the null's copy lies, gas pegged at 10000
        # on 0 - 11000, is come to and left by the line inside the track;
        # the null's copy is drawn to and from past an edge, where the copy
        # of the reading before or after it lies)
        near = [sg for sg in line if not (abs(sg[1] - sg[3]) < 1e-4 and any(abs(sg[1] - q) < 0.004 for q in at))]
        e_ = wscale.EDGE

        def gradual(d, p, end):
            return 0 <= p <= 1 and any(
                abs((db_ if end else da_) - d) < 1e-3 and -e_ <= pa_ <= 1 + e_ and -e_ <= pb_ <= 1 + e_
                for da_, pa_, db_, pb_ in near)
        steady = []
        for p_, da, db, members in runs:
            if gradual(da, p_, True) and gradual(db, p_, False):
                steady.append((da - 1e-3, db + 1e-3))
            elif db - da > 0.5:
                out.update(range(int(round((da - top) / step)), int(round((db - top) / step)) + 1))
                in_runs |= members
        for da, pa, db, pb in line:
            if abs(pa - pb) < 1e-4 and (da, db) in in_runs:
                continue                     # (marked with its run)
            for d, p in ((da, pa), (db, pb)):
                if any(a_ <= d <= b_ for a_, b_ in steady):
                    continue                 # (a steady reading there, and its copy)
                if any(abs(p - q) < 0.004 for q in at) and not passes(d, p):
                    (inside if 0 <= p <= 1 else outside).append(int(round((d - top) / step)))
        # past the track nothing else is drawn there: the line on its way
        # down to it and back up is no reading either. Its copy inside the
        # track counts only beside that (the line's own corner can meet it)
        for j in outside:
            out.update(range(j - 3, j + 4))
        out.update(j for j in inside if any(abs(j - o) <= 5 for o in outside))
    return out


def _junk_flats(line, top, step, left, right):
    """the readings where a mudlog's own "no reading" (-99.99) is drawn
    flat for a stretch: on a wide scale from nothing just past the low
    edge, its copy one width on inside the track (a steady reading does not
    sit exactly there) -> {index}"""
    if right == left or left != 0:
        return set()
    pn = (JUNK - left) / (right - left)
    if -wscale.EDGE <= pn or pn < -0.5:
        return set()
    # (a dashed line draws it in dashes: those close together are one stretch)
    flat = sorted((da, db) for da, pa, db, pb in line
                  if abs(pa - pb) < 1e-4 and min(abs(pa - pn), abs(pa - pn - 1)) < 0.002)
    spans = []
    for da, db in flat:
        if spans and da - spans[-1][1] < 0.8:
            spans[-1][1] = max(spans[-1][1], db)
            spans[-1][2] += 1
        else:
            spans.append([da, db, 1])
    # (a steady reading of the copy's value, gamma 100 on 0 - 200, is come
    # to and left gradually, in a slope or a step drawn flat; the line
    # jumps to and from the "no reading")
    near = [(da, pa, db, pb) for da, pa, db, pb in line
            if not (abs(pa - pb) < 1e-4 and abs(pa - pn - 1) < 0.002)]

    def gradual(d, end):
        p = pn + 1
        return any(abs((db_ if end else da_) - d) < 1e-3 and abs(pa_ - p) <= 0.1 and abs(pb_ - p) <= 0.1
                   for da_, pa_, db_, pb_ in near)
    out = set()
    for da, db, n in spans:
        if db - da > 0.5 and (n >= 3 or db - da > 1.0) and not (gradual(da, True) and gradual(db, False)):
            out.update(range(int(round((da - top) / step)), int(round((db - top) / step)) + 1))
    return out


def read_one_line(series, left, right, moves=None, under=False, nulls=(), dives=(), k0=0, junk=(), drawn_wraps=False):
    """a curve's readings where LogViewer drew it with one line only, down
    the log: series[i], where its line crosses depth i as a share of the
    track, unclipped (the PDF keeps the line past the track's edge, cut off
    on the page). -> [(value, exact) or None]

    Past the scale's high end the line stops at the first reading past it
    and goes on one scale width lower, in from the low end, until the
    readings come back. Where both are drawn at a depth (the two lie one
    track width apart) the one past the end is the reading and says the
    line has wrapped; the one in the track with one below the low end is
    the reading in the scale (or, where the line is already below the low
    end, the one below it). The wrapped line running out of the low end,
    or the line running out of the high end and carrying on lower, says the
    same with no pair drawn. Between, the line in the track is the reading,
    one scale width on while wrapped. With nothing drawn to say so, a jump
    from the top quarter of the track to the bottom quarter is a wrap, and a
    jump of the wrapped line back up ends it, unless the line is drawn
    across the track between the two readings (moves[i], from _moves: a
    step drawn flat): then the reading really moved. A wrong wrap would
    misread everything until the next jump, a missed one only the readings
    past the scale, so a jump is taken for a wrap only where it plainly is
    one. On a linear scale (under: one that starts above nothing; or one
    from nothing, which only junk readings run under), a pair by the low
    edge is below the scale where the line just was there. At nulls (the
    log's null drawn as a reading, _null_dips) there is no reading, and the
    line starts afresh after it."""
    if right == left:
        return [None] * len(series)                 # a scale of no width (its ends read alike): no readings
    lo, hi = min(left, right), max(left, right)
    e = wscale.EDGE
    out, k, last = [], k0, None                  # k: scale widths the line in the track is off the reading
    leapt = -10 ** 9                             # where the line last leapt up over half the track

    def val(p):
        return left + p * (right - left)

    def nearest(cands):
        return min(cands, key=lambda c: abs(c[0] - last)) if last is not None else cands[0]

    def carries_on(i, p):
        """the line in the track goes on from p below depth i (a scribble
        across the track draws one-off pairs)"""
        for ps in series[i + 1:i + 4]:
            inside = [q for q in ps or () if -e <= q <= 1 + e]
            if inside:
                return any(abs(q - p) < 0.25 for q in inside)
        return False

    def crossed(i, a, b):
        """the line is drawn across the track between places a and b since
        the last reading, down to depth i: through the middle between them
        (a dashed line's dashes too), or in one stroke from one to the other"""
        lo, hi = min(a, b) + 0.08, max(a, b) - 0.08
        j0 = i if last_i is None else max(last_i + 1, i - 5)
        if any(lo < q < hi for ps in series[j0:i + 1] for q in ps or ()):
            return True
        return bool(moves) and any(lo < a0 < hi or lo < a1 < hi or (a0 <= lo and a1 >= hi)
                                   for ms in moves[j0:i + 1] for a0, a1 in ms)

    def low_a_while():
        """the line has run along the bottom of the track for its last
        readings (junk under a scale from nothing comes after such a run; a
        wrapped line coming down fast through the track runs out too)"""
        got = [(r[0] - left) / (right - left) for r in out[-15:] if r is not None][-5:]
        return len(got) >= 2 and all(-0.2 <= q <= 0.3 for q in got)       # (junk just under counts)

    def back_in_at_top(i, at):
        """since the last reading (at, in the track) the line went on down
        and was next drawn by the top of the track (a dashed line's dashes
        after a gap): a wrapped line run out of the low end and the reading
        in again from the top"""
        if last_i is None or not moves:
            return False
        for j in range(last_i + 1, i):
            seen_ = [q for a0, a1 in moves[j] for q in (a0, a1)] + list(series[j] or ())
            if any(q > 1 + e for q in seen_):
                return False                     # the line itself past the top: still wrapped
            if any(q >= 0.85 for q in seen_):
                return True                      # by the top, with only the line going down before
            if any(q > max(at, 0.2) + 0.03 for q in seen_):
                return False
        return False

    def high_a_while():
        """the line has been up by the top of the track for its last two
        readings (a line that only leapt there is no wrap when it drops)"""
        got = [(r[0] - left) / (right - left) for r in out[-15:] if r is not None][-2:]
        return len(got) == 2 and all(0.85 <= q <= 1.2 for q in got)

    def went_under(i):
        """the line ran out of the low edge just above depth i"""
        if any(q <= e for ps in series[max(0, i - 2):i] for q in ps or ()):
            return True
        return bool(moves) and any(a0 <= e for ms in moves[max(0, i - 1):i + 1] for a0, _a1 in ms)

    def comes_back(i):
        """the line in the track is back near the top within 3 m below
        depth i: a short wrap ends when the reading falls back under the
        scale's end; a real drop to the background stays down"""
        for ps in series[i + 1:i + 31]:
            if any(0.6 <= q <= 1 + e for q in ps or ()):
                return True
        return False

    def drawn_down(i, a):
        """the line drawn in one stroke from where it was down past the
        low edge to a (junk under a scale from nothing dives so)"""
        return last is not None and last - a >= 0.05 and bool(moves) and any(
            a0 <= a + 0.01 and a1 >= last - 0.01 for a0, a1 in _joined(moves[i]))

    def around_down(i):
        """since the last reading, low in the track, the line was drawn on
        down to the low edge, in at the top and down across the middle,
        with no reading where it went round (a dashed line's gaps): the
        wrapped line ran out of the low end and is back in the scale (not
        one drawn up from where it was out of the top: a spike over it)"""
        if last_i is None or last is None or not moves or i - last_i > 10 or last - k > 0.3:
            return False
        ms = [m for ms_ in moves[last_i + 1:i + 1] for m in ms_]
        if any(abs(a0 - (last - k)) <= 0.02 and a1 > 1 + e
               for a0, a1 in _joined([m for ms_ in moves[last_i + 1:i] for m in ms_])):
            return False
        # (a piece by each edge, the top one drawn in the track, not the
        # line's copy past it; and one in the middle of the track, not a
        # stroke across all of it)
        return (any(a0 <= 0.05 and a1 <= 0.5 for a0, a1 in ms)
                and any(a1 >= 0.95 and 0.5 <= a0 <= 1 + e for a0, a1 in ms)
                and any(a0 < 0.6 and a1 > 0.4 and a0 > e and a1 < 1 - e for a0, a1 in ms))

    from_right = right == 0 and left > 0            # (a scale from nothing drawn right to left)

    def passing(i, ps):
        """the line drawn across the track in one stroke at depth i with
        nothing drawn just above, and not going on below from where it
        crosses: a stroke between readings far past the scale (junk, -9100
        on gas 0 - 2000) passing through on its way, not a reading (after
        three or more rows with nothing drawn, in one stroke from or to past
        an edge: a dashed line's gap between dashes is shorter, and two
        marks far apart are not one stroke)"""
        if i < 3 or not ps or any(series[j] for j in range(i - 3, i)) or not moves or not moves[i]:
            return False
        if not any(a1 - a0 >= 0.5 and (a0 < -e or a1 > 1 + e) for a0, a1 in _joined(moves[i])):
            return False
        return not any(carries_on(i, p) for p in ps if -e <= p <= 1 + e)

    def came_down(i, r):
        """the line drawn higher than r past the top since the last reading:
        at depth i it comes down from far over the scale (a spike past it
        more than a width), not out of the top on its way up"""
        if last_i is None or not moves:
            return False
        return any(a1 > r + 0.05 for ms in moves[last_i + 1:i + 1] for _a0, a1 in ms)

    def from_below(i, r):
        """the line drawn up to r past the top in one sweep from under the
        low edge at depth i: back from far under the scale (junk, -9500 on
        gas 0 - 1000) through the track, not out of the top from the reading"""
        return bool(moves) and any(a0 < -e and a1 >= r - 0.01 for a0, a1 in _joined(moves[i]))

    def ran_out_low_in_top(i):
        """the line drawn out of the low edge and in again at the top just
        now: a wrap under the scale LogViewer drew, not one guessed"""
        if not drawn_wraps:
            return False
        ms = [m for ms_ in (moves or [])[max(0, i - 3):i + 1] for m in ms_]
        return any(a0 <= e and a1 > 2 * e for a0, a1 in ms) and any(a1 >= 1 - e and a0 < 1 - 2 * e for a0, a1 in ms)

    last_i, seen, under_since, before_gap, dive_junk = None, [], None, None, False
    # the null's place on the scale (-999.25 drawn as a reading): after a
    # stretch of it the line comes back from there
    p_null = (NULL - left) / (right - left) if right != left else None
    null_run = null_along = 0
    drawn_under = False                      # (k -1 from a wrap drawn under the scale)

    def in_top(j):
        return j not in junk and any(q >= 0.5 for q in series[j] or ())
    # rows with the line drawn in the top half, summed down the log once it
    # first runs under the scale: a long stretch under it is counted at once
    # (row by row at each reading it took a 30-page log over 15 minutes)
    tops = None
    for i, ps in enumerate(series):
        if k != -1:
            drawn_under = False
        if out and out[-1] is not None:
            last_i = i - 1
        if k == -1:
            under_since = i - 1 if under_since is None else under_since
            # (the last 1 m; the log's own "no reading" drawn flat is no part of it)
            top_ps = [q for j in range(max(under_since, i - 10), i) if j not in junk for q in series[j] or () if q >= 0.5]
            if tops is None:
                tops = [0]
                for j in range(len(series)):
                    tops.append(tops[-1] + in_top(j))
            # (under from the very first row, the row before it is the last
            # row, as it always was)
            drawn = tops[i] - tops[under_since] if under_since >= 0 else tops[i] + in_top(under_since)
            if not under and i - under_since > 10 and top_ps and max(top_ps) - min(top_ps) > 0.03 \
                    and drawn >= 0.7 * (i - under_since):    # (a line drawn all along, not junk's bits)
                k, under_since = 0, None         # junk under a scale from nothing sits flat: a line
                if last is not None:             # in from the top that moves for 1 m is the reading
                    last += 1
        else:
            under_since = None
        if last is not None and i - last_i > 30 and not (
                any(q > 1 + e for q in seen) or (any(q >= 1 - e for q in seen) and not any(q <= e for q in seen))):
            before_gap = last if k == 0 else None
            last, k = None, 0                    # nothing read for 30 readings: the line starts afresh
            #                                      (unless it went off past the top: it comes back wrapped)
        if ps:
            seen = list(ps)
        if i in dives and i - 1 not in dives:
            dive_junk = k == 0                   # a dive from the reading in the scale is junk; from a
        #                                          wrapped one it is the reading under the top for a moment
        if i in nulls or (i in dives and dive_junk):
            out.append(None)
            last, k = None, 0
            if i in nulls:
                null_run += 1
                if p_null is not None and any(abs(q - (p_null - math.floor(p_null))) < 0.004 for q in ps or ()):
                    null_along += 1
            continue
        if null_run >= 5 and null_along >= 0.8 * null_run and p_null is not None \
                and not (0 <= p_null <= 1) and abs(p_null) < 3:
            # back from a stretch of the null drawn along its place (its
            # copy in the track all the way: not a dip to it and back): the
            # line leaves it from there, wrapped the way the copy is drawn
            k = math.floor(p_null)
            last, last_i = p_null, i - 1
        null_run = null_along = 0
        if i in junk:
            pj = (JUNK - left) / (right - left)
            out.append((JUNK, True))             # the log's own "no reading", as it holds it
            last, k = pj, -1
            continue
        if passing(i, ps):
            out.append(None)                     # a stroke passing through, not the line read:
            last, k = None, 0                    # the line starts afresh after it (where it was
            continue                             # before the junk says nothing)
        pts = sorted(ps or ())
        # on a scale from nothing, a reading of nothing (or a little under)
        # is drawn on both edges at once, nothing else drawn: it reads 0
        # where the reading before was low (by the top it is the top)
        if left == 0 and k == 0 and (last is None or last <= 0.2) and not any(0.02 < q < 0.98 for q in pts) and any(
                abs(b - a - 1) < 0.03 and abs(a) <= 0.012 and abs(b - 1) <= 0.012
                for j, a in enumerate(pts) for b in pts[j + 1:]):
            out.append((float(left), True))
            last = 0.0
            continue
        # two lines one on each edge (a frame, or a line pinned at both
        # ends) say nothing about where the reading is
        pairs = [(a, b) for j, a in enumerate(pts) for b in pts[j + 1:]
                 if abs(b - a - 1) < 0.03 and not (abs(a) <= e and abs(b - 1) <= e)]
        if pairs and any(b > 1 + e for a, b in pairs) and k != 1:
            a, b = pairs[-1]
            # a wrap starts where the line just was, up at the top, and goes
            # on from the low end (a scribble, or a line from a gap in the
            # data, draws one-off pairs)
            if not carries_on(i, a) or last is None or abs(b - last) > 0.35:
                pairs = [(a, b) for a, b in pairs if b <= 1 + e]
        r = None
        if pairs:
            a, b = pairs[-1] if any(b > 1 + e for a, b in pairs) else pairs[0]
            if b > 1 + e:
                r, k = b, 1
            elif a < -e:
                # below the low end only where the line already is (mudlog
                # readings rarely go under a scale that starts at nothing)
                if k == -1 or (last is not None and abs(a - last) < abs(b - last) and (
                        ((under or (left == 0 and low_a_while())) and abs(a - last) < 0.25)
                        or (left == 0 and drawn_down(i, a)))):     # (a stroke down to it: however far)
                    drawn_under = drawn_under or (drawn_wraps and k != -1)    # (the pair is the wrap, drawn)
                    r, k = a, -1
                else:
                    r, k = b, 0
            else:
                r, k = nearest([(b, 0), (a, 0)])
            out.append((val(r), True))
            last = r
            continue
        inside = [p for p in pts if -e <= p <= 1 + e]
        out_lo = [p for p in pts if p < -e]
        out_hi = [p for p in pts if p > 1 + e]
        if k == 1 and inside and (out_lo or (moves and any(
                a1 - a0 > 0.02 and a0 < -e and a1 > -0.05 for a0, a1 in moves[i]))   # (one that reaches the low edge)
                or around_down(i)):
            k = 0                                # the wrapped line runs out of the low end: back in the scale
        elif k == 0 and out_hi and last is not None and not any(abs(q - last) < 0.08 for q in inside):
            # (not where the line goes on inside the track from the reading
            # above: what runs out of the top there is another line)
            r = min(out_hi, key=lambda p: abs(p - last))
            if abs(r - last) < 0.5 and carries_on(i, r - 1) and not came_down(i, r) and not from_below(i, r):
                k = 1                            # out of the high end, on one width lower
                out.append((val(r), True))
                last = r
                continue
        if not inside:
            # the line just past an edge: read where it is drawn, but a line
            # grazing the edge says nothing about a wrap
            past = [p for p in pts if p < -e or p > 1 + e]
            if past and last is not None:
                r = min(past, key=lambda p: abs(p - last - (1 if k == 1 and p < 0 else 0)))
                if r > 1 and k == 1 and abs(r + 1 - last) < abs(r - last):
                    v = r + 1                    # the wrapped line itself past the top: past twice
                elif r > 1:
                    v = r                        # the line past the top is the reading itself
                    if k == 1:
                        k = 0                    # ... and it is back: the wrapped line has ended
                else:
                    v = r + max(k, 0)            # the wrapped line just below the low edge
                if abs(v - last) < 0.5:
                    out.append((val(v), True))
                    last = v
                    continue
            out.append(None)
            continue
        mid = [p for p in inside if e < p < 1 - e]
        if mid:
            p = min(mid, key=lambda m: abs(m + k - last)) if last is not None else mid[0]
            prev = last - k if last is not None else None       # where the line was in the track
            if last is not None and abs(p + k - last) > 0.5 and moves and any(
                    -e <= a0 and a1 <= 1 + e and a0 <= min(p, prev) + 0.05 and a1 >= max(p, prev) - 0.05
                    for a0, a1 in moves[i]):
                pass                                 # drawn across the track: the reading moved
            elif k == 0 and under and last_i is not None and 1 < i - last_i <= 50 and p >= 0.8 \
                    and (last if last is not None else before_gap) is not None \
                    and (prev if last is not None else before_gap) <= 0.5 \
                    and abs(p - 1 - (last if last is not None else before_gap)) \
                    < abs(p - (last if last is not None else before_gap)):
                k = -1                           # back after a gap by the top, the reading before low: run
                #                                  under the scale (only its copy in from the top drawn)
                drawn_under = ran_out_low_in_top(i)
            elif last is not None and k == 0 and prev <= 0.25 and went_under(i) and not crossed(i, prev, p) and (
                    (p >= 0.9 and (under or low_a_while() or (left == 0 and ran_out_low_in_top(i))))
                    or ((left == 0 or under) and p >= 0.6 and ran_out_low_in_top(i))):  # (a fast fall: the copy well in)
                k = -1                           # gone just under the low edge, drawn in at the top
                #                                  (a real leap up draws its line across the track)
                drawn_under = ran_out_low_in_top(i)
            elif last is not None and k == 0 and prev >= 0.9 and p <= 0.1 and i - leapt > 20 and not crossed(i, p, prev) \
                    and high_a_while():
                k = 1                            # off the top edge, in at the low one, nothing drawn
                #                                  across between: wrapped (a real drop is drawn across)
            elif last is not None and k == 0 and prev >= 0.75 and p <= 0.25 and i - leapt > 20 and comes_back(i) \
                    and not crossed(i, p, prev):
                k = 1                            # off the top, in from the low end: wrapped (a line that
                #                                  leapt up just before is a spike coming back down)
            elif last is not None and k == 1 and prev <= 0.3 and back_in_at_top(i, prev):
                k = 0                            # the wrapped line out of the low end, in again from the top
            elif last is not None and k == 1 and p - prev > 0.3 and not crossed(i, prev, p):
                k = 0                            # the wrapped line jumps back up: the reading is back in the scale
                #                                  (one drawn up from where it was rose that fast)
            elif last is not None and k == -1 and (prev - p > (0.5 if drawn_under else 0.3)
                                                   or (p < 0.5 and not drawn_under and not from_right)):
                k = 0                            # (and a reading half a width under the scale is no
                #                                  dip: the line was wrapped, now in the scale; but
                #                                  one drawn out of the low edge and in at the top
                #                                  stays under it while it moves along, and so does
                #                                  one on a scale drawn from nothing at the right:
                #                                  under it is over its top, gas 2500 - 0 at 3700)
            if last is not None and k == 0 and p - (last - k) > 0.5:
                leapt = i
            out.append((val(p + k), True))
            last = p + k
        elif left == 0 and k == 0 and any(p >= 1 - e for p in inside) and any(-0.015 <= q < -e for q in pts):
            out.append((float(left), True))      # nothing, drawn just under the low edge and along the top
            last = 0.0
        elif any(p >= 1 - e for p in inside) and not any(p <= e for p in inside):
            if k == 0 and last is not None and last <= 0.25 and went_under(i) and not crossed(i, last, 1.0) \
                    and (under or low_a_while()):
                k = -1                           # gone just under the low edge, drawn in at the top
                #                                  (a real leap up draws its line across the track)
            if k == 1 and last is not None and abs(1 - last) < abs(2 - last):
                k = 0                            # wrapped just past the top, the line itself back along it
            out.append((val(1 + k), k != 0) if k else (hi if right > left else lo, False))
            last = 1 + k
        elif not any(p >= 1 - e for p in inside) and k == 0 and last is not None and high_a_while() and (
                (last >= 0.9 and moves and any(a1 >= 1 - e for a0, a1 in moves[i])
                 and not any(a0 < 0.5 < a1 for a0, a1 in moves[i]))
                or (last >= 0.95 and last_i is not None and i - last_i <= 4 and not crossed(i, 0.0, last))):
            k = 1                                # up to the top edge (or by it just before), only its
            out.append((val(1.0), True))         # wrap's copy on the low edge, nothing drawn across
            last = 1.0                           # between: over the top
        elif not any(p >= 1 - e for p in inside):
            if k == -1 and last is not None and abs(last) < abs(last + 1):
                k = 0                            # just under the scale, now the line on the low edge:
            #                                      back at nothing (not a width under)
            out.append((val(k), k != 0) if k else (lo if right > left else hi, False))
            last = 0.0 + k
        elif k == 0 and last is not None and last >= 0.9:
            out.append((hi if right > left else lo, False))      # on both edges at once from by the
            last = 1.0                           # top: pegged at the top (its wrap copy on the low edge)
        else:
            out.append(None)                     # on both edges at once: nothing to go on
    # nothing drawn between the line coming to an end of the scale and the
    # line back from the same end: it ran along that end, on the track's
    # edge (where LogViewer's line lies on the edge it is not drawn apart)
    def at_end(j, p_end, first):
        r = out[j] if 0 <= j < len(out) else None
        if r is not None and abs(r[0] - val(p_end)) <= 0.01 * abs(right - left):
            return True
        ms = (moves or [])[first] if 0 <= first < len(moves or []) else []
        return any(min(abs(a0 - p_end), abs(a1 - p_end)) <= 0.01 for a0, a1 in ms)
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        if 0 < i and j < len(out) and not any(series[x] for x in range(i, j)):
            for p_end in (1.0, 0.0):
                if at_end(i - 1, p_end, i) and at_end(j, p_end, j) \
                        and abs(out[i - 1][0] - val(p_end)) <= 0.05 * abs(right - left):
                    out[i:j] = [(val(p_end), False)] * (j - i)
                    break
        i = j
    return out


def _recorded_step(segs):
    """the step a curve was recorded at, from its drawn line: most of its
    strokes run from one reading to the next, so their length down the log
    is the step. Corners where the line is cut off at the track's edge split
    some strokes shorter, and a dashed line's dashes are shorter still (left
    out), so of 1, 0.5, 0.2 and 0.1 m the step is the largest that one
    stroke in seven matches (within a tenth of it: a sideways page's depth
    scale can be a little off); None when none does"""
    long_ = [(da, db) for da, _pa, db, _pb in segs if abs(db - da) >= 0.08]
    lens = [abs(db - da) for da, db in long_]
    if len(lens) < 20:
        return None
    for S in (1.0, 0.5, 0.2, 0.1):
        if sum(1 for L in lens if abs(L - S) <= max(0.012, 0.1 * S)) >= 0.15 * len(lens):
            return S if _in_step(long_, S) else None
    return None


def _in_step(strokes, S, window=10.0):
    """whether the line's corners fall a whole number of steps apart down
    the log: readings S apart put every corner at one place in the step.
    A line LogViewer drew simplified (its corners where it bends, not at the
    readings) has strokes of many lengths, some near S by chance, its
    corners anywhere. Judged over each `window` metres (a page's depth
    scale can be a little off, so the place can drift down the log)"""
    by = collections.defaultdict(list)
    for da, db in strokes:
        for d in (da, db):
            by[int(d // window)].append((d / S) % 1.0)
    got = tot = 0
    for ph in by.values():
        if len(ph) < 6:
            continue
        best = max(sum(1 for q in ph if min(abs(q - c), 1 - abs(q - c)) <= 0.1) for c in ph)
        got += best
        tot += len(ph)
    return tot == 0 or got >= 0.5 * tot


def _past_share(curve):
    """the share of a curve's readings past its scale, by more than a
    fiftieth of its width"""
    starts = [d for d, _l, _r in curve["scale"]]
    n = past = 0
    for i, v in enumerate(curve["values"]):
        if v is None:
            continue
        _d, l_, r_ = curve["scale"][max(0, bisect.bisect_right(starts, curve["top"] + i * curve["step"] + 1e-9) - 1)]
        lo, hi = min(l_, r_), max(l_, r_)
        n += 1
        past += v < lo - 0.02 * (hi - lo) or v > hi + 0.02 * (hi - lo)
    return past / n if n else 0.0


def _shift(values, k, blend=True):
    """readings moved k grid steps deeper (k need not be whole: between two
    readings the value is taken straight between them, or with blend False
    (a curve drawn in steps) the nearer one, the deeper at half way)"""
    out = []
    for i in range(len(values)):
        x = i - k
        j = int(math.floor(x))
        f = x - j
        a = values[j] if 0 <= j < len(values) else None
        b = values[j + 1] if 0 <= j + 1 < len(values) else None
        if f < 1e-9:
            out.append(a)
        elif not blend or a is None or b is None:
            out.append(a if f < 0.5 else b)
        else:
            out.append(round(a + (b - a) * f, 4))
    return out


def _coarse_step(own, row):
    """the step of a line drawn on grid rows (`row`, m) too coarse to show
    each reading's corner on its own (0.2 m readings on 1:480 and 1:600
    pages' 0.12 and 0.15 m rows): its corners a row or two apart, the
    strokes between them are on the whole the step long. 0.2 where they
    are, within a twentieth; None otherwise, or for a line drawn in steps
    (_row_shift's)"""
    if row < 0.1:
        return None
    long_ = [sg for sg in own if abs(sg[2] - sg[0]) >= 0.5 * row]
    if len(long_) < 40 or sum(1 for sg in long_ if abs(sg[1] - sg[3]) < 1e-4) > 0.3 * len(long_) \
            or sum(1 for sg in long_ if abs(sg[2] - sg[0]) > 2.5 * row) > 0.05 * len(long_):
        return None
    mean = sum(abs(sg[2] - sg[0]) for sg in long_) / len(long_)
    return 0.2 if abs(mean - 0.2) <= 0.01 else None


def _row_shift(own, row, step, rec):
    """how many grid steps to move a line drawn in steps deeper, where its
    recorded step cannot be told (rec None) on a page whose grid rows
    (`row` m) are coarse beside it: 0.2 m readings at 1:480 are drawn as
    steps a row or two long, their lengths no guide to the step, each step
    on the whole a row shallower than its reading. 0 otherwise"""
    if rec or row < 0.1:
        return 0.0
    long_ = [sg for sg in own if abs(sg[2] - sg[0]) >= 0.08]
    if long_ and sum(abs(sg[1] - sg[3]) < 1e-4 for sg in long_) > 0.3 * len(long_):
        return row / step
    return 0.0


def _hold(values, top, step, every):
    """readings on the grid from top by step, each taken at its nearest
    depth that is a whole number of `every` metres (ties go deeper)"""
    n = len(values)
    out = []
    for i in range(n):
        d = top + i * step
        j = int(round((math.floor(d / every + 0.5 + 1e-9) * every - top) / step))
        out.append(values[j] if 0 <= j < n else None)
    return out


def _offset(main, other):
    """how another line of the curve's colour runs beside its main line,
    where the main line crosses a depth once inside the track: 0 the same
    line again, 1 the thin line one scale width off it (either way); None
    if it keeps no steady distance (another curve, or other marks)"""
    qs = collections.Counter()
    n = 0
    for ms, os_ in zip(main, other):
        if len(ms) != 1 or not os_ or not (0.01 < ms[0] < 0.99):
            continue
        n += 1
        ks = {abs(round(o - ms[0])) for o in os_ if abs(o - ms[0] - round(o - ms[0])) < 0.02}
        qs.update(ks)
    if n < 5 or not qs:
        return None
    k, m = qs.most_common(1)[0]
    return k if m >= 0.6 * n and k in (0, 1) else None


def _in_track(series):
    """the crossings inside the track only: the main line is held inside it"""
    e = wscale.EDGE
    return [[p for p in ps if -e <= p <= 1 + e] for ps in series]


def read_curves(doc, pages, lines_pt, top, bottom, step=STEP, strokes=None, dropped=None):
    """-> [{name, kind, units, unit, top, step, values, scale, colour,
    track_pt, past_scale}]. dropped, a list, gets (name, why) for each
    captioned curve whose line could not be read"""
    dropped = dropped if dropped is not None else []
    caps = []
    grid = _grid_lines(doc, pages)
    from_grid = {}                                 # id(caption) -> (caption, the track its log scale was fitted to)
    for P in pages:
        ones = []
        found = L.captions(doc[P.page - 1], P.page - 1, P.across, ones)
        # a log scale printed with one decade (10) only: its ends from the
        # track's log grid where that is plain
        for c in ones:
            e = _track_edges(lines_pt, c.left_at, c.right_at)
            ends = e and _log_ends_from_grid(grid, e[0], e[1], c.left, c.left_at)
            if ends:
                c.left, c.right = ends
                c.left_at, c.right_at = e[0] + 0.5, e[1] - 0.5
                from_grid[id(c)] = (c, e)          # (the caption kept: an id is reused once freed)
                found.append(c)
        for c in found:
            x0, y0, x1, y1 = c.bbox
            # a caption is printed just below where its scale starts
            d = min(P.depth(x0, y0), P.depth(x1, y1)) - CAPTION_M
            # a note's word that took a depth label for a number (RPM 0
            # .. 1240 at 1241 m) is no caption: scales end on round numbers
            if any(abs(v - d) < 5 and v % 50 for v in (c.left, c.right)):
                continue
            # nor one that took a reading from the text (79.1): a scale's
            # ends of ten and more are whole numbers
            if any(abs(v) >= 10 and abs(v - round(v)) > 1e-6 for v in (c.left, c.right)):
                continue
            if P.on(d, 0.5):
                caps.append((d, c, P))
    # a number two captions both took (one curve's end, the other with no
    # number of its own on that side) belongs to the one in its track: no
    # line of the log between that one's name and the number
    def across_name(c, P):
        x0, y0, x1, y1 = c.bbox
        return sorted((P.across(x0, y0), P.across(x1, y1)))
    used = collections.defaultdict(list)
    for d, c, P in caps:
        used[(P.page, c.colour, round(c.left_at, 1), c.left)].append(c)
        used[(P.page, c.colour, round(c.right_at, 1), c.right)].append(c)
    shared = {id(c) for cs in used.values() if len({x.name for x in cs}) > 1 for c in cs}

    def apart(c, P):
        n0, n1 = across_name(c, P)
        return any(c.left_at + 1 < l < n0 - 1 or n1 + 1 < l < c.right_at - 1 for l in lines_pt)

    def own_side(c, P):
        """a resistivity caption that took another track's number on one
        side, with its own decade number on the other: its ends from the
        track's log grid"""
        if "resistivity" not in (c.kind or ""):
            return None
        n0, n1 = across_name(c, P)
        if any(c.left_at + 1 < l < n0 - 1 for l in lines_pt):
            v, at = c.right, c.right_at
        elif any(n1 + 1 < l < c.right_at - 1 for l in lines_pt):
            v, at = c.left, c.left_at
        else:
            return None
        if v not in (0.1, 1.0, 10.0, 100.0, 1000.0, 10000.0):
            return None
        e = _track_edges(lines_pt, at, at)
        ends = e and _log_ends_from_grid(grid, e[0], e[1], v, at)
        if not ends:
            return None
        c.left, c.right = ends
        c.left_at, c.right_at = e[0] + 0.5, e[1] - 0.5
        from_grid[id(c)] = (c, e)
        return c
    kept = []
    for d, c, P in caps:
        if id(c) in shared and apart(c, P):
            c = own_side(c, P)
            if c is None:
                continue
        kept.append((d, c))
    caps = kept
    # one curve per colour and name in a column: a curve captioned again
    # lower down, in full or cut short ("Gamma Ray", "Gam"), is the same
    # curve, named by its fullest caption; its scale from each caption down
    # the log
    curves = collections.OrderedDict()

    def same(a, b):          # one name the other cut short ("Gam", "mma Ray" in "Gamma Ray")
        a, b = re.sub(r"[^a-z0-9]", "", a.lower()), re.sub(r"[^a-z0-9]", "", b.lower())
        return bool(a and b) and (a in b or b in a)

    # a track at the side of the log can run to the page's edge, with no
    # line of its own there
    sides = [P.across(x, y) for P in pages for r in [doc[P.page - 1].rect] for x, y in ((r.x0, r.y0), (r.x1, r.y1))]
    edged = sorted(set(lines_pt) | ({min(sides), max(sides)} if sides else set()))
    # every scale each curve's own name is captioned with, down the whole
    # log (a name cut short is matched on all of them, not only those above)
    scales_of = collections.defaultdict(set)
    for d, c in caps:
        e = _track_edges(lines_pt, c.left_at, c.right_at) or _track_edges(edged, c.left_at, c.right_at)
        if e:
            scales_of[(c.colour, e, c.name)].add((c.left, c.right))
    for d, c in sorted(caps, key=lambda t: t[0]):
        e = _track_edges(lines_pt, c.left_at, c.right_at) or _track_edges(edged, c.left_at, c.right_at)
        if not e:
            continue
        # the same name (its scale may change down the log), or a name cut
        # short with a scale the curve is captioned with: two scales at
        # once are two curves
        key = next((k for k in curves if k[0] == c.colour and k[1] == e and (
            k[2] == c.name or (same(k[2], c.name) and (c.left, c.right) in scales_of[k]))), None)
        if key is None:
            key = (c.colour, e, c.name)
        curves.setdefault(key, []).append((d, c))
    # a caption that took another column's number (a depth label) lands in
    # a column of its own: of the curves of one colour and name, one with
    # a handful of captions beside one with many is that
    most = collections.Counter()
    for (colour, e, name), seen in curves.items():
        most[(colour, name)] = max(most[(colour, name)], len(seen))
    curves = collections.OrderedDict((k, v) for k, v in curves.items()
                                     if len(v) >= 3 or len(v) * 3 >= most[(k[0], k[2])])
    # a caption cut short by its column ("mma Ray") whose whole name is
    # another curve of its colour is that curve again, read in the wrong place
    def clipped(a, b):       # a starts inside one of b's words: "mma Ray" in "Gamma Ray"
        i = b.lower().find(a.lower())
        return a.lower() != b.lower() and i > 0 and b[i - 1].isalnum()

    curves = collections.OrderedDict(
        (k, v) for k, v in curves.items()
        if not any(o[0] == k[0] and clipped(k[2], o[2]) and len(curves[o]) >= len(v) for o in curves))
    strokes = strokes or Strokes(doc, pages)
    n = int(round((bottom - top) / step)) + 1
    row = ROW_PT * abs(pages[0].a) if pages else 0.0         # the drawing grid's row, in metres
    cuts = sorted(P.lo for P in pages)[1:]                   # where one page gives way to the next
    # the curves captioned in one block share a track: where one curve's
    # line shows the track runs on past a line (_widen), so do the others'
    band = {}
    for (colour, e, _name) in curves:
        ws = strokes.of(colour)
        if not ws:
            continue
        wm = max(ws, key=lambda w: (_inside(_relative(ws[w], *e)), w))
        w0, w1 = _widen(ws[wm], lines_pt, *e)
        b0, b1 = band.get(e, e)
        band[e] = (min(b0, w0), max(b1, w1))
    # a block inside a wider one that shares an edge with it is the same
    # band (its numbers stacked at another height fell between other lines)
    # where the wider block captions a real curve (a known name and a unit,
    # not a note like "WOB")
    real = {e for (colour, e, _name), seen in curves.items()
            if len(seen) >= 2 and any(c.kind and c.unit for _d, c in seen)}
    for e1 in list(band):
        for e2 in real:
            if (e2 != e1 and e2[0] <= e1[0] and e2[1] >= e1[1] and (e2[0] == e1[0] or e2[1] == e1[1])
                    and e2[1] - e2[0] <= 1.5 * (e1[1] - e1[0])):
                a, b = band[e1], band.get(e2, e2)
                band[e1] = (min(a[0], b[0]), max(a[1], b[1]))
    out = []
    for (colour, (x0, x1), _name), seen in curves.items():
        x0, x1 = band.get((x0, x1), (x0, x1))
        g0, g1 = _grid_edges(grid, lines_pt, x0, x1)
        # a track run off the page (no line at its edge) with no grid to
        # say where it ends, on a logarithmic scale (no even grid either):
        # where the line is on it cannot be told
        off_page = (x0 not in lines_pt and g0 == x0) or (x1 not in lines_pt and g1 == x1)
        x0, x1 = g0, g1
        # a scale one caption alone gives, between two that agree, is a
        # misread number, not a change of scale
        seen = [t for i, t in enumerate(seen)
                if not (0 < i < len(seen) - 1
                        and (seen[i - 1][1].left, seen[i - 1][1].right) == (seen[i + 1][1].left, seen[i + 1][1].right)
                        != (t[1].left, t[1].right))]
        names = collections.Counter((c.name, c.unit, c.kind) for _d, c in seen)
        best = max(names, key=lambda k: (k[2] is not None, names[k], len(k[0]) + len(k[1] or "")))
        first = next(c for _d, c in seen if (c.name, c.unit, c.kind) == best)
        x0, x1 = _past_decade_lines(first, lines_pt, x0, x1)
        fitted = next((from_grid[id(c)][1] for _d, c in seen if from_grid.get(id(c), (None,))[0] is c), None)
        if fitted:
            x0, x1 = fitted                      # its scale was fitted to these edges: no wider
        secs = []
        for d, c in seen:
            l_, r_ = _ends_from_decades(c, x0, x1)
            if not secs or (l_, r_) != secs[-1][1:]:
                secs.append((top if not secs else d, l_, r_))
        groups = {w: _relative(sg, x0, x1) for w, sg in strokes.of(colour).items()}
        groups = {w: sg for w, sg in groups.items() if sg}
        if not groups:
            dropped.append((first.name, "no line of its colour in its track"))
            continue
        wmain = max(groups, key=lambda w: (_inside_drawn(groups[w]), _inside(groups[w]), w))
        def read_as(onto_main, moved, how):
            """the curve read with its main line's corners put on the readings
            as onto_main says (how and the step it found: _onto_readings'), or
            as drawn (onto_main empty) -> the curve, or why it is left out"""
            # (another line of the colour too few to tell: moved as the main one)
            onto = {wmain: onto_main}
            dashed = _dash_step(drawn[wmain], top, row)
            for w, sg in drawn.items():
                if w != wmain:
                    onto[w] = _onto_readings(sg, top, step, row, cuts, like=how)[0] if how else {}
            groups = {w: _moved(sg, onto[w]) for w, sg in drawn.items()}
            if _inside(groups[wmain]) < 0.05 * (bottom - top):
                return "its line runs %.0f m of the log's %.0f m" % (_inside(groups[wmain]), bottom - top)
            main = _in_track(_series(groups[wmain], top, n, step))
            # the line where it runs out of the track, past the scale: the
            # strokes with one end inside it (other marks of the colour beyond
            # the track, another column's lines, are not the curve)
            e = wscale.EDGE
            # for a curve drawn with one line: the line without straight runs
            # along the track's edges (a box's sides; a pinned line says nothing
            # the reader can write), and where it runs out of the track
            line = [sg for sg in groups[wmain] if not (abs(sg[1] - sg[3]) < 1e-4 and abs(sg[2] - sg[0]) > 0.3
                                                      and (abs(sg[1]) < 0.003 or abs(sg[1] - 1) < 0.003))
                    and not (abs(sg[1] - sg[3]) < 1e-4 and abs(sg[2] - sg[0]) > 3.0)]   # one straight stroke over
            #                                                    3 m is a legend's sample line, not readings
            crossing = [sg for sg in line if (-e <= sg[1] <= 1 + e) != (-e <= sg[3] <= 1 + e)]
            whole = [ms + [p for p in ps if p < -e or p > 1 + e]
                     for ms, ps in zip(_in_track(_series(line, top, n, step)), _series(crossing, top, n, step))]
            flat = [sg for sg in _relative(strokes.of(colour, flats=True).get(wmain, []), x0, x1)
                    if -0.5 < sg[1] < 1.5 and -0.5 < sg[3] < 1.5]
            if onto.get(wmain):
                # (one at a corner put just below the reading it is put on: the
                # line leaving that reading, its jump across to the line's next
                # stretch, past a wrap maybe; on the reading's own depth it falls
                # between no two readings, for _moves)
                o = onto[wmain]
                flat = [(o[da] + 1e-6, pa, o[da] + 1e-6, pb) if da in o else (da, pa, db, pb) for da, pa, db, pb in flat]
                flat += _jumps(drawn[wmain], onto[wmain])
            moves = _moves(line + flat, top, n, step)
            wrap = [[] for _ in range(n)]
            for w, sg in groups.items():
                if w == wmain:
                    continue
                # (a grid drawn in the curve's colour at another width: its
                # straight runs down the track are not the line)
                sg = [x for x in sg if not (abs(x[1] - x[3]) < 1e-4 and x[2] - x[0] > 3.0)]
                ser = _series(sg, top, n, step)
                k = _offset(main, ser)
                if k == 0:
                    for i, ps in enumerate(_in_track(ser)):
                        main[i] += ps
                        whole[i] += ps
                elif k == 1:
                    for i, ps in enumerate(ser):
                        wrap[i] += ps
            two_lines = any(wrap)
            values, unsure, pinned = [None] * n, 0, {}
            for j, (d_from, left, right) in enumerate(secs):
                d_to = secs[j + 1][0] if j + 1 < len(secs) else bottom + step
                i0 = max(0, int(round((d_from - top) / step)))
                i1 = min(n, int(round((d_to - top) / step)))
                if two_lines:
                    got = read_line(main[i0:i1], wrap[i0:i1], left, right)
                else:
                    # a linear scale that starts above nothing (gamma 50 - 150)
                    # can be run under: the line wraps in from the top there
                    under = left != 0 and not (left > 0 and right > 0 and max(left, right) / min(left, right) >= 100)
                    args = dict(under=under,
                                nulls={i - i0 for i in _null_dips(line, top, step, left, right) if i0 <= i < i1},
                                dives={i - i0 for i in _junk_dives(line, top, step, left, right) if i0 <= i < i1},
                                junk={i - i0 for i in _junk_flats(line, top, step, left, right) if i0 <= i < i1})
                    lo_, hi_ = min(left, right), max(left, right)
                    tol = 0.02 * (hi_ - lo_)

                    def past(g):
                        rs = [r[0] for r in g if r is not None and r[1]]
                        return sum(1 for v in rs if v < lo_ - tol or v > hi_ + tol) / len(rs) if rs else 0.0

                    def settled(args):
                        got = read_one_line(whole[i0:i1], left, right, moves[i0:i1], **args)
                        # a curve is in its scale most of the way (it is printed on it):
                        # one read past it for most of the log started a width off (a
                        # reading under the scale at the top, drawn in from the top)
                        if past(got) > 0.5:
                            for k0 in ((-1, 1) if under else (1,)):
                                alt = read_one_line(whole[i0:i1], left, right, moves[i0:i1], k0=k0, **args)
                                if past(alt) < 0.5 * past(got):
                                    got = alt
                        # the same for a stretch the line starts afresh in after a
                        # long gap (it can start there a width off too)
                        got = list(got)
                        for a_, b_ in _stretches(got):
                            if b_ - a_ < 50 or past(got[a_:b_]) <= 0.2:
                                continue
                            sub = {kk: ({j - a_ for j in vv if a_ <= j < b_} if isinstance(vv, set) else vv)
                                   for kk, vv in args.items()}
                            for k0 in ((-1, 1) if under else (1,)):
                                alt = read_one_line(whole[i0 + a_:i0 + b_], left, right, moves[i0 + a_:i0 + b_], k0=k0, **sub)
                                if past(alt) < 0.5 * past(got[a_:b_]):
                                    got[a_:b_] = alt
                                    break

                        # and for a line back a width off after a short gap
                        def from_(s_, k0):
                            sub = {kk: ({j - s_ for j in vv if s_ <= j} if isinstance(vv, set) else vv)
                                   for kk, vv in args.items()}
                            return read_one_line(whole[i0 + s_:i1], left, right, moves[i0 + s_:i1], k0=k0, **sub)
                        _reread_after_short_gaps(got, from_, past, (-1, 1) if under else (1,))
                        kind = first.kind or V.curve(first.name)["key"]
                        gas = kind in _GAS_KINDS or (not kind and "gas" in first.name.lower())
                        _reread_past_runs(got, from_, past, lo_ - tol, hi_ + tol, follow=gas)
                        return got
                    got = settled(args)
                    # a wrap under the scale drawn (out of the low edge, in at the
                    # top) can be trusted to stay under while the line moves along:
                    # where reading so brings the line into its scale (another line
                    # crossing the track draws the same by chance)
                    if past(got) > 0.05:
                        alt = settled(dict(args, drawn_wraps=True))
                        if past(alt) < 0.6 * past(got):          # (its dives to the null are under the scale too)
                            got = alt
                for k, r in enumerate(got):
                    if r is None:
                        continue
                    if r[1]:
                        values[i0 + k] = round(r[0], 4)
                    else:
                        pinned[i0 + k] = round(r[0], 4)
                        unsure += 1
            # a line along the edge where the scale is nothing (gas 0 - 500): a
            # reading of nothing, not one past the scale (it cannot go below)
            for j, (d_from, left, right) in enumerate(secs):
                zero = 0.0 if left == 0 else 1.0 if right == 0 else None
                if zero is None:
                    continue
                d_to = secs[j + 1][0] if j + 1 < len(secs) else bottom + step
                for i in range(max(0, int(round((d_from - top) / step))), min(n, int(round((d_to - top) / step)))):
                    # (with, on the other edge, the line one width on: a reading
                    # of nothing is drawn on both)
                    # (not where the line came to both edges from by the top:
                    # pegged at the top, read so)
                    if values[i] is None and i not in pinned and main[i] and any(abs(p - zero) < 0.01 for p in main[i]) \
                            and all(abs(p - zero) < 0.01 or abs(abs(p - zero) - 1) < 0.01 for p in main[i]):
                        values[i] = 0.0
            # a line along the scale's end otherwise is the reading there or past
            # it: the end is written (a detector pegged at its top reads its top),
            # and counted as past the scale
            for i, v in pinned.items():
                if values[i] is None:
                    values[i] = v
            # a scale from above nothing over a thousandfold (a resistivity's over a
            # hundredfold: 0.2 - 2000, 1 - 100) is drawn logarithmic: the line's
            # place is the reading's logarithm between the ends; a gas scale
            # 10 - 1000 is not
            logs = []
            resist = "resistivity" in (first.kind or V.curve(first.name)["key"] or "")
            if off_page and any(l_ > 0 and r_ > 0 and (fitted or max(l_, r_) / min(l_, r_) >= (100 if resist else 1000))
                                for _d, l_, r_ in secs):
                return "its logarithmic scale runs off the page"
            for j, (d_from, left, right) in enumerate(secs):
                # (a scale fitted to its track's log grid is logarithmic whatever
                # it spans: 2 - 20 too)
                if left > 0 and right > 0 and (fitted or max(left, right) / min(left, right) >= (100 if resist else 1000)):
                    d_to = secs[j + 1][0] if j + 1 < len(secs) else bottom + step
                    i0 = max(0, int(round((d_from - top) / step)))
                    i1 = min(n, int(round((d_to - top) / step)))
                    for i in range(i0, i1):
                        if values[i] is not None:
                            pos = (values[i] - left) / (right - left)
                            values[i] = round(left * (right / left) ** pos, 4)
                    logs.append(round(d_from, 3))
            values = _fill(values, top, step)
            if sum(v is not None for v in values) < 10:
                return "fewer than 10 readings"
            # LogViewer draws a reading half its recorded step shallower than
            # its depth; the step is the spacing of the line's corners down the
            # log. The readings are put back where the log has them.
            # (from the strokes in this track only: a curve of the same colour
            # in another track is no part of this one's line)
            own = [sg for sg in drawn[wmain] if -0.02 <= sg[1] <= 1.02 and -0.02 <= sg[3] <= 1.02]
            rec = moved or _recorded_step(own) or _coarse_step(own, row)
            half = rec / 2 if rec else 0.0
            if dashed and dashed[0] != rec:
                # a dashed line: its dash ends are no readings (they fit a
                # finer step), its corners mostly in the gaps; its step from
                # where its dashes lie, the readings moved down from where it
                # bends (its corners put on a finer step's readings already:
                # the rest of half its step)
                values = _shift(values, ((dashed[0] - moved) / 2 if moved else dashed[1]) / step)
                values = _hold(values, top, step, dashed[0])
            elif moved:
                values = _hold(values, top, step, rec)      # (its corners already put back on the readings)
            elif half >= step / 4:
                long_ = [sg for sg in own if abs(sg[2] - sg[0]) >= 0.08]
                steps = long_ and sum(abs(sg[1] - sg[3]) < 1e-4 for sg in long_) > 0.5 * len(long_)
                values = _shift(values, half / step, blend=not steps)     # a step drawn flat is not blended
                # each reading held from half way to the reading before to half
                # way to the next, as the log's own LAS holds it (the line drawn
                # between readings is LogViewer's, not a reading)
                values = _hold(values, top, step, rec)
            elif _row_shift(own, row, step, rec):
                values = _shift(values, _row_shift(own, row, step, rec), blend=False)
            vc = V.curve(first.name)
            return {"name": first.name, "kind": first.kind or vc["key"], "units": first.unit,
                    "unit": V.unit(first.unit)["key"] if first.unit else None,
                    "top": round(top, 3), "step": step, "values": values,
                    "scale": [[round(d, 3), l, r] for d, l, r in secs], "colour": "#%06x" % colour,
                    "track_pt": [round(x0, 1), round(x1, 1)], "past_scale": unsure,
                    "recorded_step": rec, "shifted_m": round(half, 3) if half >= step / 4 else 0.0,
                    "log_scale_from": logs, "lines": 2 if two_lines else 1}
        # each line's corners put back on the readings they were drawn for
        drawn = groups
        onto0, moved0, how0 = _onto_readings(drawn[wmain], top, step, row, cuts)
        got = read_as(onto0, moved0, how0)
        # a curve is in its scale most of the way: one past it over twice as
        # often with its corners put back as read as drawn (and on a
        # fiftieth more of its readings) was moved where a wrap was read
        # another way (the line crossing an edge met between other
        # readings): read as drawn. (A line really past its scale for
        # stretches is read past it more where its corners are put back,
        # but not so much more)
        if onto0 and (isinstance(got, str) or _past_share(got) > 0.02):
            alt = read_as({}, None, None)
            if isinstance(alt, dict) and (isinstance(got, str) or (
                    _past_share(got) > max(2 * _past_share(alt), _past_share(alt) + 0.02))):
                got = alt
        if isinstance(got, str):
            dropped.append((first.name, got))
            continue
        out.append(got)
    return out


# ---------------------------------------------------------------- columns

def track_keys(title):
    """the data a column of the log holds, from its title (as
    wellsight_layout names a track's)"""
    t = (title or "").strip()
    low = t.lower()
    keys = set()
    k = V.key("column", t)
    if k:
        keys.add(k)
    if V.curve_track(t):
        keys.add("curves")
    if V.depth_column(t) or low == "depth" or V.curve(t)["key"] in ("md", "tvd"):
        keys |= {"depth", "interval"}
    if "slide" in low or "rotate" in low:
        keys.add("directional")
    if "%" in low and "lith" in low:
        keys.add("pct")
    elif "lith" in low or "cross section" in low:
        keys.add("rock")              # a horizontal log draws the rocks along its cross-section
    if "descr" in low or "geolog" in low:
        keys.add("descriptions")
    return sorted(keys)


def _header_row(pg, P, lines_pt, band_m):
    """(top, bottom): the depths of the header row over the log's columns
    on its first page, None if there is none. The long lines between the
    columns run up from the log through the boxed header row: its top is
    where they start (a top two lines agree on, so one long frame line does
    not take the row up the page), its bottom the first line drawn across
    the columns below that (None if there is none: the row runs to the
    log's first depth label)."""
    runs = collections.defaultdict(list)          # line across -> [(upper, lower)] depths
    across = []                                    # (depth, a0, a1) of lines drawn across the log
    near = lambda a: min(lines_pt, key=lambda x: abs(x - a))
    for d in pg.get_drawings():
        col = d.get("color")
        if not col or max(col) > 0.35:
            continue                               # a fill, or not a dark line
        for it in d["items"]:
            if it[0] == "l":
                segs = [(it[1], it[2])]
            elif it[0] == "re":
                r = it[1]
                segs = [(r.tl, r.bl), (r.tr, r.br), (r.tl, r.tr), (r.bl, r.br)]
            else:
                continue
            for p, q in segs:
                a0, a1 = P.across(p.x, p.y), P.across(q.x, q.y)
                d0, d1 = P.depth(p.x, p.y), P.depth(q.x, q.y)
                if abs(d0 - d1) < 0.02 and abs(a0 - a1) > 1.0:
                    across.append(((d0 + d1) / 2, min(a0, a1), max(a0, a1)))
                if abs(a0 - a1) > 0.3 or abs(d0 - d1) < 0.05:
                    continue
                x = near(a0)
                if abs(x - a0) <= 1.0:
                    runs[x].append((min(d0, d1), max(d0, d1)))
    tops = []
    for x, segs in runs.items():
        segs.sort()
        cur = None
        for u, lo in segs + [(math.inf, math.inf)]:   # join the line's pieces, then take the one at the log's top
            if cur and u <= cur[1] + 0.3:
                cur[1] = max(cur[1], lo)
                continue
            if cur and P.lo - band_m < cur[0] < P.lo - 0.2 and cur[1] >= P.lo - 0.3:
                tops.append(cur[0])
            cur = [u, lo]
    tops.sort()
    top = next((t for t in tops if len(tops) == 1 or sum(abs(u - t) <= 0.5 for u in tops) >= 2), None)
    if top is None:
        return None
    width = lines_pt[-1] - lines_pt[0]
    spans = collections.defaultdict(list)          # a line across, its pieces joined
    for dep, a0, a1 in across:
        # (no further down than a header row runs: on a printout with no
        # line under its header row, the next line across is the log's end)
        if top + 0.3 < dep <= top + band_m:
            spans[round(dep * 20)].append((a0, a1))
    bottom = None
    for k in sorted(spans):
        cover, end = 0.0, -math.inf
        for a0, a1 in sorted(spans[k]):
            a0 = max(a0, end)
            if a1 > a0:
                cover += a1 - a0
                end = a1
        if cover >= 0.8 * width:
            bottom = k / 20
            break
    return top, bottom


def _header_pieces(pg, P, lo, hi):
    """the words between depths lo and hi on a page, also cut where the
    letters of a word part (two titles printed with no space between them
    read as one word): [(order, across, text, size)]. Letters a column
    clips are kept: the title is read whole even where the printout shows
    only its middle."""
    import fitz
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_MEDIABOX_CLIP
    out = []
    for bi, b in enumerate(pg.get_text("rawdict", flags=flags)["blocks"]):
        for li, ln in enumerate(b.get("lines", [])):
            for si, sp in enumerate(ln["spans"]):
                size = sp["size"]
                piece, prev, k = [], None, 0
                for ch in sp["chars"] + [None]:
                    if ch is not None:
                        r = ch["bbox"]
                        gap = 0.0 if prev is None else max(r[0] - prev[2], prev[0] - r[2], r[1] - prev[3], prev[1] - r[3])
                    if ch is None or ch["c"].isspace() or (piece and gap > 0.25 * size):
                        text = "".join(c["c"] for c in piece).strip()
                        if text:
                            xs = [(c["bbox"][0] + c["bbox"][2]) / 2 for c in piece]
                            ys = [(c["bbox"][1] + c["bbox"][3]) / 2 for c in piece]
                            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                            if lo < P.depth(cx, cy) < hi:
                                out.append(((bi, li, si, k), P.across(cx, cy), " ".join(text.split()), size))
                        piece, k = [], k + 1
                    if ch is not None and not ch["c"].isspace():
                        piece.append(ch)
                        prev = ch["bbox"]
    return out


def read_tracks(doc, pages, lines_pt, legend, band_m=15.0, min_pt=5.0, row=False):
    """the log's columns across the stitched log, between its long lines,
    each titled by the header row printed over it on the first log page:
    [{title, keys, x0, x1}]. The header row runs up from the top of the log
    as far as the lines between the columns do (else band_m, and not into
    the legend). Over each column the largest text is its title; a column
    whose header holds curve captions ("Gamma (API)") holds curves. row:
    the header row's (top, bottom) depths, if worked out already."""
    if not pages or len(lines_pt) < 2:
        return []
    P = min(pages, key=lambda q: q.page)
    pg = doc[P.page - 1]
    lo = P.lo - band_m
    for sw in legend:                                    # the header row starts below the legend
        if sw.page == P.page:
            x0, y0, x1, y1 = sw.bbox
            d = max(P.depth(x0, y0), P.depth(x1, y1))
            if d < P.lo:
                lo = max(lo, d + 1.0)
    hi = P.lo + 0.2
    if row is False:                                    # not worked out by the caller
        row = _header_row(pg, P, lines_pt, band_m)
    if row:
        lo = max(lo, row[0] - 0.05)
        hi = row[1] if row[1] else hi
    pieces = [w for w in _header_pieces(pg, P, lo, hi) if not NUMERIC.match(w[2])]
    out = []
    for x0, x1 in zip(lines_pt, lines_pt[1:]):
        if x1 - x0 < min_pt:
            continue
        mine = [w for w in pieces if x0 < w[1] < x1]
        title = ""
        keys = set()
        if mine:
            big = max(w[3] for w in mine)
            # in the PDF's own order: a title printed up the page reads in
            # that order, not top to bottom
            title = " ".join(w[2] for w in sorted(mine) if w[3] >= big - 0.25)
            lines = collections.defaultdict(list)
            for w in sorted(mine):
                lines[w[0][:2]].append(w[2])
            for words in lines.values():
                text = " ".join(words)
                m = L._UNIT.match(text)
                if m and m.group(2) and V.curve(text)["key"] not in (None, "md", "tvd"):
                    keys.add("curves")          # a curve's caption in the column's header
        keys |= set(track_keys(title))
        out.append({"title": title, "keys": sorted(keys), "x0": round(x0, 1), "x1": round(x1, 1)})
    return out


NUMERIC = re.compile(r"^[-+]?\d+(\.\d+)?$")


# ---------------------------------------------------------------- reading

PARTS = ("header", "text", "rocks", "symbols", "intervals", "curves", "tracks", "slide", "porosity")
ONE_PAGE_PAD_M = 50.0      # a one-page printout's strip reaches this far past its depth labels


def read(pdf, parts=None, library=None):
    """pdf: a path or bytes. -> the reading, in the answer key's fields,
    plus "legend" (what the legend says) and "notes". library: a legend
    library (validation-tools/pdf_legend_library.py), its file or its
    contents, to name pictures this printout's legend leaves out."""
    import fitz
    import wellsight_print as wp
    doc = wp.open_upright(pdf)          # a page stored turned, as it is drawn
    parts = set(parts or PARTS)
    dr = _depth_range(doc)
    if not dr:
        return {"reader": READER, "error": "no depth labels found"}
    src = pdf if isinstance(pdf, (bytes, bytearray)) else doc.tobytes()
    # stitched a page wider each way, so the first and last pages of the log
    # (too few labels of their own) are mapped; then cut to the labels'
    # range, counting the labels on those pages too
    page_m = max(doc[0].rect.width, doc[0].rect.height) * dr[2]
    if len(doc) == 1:
        # one page holds the whole log (a printout stitched into one page):
        # no page before or after it to map, and a page's length each way
        # would make the strip about three logs long, the log's own lines too
        # short a share of it to be found as its tracks' edges
        page_m = min(page_m, ONE_PAGE_PAD_M)
    _strip, info = wp.stitch(src, dr[0] - page_m, dr[1] + page_m)
    every = [Page(pl) for pl in info["placed"]]
    rng = _labelled_range(doc, every, dr[:2])
    pages = []
    for P in every:
        P.lo, P.hi = max(P.lo, rng[0]), min(P.hi, rng[1])
        if P.hi - P.lo > 0.005:
            pages.append(P)
    if not pages:
        return {"reader": READER, "error": "no log pages within the depth labels"}
    top, bottom = rng
    if len(info.get("lines_pt") or []) < 2:
        # the tracks' borders measured against the log's labelled length,
        # not the strip's or its pages' (a header page placed with the log,
        # borders drawn down only part of a long page)
        strip_pg = fitz.open(stream=_strip, filetype="pdf")[0]
        info["lines_pt"] = wp.track_lines(strip_pg, (rng[1] - rng[0]) * info["pt_per_m"])
    # the log starts below the header row over its columns (the labels'
    # range is widened a label's step, which can reach up into the row)
    P0 = min(pages, key=lambda q: q.page)
    row = _header_row(doc[P0.page - 1], P0, info.get("lines_pt") or [], 15.0) \
        if len(info.get("lines_pt") or []) >= 2 else None
    if row and row[1] and P0.lo < row[1] < P0.hi:
        P0.lo = row[1]
        top = round(math.ceil(row[1] / STEP - 1e-6) * STEP, 3)     # readings on round depths
    out = {"reader": READER, "depth": {"unit": "m", "top": round(top, 3), "bottom": round(bottom, 3)},
           "printout": {"pages": info["pages"], "pt_per_m": info["pt_per_m"],
                        "depth_on_page": info["depth_axis_on_page"],
                        "log_pages": [P.page for P in pages]}, "notes": []}
    first_log = min(P.page for P in pages) - 1
    if "header" in parts:
        P = min(pages, key=lambda q: q.page)
        lim = row[0] if row else P.lo - 0.5                # above the header row over the columns
        above = (doc[P.page - 1], lambda w, P=P: P.depth((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) < lim)
        out["header"] = read_header([doc[i] for i in range(first_log)] + [above])
    if "text" in parts:
        out["text"] = read_text(doc, pages)
    if "descriptions" in parts:
        out["descriptions"] = read_descriptions(doc, pages, top, bottom)
    sw = legend_of(doc, pages) if parts & {"rocks", "symbols", "intervals", "tracks", "slide", "porosity"} else []
    tracks = read_tracks(doc, pages, info.get("lines_pt") or [], sw, row=row) \
        if parts & {"tracks", "slide", "rocks", "porosity"} else []
    if "tracks" in parts:
        out["tracks"] = tracks
    if "porosity" in parts:
        # the Porosity column's cells: the converter's POR curve
        por = read_porosity(doc, pages, tracks, row, out["depth"]["top"], out["depth"]["bottom"])
        if por and por.get("note"):
            out["notes"].append(por["note"])
        elif por:
            out["porosity"] = por
    if parts & {"rocks", "symbols", "intervals", "slide"}:
        if isinstance(library, str):
            import json
            with open(library, encoding="utf-8") as f:
                library = json.load(f)
        lib = L.Library(sw, doc, shelf=library)
        out["legend"] = [s.as_dict() for s in lib.swatches]
        seen = []
        tiles, symbols, unknown = read_pictures(doc, pages, lib, seen)
        if "rocks" in parts:
            # a horizontal log: the bed under the hole's path; otherwise (and
            # where the path finds no picture) the rock drawn widest
            sec = section_track(tracks)
            path = read_path(doc, pages, sec, top, bottom) if sec else None
            # Two ways WellSight draws the rock along a lateral, told apart by
            # how it draws the path. With the path as its thickest line, the
            # band along the hole shows the one bed the hole is in, so the
            # rock is the one showing under the path. With stations printed
            # along a thin path, the band shows the sample's rocks side by
            # side by their share, so the rock is the one filling most of the
            # band. (Checked on 11 laterals against their own files' rock.)
            if path and path["how"] == "line":
                rocks = rocks_from_path(tiles, path, sec, shown=Shown(doc, pages))
            elif path:
                rocks = rocks_from_path(tiles, path, sec, band_pt=BAND_PT)
            else:
                rocks = []
            if rocks:
                out["rocks"] = rocks
                out["rocks_from"] = ("the rock filling most of the band along the hole's path (path from %d printed "
                                     "stations on the section's TVD scale)" % path["stations"]) if path["how"] == "stations" \
                    else "the bed showing under the hole's path in the cross-section (the path drawn as its thickest line)"
                out["path"] = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in path.items() if k != "at"}
            else:
                out["rocks"] = rocks_from_tiles(tiles)
                out["rocks_from"] = "the rock drawn widest at each depth"
                if sec:
                    out["notes"].append("The cross-section's path could not be found, so its rock is the one "
                                        "drawn widest at each depth, which can be a bed beside the hole.")
        if "intervals" in parts:
            out["intervals"] = intervals_from_tiles(tiles)
        if "symbols" in parts:
            out["symbols"] = symbols
        if "slide" in parts:
            # the slide / rotate column: the SLIDE curve's record, as the
            # converter keeps it for a log file
            out["slide"] = read_slide(doc, pages, tracks, seen, out["depth"]["top"], out["depth"]["bottom"])
        if not sw:
            out["notes"].append("no legend found" + (": the pictures on the log cannot be named"
                                                     if not lib.shelf else ""))
        if lib.from_shelf:
            out["notes"].append("%d pictures named from other printouts' legends" % lib.from_shelf)
        if unknown:
            out["notes"].append("%d pictures on the log are not in the legend" % unknown)
    if "curves" in parts:
        dropped = []
        out["curves"] = read_curves(doc, pages, info.get("lines_pt") or [], top, bottom, dropped=dropped)
        mine = {c.get("kind") for c in out["curves"]} - {None}
        import geosteer_pdf as GS
        gs = GS.read_curves(doc, top, bottom) if not mine or GS.has_rows(doc, top, bottom) else []
        theirs = {c.get("kind") for c in gs} - {None}
        # a geosteering printout's captions: "150 Gamma (API)" at one edge of
        # the curves' band, its other end across it; or a black caption with
        # its scale a row of numbers in the curve's colour. Read as a
        # WellSight log's, a printout captioned with rows takes another
        # curve's numbers for its scale (a gamma on 0 - 15, a drill rate's),
        # so its rows go first. A WellSight log's own captions stay first:
        # its gas past the scale is read exactly off the line it draws there
        rows = any(c.get("captions") == "rows" for c in gs)
        if gs and (not mine or (rows and len(theirs) >= len(mine))):
            out["curves"] = gs
            dropped = []
            out["notes"].append("curves read as a geosteering printout's: each scale from its caption "
                                + ("and the row of numbers beside it" if rows else "and the number across the band from it"))
        if not out["curves"]:
            out["notes"].append("no curve captions found")
        for name, why in dropped:
            out["notes"].append("%s is captioned but not read: %s" % (name, why))
    return out
