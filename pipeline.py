"""Shared extraction dispatch for every supported frac-report template.

One entry point, `extract_document(doc, ...)`, runs the whole template
registry over a PDF and returns raw results (numpy time-series + engineering
tables). Both consumers build on this:

  - the desktop app (frac2csv_gui.py) writes CSVs/reports from the raw arrays
  - Carmine's Lab (lab/api/extract.py) serializes the same results to JSON

Vector templates run everywhere. Raster templates (Step-1, Hal-1) need the
tesseract OCR engine, so they only run when it is present and enabled — which
is the desktop app, not the serverless Lab.

Result shapes (list of dicts):
  {"type": "series", "meta": {...}, "samples": np, "data": {name: vals},
   "units": {name: unit}, "labels": {name: label}, "source": str, "page": int}
  {"type": "table", "title": str, "well": str, "uwi": str, "formation": str,
   "columns": [...], "rows": [[...]], "source": str}
"""
import os
import re
from datetime import datetime, timedelta

import fitz

import canyon
import frac_core as fc
import halliburton_ifs as ifs
import leucrotta as lc
import baker_jobmaster
import bj1
import bj_zing
import bj_fracturing
import bj_summary
import calfrac_summary
import calfrac_progress as cprog
import calfrac_scan as cscan
import gaps
import liberty_summary
import ocr_labels
import lib1
import peloton_frac as pel
import sanjel
import step_vec
import aliases
import pipeline_export as pe
import sk_fracr as sk
import daily_ops
import interval_sheet
import slb
import slb_tables
import trican2
import trican_b

try:
    import auto_raster as ar
    import step1
    import hal1
    import trican_charts as tcharts
    _RASTER_OK = True
except Exception:                       # pragma: no cover - optional deps
    _RASTER_OK = False

try:
    # read for the date a Canyon chart cannot print (see _canyon_dates), and
    # for its own tables
    import canyon_tables
except Exception:                       # pragma: no cover - not yet deployed
    canyon_tables = None

# Table parsers, each built and verified against the corpus before being
# wired in here. Optional so a deployment missing one still runs.
try:
    import step_summary
except Exception:                       # pragma: no cover
    step_summary = None
try:
    import hal1_tables
except Exception:                       # pragma: no cover
    hal1_tables = None
try:
    import ifs_tables
except Exception:                       # pragma: no cover
    ifs_tables = None
try:
    import sanjel_tables
except Exception:                       # pragma: no cover
    sanjel_tables = None
try:
    import calfrac_legacy
except Exception:                       # pragma: no cover
    calfrac_legacy = None
try:
    import ogc_datacapture
except Exception:                       # pragma: no cover
    ogc_datacapture = None


# The build stamp every IFS page carries, matched WITHOUT case. Builds to
# v4.6.3 print "(IFS v4.6.3)" and v6 prints "(IFS V6.0.0)"; a literal
# lowercase test read the entire v6 family as some other document. Nothing
# else about v6 needed changing — same gate, same reader, same numbers.
_IFS_MARK = re.compile(r"\(IFS\s*v", re.I)


def _md(meta):
    """PageMeta -> plain dict the consumers share."""
    return {"title": meta.title, "uwi": meta.uwi, "stage": meta.stage,
            "date": meta.date, "start_time": meta.start_time,
            "duration_min": meta.duration_min,
            # Did this chart CLOCK ITSELF? 00:00:00 means "no time read"
            # everywhere in this pipeline (see _abs_start) except on a chart
            # that plots a real clock, where midnight is a time like any
            # other. The Lab needs the same distinction to tell a stage that
            # started at midnight from fifteen that never got a time at all —
            # without it, 00009's 15 clockless charts stacked on one instant
            # and 13 of them were flagged as starting before their
            # predecessor finished (#768, "lots of time errors that appear to
            # be false flags").
            "clock_chart": bool(getattr(meta, "clock_chart", False)),
            # the chart's printed time-axis label set, where the template
            # reports one (BJ) — see _split_bj_windows
            "axis_window": getattr(meta, "axis_window", ""),
            # a UWI the page prints that we deliberately do NOT trust as the
            # filing's own (Sanjel's banner names another well) — carried for
            # reference, the way sanjel_tables carries it on the table side
            "banner_uwi": getattr(meta, "banner_uwi", ""),
            # channels whose values a correction changed, named rather than
            # described, so the file-level notice can be built without
            # parsing the human sentence in `warnings`
            "warnings": list(getattr(meta, "warnings", []))}


def _variant_of(line):
    return (" BH" if re.search(r"\bbottom\s*hole\b", line, re.I)
            else " Surface" if re.search(r"\bsurface\b", line, re.I)
            else "")


def _mview_variant(page):
    """-> " Surface" / " BH" / "" from an MView page's own title line.

    Read through ocr_labels, so a Type3 filing gets the tag too. Without it
    the Surface and Bottom Hole pages of a zone share one key and merge, and
    both carry Treating Pressure — which is the collision this tag exists to
    prevent (#341).

    The title is not always the FIRST line, and reading only the first line
    was the same fault calfrac_progress.is_chart_page had: a portrait MView
    sheet rotates the plot and OCR reads the y-axis tick ladder before the
    caption, so page 73 of 00340 leads with "1400". Both sheets of every zone
    in the eight rotated filings came back untagged, which put them under one
    bare stage key with no way to tell them apart — precisely the collision
    above, in the files that had just been recovered.

    A later line has to look like a TITLE — see cprog.is_title_line — for the
    same reason is_chart_page requires it: the bare word "Chemicals" is also a
    column heading on the Treatment Summary grid.
    """
    try:
        lines = [l.strip() for l in ocr_labels.page_text(page).splitlines()
                 if l.strip()]
    except Exception:
        return ""
    tag = _variant_of(lines[0] if lines else "")
    if tag:
        return tag
    for line in lines[1:]:
        if cprog.is_title_line(line):
            tag = _variant_of(line)
            if tag:
                return tag
    return ""


# Placed on the corpus, not on one file. Over all 10,068 IFS pages in the 56
# __HAL filings, the largest image on a page that CHARTS FINE is 102,750px and
# the largest on a table of contents is 27,000, while the smallest image on a
# page whose chart is a bitmap is 245,403 — a 2.4x gap with nothing in it. The
# midpoint is the honest place to stand: ~1.55x clear of both sides, where the
# 200k this started at sat only 1.23x below the smallest real chart. The two
# values classify the measured corpus IDENTICALLY, because the gap is empty;
# the midpoint is for the files nobody has looked at yet.
_BIG_IMAGE_PX = 160_000


def _has_big_image(page):
    """Does this page carry an image big enough to BE the chart?"""
    try:
        return any(im[2] * im[3] > _BIG_IMAGE_PX
                   for im in page.get_images(full=True))
    except Exception:
        return False


_DAILY = re.compile(r"\bdaily\b|\bday\s*#|\breport\s*date\b|"
                    r"\bcompletions?\s+report\b|\bmorning\s+report\b", re.I)


def _is_daily(title):
    return bool(_DAILY.search(title or ""))


def _scanned_kind(doc, npages):
    """The title printed across the top of a scanned page, by OCR -> '' when
    nothing readable is there.

    A file whose every page is an image tells us nothing through the text
    layer, and the reader's only honest answer used to be two guesses at
    once. Tesseract ships inside the build, so read the banner and say.

    A few pages, not one: a filing can open on a cover sheet or a blank.
    """
    if not ocr_labels.available():
        return ""
    seen = []
    for i in _spread(npages, 4):
        try:
            txt = ocr_labels.page_text(doc[i]) or ""
        except Exception:
            continue
        # the banner is the first line with real words in it
        for line in txt.splitlines():
            line = " ".join(line.split())
            if len(line) >= 12 and sum(c.isalpha() for c in line) >= 8:
                seen.append(line[:90])
                break
    if not seen:
        return ""
    # A filing opens on a cover sheet, so the first page's banner names the
    # binder and an inside page names what the pages actually ARE: 00426's
    # cover says "COMPLETION / WORKOVER" and its body says "Daily Initial
    # Completions Report". The body is the useful answer.
    for line in seen:
        if _is_daily(line):
            return line
    return seen[-1] if len(seen) > 1 else seen[0]


def _spread(n, k):
    """k page indexes spread through a document, first one included."""
    if n <= k:
        return list(range(n))
    return [round(i * (n - 1) / (k - 1)) for i in range(k)]


def _say_no_tables(doc, results, notes, npages):
    """Say out loud when a filing carries charts but no data tables.

    An empty Tables tab says nothing about why it is empty, so it reads as a
    failure: Carmine flagged 01004 as "no tables extracted" (#691) on a
    252-page Liberty filing whose only page of text is the BC OGC cover form.
    Every other page is a chart. There were no tables to miss, and nothing on
    screen said so.

    Counted rather than asserted — a page with a screenful of words that we
    did not parse is a different problem from a filing that has none, and
    this must not claim the first is the second.

    A third case, which counting only the text pages used to hide: a filing
    that binds a readable report in front of a SCANNED one. 00218 (#698) and
    00453 (#705) each open with ~145 pages of Peloton daily paperwork and then
    run 200-odd pages of a Halliburton stimulation report that is pictures all
    the way down. 00218 p197 is its "9.1 Stage Summary" — six pump stages with
    start time, treating pressure, rates, volumes and proppant mass — and
    get_text("words") on it returns nothing at all; 00453 p200 is a 22-row
    ACTUAL DESIGN grid, the same story. The tables ARE there and they are
    unreachable, so pointing the reader at the 137 and 140 pages that DO carry
    text points him at the half of the file the tables were never on.

    And where the text pages are few, they are named rather than counted:
    00915 (#706) has two, and one of them is the table.
    """
    if any(r.get("type") == "table" for r in results):
        return
    if not any(r.get("type") == "series" for r in results):
        return                      # _why_nothing already covers that case
    # A page that produced a chart is accounted for even with no text on it —
    # that is what a Liberty filing looks like, and #691's note exists to say
    # so. Only the pictures nothing was read from are worth counting here.
    charted = {r.get("page") for r in results if r.get("type") == "series"}
    texty, mute = [], 0
    for i in range(npages):
        try:
            page = doc[i]
            n = len(page.get_text("words"))
            if n >= 120:
                texty.append(i + 1)
            elif not n and (i + 1) not in charted and page.get_images():
                mute += 1
        except Exception:
            continue
    # "no chart was exported from them", not "produced no chart": on 00915
    # 24 chemical-only charts WERE read off pages like these and then set
    # aside as duplicates of a stage already charted. Saying the reader found
    # nothing there would be false; saying nothing came out is what happened.
    scanned = (f" A further {mute} of the {npages} carry no text, and no "
               f"chart was exported from them either — whatever is printed "
               f"there is a picture, and a table among them cannot be read "
               f"without OCR." if mute else "")
    # Name them when there are few enough to name. 00915 (#706) had exactly
    # two: p1 is the BC OGC cover form and p103 IS the table — a 23-stage
    # "Frac Fluid and Additive Treatment Report" spreadsheet, every stage's
    # volumes, pressures and proppant on its own row. "2 of 151 pages" sends
    # the reader hunting; "pages 1, 103" puts him on it.
    #
    # HAD: ogc_datacapture reads that page now, so 00915 returns at the top of
    # this function and is no longer an example of anything here. It is left
    # standing as the case that earned the naming, and the count corrected —
    # the sheet has 23 stages in spreadsheet rows 7..29, and the 22 written
    # here was the miscount that sent #706 looking for an off-by-one in the
    # parser rather than in this comment.
    where = (f" (page{'s' if len(texty) > 1 else ''} "
             f"{', '.join(str(p) for p in texty)})"
             if 1 <= len(texty) <= 6 else "")
    if texty:
        notes.append(
            f"No data tables read from this filing. {len(texty)} of {npages} "
            f"pages carry a screenful of text{where} — if a treatment or "
            f"stage summary table is on one of them, it is a table this "
            f"provider's reader does not parse yet." + scanned)
    elif mute:
        # Not "they are charts": that is exactly what these pages are not
        # known to be, and the reassurance below would be a guess.
        notes.append(
            f"No data tables in this filing: of {npages} pages, none carries "
            f"enough text to be one." + scanned)
    else:
        notes.append(
            f"No data tables in this filing: of {npages} pages, none carries "
            f"enough text to be one — they are charts. Nothing is missing "
            f"from the export; there was no table to read.")


def _why_nothing(doc, npages, raster):
    """Say WHY a file produced nothing, not just that it did.

    "No extractable charts or tables found" is true of a scanned daily report
    and true of a broken parser, and the client cannot tell them apart — which
    is most of what the "No extractable data" backlog is made of.

    The question is asked of the pages that DRAW CURVES, not of the document.
    A 359-page filing can carry its vendor name on 54 cover sheets and not one
    readable character on any of its 167 chart pages, and it is the chart pages
    that decide whether anything can be read. Sampled: this only runs when the
    document is already a dead end, but it should not cost minutes to say so.
    """
    def readable(page):
        t = page.get_text("text") or ""
        good = sum(1 for ch in t if ch.isprintable() and not ch.isspace())
        bad = sum(1 for ch in t if ord(ch) < 32 and ch not in "\n\r\t")
        # Type3 fonts with no ToUnicode hand back raw glyph codes: the page
        # LOOKS fine and extracts as control characters (00035, 00051 —
        # 200 of 344 characters). That is not a text layer anyone can use.
        return good > 20 and good > bad

    step = max(1, npages // 60)
    curve_pages = curve_readable = any_readable = looked = 0
    for i in range(0, npages, step):
        looked += 1
        try:
            page = doc[i]
        except Exception:
            continue
        ok = readable(page)
        any_readable += bool(ok)
        sat = 0
        try:
            for d in page.get_drawings():
                for key in ("color", "fill"):
                    c = d.get(key)
                    if c and max(c[:3]) - min(c[:3]) > 0.35:
                        sat += len(d["items"]) or 1
                if sat > 500:
                    break
        except Exception:
            pass
        if sat > 500:
            curve_pages += 1
            curve_readable += bool(ok)

    base = f"No extractable charts or tables found in {npages} pages"
    if not looked:
        return base + "."
    if not curve_pages and not any_readable:
        # Every page is a picture, so ASK one what it says instead of offering
        # the user two guesses. 00426/00428/00429 (#678) are 124-page runs of
        # Petrosight "Daily Initial Completions Report" sheets — daily ops
        # paperwork with no treatment chart anywhere in them. Told "it may be
        # a daily report", there is nothing for Carmine to do but flag it
        # again; told what it IS, he can stop.
        kind = _scanned_kind(doc, npages)
        if kind and _is_daily(kind):
            return (base + f" — every page is a picture, and read by OCR its "
                    f"pages are headed \"{kind}\". This is a daily operations "
                    f"report, not a treatment chart, so there is nothing here "
                    f"to extract. If this well should have charts, they are in "
                    f"another file.")
        if kind:
            return (base + f" — every page is a picture. Read by OCR its pages "
                    f"are headed \"{kind}\", and none of them draws a plotted "
                    f"curve. If this well should have charts, they are in "
                    f"another file.")
        return (base + " — this file draws no curves and carries no text layer "
                "at all: every page is a picture, so reading anything from it "
                "needs OCR. Its first page could not be read even that way.")
    if not curve_pages:
        return (base + " — no page in it draws a plotted curve, so there are "
                "no treatment charts here to miss. If this well should have "
                "charts, they are in another file.")
    if not curve_readable:
        where = ("none of them carry a text layer"
                 if not any_readable else
                 "none of them carry READABLE text — the rest of the file does, "
                 "so this is the charts' own font, not a scan")
        return (base + f" — {curve_pages} of the pages sampled draw plotted "
                f"curves and {where}. Nothing names the axes or the stages, so "
                f"reading them needs OCR of the labels.")
    if not raster:
        return base + " (raster/scanned templates need the tesseract OCR engine)."
    return base + "."


# Chars on a chart page below which it is drawing its labels rather than
# writing them. Carmine's number, and the measurement backs it: on 00121, a
# known vector-no-text filing, every one of 21 sampled chart pages carries
# EXACTLY ZERO readable characters, while a normal vector filing carries 323
# to 1077 on the same kind of page (00011 median 323, 00494 median 376). The
# gap is absolute, so 100 is not a tuned threshold — it is the middle of a
# chasm.
VECTOR_TEXT_MAX = 100


def vector_no_text(doc, sample=60):
    """Is this a filing whose CHARTS draw their labels as outlines?

    -> {"verdict": bool, "chart_pages": int, "with_text": int, "median": int}

    The question has to be asked of the pages that draw curves, not of the
    document, and that is the whole trick. 00121 carries 288,439 characters
    across 577 pages and 129 of those pages have text on them — by any
    document-wide count it is a text PDF. But the text is all cover sheets and
    tables, and not one character of it is on a chart: the labels there are
    converted to outlines, so no text-based detector can ever fire on them.

    Cheap by construction — sampled, and the drawing scan stops as soon as a
    page is known to be curvey — so it can be asked of a file before anything
    expensive is attempted on it.
    """
    npages = len(doc)
    if not npages:
        return {"verdict": False, "chart_pages": 0, "with_text": 0, "median": 0}
    step = max(1, npages // max(1, sample))
    counts = []
    for i in range(0, npages, step):
        try:
            page = doc[i]
        except Exception:
            continue
        sat = 0
        try:
            for d in page.get_drawings():
                for key in ("color", "fill"):
                    c = d.get(key)
                    if c and max(c[:3]) - min(c[:3]) > 0.35:
                        sat += len(d["items"]) or 1
                if sat > 500:
                    break
        except Exception:
            pass
        if sat <= 500:
            continue
        t = page.get_text("text") or ""
        counts.append(sum(1 for ch in t if ch.isprintable() and not ch.isspace()))
    if not counts:
        return {"verdict": False, "chart_pages": 0, "with_text": 0, "median": 0}
    counts.sort()
    med = counts[len(counts) // 2]
    return {"verdict": med < VECTOR_TEXT_MAX,
            "chart_pages": len(counts),
            "with_text": sum(1 for c in counts if c >= VECTOR_TEXT_MAX),
            "median": int(med)}


def _series(meta, samples, data, source, page=None, units=None, labels=None,
            geom=None, scales=None, frames=None, deduced=None):
    # `scales` is each curve's PRINTED tick range — what the y-axis reads.
    # `frames` is that same axis read at the plot-frame edges (geom v0/v1),
    # which is where ghost mode stretches the page to. They differ by the
    # per-curve tick-fit error, so drawing against `scales` while the backdrop
    # is placed by the frame leaves the curve sitting a percent or two off the
    # ink. Ship both: labels come from `scales`, positions from `frames`.
    #
    # `deduced` is {label: per-sample bool}, on the same grid as `data`: true
    # where the reader recovered the sample from under a curve painted over
    # it rather than from the channel's own ink. A chart that draws those
    # stretches like any other is claiming to have read something the page
    # never showed, which is the whole of the client's "conc having issues".
    return {"type": "series", "meta": meta, "samples": samples, "data": data,
            "units": units or {}, "labels": labels or {}, "source": source,
            "page": page, "geom": geom, "scales": scales or {},
            "frames": frames or {}, "deduced": deduced or {}}


def _split_progress(page, meta, samples, data, ztimes, sample_sec, notes, pno,
                    _last_progress, zclocks=None, all_times=None,
                    sheet_dates=None, lend=None):
    """One CalFrac "Progress" page -> one (meta, samples, data, geom) per zone.

    The page plots several zones end to end and names none of them, so without
    this the whole plot lands in build_well's "?" block as a single fused
    stage. Cuts come from the pumping data; the zone numbers come from the
    page's "Zones N-M" caption and the clock times from the Multiple-Zone
    summary table that precedes it.
    """
    def whole(zr=None):
        md = _md(meta)
        if zr:
            # Name it for the zones it holds. Left as None it would inherit the
            # previous page's stage from the fill-down below and quietly append
            # a whole job's data to one real stage's block.
            md["stage"] = f"{zr[0]}-{zr[1]}"
            md["multi_zone"] = True
        return [(md, samples, data, getattr(meta, "geom", None))]

    zr = cprog.zone_range(page)
    borrowed = None
    if lend is not None:
        # cuts handed BACK by the twin behind this page (see the caller)
        zr = zr or lend["range"]
        borrowed = lend
    elif not zr:
        # The Bottom Hole page plots the same window as the Surface page it
        # sits directly behind, but prints no caption. Borrow that page's
        # zones — only from the page immediately before, and only when the
        # spans match. 00004 repeats 200-minute Progress pages throughout the
        # document, and a looser rule handed a caption to charts 20 pages away.
        prev = _last_progress[0]
        if prev and prev["page"] == pno - 1 and \
                abs(len(samples) - prev["n"]) <= max(4, 0.02 * prev["n"]):
            zr = prev["range"]
            borrowed = prev
        else:
            return whole()
    else:
        _last_progress[0] = {"range": zr, "n": len(samples), "page": pno,
                             "cuts": None, "zones": None, "anchor": None}
    lo, hi = zr
    nz = hi - lo + 1
    span_min = len(samples) * sample_sec / 60.0
    zones = list(range(lo, hi + 1))
    if all_times:
        # the sheet run's times, read for THIS page's zones first (see
        # cprog.times_for_range)
        ztimes = cprog.times_for_range(all_times, pno, lo, hi)
    # Reuse the twin's cuts only if it HAS cuts. Requiring them — leaving this
    # page whole when the captioned one could not be split — cost 00070 19 of
    # its 24 stages: its captioned page finds no gaps and is left whole, while
    # this page splits cleanly on its own data. Falling through preserves that.
    if borrowed is not None and borrowed["cuts"] and len(samples):
        # Splitting this page independently cut it in slightly different places
        # than its Surface twin — measured across 17 two-page stages, mean
        # 27.1 s of skew and 40 s at worst. build_well then takes t0 from the
        # first page and unions the channels, so a stage's BH Prop Conc was
        # written against the Surface page's clock, half a minute out. The two
        # pages draw the same window, so reusing the twin's cuts as fractions
        # of its own length removes the skew by construction.
        n = len(samples)
        bounds = [(int(round(a * n)), int(round(b * n)))
                  for a, b in borrowed["cuts"]]
        zones = borrowed["zones"]
        anchor = borrowed["anchor"]
    else:
        # First choice is the pumping data: where the pumps stopped is not a
        # matter of opinion. Only when the zones ran continuously, leaving no
        # break to find, fall back to the times the summary table prints.
        bounds = cprog.split_page(samples, data, nz, sample_sec)
        by_table = False
        chosen_t0 = None
        if bounds is None:
            # The data may still show every boundary and a few dips besides —
            # concentration falls to zero during pad and flush, not only
            # between zones — and split_page only believes an exact count.
            # Let the printed start times say which of the candidates are
            # zone boundaries before giving up on the page.
            picked = cprog.split_page_by_table(samples, data, zones, ztimes,
                                               sample_sec)
            if picked is not None:
                bounds, chosen_t0 = picked
                notes.append(f"p{pno + 1}: zones {lo}-{hi} — the pumping data "
                             f"shows more breaks than there are zones, so the "
                             f"summary table's start times chose which "
                             f"{nz - 1} of them are zone boundaries")
        if bounds is None:
            # A caption names a RANGE, and a range can include numbers that
            # were never pumped. 00258's "Zones 3 - 32" covers 30 numbers,
            # but its summary sheets list zones 3, 4, 5 and 11-32 and no 6-10
            # at all — 25 zones, and the chart shows 25 treatments, so no cut
            # count made for 30 could ever match. Try the zones the sheets
            # actually list, and only with the printed times choosing the
            # cuts.
            listed = [z for z in zones if z in ztimes]
            if 2 <= len(listed) < len(zones):
                picked = cprog.split_page_by_table(samples, data, listed,
                                                   ztimes, sample_sec)
                if picked is not None:
                    bounds, chosen_t0 = picked
                    gone = [z for z in zones if z not in listed]
                    zones = listed
                    notes.append(f"p{pno + 1}: zones {lo}-{hi} — no summary "
                                 f"sheet lists zone(s) "
                                 f"{', '.join(map(str, gone[:8]))}"
                                 f"{', …' if len(gone) > 8 else ''}; split "
                                 f"into the {len(listed)} it does list, with "
                                 f"their printed start times choosing the "
                                 f"cuts")
        if bounds is None:
            # Back to the data, which the sheet could not resolve or does not
            # exist for: a concentration pause is a boundary when the pumps
            # also came down inside it (see cprog.split_page_at_pumps).
            bounds = cprog.split_page_at_pumps(samples, data, nz, sample_sec)
            if bounds is not None:
                notes.append(f"p{pno + 1}: zones {lo}-{hi} — split on the "
                             f"concentration pauses that hold a pumping break, "
                             f"one per zone change")
        if bounds is None:
            fallback = cprog.table_split(ztimes, lo, hi, len(samples),
                                         sample_sec, span_min)
            if fallback is None:
                notes.append(f"p{pno + 1}: captioned 'Zones {lo}-{hi}' but "
                             f"neither the pumping data nor the summary times "
                             f"separate {nz} treatments, so the page is left "
                             f"whole rather than split onto the wrong zones")
                return whole(zr)
            bounds, zones = fallback
            by_table = True
            if len(zones) != nz:
                notes.append(f"p{pno + 1}: captioned 'Zones {lo}-{hi}' but the "
                             f"summary table times only cover zones "
                             f"{zones[0]}-{zones[-1]}; split on those")

        # Fit ONE clock origin for the page and read every zone off the chart's
        # axis from there. Stamping each zone with its own table entry and the
        # rest from the axis mixed two clocks in one well — stage 11 at 18:06
        # and stage 12 at 03:36. When the table drove the split the origin is
        # exact by construction: the first zone's printed start.
        offsets = [a * sample_sec / 60.0 for a, _b in bounds]
        if chosen_t0 is not None:
            # the cuts were matched to the printed times against this origin
            anchor = (chosen_t0, len(zones))
        elif by_table:
            anchor = (cprog.zone_start_minutes(ztimes, zones[0]), len(zones))
        else:
            anchor = cprog.anchor_t0(zones, offsets, ztimes)
            if anchor is None:
                # Nothing corroborated, but the chart still begins when its
                # first zone began. On a two-zone page there is no third time
                # to break the tie, and a page whose zones disagree by an hour
                # is still better placed on the clock than left at 00:00.
                first = cprog.zone_start_minutes(ztimes, zones[0])
                if first is not None:
                    anchor = (first, 1)
                    notes.append(f"p{pno + 1}: zones {lo}-{hi} — the printed "
                                 f"start times disagree with the chart's "
                                 f"spacing, so it is placed on the clock by "
                                 f"zone {zones[0]}'s start alone")
                elif ztimes:
                    notes.append(f"p{pno + 1}: zones {lo}-{hi} — no usable "
                                 f"start time in the summary table, so the "
                                 f"zones are split but timed from the chart's "
                                 f"own axis")
        # Only a CAPTIONED page's cuts are worth lending: this record belongs to
        # the page whose caption named the zones, and its uncaptioned twin
        # follows it.
        if borrowed is None and _last_progress[0] is not None and len(samples):
            _last_progress[0].update(
                {"cuts": [(a / len(samples), b / len(samples))
                          for a, b in bounds],
                 "zones": zones, "anchor": anchor})
        elif borrowed is not None and len(samples):
            # This page split where the captioned page in front of it could
            # not: offer the cuts back. The two plot one window, so they are
            # as good for that page as that page's would have been for this.
            borrowed["lent"] = {"range": (lo, hi), "zones": zones,
                                "anchor": anchor,
                                "cuts": [(a / len(samples), b / len(samples))
                                         for a, b in bounds]}

    geom = getattr(meta, "geom", None)
    # The sheet's own "Job Date:" first, because the chart's only date is the
    # MView footer and that is when the chart was EXPORTED, not when the zones
    # ran — see cprog.sheet_job_date.
    sheet_date = cprog.job_date_for(all_times or {}, sheet_dates or {},
                                    pno, lo)
    exported = cprog.job_date(page)
    if sheet_date and exported and str(sheet_date) > exported:
        # A sheet dated after MView exported this chart times a later job:
        # 00277's Dec 9 2016 "Zones 1-5" sits in one run with the Jan 2017
        # sheets, and its own sheet prints no Job Date, so the run's Jan 5
        # was the date it took.
        sheet_date = None
    page_date = (sheet_date or getattr(meta, "date", "")
                 or exported or "")
    # The last zone ends where the page's DATA does, not where its axis does.
    # Every cut but the last is a pumping break; the last is the page's own
    # length, and MView rounds its time axis up past the data — 00194's
    # "Zones 3-19" plots to 1363 min on a 1400-min axis, 00188's "Zones 7-28"
    # leaves its last zone 60% empty. Exported to the axis, that empty tail
    # made the zone run long, read as a 26-49% filled chart, and overlapped
    # the next page's first zone by the length of the blank.
    bounds = cprog.trim_last_zone(bounds, data)
    out = []
    for j, (a, b) in enumerate(bounds):
        zone = zones[j] if j < len(zones) else zones[-1] + (j - len(zones) + 1)
        label = str(zone)
        md = _md(meta)
        md["stage"] = label
        # The footer date job_date() reads is the date MView EXPORTED the
        # chart, not the day the zone ran: 00082's footer says 10/11/2018 for
        # 28 zones the Treatment Summary grid dates 10/10, and 00087's zones
        # 1-3 ran on the 4th and were stamped the 5th. Where the grid prints a
        # Job Date for this zone, it is the authority.
        zentry = (calfrac_summary.zone_clock_for(zclocks, label)
                  if zclocks else None)
        zone_date = str((zentry or {}).get("date") or page_date)
        md["date"] = zone_date
        if not (zentry or {}).get("date") and sheet_date:
            # which END of the job this date names, for _calfrac_days: the
            # summary sheet prints the day the job STARTED, the MView footer
            # the day the chart was exported, which is the day it ended
            md["day_is"] = "start"
            if getattr(sheet_date, "ranged", False):
                # a printed span's first day: nothing ran before it
                md["day_floor"] = str(sheet_date)
        # how many zones the page this came from was covering — a zone read off
        # a 12-zone overview is coarser than the same zone on its own chart
        md["zone_span"] = nz
        md["duration_min"] = (b - a) * sample_sec / 60.0
        # where in this segment the pumps come on — _calfrac_days orders
        # zones by it, because a page's first zone opens with the chart
        md["pump_offset_s"] = cprog.pump_onset(data, a, b, sample_sec)
        if j == 0 and len(bounds) > 1:
            md["page_first"] = True     # see _calfrac_page_heads
        # seconds from midnight of zone_date: the fitted origin (0 when the
        # table gave nothing usable) plus this zone's place on the axis
        secs = int(round((anchor[0] * 60 if anchor else 0) + a * sample_sec))
        md["start_time"] = (f"{secs // 3600 % 24:02d}:"
                            f"{secs % 3600 // 60:02d}:{secs % 60:02d}")
        if secs >= 24 * 3600 and zone_date:
            md["date"] = (datetime.strptime(zone_date, "%Y-%m-%d")
                          + timedelta(days=secs // (24 * 3600))
                          ).strftime("%Y-%m-%d")
        # The page-level "not found" warnings are about the PAGE: a
        # multi-zone plot names no single zone and prints no date line. This
        # segment has both now — its zone from the caption, its day from the
        # sheet — and repeating them on every zone (00192's stage 11 carried
        # both) reads as if the zone's number and date were guesses.
        md["warnings"] = [w for w in md["warnings"]
                          if not (w == "stage/zone not found"
                                  or (w == "date not found" and md["date"]))]
        if not anchor:
            md["warnings"] = md["warnings"] + [
                f"zone {label}: no usable start time in the zone summary "
                f"table — timed from the chart's own axis instead"]
        # geom maps a page coordinate to seconds from the PAGE's start; this
        # segment's clock restarts at its own first sample, so slide the origin
        pgeom = geom
        if geom and a:
            pgeom = dict(geom)
            pgeom["ta"] = geom.get("ta", 0.0) - a * sample_sec
        out.append((md, samples[a:b] - samples[a],
                    {k: v[a:b] for k, v in data.items()}, pgeom))
    return out


def _sanjel_dates(results, notes):
    """A Sanjel chart that prints a clock but no DAY takes the day around it.

    These sheets print the day in their header and the clock on the time axis,
    and the two are read independently. 00100 p37 heads interval 19
    "January 0, 1900" -- Excel's empty-date sentinel, which sanjel.py refuses
    outright and should (v1.11.3 shipped that; believing it put a stage a
    century off). But the page's TIME axis is perfectly good: it runs
    20:37:16 to 21:22:16, and only the day was ever missing.

    Losing the day loses the clock with it, because everything downstream keys
    a stage's position on a full timestamp. So interval 19 arrived with no
    time at all and FracView PLACED it -- after interval 18, at 20:42 -- when
    the sheet says 20:37. Carmine: "stage 19 ... the time needs to be
    adjusted". It did, and the number to adjust it to was printed on the page
    the whole time.

    The day is taken only where it cannot be anything else: the nearest dated
    chart each side of it must agree on the day, and this chart's clock must
    fall strictly between theirs. 18 is 19:57 and 20 is 21:19 on 2016-01-28,
    and 20:37 sits between them, so there is one day it can be. A chart whose
    clock does NOT fall between its neighbours' has wrapped past midnight or
    belongs somewhere else, and that is a guess rather than a reading -- it is
    left undated, which is what an undated chart is for.
    """
    rows = [r for r in results
            if r.get("type") == "series" and r.get("source") == "Sanjel chart"]
    if len(rows) < 3:
        return
    rows.sort(key=lambda r: r.get("page") or 0)

    def hms(md):
        t = (md.get("start_time") or "").strip()
        p_ = t.split(":")
        try:
            return int(p_[0]) * 3600 + int(p_[1]) * 60 + int(p_[2] if len(p_) > 2 else 0)
        except (ValueError, IndexError):
            return None

    filled = 0
    for i, r in enumerate(rows):
        md = r.get("meta") or {}
        if md.get("date") or not md.get("start_time"):
            continue
        ours = hms(md)
        if ours is None:
            continue
        prev = next((rows[j] for j in range(i - 1, -1, -1)
                     if (rows[j].get("meta") or {}).get("date")), None)
        nxt = next((rows[j] for j in range(i + 1, len(rows))
                    if (rows[j].get("meta") or {}).get("date")), None)
        if not prev or not nxt:
            continue
        pm, nm = prev["meta"], nxt["meta"]
        if pm.get("date") != nm.get("date"):
            continue                      # the run spans midnight: not ours to pick
        a, b = hms(pm), hms(nm)
        if a is None or b is None or not (a < ours < b):
            continue                      # not between them: a guess, not a reading
        md["date"] = pm["date"]
        filled += 1
    if filled:
        notes.append(
            f"{filled} Sanjel chart(s) print a clock but no day — their header "
            f"carries Excel's empty-date sentinel — and were dated from the "
            f"charts either side of them, which agree on the day and whose "
            f"clocks bracket theirs. The TIME is the chart's own.")


def _canyon_dates(doc, results, notes):
    """Date each Canyon chart from the report's printed interval summary.

    A Canyon chart page prints one date in its header — the day the JOB began,
    repeated on every interval page — and a time axis that carries the clock
    but not the day. On a job that runs a week that dates most intervals to
    day one: 17 of 00009's 25 charts claimed 2014-10-12 when the report's own
    TREATMENT INTERVAL SUMMARY dates them 10-13 and later. Any join on date,
    and any export a client sorts by date, is wrong by days.

    The summary prints each interval's start as a full timestamp, and our
    clock already agrees with it to within a couple of minutes (interval 9:
    00:49:22 read off the axis against a printed 00:47:50), so only the DAY is
    taken from it. An interval the summary does not print keeps the header
    date — there is nothing better to say about it.
    """
    if canyon_tables is None:
        return
    charts = [r for r in results if r.get("source") == "Canyon chart"
              and r["meta"].get("stage")]
    if not charts:
        return
    try:
        summary = canyon_tables.parse_interval_summary(doc)
    except Exception as e:                      # pragma: no cover - defensive
        notes.append(f"Canyon interval summary unreadable, so chart dates "
                     f"stay as the page header printed them — {e}")
        return
    if not summary or "Start Time" not in summary["columns"]:
        return
    ic = summary["columns"].index("Interval")
    sc = summary["columns"].index("Start Time")
    # A re-treated interval prints one row per attempt ("3 (attempt 1)",
    # "3 (attempt 2)") days apart, while the chart is titled with the bare
    # number — so keep every attempt and let the chart's own clock say which
    # one it is. 00204 re-attempts 3, 8, 11 and 26; taking the wrong row would
    # move those charts by one to four days.
    printed = {}
    for row in summary["rows"]:
        key = re.match(r"\d+", str(row[ic] or "").strip())
        stamp = str(row[sc] or "").strip()
        m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}):(\d{2})", stamp)
        if key and m:
            printed.setdefault(key.group(0), []).append(
                (m.group(1), int(m.group(2)) * 3600 + int(m.group(3)) * 60))
    if not printed:
        return
    # Only a report whose chart pages all print ONE date is printing the
    # job's start on every page. Most do not: 00202-00240 print the day each
    # interval ran, and agree with their summaries chart for chart. Where a
    # report's pages carry several days they are dating themselves, and the
    # summary is the one to doubt — 00237's summary puts intervals 2-12 on
    # 11-27, the same morning as 13-17, while their pages print 11-26; moving
    # them there made stage 13 start ten hours before stage 12 finished.
    per_day = len({r["meta"].get("date") for r in charts
                   if r["meta"].get("date")}) > 1
    fixed, unmatched, disagree = 0, [], []
    for r in charts:
        st = re.match(r"\d+", str(r["meta"]["stage"]))
        attempts = printed.get(st.group(0)) if st else None
        if not attempts:
            unmatched.append(str(r["meta"]["stage"]))
            continue
        ours_m = re.match(r"(\d{2}):(\d{2})", r["meta"].get("start_time") or "")
        if len(attempts) > 1 and ours_m:
            mine = int(ours_m.group(1)) * 3600 + int(ours_m.group(2)) * 60
            # nearest on the clock face, so a chart pumped at 15:48 does not
            # take the 07:14 re-attempt's day
            attempts = sorted(attempts, key=lambda a: min(
                abs(mine - a[1]), 24 * 3600 - abs(mine - a[1])))
        day, printed_secs = attempts[0]
        ours = re.match(r"(\d{2}):(\d{2})", r["meta"].get("start_time") or "")
        if ours:
            # a chart whose window opens either side of midnight from the
            # printed start belongs to the neighbouring day
            delta = (int(ours.group(1)) * 3600 + int(ours.group(2)) * 60
                     - printed_secs)
            if delta < -12 * 3600:
                day = (datetime.strptime(day, "%Y-%m-%d")
                       + timedelta(days=1)).strftime("%Y-%m-%d")
            elif delta > 12 * 3600:
                day = (datetime.strptime(day, "%Y-%m-%d")
                       - timedelta(days=1)).strftime("%Y-%m-%d")
        if r["meta"].get("date") != day:
            if per_day and r["meta"].get("date"):
                disagree.append(str(r["meta"]["stage"]))
                continue
            r["meta"]["date"] = day
            fixed += 1
    if disagree:
        notes.append(f"interval(s) {', '.join(disagree[:8])}"
                     f"{' …' if len(disagree) > 8 else ''} keep the day their "
                     f"chart page prints — the printed interval summary dates "
                     f"them differently, and this report's pages date each "
                     f"interval rather than repeating the job's start.")
    if fixed:
        notes.append(f"{fixed} Canyon chart(s) re-dated from the printed "
                     f"interval summary — the chart pages all carry the job's "
                     f"start date, not the day the interval ran.")
    if unmatched:
        notes.append(f"interval(s) {', '.join(unmatched[:8])} are not in the "
                     f"printed interval summary, so their charts keep the "
                     f"date the page header prints.")


def _day_shift(day, ours_secs, printed_secs):
    """`day` moved to the side of midnight our own clock sits on."""
    delta = ours_secs - printed_secs
    if delta < -12 * 3600:
        return (datetime.strptime(day, "%Y-%m-%d")
                + timedelta(days=1)).strftime("%Y-%m-%d")
    if delta > 12 * 3600:
        return (datetime.strptime(day, "%Y-%m-%d")
                - timedelta(days=1)).strftime("%Y-%m-%d")
    return day


# How far a printed CalFrac date may be moved to make the well's clock run
# forwards. One day covers a missed midnight; three leaves room for a page
# whose stamp is a couple of days out without letting the search invent a
# fortnight-long job out of a fortnight-long one that was already right.
_CALFRAC_MAX_DAY_SHIFT = 3


def _calfrac_day_fit(days, secs, floors=None, ceils=None):
    """Fewest whole-day moves that make (day, time) strictly increasing.

    -> corrected day ordinals, or None if no assignment within
    ±_CALFRAC_MAX_DAY_SHIFT works.

    `floors` and `ceils`, where given, are the earliest and latest day each
    entry may land on (None for no limit). A floor is the first day of a Job
    Date the sheet printed as a range; a ceiling is the day the chart was
    exported, which no zone on it can have started after.
    Without it the fit on 00192 — zones 1-10 dated 08-20 and run 01:35-23:31,
    zones 11-35 dated 08-20 and run 01:18 onwards — found it cheaper to move
    the ten back to 08-19 than the twenty-five on to 08-21, a day before the
    "08/20/2017 - 08/22/2017" the sheets give as the job's own first day.

    Zones are pumped in ascending order, so zone N+1's instant is after zone
    N's; that is the report's own statement, printed as the order of the
    Treatment Summary's columns. When the dates the pages print contradict it,
    something has to move, and the honest choice is the one that contradicts
    the fewest printed pages. On 00119 the twelve zones of page 92 are stamped
    05-01 and run 13:07-23:52, and the fifteen zones of page 99 are stamped
    05-01 and run 00:41-13:21: one of the two blocks is a day out. Moving the
    twelve back to 04-30 costs twelve pages, moving the fifteen on to 05-02
    costs fifteen — and BCER files exactly those twelve on 04-30.
    """
    n = len(days)
    floors = floors or [None] * n
    ceils = ceils or [None] * n
    shifts = range(-_CALFRAC_MAX_DAY_SHIFT, _CALFRAC_MAX_DAY_SHIFT + 1)

    def allowed(i, s):
        return ((floors[i] is None or days[i] + s >= floors[i])
                and (ceils[i] is None or days[i] + s <= ceils[i]))

    cost = [{s: abs(s) for s in shifts if allowed(0, s)}]
    came = [{}]
    for i in range(1, n):
        row, back = {}, {}
        for s in shifts:
            if not allowed(i, s):
                continue
            here, best, arg = days[i] + s, None, None
            for t, c in cost[i - 1].items():
                there = days[i - 1] + t
                if here > there or (here == there and secs[i] > secs[i - 1]):
                    if best is None or c < best:
                        best, arg = c, t
            if arg is not None:
                row[s], back[s] = best + abs(s), arg
        if not row:
            return None                 # the printed dates cannot be reconciled
        cost.append(row)
        came.append(back)
    if not cost[-1]:
        return None
    s = min(cost[-1], key=lambda k: (cost[-1][k], abs(k)))
    out = [0] * n
    out[-1] = s
    for i in range(n - 1, 0, -1):
        out[i - 1] = came[i][out[i]]
    return [days[i] + out[i] for i in range(n)]


def _days_apart(a, b):
    """|a - b| in days for two 'YYYY-MM-DD' dates, or None."""
    try:
        return abs((datetime.strptime(a, "%Y-%m-%d")
                    - datetime.strptime(b, "%Y-%m-%d")).days)
    except (TypeError, ValueError):
        return None


def _stage_sort_key(s):
    m = re.match(r"\d+", str(s))
    return (int(m.group(0)) if m else 10 ** 6, str(s))


def _calfrac_days(results, notes):
    """Put a CalFrac well's stages back in order across a midnight.

    THESE REPORTS DATE A PAGE, NOT A STAGE. The MView footer is the date the
    chart was exported and the header carries the day the sheet covers, so a
    well that pumped through midnight can print one day over stages that ran
    on two — 00017's eighteen zones all say 3/9/2015 though zones 1-11 ran on
    the 8th — or stamp one block a day late while the next block is right —
    00119 dates zones 25-36 05-01 when they ran 04-30, so its exported clock
    jumps from 23:52 back to 00:41 and calls the second instant earlier.
    Carmine's report on the 2018 books is the same shape: right up to a stage,
    then a day out for every stage after it.

    Nothing outside the file is needed to see this. The zones are pumped in
    order, so their instants increase; where the export says otherwise the
    dates are wrong, whatever the pages print.

    Two repairs, both anchored on what the document actually prints:

      * where the pages print MORE THAN ONE date, they are dating their own
        contents and only some of them are out — move the fewest of them
        (_calfrac_day_fit).
      * where every page prints the SAME date, that date is a job stamp with
        nothing to say about which zone ran when. An MView export is made when
        the job is done, so the stamp belongs to the LAST day the well pumped;
        earlier days count back from it.

    A well that prints no clock is not touched: there is no order to restore
    and the stages are honestly undated.
    """
    # One entry per TREATMENT, not per sheet. MView prints every zone twice,
    # as a "Surface" and a "Bottom Hole" chart, and the reader tags them
    # "12 Surface" / "12 BH" so their channels do not merge — but they are
    # one zone pumped at one instant. Keyed apart, each pair was two entries
    # with the same start, which no "strictly increasing" order can hold, so
    # on every twinned well the fit below failed outright and the well kept
    # the dates its pages print: 00192 put zone 11 (01:18) on the same day as
    # zone 10 (23:31), and 00188 ran zones 7-35 on the day zones 1-5 began.
    # A zone charted twice at genuinely different times (a re-treat, a flush,
    # 00223's three zone-1 runs) stays two entries, in clock order.
    groups, ranges = {}, []
    for r in results:
        if r.get("source") != "CalFrac chart":
            continue
        md = r.get("meta", {})
        if md.get("multi_zone"):
            ranges.append(r)            # a zone range, not a stage: below
            continue
        st = str(md.get("stage") or "").strip()
        m = re.match(r"\d+", st)
        secs = _hms(md.get("start_time"))
        if not m or not md.get("date") or secs is None or \
                (md.get("start_time") or "") == "00:00:00":
            continue                    # no clock, or no day, or not a zone
        try:
            day = datetime.strptime(md["date"], "%Y-%m-%d").toordinal()
        except ValueError:
            return
        zone = _VARIANT_STAGE.sub(r"\1", st)
        groups.setdefault(zone, []).append((day * 86400 + secs, day, secs, r))
    entries = []
    for zone, recs in groups.items():
        recs.sort(key=lambda x: x[0])
        cur = None
        for t, day, secs, r in recs:
            if cur is not None and t - cur["t"] <= _CALFRAC_TWIN_S:
                cur["recs"].append(r)
                continue
            # Ordered by when the zone's PUMPING starts, not when its segment
            # opens. The first zone of a page starts with the chart, which
            # can open hours early: 00261's "Zones 27-32" opens at 20:30 while
            # zone 26, on the page before, starts 23:46, and zone 27 is not
            # pumped until about 01:00. By the window it looked a day out,
            # and moving it a day put zones 27-32 on 06-18/19 for a chart
            # exported on the 18th.
            lead = int((r.get("meta") or {}).get("pump_offset_s") or 0)
            carry, osecs = divmod(secs + lead, 86400)
            cur = {"zone": zone, "t": t, "day": day + carry, "secs": osecs,
                   "carry": carry, "recs": [r]}
            entries.append(cur)
    if len(entries) < 2:
        return
    entries.sort(key=lambda e: (int(re.match(r"\d+", e["zone"]).group(0)),
                                e["zone"], e["t"]))
    days = [e["day"] for e in entries]
    secs = [e["secs"] for e in entries]

    def bound(e, key, pick):
        # a bound on the START day, carried to the day pumping began
        got = []
        for r in e["recs"]:
            try:
                got.append(datetime.strptime(r["meta"][key],
                                             "%Y-%m-%d").toordinal()
                           + e["carry"])
            except (KeyError, TypeError, ValueError):
                pass
        return pick(got) if got else None

    floors = [bound(e, "day_floor", max) for e in entries]
    # The chart's export date. 00224 shows why it matters: its Mar 9 sheet
    # opens with zone 5 at 23:09 — the evening of the 8th — so the zones
    # after midnight rolled to Mar 10 and zone 19 to Mar 11, on charts
    # MView exported on the 9th and 10th. Nothing ran after it was exported.
    ceils = [bound(e, "day_ceil", min) for e in entries]
    if any(f is not None and c is not None and c < f
           for f, c in zip(floors, ceils)):
        ceils = [None] * len(entries)   # a footer that is not an export date

    # relative day of each stage, counted off the clock alone: a start time
    # earlier than the one before it is a midnight
    step, rel = 0, []
    for i, c in enumerate(secs):
        if i and c < secs[i - 1]:
            step += 1
        rel.append(step)

    want = None
    if len(set(days)) == 1 and step > 0:
        # One date over a well that pumped through midnight says nothing about
        # which zone ran when — but it does say which END of the job it names.
        # A summary sheet's "Job Date:" is the day the job started, so the
        # zones count FORWARD from it; the MView footer is an export stamp,
        # made when the job was done, so they count BACK from it.
        starts = all(r["meta"].get("day_is") == "start"
                     for e in entries for r in e["recs"])
        anchor = days[0] if starts else days[-1] - rel[-1]
        want = [anchor + r for r in rel]
        if any(f is not None and w < f for w, f in zip(want, floors)) or \
                any(c is not None and w > c for w, c in zip(want, ceils)):
            want = None                 # past the job's start or its export
        why = (f"every page dates this well "
               f"{entries[0]['recs'][0]['meta']['date']}, but its own start "
               f"times cross midnight {step} time{'s' if step > 1 else ''} — "
               + ("that is the summary's Job Date, the day the job began, so "
                  "the later zones run on from it"
                  if starts else
                  "an MView stamp is the export date, so it is the LAST day "
                  "pumped and the earlier zones count back from it"))
    if want is None:
        want = _calfrac_day_fit(days, secs, floors, ceils)
        if want is None and any(c is not None for c in ceils):
            # an export stamp the order cannot meet is not an export date
            want = _calfrac_day_fit(days, secs, floors)
        if want is None:
            notes.append("the dates these charts print cannot be put in "
                         "pumping order by whole days, so every stage keeps "
                         "the date its own page prints — read the times with "
                         "care where the well ran through midnight.")
            return
        why = ("their pages date the sheet rather than the zone, and the "
               "printed start times run backwards across the boundary")

    moved = []
    for i, e in enumerate(entries):
        shift = want[i] - days[i]
        if not shift:
            continue
        for r in e["recs"]:
            r["meta"]["date"] = (datetime.strptime(r["meta"]["date"],
                                                   "%Y-%m-%d")
                                 + timedelta(days=shift)).strftime("%Y-%m-%d")
        moved.append(e["zone"])
    moved += _calfrac_range_days(ranges, entries, want)
    if moved:
        notes.append(f"{len(moved)} stage(s) re-dated so the well's clock runs "
                     f"forwards (zones {', '.join(moved[:8])}"
                     f"{', …' if len(moved) > 8 else ''}) — {why}.")


def _calfrac_range_days(ranges, entries, want):
    """Date a page left whole as a zone RANGE after the zones around it.

    A "Zones 3-32" page that would not split is one chart, not a stage, and
    takes no part in the fit — it can be a job overview drawn over the very
    zones charted one by one, and ordered among them it would force days
    nobody printed. But once it is on the clock (its first zone's start,
    _calfrac_sheet_clocks) it carries the sheet's first day, and 00258's
    3-32 then sat on 06-19 at 02:22 — a day before zones 1-2, which ran from
    06-19 23:05 into the 20th. So it moves on only as far as it must to start
    after the zone before its range, and never past the day it was exported.
    """
    moved = []
    for r in ranges:
        md = r["meta"]
        m = re.match(r"\s*(\d+)", str(md.get("stage") or ""))
        secs = _hms(md.get("start_time"))
        if not m or not md.get("date") or secs is None or \
                (md.get("start_time") or "") == "00:00:00":
            continue
        lo = int(m.group(1))
        before = [(want[i] * 86400 + e["secs"]) for i, e in enumerate(entries)
                  if int(re.match(r"\d+", e["zone"]).group(0)) < lo]
        if not before:
            continue
        try:
            day = datetime.strptime(md["date"], "%Y-%m-%d").toordinal()
            ceil = (datetime.strptime(md["day_ceil"], "%Y-%m-%d").toordinal()
                    if md.get("day_ceil") else None)
        except ValueError:
            continue
        shift = 0
        while (day + shift) * 86400 + secs <= max(before) and \
                shift < _CALFRAC_MAX_DAY_SHIFT:
            shift += 1
        if not shift or (day + shift) * 86400 + secs <= max(before) or \
                (ceil is not None and day + shift > ceil):
            continue
        md["date"] = datetime.fromordinal(day + shift).strftime("%Y-%m-%d")
        label = _VARIANT_STAGE.sub(r"\1", str(md.get("stage")))
        if label not in moved:
            moved.append(label)
    return moved


def _calfrac_cut_off_ranges(doc, results, notes):
    """Number a page captioned "Zones N -" from the range that follows it.

    00261 p84 captions its plot "Zones 1 -": the box cut the range's end off.
    Read as nothing, the page and its Bottom Hole twin went out as two charts
    with no zone at all, and zone 1 was missing from the well. A caption cut
    off like that is not a number on its own — ZONES_SINGLE refuses it, and
    rightly — but the next captioned page settles it: when that page's range
    opens at N+1 ("Zones 2 - 20", p89), the page before it held zone N and
    nothing else. Only then is it numbered; the Bottom Hole sheet behind it
    takes the number in the fill-down like any other.
    """
    split_first = {}
    for r in results:
        md = r.get("meta") or {}
        if r.get("source") == "CalFrac chart" and md.get("zone_span"):
            m = re.match(r"\d+", str(md.get("stage") or ""))
            if m:
                pg = r.get("page")
                split_first[pg] = min(split_first.get(pg, 10 ** 6),
                                      int(m.group(0)))
    done = []
    for r in results:
        md = r.get("meta") or {}
        if r.get("source") != "CalFrac chart" or md.get("stage") or \
                md.get("multi_zone") or md.get("zone_span") or not r.get("page"):
            continue
        n = cprog.cut_off_range(doc[r["page"] - 1])
        if n is None:
            continue
        later = sorted(p for p in split_first if p > r["page"])
        if not later or split_first[later[0]] != n + 1:
            continue
        md["stage"] = f"{n}{md.get('mv') or ''}"
        md["warnings"] = [w for w in md.get("warnings") or []
                          if w != "stage/zone not found"]
        done.append((r["page"], n, later[0]))
    for pg, n, nxt in done:
        notes.append(f"p{pg}: captioned \"Zones {n} -\" with the range cut "
                     f"off; read as zone {n} alone, because the next zone "
                     f"page (p{nxt}) opens at zone {n + 1}")


def _calfrac_page_heads(results, notes, reach_s=1200.0):
    """Start a page's first zone after the zones the page re-plots first.

    The mirror of a last zone that runs on into the next page. 00261's
    "Zones 27-32" plots TWELVE treatments: it opens at 20:30 with zones 21-26
    again (they are charted on p94-95 as well) and only then 27-32. Cut on
    the five boundaries the caption allows, zone 27 took all seven opening
    treatments — 273 minutes — and, opening hours before zone 26 had, was
    put a day late along with every zone after it.

    Where a page's first zone N opens before zone N-1 (charted on another
    page) has finished, and N-1 finishes inside N's window, the head is that
    re-plot. It is cut at the pumping break nearest N-1's end — within
    `reach_s`, and only at a real break, so a zone of one long treatment is
    never cut — and the head is dropped: its minutes are N-1's, exported
    there. Compared on the pages' own clocks, before _calfrac_days moves any
    day, which is when the two pages still share a frame.
    """
    import numpy as np
    spans = {}
    for r in results:
        md = r.get("meta") or {}
        if r.get("source") != "CalFrac chart" or md.get("zone_span") is None:
            continue
        m = re.match(r"\d+", str(md.get("stage") or ""))
        t0 = _abs_start(r)
        if not m or t0 is None or r.get("samples") is None:
            continue
        t1 = t0 + timedelta(seconds=len(r["samples"]) * _sample_sec(r))
        spans.setdefault(int(m.group(0)), []).append((r.get("page"), t0, t1))
    done = []
    for r in results:
        md = r.get("meta") or {}
        if r.get("source") != "CalFrac chart" or not md.get("page_first"):
            continue
        m = re.match(r"\d+", str(md.get("stage") or ""))
        t0 = _abs_start(r)
        if not m or t0 is None:
            continue
        sec = _sample_sec(r)
        n = len(r["samples"])
        t1 = t0 + timedelta(seconds=n * sec)
        prev = [b for pg, _a, b in spans.get(int(m.group(0)) - 1, [])
                if pg != r.get("page")
                and t0 < b - timedelta(minutes=10)
                and b < t1 - timedelta(minutes=5)]
        if not prev:
            continue
        want = (max(prev) - t0).total_seconds() / sec
        rate = r["data"].get("Slurry Rate")
        if rate is None:
            continue
        breaks = [(a + b) // 2 for a, b, _l in
                  cprog._quiet_runs(rate, sec, 0.25) if _l >= 60.0]
        near = [c for c in breaks if abs(c - want) * sec <= reach_s]
        if not near:
            continue
        k = int(min(near, key=lambda c: abs(c - want)))
        if k <= 0 or n - k < 300 / sec:
            continue
        r["samples"] = r["samples"][k:] - r["samples"][k]
        r["data"] = {lbl: v[k:] for lbl, v in r["data"].items()}
        new0 = t0 + timedelta(seconds=k * sec)
        md["start_time"] = new0.strftime("%H:%M:%S")
        md["date"] = new0.date().isoformat()
        md["duration_min"] = len(r["samples"]) * sec / 60.0
        md["pump_offset_s"] = cprog.pump_onset(r["data"], 0,
                                               len(r["samples"]), sec)
        if r.get("geom"):
            r["geom"] = dict(r["geom"])
            r["geom"]["ta"] = r["geom"].get("ta", 0.0) - k * sec
        md.setdefault("warnings", []).append(
            f"the first {k * sec / 60:.0f} min of this page re-plot zone "
            f"{int(m.group(0)) - 1} and before, charted on their own page; "
            f"this zone starts after them")
        done.append((str(md.get("stage")), r.get("page"), k * sec / 60.0))
    if done:
        notes.append(f"{len(done)} chart(s) open by re-plotting the zones "
                     f"before them, already charted on their own page; cut "
                     f"to start at the zone's own treatment: "
                     + ", ".join(f"{s} p{p} ({m:.0f} min)"
                                 for s, p, m in done[:8]))


def _calfrac_reprints(results, notes):
    """Read a CalFrac chart page once when the filing prints it twice.

    00223 prints its "Zones 2" Surface and Bottom Hole sheets on p117-118 and
    again, plot for plot, on p123-124 behind another summary sheet. Read as
    two treatments they came out as zone 2 and a re-treat "2 (2)" — a zone
    pumped twice that was pumped once. A reprint is the same sheet kind of
    the same zone with the same samples on every channel; the later copy is
    dropped and named.
    """
    import numpy as np
    seen, dropped = {}, []
    keep = []
    for r in results:
        if r.get("source") != "CalFrac chart" or r.get("type") != "series" \
                or not r.get("data"):
            keep.append(r)
            continue
        md = r.get("meta") or {}
        try:
            key = (str(md.get("stage") or ""), md.get("mv") or "",
                   len(r["samples"]),
                   tuple(sorted((k, round(float(np.nansum(
                       np.asarray(v, float))), 3))
                       for k, v in r["data"].items())))
        except (TypeError, ValueError):
            keep.append(r)
            continue
        first = seen.get(key)
        if first is not None and first != r.get("page"):
            dropped.append((r.get("page"), first))
            continue
        seen.setdefault(key, r.get("page"))
        keep.append(r)
    if dropped:
        results[:] = keep
        pairs = sorted({(a, b) for a, b in dropped})
        notes.append(f"{len(pairs)} CalFrac chart page(s) reprint an earlier "
                     f"page plot for plot and are read once: "
                     + ", ".join(f"p{a} = p{b}" for a, b in pairs[:8])
                     + (", …" if len(pairs) > 8 else ""))


def _calfrac_sheet_clocks(results, notes, zone_times, sheet_dates):
    """Clock a CalFrac chart of ONE zone from the Multiple-Zone sheet.

    Every "Zone 19" chart in 00218, 00219, 00222 and 00224 — and all twenty of
    00226's, which charts each zone on its own page — exported at 00:00:00
    with no day. The charts print elapsed minutes only; the zone's start is
    in the TIME INFO block of the sheet in front of them (cprog.sheet_clock),
    and its day in that sheet's Job Date, which is what a Progress page split
    into zones is already stamped from. Before this, those zones were the
    only CalFrac charts in their wells with no time at all.

    A page left whole as a zone RANGE ("Zones 1-3" that would not split) is
    placed by its first zone's start, as the first zone of a split page is.
    A zone the sheet run does not time keeps its blank: a wrong clock is
    worse than none.
    """
    if not zone_times:
        return
    done = []
    # One sheet entry times ONE treatment. 00257 charts "Zone 5" (p100-101)
    # and then "Zone 5 Well Flush" (p105-106) behind the same summary
    # sheets; handing the flush the zone's start put it on top of the
    # treatment it followed. The first chart of a zone after a sheet run —
    # its Surface sheet and its Bottom Hole sheet, one of each, wherever the
    # Bottom Hole page falls (00260 files zone 10's two pages apart, p120
    # and p122) — takes the time; a later chart of that zone in the same run
    # keeps a blank clock.
    taken = {}
    for r in results:
        md = r.get("meta", {})
        if r.get("source") != "CalFrac chart" or \
                md.get("zone_span") is not None:
            continue                    # a split zone is already on the clock
        if (md.get("start_time") or "") not in ("", "00:00:00") or \
                md.get("clock_chart"):
            continue                    # the chart printed its own start
        m = re.match(r"\d+", str(md.get("stage") or "").strip())
        if not m or not r.get("page"):
            continue
        got = cprog.sheet_clock(zone_times, sheet_dates or {}, r["page"] - 1,
                                int(m.group(0)))
        if not got:
            continue
        start, day = got
        if day and md.get("day_ceil") and str(day) > md["day_ceil"]:
            # The sheet is dated after MView exported this chart, so it times
            # a later job: 00277's "Zones 1-5" is a Dec 9 2016 attempt filed
            # in front of the Jan 5 2017 sheets, and zone 1's Jan start would
            # have put it a month out.
            continue
        run = max(p for p in zone_times if p < r["page"] - 1)
        kinds = taken.setdefault((int(m.group(0)), run), {})
        mv = md.get("mv") or ""
        if mv in kinds and not (mv == "" and r["page"] - kinds[mv] <= 1):
            # a second sheet of a kind already timed — or, untagged, not
            # the continuation page directly behind the one that was
            continue
        kinds[mv] = r["page"]
        md["start_time"] = start
        if day and not md.get("date"):
            md["date"] = str(day)
            md["day_is"] = "start"
            if getattr(day, "ranged", False):
                md["day_floor"] = str(day)
            md["warnings"] = [w for w in md.get("warnings") or []
                              if w != "date not found"]
        zone = _VARIANT_STAGE.sub(r"\1", str(md.get("stage")))
        if zone not in done:            # a zone's two sheets are one zone
            done.append(zone)
    if done:
        notes.append(f"{len(done)} chart(s) of a single zone placed on the "
                     f"clock from the Multiple Zone summary sheet before them "
                     f"(the charts print elapsed minutes only): "
                     f"{', '.join(done[:8])}{', …' if len(done) > 8 else ''}")


# Two charts of one zone whose starts lie this close are the same treatment
# printed twice (its Surface and Bottom Hole sheets), not a re-treat. The
# twins share their cuts, so they agree to the second or so; a re-run of a
# zone comes hours later.
_CALFRAC_TWIN_S = 600


def _hms(t):
    m = re.match(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", str(t or ""))
    if not m:
        return None
    return (int(m.group(1)) * 3600 + int(m.group(2)) * 60
            + int(m.group(3) or 0))


def _trican_clock(doc, results, notes):
    """Date and clock a Trican layout-A chart from its own STAGE INFORMATION
    page.

    These charts read for elapsed minutes only — trican_charts.time_axis takes
    the "Elapsed Time (min)" strip below the frame — so the template exported
    with no date and no start time at all: measured, 0 of 39 stages on 00005
    and 0 of 28 on 00317. The report prints the answer on the page after each
    chart, in the As-Pumped "Start Time" cell, and trican2 already reads that
    table for everything else.

    Only fills what is empty. A chart that somehow carries its own clock keeps
    it — nothing here is a correction, unlike the STEP pass below, because
    there is no second reading to disagree with.
    """
    tri = [r for r in results
           if r.get("type") == "series"
           and str(r.get("source") or "").startswith("Trican")
           and str(r["meta"].get("stage") or "").strip()]
    if not tri:
        return
    try:
        clocks = trican2.stage_clock(doc)
    except Exception as e:                      # pragma: no cover - defensive
        notes.append(f"Trican STAGE INFORMATION unreadable, so its charts "
                     f"keep no clock — {e}")
        return
    # stage_clock numbers the sheets in document order, which is the stage
    # number only where a book prints stages 1, 2, 3 ... once each; each
    # chart's own sheet is the one printed after it (00266: the stages after
    # a jump in its numbering took other stages' sheets, the last of them
    # none, and exported undated).
    try:
        by_page = tcharts.sheet_after_chart(doc) if clocks else {}
    except Exception:                           # pragma: no cover - defensive
        by_page = {}
    if not clocks:
        # A book printed as pictures (00327, #807): the sheet after each
        # scanned stage chart, read by OCR
        for r in tri:
            if not str(r.get("source") or "").endswith("(raster)"):
                continue
            m = re.match(r"\d+", str(r["meta"].get("stage")).strip())
            if m and int(m.group(0)) not in clocks and r.get("page"):
                try:
                    got = tcharts.scanned_sheet_clock(doc, r["page"])
                except Exception:
                    got = None
                if got:
                    clocks[int(m.group(0))] = got
    if not clocks:
        return
    dated = clocked = resolved = 0
    how = ""
    chart, differ = 0, []
    for r in tri:
        md = r["meta"]
        m = re.match(r"\d+", str(md.get("stage")).strip())
        if not m:
            continue
        entry = clocks.get(by_page.get(r.get("page")) if by_page
                           else int(m.group(0)))
        if not entry:
            continue
        if md.get("clock_chart"):
            # The chart clocked itself from its own Clock Time axis. The
            # table supplies the DATE (the axis prints none) and a second
            # opinion on the time, and where the two differ the chart is
            # kept: 00041 p117 prints "Start Time 12:00" under a chart
            # whose axis runs 06:22-07:25, and the day sheet's "End Time
            # 7:24 am" sides with the chart. p73's sheet says 21:40 for a
            # chart that opens at 21:38 — the sheet times the STAGE, the
            # axis times the chart, and the samples are the chart's.
            chart += 1
            cs = _secs(md["start_time"])
            ts = _secs(entry["start"]) if entry["start"] else None
            # What the SHEET says about this stage, kept beside what the
            # chart says. _trican_continuous needs it: the sheet is the only
            # statement of how long the stage actually ran, and a chart that
            # opens partway through one (stage 1, every time — see
            # trican2.stage_clock) cannot say so itself.
            if entry["start"]:
                md["sheet_start"] = entry["start"]
                md["sheet_date"] = entry.get("date") or ""
            if entry["date"]:
                md["date"] = _nearest_date(entry["date"], ts, cs)
                dated += 1
            if ts is not None:
                off = abs((cs - ts + 43200) % 86400 - 43200)
                if off > 120:
                    differ.append(f"stage {m.group(0)} (sheet {entry['start'][:5]}, "
                                  f"chart {md['start_time'][:5]})")
                    md.setdefault("warnings", []).append(
                        f"the STAGE INFORMATION sheet's Start Time "
                        f"{entry['start'][:5]} is {_fmt_off(off)} off the "
                        f"chart's own axis; the chart is kept")
            continue
        took = False
        if not md.get("date") and entry["date"]:
            md["date"] = entry["date"]
            dated += 1
            took = True
        if (md.get("start_time") or "00:00:00") == "00:00:00" \
                and entry["start"] != "00:00:00":
            md["start_time"] = entry["start"]
            clocked += 1
            took = True
        # A 12-hour table read through a rule is the table's time, not the
        # chart's, and the export has to say so (00015, #639).
        if took and entry.get("resolved"):
            resolved += 1
            how = entry["resolved"]
            md.setdefault("warnings", []).append("clock: " + how)
    if chart:
        notes.append(f"{chart} Trican chart(s) clocked from their own Clock "
                     f"Time axis (24-hour, printed above the plot) and dated "
                     f"from the STAGE INFORMATION page that follows each one"
                     + (f"; the sheet's Start Time differs from the chart on "
                        f"{len(differ)} of them and the chart is kept: "
                        + ", ".join(differ[:6])
                        + (", …" if len(differ) > 6 else "") if differ else ""))
    if clocked or (dated > chart):
        notes.append(f"{max(dated - chart, clocked)} Trican chart(s) dated and "
                     f"clocked from the STAGE INFORMATION page that follows "
                     f"each one"
                     + (f" — {resolved} of them from a {how}; these times are "
                        f"the table's, not the chart's" if resolved else ""))


def _trican_chem_read(page, pno, twin, info, samples, chem, notes):
    """A layout-A stage page's CHEMICAL CONCENTRATIONS chart -> a series of
    its own, one channel per pen its legend names (trican_charts.
    extract_chem_page), on the treatment chart's sample grid. Held in
    `chem` rather than the results: see _trican_chem_follow. Nothing at all
    where the page has no such chart or its legend names no pen."""
    import numpy as np
    try:
        got = tcharts.extract_chem_page(page, info, samples)
    except Exception as e:
        notes.append(f"p{pno + 1}: Trican chemical chart not read — {e}")
        return
    if not got:
        return
    chans, cinfo = got
    if not chans:
        if cinfo.get("notes"):
            notes.append(f"p{pno + 1}: Trican chemical chart, no pen read — "
                         + "; ".join(cinfo["notes"][:3]))
        return
    data = {c["label"]: c["values"] for c in chans}
    frames = {c["label"]: c["axis_frame"] for c in chans}
    md = dict(twin["meta"])
    md["title"] = f"{md.get('title') or 'Stage'} (chemical)"
    md["warnings"] = list(cinfo.get("notes") or ())
    r = _series(md, np.array(samples, float), data,
                "Trican chemical chart (raster)", pno + 1,
                {c["label"]: c["unit"] for c in chans},
                geom=cinfo.get("geom"), scales=dict(frames), frames=frames,
                deduced={c["label"]: c["deduced"] for c in chans
                         if c.get("deduced") is not None})
    # the chart it follows, and that chart's readings as they were read, so
    # whatever the timing passes cut from the treatment chart can be found
    r["_tri_twin"] = twin
    r["_tri_was"] = {k: np.array(v, float) for k, v in twin["data"].items()}
    chem.append(r)


def _tri_head(now, was, n):
    """Where a chart's samples now start among the samples it was read
    with -> index, or None. The passes cut a chart (a head, a tail) and
    move it; they never re-read it, so what is left is a run of the
    readings it had, every channel at the same offset."""
    import numpy as np
    keys = [k for k in now if k in was]
    if not keys or n <= 0:
        return None
    n0 = len(was[keys[0]])
    if n > n0:
        return None

    def at(h):
        return all(len(was[k]) >= h + n and np.array_equal(
            np.asarray(now[k][:n], float), was[k][h:h + n], equal_nan=True)
            for k in keys)
    if at(0):
        return 0
    first = np.asarray(now[keys[0]][:1], float)
    w0 = was[keys[0]][:n0 - n + 1]
    cands = (np.flatnonzero(np.isnan(w0)) if np.isnan(first[0])
             else np.flatnonzero(w0 == first[0]))
    for h in cands:
        if at(int(h)):
            return int(h)
    return None


def _trican_chem_follow(results, chem, notes):
    """Each layout-A chemical chart takes the clock and the cuts of the
    treatment chart printed above it, and goes into the results beside it.

    The two charts of a page are one window: the same frame, the same Clock
    Time and Elapsed Time strips, the same minutes (trican_charts.
    extract_chem_page puts the chemical pens on the treatment chart's own
    sample grid). So the chemical chart is kept out of every pass that
    places and cuts the stage charts — _trican_clock, _trican_order,
    _trican_continuous, _hand_over_tails all see exactly what they saw
    before it was read — and afterwards takes whatever those passes made of
    the treatment chart: its date and start, and the same samples, by
    finding where the treatment chart's remaining readings sit among the
    ones it was read with. A chemical chart whose treatment chart is no
    longer in the results goes with it."""
    import numpy as np
    if not chem:
        return
    placed = 0
    for rc in chem:
        rt = rc.pop("_tri_twin", None)
        was = rc.pop("_tri_was", None)
        idx = next((i for i, r in enumerate(results) if r is rt), None)
        if rt is None or idx is None:
            continue
        n = len(rt["samples"])
        h = _tri_head(rt["data"], was or {}, n)
        if h is None:
            notes.append(f"p{rc.get('page')}: Trican chemical chart left out — "
                         f"its treatment chart's samples could not be matched "
                         f"to the ones it was read with")
            continue
        sec = _sample_sec(rt)

        def cut(v, a, b):
            v = np.asarray(v, float)[a:b]
            return np.concatenate([v, np.full(max(0, (b - a) - len(v)), np.nan)])
        full = rc["data"]
        ho = rt.get("handover")
        if ho is not None and ho.get("samples") is not None:
            # the minutes the treatment chart handed to the next stage's,
            # kept beside it for the Lab to draw: the same minutes here
            k = len(ho["samples"])
            rc["handover"] = {"to": ho.get("to"),
                              "samples": np.array(ho["samples"], float),
                              "data": {l: cut(v, h + n, h + n + k)
                                       for l, v in full.items()}}
        rc["data"] = {k: cut(v, h, h + n) for k, v in full.items()}
        rc["deduced"] = {k: np.asarray(v, bool)[h:h + n]
                         for k, v in (rc.get("deduced") or {}).items()}
        rc["samples"] = np.array(rt["samples"], float)
        if rc.get("geom") and h:
            rc["geom"] = dict(rc["geom"])
            rc["geom"]["ta"] = rc["geom"].get("ta", 0.0) - h * sec
        own = list(rc["meta"].get("warnings") or ())
        md = dict(rt["meta"])
        md["title"] = f"{md.get('title') or 'Stage'} (chemical)"
        md["warnings"] = own
        md["duration_min"] = n * sec / 60.0
        if h or n != len(was[next(iter(was))]):
            md["warnings"].append(
                "timed and cut with the treatment chart above it on this page, "
                "which plots the same minutes")
        rc["meta"] = md
        results.insert(idx + 1, rc)
        placed += 1
    if placed:
        notes.append(f"{placed} Trican chemical chart(s) read pen by pen, each "
                     f"pen named from the chart's own legend, and timed with "
                     f"the treatment chart above it on the same page")


def _route_b_notes(notes):
    """A layout-B reader's notes -> (the axis drops, the stage's own notes).

    "<label>: <axis> axis unreadable" is the one shape that means a channel
    was left out; everything else the reader says is about a channel it
    exported and is shown on that stage, not summed across the file.
    """
    drops, mine = [], []
    for n in notes:
        (drops if "axis unreadable" in str(n) else mine).append(str(n))
    return drops, mine


def _secs(hms):
    """'HH:MM:SS' -> seconds since midnight."""
    h, m, s = (str(hms).split(":") + ["0", "0"])[:3]
    return int(h) * 3600 + int(m) * 60 + int(float(s))


def _fmt_off(seconds):
    return (f"{seconds / 3600:.1f} h" if seconds >= 3600
            else f"{int(round(seconds / 60))} min")


def _nearest_date(date_str, table_s, chart_s):
    """The day the chart's clock falls on, given the sheet's own date and
    time for the same stage -> 'YYYY-MM-DD'.

    The axis prints hours and minutes and no day. The sheet's date is right
    to the day and its time to within the 12-hour fold, so of yesterday,
    the sheet's day and tomorrow, the one that puts the chart's time
    nearest the sheet's is the chart's day: a chart opening 23:58 under a
    sheet dated the 13th at 00:01 opened on the 12th.
    """
    if table_s is None:
        return date_str
    try:
        d0 = datetime.fromisoformat(str(date_str)[:10])
    except ValueError:
        return date_str
    ref = d0 + timedelta(seconds=table_s)
    best = None
    for k in (0, -1, 1):
        d = d0 + timedelta(days=k)
        gap = abs((d + timedelta(seconds=chart_s) - ref).total_seconds())
        if best is None or gap < best[0] - 1:
            best = (gap, d.date().isoformat())
    return best[1]


def _trican_order(results, notes, slack_min=10.0, tail_min=30.0):
    """A Trican stage placed out of order, put where its stage number says.

    Each chart is clocked from its own axis and dated from its STAGE
    INFORMATION sheet (_trican_clock), and the two can disagree. On 00327
    (#807) both ways round: stage 5's chart prints 19:36-21:06 — stage 6's
    window, to the minute — where its sheet says 14:25; and stage 19's sheet
    OCRs as "12:00 AM", which dated a correct 17:19 chart to the day before
    stage 18. Each came out overlapping another stage, and the hand-over pass
    then cut stage 5 to five minutes.

    Stages are pumped in order. A stage that starts before the one before it
    ends, or ends after the next one starts, is tried elsewhere — its own
    clock a day either side, then its sheet's time (and twelve hours either
    side of it) — and moved to the first that fits between its neighbours.
    One that fits nowhere is left as it was, and the overlap note stands.

    "Ends after the next one starts" allows the chart's tail: a Trican stage
    chart runs on past its stage, into the next one's opening minutes, and
    _hand_over_tails trims that later. 00218's stage 1 chart plots to 01:33
    and stage 2's opens at 01:22; with ten minutes allowed, stage 1 (whose
    sheet and chart differ, so it was tried first) was moved back a day, and
    stage 2, then on top of stage 3 by the same eleven-minute tail, went to
    13:28 — twelve hours from its own clock (#689's file). So a stage that
    still STARTS between its neighbours' starts may overlap them by up to
    `tail_min`; past that, or out of start order, it is out of place."""
    tri = []
    for r in results:
        if (r.get("type") != "series" or not str(r.get("source") or "").startswith("Trican")
                or r["meta"].get("continuous")):
            continue
        m = re.fullmatch(r"\d+", str(r["meta"].get("stage") or "").strip())
        if m and _abs_start(r) is not None:
            tri.append((int(m.group(0)), r))
    if len(tri) < 3:
        return 0
    tri.sort(key=lambda t: t[0])
    slack = timedelta(minutes=slack_min)
    tail = timedelta(minutes=max(tail_min, slack_min))

    def span(r, t0=None):
        t0 = t0 or _abs_start(r)
        return t0, t0 + timedelta(seconds=len(r["samples"]) * _sample_sec(r))

    def suspect(r):
        # its own chart and its sheet disagree by more than half an hour
        md = r["meta"]
        if not (md.get("sheet_start") and md.get("start_time")):
            return False
        off = abs((_secs(md["start_time"]) - _secs(md["sheet_start"]) + 43200) % 86400 - 43200)
        return off > 1800

    moved = []
    # the stages whose chart and sheet disagree are tried first: of two
    # stages on top of each other, that is the one placed wrong (stage 18's
    # chart and sheet agree; stage 19's are 6.7 h apart)
    order = ([i for i, (_s, r) in enumerate(tri) if suspect(r)]
             + [i for i, (_s, r) in enumerate(tri) if not suspect(r)])
    for i in order:
        st, r = tri[i]
        prev_start, prev_end = span(tri[i - 1][1]) if i else (None, None)
        next_start = span(tri[i + 1][1])[0] if i + 1 < len(tri) else None

        def fits(a, b):
            # between its neighbours' starts, a tail's overlap allowed
            over = tail if ((prev_start is None or a > prev_start)
                            and (next_start is None or a < next_start)) else slack
            return ((prev_end is None or a >= prev_end - over)
                    and (next_start is None or b <= next_start + over))
        t0, t1 = span(r)
        if fits(t0, t1):
            continue
        md = r["meta"]
        cands = [t0 - timedelta(days=1), t0 + timedelta(days=1)]
        if md.get("sheet_start") and md.get("sheet_date"):
            try:
                ts = datetime.fromisoformat(md["sheet_date"]) + timedelta(seconds=_secs(md["sheet_start"]))
                cands += [ts, ts + timedelta(hours=12), ts - timedelta(hours=12)]
            except ValueError:
                pass
        for c in cands:
            a, b = span(r, c)
            if fits(a, b):
                md["date"] = a.date().isoformat()
                md["start_time"] = a.strftime("%H:%M:%S")
                md.setdefault("warnings", []).append(
                    f"placed at {a:%Y-%m-%d %H:%M}, between stages {tri[i - 1][0] if i else '-'} "
                    f"and {tri[i + 1][0] if i + 1 < len(tri) else '-'}: its own clock "
                    f"{t0:%Y-%m-%d %H:%M} put it out of order")
                moved.append(f"stage {st} ({t0:%m-%d %H:%M} -> {a:%m-%d %H:%M})")
                break
    if moved:
        notes.append(f"{len(moved)} Trican stage(s) moved back into stage order — the "
                     f"chart's clock and its STAGE INFORMATION sheet disagreed, and the "
                     f"reading taken first put the stage on top of another: "
                     + ", ".join(moved[:8]))
    return len(moved)


def _abs_start(r):
    """A series' clock as a datetime, or None when it has no real one.

    Dated at 00:00:00 means "no time read" everywhere but on a chart that
    clocked itself (clock_chart), where midnight is a time like any other.
    """
    md = r.get("meta") or {}
    d, st = md.get("date"), md.get("start_time") or ""
    if not d or not st:
        return None
    if st == "00:00:00" and not md.get("clock_chart"):
        return None
    try:
        return datetime.fromisoformat(str(d)[:10]) + timedelta(seconds=_secs(st))
    except ValueError:
        return None


def _sample_sec(r):
    s = r.get("samples")
    try:
        return float(s[1] - s[0]) if len(s) > 1 else 1.0
    except (TypeError, IndexError):
        return 1.0


def _sheet_head_gap(cont_t0, stage_r):
    """Seconds of a CONTINUOUS chart's lead-in that belong to the first
    stage, by that stage's OWN sheet. 0.0 when the sheet says nothing, or
    says the stage began where its chart does.

    00218's stage 1: the sheet reads 20:31 -> 01:28, 296.8 min, and the
    chart page plots elapsed 195 -> 302 with a clock axis opening at 23:46.
    Those 195 minutes are stage 1 and are printed on no stage page. Capped
    at the lead-in the overview actually has, and never run past the
    chart's own start.
    """
    if stage_r is None:
        return 0.0
    st = _abs_start(stage_r)
    sheet = stage_r["meta"].get("sheet_start")
    if st is None or cont_t0 is None or not sheet:
        return 0.0
    # The sheet prints a time and no day; the stage's date is the chart's.
    want = _nearest_date(st.date().isoformat(), _secs(st.strftime("%H:%M:%S")),
                         _secs(sheet))
    try:
        sheet_t = datetime.fromisoformat(want) + timedelta(seconds=_secs(sheet))
    except ValueError:
        return 0.0
    if sheet_t >= st:
        return 0.0                      # the sheet agrees, or starts later
    return max(0.0, (st - max(sheet_t, cont_t0)).total_seconds())


def _stage_windows(tri):
    """(start, end, meta, series) for every non-continuous chart that has a
    clock, in time order. Rebuilt rather than patched after a splice, so the
    windows and the samples can never drift apart."""
    out = []
    for r in tri:
        if r["meta"].get("continuous"):
            continue
        t0 = _abs_start(r)
        if t0 is None:
            continue
        out.append((t0, t0 + timedelta(
            seconds=len(r["samples"]) * _sample_sec(r)), r["meta"], r))
    out.sort(key=lambda s: s[0])
    return out


def first_of(stages):
    return stages[0][3] if stages else None


def last_of(stages):
    return stages[-1][3] if stages else None


def _splice_continuous_edge(c, stage_r, at_front, secs, notes):
    """Move `secs` seconds off the edge of a CONTINUOUS chart onto the stage
    chart it runs into. Returns the minutes moved, or 0.0.

    The minutes are the only copy of themselves: 00218's stage 1 ran 296.8
    min by its own sheet (20:31 -> 01:28) and its chart page plots elapsed
    195 -> 302, the last 107 of them. The first 195 minutes of that stage
    are printed nowhere but on the CONTINUOUS page. Read from the stage
    chart alone, stage 1 exports 96 min and 200 minutes of a real stage are
    simply gone — which is what Carmine has been reporting as truncation.

    They arrive coarser: the CONTINUOUS page draws 19.7 h across the same
    width the stage page gives 107 min, so a pixel is about a minute rather
    than a second. That is a real difference and the stage says so in its
    warnings rather than presenting the join as seamless.
    """
    import numpy as np
    sec_a = _sample_sec(stage_r)
    sec_c = _sample_sec(c)
    cs = np.asarray(c["samples"], float)
    if secs <= 0 or not len(cs):
        return 0.0
    # The window being taken, in the CONTINUOUS chart's own elapsed seconds.
    lo, hi = (0.0, secs) if at_front else (len(cs) * sec_c - secs, len(cs) * sec_c)
    grid = np.arange(0.0, secs, sec_a)
    if not len(grid):
        return 0.0
    src = grid + lo
    lead = {}
    for label in stage_r["data"]:
        v = c["data"].get(label)
        if v is None:
            # A channel the stage plots and the overview does not. Blank, not
            # zero: a concentration that reads 0 for three hours is a claim.
            lead[label] = np.full(len(grid), np.nan)
            continue
        vv = np.asarray(v, float)
        n = min(len(cs), len(vv))
        fin = np.isfinite(vv[:n])
        lead[label] = (np.interp(src, cs[:n][fin], vv[:n][fin],
                                 left=np.nan, right=np.nan)
                       if fin.any() else np.full(len(grid), np.nan))
    sa = np.asarray(stage_r["samples"], float)
    if at_front:
        stage_r["samples"] = np.concatenate([grid, sa + secs])
        stage_r["data"] = {l: np.concatenate([lead[l], np.asarray(v, float)])
                           for l, v in stage_r["data"].items()}
        t0 = _abs_start(stage_r) - timedelta(seconds=secs)
        stage_r["meta"]["start_time"] = t0.strftime("%H:%M:%S")
        stage_r["meta"]["date"] = t0.date().isoformat()
        # The stage now starts where its SHEET says it does, so the warning
        # that its chart's axis disagreed with the sheet is stale — and a
        # stale warning is worse than none, because it says the start is
        # wrong when the splice is exactly what made it right. Cleared only
        # when the new start actually agrees; if it still does not, the
        # warning is still true and stays.
        keep = []
        for w in stage_r["meta"].get("warnings", []):
            m = re.search(r"STAGE INFORMATION sheet's Start Time (\d{2}:\d{2})", str(w))
            if m:
                off = abs((_secs(m.group(1) + ":00") - _secs(
                    stage_r["meta"]["start_time"]) + 43200) % 86400 - 43200)
                if off <= 300:
                    continue
            keep.append(w)
        stage_r["meta"]["warnings"] = keep
    else:
        end = (sa[-1] + sec_a) if len(sa) else 0.0
        stage_r["samples"] = np.concatenate([sa, grid + end])
        stage_r["data"] = {l: np.concatenate([np.asarray(v, float), lead[l]])
                           for l, v in stage_r["data"].items()}
    stage_r["meta"]["duration_min"] = len(stage_r["samples"]) * sec_a / 60.0
    # How many leading samples came off the overview, so the chart can shade
    # them. The same run on every channel — the whole window moved at once —
    # so a count says it; a per-sample flag per channel would say it four
    # times. The chart must not present borrowed, coarser minutes as if they
    # were read off this stage's own page.
    if at_front:
        stage_r["meta"]["spliced_n"] = int(len(grid))
        stage_r["meta"]["spliced_from"] = int(c["page"])
    mins = secs / 60.0
    stage_r["meta"].setdefault("warnings", []).append(
        f"the {'first' if at_front else 'last'} {mins:.0f} min of this stage "
        f"are not on its own chart — they are taken from the CONTINUOUS page "
        f"(p{c['page']}), which is the only page that plots them. That page "
        f"draws the whole job at about a minute per pixel, so these minutes "
        f"are coarser than the rest of the stage")
    return mins


def _axis_of(r, label):
    """(lo, hi) of a channel's printed axis — the frame reading when there is
    one, the tick range otherwise — or None."""
    for cand in ((r.get("frames") or {}).get(label),
                 (r.get("scales") or {}).get(label)):
        if isinstance(cand, (list, tuple)) and len(cand) == 2:
            try:
                return (float(cand[0]), float(cand[1]))
            except (TypeError, ValueError):
                return None
    sc = (r.get("scales") or {}).get(label)
    if sc and not isinstance(sc, (list, tuple)):
        try:
            return (0.0, float(sc))
        except (TypeError, ValueError):
            return None
    return None


STEP_SHUT_IN_SEC = 40.0


def _shut_in(vals, a, x, lo, span, sec):
    """Where a STEP pressure sits after its trace stops in mid-air with nothing
    left at that height on the page.

    A pressure does not drop to zero when the pumps stop; it holds near its
    shut-in level. But the readings that end a trace sit on the shutdown's
    near-vertical stroke, and there they are noise: the tracer catches the
    stroke's top or bottom from column to column. So the last reading stands
    only where the curve arrived at it level — 50029 p154 ends 27.4, 27.6,
    27.7, and the page draws it at 28. Where the trace was lower in the last
    STEP_SHUT_IN_SEC, by more than STEP_REST_FLOOR of the axis, the late
    readings are the stroke and the low is where the pressure got to: 53559
    p322 reaches 0.6 and then reads 11.7 on the stroke, and the page has it
    on the floor; 53560 p357 reaches 32.6 and climbs back to 62.8 on the
    stroke, and the page has it near 20, which 32.6 is nearer than either.
    A low on the floor is the floor.
    """
    import numpy as np
    w = np.asarray(vals[max(0, a - int(round(STEP_SHUT_IN_SEC / max(sec, 1e-9)))):a], float)
    w = w[np.isfinite(w)]
    if not len(w) or lo is None or not span:
        return x
    m = float(w.min())
    y = m if x - m > STEP_REST_FLOOR * span else x
    return lo if (y - lo) / span <= STEP_REST_FLOOR else y


def _is_pressure(r, label):
    """Is this channel a pressure? Its unit says so (MPa, kPa, psi), or failing
    that its name."""
    u = str((r.get("units") or {}).get(label) or "").lower()
    if u in ("mpa", "kpa", "psi", "bar"):
        return True
    return "press" in str(label).lower()


# How close to its axis floor a curve's last (or first) reading has to sit
# for the stretch beyond it to be the pen resting there rather than the
# trace stopping in mid-air. gaps.FLOOR is 2%; a pressure bled down to a
# few hundred kPa on a 0..100 MPa axis reads a little higher than that.
STEP_REST_FLOOR = 0.05
# A rate or concentration gap longer than this with one end on the floor is
# filled along the floor rather than by a straight line (see _bridge_step_gaps)
STEP_FLOOR_GAP_S = 600


def _bridge_step_gaps(results, notes):
    """No broken stretches in a STEP curve.

    STEP graphs must not have broken links of data: "use interpolation or
    whatever else is necessary to make sure data doesn't drop off" (the brief,
    2026-10-06, after Carmine's "we lose a lot of data on the ends of the
    charts"). A STEP chart is a picture traced column by column, and a curve
    goes blank wherever its ink cannot be seen: under another curve painted
    over it, along the frame's bottom rule where a shut-in rate or a bled-off
    pressure rests, and through the near-vertical stroke of a shutdown, which
    anti-aliasing leaves too faint to classify. The chart draws an unbroken
    line through all of those.

    Per channel, using gaps.py's own classification:
      - a gap with a reading on both sides (mid-flight, resting at the floor,
        or on a channel whose axis was not read) is bridged by straight-line
        interpolation between the two readings;
      - before the first reading or after the last, the curve is carried as
        far as the chart has ink at all: to the first or last sample any curve
        on it carries. The empty margin a plotter leaves after the data stays
        empty, because nothing is drawn there. A curve that rests on the axis
        floor is carried along it. One whose first or last reading is in
        mid-air met a near-vertical stroke the tracer could not see: before
        its first reading it was on the floor; after its last, a pressure
        holds that reading (it shuts in, it does not fall to zero) and a rate
        or a concentration goes to the floor;
      - a stretch pinned at full scale stays blank: the curve is off the top
        of its axis, and the client asked for that to come back blank, not as
        a flat line at the axis maximum (#97).
    Every filled sample is marked deduced, so the Lab draws it as supplied
    rather than read and Isolate Interpolation finds it, and the file says how
    much was filled.
    """
    import numpy as np
    filled_n, filled_s, charts, ends_n = 0, 0.0, 0, 0
    for r in results:
        held = r.pop("held_ends", None) or {}  # step1's word, read here only
        tops = r.pop("off_top", None) or {}    # likewise
        if r.get("type") != "series" or not str(r.get("source") or "").startswith("STEP"):
            continue
        data = r.get("data") or {}
        if not data:
            continue
        smp = r.get("samples")
        n = 0 if smp is None else len(smp)      # an array: never `or []` it
        if not n:
            continue
        sec = _sample_sec(r)
        ends = []
        for v in data.values():
            a = np.asarray(v, float)
            fin = np.flatnonzero(np.isfinite(a))
            if len(fin):
                ends.append((int(fin[0]), int(fin[-1])))
        if not ends:
            continue
        first_any = min(e[0] for e in ends)
        last_any = max(e[1] for e in ends)
        ded = r.setdefault("deduced", {})
        touched = False
        read = {k: np.asarray(v, float) for k, v in data.items()}   # as read, before any fill

        def others_rest(label, a, b):
            """Do the chart's other rates and concentrations lie on their
            floors through samples a..b? Most of their readings there, and
            at least one of them read across most of it."""
            on = seen = 0
            for k, v in read.items():
                if k == label or len(v) != n or _is_pressure(r, k):
                    continue
                ax = _axis_of(r, k)
                if not ax or max(ax) <= min(ax):
                    continue
                w = v[a:b + 1]
                w = w[np.isfinite(w)]
                if len(w) < 0.5 * (b - a + 1):
                    continue
                seen += len(w)
                on += int(((w - min(ax)) / (max(ax) - min(ax)) <= STEP_REST_FLOOR).sum())
            return seen > 0 and on >= 0.8 * seen
        for label in list(data.keys()):
            vals = np.asarray(data[label], float).copy()
            if len(vals) != n:
                continue
            axis = _axis_of(r, label)
            runs = gaps.find_gaps(list(vals), axis)
            mark = np.zeros(n, bool)
            lo = min(axis) if axis else None
            span = (max(axis) - min(axis)) if axis else None
            def resting(x):
                return (axis is not None and span and span > 0
                        and (x - lo) / span <= STEP_REST_FLOOR)
            off = np.zeros(n, bool)
            for i0, i1 in tops.get(label) or ():
                off[max(0, int(i0)):max(0, int(i1) + 1)] = True
            for g in runs:
                a, b = g["start"], g["end"]
                if off[a:b + 1].any():
                    # off the top of its axis: blank, as the client asked
                    # (#97). The readings either side are the climb out and
                    # the fall back, and a line between them is a number
                    # the chart never drew.
                    continue
                if g["kind"] in (gaps.MISSING, gaps.AT_FLOOR, gaps.UNKNOWN):
                    x0, x1 = g["before"], g["after"]
                    if gaps.is_missing(x0) or gaps.is_missing(x1):
                        continue
                    k = np.arange(1, g["n"] + 1) / (g["n"] + 1.0)
                    vals[a:b + 1] = x0 + (x1 - x0) * k
                    # A rate or a concentration out of sight for more than
                    # STEP_FLOOR_GAP_S with one end on the floor was on the
                    # floor, under the frame's bottom rule: it does not slide
                    # down a straight line for an hour. 00244 p82 opens on the
                    # last stage's Btm Prop Conc falling to the floor and picks
                    # up an hour later, and the straight line between drew the
                    # big X Carmine flagged (#816), down from 376 kg/m3 to the
                    # floor across 18:25. The step goes at the end that is off
                    # the floor; a pressure keeps the line.
                    if (g["n"] * sec > STEP_FLOOR_GAP_S and lo is not None
                            and not _is_pressure(r, label)
                            and (resting(x0) != resting(x1))):
                        vals[a:b + 1] = lo
                    # ...and so was one whose both ends are in mid-air, when
                    # the chart's other rates and concentrations lie on the
                    # floor through the gap: the job was shut down, and the
                    # curve went down and came back up on strokes too steep
                    # to trace. 00183 chart 31's SSI-3 Conc left the page at
                    # 0.75 L/m3 at 922 min and came back at 0.3 at 976, with
                    # every other additive on the floor between, and the
                    # line drew a 54-minute slope the page does not have.
                    elif (g["n"] * sec > STEP_FLOOR_GAP_S and lo is not None
                            and not _is_pressure(r, label)
                            and not resting(x0) and not resting(x1)
                            and others_rest(label, a, b)):
                        vals[a:b + 1] = lo
                    mark[a:b + 1] = True
                elif g["kind"] == gaps.TRAIL:
                    # After the last reading, to where the chart's ink ends.
                    # A curve resting on the floor stays there. One that stops
                    # in mid-air is either still there under another pen —
                    # the page keeps that height inked, and step1 says how far
                    # (held_ends) — or it went down on a near-vertical stroke
                    # too faint to trace and lies under the frame's bottom
                    # rule. 00108 p282: the orange Chem Conc stops at 0.1 at
                    # 01:05 and the pale yellow Bio Conc covers it at 0.1 to
                    # 02:40, so it holds there. 50029 p154: the rate's last
                    # reading is 6.6, nothing is left at that height, and the
                    # page draws it straight down to 0.
                    stop = min(b, last_any)
                    if stop >= a:
                        x = g["before"]
                        if resting(x) or lo is None:
                            vals[a:stop + 1] = x
                        else:
                            k = (held.get(label) or {}).get("trail")
                            k = a - 1 if k is None else min(int(k), stop)
                            vals[a:k + 1] = x
                            vals[k + 1:stop + 1] = (_shut_in(vals, a, x, lo, span, sec)
                                                    if _is_pressure(r, label) else lo)
                            ends_n += 1
                        mark[a:stop + 1] = True
                elif g["kind"] == gaps.LEAD:
                    # Before the first reading, from where the chart's ink
                    # starts. Held under another pen where the page keeps its
                    # height inked (00108 p291: the green Prop Conc's first
                    # steps lie under the orange Btm Prop Conc), and otherwise
                    # risen on a near-vertical stroke from rest on the floor
                    # — 50029 p154's pressure is on the floor from 23:16 and
                    # its first traced reading is 40.6 MPa at 82 s.
                    start = max(a, first_any)
                    if b >= start:
                        x = g["after"]
                        if resting(x) or lo is None:
                            vals[start:b + 1] = x
                        else:
                            k = (held.get(label) or {}).get("lead")
                            k = b + 1 if k is None else max(int(k), start)
                            vals[k:b + 1] = x
                            vals[start:k] = lo
                            ends_n += 1
                        mark[start:b + 1] = True
            if mark.any():
                data[label] = vals
                old = ded.get(label)
                if old is not None:
                    om = np.asarray(old, bool)
                    if len(om) == n:
                        mark = mark | om
                ded[label] = mark
                filled_n += int(mark.sum())
                filled_s += float(mark.sum()) * sec
                touched = True
        charts += touched
    if charts:
        notes.append(
            f"{charts} STEP chart(s) bridged where the curve's ink could not be "
            f"seen — under another curve, along the frame's floor, or through a "
            f"near-vertical shutdown — {filled_s / 60:.0f} min in all, filled by "
            f"interpolation between the readings either side, or along the floor "
            f"where the curve rests there; marked as deduced, not read"
            + (f". {ends_n} curve end(s) that stopped or started in mid-air were "
               f"carried to the chart's ink: held at that reading as far as the "
               f"page keeps that height inked under another pen, and beyond it "
               f"from or to the floor (a pressure to its shut-in level)"
               if ends_n else ""))


def _trican_continuous(results, notes):
    """Drop a Trican CONTINUOUS chart when the stage charts already carry
    every minute of it.

    00041 closes with six "CONTINUOUS PRESSURES, RATES, AND CONCENTRATIONS"
    pages: the whole job re-plotted end to end — 18.5 h and 12 h for stages
    1-30 at 65 s per pixel, then stages 31-34 again one each. They carry no
    stage number, so they exported as six nameless stages with no clock,
    and FracView laid all 33 hours of them after stage 34. Every minute of
    them is on a stage chart at eight times the resolution.

    Clocked from its own axis and dated from the stage whose start it
    matches, a continuous chart that the stage windows cover is dropped and
    said so. One that covers minutes no stage chart has — or that could not
    be clocked — stays, because then it is the only copy.
    """
    tri = [r for r in results if r.get("type") == "series"
           and str(r.get("source") or "").startswith("Trican")]
    cont = [r for r in tri if r["meta"].get("continuous")]
    if not cont:
        return
    stages = _stage_windows(tri)
    dropped, kept, spliced = [], [], []
    for r in cont:
        md = r["meta"]
        why = None
        if not md.get("clock_chart") or not stages:
            why = "no clock could be read for it"
        else:
            cs = _secs(md["start_time"])
            near = min(stages, key=lambda s: abs(
                (cs - _secs(s[2]["start_time"]) + 43200) % 86400 - 43200))
            gap = abs((cs - _secs(near[2]["start_time"]) + 43200) % 86400 - 43200)
            # Half an hour was far too tight, and it is the wrong quantity.
            #
            # What this bound protects is _nearest_date, which picks between
            # yesterday, today and tomorrow — so it only becomes ambiguous
            # as the gap approaches TWELVE hours, not thirty minutes. And a
            # whole-job re-plot legitimately opens hours before stage 1:
            # 00218's CONTINUOUS page starts at 20:32 and its first stage
            # chart opens at 23:46, 3.2 h later. Under the old bound it could
            # not be dated, so it could not be measured against the stages,
            # so it was kept — and it arrived in the list as a nameless last
            # stage carrying the entire 19.7 h job, 70,800 rows of it.
            if gap > CONTINUOUS_DATE_S or not near[2].get("date"):
                why = (f"no stage chart opens within "
                       f"{CONTINUOUS_DATE_S / 3600:.0f} h of it, so it has no day")
            else:
                md["date"] = _nearest_date(near[2]["date"],
                                           _secs(near[2]["start_time"]), cs)
                t0 = _abs_start(r)
                t1 = t0 + timedelta(seconds=len(r["samples"]) * _sample_sec(r))
                # The minutes at either END of this chart that no stage
                # chart carries belong to the stage they run into: give them
                # to it rather than keeping the whole overview for their
                # sake. Done before the coverage test, because doing it is
                # what makes the overview droppable — and it is the only way
                # those minutes reach the CSV at all, since the stage's own
                # page does not plot them (see _splice_continuous_edge).
                # The FRONT of the chart only, and only as far back as the
                # stage's own sheet says the stage began.
                #
                # The sheet is the only statement of a stage's real extent,
                # and without it a splice is a guess. Minutes running past
                # the LAST stage have no such evidence — that is the job
                # winding down and belongs to no stage — so they keep the
                # overview instead, which is what they did before.
                secs = (_sheet_head_gap(t0, first_of(stages))
                        if CONTINUOUS_SPLICE else 0.0)
                target = first_of(stages)
                if secs > CONTINUOUS_JOIN_S and target is not None:
                    got = _splice_continuous_edge(r, target, True, secs, notes)
                    if got:
                        spliced.append((r["page"],
                                        target["meta"].get("stage") or "?",
                                        got, True))
                if spliced:
                    stages = _stage_windows(tri)
                    t0 = _abs_start(r)
                covered, cursor = 0.0, t0
                for a, b, _m, _r in stages:
                    a, b = max(a, cursor), min(b, t1)
                    if b > a:
                        covered += (b - a).total_seconds()
                        cursor = b
                frac = covered / max(1.0, (t1 - t0).total_seconds())
                if frac >= 0.9:
                    dropped.append(r)
                else:
                    miss = ((t1 - t0).total_seconds() - covered) / 60.0
                    why = f"{miss:.0f} min of it are on no stage chart"
        # Kept or not, it is NEVER a stage.
        #
        # This used to stay in the results when its coverage could not be
        # PROVEN — no clock on it, or minutes on no stage chart — on the
        # reasoning that it might be the only copy. In practice it arrives as
        # a nameless stage carrying the whole job: 1,180 min and 70,800 rows
        # on 00218, against real stages of 25-105 min, and its trace is the
        # coarse one (a pixel is about a minute there, so its proppant peaks
        # at 1240 kg/m3 where the stage charts say 170). Three releases tried
        # to hold it back in the client and it kept coming through, because a
        # client-side rule has to be right in four places and stay unstale in
        # the browser (#690).
        #
        # So it is dropped here, once, where nothing downstream can miss it.
        # What it covered that no stage chart does is said in the notes rather
        # than shipped as a stage nobody asked for.
        # By identity: a chart is a dict of sample arrays, and `in` would
        # compare two of them by value, which numpy refuses (#777-#779).
        if not any(r is d for d in dropped):
            dropped.append(r)
        if why:
            kept.append((r["page"], why))
    for pg, st, mins, at_front in spliced:
        notes.append(
            f"stage {st}: {mins:.0f} min added to its "
            f"{'start' if at_front else 'end'} from the CONTINUOUS chart on "
            f"p{pg} — the stage ran longer than its own chart plots, and that "
            f"page is the only one carrying those minutes. They are drawn at "
            f"about a minute per pixel there, so they are coarser than the "
            f"rest of the stage")
    if dropped:
        # by identity, for the same reason as above: list.remove compares
        # by value until it meets the chart itself
        gone = {id(r) for r in dropped}
        results[:] = [x for x in results if id(x) not in gone]
        # The ones whose coverage we could prove. The rest get a line of their
        # own below saying what they alone carried, so saying "every minute is
        # on a stage chart" for those too would be false.
        said = {pg for pg, _why in kept}
        plain = [r for r in dropped if r["page"] not in said]
        if plain:
            pages = ", ".join(f"p{r['page']}" for r in plain)
            notes.append(f"{len(plain)} CONTINUOUS chart(s) not exported ({pages}): "
                         f"the same job re-plotted end to end, and every minute of "
                         f"them is on a stage chart at higher resolution")
    for pg, why in kept:
        notes.append(
            f"p{pg}: CONTINUOUS chart not exported — the whole job re-plotted "
            f"end to end with no stage number, drawn at about a minute per "
            f"pixel. It is not a stage, so it is not in the list or the CSV "
            f"({why}; the stage charts carry those minutes at far higher "
            f"resolution, where they carry them at all)")


# How far a CONTINUOUS chart's clock may sit from the nearest stage chart's
# and still be dated from it. The real limit is the 12-hour fold _nearest_date
# resolves; six hours is comfortably inside it and covers a whole-job re-plot
# that opens before the first stage.
CONTINUOUS_DATE_S = 6 * 3600.0
# Minutes of a CONTINUOUS chart that sit outside every stage window, and are
# therefore the only copy of themselves, may be spliced onto the stage they
# run into. Wider than a stage's own slack and far narrower than idle time
# between stages, which belongs to no stage and must not be handed to one.
CONTINUOUS_JOIN_S = 120.0
# ...and whether to do it at all. OFF.
#
# Shipped in v1.11.7 and pulled in v1.11.11 at Chris's call. The reasoning
# was sound and the measurement held — 00218's stage 1 sheet reads 20:31 ->
# 01:28, 296.8 min, and its chart page plots elapsed 195 -> 302, so 194
# minutes of that stage are printed on no stage page. But a stage that opens
# 194 minutes before it does anything is not the stage an operator means when
# he says "stage 1", and moving the cutoff there read as a regression against
# a chart he had already agreed was right.
#
# The phantom last stage this was also solving is handled in the Lab instead
# (v1.11.8): a CONTINUOUS chart is held out of the stage list and the CSV
# whether or not the pipeline can prove coverage, which does not need the
# splice and does not move anyone's cutoff. Flip this True to get it back;
# the tests cover both paths.
CONTINUOUS_SPLICE = False

HANDOVER_MIN_S = 30.0      # shorter than this is clock rounding, not a tail
HANDOVER_TOL = 0.05        # of the channel's own range over the stage
HANDOVER_SEARCH_S = 900.0  # how far a start filed to the minute may sit from the window
HANDOVER_SELF_S = 60.0     # and one the chart printed itself: the label's own precision
HANDOVER_K = 900           # samples of B's head compared when searching for the lag
HANDOVER_DUP_FRAC = 0.8    # of A re-plotted by B: a reprint of A, not a hand-over


def _lag_scores(a, b, offs, K):
    """A[off:off+K] against B[:K] for every off in `offs` -> (channels
    compared, channels agreeing, mean gap as a fraction of range), one
    entry per off.

    One vectorised pass per channel over a sliding window of A, so a
    fifteen-minute search at one-second lags costs milliseconds and not
    the twenty seconds a loop of scores did. A channel says nothing at an
    off where fewer than ten samples are finite on both sides, and nothing
    at all when it is flat over the stage.
    """
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view
    offs = np.asarray(list(offs), int)
    L = len(offs)
    compared = np.zeros(L, int)
    agreed = np.zeros(L, int)
    gapsum = np.zeros(L, float)
    for label, va in a["data"].items():
        vb = b["data"].get(label)
        if vb is None:
            continue
        xa = np.asarray(va, float)
        xb = np.asarray(vb, float)[:K]
        if len(xa) < K or len(xb) < K:
            continue
        fin = xa[np.isfinite(xa)]
        scale = float(fin.max() - fin.min()) if fin.size else 0.0
        if scale <= 0:
            continue
        valid = (offs >= 0) & (offs <= len(xa) - K)
        if not valid.any():
            continue
        W = sliding_window_view(xa, K)[offs[valid]]
        D = np.abs(W - xb[None, :])
        cnt = np.isfinite(D).sum(axis=1)
        g = np.nansum(D, axis=1) / np.maximum(cnt, 1) / scale
        ok = cnt >= 10
        compared[valid] += ok
        agreed[valid] += ok & (g <= HANDOVER_TOL)
        gapsum[valid] += np.where(ok, g, 0.0)
    return compared, agreed, gapsum / np.maximum(compared, 1)


# How far past the proposed cut a stage is still pumping, so the hand-over
# does not take the stage's own ending away from it.
STAGE_END_RATE = 0.5       # of the stage's working rate: below this it has stopped
STAGE_END_TAIL_S = 90.0    # kept after it stops, so the shutdown itself stays


def _still_pumping_after(a, off, sec):
    """Where stage A actually ENDS, when the proposed cut lands while it is
    still pumping -> a new cut index, or `off` unchanged.

    `_hand_over_tails` assumes chart A runs on PAST the next stage's start, so
    it cuts A where B's window opens. On Trican the relationship is the other
    way round: chart B opens ~11 min BEFORE stage B starts and re-plots the
    END of stage A as its lead-in. Both arrangements correlate identically
    over the overlap — the samples are the same samples — so the correlation
    cannot tell them apart. The DATA can.

    Measured on 00218, all 27 trimmed stages: the handed-over region begins
    at exactly the proppant concentration the stage was cut at (143, 243,
    294, 344 kg/m3 …) and falls to 0, with pressure going ~60 -> ~27 MPa and
    rate to 2. Stage 1 was cut at 96.0 min in the middle of 142 kg/m3 slurry;
    its flush ran to 101, it pumped to 103, and it shut down at 104.1. All of
    that was being filed under stage 2.

    A stage never STARTS at 344 kg/m3 and ramps down to zero. That is a
    tail-in, a flush and a shutdown, and it belongs to the stage being cut.

    So: if A is still pumping at `off`, carry the cut forward to where it
    stops, plus enough to keep the shutdown with it.
    """
    import numpy as np

    def pick(*want):
        for label, v in (a.get("data") or {}).items():
            low = str(label).lower()
            if all(w in low for w in want):
                return np.asarray(v, float)
        return None

    rate = pick("rate")
    if rate is None or not (0 < off < len(rate)):
        return off
    fin = rate[np.isfinite(rate)]
    if fin.size < 60:
        return off
    work = float(np.quantile(fin, 0.85))
    if work <= 0:
        return off
    live = np.isfinite(rate) & (rate > STAGE_END_RATE * work)

    # Is the cut landing INSIDE a treatment, or between two of them?
    #
    # Pumping after the cut is not enough on its own: a chart that really
    # does run past the next stage's start shows that stage pumping, and
    # carrying the cut forward there would swallow the next stage whole.
    # What separates the two is PROPPANT. A stage is cut mid-treatment at
    # 143, 243, 344 kg/m3 and ramps DOWN to zero through its flush; a stage
    # that is starting carries pad, at zero, and ramps UP. So the tail is
    # only claimed back when the stage is still carrying proppant where the
    # cut falls.
    # ...anywhere in the pipe: the WELLHEAD conc of a stage being flushed is
    # already 0 while the downhole one still carries the last of its sand
    # (Trican's DH, STEP's Btm). Read off the wellhead pen alone, a Trican
    # stage cut during its flush was taken for the next one starting, and
    # once layout A's floor read 0 rather than 1.4% of the axis, those
    # stages lost their flush and shutdown to the next stage. So the most
    # any proppant conc shows, sample by sample.
    concs = [np.asarray(v, float) for label, v in (a.get("data") or {}).items()
             if "conc" in str(label).lower()
             and any(w in str(label).lower() for w in ("prop", "sand"))
             and len(v) == len(rate)]
    if not concs:
        return off                  # no evidence either way: leave the cut alone
    with np.errstate(all="ignore"):
        conc = np.nanmax(np.vstack(concs), axis=0) if len(concs) > 1 else concs[0]
    cfin = conc[np.isfinite(conc)]
    if cfin.size < 60 or float(cfin.max()) <= 0:
        return off
    here = conc[max(0, off - 30):off + 30]
    here = here[np.isfinite(here)]
    if here.size == 0 or float(here.max()) <= 0.1 * float(cfin.max()):
        return off                  # pad, or already flushed: B really starts here

    # The end of the run of pumping the cut falls in — not the last pumping
    # anywhere in A, which on a chart carrying two treatments would be the
    # wrong one.
    if not live[off:].any():
        return off
    stop = off
    while stop < len(live) and (live[stop] or
                                live[stop:stop + int(round(60.0 / sec))].any()):
        stop += 1
    if stop <= off:
        return off
    return min(len(rate), stop + int(round(STAGE_END_TAIL_S / sec)))


# How far the hand-over may move a chart that was placed from a filed start
# (one that printed no clock of its own) — measured, not chosen.
#
# 1,489 STEP charts in 00196-00245 print their own wall clock beside a Daily
# Stage Summary that files the same stage's start. Their windows open from
# 35 min before the filed start to 21 min after it (2nd-98th percentile,
# median 2.7 min before), within 30 min of it on 94% — and NOT ONE of 1,442
# opens at or after the next stage's filed start. 00180's run of drifting
# charts, the case the search follows the drift for, peaks at 1,179 s.
#
# Without a bound the drift-following compounded: on 00184 every pair settled
# a few minutes later than the last, 40 charts moved by up to 4,697 s, and
# stage 12's surface chart opened at 19:07:51 — after stage 13's filed 18:38
# and 78 min away from its own chemical chart on the same page.
HANDOVER_DRIFT_S = 1800.0


def _stage_number(r):
    m = re.match(r"\s*(\d+)", str(r["meta"].get("stage") or ""))
    return int(m.group(1)) if m else None


def _next_stage_opens(per):
    """{id(chart): the reader's start of the next-numbered stage} for every
    chart whose stage number has a later one placed on the clock.

    A chart of stage N re-plots stage N-1's tail and N's own treatment; it
    never opens after stage N+1 has started (0 of 1,442 clocked STEP charts
    do). The next stage's start is the median of where the reader put its
    charts — one misprinted chart among them (00197 p52 prints stage 15's
    window under stage 19) cannot drag the bound with it. A next stage that
    starts BEFORE this chart was placed says the filed times themselves are
    out of order, and then it bounds nothing.
    """
    starts = {}
    for items in per.values():
        for t0, r in items:
            k = _stage_number(r)
            if k is not None:
                starts.setdefault(k, []).append(t0)
    keys = sorted(starts)
    nxt = {k: sorted(starts[j])[(len(starts[j]) - 1) // 2]
           for k, j in zip(keys, keys[1:])}
    out = {}
    for items in per.values():
        for t0, r in items:
            k = _stage_number(r)
            if k in nxt and nxt[k] > t0:
                out[id(r)] = nxt[k]
    return out


def _handover_bounds(b, placed, opens_by):
    """(earliest, latest) start the hand-over may give chart B: within
    HANDOVER_DRIFT_S of where the reader placed it, and opening before the
    next stage does. A chart that printed its own clock is bounded by its
    search reach already (HANDOVER_SELF_S), so only the next stage applies."""
    lo = placed - timedelta(seconds=HANDOVER_DRIFT_S)
    hi = placed + timedelta(seconds=HANDOVER_DRIFT_S)
    if b["meta"].get("clock_chart"):
        lo, hi = datetime.min, datetime.max
    if opens_by is not None:
        hi = min(hi, opens_by - timedelta(seconds=1))
    return lo, hi


# How close to where the printed axes put B its samples must line up. The
# axis origin is read off labels to a fraction of a minute, but the reader's
# time scale runs a few percent off the printed one: over 00184's 26 pairs
# that overlap enough to compare, the samples line up 78-352 s past the axes'
# offset, 2.7-3.5% of it, and nowhere else within an hour (gap 0.3-1.8% of
# range at the match).
HANDOVER_AXIS_S = 60.0
HANDOVER_AXIS_FRAC = 0.05
HANDOVER_AXIS_MIN_S = 60.0   # less overlap than this is not compared: the axes decide
# Two charts on one acquisition clock can disagree with their filed spacing by
# no more than both windows' freedom (HANDOVER_DRIFT_S each way) and the few
# minutes a pair's elapsed clock gains on the filed one. Further apart, the
# clock restarted between them and happened to read higher: 00208 p60 reads
# 34.6 and p61 69.4, 35 min apart, for stages filed 127 min apart (14:25 and
# 16:32), and linked they put stage 40 at the bound, 30 min early, on a
# match in the idle minutes between treatments.
HANDOVER_AXIS_LINK_S = 2 * HANDOVER_DRIFT_S + 600.0


def _axis_offset(a, b, sec, filed_gap=None):
    """Where B's window opens in A's samples by their printed elapsed-minute
    axes -> sample index, or None when they share no axis.

    STEP's tiled 2017 books plot "Time (min)" on an acquisition clock that
    runs through a whole day's stages (00184 p32 reads 280-362, p33 355-407)
    and restarts between job files. Two charts on the same clock say exactly
    where one opens against the other; the drift-following search only
    guesses it, and on 00184 guessed past its reach on every pair whose
    windows open far from their filed starts (stage 21's opens 36 min before
    its treatment, 22's 4 min before). A restarted clock reads lower and
    links nothing. B may open after A's window closes: that places B but
    cuts nothing.
    """
    xa, xb = a.get("axis_t0_s"), b.get("axis_t0_s")
    if xa is None or xb is None:
        return None
    d = (xb - xa) / sec
    if d < 60.0 / sec:
        return None
    if filed_gap is not None and abs(d * sec - filed_gap) > HANDOVER_AXIS_LINK_S:
        return None
    return int(round(d))


def _axis_lag(a, b, ax, sec, keep):
    """The pair's best tuple where the axes put B -> (ok, frac, -gap, off,
    k, compared), refined against the samples where the two overlap by
    enough to compare. Where they barely overlap, or plot no pen in
    common, the axes alone place B (compared 0); where the samples
    contradict the axes the pair disagrees, as any other does."""
    import numpy as np
    n_a, n_b = len(a["samples"]), len(b["samples"])
    r = int((HANDOVER_AXIS_S + HANDOVER_AXIS_FRAC * ax * sec) / sec)
    K = min(n_b, n_a - (ax + r), HANDOVER_K)
    lo = max(keep, ax - r)
    if K >= int(HANDOVER_AXIS_MIN_S / sec) and ax + r >= lo:
        offs = np.arange(lo, ax + r + 1)
        c, g, gp = _lag_scores(a, b, offs, K)
        if (c > 0).any():
            ok = (c > 0) & (g * 3 >= c * 2)
            if not ok.any():
                return (False, 0.0, 0.0, ax, 0, int(c.max()))
            frac = np.where(c > 0, g / np.maximum(c, 1), 0.0)
            order = np.lexsort((-np.abs(offs - ax), -gp, frac))   # last key major
            i = next(j for j in order[::-1] if ok[j])
            return (True, frac[i], -gp[i], int(offs[i]),
                    min(n_a - int(offs[i]), n_b), int(c[i]))
    return (True, 1.0, 0.0, ax, max(0, min(n_a - ax, n_b)), 0)


# How much wider than the stage's other plot a plot's printed window must
# run, at either end, before the extra is another stage's: a frame drawn a
# few minutes wide is not.
WIDE_PLOT_S = 300.0


def _trim_wide_plots(per, placed, notes):
    """Cut a STEP plot back to its page's window where the page prints it on
    a wider one, and the extra minutes are printed on the neighbouring
    stages' own pages.

    Both plots of a page are put on the clock at the stage's filed start,
    sample 0 to sample 0 — right when they print one window. Not always:

      00208 p29 (stage 8): surface 619-687 min, chemical 535-725 — three
            stages' chemistry under one title. Placed at stage 8's start, the
            chemical plot ran 190 min, 131 past stage 9's start, and was
            "disagree, kept as printed": the Lab flagged stage 9.
      00184 p46 (stage 26): surface 635-805, chemical 660-805 — the surface
            plot opens on stage 25's last 25 min ("Zone 25" is marked on it).
      00247 p114 (stage 46): Offset Analysis 858-1066, Treatment 959-1063.

    Read correctly, each of these is a window the report chose to print;
    what is wrong is putting both plots' sample 0 at one instant. The extra
    minutes are trimmed only where another chart of the same kind, of
    another stage, covers them on the same clock — those are its minutes,
    exported there — so nothing printed only once is dropped. Only the
    stages either side are looked at.
    """
    by_window, by_source = {}, {}
    for src, items in per.items():
        for _t0, r in items:
            if r.get("axis_t0_s") is None or r["meta"].get("clock_chart"):
                continue
            st = str(r["meta"].get("stage") or "")
            if st:
                by_window.setdefault((st, placed[id(r)]), []).append(r)
                by_source.setdefault(src, []).append(r)

    def span(r):
        return r["axis_t0_s"], r["axis_t0_s"] + len(r["samples"]) * _sample_sec(r)

    def covered(r, lo, hi, step):
        # by the stage before (step -1) or after (+1) — an axis restarts
        # between job files, so a chart of another run can read the same
        # minutes (00248 p131's 83-103 min are stage 1's on p23, a day off)
        tol = 120.0
        n = _stage_number(r)
        if n is None:
            return None
        for o in by_source.get(str(r.get("source") or ""), ()):
            if _stage_number(o) != n + step:
                continue
            a, b = span(o)
            if a <= lo + tol and b >= hi - tol:
                return o
        return None

    trimmed = []
    for plots in by_window.values():
        if len(plots) < 2:
            continue
        # the page's window: the narrowest plot on it
        ref = min(plots, key=lambda r: span(r)[1] - span(r)[0])
        r0, r1 = span(ref)
        for r in plots:
            if r is ref:
                continue
            a, b = span(r)
            if a > r0 + 60.0 or b < r1 - 60.0:
                continue                # not a wider window round the page's
            sec = _sample_sec(r)
            head = int(round((r0 - a) / sec)) if r0 - a > WIDE_PLOT_S else 0
            tail = int(round((b - r1) / sec)) if b - r1 > WIDE_PLOT_S else 0
            ob = covered(r, a, r0, -1) if head else None
            oa = covered(r, r1, b, +1) if tail else None
            head = head if ob is not None else 0
            tail = tail if oa is not None else 0
            if not head and not tail:
                continue
            n = len(r["samples"])
            keep = slice(head, n - tail)
            r["samples"] = r["samples"][keep] - r["samples"][head]
            r["data"] = {l: v[keep] for l, v in r["data"].items()}
            r["axis_t0_s"] += head * sec
            md = r["meta"]
            md["duration_min"] = len(r["samples"]) * sec / 60.0
            said = []
            if head:
                said.append(f"its first {head * sec / 60:.1f} min (stage "
                            f"{ob['meta'].get('stage')}'s, printed on p{ob.get('page')})")
            if tail:
                said.append(f"its last {tail * sec / 60:.1f} min (stage "
                            f"{oa['meta'].get('stage')}'s, printed on p{oa.get('page')})")
            md.setdefault("warnings", []).append(
                f"printed on a wider window than this page's other plot "
                f"(axis {a / 60:.0f}-{b / 60:.0f} min against "
                f"{r0 / 60:.0f}-{r1 / 60:.0f}), so " + " and ".join(said)
                + " are not exported here; the stage keeps the page's window")
            trimmed.append(f"p{r.get('page')} stage {md.get('stage')}")
    if trimmed:
        notes.append(f"{len(trimmed)} STEP plot(s) printed on a wider window "
                     f"than the other plot of their page, trimmed to the "
                     f"page's window where the neighbouring stages' own pages "
                     f"print the rest: " + ", ".join(trimmed[:8])
                     + (", …" if len(trimmed) > 8 else ""))


def _page_siblings(items):
    """{id(chart): [entries of the other charts on its page's time axis]}.

    A STEP page draws two plots on one window, and 00185 prints two pages
    per stage (Treatment + Chemical, then Offset + DGB) on the SAME window —
    four plots of one stage, two in each source. They are the same minutes
    to the second: same stage, same start as placed, and the same printed
    axis origin where they print one. They are not each other's hand-over
    (a stage cannot re-plot itself) and they move and cut as one.
    """
    by_page = {}
    for entry in items:
        t0, r = entry
        stage = str(r["meta"].get("stage") or "")
        if stage:
            by_page.setdefault((stage, t0), []).append(entry)
    out = {}
    for grp in by_page.values():
        for e in grp:
            # the axis origin is read per plot, to a fraction of a minute
            # (00185 p62 418.3, p63 419.0): within a minute is one axis
            xe = e[1].get("axis_t0_s")
            same = [o for o in grp if o is not e and (
                (xe is None and o[1].get("axis_t0_s") is None) or
                (xe is not None and o[1].get("axis_t0_s") is not None and
                 abs(o[1]["axis_t0_s"] - xe) <= 60.0))]
            if same:
                out[id(e[1])] = same
    return out


def _handover_partner(chain, b, sibs=None):
    """The chart B continues: the latest one before it in its source that is
    not another plot of B's own page -> [start, chart], or None.

    Paired with the chart just before it, 00185's stage 3 Treatment chart
    met stage 2's Offset chart, stage 2's Treatment chart met nothing, ran
    30 min past stage 3's filed start, and the Lab flagged stage 3. The
    plots of one page are one window (_page_siblings): B pairs with the last
    chart before that window, and whatever A's page holds is cut with A.
    Where a source has one plot per page — every other provider — that is
    the chart just before, as it always was.
    """
    mine = (sibs or {}).get(id(b), ())
    for entry in reversed(chain):
        if not any(entry is m for m in mine):
            break
    else:
        return None
    # ...and of that page's plots, the one drawn with B's pens. 00246's
    # Offset Analysis plot carries a "Surface Pressure" too, but on its own
    # axis, and it never lines up with the Treatment plot's (gap 20-60% of
    # range at the axes' offset), so stage 3's Treatment plot paired with
    # stage 2's Offset plot disagreed and neither was placed.
    pens = set(b.get("data") or ())
    cands = [entry] + [e for e in (sibs or {}).get(id(entry[1]), ())
                       if any(e is c for c in chain)]
    return max(cands, key=lambda e: len(pens & set(e[1].get("data") or ())))


def _align_page_plots(per, placed, axis0, by_samples, cut_by_samples,
                      moved, trimmed, differ, pumped=()):
    """The plots of one STEP page share one time axis, across sources: where
    one was placed by its samples and another was not, the other follows.

    _hand_over_tails pairs charts within a source, so a page's surface and
    chemical plots are placed by two chains. On 00186 the chemical chains
    never line up (the additive pens are read too noisily to agree within 5%
    at any lag: gap 10-25% of range at the axis offset) while the surface
    plots on the same pages match to 0.3-1%; the surface chain moved and
    cut, the chemical one was left as filed, and each stage's two plots sat
    up to 43 min apart. A page is the stage, the page number, where the
    reader put it, and the axis origin it prints (within a minute). The one
    that follows takes the leader's window, gives up the same lead-in, and
    is cut where the leader hands over.

    The evidence is weighed by kind before it is counted: a surface plot
    its own samples placed leads the page whatever number of pens a chemical
    plot compared. Once 00184's chemical plots read their five pens they
    outnumbered the surface plots' four; stage 9's chemical chain settled on
    a lag 21 min from the surface chain's, led the page, and moved stage 9's
    surface plot back over stage 8 — four timing flags the file never had.
    And a plot whose own cut was carried to where its pumping stops
    (`pumped`, see _still_pumping_after) is cut by no other: 00184 p24's
    surface chain kept 9.7 min of stage 4's pumping that a chemical plot's
    cut would have exported under neither stage.
    """
    def weight(r, table):
        n = table.get(id(r), 0)
        return (n >= 1 and "chemical" not in str(r.get("source") or ""), n)

    pages = {}
    for items in per.values():
        for entry in items:
            r = entry[1]
            if axis0.get(id(r)) is None or not str(r["meta"].get("stage") or ""):
                continue
            # not by page number: 00185 prints a stage's Treatment and
            # Offset Analysis pages on one window, two pages apart
            pages.setdefault((str(r["meta"]["stage"]), placed.get(id(r))),
                             []).append(r)
    def window(r):
        return _abs_start(r) - timedelta(seconds=r["axis_t0_s"] - axis0[id(r)])

    for plots in pages.values():
        if len(plots) < 2:
            continue
        # where the page's window opens: from the plot its samples placed
        lead = max(plots, key=lambda r: weight(r, by_samples))
        if by_samples.get(id(lead)):
            win = window(lead)
            t_lead = _abs_start(lead)
            for r in plots:
                # a plot placed by weaker evidence than the leader follows
                # it: samples (pens compared) beat the axes alone (0.5)
                if r is lead or weight(r, by_samples) >= weight(lead, by_samples) or \
                        abs(axis0[id(r)] - axis0[id(lead)]) > 60.0:
                    continue
                sec = _sample_sec(r)
                md = r["meta"]
                had = r["axis_t0_s"] - axis0[id(r)]      # lead-in already given up
                head = int(round(((t_lead - win).total_seconds() - had) / sec))
                if 0 < head < len(r["samples"]):
                    r["samples"] = r["samples"][head:] - r["samples"][head]
                    r["data"] = {l: v[head:] for l, v in r["data"].items()}
                    r["axis_t0_s"] += head * sec
                    had += head * sec
                    md["duration_min"] = len(r["samples"]) * sec / 60.0
                    md.setdefault("warnings", []).append(
                        f"the first {head * sec / 60:.1f} min of this chart are "
                        f"not exported: they re-plot the end of the stage "
                        f"before, which the other plot on this page gives up "
                        f"to it as well")
                t_new = win + timedelta(seconds=had)
                shift = int(round((t_new - _abs_start(r)).total_seconds()))
                if shift:
                    was = md.get("start_time")
                    md["start_time"] = t_new.strftime("%H:%M:%S")
                    md["date"] = t_new.date().isoformat()
                    md.setdefault("warnings", []).append(
                        f"start moved {shift:+d} s ({was[:8]} → {t_new:%H:%M:%S}) "
                        f"with the other plot on this page, which plots the "
                        f"same time axis and whose samples place it")
                    moved.append((md.get("stage") or "?", shift))
        # ...and where it hands over: from the plot its samples (or, failing
        # those, the printed axes) cut
        cutter = max(plots, key=lambda r: weight(r, cut_by_samples))
        if not cut_by_samples.get(id(cutter)) or cutter.get("handover") is None:
            continue
        end = _abs_start(cutter) + timedelta(
            seconds=len(cutter["samples"]) * _sample_sec(cutter))
        for r in plots:
            if r is cutter or weight(r, cut_by_samples) >= weight(cutter, cut_by_samples) or \
                    id(r) in pumped or \
                    abs((window(r) - window(cutter)).total_seconds()) > 60.0:
                continue
            sec = _sample_sec(r)
            md = r["meta"]
            o = int(round((end - _abs_start(r)).total_seconds() / sec))
            if not 0 < o < len(r["samples"]) or \
                    (len(r["samples"]) - o) * sec < HANDOVER_MIN_S:
                continue
            to = cutter["handover"]["to"]
            if r.get("handover") is None:
                r["handover"] = {"to": to, "samples": r["samples"][o:],
                                 "data": {l: v[o:] for l, v in r["data"].items()}}
            cut = (len(r["samples"]) - o) * sec
            r["samples"] = r["samples"][:o]
            r["data"] = {l: v[:o] for l, v in r["data"].items()}
            md["duration_min"] = o * sec / 60.0
            # its own pairing said "kept as printed"; it no longer is
            md["warnings"] = [w for w in md.get("warnings") or []
                              if "the two charts disagree there" not in w]
            differ[:] = [d for d in differ if d[3] != id(r)]
            md["warnings"].append(
                f"last {cut / 60:.1f} min not exported here: the chart runs on "
                f"into stage {to}, cut with the other plot on this page (the "
                f"same time axis), which hands over to it there")
            trimmed.append((md.get("stage") or "?", cut))


def _step_chart_reprints(results, notes):
    """Drop a STEP chart that is another stage's chart printed again.

    00270 prints stage 23's Chemical Analysis plot a second time under
    Treatment 22 (p60 and p62: the same values, the same 19:46:05 clock), and
    stage 24's Offset Analysis page a second time as stage 23's (p63 and p65,
    20:23:28). Filed under 22 and 23, each copy carried its clock into a stage
    it does not belong to, and the Lab said stages 23 and 24 "start before the
    stage before them finished" — a clock fault the user could not fix,
    because both stages' own starts were right (#848).

    The test is narrow on purpose. A copy is dropped only when all of these
    hold: it is the same data, value for value, as a chart filed under another
    stage; it is not the first chart of its own stage (so no stage loses its
    own chart); its own stage's first chart covers under a quarter of its
    window; and its twin's stage's first chart covers at least three quarters
    of the twin's. Not "wholly outside": this runs before the hand-over cut,
    so a first chart still carries the minute or two it re-plots of the next
    stage, and 00270's p60 copy overlaps stage 22 by 100 s. On the 92-file
    STEP batch the copies dropped cover 0-4% and their twins 97-100%; where
    both copies fit their stages (00249 stages 33 and 34, both 100%) nothing
    says which is the reprint, and both stay, as before. Nine charts go:
    00197 p81 and p121, 00201 p63, 00242 p39, 00243 p93, 00270 p60 and p63,
    00274 p53 and p54 (00197 p81 is stage 13's p41 filed under stage 33).
    """
    import numpy as np
    live = [r for r in results
            if r.get("type") == "series" and not r["meta"].get("continuous")
            and str(r.get("source") or "").startswith("STEP")
            and r.get("samples") is not None and len(r["samples"])]
    first = {}
    for r in live:
        first.setdefault(str(r["meta"].get("stage") or ""), r)

    def window(r):
        t0 = _abs_start(r)
        if t0 is None:
            return None
        return t0, t0 + timedelta(seconds=len(r["samples"]) * _sample_sec(r))

    def share(r):
        """How much of r's window its own stage's first chart covers, 0..1."""
        a = first.get(str(r["meta"].get("stage") or ""))
        if a is r:
            return 1.0
        wa, wr = (window(a) if a is not None else None), window(r)
        if wa is None or wr is None:
            return None
        ov = (min(wa[1], wr[1]) - max(wa[0], wr[0])).total_seconds()
        return max(0.0, ov) / max(1e-9, (wr[1] - wr[0]).total_seconds())

    def same(a, b):
        if len(a["samples"]) != len(b["samples"]) or set(a["data"]) != set(b["data"]):
            return False
        return all(np.array_equal(np.asarray(a["data"][k], float),
                                  np.asarray(b["data"][k], float), equal_nan=True)
                   for k in a["data"])

    drop, said = set(), []
    for r in live:
        sr = str(r["meta"].get("stage") or "")
        mine = share(r)
        if not sr or first.get(sr) is r or mine is None or mine >= 0.25:
            continue
        for o in live:
            so = str(o["meta"].get("stage") or "")
            if o is r or not so or so == sr or id(o) in drop:
                continue
            if (share(o) or 0.0) >= 0.75 and same(r, o):
                drop.add(id(r))
                said.append((sr, r.get("page"), so, o.get("page")))
                break
    if not drop:
        return
    results[:] = [r for r in results if id(r) not in drop]
    notes.append(
        f"{len(said)} chart(s) left out as reprints of another stage's chart — "
        f"the same values under the same clock, and that clock is outside the "
        f"stage it was filed under: "
        + ", ".join(f"p{p} (filed as stage {s}) is stage {so}'s p{po}"
                    for s, p, so, po in said))


def _hand_over_tails(results, notes):
    """Where one chart runs on into the next and the next re-plots those
    minutes, cut the first at the second's start.

    Every Trican layout-A chart on 00041 runs 4-10 minutes past its sheet's
    Finish Time — the sleeves are opened with the pumps still running, and
    the page keeps plotting into the next stage — and the next chart opens
    on the same minutes: stage 1's last 4.3 min and stage 2's first 4.3 are
    the same pressures to 1%. Exported whole, every stage overlapped the one
    after it and FracView drew both (#645, the "still some overlap").

    The cut is made only where the samples say the two charts agree over the
    overlap (mean gap under 5% of the channel's range, on two thirds of the
    channels both plot). Where they disagree the overlap is real or a clock
    is wrong; that stays as printed and is said on the stage.

    A clock a little wrong is the common case, and it is knowable. 00180's
    STEP charts are placed from the Daily Stage Summary, which files each
    start to the MINUTE and files the stage's start, not the instant the
    plot window opens: stage 6's head was the same minutes as stage 5's
    tail drawn half a minute later, so at lag zero they disagreed and both
    were drawn. Where lag zero fails, the lag that makes the two charts the
    same is searched for — five minutes either way for a start filed to the
    minute, one minute for a chart that printed its own clock — and the
    later chart is moved by it. The overlap is the only place the page says
    to the second where a chart sits; the filed minute is kept as the bound.
    """
    import numpy as np
    per = {}
    for r in results:
        if r.get("type") != "series" or r["meta"].get("continuous"):
            continue
        t0 = _abs_start(r)
        smp = r.get("samples")
        if t0 is None or smp is None or len(smp) == 0:
            continue
        per.setdefault(str(r.get("source") or ""), []).append((t0, r))
    # Where the reader put each chart, before any pair moves anything, and
    # the latest a chart of each stage may open (see _handover_bounds).
    placed = {id(r): t0 for items in per.values() for t0, r in items}
    _trim_wide_plots(per, placed, notes)
    axis0 = {id(r): r.get("axis_t0_s") for items in per.values() for t0, r in items}
    opens_by = _next_stage_opens(per)
    trimmed, differ, moved, kept, reprinted, wide = [], [], [], [], [], []
    by_samples = {}                       # id(chart) -> pens its place was read off
                                          #   (0.5: the printed axes alone)
    cut_by_samples = {}                   # id(chart) -> pens its cut was read off
                                          #   (0.5: the printed axes alone)
    pumped = set()                        # ids whose cut was carried to where
                                          #   their own pumping stops
    for src, items in per.items():
        items.sort(key=lambda x: x[0])
        items = [[t0, r] for t0, r in items]   # [start as placed now, chart]
        sibs = _page_siblings(items)
        chain = []                        # the entries seen so far, in order
        lag_of = {}                       # id(chart) -> how far it now sits
        pinned = set()                    # ids moved with their page's plot
        for here in items:                #   from where the reader put it
            tb, b = here
            prev = _handover_partner(chain, b, sibs)
            chain.append(here)
            if prev is None:
                continue
            ta, a = prev
            # the lag A settled on: the drift is smooth, so B's is near it —
            # unless the two print elapsed axes that do not run on (a new job
            # file restarts the acquisition clock), when B starts a run of
            # its own and A's drift says nothing about it
            centre = lag_of.get(id(a), 0)
            if a.get("axis_t0_s") is not None and b.get("axis_t0_s") is not None:
                centre = 0
            sec = _sample_sec(a)
            n_a, n_b = len(a["samples"]), len(b["samples"])
            end_a = ta + timedelta(seconds=n_a * sec)
            ov = (end_a - tb).total_seconds()
            keep = int(60.0 / sec)                       # a minute of A must remain
            # Where B's window opens in A's samples by the two charts' own
            # printed elapsed-minute axes (STEP), when they print one.
            ax = _axis_offset(a, b, sec, (placed[id(b)] - placed[id(a)]).total_seconds())
            if ov < HANDOVER_MIN_S and ax is None:
                continue

            sb = b["meta"].get("stage") or "?"
            off0 = int(round((tb - ta).total_seconds() / sec))
            lag, best = 0, None
            k0 = min(n_a - off0, n_b)
            if ax is not None:
                best = _axis_lag(a, b, ax, sec, keep)
                if not best[0] and ov < HANDOVER_MIN_S:
                    continue                # disagree, but nothing overlaps
            elif off0 >= keep and k0 >= 10:
                c, g, gp = _lag_scores(a, b, [off0], k0)
                if c[0]:
                    best = (g[0] * 3 >= c[0] * 2, g[0] / c[0], -gp[0], off0, k0, c[0])
            if ax is None and (best is None or not best[0]):
                # Searched around the lag the previous pair settled on, not
                # around zero: on 00180 the windows sit 2-4 min further from
                # each filed start than the one before (the charts' own clock
                # and the filed minutes disagree by a few percent), so by the
                # fourth stage of a run the lag is past a search centred on
                # the filed time, and the run broke into two chains anchored
                # 17 minutes apart. Following the drift keeps one chain.
                reach = HANDOVER_SELF_S if b["meta"].get("clock_chart") else HANDOVER_SEARCH_S
                reach = int(reach / sec)
                mid = off0 + (0 if b["meta"].get("clock_chart") else int(round(centre / sec)))
                back = min(reach, mid - keep)
                fwd = min(reach, n_a - mid - keep)
                K = min(n_b, n_a - (mid + fwd), HANDOVER_K)
                if back >= 0 and fwd >= 0 and K >= 10:
                    offs = np.arange(mid - back, mid + fwd + 1)
                    c, g, gp = _lag_scores(a, b, offs, K)
                    ok = (c > 0) & (g * 3 >= c * 2)
                    ok[offs == off0] = False
                    if ok.any():
                        frac = np.where(c > 0, g / np.maximum(c, 1), 0.0)
                        order = np.lexsort((-np.abs(offs - off0), -gp, frac))   # last key major
                        i = next(j for j in order[::-1] if ok[j])
                        best = (True, frac[i], -gp[i], int(offs[i]), min(n_a - int(offs[i]), n_b), int(c[i]))
            if best is None:
                continue
            ok_, _frac, _gap, off, k, compared = best
            lag = int((off - off0) * sec)
            if not ok_:
                a["meta"].setdefault("warnings", []).append(
                    f"overlaps stage {sb} by {ov / 60:.1f} min and the two "
                    f"charts disagree there — one clock is wrong, or the "
                    f"stages overlap for real; both kept as printed")
                differ.append((a["meta"].get("stage") or "?", sb, ov, id(a)))
                continue
            # A chart that re-plots nearly ALL of the one before it is that
            # chart printed a second time, not its continuation. A hand-over
            # re-plots a few minutes of A's tail: over the 785 cuts in
            # 00184-00278 on v1.11.53, 782 hand over under 75% of A and 602
            # under 10%. The three that hand over more are not tails. Canyon
            # 00230 p70 is labelled interval 22 and is p68's interval 21
            # re-plotted a minute later (axis 9:16-9:58 against 9:15-9:57,
            # the same curves); interval 22's own chart is not in the PDF.
            # Cut there, stage 21 kept 62 samples of its 42 min and its data
            # went out under 22. So A is kept whole and B as printed, and B
            # says what it is. Same-numbered pairs are left to the refusal
            # below, which already keeps both.
            sa = a["meta"].get("stage") or ""
            shared = min(n_a - off, n_b)
            if shared >= HANDOVER_DUP_FRAC * n_a and not (
                    sa and sb and str(sa) == str(sb)):
                b["meta"].setdefault("warnings", []).append(
                    f"re-plots stage {sa or '?'}'s chart: {shared * sec / 60:.1f} "
                    f"of its {n_a * sec / 60:.1f} min are the same values, "
                    f"so the report printed that chart twice under two "
                    f"numbers. Both kept as printed and nothing cut; this "
                    f"stage's own chart is not in the file")
                reprinted.append((sa or "?", sb, shared * sec))
                continue
            # Nor does a chart run on into an EARLIER stage. A hand-over is
            # the tail of stage N's chart re-plotted by N+1's; a chart of
            # stage N that B, a stage before N, opens in the first half of
            # is a wider window than its stage: the Offset Analysis of the
            # whole day, filed under the last treatment it shows. 00272 p49
            # (stage 15) prints 02:45-15:45, stages 7 to 15; cut where stage
            # 7 opens, it kept 2 h of the day and handed 10.9 h, stage 15's
            # own minutes among them, to stage 7. 00269 p85 (stage 29,
            # 13:00-20:45) and 00242 p70 (stage 25's chemistry, 286 s kept
            # of 2 h) went the same way. A wide window has no tail to give:
            # it is kept as printed. (A backward pair that hands over a few
            # minutes is left alone: 00197 p52 prints stage 15's window under
            # stage 19, and its last 5 min are stage 16's.)
            na_, nb_ = _stage_number(a), _stage_number(b)
            if na_ is not None and nb_ is not None and nb_ < na_ \
                    and (n_a - off) * 2 > n_a:
                a["meta"].setdefault("warnings", []).append(
                    f"its window holds stage {sb}'s chart and runs "
                    f"{(n_a - off) * sec / 60:.0f} min past where that one "
                    f"opens: a wider plot than this stage (the day's "
                    f"offsets), not a chart running on into the next stage. "
                    f"Kept as printed, nothing handed over")
                wide.append((sa or "?", sb, (n_a - off) * sec))
                continue
            # Never further than the bounds say B can sit: within
            # HANDOVER_DRIFT_S of its filed start, and open before the next
            # stage's. Where A says B's window opens later than that, B is
            # put AT the bound, and A is still cut only where B's window
            # opens — at what B re-plots, never at A's own minutes. On 00184
            # the elapsed axes run ~12% ahead of the filed clock (stages 1-9
            # cover 565 axis minutes against 506 filed; 19-32, 855 against
            # 759), so a run following its own clock leaves the filed one by
            # a few minutes a stage. Cutting A at the bound instead would
            # throw away its treatment: stage 12's chemical chart would lose
            # 18.6 min of its pumping, which no other chart plots.
            short = 0
            if id(b) in pinned:
                lag = 0         # placed with its page already; only A is cut
            elif not b["meta"].get("clock_chart"):
                lo_t, hi_t = _handover_bounds(b, placed[id(b)], opens_by.get(id(b)))
                tm = ta + timedelta(seconds=off * sec)
                if tm > hi_t and id(a) not in lag_of and not a["meta"].get("clock_chart"):
                    # A heads its run — nothing before it placed it — so its
                    # filed start is as much a guess as B's. A window can
                    # open well before its stage (00184 p30, stage 10: a
                    # 269-min chart for a stage filed at 149, and stage 11's
                    # window 211 min into it): A takes the earlier share,
                    # within its own bound and not back over the chart before.
                    room = (ta - (placed[id(a)] - timedelta(seconds=HANDOVER_DRIFT_S))).total_seconds()
                    z = _handover_partner(
                        chain[:next(i for i, e in enumerate(chain) if e is prev)],
                        a, sibs)
                    if z is not None:
                        z_end = z[0] + timedelta(
                            seconds=len(z[1]["samples"]) * _sample_sec(z[1]))
                        room = min(room, (ta - z_end).total_seconds())
                    back_s = int(min(room, (tm - hi_t).total_seconds()))
                    if back_s > 0:
                        was_ta = ta
                        ta = ta - timedelta(seconds=back_s)
                        for e in [prev] + [x for x in sibs.get(id(a), ())
                                           if x[0] == was_ta]:
                            e[0] = ta
                            em = e[1]["meta"]
                            was_a = em.get("start_time")
                            em["start_time"] = ta.strftime("%H:%M:%S")
                            em["date"] = ta.date().isoformat()
                            em.setdefault("warnings", []).append(
                                f"start moved {-back_s:+d} s ({was_a[:8]} → "
                                f"{ta:%H:%M:%S}): stage {sb}'s chart opens "
                                f"{off * sec / 60:.1f} min into this one, more "
                                f"than the two filed starts allow, so this "
                                f"window opened before its stage's filed start")
                            moved.append((em.get("stage") or "?", -back_s))
                            lag_of[id(e[1])] = (ta - placed[id(e[1])]).total_seconds()
                            by_samples[id(e[1])] = compared or 0.5
                        end_a = ta + timedelta(seconds=n_a * sec)
                        ov = (end_a - tb).total_seconds()
                        tm = ta + timedelta(seconds=off * sec)
                tc = min(max(tm, lo_t), hi_t)
                if tc != tm:
                    short = int(round((tm - tc).total_seconds() / sec))
                lag = int(round((tc - tb).total_seconds()))
            sa_ = a["meta"].get("stage") or "?"
            if lag:
                was = b["meta"].get("start_time")
                tb = tb + timedelta(seconds=lag)
                b["meta"]["start_time"] = tb.strftime("%H:%M:%S")
                b["meta"]["date"] = tb.date().isoformat()
                why = (f"to line up with stage {sa_}'s chart, which re-plots "
                       f"the same minutes; the filed start is to the minute "
                       f"and this is where the window opens" if compared else
                       f"to where its printed time axis puts it against "
                       f"stage {sa_}'s, which runs on the same clock")
                if short:
                    why += (f" — as far as it may go: by stage {sa_}'s chart "
                            f"the window opens {abs(short) * sec / 60:.1f} min "
                            f"{'later' if short > 0 else 'earlier'} still, but "
                            f"no chart is moved more than "
                            f"{HANDOVER_DRIFT_S / 60:.0f} min off its filed "
                            f"start or past the next stage's (the charts' "
                            f"elapsed clock runs apart from the filed one)")
                b["meta"].setdefault("warnings", []).append(
                    f"start moved {lag:+d} s ({was[:8]} → {tb:%H:%M:%S}) {why}")
                moved.append((sb, lag))
                here[0] = tb
                ov = (end_a - tb).total_seconds()
                # the other plots of B's page share its time axis: they move
                # with it (each is still paired, and cut, on its own turn)
                for sib in sibs.get(id(b), ()):
                    if any(sib is e for e in chain) or \
                            sib[0] != tb - timedelta(seconds=lag):
                        continue
                    sib[0] = tb
                    sm = sib[1]["meta"]
                    sw = sm.get("start_time")
                    sm["start_time"] = tb.strftime("%H:%M:%S")
                    sm["date"] = tb.date().isoformat()
                    sm.setdefault("warnings", []).append(
                        f"start moved {lag:+d} s ({sw[:8]} → {tb:%H:%M:%S}) "
                        f"with the stage's other chart on this page, which "
                        f"plots the same time axis")
                    lag_of[id(sib[1])] = (tb - placed[id(sib[1])]).total_seconds()
                    pinned.add(id(sib[1]))
            lag_of[id(b)] = (tb - placed[id(b)]).total_seconds()
            if (compared or ax is not None) and id(b) not in pinned:
                by_samples[id(b)] = compared or 0.5
            if off >= n_a:
                continue                    # B opens after A ends: nothing to cut
            ov = (n_a - off) * sec          # what B re-plots, wherever B was put
            # The cut may land while A is still pumping — chart B opening
            # before stage B starts, not chart A running on. Carry it to
            # where A actually stops (see _still_pumping_after).
            off_before = off
            moved_to = _still_pumping_after(a, off, sec)
            if moved_to > off:
                kept.append((a["meta"].get("stage") or "?",
                             (moved_to - off) * sec / 60.0))
                a["meta"].setdefault("warnings", []).append(
                    f"the next chart opens {ov / 60:.1f} min before this stage "
                    f"ends — it re-plots this stage's tail-in, flush and "
                    f"shutdown as its own lead-in. Those "
                    f"{(moved_to - off) * sec / 60:.1f} min are kept here, "
                    f"where they were pumped")
                off = moved_to
                ov = (len(a["samples"]) - off) * sec
                # ...and B gives those minutes up, because they are A's.
                #
                # Carrying A's cut forward without moving B's start exports
                # the same minutes under BOTH stages: measured on 00218,
                # every stage overlapped the next by ~9.5 min and 242 min of
                # the job came out twice. That is exactly the duplication
                # #645 asked us to remove, reintroduced at the other end.
                #
                # B's chart opened early and re-plotted A's ending as its
                # lead-in, so B drops that lead-in and starts where A stops.
                # The filed start is to the minute; A's own samples say to
                # the second where its treatment actually ended.
                # (B's samples that re-plot the minutes A keeps: by content,
                # which is where A says B's window is, not where B was put)
                sec_b = _sample_sec(b)
                drop = int(round((moved_to - off_before) * sec / sec_b))
                drop = max(0, min(drop, len(b["samples"]) - 1))
                if drop > 0:
                    b["samples"] = b["samples"][drop:] - b["samples"][drop]
                    b["data"] = {l: v[drop:] for l, v in b["data"].items()}
                    if b.get("axis_t0_s") is not None:
                        b["axis_t0_s"] += drop * sec_b    # its axis starts later too
                    tb = tb + timedelta(seconds=drop * sec_b)
                    b["meta"]["start_time"] = tb.strftime("%H:%M:%S")
                    b["meta"]["date"] = tb.date().isoformat()
                    b["meta"]["duration_min"] = len(b["samples"]) * sec_b / 60.0
                    b["meta"].setdefault("warnings", []).append(
                        f"the first {drop * sec_b / 60:.1f} min of "
                        f"this chart re-plot the end of stage "
                        f"{a['meta'].get('stage') or '?'} — its tail-in, flush "
                        f"and shutdown — so they are exported there and this "
                        f"stage starts where that one stops")
                    here[0] = tb
            # Keep what is being handed over, beside the stage rather than in
            # it. The export still cuts here — those minutes belong to the next
            # chart and must not be written twice — but the CHART was ending
            # before the page it came from did, and against the printed page
            # that reads as data loss. It is not; it is a handover. Carried as
            # its own series so nothing downstream can mistake it for the
            # stage's own samples, and drawn greyed with the stage it went to.
            # (the tail itself is kept below, once the pairing is known to
            # stand: a refused pairing hands nothing over, and a tail left on
            # it named the chart's own stage — 133 of them on the 92-file STEP
            # batch, drawn by the Lab as minutes "handed to" the stage they
            # were already in)
            tail_s = a["samples"][off:]
            # A stage cannot re-plot itself.
            #
            # The pairing walks charts in time order within a source group and
            # names the handover after b's stage. When two charts carry the
            # SAME stage label, a can hand its data to a chart that is its own
            # stage: 00028 p29 was cut to 61 samples with "the chart runs on
            # into stage 7, whose own chart re-plots those minutes" — and the
            # chart it meant was p30, stage 7 as well. The export then holds a
            # one-minute stub and a near-complete chart, both labelled 7, and
            # the stub is the one that surfaces. Carmine read that as "not
            # picking up stage 7" (#654), and stage 29 went the same way (#657,
            # p73 cut to 88 samples handing 53.4 min to p74).
            #
            # This is an invariant, not a threshold: whatever else is true, a
            # chart handing over to its own stage number is a mis-pairing. Only
            # when BOTH labels are known — two unlabelled charts are not
            # evidence of anything, and refusing those would suppress real
            # handovers on files that print no stage numbers.
            sa = a["meta"].get("stage") or ""
            if sa and sb and str(sa) == str(sb):
                a["meta"].setdefault("warnings", []).append(
                    f"overlaps a second chart also labelled stage {sb} by "
                    f"{ov / 60:.1f} min and the handover was refused: a stage "
                    f"cannot re-plot itself, so these are two charts of the "
                    f"same stage; both kept as printed")
                differ.append((sa, sb, ov, id(a)))
                continue
            if len(tail_s):
                a["handover"] = {
                    "to": sb,
                    "samples": tail_s,
                    "data": {l: v[off:] for l, v in a["data"].items()},
                }
            if off > off_before:
                pumped.add(id(a))
            a["samples"] = a["samples"][:off]
            a["data"] = {l: v[:off] for l, v in a["data"].items()}
            a["meta"]["duration_min"] = off * sec / 60.0
            a["meta"].setdefault("warnings", []).append(
                f"last {ov / 60:.1f} min not exported here: the chart runs "
                f"on into stage {sb}, whose own chart re-plots those "
                f"minutes (same values), so the export hands over where "
                f"the next chart begins")
            trimmed.append((a["meta"].get("stage") or "?", ov))
            if compared or ax is not None:
                # by its samples, or by the printed axes where too little
                # overlaps to compare: either way it is evidence of where
                # the page hands over, which a guess at lag zero is not
                cut_by_samples[id(a)] = compared or 0.5
            # ...and so are the other plots of A's page, on the same axis,
            # where they run as far: 00185 pairs each Treatment page with an
            # Offset Analysis page on one window, read as one source, and
            # the reader names their pens differently from page to page, so
            # no pairing by pens reaches all of them.
            cut_at = ta + timedelta(seconds=off * sec)
            for sib in sibs.get(id(a), ()):
                r = sib[1]
                if abs((sib[0] - ta).total_seconds()) > 60:
                    continue                # no longer on A's window
                o = int(round((cut_at - sib[0]).total_seconds() / _sample_sec(r)))
                if not 0 < o < len(r["samples"]) or \
                        (len(r["samples"]) - o) * _sample_sec(r) < HANDOVER_MIN_S:
                    continue                # clock rounding, not a tail
                if r.get("handover") is None:
                    r["handover"] = {
                        "to": sb, "samples": r["samples"][o:],
                        "data": {l: v[o:] for l, v in r["data"].items()}}
                cut = (len(r["samples"]) - o) * _sample_sec(r)
                r["samples"] = r["samples"][:o]
                r["data"] = {l: v[:o] for l, v in r["data"].items()}
                r["meta"]["duration_min"] = o * _sample_sec(r) / 60.0
                r["meta"].setdefault("warnings", []).append(
                    f"last {cut / 60:.1f} min not exported here: the chart "
                    f"runs on into stage {sb}, cut with the stage's other "
                    f"chart on this page (the same time axis), which hands "
                    f"over to it there")
                trimmed.append((r["meta"].get("stage") or "?", cut))
    _align_page_plots(per, placed, axis0, by_samples, cut_by_samples,
                      moved, trimmed, differ, pumped=pumped)
    if moved:
        big = max(abs(l) for _s, l in moved)
        notes.append(f"{len(moved)} chart start(s) moved by up to {big} s to line "
                     f"up with the chart before, which re-plots the same minutes "
                     f"— the filed start is to the minute, and the overlap says "
                     f"to the second where the window opens"
                     + (". A move that large is a run of charts whose own clock "
                        "and the filed starts drift apart by a few percent; the "
                        "charts' own spacing is kept, anchored on the first "
                        "chart of the run at its filed start, and no chart is "
                        f"moved more than {HANDOVER_DRIFT_S / 60:.0f} min off "
                        "its own filed start or past the next stage's"
                        if big > 600 else ""))
    if kept:
        notes.append(
            f"{len(kept)} stage(s) kept their own ending: the next chart opens "
            f"before the stage finishes and re-plots its tail-in, flush and "
            f"shutdown as its own lead-in, so the hand-over was moved to where "
            f"the stage actually stops pumping "
            f"({sum(m for _s, m in kept):.0f} min in all)")
    if trimmed:
        total = sum(o for _s, o in trimmed) / 60.0
        notes.append(f"{len(trimmed)} chart(s) ran on into the next stage and "
                     f"were cut where the next chart begins — {total:.0f} min "
                     f"in all, every minute of it re-plotted on the next "
                     f"chart with the same values, so nothing is lost and "
                     f"nothing is exported twice")
    if reprinted:
        notes.append(f"{len(reprinted)} chart(s) re-plot the whole chart before "
                     f"them under the next stage number — the report printed "
                     f"one chart twice — so nothing was cut and both are kept "
                     f"as printed: "
                     + ", ".join(f"{a}→{b} ({o / 60:.1f} min)"
                                 for a, b, o in reprinted[:8])
                     + (", …" if len(reprinted) > 8 else ""))
    if wide:
        notes.append(f"{len(wide)} chart(s) plot a wider window than their "
                     f"stage and hold an earlier stage's chart, so nothing "
                     f"was handed over and they are kept as printed: "
                     + ", ".join(f"{a}→{b} ({o / 3600:.1f} h)"
                                 for a, b, o in wide[:8])
                     + (", …" if len(wide) > 8 else ""))
    if differ:
        notes.append(f"{len(differ)} pair(s) of charts overlap and disagree "
                     f"there, kept as printed: "
                     + ", ".join(f"{a}→{b} ({o / 60:.1f} min)" for a, b, o, _i in differ[:8])
                     + (", …" if len(differ) > 8 else ""))


_TOTALS_START = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{2,4})\s+(\d{1,2}):(\d{2})")
_TOTALS_START_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})")


def _totals_start(cell):
    """A Totals row's Start time -> (date, HH:MM:SS) or None. "6/1/19 0:23"
    as the 2019 sheets print it, or already ISO."""
    m = _TOTALS_START.search(str(cell or ""))
    if m:
        mo, d, y, hh, mm = (int(x) for x in m.groups())
        if y < 100:
            y += 2000                            # "6/1/19"
    else:
        m = _TOTALS_START_ISO.search(str(cell or ""))
        if not m:
            return None
        y, mo, d, hh, mm = (int(x) for x in m.groups())
    return f"{y:04d}-{mo:02d}-{d:02d}", f"{hh:02d}:{mm:02d}:00"


def _bj_clock(results, notes):
    """A BJ chart with no clock of its own takes the Totals table's Start
    time for its interval.

    The JobMaster charts (2019 Duvernay) plot elapsed minutes and print only
    the JOB's start date in the footer; the per-interval Totals table on the
    same book prints "1/29/2025 2:33" for every interval. Joined by stage
    number, only where the chart's clock is the default.
    """
    tab = next((r for r in results if r.get("type") == "table"
                and str(r.get("source") or "").startswith("Totals")), None)
    if tab is None:
        return
    cols = list(tab.get("columns") or [])
    si = next((i for i, c in enumerate(cols) if _STAGE_COL.match(str(c))), None)
    if si is None:
        # 00575's sheet heads the column "SURFACTANT, FraCare FBS 200
        # Interval #" — a heading from the row above spilt into the cell
        si = next((i for i, c in enumerate(cols)
                   if re.search(r"\bInterval\s*#", str(c), re.I)), None)
    ti = next((i for i, c in enumerate(cols) if re.search(r"start", str(c), re.I)), None)
    if si is None or ti is None:
        return
    clocks = {}
    for row in tab.get("rows") or []:
        if max(si, ti) >= len(row):
            continue
        n = pe.stage_num(row[si])
        got = _totals_start(row[ti])
        if n < 10 ** 9 and got:
            clocks[n] = got
    if not clocks:
        return
    took = 0
    for r in results:
        if r.get("type") != "series" or not str(r.get("source") or "").startswith("BJ"):
            continue
        md = r["meta"]
        if (md.get("start_time") or "00:00:00") != "00:00:00":
            continue
        n = pe.stage_num(str(md.get("stage") or ""))
        if n in clocks:
            md["date"], md["start_time"] = clocks[n]
            md.setdefault("warnings", []).append(
                "clock: the Totals table's Start time for this interval — the "
                "chart plots elapsed minutes and prints none")
            took += 1
    if took:
        notes.append(f"{took} BJ chart(s) clocked from the Totals table's Start time "
                     f"for their interval; the charts plot elapsed minutes and print "
                     f"no clock of their own")


def _stage_from_depth(results, table, tol_m=1.5):
    """A STEP chart whose header OCR lost its "Treatment N" but kept its
    interval takes the stage number from the Daily Stage Summary row with
    that Top Depth. -> the number of charts numbered.

    00180-1021 p98: the header reads "6,837.00 m - 6,877.30 m — a 0 a I ee"
    where p100 reads "Treatment 5 6,727.00 m - 6,777.30 m"; the sheet on
    p95 prints Top Depth 6,837.0 against stage 2. The interval is the one
    thing that is printed twice, so it is the join.
    """
    if not table:
        return 0
    cols = list(table.get("columns") or [])
    si = next((i for i, c in enumerate(cols) if _STAGE_COL.match(str(c))), None)
    ti = next((i for i, c in enumerate(cols) if re.search(r"top\s*depth", str(c), re.I)), None)
    if si is None or ti is None:
        return 0
    depth = []
    for row in table.get("rows") or []:
        if max(si, ti) < len(row):
            try:
                depth.append((float(str(row[ti]).replace(",", "")), str(row[si]).strip()))
            except ValueError:
                continue
    if not depth:
        return 0
    took = 0
    for r in results:
        if r.get("type") != "series" or not str(r.get("source") or "").startswith("STEP"):
            continue
        md = r["meta"]
        if str(md.get("stage") or "").strip() or md.get("top_m") is None:
            continue
        near = min(depth, key=lambda d: abs(d[0] - md["top_m"]))
        if abs(near[0] - md["top_m"]) <= tol_m:
            md["stage"] = near[1]
            md["title"] = f"Interval {near[1]}"
            md.setdefault("warnings", []).append(
                f"stage number from the Daily Stage Summary: its Top Depth {near[0]:g} m "
                f"is this chart's interval; the chart's own header did not read")
            took += 1
    return took


# The user's own answers for a report that does not print them: one line per
# stage, "stage, date, time, page" — see _apply_fix_file.
_FIX_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%b %d %Y",
                     "%b %d, %Y", "%d/%m/%Y")


def fix_file_path(doc):
    """The fix file beside this report, or None: "<report>.fix.txt" in the
    report's own folder."""
    return fix_file_for_path(getattr(doc, "name", "") or "")


def fix_file_for_path(path):
    """fix_file_path for a report given by its path (the desktop app's
    result cache keys on it too, so editing the file re-reads the report)."""
    if not path or not os.path.isfile(path):
        return None
    stem = os.path.splitext(path)[0]
    for cand in (stem + ".fix.txt", stem + ".FIX.txt", path + ".fix.txt"):
        if os.path.isfile(cand):
            return cand
    return None


def parse_fix_file(text):
    """A fix file's text -> ([{stage, date, time, page}], [problems]).

    One line per stage, the fields separated by commas (or tabs):

        # stage, date, time, page
        1, 2018-09-03, 00:14
        2, 2018-09-03, 17:10, p154

    stage  as the app names it: "1", "12", "1.2", "3A"
    date   2018-09-03 (also 2018/09/03, 03-Sep-2018, Sep 3 2018)
    time   24-hour, HH:MM or HH:MM:SS: the time at the chart's left edge
    page   optional, "p154" or "154": the PDF page that charts this stage,
           for a page that prints no stage number of its own

    Blank lines and anything after "#" are ignored. A field left empty is
    left as the app read it."""
    rows, problems = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = [p.strip() for p in re.split(r"[,\t]", line)]
        while len(parts) < 4:
            parts.append("")
        stage, date_s, time_s, page_s = parts[:4]
        row = {"stage": stage, "date": "", "time": "", "page": None}
        if not stage:
            problems.append(f"line {n}: no stage")
            continue
        if date_s:
            for fmt in _FIX_DATE_FORMATS:
                try:
                    row["date"] = datetime.strptime(date_s, fmt).date().isoformat()
                    break
                except ValueError:
                    pass
            else:
                problems.append(f"line {n}: date \"{date_s}\" not understood")
        if time_s:
            m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", time_s)
            if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
                row["time"] = f"{int(m.group(1)):02d}:{m.group(2)}:{m.group(3) or '00'}"
            else:
                problems.append(f"line {n}: time \"{time_s}\" not understood")
        if page_s:
            m = re.fullmatch(r"(?:p|page\s*)?(\d+)", page_s, re.I)
            if m:
                row["page"] = int(m.group(1))
            else:
                problems.append(f"line {n}: page \"{page_s}\" not understood")
        rows.append(row)
    return rows, problems


def _apply_fix_file(doc, results, notes, final=False, fix_text=None):
    """The user's stage numbers, dates and times, from the fix file beside
    the report.

    Some reports do not print what the export needs: 00570 (AER Duvernay,
    #813) prints no date anywhere, and a few files print no stage number on
    a page or two. Carmine: "allow in edit mode to read a text file that has
    stage number year date one line per stage or even for these odd case
    allow the text file to even say what page". That file is
    "<report>.fix.txt" beside the PDF (format: parse_fix_file).

    Applied twice: before the stage and clock passes, so they work from the
    user's numbers, and once more at the very end, so that no pass that
    trusts its own reading over an empty field can undo them."""
    if fix_text:
        # dropped in the Lab together with the report (its upload has no
        # folder to look in)
        path, text = "dropped with the report", fix_text
    else:
        path = fix_file_path(doc)
        if not path:
            return 0
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError as e:
            notes.append(f"fix file {os.path.basename(path)} could not be read — {e}")
            return 0
    rows, problems = parse_fix_file(text)
    series = [r for r in results if r.get("type") == "series"]
    paged = stamped = 0
    for row in rows:
        if row["page"] is not None:
            for r in series:
                if r.get("page") == row["page"] and str(r["meta"].get("stage") or "") != row["stage"]:
                    md = r["meta"]
                    md["stage"] = row["stage"]
                    title = str(md.get("title") or "")
                    md["title"] = (re.sub(r"\b(Interval|Stage|Zone)\s+\S+", rf"\g<1> {row['stage']}", title, count=1)
                                   if re.search(r"\b(Interval|Stage|Zone)\s", title) else f"Stage {row['stage']}")
                    md.setdefault("warnings", []).append(
                        f"stage {row['stage']}: from the fix file (page {row['page']})")
                    paged += 1
    for row in rows:
        if not (row["date"] or row["time"]):
            continue
        for r in series:
            md = r["meta"]
            if str(md.get("stage") or "").strip() != row["stage"]:
                continue
            changed = False
            if row["date"] and md.get("date") != row["date"]:
                md["date"] = row["date"]
                changed = True
            if row["time"] and md.get("start_time") != row["time"]:
                md["start_time"] = row["time"]
                md["clock_chart"] = True        # a time, not "none read"
                changed = True
            if changed:
                stamped += 1
                if not final:
                    md.setdefault("warnings", []).append(
                        "date/time: from the fix file")
    if not final:
        name = os.path.basename(path)
        bits = []
        if paged:
            bits.append(f"{paged} chart(s) given their stage by page")
        if stamped:
            bits.append(f"{stamped} chart(s) given their date or time")
        notes.append(f"fix file {name}: {len(rows)} line(s) read"
                     + (f"; {', '.join(bits)}" if bits else "; nothing in this report matched it")
                     + (f". Not understood: {'; '.join(problems[:5])}" if problems else ""))
    return paged + stamped


def _offset_well_names(results, notes, near=40.0):
    """One name per offset well, agreed across the file.

    A STEP offset chart names each neighbouring well by one letter in its
    legend — "A Well (MPa)" — printed eight pixels tall, and a page read on
    its own gets some of them wrong: 00269 reads its G Well as "S", 00243's
    first offset page reads its B, H and I Wells as nothing at all. But a
    book prints the SAME legend, the same well in the same colour, on every
    stage, so the file as a whole knows. Group the offset curves of the file
    by their swatch colour and axis group, let every page's reading of the
    letter vote, and give each group the letter it carried most often (each
    letter to one group only). A group nobody could read keeps a name by its
    colour. Without this the same well came out as two or three channels in
    the Lab under whichever letter each page happened to read.
    """
    import collections
    import numpy as np
    items = []
    for r in results:
        offs = r.pop("offset_wells", None)
        if offs:
            for label, info in offs.items():
                items.append((r, label, info))
    if not items:
        return
    groups = []
    for r, label, info in items:
        rgb = np.asarray(info.get("rgb") or (0, 0, 0), float)
        for g in groups:
            if (g["group"] == info.get("group")
                    and np.linalg.norm(g["rgb"] - rgb) <= near):
                g["members"].append((r, label))
                break
        else:
            g = {"group": info.get("group"), "rgb": rgb, "members": [(r, label)],
                 "votes": collections.Counter()}
            groups.append(g)
        # (glyph alone, the line, glyph settled by shape) as step1 read them.
        # Where both are a clean letter and disagree, the line is the one to
        # believe: 00269 reads its G, H and J Wells right in the line and as
        # S, L and Z alone. Unless the glyph's SHAPE settled it — a bar too
        # thin for anything but I, an S with B's straight left stroke: 00243's
        # line reads its B Well as "S" on most pages. The glyph earns its
        # plain vote where the line reads nothing a letter can be made of,
        # 00243's "&" and "Cc" for A and C. A single vote is a casing legend's.
        votes = list(info.get("votes") or ())
        if len(votes) >= 2:
            glyph, line = votes[0], votes[1]
            shaped = len(votes) > 2 and bool(votes[2])
            if glyph:
                g["votes"][glyph] += 3 if shaped else 1
            if line:
                g["votes"][line] += 2
        else:
            for v in votes:
                if v:
                    g["votes"][v] += 1
    taken = {}
    for g in sorted(groups, key=lambda g: -sum(g["votes"].values())):
        for letter, _n in g["votes"].most_common():
            if letter not in taken:
                taken[letter] = g
                g["letter"] = letter
                break
    renamed = 0
    for g in groups:
        tail = step1.OFFSET_GROUP_LABEL.get(g["group"], "Pressure")
        well = (g["letter"] + " Well" if g.get("letter")
                else "Well #%02x%02x%02x" % tuple(int(c) for c in g["rgb"]))
        new = f"{well} {tail}"
        for r, label in g["members"]:
            if new == label or new in (r.get("data") or {}):
                continue
            for key in ("data", "units", "scales", "frames", "deduced",
                        "labels", "held_ends", "off_top"):
                d = r.get(key)
                if isinstance(d, dict) and label in d:
                    d[new] = d.pop(label)
            renamed += 1
    if renamed:
        notes.append(f"{renamed} offset-well curve(s) renamed to the letter the "
                     f"file's offset charts read most often for that colour — "
                     f"the legend's one-letter well names are too small to read "
                     f"reliably on every page")


def _step_borrowed_names(results, notes):
    """A name for each colour a STEP treatment chart could not name itself,
    from the file's other treatment charts.

    00247 p107 and p109 print their treatment charts under the offset chart's
    legend (step1, "borrow_names"). The colour table names the pressure, the
    slurry rate and the two prop concs, but not the coil: its magenta fluid
    rate went out as "Series (magenta)" on those two stages and "Coil Fluid
    Rate" on the rest. The book prints the same pen in the same colour on the
    same axis on every stage, so the name the other charts' legends give that
    colour on that axis is the one meant. Without an axis that agrees, the
    neutral name stays."""
    import collections

    def top(r, label):
        fr = (r.get("frames") or {}).get(label)
        return round(max(abs(fr[0]), abs(fr[1])), 3) if fr else None
    donors = collections.defaultdict(collections.Counter)
    takers = []
    for r in results:
        fams = r.pop("pen_fams", None) or {}
        if r.pop("borrow_names", False):
            takers.append((r, fams))
            continue
        if r.get("offset_wells"):
            continue                      # wells, not the treatment chart's pens
        for label, fam in fams.items():
            if not label.startswith("Series (") and top(r, label) is not None:
                donors[(fam, top(r, label))][(label, (r.get("units") or {}).get(label, ""))] += 1
    renamed = 0
    for r, fams in takers:
        for label, fam in fams.items():
            got = donors.get((fam, top(r, label))) if label.startswith("Series (") else None
            if not got:
                continue
            (new, unit), _n = got.most_common(1)[0]
            if new in (r.get("data") or {}):
                continue
            for key in ("data", "units", "scales", "frames", "deduced",
                        "labels", "held_ends", "off_top"):
                d = r.get(key)
                if isinstance(d, dict) and label in d:
                    d[new] = d.pop(label)
            if isinstance(r.get("units"), dict):
                r["units"][new] = unit
            renamed += 1
    if renamed:
        notes.append(f"{renamed} curve(s) on treatment charts printed under the "
                     f"wrong legend named as the file's other treatment charts "
                     f"name that colour on that axis")


def _step_chem_names_borrowed(results, notes, near=60.0, tol=0.03):
    """A STEP chemical chart printed under the TREATMENT chart's legend takes
    its pens' names from the nearest chemical chart whose own legend read.

    00247 p25 (stage 2) and 00184 p21 (stage 1) print "Surface Pressure",
    "Prop Conc" and "Btm Prop Conc" over a chart of additives. step1 refuses
    that legend (step1._read_by_legend), and the additives went out as
    "Series (red)", "(green)" and "(magenta)". The book prints the chart
    again a stage on under its own legend, and a pen of the same colour on
    the same axis is the same pen there: each takes that pen's name where
    the colours are within `near` and both ends of the axes within `tol`
    of the span. Only the nearest chart that read lends, and only its pens
    one colour matches."""
    import numpy as np
    chem = []
    for r in results:
        pens = r.pop("chem_pens", None)
        legend = r.pop("chem_legend", None)
        if pens is not None:
            chem.append((r, pens, legend))
    # One spelling per pen: a name read on a chart or two that is all but
    # the name the file reads on five or more, in that pen's colour, is that
    # name misread — 00278 p59 reads Econo as "Econe", once in 30. The colour
    # is what keeps two additives apart whose names differ by a digit
    # (SSI-1 and SSI-3).
    import difflib
    from collections import Counter
    seen = Counter(label for _r, pens, legend in chem if legend == "read" for label in pens)
    common = [l for l, k in seen.items() if k >= 5 and not l.startswith("Series (")]
    spelt = 0
    for r, pens, legend in chem:
        if legend != "read":
            continue
        for label in [l for l in pens if seen[l] <= 2 and not l.startswith("Series (")]:
            like = [c for c in common if c not in pens
                    and difflib.SequenceMatcher(None, label, c).ratio() >= 0.85
                    and any(np.linalg.norm(np.subtract(pens[label], p2[c], dtype=float)) <= near
                            for _r2, p2, lg2 in chem if lg2 == "read" and c in p2)]
            if len(like) != 1:
                continue
            new = like[0]
            for key in ("data", "units", "scales", "frames", "deduced",
                        "labels", "held_ends", "off_top"):
                d = r.get(key)
                if isinstance(d, dict) and label in d:
                    d[new] = d.pop(label)
            pens[new] = pens.pop(label)
            spelt += 1
    if spelt:
        notes.append(f"{spelt} chemical pen name(s) read once or twice in a "
                     f"spelling the rest of the file does not use, in the same "
                     f"pen's colour, renamed to the file's spelling")
    lenders = [(r, pens) for r, pens, legend in chem if legend == "read"]
    renamed = 0
    for r, pens, legend in chem:
        if legend != "treatment" or not lenders:
            continue
        lr, lpens = min(lenders, key=lambda t: abs((t[0].get("page") or 0)
                                                   - (r.get("page") or 0)))
        taken = set(r.get("data") or {})
        for label, rgb in pens.items():
            if not label.startswith("Series ("):
                continue
            fr = (r.get("frames") or {}).get(label)
            near_pens = [lab for lab, lrgb in lpens.items()
                         if np.linalg.norm(np.subtract(rgb, lrgb, dtype=float)) <= near]
            if len(near_pens) != 1 or not fr:
                continue
            new = near_pens[0]
            lfr = (lr.get("frames") or {}).get(new)
            span = abs(fr[0] - fr[1])
            if (new in taken or not lfr or span <= 0
                    or abs(fr[0] - lfr[0]) > tol * span or abs(fr[1] - lfr[1]) > tol * span):
                continue
            for key in ("data", "units", "scales", "frames", "deduced",
                        "labels", "held_ends", "off_top"):
                d = r.get(key)
                if isinstance(d, dict) and label in d:
                    d[new] = d.pop(label)
            if isinstance(r.get("units"), dict):
                r["units"][new] = (lr.get("units") or {}).get(new, r["units"].get(new, ""))
            taken.add(new)
            renamed += 1
    if renamed:
        notes.append(f"{renamed} chemical pen(s) named from the next chemical "
                     f"chart's legend — their own chart prints the treatment "
                     f"chart's legend in its place")


def _step_stage_from_depth(doc, results, notes):
    if step_summary is None or not any(
            r.get("type") == "series" and str(r.get("source") or "").startswith("STEP")
            and not str(r["meta"].get("stage") or "").strip() and r["meta"].get("top_m") is not None
            for r in results):
        return
    try:
        table = step_summary.parse_stage_summary(doc)
    except Exception:
        return
    took = _stage_from_depth(results, table)
    if took:
        notes.append(f"{took} STEP chart(s) numbered from the Daily Stage Summary by "
                     f"their interval's Top Depth — the header's own number did not read")


def _summary_depths(doc):
    """[(top depth m, stage)] off the Daily Stage Summary, or []."""
    if step_summary is None:
        return []
    try:
        table = step_summary.parse_stage_summary(doc)
    except Exception:
        return []
    if not table:
        return []
    cols = list(table.get("columns") or [])
    si = next((i for i, c in enumerate(cols) if _STAGE_COL.match(str(c))), None)
    ti = next((i for i, c in enumerate(cols) if re.search(r"top\s*depth", str(c), re.I)), None)
    if si is None or ti is None:
        return []
    out = []
    for row in table.get("rows") or []:
        if max(si, ti) < len(row):
            try:
                out.append((float(str(row[ti]).replace(",", "")), str(row[si]).strip()))
            except ValueError:
                continue
    return out


def _step_stage_depth_conflicts(results, notes, tol_m=1.5, doc=None):
    """A STEP chart filed under another stage's number, put back by its depth.

    The 2017 Shell books print each chart's interval as text and its
    "Treatment N" in the picture, and the OCR reads two-digit numbers as one:
    00243 filed the treatment charts of stages 13, 15, 21, 22, 23 and 25 as
    "3" and those of 31-35 as "2" — so stage 12 in the Lab showed only its
    offset chart, "missing curves" (Carmine, #819), while "3" held seven
    different intervals. The interval is printed as text on every chart, so
    it is the join: where the charts under one number print more than one
    interval, each goes to the stage whose own charts print that interval and
    no other. An interval nobody owns, between two owned stages two apart,
    takes the number between them (00243's 2,760.86 m, between 31 and 33).
    -> the number of charts moved."""
    from collections import defaultdict
    step = [r for r in results if r.get("type") == "series"
            and str(r.get("source") or "").startswith("STEP")
            and r["meta"].get("top_m") is not None and str(r["meta"].get("stage") or "").strip()]
    groups = defaultdict(list)
    for r in step:
        groups[str(r["meta"]["stage"]).strip()].append(r)
    same = lambda a, b: abs(a - b) <= tol_m
    owner = []                       # (top_m, stage) of stages printing one interval
    mixed = []
    for st, rs in groups.items():
        tops = [r["meta"]["top_m"] for r in rs]
        if all(same(t, tops[0]) for t in tops):
            owner.append((tops[0], st))
        else:
            mixed.append(st)
    if not mixed:
        return 0
    # The Daily Stage Summary prints every stage's Top Depth, and where the
    # book has one it settles the matter: 00248 filed its first three
    # treatment charts as "5", stage 5's start time came with the number, and
    # three charts claiming one clock were cut against each other — "time
    # issues causes data to not be extracted" (Carmine, #823).
    table = [(d, st) for d, st in (_summary_depths(doc) if doc is not None else [])
             if str(st).strip()]
    num = lambda st: int(st) if re.fullmatch(r"\d+", st) else None
    moved = 0
    for st in mixed:
        for r in groups[st]:
            md = r["meta"]
            top = md["top_m"]
            rows = [t for t in table if same(t[0], top)]
            to = rows[0][1] if len(rows) == 1 else None
            hit = [o for o in owner if same(o[0], top) and o[1] != st]
            if to is None:
                to = hit[0][1] if len(hit) == 1 else None
            if to is None and not any(same(o[0], top) for o in owner):
                # between two owned stages two apart, deeper one first
                deeper = [o for o in owner if o[0] > top and num(o[1]) is not None]
                shallower = [o for o in owner if o[0] < top and num(o[1]) is not None]
                if deeper and shallower:
                    a = min(deeper, key=lambda o: o[0] - top)
                    b = max(shallower, key=lambda o: o[0] - top)
                    if num(b[1]) - num(a[1]) == 2:
                        to = str(num(a[1]) + 1)
            if to is None or to == st:
                continue
            md["stage"] = to
            title = str(md.get("title") or "")
            md["title"] = re.sub(r"^Interval\s+\S+", f"Interval {to}", title) if title else f"Interval {to}"
            md.setdefault("warnings", []).append(
                f"filed as stage {to}, not {st}: its interval {top:g} m is stage {to}'s; "
                f"the header's number misread")
            moved += 1
    if moved:
        notes.append(f"{moved} STEP chart(s) moved to the stage their printed interval belongs "
                     f"to — the header's stage number misread, several intervals filed under one")
    return moved


def _step_stage_from_order(results, notes):
    """STEP chart pages whose stage number did not read, numbered by their place.

    The pages read by OCR (00347, 00935: #810, #811) lose a stage number now
    and then — "Interval ?" — or a digit of one: 00347 p85 read "1" between
    stages 7 and 11. With no Daily Stage Summary to read either, those charts
    fell into one nameless stage. But these books print one stage per page,
    in order. Where the numbered pages either side are exactly as many stages
    apart as they are pages apart, every page between them is the stage its
    place says. A number that breaks the order of the numbers around it is
    treated as unread. Whole numbers only: "1.1" / "1.2" re-treatments are
    left as printed. -> charts numbered."""
    step = [r for r in results if r.get("type") == "series"
            and str(r.get("source") or "").startswith("STEP") and r.get("page") is not None]
    if not step:
        return 0
    num = lambda st: int(st) if re.fullmatch(r"\d+", st) else None
    by_page = {}
    for r in step:
        by_page.setdefault(r["page"], []).append(r)
    pages = sorted(by_page)
    label = {}
    for p in pages:
        sts = {str(r["meta"].get("stage") or "").strip() for r in by_page[p]}
        label[p] = sts.pop() if len(sts) == 1 else None
    # One page per stage is the premise. The 2017 Shell books print two, a
    # treatment chart and its offset chart under the same number, and there
    # the offset page's number — read right — broke the order and was pushed
    # on by one: 00185 p47 "Treatment 11" filed as 12, and seven more after
    # it; 00242, 00252, 00270 and 00272 one each. Neighbouring pages sharing a
    # number now and then is a misread; often, it is the book.
    numbered = [p for p in pages if label[p]]
    twins = sum(1 for a, b in zip(numbered, numbered[1:]) if b == a + 1 and label[a] == label[b])
    if twins >= max(2, 0.1 * len(numbered)):
        return 0
    # anchors: the longest run of numbered pages whose numbers rise with the page
    cand = [(i, num(label[p])) for i, p in enumerate(pages)
            if label[p] and num(label[p]) is not None]
    best, prev = [1] * len(cand), [-1] * len(cand)
    for a in range(len(cand)):
        for b in range(a):
            if (cand[b][1] - cand[a][1]) * 1 < 0 and cand[a][1] - cand[b][1] >= cand[a][0] - cand[b][0] \
                    and best[b] + 1 > best[a]:
                best[a], prev[a] = best[b] + 1, b
    if not cand:
        return 0
    k = max(range(len(cand)), key=lambda a: best[a])
    chain = []
    while k >= 0:
        chain.append(cand[k])
        k = prev[k]
    chain.reverse()
    moved = 0
    for (i1, s1), (i2, s2) in zip(chain, chain[1:]):
        if i2 - i1 < 2 or s2 - s1 != i2 - i1:
            continue
        for i in range(i1 + 1, i2):
            p = pages[i]
            want = str(s1 + (i - i1))
            if label[p] == want:
                continue
            # Place alone miscounts where a stage is printed twice and another
            # not at all: 00119 repeats stage 10 on p144 and has no chart for
            # 13, the two cancel, and p144-p146 were renumbered 11, 12, 13 —
            # p145 reading 11 and printing stage 11's depth. So a number the
            # header read stands on a page that prints its interval
            # (_step_stage_from_spacing judges those), and an unread one is
            # numbered by place only when its interval lies between the two
            # anchors' own.
            tops = [r["meta"].get("top_m") for r in by_page[p] if r["meta"].get("top_m") is not None]
            if tops:
                if label[p]:
                    continue
                ends = [r["meta"].get("top_m") for q in (pages[i1], pages[i2])
                        for r in by_page[q] if r["meta"].get("top_m") is not None]
                if len(ends) >= 2 and not min(ends) < tops[0] < max(ends):
                    continue
            for r in by_page[p]:
                md = r["meta"]
                was = str(md.get("stage") or "").strip()
                md["stage"] = want
                title = str(md.get("title") or "")
                md["title"] = re.sub(r"^Interval\s+\S+", f"Interval {want}", title) if title else f"Interval {want}"
                md.setdefault("warnings", []).append(
                    f"numbered {want} by its place between stages {s1} and {s2} — "
                    + (f"the header read {was}, out of order" if was else "the header's number did not read"))
                moved += 1
    if moved:
        notes.append(f"{moved} STEP chart(s) numbered by their place in the book, between "
                     f"two numbered pages exactly that many stages apart — their own "
                     f"stage number did not read, or read out of order")
    return moved


def _step_stage_from_spacing(results, notes, tol=0.15, tol_m=1.5, reach=6):
    """STEP charts still unnumbered, or numbered out of order, numbered by depth.

    00347 (#811) prints its stages about 51 m apart, toe first, every chart
    with its interval as text, and has no Daily Stage Summary that reads. Its
    p93 and p94 read "1" and p95, p96 and p98 nothing, and the place rule
    could not number them: p95 and p96 print the same interval, so the pages
    between 17 and 21 do not add up. Their depths do. The anchors are the
    whole-numbered stages whose depths move one way with the number; a chart
    takes the number its depth falls on between the two anchors either side,
    or beyond the last ones by their spacing (at most `reach` stages) — only
    when that is within `tol` of a whole stage and the spacing there agrees
    with the book's within 15%. -> charts numbered."""
    from collections import defaultdict
    step = [r for r in results if r.get("type") == "series"
            and str(r.get("source") or "").startswith("STEP")
            and r["meta"].get("top_m") is not None]
    num = lambda st: int(st) if re.fullmatch(r"\d+", st) else None
    tops = defaultdict(list)
    for r in step:
        n = num(str(r["meta"].get("stage") or "").strip())
        if n is not None:
            tops[n].append(r["meta"]["top_m"])
    pts = sorted((n, ts[0]) for n, ts in tops.items()
                 if all(abs(t - ts[0]) <= tol_m for t in ts))
    if len(pts) < 4:
        return 0
    # One interval per stage is the premise. Two numbers printing one depth
    # now and then is a misread number, and this pass is what puts it back;
    # often, and the book prints its depths some other way.
    by_depth = sorted(d for _n, d in pts)
    shared = sum(1 for a, b in zip(by_depth, by_depth[1:]) if b - a <= tol_m)
    if shared > max(2, 0.1 * len(pts)):
        return 0
    sign = 1 if sum((b[1] - a[1]) < 0 for a, b in zip(pts, pts[1:])) * 2 >= len(pts) - 1 else -1
    # the longest run of anchors whose depth moves the book's way with the number
    best, prev = [1] * len(pts), [-1] * len(pts)
    for a in range(len(pts)):
        for b in range(a):
            if sign * (pts[b][1] - pts[a][1]) > tol_m and best[b] + 1 > best[a]:
                best[a], prev[a] = best[b] + 1, b
    k = max(range(len(pts)), key=lambda a: best[a])
    chain = []
    while k >= 0:
        chain.append(pts[k])
        k = prev[k]
    chain.reverse()
    if len(chain) < 4:
        return 0
    per = lambda a, b: sign * (a[1] - b[1]) / (b[0] - a[0])
    spacing = sorted(per(a, b) for a, b in zip(chain, chain[1:]))
    med = spacing[len(spacing) // 2]
    if med <= 0:
        return 0
    steady = lambda s: abs(s - med) <= 0.15 * med
    owned = dict(chain)

    mid = lambda ss: sorted(ss)[len(ss) // 2]

    def number(d):
        lo = [c for c in chain if sign * (c[1] - d) > tol_m]       # before it
        hi = [c for c in chain if sign * (d - c[1]) > tol_m]       # after it
        if lo and hi:                         # between two anchors
            s, base, first, last = per(lo[-1], hi[0]), lo[-1], lo[-1][0] + 1, hi[0][0] - 1
        elif lo:                              # past the last
            s = mid([per(x, y) for x, y in zip(chain[-4:], chain[-3:])])
            base, first, last = lo[-1], lo[-1][0] + 1, lo[-1][0] + reach
        elif hi:                              # before the first
            s = mid([per(x, y) for x, y in zip(chain[:4], chain[1:4])])
            base, first, last = hi[0], max(1, hi[0][0] - reach), hi[0][0] - 1
        else:
            return None
        if not steady(s):
            return None
        n = base[0] + sign * (base[1] - d) / s
        n_int = int(round(n))
        if abs(n - n_int) > tol or not first <= n_int <= last:
            return None
        return n_int

    moved = 0
    for r in step:
        md = r["meta"]
        was = str(md.get("stage") or "").strip()
        n = num(was)
        if was and n is None:
            continue                              # "1.1": a re-treatment, as printed
        top = md["top_m"]
        if n is not None and n in owned and abs(owned[n] - top) <= tol_m:
            continue                              # an anchor, or agrees with one
        want = number(top)
        if want is None or str(want) == was:
            continue
        # A number that read is moved only when it is plainly not this
        # interval's — a digit dropped ("13" as "1"), or junk ("138"). One
        # stage either way is as likely the depth's misprint as the number's
        # misread: 00349 p101 reads 24 and prints stage 25's interval.
        if n is not None and abs(want - n) < 2:
            continue
        if want in owned and abs(owned[want] - top) > tol_m:
            continue                              # that number prints another interval
        md["stage"] = str(want)
        title = str(md.get("title") or "")
        md["title"] = re.sub(r"^Interval\s+\S+", f"Interval {want}", title) if title else f"Interval {want}"
        md.setdefault("warnings", []).append(
            f"numbered {want} by its interval, {top:g} m, at the book's spacing of "
            f"{med:.1f} m a stage — " + (f"the header read {was}, out of order" if was
                                         else "the header's number did not read"))
        moved += 1
    if moved:
        notes.append(f"{moved} STEP chart(s) numbered by their interval's depth, at the "
                     f"book's own spacing between its numbered stages ({med:.1f} m a "
                     f"stage) — their own stage number did not read, or read out of order")
    return moved


def _step_clock(doc, results, notes):
    """Give a STEP chart that prints no clock the start time its own report
    files for that stage, and check the ones that do print one against it.

    THE CHARTS DISAGREE ABOUT WHAT THEY PLOT AGAINST. The 2017 Shell books
    (00196, 00199) and the 2024 ones draw a wall clock — 19:30, 19:35 … — and
    step1 now reads it. The tiled 2017 books (00183/4/5) and the vector ones
    (00180) draw "Time (min)" against an acquisition clock that restarts
    between job files and whose origin is printed NOWHERE on the page: on
    00184 it runs 615..660 for a stage the report dates 22:32, and 615 minutes
    is not 22:32 past anything the page names. Those pages have no clock to
    read, and read none.

    What every one of these books does print is the Daily Stage Summary's
    "Start Time (hh:mm)" column, one row per stage. That is the filed number —
    for 00664 it matches BCER's FRAC START TIME on all 36 stages to the minute
    — so it is the report's own answer to when the stage began, and stamping
    it beats leaving the file at midnight.

    It is not the same instant as sample 0, and the note says so. Sample 0 is
    where the plot window opens, and across the 140 stages in 00196/00199/
    00664 where the chart prints its own clock AND the sheet files one, the
    window opens within 15 minutes of the filed start on 88% of them and
    within 30 on 98% (00199 stage 12: window 19:26:12, filed 19:19; 00664
    stage 20: window 12:06:06, filed 12:10). So a chart that read its own
    clock KEEPS it — the sheet only fills a blank — and the sheet's DATE is
    taken only where the chart printed none, or where the two already agree
    about the time of day.
    """
    if step_summary is None:
        return
    step = [r for r in results
            if str(r.get("source") or "").startswith("STEP")
            and r.get("type") == "series"]
    if not step:
        return
    try:
        clocks = step_summary.stage_clock(doc)
    except Exception as e:                      # pragma: no cover - defensive
        notes.append(f"STEP stage summary unreadable, so charts keep whatever "
                     f"clock they print themselves — {e}")
        return
    if not clocks:
        return
    filled, redated, missing = 0, 0, []
    for r in step:
        md = r["meta"]
        entry = step_summary.stage_clock_for(clocks, md.get("stage"))
        ours = _hms(md.get("start_time"))
        on_clock = (md.get("start_time") or "") not in ("", "00:00:00")
        if entry is None:
            if not on_clock:
                missing.append(str(md.get("stage") or "?"))
            continue
        if on_clock:
            # The chart read its own clock; only its DATE can still be filled
            # or corrected, and the sheet is allowed to do that ONLY when the
            # two agree about the time of day. They usually do to within a few
            # minutes — but 00664 p130 is titled Interval 22 while plotting a
            # window its own footer dates 07/05 10:57:23, three minutes after
            # interval 21's and three HOURS from the 13:55 the sheet files for
            # 22. Taking the sheet's day there moved a correctly dated chart
            # onto the wrong day. A row that far from the chart is not that
            # chart's row, whatever the numbering says, so it says nothing
            # about its date either.
            day = entry.get("date")
            if not day:
                continue
            printed = _hms(entry["start"]) or 0
            want = _day_shift(day, ours or 0, printed)
            if not md.get("date"):
                # Nothing printed a day, so it is the one that puts this
                # clock between the stages either side of it — not simply
                # the nearest to the filed start. 00243's stage 30 is filed
                # 09-01 00:26 to 23:32 ("got back into stage"), and its chart
                # prints 21:00-23:15: the nearest day put it on 08-31, before
                # stage 29 had begun, and the Lab said stage 30 started 160
                # min before 29 finished. 0 of 1,442 clocked STEP charts open
                # at or after the next stage's filed start.
                # A chart beside it on the page for the same stage that has a
                # day goes first: 00242 p70 prints stage 25's surface plot from
                # 22:34 on 08-24 and its chemical plot from 21:37, an hour
                # earlier because that plot covers stage 24 too. 21:37 is
                # before stage 24's filed start, so the day between the
                # neighbours was 08-25, and the Lab flagged stage 26.
                md["date"] = (_step_twin_day(step, r, clocks, printed)
                              or _step_day_between(clocks, md.get("stage"), ours or 0)
                              or want)
                redated += 1
                continue
            gap = abs((ours or 0) - printed)
            if min(gap, 86400 - gap) > 90 * 60:
                continue                # not this chart's row — leave its own
            if md["date"] != want:
                md["date"] = want
                redated += 1
            continue
        md["start_time"] = entry["start"]
        if entry.get("date"):
            md["date"] = entry["date"]
        filled += 1
    if filled:
        notes.append(
            f"{filled} STEP chart(s) placed on the clock from the report's "
            f"Daily Stage Summary — their time axis is elapsed minutes and "
            f"prints no start of day. That column is the stage's FILED start, "
            f"which the charts that do print a clock show opening within "
            f"about 15 minutes of it, so read these as the stage's start "
            f"time, not as the exact instant of the first sample.")
    if redated:
        notes.append(f"{redated} STEP chart(s) re-dated from the Daily Stage "
                     f"Summary — the day printed under the chart did not "
                     f"match the day the stage is filed under.")
    if missing:
        notes.append(f"stage(s) {', '.join(sorted(set(missing))[:8])} are not "
                     f"in the Daily Stage Summary, so their clock is left "
                     f"blank rather than defaulted to midnight.")


def _step_twin_day(step, r, clocks, filed):
    """r's day from the clocked chart printed on its page for its stage that
    opens nearest the stage's filed time of day (`filed`, seconds), when that
    chart is not r -> 'YYYY-MM-DD', or None. The anchor's day is its own, or
    the day between its neighbours; the others follow it across midnight. A
    plot that also covers the stage before opens far from the filed start and
    is never the anchor."""
    md = r["meta"]
    twins = [o for o in step
             if o.get("page") == r.get("page") and o["meta"].get("stage") == md.get("stage")
             and (o["meta"].get("start_time") or "") not in ("", "00:00:00")]

    def off(o):
        g = abs((_hms(o["meta"]["start_time"]) or 0) - filed)
        return min(g, 86400 - g)
    anchor = min(twins, key=off) if twins else None
    if anchor is None or anchor is r or off(anchor) == off(r):
        return None
    at = _hms(anchor["meta"]["start_time"]) or 0
    day = anchor["meta"].get("date") or _step_day_between(clocks, md.get("stage"), at)
    return _day_shift(day, _hms(md.get("start_time")) or 0, at) if day else None


def _step_day_between(clocks, stage, secs):
    """The one day that puts `secs` (a time of day) at or after the previous
    stage's filed start and before the next one's -> 'YYYY-MM-DD', or None
    when no day, or more than one, does."""
    def at(e):
        if not e or not e.get("date") or _hms(e.get("start")) is None:
            return None
        return datetime.fromisoformat(e["date"]) + timedelta(seconds=_hms(e["start"]))
    nums = {}
    for k in clocks:
        if re.fullmatch(r"\d+", str(k)):
            nums[int(k)] = clocks[k]
    m = re.fullmatch(r"\s*(\d+)\s*", str(stage or ""))
    if not m or int(m.group(1)) not in nums:
        return None
    n = int(m.group(1))
    lo = at(nums.get(max((k for k in nums if k < n), default=None)))
    hi = at(nums.get(min((k for k in nums if k > n), default=None)))
    own = at(nums[n])
    if own is None or lo is None or hi is None:
        return None
    fits = []
    for d in (-1, 0, 1):
        t = datetime.combine(own.date() + timedelta(days=d), datetime.min.time()) \
            + timedelta(seconds=secs)
        if lo <= t < hi:
            fits.append(t.date().isoformat())
    return fits[0] if len(fits) == 1 else None


def _window_tags(windows):
    """{axis window: printed tag} — unique across the windows given, and
    every character of it printed on the page.

    The axis START normally separates two charts of one stage; where it does
    not, widen to start..end (the end's clock alone when both fall on the day
    the start names). Returns None if even that leaves them indistinguishable,
    so the caller can leave the stage alone rather than invent a name for it.
    """
    for widen in (False, True):
        tags = {}
        for w in windows:
            labs = w.split("|")
            tag = labs[0]
            if widen and len(labs) > 1:
                day, _sp, clock = labs[-1].partition(" ")
                tag += ".." + (clock if day == labs[0].split(" ")[0]
                               else labs[-1])
            tags[w] = tag
        if len(set(tags.values())) == len(windows):
            return tags
    return None


def _split_bj_windows(results, notes):
    """Separate BJ charts that share a stage number but not a time axis.

    BJ names an aborted or re-pumped run in the chart title ("Stage 06 Plug
    Slip", "Stage 10.1") and bj1 keeps that suffix in the stage key, which is
    what stops those from merging. A few stages are charted twice with NO
    printed difference whatsoever — a zoomed detail view beside the full
    treatment, or two genuinely separate treatments — so there is no suffix to
    read and both charts land under one key. Every consumer then merges
    same-stage charts by sample index (pipeline_export.build_well, the Lab's
    stageItems), taking the row count from the longest and the meta from the
    first: the short chart's channels win the columns and get padded out to
    the long chart's length, so the block's duration, sample count and time
    axis each describe a different chart.

    Every page of ONE chart — the main plot and the single-series auxiliary
    pages beside it — prints an identical "Mon-DD HH:MM" axis label set, and
    two charts of one stage never do. So a stage carrying more than one window
    is more than one chart. Name each for the window it prints; that is the
    only distinction the report offers, and it beats inventing a "run 2" the
    report never printed.
    """
    by_stage = {}
    for r in results:
        if r.get("source") == "BJ chart":
            by_stage.setdefault(r["meta"].get("stage") or "?", []).append(r)
    for stage, grp in by_stage.items():
        wins = []                       # page order, i.e. chronological
        for r in grp:
            w = r["meta"].get("axis_window") or ""
            if w and w not in wins:
                wins.append(w)
        if len(wins) < 2:
            continue
        tags = _window_tags(wins)
        if not tags:
            notes.append(f"Stage {stage}: {len(wins)} charts under one title "
                         f"whose printed time axes could not be told apart — "
                         f"left merged")
            continue
        # The printed time axis is what TELLS the charts apart, but it is a
        # clock, and a clock does not belong in a stage name: "Stage 10 May-31
        # 14:00" reads as a stage called after a date. The client's rule is
        # that only a printed DESCRIPTION should ever be appended — BJ's own
        # "Plug Slip" or "10.1" already arrive that way from bj1 and never
        # reach here. So the axis still decides the grouping and the order,
        # and the name it produces is a plain occurrence counter.
        order = {w: i for i, w in enumerate(wins)}      # page order = time order
        for r in grp:
            w = r["meta"].get("axis_window") or ""
            if w in tags:
                n = order[w] + 1
                r["meta"]["stage"] = stage if n == 1 else f"{stage} ({n})"
        notes.append(f"Stage {stage} is charted {len(wins)} times under one "
                     f"title with nothing printed to tell them apart — kept "
                     f"separate in chart order as "
                     + ", ".join(f'"{stage}"' if i == 0 else f'"{stage} ({i + 1})"'
                                 for i in range(len(wins)))
                     + f" (time axes: {', '.join(tags[w] for w in wins)})")


def _tile_key(page):
    """The image xrefs a tiled STEP page is built from, when it is one
    (three or more strips as wide as the page) — the identity of its plots.
    None for any other page."""
    try:
        w = float(page.rect.width or 0)
        xr = sorted(im[0] for im in page.get_images(full=True) if im[2] >= 0.3 * w)
    except Exception:
        return None
    return tuple(xr) if len(xr) >= 3 else None


def raster_available():
    return _RASTER_OK and ar.available()


def _bj_totals(doc):
    """doc-level wrapper: the BJ per-interval Totals table as {columns, rows}."""
    for p in range(doc.page_count):
        if bj_summary.is_totals_page(doc[p]):
            tab = bj_summary.parse_totals(doc[p])
            if tab:
                return tab
    return None


# ---------- table normalisation ----------
# Tables come from several parsers, each carrying the source report's own
# formatting. The seconds export has one house style, and a table sitting
# beside it in the same folder should read the same way.

# Which table columns hold a moment in time.
#
# This matched on "_" boundaries, so it caught the schedule parsers' snake_case
# (`start_time`, `date`) and MISSED every column a report actually titles —
# "Date (YYYY-MM-DD)", "Start Time (YYYY-MM-DD hh-mm-ss)", "Job Date". Those
# went out in whatever shape the filing printed them, while the seconds CSV
# beside them used YYYY-mm-dd HH:MM:SS.
# Matched against the name with "_" read as a space, so `start_time` and
# "Start Time" are the same column to this — "_" is a word character, so a
# plain \b would have quietly dropped every snake_case name the schedule
# parsers emit.
_DATE_COL = re.compile(r"\b(start|end|date|time|datetime)\b", re.I)
# ...but a DURATION is not a moment. "Total Pump Time (hh:mm:ss)" and "Down
# Time" hold elapsed spans, and 01:30:00 parsed as a clock would export as
# 1900-01-01 01:30:00 — a date nobody wrote.
_SPAN_COL = re.compile(r"\b(?:down|pump(?:ing)?|total|elapsed|cumulative|"
                       r"shut[- ]?in|treating|per)\b[^)]*\btime\b|"
                       r"\btime\s*(?:/|per)|"
                       r"\btime\b[^)]*\(\s*(?:min|sec|hour)",
                       re.I)
_DT_FORMATS = ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%y %H:%M",
               "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
               "%Y/%m/%d %H:%M", "%d/%m/%Y %H:%M",
               # Halliburton's Treatment Time table writes the clock with
               # hyphens: "2025-08-30 03-16-07"
               "%Y-%m-%d %H-%M-%S", "%Y-%m-%d %H-%M",
               "%m/%d/%Y", "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%y", "%d-%b-%Y",
               "%b %d, %Y", "%d %b %Y",
               # The Frac Detail grid on a Resource Energy Solutions daily
               # completion writes the same m/d/y with HYPHENS, and the
               # WellView table built from it therefore carried "10-19-25"
               # through to the export unformatted. Month first is not an
               # assumption here: page 57 of 01340 prints "Oct 31, 2025" in
               # its own header beside a row reading "10-31-25", and 31 is
               # not a month.
               #
               # LAST in the list on purpose. _fmt_dt returns the first
               # format that parses, so this can only reach a cell that
               # nothing above it matched.
               "%m-%d-%y")


def canon_uwi(raw):
    """'202/D-069-A/094-G-07/00' -> '202D069A094G0700', matching the UWI the
    seconds export writes. Separators vary by report; the canonical form does
    not."""
    return re.sub(r"[^0-9A-Za-z]", "", str(raw or "")).upper()


def _fmt_dt(v):
    """Report date/time -> 'YYYY-mm-dd HH:MM:SS', the seconds DATETIME format.
    Anything unparseable is returned untouched: these cells sometimes hold
    spillover text from the table above rather than a date."""
    s = str(v or "").strip()
    if not s:
        return v
    for f in _DT_FORMATS:
        try:
            return datetime.strptime(s, f).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return v


# What a table IS, independent of which provider printed it. The client asks
# for "the schedule" and gets a list of thirteen titles with no marker on any
# of them — Halliburton alone prints 14 tables per filing. Classifying once,
# centrally, from the title lets the Lab group them and lets a schedule export
# select them without every call site having to agree on a convention.
#
# Built from the 37 distinct titles the corpus actually produces, plus the
# schedule titles the parsers define: ifs_tables' "Pumping Schedule (design)"
# and "Stage Summary (pumped schedule)", hal1_tables' deferred "Actual Design
# (pump schedule)", and Canyon's per-substage log.
_KIND_RULES = [
    ("schedule", re.compile(r"pump(?:ed|ing)?\s+schedule|\bschedule\b|"
                            r"job design|actual design", re.I)),
    ("log", re.compile(r"\b(?:event\s+log|treatment\s+log|time\s*log|"
                       r"timetracker)\b", re.I)),
    ("summary", re.compile(r"summary|summaries|totals|treatment details|"
                           r"completion details|per-stage engineering", re.I)),
]


def table_kind(title):
    """-> 'schedule' | 'log' | 'summary' | 'other'.

    Order matters: "Stage Summary (pumped schedule)" is a SCHEDULE that has
    the word summary in it, so schedule is tested first.
    """
    t = str(title or "")
    for kind, pat in _KIND_RULES:
        if pat.search(t):
            return kind
    return "other"


_VARIANT_STAGE = re.compile(r"^(.*?)\s+(Surface|BH)$")
# the four channels a Calfrac stage is supposed to carry
_CANON4 = frozenset(("Tr Press", "Slurry Rate", "WH Prop Conc", "BH Prop Conc"))


def _drop_chemical_only(results, notes):
    """A chart carrying no treatment channel is not a second stage.

    Liberty and BJ print each stage twice: a treatment plot, then a chemical
    plot on the very next page. Both are captioned with the same stage, so
    they arrive as two charts under one key — 01792 has 106 charts for 53
    stages, 00627 has 42 for 21, and every single key is doubled.

    Carmine, #553: "it is double plotting the stages with the 2nd one being
    the chemical, we should only display OUR TERMS."

    The rule is the same for both providers and needs no template knowledge:
    resolve each chart's channels through the alias table, and if a chart
    contributes NOT ONE of the four canonical channels while a sibling under
    the same stage does, it is the chemical sheet. It is dropped rather than
    merged, because merged it brings only channels that never export and
    never draw in Our Terms, while dragging its page into the stage's source
    list and behind the ghost overlay.

    Guarded so it can only ever remove a chart that adds nothing: if NO chart
    under a key carries a canonical channel, every one is kept — a chemicals-
    only well still comes through exactly as before.
    """
    canon = set(pe.CANON)

    def treats(r):
        for name in (r.get("data") or ()):
            c = aliases.canon(name)
            if (c or name) in canon:
                return True
        return False

    groups = {}
    for r in results:
        if r.get("type") != "series":
            continue
        groups.setdefault((r.get("source"), str((r.get("meta") or {}).get("stage"))),
                          []).append(r)
    drop_ids = set()
    for (_src, stage), g in groups.items():
        if len(g) < 2:
            continue
        keep_ids = {id(r) for r in g if treats(r)}
        if not keep_ids or len(keep_ids) == len(g):
            continue                       # nothing to choose, or nothing spare
        drop_ids |= {id(r) for r in g if id(r) not in keep_ids}
    dropped = len(drop_ids)
    if drop_ids:
        results[:] = [r for r in results if id(r) not in drop_ids]
    if dropped:
        notes.append(f"{dropped} chemical-only chart(s) set aside: each shared a "
                     f"stage with a treatment chart and carried none of the four "
                     f"channels, so it doubled the stage without adding a reading")
    return results


def _grid_run(runs):
    """Which of a zone's runs the Treatment Summary grid's column times.

    The one whose own pages print the grid's day, when exactly one does;
    otherwise the first, as it always was. Each run is {"Surface": r,
    "BH": r}; the day a page printed is kept as "date_was" by the clock fill.
    """
    if len(runs) < 2:
        return 0
    hits = []
    for i, g in enumerate(runs):
        for s in g.values():
            md = (s or {}).get("meta") or {}
            if md.get("grid_date") and md.get("date_was") == md["grid_date"]:
                hits.append(i)
                break
    return hits[0] if len(hits) == 1 else 0


def _note_grid_days(results, notes):
    """Say which charts went out on the grid's day rather than their own."""
    moved = sorted({str(md.get("stage") or "?")
                    for md in ((r.get("meta") or {}) for r in results)
                    if md.get("clock_from") == "treatment summary"
                    and md.get("date_was") and md.get("grid_date")
                    and md.get("date") == md["grid_date"] != md["date_was"]},
                   key=_stage_sort_key)
    if moved:
        notes.append(f"stage(s) {', '.join(moved[:10])}"
                     + (", …" if len(moved) > 10 else "")
                     + " take the day the Treatment Summary grid gives with "
                       "their start time; the chart's own date is a day off it.")


def _pick_variant(results, notes):
    """One chart per zone where Calfrac printed the zone twice.

    Calfrac prints each zone as a "… Surface" sheet and a "… Bottom Hole"
    sheet. Both are real and both carry Treating Pressure with DIFFERENT
    values, which is why they are kept under separate keys — merged, that
    channel ends up holding two recordings (#341). But that left the question
    of which of the two IS the stage unanswered, and both were exported.

    Carmine's rule, #550: "we should be getting the stage label from the
    surface and using the bottom if the surface only has one conc curve; if
    the surface chart has our 4 curves we use it". On 00100 the Surface sheet
    for zone 2 carries Tr Press, Slurry Rate and ONE conc — the reading he
    wants there is the Bottom Hole sheet.

    So: Surface wins when it carries all four canonical channels, otherwise
    Bottom Hole does. Only zones that printed BOTH are touched — a zone with
    one sheet has nothing to choose between and is left exactly as it was —
    and the sheet not chosen is named in the notes rather than dropped
    silently.
    """
    # Grouped by zone and then split by PAGE ORDER, because a zone can be
    # treated twice and the report prints it twice. 00886 prints zones 1..31
    # with none missing and 35 Surface sheets: zones 1, 13, 17 and 30 each
    # ran twice. Its Bottom Hole sheets print no zone number of their own at
    # all and inherit the page before them, so the sheets arrive
    # Surface(13), BH(13), Chemicals(13), ... Surface(13), BH(13).
    #
    # Keyed on kind alone, a dict kept whichever Surface and whichever BH came
    # last and dropped only those, pairing sheets from DIFFERENT treatments
    # and stranding the rest: Carmine got zone 13 as "13", "13 Surface" and
    # "13 BH" together and reported it (#617). Walking page order pairs each
    # Surface with the Bottom Hole that follows IT, which is the only pairing
    # the layout actually supports.
    groups = {}
    for r in sorted(results, key=lambda x: (x.get("page") is None,
                                            x.get("page") or 0)):
        if r.get("type") != "series" or r.get("source") != "CalFrac chart":
            continue
        m = _VARIANT_STAGE.match(str((r.get("meta") or {}).get("stage") or ""))
        if not m:
            continue
        base, kind = m.group(1), m.group(2)
        runs = groups.setdefault(base, [])
        # A Surface sheet opens a treatment. A Bottom Hole sheet joins the one
        # open, and opens its own only if it arrived first.
        #
        # ...and a Surface sheet joins a Bottom Hole sheet that arrived first
        # when the two are provably one window: the page directly before it,
        # cut from the same multi-zone plot at the same instant (the Bottom
        # Hole sheet borrowed this Surface sheet's cuts). 00221 files zones
        # 15-24 as p96 Bottom Hole then p97 Surface, and every one of those
        # zones came out twice, "15 BH" and "15 Surface", one on top of the
        # other. Without that proof a reversed pair is still left alone.
        lone_bh = None
        if kind == "Surface" and runs and "BH" in runs[-1] and \
                "Surface" not in runs[-1]:
            lone_bh = runs[-1]["BH"]
        md, bm = r.get("meta") or {}, (lone_bh or {}).get("meta") or {}
        if lone_bh is not None and r.get("page") is not None and \
                lone_bh.get("page") == r["page"] - 1 and \
                md.get("zone_span") is not None and \
                bm.get("zone_span") == md.get("zone_span") and \
                (bm.get("date"), bm.get("start_time")) == \
                (md.get("date"), md.get("start_time")):
            pass
        elif kind == "Surface" or not runs or "BH" in runs[-1]:
            runs.append({})
        runs[-1][kind] = r

    dropped, unclocked = [], []
    for base, runs in sorted(groups.items()):
        owner = _grid_run(runs)
        for n, g in enumerate(runs):
            surf, bh = g.get("Surface"), g.get("BH")
            if not surf or not bh:
                continue
            # A second treatment of one zone must not be labelled the same as
            # the first: every consumer merges same-stage charts by sample
            # index (pipeline_export.build_well, the Lab's stageItems), so two
            # treatments under one key fuse into a chart belonging to neither
            # — the failure bj1's own comment describes for a re-pumped stage.
            # CalFrac prints no suffix of its own, unlike BJ's "10.1" and
            # STEP's "1.2", so one is added; stage_num reads the leading
            # integer, so it still sorts beside its zone.
            label = base if n == 0 else f"{base} ({n + 1})"
            n_surf = len(_CANON4 & set(surf.get("data") or ()))
            keep, drop = (surf, bh) if n_surf == len(_CANON4) else (bh, surf)
            keep["meta"]["stage"] = label
            # The Treatment Summary grid times a zone once, in its one
            # column, and every run was looked up there under the bare
            # number: a second run took the first run's start, two charts at
            # one instant (00858 p281/p285 print one zone number over two
            # different charts; 00886 charts zone 1 on two days and both
            # took the grid's one start). The
            # column belongs to the run _grid_run names, and the others go
            # back to the date their own pages print, with no start time.
            if len(runs) > 1 and n != owner and any(
                    (s.get("meta") or {}).get("clock_from") ==
                    "treatment summary" for s in (surf, bh)):
                for s in (surf, bh):
                    sm = s["meta"]
                    sm["start_time"] = ""
                    sm.pop("clock_from", None)
                    if sm.get("date_was"):
                        sm["date"] = sm["date_was"]
                unclocked.append(label)
            # The two sheets are one zone at one time, so a date or clock
            # printed on either belongs to both — and only ONE of them prints
            # it. The Bottom Hole sheet of an MView zone carries no "March 1,
            # 2022" line, so whenever it won this choice the stage lost its
            # date on the way out: 17 of 41 charts dated on 00339, 22 of 39 on
            # 00342. Filled only where the kept sheet has nothing, so the
            # sheet we chose still speaks for itself wherever it can.
            for field in ("date", "start_time"):
                if not str(keep["meta"].get(field) or "").strip():
                    borrowed = str((drop.get("meta") or {}).get(field)
                                   or "").strip()
                    if borrowed:
                        keep["meta"][field] = borrowed
            dropped.append((label, "Surface" if drop is surf else "BH",
                            "Surface" if keep is surf else "BH", n_surf))
            # by identity — see _drop_chemical_only: == on these dicts can
            # reach a numpy `samples` array and raise
            _d = id(drop)
            results[:] = [r for r in results if id(r) != _d]
    # A zone that printed ONE sheet in the whole filing has nothing to choose
    # between, but its tag is still the sheet's name, not the stage's: it went
    # out as "1 Surface" where its paired neighbours went out as "1", "2"
    # (Carmine, #580).
    # Only the clean case is stripped — one run, one sheet, and no other chart
    # already under the bare number — so a reversed pair the walk above could
    # not prove ("15 BH" then "15 Surface") stays as two honest keys.
    taken = {str((r.get("meta") or {}).get("stage") or "") for r in results
             if r.get("type") == "series" and r.get("source") == "CalFrac chart"}
    for base, runs in groups.items():
        if len(runs) != 1 or len(runs[0]) != 1 or not base or base in taken:
            continue
        (only,) = runs[0].values()
        only["meta"]["stage"] = base
    if dropped:
        bits = ", ".join(f"{b} (kept {k})" for b, _d, k, _n in dropped)
        notes.append(f"Calfrac prints each zone twice; kept one sheet per "
                     f"treatment — Surface when it carries all four channels, "
                     f"Bottom Hole otherwise: {bits}")
    retreats = sorted(b for b in groups if len(groups[b]) > 1)
    if retreats:
        notes.append(f"zone(s) {', '.join(retreats)} were treated more than "
                     f"once and the report prints each run separately; the "
                     f"later runs are labelled \"N (2)\" so they stay their "
                     f"own charts instead of merging into the first.")
    if unclocked:
        notes.append(f"{', '.join(unclocked)}: the Treatment Summary grid "
                     f"times each zone once, so these later runs have no "
                     f"start time of their own and are left without one.")
    return results


# A table's stage column: the Lab's own Stage Number term, plus the bare
# "Interval" Canyon prints, admitted only when its values are numbers.
_STAGE_COL = re.compile(r"^\s*(stage(\s*(no\.?|number|#|_number))?|zone\s*#?|interval\s*#?)\s*$", re.I)
_LABEL_COL = re.compile(r"stage\s*label|interval\s*label", re.I)
_HAS_DATE = re.compile(r"\bdate\b", re.I)
_HAS_START = re.compile(r"\bstart\b", re.I)


_INTERVAL_RE = re.compile(r"(-?[\d,]+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?[\d,]+(?:\.\d+)?)")


def _parse_interval(text):
    """'2,702.50-2,802.50 m' / '4055.65 - 4056.65 m' -> (top_m, base_m), or
    (None, None). Metres are what every template prints; feet would need a
    unit on the page and none has printed one."""
    m = _INTERVAL_RE.search(str(text or ""))
    if not m:
        return None, None
    try:
        a, b = (float(m.group(1).replace(",", "")), float(m.group(2).replace(",", "")))
    except ValueError:
        return None, None
    return (min(a, b), max(a, b))


def _set_depth(meta, top=None, base=None):
    """Stage depth on the meta, when the page gave one: top_m <= base_m, a
    single depth as both. Never overwrites a depth already there."""
    if meta.get("top_m") is not None or meta.get("base_m") is not None:
        return
    if top is None and base is None:
        return
    if top is None:
        top = base
    if base is None:
        base = top
    meta["top_m"], meta["base_m"] = float(min(top, base)), float(max(top, base))


# "Top Depth (m)", "Bottom Depth (mKB)", CalFrac's "Interval Top (m)",
# a bare "MD (m)" — a column named for a depth, or a top / bottom in metres
_DEPTH_COL = re.compile(r"depth|\b(?:interval|perf|zone)\s*(?:top|bottom|base)\b"
                        r"|\b(?:top|bottom|base)\s*\(\s*m|\bMD\s*\(", re.I)
_TOP_COL = re.compile(r"\btop\b|\bfrom\b|\bupper\b", re.I)
_BASE_COL = re.compile(r"\bbottom\b|\bbase\b|\bto\b|\blower\b", re.I)


def _join_stage_depth(results):
    """A chart that printed no depth takes it from a table that did, by
    stage number: the BJ Totals table's "Top Depth (m)", Peloton's Top /
    Bottom Depth, the FracR sheet's depth. Only where the chart has none,
    and only where the table's stage numbers are real stage numbers.

    The well view draws each stage at its depth along the lateral; a stage
    with none is placed by order and says so, so this join is what turns a
    BJ or Halliburton book from "placed" into "measured".
    """
    depth = {}
    for r in results:
        if r.get("type") != "table":
            continue
        cols = list(r.get("columns") or [])
        si = next((i for i, c in enumerate(cols) if _STAGE_COL.match(str(c))), None)
        if si is None:
            # the same spilt heading _bj_clock allows for: "SURFACTANT,
            # FraCare FBS 200 Interval #" (00575)
            si = next((i for i, c in enumerate(cols)
                       if re.search(r"\b(?:Interval|Stage)\s*#?\s*$", str(c), re.I)
                       and len(str(c)) < 60), None)
        if si is None:
            continue
        di = [i for i, c in enumerate(cols) if _DEPTH_COL.search(str(c))]
        if not di:
            continue
        ti = next((i for i in di if _TOP_COL.search(str(cols[i]))), None)
        bi = next((i for i in di if _BASE_COL.search(str(cols[i]))), None)
        if ti is None and bi is None:
            ti = di[0]
        for row in r.get("rows") or []:
            if si >= len(row):
                continue
            n = pe.stage_num(row[si])
            if n >= 10 ** 9 or n in depth:
                continue
            vals = []
            for i in (ti, bi):
                v = None
                if i is not None and i < len(row):
                    try:
                        v = float(str(row[i]).replace(",", ""))
                    except ValueError:
                        v = None
                vals.append(v)
            if vals[0] is not None or vals[1] is not None:
                depth[n] = (vals[0], vals[1])
    if not depth:
        return
    for r in results:
        if r.get("type") != "series":
            continue
        m = r.get("meta") or {}
        n = pe.stage_num(str(m.get("stage") or ""))
        if n in depth:
            _set_depth(m, *depth[n])


def _join_stage_meta(results):
    """Every table with a stage column carries the stage's label, date and
    start time from the chart list — the three things the Lab's stage list
    shows and the table CSVs left blank on every template (Carmine,
    2026-09-14).

    Only where the table prints no column of its own for it: a sheet with
    its own Start Time keeps it and gets nothing added. Only where the charts
    sharing that stage number AGREE — STEP's surface and chemical charts of
    one stage do, CalFrac's Surface and BH sheets do, and a stage charted
    twice on two clocks (BJ 00636's "5" and "5 (2)") does not, and stays
    blank rather than guessed. The Surface/BH suffix is a chart type, not
    part of the stage's name (#546), and is dropped from the label. A chart
    without a date or with the 00:00:00 default contributes nothing, so a
    blank here still means the file did not say.
    """
    charts = {}
    for r in results:
        if r.get("type") != "series":
            continue
        m = r.get("meta") or {}
        lab = str(m.get("stage") or "").strip()
        n = pe.stage_num(lab)
        if n >= 10 ** 9:
            continue
        v = _VARIANT_STAGE.match(lab)
        if v:
            lab = v.group(1).strip()
        date = str(m.get("date") or "").strip()
        start = str(m.get("start_time") or "").strip()
        if not date:
            start = ""                                # the default, not a clock
        charts.setdefault(n, []).append((lab, date, start))
    agreed = {}
    for n, seen in charts.items():
        labs = {x[0] for x in seen}
        dates = {x[1] for x in seen if x[1]}
        starts = {x[2] for x in seen if x[2]}
        agreed[n] = (labs.pop() if len(labs) == 1 else "",
                     dates.pop() if len(dates) == 1 else "",
                     starts.pop() if len(starts) == 1 else "")
    if not agreed:
        return
    for r in results:
        if r.get("type") != "table":
            continue
        cols = list(r.get("columns") or [])
        rows = [list(x) for x in (r.get("rows") or [])]
        si = next((i for i, c in enumerate(cols) if _STAGE_COL.match(str(c))), None)
        if si is None or not rows:
            continue
        vals = [str(row[si]).strip() for row in rows if si < len(row) and str(row[si]).strip()]
        if not vals or sum(pe.stage_num(v) < 10 ** 9 for v in vals) < 0.6 * len(vals):
            continue
        add = []
        if not any(_LABEL_COL.search(str(c)) for c in cols):
            add.append(("Stage Label", 0))
        if not any(_HAS_DATE.search(str(c)) for c in cols):
            add.append(("Date", 1))
        if not any(_HAS_START.search(str(c)) for c in cols):
            add.append(("Start Time", 2))
        if not add:
            continue
        names = [a for a, _ in add]
        out_rows = []
        for row in rows:
            n = pe.stage_num(row[si]) if si < len(row) else 10 ** 9
            meta = agreed.get(n, ("", "", ""))
            extra = [meta[k] for _, k in add]
            out_rows.append(row[:si + 1] + extra + row[si + 1:])
        r["columns"] = cols[:si + 1] + names + cols[si + 1:]
        r["rows"] = out_rows
        r["stage_meta_joined"] = names


def _normalise_tables(results, filename=None):
    fallback = pe.filename_uwi(filename) if filename else ""
    for r in results:
        if r.get("type") != "table":
            continue
        r["kind"] = table_kind(r.get("title"))
        cols = list(r.get("columns") or [])
        rows = [list(x) for x in (r.get("rows") or [])]
        for i, c in enumerate(cols):
            name = str(c).replace("_", " ")
            if not _DATE_COL.search(name) or _SPAN_COL.search(name):
                continue
            for row in rows:
                if i < len(row):
                    row[i] = _fmt_dt(row[i])
        if not any(str(c).strip().lower() == "uwi" for c in cols):
            uwi = fallback or canon_uwi(r.get("uwi"))
            cols = ["UWI"] + cols
            rows = [[uwi] + row for row in rows]
        elif fallback:
            # Same rule as build_well (#517) for a table that prints its own
            # UWI column. Guarded on the column holding ONE well: a pad or
            # multi-well summary legitimately lists several, and overwriting
            # those with the file's own UWI would merge different holes.
            i = next(i for i, c in enumerate(cols)
                     if str(c).strip().lower() == "uwi")
            vals = {str(row[i]).strip() for row in rows
                    if i < len(row) and str(row[i]).strip()}
            if len(vals) <= 1:
                for row in rows:
                    if i < len(row):
                        row[i] = fallback
        r["columns"], r["rows"] = cols, rows


def _stage_log_table(doc, results, notes):
    """The operator's daily time log as a stage table — last resort only.

    daily_ops.index() has always been read for one thing: a clock to date a
    chart the vendor's own sheet failed to date. On a filing that carries NO
    vendor charts there is nothing to date, so the stage times were parsed
    and then dropped on the floor. 00654 and 00677 are 115 and 128 pages of
    Peloton daily reports holding 41 and 47 dated stage starts, and both
    exported nothing whatsoever.

    Reached only when the document produced no series and no table, so it can
    never compete with a vendor's own stage summary — where one exists this
    is the poorer reading of the same stages and should not be offered.

    One combined column rather than a date and a clock: _normalise_tables
    formats date-ish columns to the seconds DATETIME the exporter expects,
    and a bare 'HH:MM:SS' with no day in it parses as 1900-01-01.
    """
    try:
        idx = daily_ops.index(doc)
    except Exception as e:
        notes.append(f"Daily report time log unreadable — {e}")
        return
    if not idx:
        return
    title = "Stage time log (operator daily report)"
    results.append({
        "type": "table", "title": title, "well": "", "uwi": "",
        "formation": "",
        "columns": ["Stage", "Start"],
        "rows": [[str(s), f"{idx[s]['date']} {idx[s]['start']}"]
                 for s in sorted(idx)],
        "source": title})
    notes.append(
        f"{len(idx)} stage start time(s) read from the operator's daily "
        f"reports. This filing carries no vendor treatment charts, so the "
        f"daily time log is the only stage record in it.")


def _daily_ops_fill(doc, results, notes):
    """Last resort: date and clock a chart from the OPERATOR's daily report.

    Every vendor reader dates its charts from a sheet the vendor prints, and
    when that sheet is not in the document the reader has nothing. Measured
    over 60 files on both drives: SLB PRC charts are dated 43% of the time and
    CalFrac charts clocked 71%, and the failures are whole FILES rather than
    scattered stages — 00020 and 00027 are 81 charts each, every one dated and
    not one carrying a start time, because neither document contains a
    Treatment Summary grid at all and their charts plot elapsed minutes.

    The operator files a daily report whoever pumped the job, and its time log
    names the stage in the row that fracced it. So this reads across vendors
    where the vendor sheets cannot. On the three worst files it supplies 62,
    54 and 29 stages that had none.

    LAST. It never overwrites a date or a clock that something else already
    established — the chart's own axis first, then the vendor's sheet, then
    this. Where the chart prints a clock the two can be compared, which is how
    the lost-PM bug surfaced (00121: 30 of 33 agree); where the chart plots
    elapsed minutes there is nothing to check against, so the note says where
    the value came from rather than letting it pass as the chart's own.
    """
    want = [r for r in results
            if "meta" in r and (not (r["meta"].get("date") or "").strip()
                                or (r["meta"].get("start_time")
                                    or "00:00:00") == "00:00:00")]
    if not want:
        return
    try:
        idx = daily_ops.index(doc)
    except Exception as e:
        notes.append(f"daily operations report unreadable — {e}")
        return
    if not idx:
        return
    dated = clocked = 0
    for r in want:
        md = r["meta"]
        try:
            stage = int(re.sub(r"\D", "", str(md.get("stage") or "")) or 0)
        except ValueError:
            continue
        # A lettered stage is a DISTINCT treatment — "4A" and "4B" are two
        # jobs at two times — and the log is keyed by the bare number, so
        # stamping both from one row would date one of them wrongly. 00121
        # charts 28 b, 44 HRF, 44 A, 48 HRF and 48, and those are exactly the
        # stages where the log and the chart clock disagree.
        if re.search(r"[A-Za-z]", str(md.get("stage") or "")):
            continue
        # ...and so is a later run, "3 (2)": the digits run together as 32,
        # and stage 32's row is no answer for zone 3's second treatment
        if re.search(r"\(\d+\)\s*$", str(md.get("stage") or "")):
            continue
        entry = idx.get(stage)
        if not entry:
            continue
        if not (md.get("date") or "").strip():
            md["date"] = entry["date"]
            dated += 1
        if (md.get("start_time") or "00:00:00") == "00:00:00":
            md["start_time"] = entry["start"]
            clocked += 1
    if dated or clocked:
        notes.append(
            f"{dated} stage(s) dated and {clocked} placed on the clock from "
            f"the operator's daily report — the chart and the vendor summary "
            f"gave neither. These times are the report's, not the chart's.")


def extract_document(doc, sample_sec=1.0, enable_raster=True, filename=None,
                     on_page=None, fix_text=None):
    """Run every template over `doc` (a fitz.Document). -> (results, notes).

    `filename` (when known) supplies a chunk-independent year hint for chart
    systems whose plots label only month-day (BJ-1).

    `on_page(done, total)` is called as each page is finished, so a caller can
    report progress on a long report instead of blocking silently."""
    results, notes = [], []
    npages = len(doc)
    raster = enable_raster and raster_available()

    # CalFrac multi-zone "Progress" charts need the zone-time tables, but most
    # documents have none — read them the first time a Progress page turns up
    _zone_times = [None]
    # each Multiple-Zone sheet's printed "Job Date:", read alongside them
    _sheet_dates = [None]
    # the last captioned Progress page, so its uncaptioned twin can borrow its
    # zones AND its cut positions
    _last_progress = [None]
    # an uncaptioned Bottom Hole zone page left whole, waiting to see whether
    # its captioned Surface twin comes AFTER it (see where it is used)
    _bh_orphan = [None]
    # a captioned zone page left whole, waiting to see whether the Bottom
    # Hole twin behind it can be cut where it could not
    _capt_whole = [None]
    # the Treatment Summary grid's per-zone start time and Job Date, read once
    # per document and only when a CalFrac chart actually needs it
    _zone_clocks = [None]
    # schematic/table pages that draw like charts — reported as one line, not
    # one per page: a 171-page report has dozens and they are not errors
    _not_charts = []
    _bj_unnumbered = []      # BJ chart pages whose title names no stage
    # IFS pages that name an interval and carry the chart as a BITMAP instead
    # of vector art. The reader is a vector reader, so it finds no strokes and
    # the page is skipped — which is correct, but it used to happen in total
    # silence: 00611's Interval 27 vanished with no note and no error, and the
    # only reason anyone noticed is that Carmine counts sequential stages
    # (#557). [(page, label)], reported as one line.
    _ifs_raster = []
    # STEP plots that could not be read, {reason: [pages]} — one line per
    # cause rather than one per page, the same shape as _trican_drops.
    _step_skips = {}
    # STEP tiled pages that carry the SAME images as the page before them:
    # 00180-1021 prints stages 13, 17 and 24 twice over (p108=p109,
    # p114=p115, p123=p124 by image xref), and each pair came through as two
    # charts of one stage with identical samples. {tile key: page}, [(page,
    # page it reprints)].
    _step_seen, _step_reprints = {}, []
    # the zones a scanned MView Surface page named, for the Bottom Hole page
    # behind it, which prints no caption (the same borrowing _split_progress
    # does for the vector pages)
    _scan_zones = [None]
    # Channels a Trican layout-B page traced and then had to drop. extract_
    # image_b has always built these and nothing ever read them, so a chart
    # that came back with three of its five channels said nothing about the
    # other two — #564, where both proppant concentrations were missing from
    # all 23 stages of 00583 and the report Carmine filed had no clue in it.
    # {note text: [pages]}, so 23 pages of the same cause read as one line.
    _trican_drops = {}
    # layout-A chemical charts, held out of the results until the timing
    # passes are done with the treatment charts (_trican_chem_follow)
    _tri_chem = []
    # the Hal-1 EVENT LOG, read once per document and only when a raster
    # treatment plot actually needs a calendar to date itself against
    _hal_events = [None]
    # the SLB Stimulation Service Reports, same idea and same reason: the PRC
    # chart page prints no date anywhere on it (#574)
    _slb_service = [None]

    # year hint from the COMP filename survives client-side page chunking
    yhint = bj1.filename_year(filename)
    if yhint:
        try:
            doc._bj1_year_hint = yhint
        except Exception:
            pass

    # --- Leucrotta acquisition charts (whole-document, stitched by stage) ---
    if any(lc.detect(doc[p]) for p in range(npages)):
        try:
            groups = lc.extract_document(doc)
        except Exception as e:
            groups = []
            notes.append(f"Leucrotta charts failed — {e}")
        for g in groups:
            t0 = g["t0_seconds"]
            start = (f"{int(t0 // 3600) % 24:02d}:"
                     f"{int(t0 % 3600 // 60):02d}:{int(t0 % 60):02d}")
            meta = {"title": f"Stage {g['stage']}", "uwi": g["well"],
                    "stage": str(g["stage"]), "date": g["date"],
                    "start_time": start,
                    "duration_min": len(g["samples"]) / 60.0, "warnings": []}
            results.append(_series(meta, g["samples"], g["data"],
                                   "acquisition chart (Leucrotta-style)",
                                   page=(g.get("pages") or [None])[0],
                                   units=g["units"]))
        if groups:
            notes.append(f"{len(groups)} stage(s) from acquisition chart pages.")

    # --- per-page chart templates ---
    for pno in range(npages):
        if on_page is not None:
            try:
                on_page(pno, npages)
            except Exception:
                pass                      # progress must never break a run
        page = doc[pno]
        text = page.get_text()
        if lc.detect(page) or sk.detect(page):
            continue                                    # handled elsewhere

        # An IFS filing whose labels are outlines carries no text at all, so
        # this gate — and every gate below it — was false on all 116 chart
        # pages of 00148. ifs._page_text OCRs only such a page; one with a
        # text layer is read exactly as before.
        # Matched WITHOUT case. Builds to v4.6.3 print "(IFS v4.6.3)"; v6
        # prints "(IFS V6.0.0)", and a literal lowercase test read the whole
        # v6 family as some other document — 00084 carries the marker on 238
        # pages and this gate saw none of them (Carmine, #612).
        _ifs_text = text if _IFS_MARK.search(text) else (
            ifs._page_text(page) if len(text.strip()) < 40 else text)
        if _IFS_MARK.search(_ifs_text):
            text = _ifs_text
            # "Entire Treatment" is the v4.3.1 wording; v4.6.3 titles the same
            # page "Interval 1 – Main Treatment". Requiring the older phrase
            # dropped every chart in the newer reports — 24 of 36 IFS files
            # came back "no extractable data" with no note explaining it,
            # because the skip below is silent. Carmine's alias table already
            # lists both under Hal-2's chart_headers_include.
            # The clock-label count stays: it is what rejects the table of
            # contents, which also names intervals and carries the IFS footer.
            # The interval identifier can carry a letter — a re-frac is filed
            # as "Interval 4A". Matching bare digits here did not merge those
            # charts, it DROPPED them: 00001 prints intervals 1, 2, 3, 4A, 4B,
            # 5A, 5B, 6A, 6B and 7, and only 1, 2, 3 and 7 came out — six of
            # its ten intervals produced nothing at all, silently, through the
            # same no-note skip the comment above describes.
            titled = re.search(
                r"Interval\s+(\d{1,3}[A-Za-z]?)\s*[-\u2013\u2014]\s*(?:Entire|Main)\s+"
                r"Treatment", text)
            # v4.2.0 names no interval at all — the section number carries it
            sect = None if titled else ifs.section_stage(page)
            if (titled or sect) and \
               len(re.findall(r"\b\d{1,2}:\d{2}\b", text)) >= 3:
                try:
                    meta, samples, data, chinfo = ifs.extract_page(page)
                    if sect and not getattr(meta, "stage", None):
                        meta.stage = str(sect[0])
                    units = {k: v["unit"] for k, v in chinfo.items()}
                    labels = {k: v["label"] for k, v in chinfo.items()}
                    results.append(_series(_md(meta), samples, data,
                                           "Halliburton IFS chart", pno + 1,
                                           units, labels,
                                           geom=getattr(meta, "geom", None),
                                           scales=getattr(meta, "axes", None),
                                           frames=getattr(meta, "axes_frame", None)))
                except Exception as e:
                    notes.append(f"p{pno + 1}: IFS chart failed — {e}")
            elif (titled or sect) and _has_big_image(page):
                # An IFS page that names an interval and prints no clock is
                # normally the table of contents, which lists every interval
                # title in the report and is right to be skipped — that is what
                # the clock count above is for. A page carrying a LARGE image
                # is a different animal: the chart IS there, rendered as a
                # bitmap rather than drawn. 00611 p261 is Interval 27 in three
                # 2702px images and ONE vector path, against 192 paths and
                # 32,936 items on the vector chart page beside it. No reader
                # covers that layout yet, so the interval genuinely produces
                # nothing — but it must not do so in silence, which is the same
                # defect as #564 and 00183: an honest gap and a parser failure
                # look identical when neither says anything.
                _ifs_raster.append(
                    (pno + 1,
                     f"Interval {titled.group(1)}" if titled
                     else f"section {sect[0]}"))
            continue

        if slb.detect(page):
            try:
                for meta, samples, data, units in \
                        slb.extract_page_blocks(page, sample_sec):
                    # A PRC chart carries a clock and no calendar: its own axis
                    # says where sample 0 sits, nothing on the page says which
                    # DAY. _zone_sheet_start answers that from a "Zone N
                    # Summary" sheet, and the AER Montney filings print none —
                    # 00011 has 54 Stimulation Service Reports and zero Zone
                    # Summaries, so all 52 of its intervals came through
                    # undated. Carmine, #574: "were Stimulation Service Report
                    # page exsist we should be the date there", which is what
                    # his corpus notes have said per file all along.
                    #
                    # Read once per document, and only when a chart actually
                    # arrives without a date — a filing whose zone sheets
                    # already answered pays nothing.
                    if not getattr(meta, "date", ""):
                        if _slb_service[0] is None:
                            try:
                                _slb_service[0] = slb.service_report_dates(doc)
                            except Exception:
                                _slb_service[0] = ({}, {})
                        _by_num, _by_label = _slb_service[0]
                        # BY LABEL first. A number is not always the whole name
                        # of a treatment: 00021 charts "50" and "50 High Rate
                        # Flush" as two stages and prints a service report for
                        # each, a day apart, and it re-treats five intervals as
                        # "20b", "23B", "25b", "34B Hi Rate Flush" and "38B".
                        # Keyed by number those nine charts came through with
                        # no date at all — the two 50s and the two 51s because
                        # their reports disagreed and the interval was dropped,
                        # the five letters because int("20 b") does not parse.
                        # Keyed by their own labels each one finds the report
                        # that names it, and they are genuinely different days:
                        # "20" is 2019-02-08 and "20 b" is 2019-02-10.
                        _lbl = slb.ssr_label_key(getattr(meta, "stage", ""))
                        _d = _by_label.get(_lbl) if _lbl else None
                        if not _d:
                            try:
                                _iv = int(str(getattr(meta, "stage", "")).strip())
                            except (TypeError, ValueError):
                                _iv = None
                            _d = _by_num.get(_iv)
                        if _d:
                            meta.date = _d
                    # A Zone Summary sheet is a picture, not a vector plot, and
                    # says so through page_source so the Lab's IMAGE badge and
                    # the ghost overlay both key off it. geom places the chart
                    # region, which is what crops the tables off the top of the
                    # companion panel. All three are None on a vector page, so
                    # this is a no-op there.
                    results.append(_series(_md(meta), samples, data,
                                           slb.page_source(page), pno + 1,
                                           units,
                                           geom=getattr(meta, "geom", None),
                                           scales=getattr(meta, "axes", None),
                                           frames=getattr(meta, "axes_frame",
                                                          None)))
            except Exception as e:
                notes.append(f"p{pno + 1}: SLB PRC chart failed — {e}")
            continue
        if lib1.detect(page):
            try:
                meta, samples, data, units = lib1.extract_page(page)
                results.append(_series(_md(meta), samples, data,
                                       "Liberty chart", pno + 1, units,
                                       geom=getattr(meta, "geom", None),
                                       scales=getattr(meta, "axes", None),
                                       frames=getattr(meta, "axes_frame", None)))
            except Exception as e:
                notes.append(f"p{pno + 1}: Liberty chart failed — {e}")
            continue

        # Baker Hughes' own JobMaster books (2015: 00065, 00066 — #666, #719,
        # "No extractable data"): BJ's program under the Baker Hughes banner,
        # titled "... - Frac #N" and read on the job's elapsed minutes. Ahead
        # of bj1, whose JobMaster title test takes a "... Frac #N" line when
        # its prefix is short and would then read the treatment charts while
        # their chemical twins and the whole-job pair came here. BJ's own
        # books print no Baker Hughes banner (baker_jobmaster.detect).
        if baker_jobmaster.detect(page, text):
            try:
                got = baker_jobmaster.extract_page(page, sample_sec)
                results.append(_series(_md(got["meta"]), got["samples"],
                                       got["data"], got["source"], pno + 1,
                                       got["units"], geom=got["geom"],
                                       scales=got["scales"],
                                       frames=got["frames"]))
                results[-1].update(baker_jobmaster.result_extra(got))
            except Exception as e:
                notes.append(f"p{pno + 1}: Baker Hughes JobMaster chart failed — {e}")
            continue

        # BJ's 2026 ZingChart render (#796, #797) before BJ-1: it prints no
        # BJ-1 title and no "Mon-DD HH:MM" clock, so bj1 never sees it
        blank = bj_zing.empty_chart(page)
        if blank is not None:
            notes.append(f"p{pno + 1}: stage {blank}'s BJ chart is printed empty in "
                         f"the filing — its axes and title, but no curve and no time "
                         f"axis — so there is nothing on it to read")
            continue
        zing = bj_zing.detect(page)
        if zing or bj1.detect(page):
            try:
                meta, samples, data, units = (bj_zing if zing else bj1).extract_page(page)
                if re.search(r"\bAdditives\b", str(getattr(meta, "title", "") or "")):
                    # JobMaster's second page per zone (00575): additive
                    # ratios and the clean rate, the same footing as
                    # CalFrac's chemicals page — noted, not exported as a
                    # stage
                    notes.append(f"p{pno + 1}: BJ additives chart (zone "
                                 f"{getattr(meta, 'stage', '?')}) — additive "
                                 f"ratios, not treatment channels")
                    continue
                results.append(_series(_md(meta), samples, data,
                                       "BJ chart", pno + 1, units,
                                       geom=getattr(meta, "geom", None),
                                       scales=getattr(meta, "axes", None),
                                       frames=getattr(meta, "axes_frame", None)))
            except Exception as e:
                notes.append(f"p{pno + 1}: BJ chart failed — {e}")
            continue

        if step_vec.detect(page):
            # STEP filed as vector: no OCR needed, and step1 only matches the
            # scanned twin, so without this the whole file reports no data.
            try:
                meta, samples, data, units = step_vec.extract_page(page, sample_sec)
                _mm = _md(meta)
                if getattr(meta, "interval", ""):
                    # the Interval Summary layout prints the stage's depths
                    # in its header, as the tiled books do
                    _set_depth(_mm, *_parse_interval(meta.interval))
                results.append(_series(_mm, samples, data,
                                       "STEP chart", pno + 1, units,
                                       geom=getattr(meta, "geom", None),
                                       scales=getattr(meta, "axes", None),
                                       frames=getattr(meta, "axes_frame", None)))
            except Exception as e:
                notes.append(f"p{pno + 1}: STEP vector chart failed — {e}")
            continue

        sanjel_role = sanjel.page_role(page)
        if sanjel_role and sanjel_role != "treatment":
            # Sanjel's chemical/hydration/pressure-test plots use the same
            # engine as its treatment charts. Named, not silently dropped.
            notes.append(f"p{pno + 1}: Sanjel {sanjel_role} plot — not "
                         f"treatment channels")
            continue

        if sanjel_role == "treatment":
            # MUST come before Canyon: a Sanjel plot page prints "Ticket #:"
            # and legends "Main Pressure (MPa)" / "Blender Dirty Rate
            # (m3/min)", which is exactly what canyon.detect looks for. It
            # claimed every one of them and then failed on "no panel titles",
            # which is why Sanjel filings came back with no data at all.
            try:
                meta, samples, data, units = sanjel.extract_page(page, sample_sec)
                results.append(_series(_md(meta), samples, data,
                                       "Sanjel chart", pno + 1, units,
                                       geom=getattr(meta, "geom", None),
                                       scales=getattr(meta, "axes", None),
                                       frames=getattr(meta, "axes_frame", None)))
            except Exception as e:
                notes.append(f"p{pno + 1}: Sanjel chart failed — {e}")
            continue

        if canyon.detect(page):
            try:
                meta, samples, data, units = canyon.extract_page(page)
                results.append(_series(_md(meta), samples, data,
                                       "Canyon chart", pno + 1, units,
                                       geom=getattr(meta, "geom", None)))
            except canyon.NotAStageChart as e:
                # a chart we chose not to export, not one that broke
                notes.append(f"p{pno + 1}: Canyon overview page skipped — {e}")
            except Exception as e:
                notes.append(f"p{pno + 1}: Canyon chart failed — {e}")
            continue

        if raster and hal1.detect(page):
            try:
                md, samples, chans, info = hal1.extract_page(page)
                data = {c["label"]: c["values"] for c in chans}
                units = {c["label"]: c["unit"] for c in chans}
                frames = {c["label"]: c["axis_frame"] for c in chans
                          if c.get("axis_frame")}
                deduced = {c["label"]: c["deduced"] for c in chans
                           if c.get("deduced") is not None}
                # These plots print their date under the axis and their clock
                # along it, and every one of them used to export dated
                # 2000-01-01 at 00:00:00 (#368). hal1 reads both off the
                # picture; hal1_tables makes them agree with the report's own
                # EVENT LOG before either is believed, and returns nothing
                # when they do not.
                _date = _start = None
                if hal1_tables is not None:
                    if _hal_events[0] is None:
                        try:
                            _hal_events[0] = hal1_tables.event_log_index(doc)
                        except Exception:
                            _hal_events[0] = {}
                    try:
                        _iv = int(md.get("stage"))
                    except (TypeError, ValueError):
                        _iv = None
                    _date, _start = hal1_tables.chart_datetime(
                        info.get("t0_seconds"), info.get("axis_kind"),
                        info.get("duration_s"), info.get("start_date"),
                        _hal_events[0].get(_iv))
                meta = {"title": f"Treatment interval {md.get('stage') or '?'}",
                        "uwi": md.get("uwi", ""), "stage": str(md.get("stage") or ""),
                        "date": _date or "", "start_time": _start or "00:00:00",
                        "duration_min": len(samples) / 60.0, "warnings": []}
                if data:
                    results.append(_series(meta, samples, data,
                                           "Halliburton treatment plot (raster)",
                                           pno + 1, units,
                                           geom=info.get("geom"),
                                           frames=frames,
                                           deduced=deduced))
            except Exception as e:
                notes.append(f"p{pno + 1}: Halliburton plot failed — {e}")
            continue

        _tscan = None
        if raster and not tcharts.detect(page):
            # the same pages printed as pictures, titled by OCR (00327, #807)
            _tscan = tcharts.detect_scanned(page)
        if raster and (_tscan or tcharts.detect(page)):
            # Trican POST-FRAC SUMMARY charts. Same documents trican2 reads
            # for STAGE INFORMATION tables, which stay on the doc-level pass
            # below: the tables and the curves are different pages.
            try:
                md, samples, chans, info = tcharts.extract_page(page,
                                                                sample_sec,
                                                                text=_tscan)
                data = {c["label"]: c["values"] for c in chans}
                units = {c["label"]: c["unit"] for c in chans}
                frames = {c["label"]: c["axis_frame"] for c in chans
                          if c.get("axis_frame")}
                deduced = {c["label"]: c["deduced"] for c in chans
                           if c.get("deduced") is not None}
                if data:
                    stage = md.get("stage")
                    title = ("Whole job (continuous)" if md.get("continuous")
                             else f"Stage {stage or '?'}")
                    meta = {"title": title, "uwi": md.get("uwi", ""),
                            "stage": "" if md.get("continuous")
                            else str(stage or ""),
                            "date": "", "start_time": "00:00:00",
                            "duration_min": len(samples) / 60.0,
                            "warnings": []}
                    if md.get("continuous"):
                        meta["continuous"] = True
                    _set_depth(meta, md.get("top_m"), md.get("base_m"))
                    clk = info.get("clock_s")
                    if clk is not None:
                        # The chart's own "Clock Time (hour:min)" axis, a
                        # 24-hour clock printed above the frame, quoted to
                        # the minute it is printed at. The STAGE INFORMATION
                        # table becomes the date and a second opinion —
                        # _trican_clock. See trican_charts.clock_axis.
                        cs = int(round(clk / 60.0)) * 60 % 86400
                        meta["start_time"] = f"{cs // 3600:02d}:{cs % 3600 // 60:02d}:00"
                        meta["clock_chart"] = True
                        na, nb = info.get("clock_labels") or (0, 0)
                        meta["warnings"].append(
                            "clock: read from the chart's own Clock Time axis "
                            f"({na} of {nb} labels agree)")
                    results.append(_series(
                        meta, samples, data, "Trican treatment chart (raster)",
                        pno + 1, units, geom=info.get("geom"), frames=frames,
                        deduced=deduced))
                    if not md.get("continuous") and not _tscan:
                        _trican_chem_read(page, pno, results[-1], info,
                                          samples, _tri_chem, notes)
            except Exception as e:
                notes.append(f"p{pno + 1}: Trican chart failed — {e}")
            continue

        if raster and tcharts.detect_b(page):
            # Trican "Stage # N" reports (2024/2025). Different render from
            # the POST-FRAC SUMMARY charts above: three value axes, clock
            # time, legend under the plot.
            try:
                md, samples, chans, info = tcharts.extract_page_b(page,
                                                                  sample_sec)
                # Only an unreadable axis is a DROP. The reader's other
                # notes — a curve drawn over part of the width, the
                # concentration axis checked against the printed maximum,
                # a window trimmed to the printed start — were all being
                # filed here too and came out on the file as "channel
                # dropped … the axis could not be read", forty lines of it
                # on 00910 (#648). They belong to the stage.
                _drops, _stage_notes = _route_b_notes(info.get("notes") or ())
                for _n in _drops:
                    _trican_drops.setdefault(str(_n), []).append(pno + 1)
                data = {c["label"]: c["values"] for c in chans}
                units = {c["label"]: c["unit"] for c in chans}
                frames = {c["label"]: c["axis_frame"] for c in chans
                          if c.get("axis_frame")}
                deduced = {c["label"]: c["deduced"] for c in chans
                           if c.get("deduced") is not None}
                if data:
                    stage = md.get("stage")
                    # The page prints "Interval Date 02/26/25(m/d/y)" and
                    # "Start Time 05:01(hh:mm)" in plain text beside the
                    # chart, and this read neither — every stage of every
                    # layout-B filing came out "no date 00:00:00" while the
                    # answer sat two inches away on the same page (Carmine,
                    # 2026-09-13). Still blank when the page does not say,
                    # rather than invented.
                    meta = {"title": f"Stage {stage or '?'}",
                            "uwi": md.get("uwi", ""), "stage": str(stage or ""),
                            "date": md.get("date") or "",
                            "start_time": md.get("start_time") or "00:00:00",
                            "duration_min": len(samples) / 60.0,
                            "warnings": list(_stage_notes)}
                    _set_depth(meta, md.get("depth_m"), md.get("depth_m"))
                    if md.get("clock_chart"):
                        # sample 0 is on the chart's own clock axis; the
                        # printed Start Time is the stage's and is kept
                        # beside it — see trican_charts._clock_from_axis
                        meta["clock_chart"] = True
                        meta["printed_start"] = md.get("printed_start", "")
                    results.append(_series(
                        meta, samples, data, "Trican treatment chart (raster)",
                        pno + 1, units, geom=info.get("geom"), frames=frames,
                        deduced=deduced))
            except Exception as e:
                notes.append(f"p{pno + 1}: Trican chart failed — {e}")
            continue

        if raster and step1.detect(page):
            _tk = _tile_key(page)
            if _tk and _tk in _step_seen:
                _step_reprints.append((pno + 1, _step_seen[_tk]))
                continue
            if _tk:
                _step_seen[_tk] = pno + 1
            try:
                md, charts = step1.extract_page(page, sample_sec)
                # A plot step1 could not read is one the report HAS and we do
                # not. 00344 loses its SURFACE chart — the one with pressure,
                # rate and both concentrations on it — on all 32 of its chart
                # pages, and said nothing whatever: the page still produced a
                # result, so it never looked like a failure (#585).
                for _s in (md.get("skipped") or ()):
                    _step_skips.setdefault(str(_s), []).append(pno + 1)
                if md.get("kind") == "main":
                    for tag, samples, chans, info in charts:
                        data = {c["label"]: c["values"] for c in chans}
                        units = {c["label"]: c["unit"] for c in chans}
                        frames = {c["label"]: c["axis_frame"] for c in chans
                                  if c.get("axis_frame")}
                        deduced = {c["label"]: c["deduced"] for c in chans
                                   if c.get("deduced") is not None}
                        if not data:
                            continue
                        kind = "surface" if tag == "t" else "chemical"
                        # The scanned STEP layouts carry no well, no date and
                        # a time axis in elapsed minutes, so those stay blank.
                        # The 2024 layout prints all three, and step1 fills
                        # them in — clock_start is the plot frame's left edge,
                        # which is where sample 0 sits.
                        # The date the CHART prints under itself beats the
                        # page's: a page carries one Date for a stage that can
                        # straddle midnight, and the two charts on it can land
                        # on different days. Without a date the Lab's clock
                        # axis stays off and the CSV dates from 2000-01-01,
                        # so a start time alone only half-answers this.
                        meta = {"title": f"Interval {md.get('stage') or '?'} "
                                f"({kind})", "uwi": md.get("uwi") or "",
                                "stage": str(md.get("stage") or ""),
                                "date": (info.get("clock_date")
                                         or md.get("date") or ""),
                                "start_time": info.get("clock_start")
                                or "00:00:00",
                                "duration_min": len(samples) / 60.0,
                                "warnings": list(info.get("notes") or [])}
                        if info.get("clock_start"):
                            # Sample 0 is on the chart's own wall clock, to
                            # the second. Said, so the hand-over moves it by
                            # the label's precision (a minute) and not by the
                            # fifteen it allows a start filed to the minute:
                            # 00197 p52's chemical chart reads 17:42:48 off
                            # its axis and was moved to 17:32:12 to fit the
                            # chart before it.
                            meta["clock_chart"] = True
                        _set_depth(meta, *_parse_interval(md.get("interval")))
                        # STEP reported no `scales` at all, so every STEP
                        # chart arrived with an empty axis map — and the
                        # peak-outside-axis check, the one diagnostic that
                        # cracked both the IFS and the Hal-1 clusters, cannot
                        # fire without one. An additive channel reading 1,244
                        # kg/m3 went to the client instead of to a scan.
                        # step1 fits each axis and snaps it to round bounds,
                        # so axis_frame IS the axis these values were read
                        # against — report it as both.
                        results.append(_series(
                            meta, samples, data,
                            f"STEP {kind} chart (raster)", pno + 1, units,
                            geom=info.get("geom"), scales=frames,
                            frames=frames,
                            deduced=deduced))
                        if not info.get("clock_start") and \
                                info.get("t0_seconds") is not None:
                            # where sample 0 sits on the printed "Time (min)"
                            # axis: _hand_over_tails places the charts of one
                            # acquisition clock against each other by it
                            results[-1]["axis_t0_s"] = float(info["t0_seconds"])
                        # how far each curve's first and last height stays
                        # inked on the page: _bridge_step_gaps reads it, and
                        # drops it once read
                        held = {c["label"]: c["ends"] for c in chans
                                if c.get("ends")}
                        if held:
                            results[-1]["held_ends"] = held
                        # where each curve is off the top of its axis: the
                        # same step leaves those gaps blank (#97)
                        top = {c["label"]: c["off_top"] for c in chans
                               if c.get("off_top")}
                        if top:
                            results[-1]["off_top"] = top
                        # an offset chart's wells, for _offset_well_names
                        offs = {c["label"]: c["offset"] for c in chans
                                if c.get("offset")}
                        if offs:
                            results[-1]["offset_wells"] = offs
                        # each curve's colour, for _step_borrowed_names
                        if tag == "t":
                            results[-1]["pen_fams"] = {
                                c["label"]: c["key"].replace("series-", "").rstrip("2")
                                for c in chans}
                            if info.get("borrow_names"):
                                results[-1]["borrow_names"] = True
                        # a chemical chart's pens and whose legend named
                        # them, for _step_chem_names_borrowed
                        if info.get("pens") is not None:
                            results[-1]["chem_pens"] = info["pens"]
                            results[-1]["chem_legend"] = info.get("chem_legend")
            except Exception as e:
                notes.append(f"p{pno + 1}: STEP chart failed — {e}")
            continue

        if raster and cscan.detect(page):
            try:
                meta, samples, data, units, info = cscan.extract_page(page, sample_sec)
            except Exception as e:
                notes.append(f"p{pno + 1}: scanned CalFrac overview failed — {e}")
                continue
            if meta.get("zones"):
                _scan_zones[0] = (meta["zones"], pno + 1)
            elif _scan_zones[0] and _scan_zones[0][1] == pno:
                # the Bottom Hole page right behind a captioned Surface page
                meta["zones"] = _scan_zones[0][0]
                meta["stage"] = f"{meta['zones']}{meta.get('mv', '')}"
                meta["title"] = f"{meta['zones']}{meta.get('mv', '')} (scanned)"
                meta["multi_zone"] = True
            results.append(_series(meta, samples, data, "CalFrac overview (scanned)",
                                   pno + 1, units, scales=info.get("frames"),
                                   frames=info.get("frames")))
            continue

        if fc.page_kind(page) == "vector":
            if not cprog.is_chart_page(page):
                untitled = bj1.unnumbered_title(page)
                if untitled:
                    _bj_unnumbered.append((pno + 1, untitled))
                else:
                    _not_charts.append(pno + 1)     # summarised after the loop
                continue
            if fc.is_chemicals(page):
                notes.append(f"p{pno + 1}: chemicals chart — additive "
                             f"concentrations, not treatment channels")
                continue
            # A Bottom Hole sheet plots the window of the captioned Surface
            # sheet directly in front of it (the same premise _split_progress
            # borrows that sheet's cuts on). Where OCR cannot read this page's
            # own time ticks — 00234 p77, the Bottom Hole half of zones 1-10 —
            # that window is the one to use, rather than losing the sheet.
            _twin = _last_progress[0]
            _lend = (_twin["n"] * sample_sec / 60.0
                     if _twin and _twin["page"] == pno - 1 and _twin["n"]
                     else None)
            try:
                meta, samples, data = fc.extract_page(page, sample_sec=sample_sec,
                                                      duration_min=_lend)
            except Exception as e:
                notes.append(f"p{pno + 1}: vector chart failed — {e}")
                continue
            geom = getattr(meta, "geom", None)
            scales = getattr(meta, "scales", None)
            # MView prints each zone TWICE, as consecutive pages titled
            # "… Surface" and "… Bottom Hole", and they are different charts:
            # Surface carries Tubing Pressure and Blender Slurry Rate, Bottom
            # Hole carries Bottom Hole Pressure, Combined Rate @ Formation and
            # a second Master Conc. Both are wanted. But they share a zone
            # number and BOTH carry Treating Pressure, so under one key they
            # merge and that channel ends up with two different sets of values
            # — the collision that put Canyon's overview plot on top of a real
            # stage. Tag the key so they stay apart and say which is which.
            _variant = _mview_variant(page)
            # The footer date is when MView EXPORTED the chart, so no zone on
            # it can have started on a later day — _calfrac_days' ceiling.
            _exported = cprog.job_date(page)
            if data and cprog.detect(page):
                # a "Progress" page: several zones on one plot, no stage named
                if _zone_times[0] is None:
                    _zone_times[0], _sheet_dates[0] = \
                        cprog.sheets_for_document(doc)
                if _zone_clocks[0] is None:
                    _zone_clocks[0] = calfrac_summary.zone_clock(doc)
                def _emit(parts, at_pno, variant, exported, scl):
                    out = []
                    for pmeta, psamples, pdata, pgeom in parts:
                        # Recorded whether or not this page names a zone.
                        # MView's Bottom Hole page prints no caption, so its
                        # stage is blank here and the tag would be dropped on
                        # the floor — and it is the one page that most needs
                        # it, because the fill-down below is about to hand it
                        # its neighbour's zone number.
                        pmeta["mv"] = variant or ""
                        if exported:
                            pmeta["day_ceil"] = exported
                        if variant and pmeta.get("stage"):
                            pmeta["stage"] = f"{pmeta['stage']}{variant}"
                        out.append(_series(pmeta, psamples, pdata,
                                           "CalFrac chart", at_pno + 1,
                                           geom=pgeom, scales=scl))
                    return out

                parts = _split_progress(page, meta, samples, data,
                                        cprog.times_before(_zone_times[0], pno),
                                        sample_sec, notes, pno, _last_progress,
                                        _zone_clocks[0], _zone_times[0],
                                        _sheet_dates[0])
                emitted = _emit(parts, pno, _variant, _exported, scales)
                results.extend(emitted)
                # A Bottom Hole sheet printed BEFORE its captioned Surface twin.
                # 00221 files zones 15-24 as p96 Bottom Hole, p97 Surface: the
                # borrow in _split_progress only looks back, so p96 went out
                # whole — a 500-minute chart the fill-down then called "14 BH",
                # a second zone 14 — and zones 15-24 lost the Bottom Hole
                # sheet that alone carries BH Prop Conc. Once the Surface
                # sheet has been cut, the page before it borrows those cuts
                # exactly as a page after it would.
                orph = _bh_orphan[0]
                _bh_orphan[0] = None
                lp = _last_progress[0]
                if orph and orph["pno"] == pno - 1 and lp and \
                        lp["page"] == pno and lp["cuts"]:
                    redo = _split_progress(
                        orph["page"], orph["meta"], orph["samples"],
                        orph["data"], {}, sample_sec, notes, orph["pno"],
                        [dict(lp, page=orph["pno"] - 1)], _zone_clocks[0],
                        _zone_times[0], _sheet_dates[0])
                    if len(redo) > 1:
                        _old = {id(r) for r in orph["recs"]}
                        at = next(i for i, r in enumerate(results)
                                  if id(r) in _old)
                        results[:] = [r for r in results if id(r) not in _old]
                        results[at:at] = _emit(redo, orph["pno"],
                                               orph["variant"], orph["exported"],
                                               orph["scales"])
                elif len(parts) == 1 and not cprog.zone_range(page) and \
                        not parts[0][0].get("multi_zone") and _variant == " BH":
                    _bh_orphan[0] = {"pno": pno, "page": page, "meta": meta,
                                     "samples": samples, "data": data,
                                     "recs": emitted, "variant": _variant,
                                     "exported": _exported, "scales": scales}
                # The other way round: the captioned page could not be cut
                # but the Bottom Hole page behind it could. 00275's "Zones
                # 9-32" Surface sheet shows 24 concentration breaks for 23
                # boundaries and stayed one 1200-minute chart, while its
                # Bottom Hole twin split cleanly into zones 9-32 — which then
                # had no Surface sheet to pair with and went out as "9 BH" ...
                # "32 BH" beside the whole "9-32 Surface". The twin's cuts are
                # handed back and the captioned page is cut on them.
                capt = _capt_whole[0]
                _capt_whole[0] = None
                if capt and lp and capt["pno"] == pno - 1 and \
                        lp["page"] == capt["pno"] and lp.get("lent"):
                    redo = _split_progress(
                        capt["page"], capt["meta"], capt["samples"],
                        capt["data"], {}, sample_sec, notes, capt["pno"],
                        [None], _zone_clocks[0], _zone_times[0],
                        _sheet_dates[0], lend=lp["lent"])
                    if len(redo) > 1:
                        _old = {id(r) for r in capt["recs"]}
                        at = next(i for i, r in enumerate(results)
                                  if id(r) in _old)
                        results[:] = [r for r in results if id(r) not in _old]
                        results[at:at] = _emit(redo, capt["pno"],
                                               capt["variant"], capt["exported"],
                                               capt["scales"])
                        notes.append(f"p{capt['pno'] + 1}: cut on the zones its "
                                     f"Bottom Hole twin (p{pno + 1}) found — "
                                     f"the two plot the same window")
                elif len(parts) == 1 and parts[0][0].get("multi_zone"):
                    _capt_whole[0] = {"pno": pno, "page": page, "meta": meta,
                                      "samples": samples, "data": data,
                                      "recs": emitted, "variant": _variant,
                                      "exported": _exported, "scales": scales}
                continue
            _mm = _md(meta)
            _mm["mv"] = _variant or ""          # same reason as above
            if _exported:
                _mm["day_ceil"] = _exported
            if _variant and _mm.get("stage"):
                _mm["stage"] = f"{_mm['stage']}{_variant}"
            results.append(_series(_mm, samples, data,
                                   "CalFrac chart", pno + 1,
                                   geom=geom, scales=scales))

    # JobMaster chemical charts take their treatment chart's stage; the
    # whole-job re-plot is not a stage (baker_jobmaster.follow)
    baker_jobmaster.follow(results, notes, doc)

    # CalFrac/MView 2013-vintage: a stage's channels are split across several
    # consecutive chart pages, only the FIRST of which carries the stage
    # number (rate+pressure numbered; the concentration pages left blank).
    # Fill the stage number down onto those blank pages so build_well merges
    # the four channels into one stage, and drop the empty whole-job overview
    # pages (no curves) that would otherwise become phantom stages.
    for _msg, _pages in sorted(_trican_drops.items()):
        notes.append(
            f"{_msg} — channel dropped on {len(_pages)} chart(s) "
            f"(p{', p'.join(str(x) for x in _pages[:8])}"
            f"{', …' if len(_pages) > 8 else ''}). The curve was traced; it is "
            f"the axis that could not be read, so there is nothing to scale it "
            f"against and it is left out rather than guessed at.")
    if _step_reprints:
        notes.append(
            f"{len(_step_reprints)} STEP page(s) reprint the page before them — "
            f"the same images, so the same plots — and are read once: "
            + ", ".join(f"p{a} = p{b}" for a, b in _step_reprints[:8])
            + (", …" if len(_step_reprints) > 8 else ""))
    for _msg, _pages in sorted(_step_skips.items()):
        notes.append(
            f"{_msg} — on {len(_pages)} page(s) "
            f"(p{', p'.join(str(x) for x in _pages[:8])}"
            f"{', …' if len(_pages) > 8 else ''}). That plot's channels are "
            f"missing from this file; the other plot on the page, if any, "
            f"came through.")
    if _ifs_raster:
        notes.append(
            f"{len(_ifs_raster)} interval chart(s) drawn as a bitmap "
            f"instead of vector art, so nothing was extracted from them: "
            f"{', '.join(f'{lbl} (p{pg})' for pg, lbl in _ifs_raster[:8])}"
            f"{', …' if len(_ifs_raster) > 8 else ''}. The chart is in the "
            f"PDF and can be read by eye; it is this reader that cannot, "
            f"because it looks for stroked curves and finds a picture.")
    if _bj_unnumbered:
        notes.append(f"{len(_bj_unnumbered)} BJ chart page(s) titled without a "
                     f"stage number, not read as a stage: "
                     + "; ".join(f"p{pg} \"{t.split(' - ', 1)[-1][:40]}\""
                                 for pg, t in _bj_unnumbered[:6])
                     + (", …" if len(_bj_unnumbered) > 6 else ""))
    if _not_charts:
        notes.append(f"{len(_not_charts)} page(s) skipped as schematics or "
                     f"tables that draw like charts (p"
                     f"{', p'.join(str(x) for x in _not_charts[:8])}"
                     f"{', …' if len(_not_charts) > 8 else ''})")

    _calfrac_cut_off_ranges(doc, results, notes)

    last_stage, keep = None, []
    for r in results:
        if r.get("source") != "CalFrac chart":
            keep.append(r)
            continue
        if not r["data"]:                       # whole-job overview, no curves
            continue
        if r["meta"].get("multi_zone"):
            # a job-length Progress chart already named for its zone range —
            # it is not a stage, so it neither takes nor sets the running one
            keep.append(r)
            continue
        st = r["meta"].get("stage")
        if st:
            last_stage = st
        elif last_stage:
            # The ZONE carries down; the sheet type does not.
            #
            # last_stage is the whole key, "1 Surface" and all. Copying it
            # verbatim was harmless only while these pages had no zone to
            # inherit — 00525 heads its charts "102/06-21 - Zone #1" and the
            # caption reader wanted whitespace, so every page came out blank
            # and nothing was ever filled down.
            #
            # With the zones reading (#579) it mattered at once: MView pairs
            # each zone as a captioned "… Surface" page and an uncaptioned
            # "… Bottom Hole" one, so all 50 zones of 00525 became 100 charts
            # under 50 keys, each pair merged. Both sheets carry Treating
            # Pressure, and that channel would then hold two recordings —
            # exactly the collision _mview_variant was added to prevent.
            #
            # Stripped, then the page's OWN tag goes back on: the partner
            # of "1 Surface" is "1 BH", not "1 Surface" and not a bare "1".
            # A page with no tag of its own — the 2013-vintage concentration
            # continuation this fill-down was written for — keeps the bare
            # zone, exactly as it did before.
            _own = r["meta"].get("mv") or ""
            if _own:
                r["meta"]["stage"] = (_VARIANT_STAGE.sub(r"\1", str(last_stage))
                                      + _own)
            else:
                # No tag of its own: the 2013-vintage concentration
                # continuation this fill-down was written for. It takes the
                # previous key WHOLE, tag included, exactly as it always has —
                # it is the same sheet continued, so it has to land on the same
                # key or the four channels never merge.
                r["meta"]["stage"] = last_stage
        keep.append(r)
    results[:] = keep

    # A CalFrac chart of ONE zone plots elapsed minutes with no clock printed
    # anywhere on it, so every such stage exported 00:00:00 — 932 pages across
    # 39 of the 120 files in the CalFrac corpus — and stages sharing a day
    # collapsed onto identical date ranges. The zone's real start, and the day
    # it ran, are printed in the Treatment Summary grid; it supplies one for
    # 931 of those 932. Runs after the fill-down above so a blank concentration
    # page has its stage number to look itself up by.
    #
    # A zone the grid does not name is left BLANK rather than defaulted: this
    # is exactly where a wrong clock is worse than no clock. Documents with no
    # grid at all are left alone — there is nothing to say about them.
    if any(r.get("source") == "CalFrac chart" for r in results):
        if _zone_clocks[0] is None:
            _zone_clocks[0] = calfrac_summary.zone_clock(doc)
        clocks = _zone_clocks[0]
        if clocks:
            restamped, blanked = 0, []
            for r in results:
                md = r.get("meta", {})
                if r.get("source") != "CalFrac chart" or \
                        md.get("zone_span") is not None or \
                        md.get("multi_zone"):
                    continue        # a split zone is already on the clock
                if (md.get("start_time") or "") not in ("", "00:00:00"):
                    continue        # the chart printed its own start
                entry = calfrac_summary.zone_clock_for(clocks, md.get("stage"))
                if not entry:
                    md["start_time"] = ""
                    if md.get("stage"):
                        blanked.append(str(md["stage"]))
                    continue
                md["start_time"] = entry["start"]
                md["clock_from"] = "treatment summary"
                # kept for _pick_variant, which may find this zone charted
                # twice and has to say which run the grid's one column times
                md["grid_date"] = entry.get("date")
                md["date_was"] = md.get("date")
                if not md.get("date") and entry.get("date"):
                    md["date"] = entry["date"]
                elif entry.get("date") and md.get("date") != entry["date"] \
                        and _days_apart(md["date"], entry["date"]) == 1:
                    # The grid's start and the grid's day are one reading,
                    # and a start taken from it belongs on its day. 00858's
                    # charts date their box a day either side of it: a zone
                    # the grid starts late in the evening carries the next
                    # day in its box, which put it after the zone pumped the
                    # next morning and set the day repair moving fifteen
                    # zones (00858 p201). Only
                    # a day apart; further than that the two dates are not
                    # talking about the same thing.
                    md["date"] = entry["date"]
                restamped += 1
            if restamped:
                notes.append(f"{restamped} stage(s) placed on the clock from "
                             f"the Treatment Summary grid — the charts "
                             f"themselves print no start time.")
            if blanked:
                notes.append(f"stage(s) {', '.join(sorted(set(blanked))[:8])} "
                             f"have no start time in the Treatment Summary "
                             f"grid, so their clock is left blank rather than "
                             f"defaulted to midnight.")

        # The older Multiple-Zone sheets carry the same clock for a chart of
        # ONE zone; the grid above is the 2018-vintage form of that table and
        # reads nothing off them.
        if _zone_times[0] is None:
            _zone_times[0], _sheet_dates[0] = cprog.sheets_for_document(doc)
        _calfrac_sheet_clocks(results, notes, _zone_times[0], _sheet_dates[0])
        _calfrac_reprints(results, notes)
        _calfrac_page_heads(results, notes)
        _calfrac_days(results, notes)

    _step_borrowed_names(results, notes)
    _offset_well_names(results, notes)
    _step_chem_names_borrowed(results, notes)
    _apply_fix_file(doc, results, notes, fix_text=fix_text)
    _step_stage_from_depth(doc, results, notes)
    _step_stage_depth_conflicts(results, notes, doc=doc)
    _step_stage_from_spacing(results, notes)
    _step_stage_from_order(results, notes)
    _step_clock(doc, results, notes)
    _trican_clock(doc, results, notes)
    _trican_order(results, notes)

    # A well can chart the same zone twice: once on a job-length overview
    # ("Zone 1-12") and again on a chart of its own ("Zones 12-14"). Both split
    # to a zone 12, and build_well would merge them into one block on a
    # first-writer-wins basis — silently picking whichever page came first in
    # the file. Prefer the narrower page: fewer zones on a plot means more
    # resolution per zone, and the wider one contributes nothing extra.
    #
    # Only where the two are the same TREATMENT, though: on the clock they
    # overlap (or one has no clock to say otherwise). 00277 charts a zone 5 on
    # its Dec 9 2016 "Zones 1-5" attempt and another on the Jan 2017 "Zones
    # 5-23" page; the narrower page won and January's zone 5 was dropped.
    def _span(r):
        t0 = _abs_start(r)
        if t0 is None or r.get("samples") is None:
            return None
        return t0, t0 + timedelta(seconds=len(r["samples"]) * _sample_sec(r))

    by_stage = {}
    for r in results:
        if r.get("meta", {}).get("zone_span") is not None:
            by_stage.setdefault(r["meta"].get("stage"), []).append(r)
    drop = set()
    for recs in by_stage.values():
        for r in recs:
            mine = _span(r)
            for o in recs:
                if o is r or o["meta"]["zone_span"] >= r["meta"]["zone_span"]:
                    continue
                theirs = _span(o)
                if mine is None or theirs is None or \
                        (theirs[0] < mine[1] and mine[0] < theirs[1]):
                    drop.add(id(r))
                    break
    if drop:
        results[:] = [r for r in results if id(r) not in drop]

    # a BJ stage charted twice under one title -> one block per printed
    # time axis, instead of the two fusing into a block that matches neither
    _split_bj_windows(results, notes)

    # a Canyon chart page dates itself from the job, not from the interval
    _canyon_dates(doc, results, notes)
    _sanjel_dates(results, notes)

    # STEP: no broken stretches in a curve the chart draws whole
    _bridge_step_gaps(results, notes)

    # a Trican CONTINUOUS chart re-plots the stage charts end to end
    _trican_continuous(results, notes)
    # STEP: one stage's chart printed again under another stage's number
    _step_chart_reprints(results, notes)
    # consecutive charts that print the same minutes twice
    _hand_over_tails(results, notes)
    # a Trican chemical chart takes its treatment chart's clock and cuts
    _trican_chem_follow(results, _tri_chem, notes)

    # --- SK 'FracR' per-stage engineering tables (document-level) ---
    if any(sk.detect(doc[p]) for p in range(npages)):
        header, rows = {}, []
        for pno in range(npages):
            page = doc[pno]
            if not sk.detect(page):
                continue
            if not header:
                for line in page.get_text().splitlines():
                    m = re.search(r"(.+?)\s+(19[12]/[\d-]+W\d)\s*(\w*)", line)
                    if m:
                        header = {"well": m.group(1).strip(), "uwi": m.group(2),
                                  "formation": m.group(3)}
                        break
            row = sk.parse_page(page)
            if row.get("stage") is not None:
                rows.append(row)
        if rows:
            cols = ["stage", "depth_m", "start", "end", "fluid_rate_m3min",
                    "downhole_rate_m3min"] + [c for c, *_ in sk.FIELDS]
            used = [c for c in cols if any(c in r for r in rows)]
            results.append({
                "type": "table",
                "title": f"{header.get('well', 'well')} — per-stage engineering data",
                "well": header.get("well", ""), "uwi": header.get("uwi", ""),
                "formation": header.get("formation", ""), "columns": used,
                "rows": [[r.get(c, "") for c in used] for r in rows],
                "source": "SK FracR report"})
            notes.append(f"{len(rows)} stage row(s) parsed from FracR tables.")

    # --- Peloton WellView (Regulatory Frac Stage Details / Frac Detail) ---
    try:
        ph, preg = pel.parse_document(doc)
    except Exception:
        ph, preg = {}, []
    try:
        pfd = pel.parse_frac_detail(doc)
    except Exception:
        pfd = []
    prows = preg if len(preg) >= len(pfd) else pfd
    if len(prows) >= 2:
        cols = sorted({k for r in prows for k in r if k != "page"},
                      key=lambda c: (c != "stage", c))
        results.append({
            "type": "table",
            "title": (ph.get("well") or "well") + " — per-stage engineering data (WellView)",
            "well": ph.get("well", ""), "uwi": ph.get("bh_uwi", ""),
            "formation": "", "columns": cols,
            "rows": [[r.get(c, "") for c in cols]
                     for r in sorted(prows, key=lambda r: r.get("stage", 0))],
            "source": "Peloton WellView report"})
        notes.append(f"{len(prows)} stage row(s) parsed from WellView tables.")

    # --- Trican 'STAGE INFORMATION' reports ---
    try:
        th, trows = trican2.parse_document(doc)
    except Exception:
        th, trows = {}, []
    if len(trows) >= 2:
        # columns_for, not a filter over COLUMNS: the chemical and proppant
        # columns are named by the job's own products and cannot be in a
        # fixed list, so the reader is asked what these rows actually carry.
        cols = trican2.columns_for(trows)
        results.append({
            "type": "table",
            "title": (th.get("well") or "well") + " — per-stage engineering data (Trican)",
            "well": th.get("well", ""), "uwi": th.get("uwi", ""),
            "formation": "", "columns": cols,
            "rows": [[r.get(c, "") for c in cols] for r in trows],
            "source": "Trican stage report (stages numbered by document order)"})
        notes.append(f"{len(trows)} stage row(s) parsed from Trican stage reports.")

    # --- Trican 'Post-Fracturing Report' — the 2024/25 book (layout B) ---
    #
    # A different report entirely: a cover, a consolidated Stage Summary, a
    # Chemical Summary and one label/value page per stage. trican2.detect
    # needs "STAGE INFORMATION" and never fires on it, so these files yielded
    # no table at all — 66 to 88 stages each, printed and unread.
    #
    # The reader for it was written and never wired in. Verified here against
    # the report's OWN printed stage count on four files: 66/66, 85/85, 88/88,
    # 88/88, 327 rows.
    #
    # It runs whatever layout A found. The two layouts do not co-occur — one
    # is the 2015-16 deliverable and the other the 2024/25 one — so a file
    # producing rows from both is a signal worth seeing rather than a conflict
    # to suppress.
    try:
        bh, brows = trican_b.parse_document(doc)
    except Exception as e:
        bh, brows = {}, []
        notes.append(f"Trican post-frac report unreadable — {e}")
    if len(brows) >= 2:
        bcols = [c for c in trican_b.COLUMNS if any(c in r for r in brows)]
        results.append({
            "type": "table",
            "title": (bh.get("well") or "well") + " — per-stage engineering data (Trican)",
            "well": bh.get("well", ""), "uwi": bh.get("uwi", ""),
            # this book prints the formation on its cover, and the reader
            # already returns it — layout A has nowhere to read one from,
            # which is why the field above is empty rather than this one
            "formation": bh.get("formation", ""), "columns": bcols,
            "rows": [[r.get(c, "") for c in bcols]
                     for r in sorted(brows, key=lambda r: r.get("stage") or 0)],
            "source": "Trican post-frac report"})
        notes.append(f"{len(brows)} stage row(s) parsed from the Trican "
                     f"post-fracturing report.")

    # --- Schlumberger Zone / Interval Summary sheets ---
    #
    # Gated on slb_tables' OWN detector, not on whether this document produced
    # SLB charts. Gating tables on charts is why 01155's 22 clean rows emitted
    # nothing, and it bites here specifically: the sheets are text on every
    # page measured while the PRC plots beside them are pictures, so the two
    # succeed and fail independently.
    try:
        srecs = slb_tables.parse_document(doc)
    except Exception as e:
        srecs, _ = [], notes.append(f"SLB summary sheets unreadable — {e}")
    # ONLY the FLUID and PROPPANT blocks are emitted here. The scalar fields
    # of these sheets are already read, and better named, by
    # slb.parse_zone_table and slb.parse_interval_summaries — a parallel
    # parser for them would be two sources of one truth. What those two do NOT
    # read is the per-stage fluid breakdown and the per-proppant-type
    # breakdown printed lower down the same sheet, which is what this adds.
    for kind, label in (("zone", "Zone"), ("interval", "Interval")):
        group = [r for r in srecs if r["kind"] == kind]
        if not group:
            continue
        for block in ("FLUID", "PROPPANT"):
            cols, rows = [], []
            for r in group:
                tab = r["tables"].get(block)
                if not tab:
                    continue
                for c in tab["columns"]:
                    if c and c not in cols:
                        cols.append(c)
                for row in tab["rows"]:
                    rows.append((r["number"], dict(zip(tab["columns"], row))))
            if not rows:
                continue
            results.append({
                "type": "table",
                "title": f"{block.title()} by {label.lower()} (Schlumberger)",
                "well": "", "uwi": "", "formation": "",
                "columns": [label] + cols,
                "rows": [[n] + [d.get(c, "") for c in cols] for n, d in rows],
                "source": f"SLB {label} Summary sheets — {block} block"})
    if srecs:
        notes.append(f"{len(srecs)} Schlumberger summary sheet(s) read "
                     f"({sum(1 for r in srecs if r['kind'] == 'zone')} zone, "
                     f"{sum(1 for r in srecs if r['kind'] == 'interval')} "
                     f"interval).")

    # --- "Summary Data": each chart provider's summary table pages (for
    # viewing) + the key per-stage summary table parsed into a grid. Keyed
    # to the chart provider actually present so summaries don't fire on the
    # wrong document. ---
    chart_srcs = {r["source"] for r in results if r["type"] == "series"}

    def _summary(mod, present, title, parse_fn):
        if not present:
            return
        try:
            groups = mod.find_summary_pages(doc)
        except Exception:
            groups = []
        if groups:
            results.append({"type": "summary", "groups": groups,
                            "source": title})
        try:
            tab = parse_fn(doc)
        except Exception as e:
            notes.append(f"{title} parse failed — {e}")
            return
        if tab and tab.get("rows"):
            results.append({
                "type": "table", "title": title,
                "well": "", "uwi": "", "formation": "",
                "columns": tab["columns"], "rows": tab["rows"],
                "source": title})

    # Gate on BJ's OWN Totals page as well as on the chart source: the 2025
    # Ovintiv/BJ books (#647) print the per-interval table and no chart at
    # all, and came back empty with 22-66 rows sitting on the last page.
    _summary(bj_summary, "BJ chart" in chart_srcs
             or bj_summary.detect_document(doc),
             "Totals — per-interval frac summary",
             lambda d: _bj_totals(d))
    # Gate on Liberty's OWN pages as well as on the chart source, for exactly
    # the reason the Calfrac note below gives. Carmine ran 299 Liberty files
    # and got the Summary view on 10: charts read on 172, and the summary was
    # unreachable on the other 127 no matter what those files printed.
    _liberty_doc = ("Liberty chart" in chart_srcs
                    or liberty_summary.detect_document(doc))
    _summary(liberty_summary, _liberty_doc,
             "Stimulation Summary", liberty_summary.parse_stimulation)
    # Calfrac printed three different summary layouts across the corpus and
    # only the newest one was ever read, so most Calfrac wells came back with
    # charts and no engineering table at all. Gate on Calfrac's OWN pages as
    # well as on the chart source: the older sheets carry the summary and the
    # plot side by side, and a filing prints its tables whether or not we can
    # read its plots. Keeping the chart test in the OR leaves the documents
    # that already produced a table exactly as they were.
    _calfrac_legacy_doc = calfrac_legacy is not None and calfrac_legacy.detect(doc)
    _summary(calfrac_summary,
             "CalFrac chart" in chart_srcs or _calfrac_legacy_doc
             or calfrac_summary.detect(doc),
             "Treatment Summary", calfrac_summary.parse_treatment_summary)

    # SLB prints two tables worth having. The zone grid is the only place in
    # the corpus carrying minimum slurry rate, ball size and interval length
    # per stage. Both return uwi "" on purpose so _normalise_tables fills it
    # from the filename — ~39 of these files print a UWI belonging to a
    # NEIGHBOURING well, and on some pads two reports carry each other's.
    _slb_doc = slb.detect_document(doc)
    _summary(slb, _slb_doc,
             "Per-zone treatment summary", slb.parse_zone_table)
    if _slb_doc:
        try:
            tab = slb.parse_interval_summaries(doc)
        except Exception as e:
            tab = None
            notes.append(f"Interval summaries parse failed — {e}")
        if tab and tab.get("rows"):
            results.append({"type": "table", "title": "Interval summaries",
                            "well": "", "uwi": "", "formation": "",
                            "columns": tab["columns"], "rows": tab["rows"],
                            "source": "Interval summaries"})

    # --- Table parsers built and verified earlier but never wired in ---
    #
    # Each is gated on its OWN detector rather than on a chart source. The
    # older summaries above key off `chart_srcs`, and that is precisely why
    # 01155's Totals page — which parses cleanly into 22 interval rows —
    # produced nothing at all: its charts were not recognised, so its tables
    # were never asked for. A filing that prints a table still prints it
    # whether or not we can read its plots.
    def _table(title, tab, well="", uwi=""):
        if tab and tab.get("rows"):
            results.append({"type": "table", "title": title, "well": well,
                            "uwi": uwi, "formation": "",
                            "columns": tab["columns"], "rows": tab["rows"],
                            "source": title})

    def _tables_from(mod, name, jobs, gate=None):
        """gate() -> bool decides whether this document is even a candidate;
        jobs is [(title, callable)] evaluated lazily so a document that is not
        this provider's never pays for the parse."""
        try:
            if gate is not None and not gate():
                return
            try:
                groups = mod.find_summary_pages(doc)
            except Exception:
                groups = []
            if groups:
                results.append({"type": "summary", "groups": groups,
                                "source": name})
            for title, fn in jobs:
                try:
                    _table(title, fn())
                except Exception as e:
                    notes.append(f"{title} parse failed — {e}")
        except Exception as e:                  # pragma: no cover - defensive
            notes.append(f"{name} tables failed — {e}")

    # Per-interval sheets: one page per stage, the roll-up as text above an
    # embedded RASTER chart. 00900-00905 reported "no page in it draws a
    # plotted curve", which was true of the charts and said nothing about the
    # 323 stages of text sitting above them.
    _tables_from(interval_sheet, "Interval summary sheets",
                 [("Interval summary (per-stage sheets)",
                   lambda: interval_sheet.parse_document(doc))],
                 gate=lambda: interval_sheet.detect_document(doc))

    _tables_from(step_summary, "STEP stage summary",
                 [("Daily Stage Summary",
                   lambda: step_summary.parse_stage_summary(doc))],
                 gate=lambda: step_summary is not None and step_summary.detect(doc))

    _tables_from(canyon_tables, "Canyon tables", [
        ("Treatment Interval Summary",
         lambda: canyon_tables.parse_interval_summary(doc)),
        ("Treatment Summary (Canyon)",
         lambda: canyon_tables.parse_treatment_summary(doc)),
        # one row per SUBSTAGE at printed precision — the same quantities the
        # curves trace, so it doubles as ground truth for the chart side
        ("Treatment Log",
         lambda: canyon_tables.parse_treatment_log(doc)),
    ], gate=lambda: canyon_tables is not None
                 and bool(canyon_tables.find_summary_pages(doc)))

    # Calfrac's two pre-2024 layouts, one row per zone — the same grain as the
    # modern grid parsed above. Only one of the two fires on a given well:
    # they are alternative vintages of the same sheet, not companions.
    _tables_from(calfrac_legacy, "Calfrac legacy summary", [
        ("Multiple Zone Frac Treatment Summary",
         lambda: calfrac_legacy.parse_multizone(doc)),
        ("Treatment Summary (per-stage sheets)",
         lambda: calfrac_legacy.parse_datasheets(doc)),
    ], gate=lambda: _calfrac_legacy_doc)

    _tables_from(ifs_tables, "IFS stage summary", [
        ("Stage Summary", lambda: ifs_tables.parse_stage_summary(doc)),
        ("Treatment Summary (IFS)",
         lambda: ifs_tables.parse_treatment_summary(doc)),
    ], gate=lambda: ifs_tables is not None and ifs_tables.detect(doc))

    # The BC OGC's own workbook, printed out of Excel behind a scanned
    # report: one page, one row per stage, and every number the regulator
    # asks for. 00915 p103 (#706) is 1855 words of live text that came back
    # "no table data" because the page is /Rotate 90 and a stage is a page
    # COLUMN. Gated on its own detector for the usual reason — these
    # filings' charts are pictures, so nothing else here fires on them.
    if ogc_datacapture is not None:
        _tables_from(ogc_datacapture, ogc_datacapture.TITLE, [
            (ogc_datacapture.TABLE_TITLE,
             lambda: ogc_datacapture.parse_document(doc)),
            (ogc_datacapture.JOB_TITLE,
             lambda: ogc_datacapture.parse_job_summary(doc)),
        ], gate=lambda: ogc_datacapture.detect(doc))

    if hal1_tables is not None:
        def _hal1_sections():
            # parse_sections returns one (key, title, table) per named section
            for sec in hal1_tables.parse_sections(doc):
                tab = next((x for x in sec if isinstance(x, dict)), None)
                title = next((x for x in sec[1:] if isinstance(x, str)), None)
                _table(f"{title or 'Section'} (Hal-1)", tab)
        _tables_from(hal1_tables, "Hal-1 stimulation report", [
            ("Event log (Hal-1)",
             lambda: hal1_tables.parse_event_logs(doc)),
        ], gate=lambda: hal1_tables.detect(doc))
        try:
            if hal1_tables.detect(doc):
                _hal1_sections()
        except Exception as e:
            notes.append(f"Hal-1 sections parse failed — {e}")

    if sanjel_tables is not None:
        try:
            for tab in sanjel_tables.parse_all(doc) or []:
                # uwi is left empty on purpose — the printed banner names a
                # DIFFERENT well on the 2015 vintage, so _normalise_tables
                # fills it from the filename (see sanjel.py)
                _table(tab.get("title") or "Sanjel table", tab)
        except Exception as e:
            notes.append(f"Sanjel tables parse failed — {e}")

    # Liberty's stage-keyed sheets (#767): the wellbore, pressure, fluid and
    # proppant grids each key a row on the stage number, and Carmine's
    # per-stage summary dropdown is to be assembled from them. Unparsed until
    # 2026-10-02 because `^Stage No` filed every one of them under
    # "proppant". Gated on Liberty's own pages, as the Stimulation Summary
    # above is; placed here because _table is defined just above.
    if _liberty_doc:
        try:
            _lib_tabs = liberty_summary.parse_stage_sheets(doc)
        except Exception as e:
            _lib_tabs = {}
            notes.append(f"Liberty stage sheets parse failed — {e}")
        for _kind, _title in (
                ("wellbore", "Wellbore Summary (Liberty)"),
                ("pressure", "Pressure Summary (Liberty)"),
                ("fluid", "Fluid Summary — volumes by stage (Liberty)"),
                ("proppant", "Proppant Summary (Liberty)")):
            _table(_title, _lib_tabs.get(_kind))

    # BJ's "Fracturing-Acidizing Treatment" sheets: a whole filing of these and
    # no charts at all reported "No extractable data" for weeks (#332/#360/#361
    # on 00058, 218 pages). Gated on its OWN pages, not on a chart source —
    # that is the entire point, these documents plot nothing.
    try:
        if bj_fracturing.detect(doc):
            _bjf = bj_fracturing.parse_document(doc)
            if _bjf.get("schedule"):
                _table("Pumped schedule (BJ Fracturing-Acidizing)",
                       _bjf["schedule"])
            if _bjf.get("summary"):
                _table("Per-frac summary (BJ Fracturing-Acidizing)",
                       _bjf["summary"])
    except Exception as e:
        notes.append(f"BJ Fracturing-Acidizing tables failed — {e}")

    # Asked of the results a client can actually USE, not of the list.
    # A "summary" result is a page-viewing aid — find_summary_pages found
    # pages worth showing — and it carries no rows and no samples: nothing
    # exports from it and nothing draws. One of them was enough to make this
    # list non-empty and silence the explanation below, so 00654, 00677,
    # 00698 and 00700 each came back with no data AND no note saying why,
    # which is the one outcome _why_nothing exists to prevent.
    if not any(r.get("type") in ("series", "table") for r in results):
        _stage_log_table(doc, results, notes)
    if not any(r.get("type") in ("series", "table") for r in results):
        notes.append(_why_nothing(doc, npages, raster))
    _pick_variant(results, notes)
    _note_grid_days(results, notes)
    _drop_chemical_only(results, notes)
    # AFTER the variant pick, and that placement is the whole of it. Before it
    # a CalFrac stage is still tagged with its MView sheet — "1 Surface",
    # "1 BH" — and the guard below, which exists to keep a re-frac's "4A" and
    # "4B" from sharing one log row, threw away all 162 of them because the
    # tag contains letters. Surface and BH are two VIEWS of one stage at one
    # time, not two treatments; _pick_variant collapses them to a bare "1"
    # and only then is the stage in the form the daily report names.
    _daily_ops_fill(doc, results, notes)
    # after the summary tables are on the results: the BJ Totals table is
    # what clocks a JobMaster chart
    _bj_clock(results, notes)
    _normalise_tables(results, filename)
    _join_stage_depth(results)
    _join_stage_meta(results)
    _say_no_tables(doc, results, notes, npages)
    _apply_fix_file(doc, results, notes, final=True, fix_text=fix_text)
    return results, notes
