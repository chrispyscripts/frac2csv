"""CalFrac/MView "Progress" charts — several zones plotted on ONE page.

Every other template in the corpus draws one stage per chart page. CalFrac's
older multi-zone reports don't: they file a "Progress <LSD> Surface" page whose
plot runs the length of the job and carries a caption naming the zones on it —

    Progress a-A082-I/094-G-01 Surface
    ...
     Zones 1-2
    MView - CWS-600 N2 Casing Clancy - 3/10/2015

The page never names a single stage, so frac_core.detect_meta leaves
meta.stage None and pipeline_export.build_well files the whole page under one
"?" block: two or five zones fused into a single graph, with no clock time
anywhere on it (the x axis is "Time (min)" counting from 0).

The clock times live on the *Multiple Zone Frac Treatment Summary* page that
precedes the charts, in a TIME INFO block whose columns line up with a
"ZONE #:" header row:

    ZONE #:        1       2
    Start Time:    19:37   23:38
    Stop Time:     22:00   1:30

so this module does two things: cut the page into one segment per zone, and
hand each segment its zone number and real start time.

Where the cuts go
-----------------
The printed times are not reliable enough to cut on. On 00023 page 1 they are
sane (zone 1 19:37-22:00, zone 2 23:38-1:30, matching the two bursts of pumping
in the data), but on page 6 of the same file every Stop Time repeats the next
zone's Start Time and the five zones span 35 hours of a 15-hour chart. Cutting
on those would shred good data.

The pumping itself is unambiguous: rate falls to zero between zones and stays
there for tens of minutes. So the cuts come from the DATA — the longest quiet
runs in slurry rate — and the caption says how many to make. The table is used
for naming and timestamps only, and only when it passes a sanity check.

If the data shows fewer quiet runs than the caption has zones, some zones ran
back to back and cannot be told apart. This emits the segments it can actually
see and records a warning naming the zones that stayed merged, rather than
inventing a boundary.
"""
import re

import numpy as np

import ocr_labels
from calfrac_summary import _rows

# Singular and plural both appear as real ranges — "Zones 12-14" and "Zones
# 15-18" sit in the same report as "Zone 1-12" — so the plural cannot be
# required. What has to be excluded is an ordinal: "Zone 8- 1st Attempt" reads
# as a range from 8 to 1. Single-zone captions ("Zone 8", "Zone 10") have no
# second number and never match, which is what keeps their pages unsplit.
#
# The space after "Zones" is optional. 00188 p96 captions its first page
# "Zones1-6", and requiring the space left zones 1-6 as one unnumbered chart
# (and its Bottom Hole twin on p97 with it) while "Zones 7 - 28" on p101 split
# fine. A range still needs its dash and its second number, and zone_range's
# bounds are what turn away a phone number glued to the word.
ZONES_CAPTION = re.compile(r"\bZones?\s*(\d+)\s*-\s*(\d+)(?!\s*(?:st|nd|rd|th)\b)")
_HHMM = re.compile(r"^(\d{1,2}):(\d{2})$")
# "ZONE #:" heads the older Multiple-Zone sheet; the 2018-vintage grid heads
# the same column with a bare "Zone".
_ZONE_HDR = re.compile(r"^ZONE\s*#|^Zone$", re.I)
# a zone column label: "7", "24", or a re-treat attempt "9A"
_ZONE_COL = re.compile(r"\d{1,2}[A-Za-z]?")
# "Tim", not "Time": OCR of an outlined sheet clips the label now and then
# (00234 p80 reads "Start Tim"), and the row is just as plainly the start row
_TIME_ROW = re.compile(r"^\s*(Start|Stop|End)\s*Tim", re.I)


# The chart kind is the last word(s) of an MView chart title, whatever the well
# is called: "Progress a-082-I/094-G-01 Surface", "Saguaro HZ Laprise
# 200/d-047-H/094-G-08/00 Bottom Hole". No \b before the name — these titles
# often run the well straight into the kind ("...094-G-01Bottom Hole") — and a
# trailing index is allowed ("... Surface 2").
_CHART_KIND = re.compile(r"(Surface|Bottom\s*Hole|Net\s*Pressure|Chemicals)"
                         r"\s*\d*\s*$", re.I)

# How much has to sit in FRONT of the sheet kind before a line counts as a
# chart TITLE rather than a column heading. The Treatment Summary grid heads a
# column with the bare word "Chemicals", and on 00037 an any-line rule took 14
# of those as charts.
_TITLE_LEAD_MIN = 6


def is_title_line(line):
    """Does this line read like an MView chart title?

    The kind at the END of it — that is _CHART_KIND — with the well's NAME in
    front: "Arc Hz Anten (Surf: 02-02) 100/04-10-066-25W5M Surface",
    "Progress a-082-I/094-G-01 Surface".

    Asking for a WELL ID here was the obvious test and it was too strict: OCR
    does not always keep the UWI. Page 78 of 00339 titles itself "Arc Hz Anten
    (Surf: 02-02) Surface" with the id simply gone, and requiring one rejected
    a real Surface sheet — which cost its zone a Surface chart, left its
    Bottom Hole sheet to inherit the PREVIOUS zone's number through the
    fill-down, and so mislabelled zone 6's data as "4 BH". That is how a gate
    being slightly too strict turns into a wrong answer wearing a label.

    What actually separates a title from a heading is that a title names
    something. Measured on 00037, the file this gate was built for: over its
    366 pages this admits exactly the 186 the head-line test already took,
    adds none, and still refuses all 14 bare "Chemicals" headings.
    """
    if not _CHART_KIND.search(line):
        return False
    lead = _CHART_KIND.sub("", line).strip(" -\u2013\u2014:")
    return len(lead) >= _TITLE_LEAD_MIN and any(c.isalpha() for c in lead)


def is_chart_page(page):
    """True when this MView page really is a chart.

    frac_core identifies a chart by its vector content, and a wellbore
    schematic passes that test: 00037's "Page 1/2" tubulars diagram was read
    as a chart, its depth column ("505.64") fitted as a time axis, and a
    506-minute WH Prop Conc series invented from the drawing. Worse, the page
    carries a "Zone 1", so the phantom landed in the same block as the real
    Zone 1 chart and — being first — its metadata and its flat fake curve won
    the merge.

    Across ten wells, 252 of 254 pages that extract data carry one of these
    chart titles; the two that do not are exactly those schematic pages.
    """
    try:
        # OCR'd when the page's own text layer decodes to control characters
        # (ocr_labels): the title line is what decides whether a page is a
        # chart at all, so a Type3 filing with no readable title lost every
        # one of its charts here, before any of them was looked at.
        text = ocr_labels.page_text(page)
    except Exception:
        return True          # can't tell — don't drop it
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    head = lines[0] if lines else ""
    if _CHART_KIND.search(head):
        return True
    # ...and the title is not always the first line. A PORTRAIT MView sheet
    # rotates the plot, and OCR then reads the y-axis tick ladder before the
    # caption: page 73 of 00340 leads with "1400". The head-line test admitted
    # 0 of that file's 412 pages, so eight CalFrac filings — roughly 2,800
    # pages — reported no extractable data at all.
    #
    # NOT loosened to "any line", which was the obvious move and is wrong:
    # measured on 00037, the file this gate was built for, an any-line rule
    # admits 14 extra pages whose matching line is the bare word "Chemicals"
    # — a COLUMN HEADING on the Treatment Summary grid, 167 drawings and no
    # curve on it. What separates a title from a heading is that a title
    # NAMES something — see is_title_line, which also explains why asking for
    # a well id there was too strict. On 00037 this adds nothing (186 head
    # pages, 0 added, all 14 headings rejected); on 00340 it admits the
    # Surface / Bottom Hole / Chemicals sheet of every stage.
    return any(is_title_line(l) for l in lines[1:])


def detect(page):
    """True for an MView chart page that may hold more than one zone.

    Do NOT key this on the title starting with "Progress". That word is part
    of some WELL names, not a marker of the layout: 00119's pages are titled
    "Saguaro HZ Laprise .../00 Surface" and carry perfectly good "Zones 5 -
    24" captions, and requiring "Progress" silently excluded every one of
    them — the whole file came back as a single "?" chart.

    Only the Surface page carries the caption; the Bottom Hole page beside it
    plots the same window with none at all. Both have to be recognised, so
    this accepts the whole chart family and lets the caller decide — a page
    with no caption and no captioned page directly before it is passed
    through untouched.
    """
    try:
        text = ocr_labels.page_text(page)
    except Exception:
        return False
    if ZONES_CAPTION.search(text):
        return True
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    head = lines[0] if lines else ""
    if _CHART_KIND.search(head):
        return True
    # A title further down, for the same reason is_chart_page looks for one:
    # OCR reads a page with no text layer in its own order, and on 00228 and
    # 00234 the Bottom Hole sheet's first line is the "1000" of a tick
    # ladder. Missed here, that sheet never borrowed its Surface twin's cuts
    # and went out WHOLE under the last zone's number — a 500-minute "21",
    # which then won the Surface/BH pick over the real zone 21 because the
    # Surface sheet had lost its rate axis to OCR.
    return any(is_title_line(l) for l in lines[1:])


# A well is not fraced in 600 zones, and there is no zone 780. The widest real
# caption in the corpus is "Zones 5 - 24" and the highest number is 51.
MAX_ZONES = 60
MAX_ZONE_NO = 100


# OCR's commonest misreading of a caption: the "1" of "Zone 1-9" read as a
# bar or a letter. 00228 p73 OCRs its caption as the line "Zone | - 9" (the
# word boxes put "|" exactly where the 1 is printed), which matched nothing,
# so the page went out whole — a 640-minute chart with no zone number — and
# zones 1-9 were missing from the well. Only a lone glyph standing exactly
# where a range's first number belongs is read as a 1.
_OCR_ONE = re.compile(r"\b(Zones?\s*)[|lI](\s*-\s*\d)")


def _ocr_ones(text):
    return _OCR_ONE.sub(r"\g<1>1\2", text or "")


def zone_range(page):
    """-> (first, last) zone numbers named in the caption, or None.

    Bounded, and ascending only. Both guards exist because "Zone" is also a
    column header on the daily-report sheets, where the cell beneath it holds
    a phone number: "Zone / 403-999-6540" parsed as zones 403 to 999, and
    "780-779-3782" as a descending pair that a tidy-up swap turned into a
    plausible-looking two-zone range. Those pages are raster and never reach
    the splitter, but nothing about the regex itself stopped them.

    Read through ocr_labels, like is_chart_page, detect and job_date. On a
    filing with no text layer this read an empty string and so never reported
    a multi-zone page at all — the fourth reader in this module found doing
    that today. It changes nothing on the eight rotated MView files, whose
    sheets caption a single "Zone: 1/85" rather than a range, and the bounds
    above are what make it safe to widen: a misread that produced "Zones 1 -
    85" is refused for spanning more than MAX_ZONES.
    """
    text = _ocr_ones(ocr_labels.page_text(page))
    for m in ZONES_CAPTION.finditer(text):
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo < 1 or hi <= lo or hi - lo + 1 > MAX_ZONES or hi > MAX_ZONE_NO:
            continue
        # "780-814-4964" is ascending and only 35 apart, so the bounds alone
        # let it through; what gives it away is the third group.
        if text[m.end():m.end() + 1] == "-":
            continue
        return lo, hi
    return None


# "Zones 1 -": a range whose end the caption box cut off (00261 p84)
_CUT_OFF_RANGE = re.compile(r"\bZones?\s*(\d+)\s*[-\u2013]\s*$", re.M)


def cut_off_range(page):
    """The first zone of a caption whose range end is missing, or None."""
    try:
        text = ocr_labels.page_text(page)
    except Exception:
        return None
    m = _CUT_OFF_RANGE.search(text or "")
    if not m or ZONES_CAPTION.search(text):
        return None
    zone = int(m.group(1))
    return zone if 1 <= zone <= MAX_ZONE_NO else None


_FOOTER_DATE = re.compile(r"^MView\b.*?-\s*(\d{1,2})/(\d{1,2})/(20\d\d)\s*$", re.M)
# The same footer when OCR has eaten its first word. The leading "M" of MView
# goes missing often enough to matter — page 74 of 00340 reads "View - Annular
# Ignition ... - 3/1/2022" and page 73 reads "- Annular Ianition ... -
# 3/1/2022" — and on the BOTTOM HOLE sheet this footer is the ONLY date on the
# page, so the anchor failing costs that sheet its date outright.
#
# Identified by the shape of the line instead: it ENDS with "- M/D/YYYY". The
# LAST such line is taken, because the footer is at the foot. Measured against
# the anchored form over all 366 pages of 00037: they agree on all 248 pages
# the anchored form matches, disagree on none, and this finds nothing extra —
# so on a page with a readable text layer it changes no answer.
_FOOTER_DATE_LOOSE = re.compile(
    r"^.*?-\s*(\d{1,2})/(\d{1,2})/(20\d\d)\s*$", re.M)


def job_date(page):
    """-> 'YYYY-MM-DD' from the chart footer, or None.

    frac_core reads dates written as "Mar. 10, 2015"; these pages sign off with
    "MView - CWS-600 N2 Casing Clancy - 3/10/2015" instead, so without this
    every split zone exports against the 2000-01-01 placeholder.

    Read through ocr_labels, like is_chart_page and detect above. Reading the
    raw text layer meant this contributed NOTHING on a filing that has none,
    which is every one of the eight rotated MView files: their Surface sheets
    were dated only because frac_core.detect_text_meta reads its own "March 1,
    2022" line through OCR, and their Bottom Hole sheets — which print no such
    line — came out with no date at all. 17 of 41 charts dated on 00339.
    Cheap: the page has already been OCR'd by is_chart_page and ocr_labels
    caches per page, and a page with a text layer never renders at all.
    """
    try:
        text = ocr_labels.page_text(page)
    except Exception:
        return None
    m = _FOOTER_DATE.search(text or "")
    if m:
        got = m.groups()
    else:
        loose = _FOOTER_DATE_LOOSE.findall(text or "")
        if not loose:
            return None
        got = loose[-1]                # the footer is at the foot
    mon, day, year = int(got[0]), int(got[1]), int(got[2])
    if not (1 <= mon <= 12 and 1 <= day <= 31):
        return None
    return f"{year:04d}-{mon:02d}-{day:02d}"


_JOB_DATE_LABEL = re.compile(r"^Job\s*Date\b", re.I)
_MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun",
     "jul", "aug", "sep", "oct", "nov", "dec"])}
# "Mar 8, 2015", "Aug. 02 - 03, 2017", "Oct 21 - 22, 2016" -> the FIRST day
_WORD_DATE = re.compile(r"([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*(-\s*\d{1,2}\s*)?,?"
                        r"\s*(\d{4})")
# "8/23/2017 - 08/25/2017" -> the FIRST date
_SLASH_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(20\d\d)")
# what follows the first date of a RANGE: a dash and the next date's digits.
# 00190 prints "08/17/2017 - 08/18-2018", whose second half is not a date at
# all — it is still plainly a range, and only its FIRST day is ever used.
_RANGE_TAIL = re.compile(r"^\s*[-–]\s*\d")


class JobDate(str):
    """A sheet's Job Date — its FIRST day, ISO — that knows if it was a range.

    A plain string everywhere it goes (meta["date"], comparisons, JSON). The
    one extra fact is `ranged`: the sheet printed "08/20/2017 - 08/22/2017" or
    "Aug 18-19, 2017", a span with a stated first day. That first day is a
    FLOOR — nothing on the sheet was pumped before the job began — which a
    single date is not: 00218's Mar 1 sheet opens with zone 6 at 22:54, and
    the sheet before it puts that start on Feb 28. pipeline._calfrac_days
    needs the difference: on 00192 the cheapest way to make the clock run
    forwards is to move zones 1-10 back to 08-19, before the job's own first
    day, and only the floor rules that out.
    """
    ranged = False


def _job_date_value(text):
    m = _WORD_DATE.search(text)
    if m and m.group(1)[:3].lower() in _MONTHS:
        mon = _MONTHS[m.group(1)[:3].lower()]
        day, year = int(m.group(2)), int(m.group(4))
        if 1 <= day <= 31:
            out = JobDate(f"{year:04d}-{mon:02d}-{day:02d}")
            out.ranged = bool(m.group(3))
            return out
    m = _SLASH_DATE.search(text)
    if m:
        mon, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mon <= 12 and 1 <= day <= 31:
            out = JobDate(f"{year:04d}-{mon:02d}-{day:02d}")
            out.ranged = bool(_RANGE_TAIL.match(text[m.end():]))
            return out
    return None


def sheet_job_date(page, text=None, rows=None):
    """The day the zones on a Multiple-Zone sheet were pumped, or None.

    THE CHARTS DO NOT SAY WHAT DAY THEY PLOT. Their only date is the MView
    footer, which is the date the chart was EXPORTED: 00194's three chart
    pages sign off 8/24, 8/25 and 8/25 for zones its own summary dates
    8/23-8/25, and 00017's eighteen zones all footer 3/9/2015 though the first
    eleven ran on the 8th.

    The summary sheet in front of them carries a GENERAL INFORMATION block
    with a "Job Date:" field, and that is the report saying when the job ran —
    "Mar 8, 2015", or a range, "8/23/2017 - 08/25/2017" / "Aug. 02 - 03,
    2017". A well reprints the sheet for each block of zones with that block's
    own date (00017: Mar 08 over zones 1-11, Mar 09 over zones 12-18; 00119:
    Apr 28 over zones 1-4, Apr 29 over the next twenty), so read per sheet,
    not per document.

    Where the field gives a range this returns its FIRST day — the day the
    block started. A block that runs past midnight is carried forward
    afterwards by its own clock.
    """
    try:
        if rows is None:
            if text is None:
                text = page.get_text()
            head = next((l.strip() for l in text.splitlines() if l.strip()),
                        "")
            if not head.startswith("Multiple Zone Frac Treatment Summary"):
                # The 2018-and-later grid prints a Job Date per zone COLUMN,
                # which calfrac_summary.zone_clock already reads zone by
                # zone. Reading a row label here would hand every zone on the
                # sheet the first one's date.
                return None
            rows = _rows(page)
    except Exception:
        return None
    for _y, cells in rows:
        at = next((x for x, t in cells if _JOB_DATE_LABEL.match(t.strip())),
                  None)
        if at is None:
            continue
        for x, t in cells:
            if x < at:
                continue
            if x == at:
                # the value can share the label's cell when OCR runs them
                # together: "Job Date: : Jan 28, 2017" (00228 p79)
                t = _JOB_DATE_LABEL.sub("", t.strip(), count=1)
            got = _job_date_value(t)
            if got:
                return got
    return None


def job_date_for(times, dates, page_index, zone=None):
    """The Job Date of the sheet that covers `zone`, or None.

    A well prints its summary as a RUN of sheets and then its charts, and the
    run's sheets carry different days: 00288 prints zones 1-10 and 11-20 dated
    Jun 4 and zones 21-28 dated Jun 5, then charts "Zones 1-20" and "Zones
    21-28". Taking the nearest sheet before a chart hands the first chart the
    LAST sheet's day and dates twenty zones a day late, so the sheet is chosen
    by the zone it actually columns — the same run times_before() merges.
    """
    prior = sorted(p for p in set(times) | set(dates) if p < page_index)
    if not prior:
        return None
    run = [prior[-1]]
    for p in reversed(prior[:-1]):
        if p != run[-1] - 1:
            break
        run.append(p)
    run.sort()
    if zone is not None:
        for p in run:
            if zone in (times.get(p) or {}) and dates.get(p):
                return dates[p]
    # no sheet columns that zone — the run's FIRST day, the one its earliest
    # zones ran on, since a chart begins with the earliest zone it names
    for p in run:
        if dates.get(p):
            return dates[p]
    return None


_CALFRAC_MARK = re.compile(r"Calfrac\s+Service\s+Line", re.I)
_ANY_TIME_ROW = re.compile(r"(Start|Stop)\s*Time", re.I)


def _is_zone_grid(page):
    """The 2018-vintage Calfrac zone-major "Treatment Summary" grid.

    Same shape as the Multiple-Zone sheet — zones across the top, fields down
    the side, Start/Stop Time in hh:mm — but the page leads with the UWI line
    instead of a title. Every summary test in the app keys on that title, so
    this whole family of reports (00082, 00087 and their siblings) was read as
    having no summary page at all: nothing in the Tables tab, and no zone
    start times for the splitter, which is why 00082's "Zones 1-28" page came
    back as one fused 1300-minute graph.

    Recognised by the grid itself: a Calfrac page carrying a "Zone" header row
    with real zone columns under it, and a Start/Stop Time row. Zone labels
    are one or two digits, so the daily-report sheets — where "Zone" heads a
    cell holding a phone number — cannot supply a column here.
    """
    try:
        text = page.get_text()
    except Exception:
        return False
    if not (_CALFRAC_MARK.search(text) and _ANY_TIME_ROW.search(text)):
        return False
    try:
        rows = _rows(page)
    except Exception:
        return False
    for _y, cells in rows:
        if not any(_ZONE_HDR.match(t.strip()) for _x, t in cells):
            continue
        # one column is enough: a well's last summary sheet routinely holds
        # a single leftover zone (00099 puts zones 21-25 on one page and 26
        # alone on the next), and requiring two dropped that sheet, so the
        # last zone of the caption had no printed start and table_split
        # stopped one graph short.
        if any(_ZONE_COL.fullmatch(t.strip()) for _x, t in cells):
            return True
    return False


def _is_multizone(page):
    head = next((l.strip() for l in page.get_text().splitlines() if l.strip()), "")
    if head.startswith("Multiple Zone Frac Treatment Summary"):
        return True
    return _is_zone_grid(page)


def zone_times(page, rows=None):
    """Multiple-Zone summary page -> {zone_no: {'start': 'HH:MM', 'stop': ...}}.

    Read positionally. The text stream is linear and the blank cells in these
    grids (a zone with no recorded stop, the "FRACED" markers on zones done in
    an earlier run) shift every later value onto the wrong zone if you walk it
    as a list.
    """
    try:
        if rows is None:
            rows = _rows(page)
    except Exception:
        return {}
    hdr = next(((y, cells) for y, cells in rows
                if any(_ZONE_HDR.match(t) for _x, t in cells)), None)
    if hdr is None:
        return {}
    hy, hcells = hdr
    # A re-treated zone is columned per attempt — "9A" and "9B" where every
    # other zone is a bare number — and requiring a bare number dropped both,
    # so the zone vanished from the table entirely. table_split walks the
    # caption's range until a zone has no printed start, so losing the last
    # zone that way made it stop one short: six files in the CalFrac corpus
    # split into exactly one fewer graph than their caption named.
    #
    # Both attempts map to the one zone the chart draws. Columns run left to
    # right in pumping order and the fills below use setdefault, so the first
    # attempt's times are the ones kept.
    cols = [(x, int(re.match(r"\d+", t.strip()).group(0)))
            for x, t in hcells if _ZONE_COL.fullmatch(t.strip())]
    if not cols:
        return {}
    # the gap between zone columns sets how far a value may sit from its own
    # header before it belongs to the neighbour
    pitch = (min(cols[i + 1][0] - cols[i][0] for i in range(len(cols) - 1))
             if len(cols) > 1 else 40.0)
    tol = max(12.0, pitch * 0.7)

    def owner(x):
        cx, zone = min(cols, key=lambda c: abs(c[0] - x))
        return zone if abs(cx - x) <= tol else None

    out = {}
    for y, cells in rows:
        if y <= hy:
            continue
        label = " ".join(t for _x, t in cells)
        m = _TIME_ROW.match(label)
        if not m:
            continue
        key = "start" if m.group(1).lower() == "start" else "stop"
        for x, t in cells:
            if not _HHMM.match(t.strip()):
                continue
            z = owner(x)
            if z is not None:
                out.setdefault(z, {}).setdefault(key, t.strip())
    return out


def sheets_for_document(doc):
    """-> ({page: zone times}, {page: 'Job Date:'}) for the summary sheets.

    Both come off the same pages, and a page's text costs a re-render of it,
    so they are read in ONE pass: scanning a 140-page book twice put 5 minutes
    on 00038.
    """
    times, dates = {}, {}
    for p in range(doc.page_count):
        page = doc[p]
        rows = None
        if not _is_multizone(page):
            rows = ocr_sheet_rows(page)
            if rows is None:
                continue
        t = zone_times(page, rows)
        if t:
            times[p] = t
        d = sheet_job_date(page, rows=rows)
        if d:
            dates[p] = d
    return times, dates


# What an OUTLINED summary sheet looks like before anything is read off it:
# next to no text layer, a page full of small filled paths (every glyph is
# one), and at most a logo for an image. 00234's sheets carry 4,900-5,200
# paths and one 215x42 logo; its well-profile pages carry 3,000-3,700 paths
# but 36-43 images, and its chart pages a few hundred paths.
_OUTLINE_SHEET_MIN_PATHS = 2500
_OUTLINE_SHEET_MAX_TEXT = 120
_OUTLINE_SHEET_MAX_IMAGES = 2
# words closer than this (pt) are one cell: "ZONE #:", "Start Time:", "Feb 2,
# 2017"; the zone columns sit 30+ pt apart
_OCR_CELL_GAP = 4.0
_SHEET_TITLE = re.compile(r"Multiple\s+Zone\s+Frac", re.I)


def ocr_sheet_rows(page):
    """[(y, [(x, text)])] for a Multiple-Zone sheet drawn in outlines, or None.

    00228 and 00234 (Chinook, 094-H) print their whole summary — Job Date,
    ZONE # header, Start and Stop Time — as filled glyph paths with no text
    behind them, so zone_times and sheet_job_date found nothing, and every
    one of their 48 zones went out at 00:00:00 with no date. OCR reads those
    sheets cleanly at the chart resolution ("Job Date: Feb 2, 2017"; the
    times all at 94-97% confidence), and grouped into the same rows of
    (x, text) cells that _rows makes from a text layer, the same two readers
    work on them unchanged.

    Only a page that looks like one is read (the gate above), and only a page
    whose OCR names itself a Multiple Zone sheet and has a Start/Stop Time
    row is returned.
    """
    try:
        if not ocr_labels.available():
            return None
        if len((page.get_text() or "").strip()) > _OUTLINE_SHEET_MAX_TEXT:
            return None
        if len(page.get_images()) > _OUTLINE_SHEET_MAX_IMAGES:
            return None
        if len(page.get_cdrawings()) < _OUTLINE_SHEET_MIN_PATHS:
            return None
        words = ocr_labels.words(page)
    except Exception:
        return None
    runs = sorted((((w["rect"].y0 + w["rect"].y1) / 2, w["rect"].x0,
                    w["rect"].x1, w["text"].strip()) for w in words
                   if w["text"].strip()), key=lambda r: (r[0], r[1]))
    rows = {}
    for y, x0, x1, t in runs:
        key = next((k for k in rows if abs(k - y) < 3), y)
        rows.setdefault(key, []).append((x0, x1, t))
    out = []
    for y in sorted(rows):
        cells = []
        for x0, x1, t in sorted(rows[y]):
            if cells and x0 - cells[-1][1] <= _OCR_CELL_GAP:
                cells[-1] = (cells[-1][0], x1, cells[-1][2] + " " + t)
            else:
                cells.append((x0, x1, t))
        # OCR's edge noise: a quote before "Start Time:" and a comma after
        # "6:50" (00228 p84) each cost a row or a cell its match
        out.append((y, [(x0, t.strip(_OCR_EDGE_JUNK))
                        for x0, _x1, t in cells]))
    text = "\n".join(" ".join(t for _x, t in c) for _y, c in out)
    if not (_SHEET_TITLE.search(text) and _ANY_TIME_ROW.search(text)):
        return None
    return [(y, _ocr_zone_header(cells)) for y, cells in out]


_OCR_EDGE_JUNK = " \u2018\u2019'\"`|,;."


def _ocr_zone_header(cells):
    """A ZONE # row with one misread column put back in sequence.

    The columns of a sheet are consecutive zones, and OCR drops a digit now
    and then: 00228 p78 reads "1 12 13 ... 20". A number that breaks the run
    is replaced only where its neighbours fix it — two read in step on one
    side, or one on each side two apart — and they all say the same; a run
    of two that disagree ("1 12") is left as read.
    """
    if not cells or not _ZONE_HDR.match(cells[0][1].strip()):
        return cells
    nums = [int(t) if t.isdigit() else None for _x, t in cells[1:]]
    n = len(nums)

    def run(i, j):                      # nums[i], nums[j] read and in step
        return (0 <= i < n and 0 <= j < n and nums[i] is not None
                and nums[j] is not None and nums[j] == nums[i] + (j - i))

    for i in range(n):
        wants = set()
        if run(i - 2, i - 1):           # two before it, in step
            wants.add(nums[i - 1] + 1)
        if run(i + 1, i + 2):           # two after it, in step
            wants.add(nums[i + 1] - 1)
        if run(i - 1, i + 1):           # one either side, two apart
            wants.add(nums[i - 1] + 1)
        if len(wants) == 1 and nums[i] not in wants:
            nums[i] = wants.pop()
    return [cells[0]] + [(x, str(z) if z is not None else t)
                         for (x, t), z in zip(cells[1:], nums)]


def times_for_range(all_times, page_index, lo, hi):
    """times_before for a page captioned "Zones lo-hi".

    A run of sheets can time one zone twice. 00277 files its Dec 9 2016
    attempt (zones 1-5) on p42 and the Jan 2017 job on p43-45, one run, and
    both time a zone 5 — 4:32 on the first, 23:35 on the second. Merged in
    page order the later sheet wins, so the "Zones 1-5" page was handed the
    January zone 5 and nothing on it could be placed. The sheet that columns
    the most of THIS page's zones is read first, and fills each field
    before the others can.
    """
    if not any(p < page_index for p in all_times):
        return times_before(all_times, page_index)
    prior = sorted(p for p in all_times if p < page_index)
    run = [prior[-1]]
    for p in reversed(prior[:-1]):
        if p == run[-1] - 1:
            run.append(p)
        else:
            break

    def overlap(p):
        return sum(1 for z in all_times[p] if lo <= z <= hi)

    merged = {}
    for p in sorted(run, key=lambda p: (-overlap(p), p)):
        for zone, info in all_times[p].items():
            got = merged.setdefault(zone, {})
            for k, v in info.items():
                got.setdefault(k, v)
    return merged


def sheet_clock(all_times, dates, page_index, zone):
    """-> (start 'HH:MM:SS', job date or None) for ONE zone's chart, or None.

    A chart of a single zone ("Zone 19", "Zones 1 Flush") is not a Progress
    page, so _split_progress never stamps it, and it plots elapsed minutes
    with no clock on it. Its zone's start is on the Multiple-Zone sheet that
    precedes it — 00218's p97 prints zone 19 at 23:06 on Mar 4 for the "Zone
    19" chart on p98 — and that is the same table a Progress page is timed
    from. Read it the same way: the run of sheets directly before the chart,
    never a sheet after it, and only a zone the run actually columns with a
    Start Time. A zone the run does not name keeps no clock: 00226's second
    "Zone 15" chart (p166) follows a sheet for zones 16-20, and borrowing
    zone 15's time from three sheets back would date it to the first run.
    """
    if not any(p < page_index for p in all_times):
        return None
    times = times_before(all_times, page_index)
    start = (times.get(zone) or {}).get("start")
    m = _HHMM.match(start or "")
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        return None
    return (f"{hh:02d}:{mm:02d}:00",
            job_date_for(all_times, dates, page_index, zone))


def times_for_document(doc):
    """-> {page_index_of_summary: {zone: {...}}} for every multizone page."""
    return sheets_for_document(doc)[0]


def times_before(all_times, page_index):
    """The zone-time table governing a chart page.

    A well's report repeats the pattern <multizone summary><its charts>, so a
    chart belongs to the summary printed before it — but that summary can run
    over more than one page. 00017 puts zones 1-10 on one sheet and zone 11 on
    the next, and reading only the nearest sheet handed the twelve-zone chart a
    table with a single zone in it. Merge the whole contiguous run.
    """
    prior = sorted(p for p in all_times if p < page_index)
    if not prior:
        return dict(all_times[min(all_times)]) if all_times else {}
    run = [prior[-1]]
    for p in reversed(prior[:-1]):
        if p == run[-1] - 1:
            run.append(p)
        else:
            break
    merged = {}
    for p in sorted(run):
        for zone, info in all_times[p].items():
            merged.setdefault(zone, {}).update(info)
    return merged


def _quiet_runs(rate, sample_sec, frac):
    """[(start_idx, end_idx, length_s)] where pumping had stopped.

    The cut-off is relative to the rate the job actually ran at, not a fixed
    number: these charts carry N2 rate on the same axis as slurry rate and the
    working level differs by an order of magnitude between reports.
    """
    r = np.nan_to_num(np.asarray(rate, float), nan=0.0)
    live = r[r > 0.3]
    if live.size < 10:
        return []
    hi = float(np.percentile(live, 60))
    on = r > frac * hi
    runs, st = [], None
    for k, v in enumerate(on):
        if not v and st is None:
            st = k
        elif v and st is not None:
            runs.append((st, k))
            st = None
    if st is not None:
        runs.append((st, len(on)))
    # a quiet stretch at the very start or end is lead-in/tail, not a boundary
    runs = [(a, b) for a, b in runs if a > 0 and b < len(on)]
    return sorted(((a, b, (b - a) * sample_sec) for a, b in runs),
                  key=lambda t: t[2], reverse=True)


# how far below the working level counts as "stopped" — swept because a shut-in
# between zones reads as a hard zero on some reports and as a slow idle on
# others, and the caption tells us how many boundaries the right value finds
# Kept deliberately low. Raising the top of the ladder does not add coverage,
# it steals it: at 0.42 the slurry rate on 00017's "Zones 15-18" page happens
# to yield three gaps and would be taken in preference to the concentration
# curve, which gives the same three cleanly at every threshold.
_THRESHOLDS = (0.08, 0.10, 0.12, 0.18, 0.25, 0.35)

# Which curve marks the boundaries, in the order they are tried.
#
# Rate first: it is unambiguous when the pumps actually stopped between zones.
# But zones can run back to back with no rate drop at all — 00017's "Zones
# 12-14" and "Zones 15-18" show one rate gap for three and four zones — and
# there the proppant concentration still returns to zero at every changeover.
# Concentration is not tried first because it also drops to zero WITHIN a
# zone, during pad and flush: on 00023's two-zone page it finds four gaps
# where the rate finds the one real one.
_SIGNALS = ("Slurry Rate", "WH Prop Conc", "BH Prop Conc", "Tr Press")


def split_page(samples, data, nzones, sample_sec=1.0, min_gap_s=300.0):
    """Cut one Progress page into per-zone segments.

    -> [(start_idx, end_idx)] with exactly `nzones` entries, or None when the
    pumping data does not show that many treatments.

    The caption says how many zones are on the page, so the threshold that is
    right for this report is the one finding exactly that many boundaries. If
    none does, the page is left alone: a caption can be job-wide rather than
    per-page (00004 repeats "Zones 1-8" over single-treatment charts), and
    splitting on a count the data disagrees with would label real stages with
    zone numbers that are not theirs.
    """
    n = len(samples)
    if nzones <= 1 or n < 2:
        return None

    want = nzones - 1
    for name in _SIGNALS:
        signal = data.get(name)
        if signal is None:
            continue
        counts, runsets = [], []
        for frac in _THRESHOLDS:
            runs = [r for r in _quiet_runs(signal, sample_sec, frac)
                    if r[2] >= min_gap_s]
            counts.append(len(runs))
            runsets.append(runs)
        # Longest unbroken stretch of the ladder that agrees on the right
        # count. Hitting the number at a single threshold proves nothing: on
        # 00017's twelve-zone page the concentration dips eleven times briefly
        # enough to look like eleven boundaries at one setting, and those cuts
        # land mid-treatment. A real set of boundaries survives the sweep.
        start = length = 0
        i = 0
        while i < len(counts):
            if counts[i] != want:
                i += 1
                continue
            j = i
            while j + 1 < len(counts) and counts[j + 1] == want:
                j += 1
            if j - i + 1 > length:
                start, length = i, j - i + 1
            i = j + 1
        if length >= _MIN_STABLE:
            runs = runsets[start + length // 2]      # middle of the stable band
            if name == "Slurry Rate":
                cuts = [(a + b) // 2 for a, b, _len in runs]
            else:
                cuts = _cuts_at_pumps(runs, data, sample_sec)
            return _bounds(sorted(cuts), n)
    return None


# how many neighbouring thresholds must agree before a boundary set is believed
_MIN_STABLE = 3

# A pumping break inside a concentration pause: slurry rate below this share
# of the page's working rate for at least _DIP_MIN_S. Between MView zones the
# rate falls to a ball-drop rate, a small fraction of the working rate, or to
# zero for a few minutes; within a zone, pad and flush run at full rate.
_DIP_FRAC = 0.35
_DIP_MIN_S = 60.0


def _rate_dips(data, sample_sec):
    """-> f(a, b): the longest stretch in samples [a, b) where the slurry
    rate is down at a pumping break, as (start, end), or None. None for the
    whole page when it carries no usable rate."""
    rate = data.get("Slurry Rate")
    if rate is None:
        return None
    r = np.nan_to_num(np.asarray(rate, float), nan=0.0)
    live = r[r > 0.3]
    if live.size < 10:
        return None
    down = r < _DIP_FRAC * float(np.percentile(live, 60))
    need = max(1, int(round(_DIP_MIN_S / sample_sec)))

    def longest(a, b):
        best, st = None, None
        for k in range(a, b + 1):
            if k < b and down[k]:
                if st is None:
                    st = k
            elif st is not None:
                if k - st >= need and (best is None or
                                       k - st > best[1] - best[0]):
                    best = (st, k)
                st = None
        return best
    return longest


def _cuts_at_pumps(runs, data, sample_sec):
    """Cuts for boundary runs found on a curve other than the rate.

    A concentration pause runs from the end of one zone's sand to the start
    of the next zone's, and its middle is not where the zone changed: the
    flush at full rate comes first, then the rate drops to the ball-drop
    rate, then sand resumes. On 00256 p50 the flush outlasts the ball drop,
    the middle falls in the flush, and the last minute of zone 1's flush went
    to zone 2 (Carmine, #116; 00195 p82 the same at several cuts, #115).
    Where the rate shows a pumping break inside the pause, the cut is kept
    INSIDE that break: a middle that falls while the pumps are still up
    moves to where they came down, one already in the break stays where it
    was. Moving it only that far keeps
    the cuts where the summary sheets' printed starts put the zone changes —
    measured on 00256 and 00195 those sit at the break's start, not its
    middle — so the clock fitted to them does not shift."""
    dip = _rate_dips(data, sample_sec)
    out = []
    for a, b, _len in runs:
        out.append(_inside_break((a + b) // 2, dip(a, b) if dip else None))
    return out


def _inside_break(cut, brk):
    """`cut` moved into the pumping break `brk` (start, end), if there is
    one."""
    if not brk:
        return cut
    return min(max(cut, brk[0]), brk[1] - 1)


def split_page_at_pumps(samples, data, nzones, sample_sec=1.0,
                        min_gap_s=300.0):
    """-> [(start_idx, end_idx)] with exactly `nzones` entries, or None.

    Tried after split_page and after the summary sheet's printed times have
    had their say (pipeline._split_progress): where a sheet times the zones
    its choice among the pauses is the better one — a long shut-in is cut at
    the start it prints, not in its middle."""
    n = len(samples)
    if nzones <= 1 or n < 2:
        return None
    return _split_on_conc_at_pumps(data, n, nzones - 1, sample_sec, min_gap_s)


def _split_on_conc_at_pumps(data, n, want, sample_sec, min_gap_s):
    """Last data-only try: concentration pauses that hold a pumping break.

    Concentration returns to zero between zones and also inside them (pad,
    flush, a sweep), so its pauses often outnumber the boundaries; the rate
    alone can miss them, falling only for a minute or two at the ball drop.
    A boundary is where BOTH happen: sand off and pumps down. On 00366 p83
    the concentration pauses several more times than there are zone changes
    at every threshold and the rate shows only a few long breaks, so without
    the summary sheet the page stayed whole (Carmine, #114); the pauses that
    hold a rate break come out at exactly one per changeover at every
    threshold. Held to the same rule as split_page: the
    count must be the caption's and hold across _MIN_STABLE thresholds."""
    dip = _rate_dips(data, sample_sec)
    if dip is None:
        return None
    for name in ("WH Prop Conc", "BH Prop Conc"):
        signal = data.get(name)
        if signal is None:
            continue
        sets = []
        for frac in _THRESHOLDS:
            runs = sorted(r for r in _quiet_runs(signal, sample_sec, frac)
                          if r[2] >= min_gap_s)
            cuts = []
            for a, b, _len in runs:
                got = dip(a, b)
                if got:
                    cuts.append(_inside_break((a + b) // 2, got))
            sets.append(cuts)
        best = length = 0
        i = 0
        while i < len(sets):
            if len(sets[i]) != want:
                i += 1
                continue
            j = i
            while j + 1 < len(sets) and len(sets[j + 1]) == want:
                j += 1
            if j - i + 1 > length:
                best, length = i, j - i + 1
            i = j + 1
        if length >= _MIN_STABLE:
            return _bounds(sorted(sets[best + length // 2]), n)
    return None


def pump_onset(data, a, b, sample_sec=1.0, frac=0.25):
    """Seconds into samples [a, b) before the pumps come on, or 0.

    "On" is the same test _quiet_runs makes — slurry rate above a fraction of
    the rate the page actually ran at — so a segment that opens on a long
    shut-in (the first zone of a page opens with the chart) reports how long
    it waited.
    """
    rate = data.get("Slurry Rate")
    if rate is None or b <= a:
        return 0
    r = np.nan_to_num(np.asarray(rate, float), nan=0.0)
    live = r[r > 0.3]
    if live.size < 10:
        return 0
    on = np.flatnonzero(r[a:b] > frac * float(np.percentile(live, 60)))
    return int(round(on[0] * sample_sec)) if on.size else 0


def trim_last_zone(bounds, data):
    """`bounds` with the LAST zone ended at the page's last plotted sample.

    The cuts between zones are pumping breaks, but the last zone's end is
    simply the page's length — the time axis — and MView draws its axis to a
    round number past the data: 00194's "Zones 3-19" stops plotting at 1363
    min of a 1400-min axis, 00188's "Zones 7-28" leaves the last 85 min of
    its axis empty. Exported to the axis end, the last zone was the longest
    on the page by the length of the blank, every channel came out 26-49%
    filled, and the zone overlapped the next page's first zone.

    Only the trailing stretch where NO channel plots is dropped; a channel
    still recording after the pumps stop (shut-in pressure) keeps the zone
    open.
    """
    if not bounds:
        return bounds
    last = 0
    for v in data.values():
        ok = np.flatnonzero(np.isfinite(np.asarray(v, float)))
        if ok.size:
            last = max(last, int(ok[-1]) + 1)
    a, b = bounds[-1]
    if a < last < b:
        return list(bounds[:-1]) + [(a, last)]
    return bounds


def _bounds(cuts, n):
    out, prev = [], 0
    for c in cuts:
        out.append((prev, c))
        prev = c
    out.append((prev, n))
    return out


# How far a candidate gap may sit from the start time the summary prints for
# that zone and still be taken as that zone's boundary. The printed times are
# rounded to the minute and the gap midpoint is the middle of a shut-in that
# can run twenty minutes, so this is not tight.
_MATCH_TOL_MIN = 20.0
# A candidate set is only worth testing if it is in the right neighbourhood:
# a page of N zones that offers twice N gaps is not over-segmented, it is
# something else.
_MAX_EXTRA = 8


def split_page_by_table(samples, data, zones, ztimes, sample_sec=1.0,
                        min_gap_s=300.0):
    """Cut a page the data OVER-segments, letting the printed times choose.

    -> ([(start_idx, end_idx)], t0_minutes) or None.

    split_page believes a set of boundaries only when its COUNT is exactly the
    caption's, and that count is often one or two too many. Proppant
    concentration returns to zero during pad and flush as well as between
    zones, so 00194's "Zones 3-19" page shows nineteen quiet runs where
    seventeen zones need sixteen boundaries — stable at every threshold, and
    rejected. Its seventeen zones went out as one 23-hour graph while the
    "Zones 20-35" page beside it, whose concentration happens to dip exactly
    fifteen times, split cleanly. That is the whole of Carmine's report: one
    block of stages fused, the block after it fine.

    The Multiple-Zone summary prints when each zone started, and those times
    say which candidates are real. On that page they pick out sixteen of the
    nineteen to within 5 minutes and leave three — 669, 745 and 954 minutes —
    with no zone to belong to.

    The printed times are used only to CHOOSE among boundaries the pumping
    data proposed, never to place one: a zone the summary does not name still
    gets its boundary from the data, taken from the candidates left over
    between its neighbours.
    """
    n = len(samples)
    want = len(zones) - 1
    if want < 1 or n < 2:
        return None
    span_min = n * sample_sec / 60.0
    printed = {z: _minutes((ztimes.get(z) or {}).get("start")) for z in zones}
    printed = {z: m for z, m in printed.items() if m is not None}
    if len(printed) < max(2, int(round(0.5 * len(zones)))):
        return None                     # too little printed to choose with

    for name in _SIGNALS:
        signal = data.get(name)
        if signal is None:
            continue
        seen = set()
        for frac in _THRESHOLDS:
            runs = [r for r in _quiet_runs(signal, sample_sec, frac)
                    if r[2] >= min_gap_s]
            # An exact count is split_page's to take when it holds across
            # the threshold ladder. One that holds at a single setting is
            # not trusted there, but here every cut must also land on the
            # start the sheet prints for it, which is the proof the ladder
            # was standing in for: 00258's twenty-five zones show 24 pauses
            # at two settings only, each within minutes of its printed start.
            if not (want <= len(runs) <= want + _MAX_EXTRA):
                continue
            runs = sorted(runs, key=lambda r: r[0] + r[1])
            cuts = tuple((a + b) // 2 for a, b, _l in runs)
            if cuts in seen:
                continue
            seen.add(cuts)
            got = _match_cuts([c * sample_sec / 60.0 for c in cuts],
                              zones, printed, span_min,
                              [(a * sample_sec / 60.0, b * sample_sec / 60.0)
                               for a, b, _l in runs])
            if got is None:
                continue
            chosen, t0 = got
            idx = [int(round(c * 60.0 / sample_sec)) for c in chosen]
            if any(c <= 0 or c >= n for c in idx) or \
                    any(idx[i] >= idx[i + 1] for i in range(len(idx) - 1)):
                continue
            return _bounds(idx, n), t0
    return None


def _gap_dist(span, t):
    """Minutes from `t` to a pause (lo, hi): 0 inside it, else to its edge."""
    lo, hi = span
    if lo <= t <= hi:
        return 0.0
    return min(abs(t - lo), abs(t - hi))


def _match_cuts(cands, zones, printed, span_min, spans=None):
    """-> ([cut_minute per zone after the first], t0) or None.

    `spans` are the pauses the candidates are the middles of, (start, end) in
    minutes. A printed start is measured against the PAUSE — 0 anywhere in
    it, else to its nearer edge — not against its middle. A zone's printed
    start falls where the pumps came back on, which is the pause's END: on a
    four-minute pause that is two minutes from the middle, but 00256 waited
    68 minutes between zones 3 and 4 (12:02-13:10), the middle sat 25
    minutes from the printed 13:10, past the tolerance, and the whole page
    fell back to cutting on the printed times — which cannot place zone 10,
    whose start the sheet leaves blank. Without `spans` each candidate is a
    point and this is the old midpoint test exactly.
    """
    if spans is None:
        spans = [(c, c) for c in cands]
    # Where on the clock does the page open? Every (printed zone, candidate)
    # pair implies an origin; the right one is agreed by many pairs at once,
    # the same test anchor_t0 makes.
    implied = [(printed[z] - c) % DAY for z in printed for c in cands]
    implied += [printed[zones[0]] % DAY] if zones[0] in printed else []
    if not implied:
        return None
    # Densest window of width 2*tol, over the sorted values wrapped once round
    # the clock. A 30-zone page implies 900 origins and the pairwise form of
    # this cost minutes per page.
    order = sorted(implied)
    ring = order + [v + DAY for v in order]
    best, best_n, j = None, 0, 0
    for i in range(len(order)):
        if j < i:
            j = i
        while j + 1 < len(ring) and ring[j + 1] - ring[i] <= 2 * _MATCH_TOL_MIN:
            j += 1
        if j - i + 1 > best_n:
            best_n = j - i + 1
            best = (sum(ring[i:j + 1]) / best_n) % DAY
    if best is None or best_n < max(2, int(round(0.5 * len(printed)))):
        return None

    # The window's centre is only an estimate — good to about a quarter hour,
    # because a zone's printed start is not the instant the pumps came back
    # on. Match against it, re-read the origin off the zones that matched, and
    # match again: taking the nearest candidate zone by zone against a t0 a
    # sixth of an hour out walked 00275 onto its neighbour's boundary at zone
    # 18 and lost the page.
    pick = want = None
    for _pass in range(3):
        want = _targets(zones, printed, best, span_min)
        if want is None:
            return None
        pick = _assign(cands, want, spans)
        if pick is None:
            return None
        off = sorted(cands[pick[k]] - want[k]
                     for k in range(len(want)) if want[k] is not None)
        if not off:
            return None
        mid = off[len(off) // 2]
        if abs(mid) < 0.5:
            break
        # Slide the origin onto the data. A target is (printed - t0), so
        # boundaries sitting `mid` minutes LATER than their targets mean the
        # page opened `mid` minutes EARLIER than guessed: t0 goes down by mid.
        # This used to ADD it, which doubled the error every pass instead of
        # removing it — 3.6, 7.1, 14.2 minutes on 00194's "Zones 3-19" (p98),
        # until the third pass slipped zones 13-16 onto their neighbours'
        # boundaries, failed the tolerance below, and the page fell through to
        # a noisier threshold whose dip 25 min into zone 3 was taken as zone
        # 4's start. Every zone after it was labelled one early and zone 19
        # was handed zone 20's treatment plus the empty end of the axis.
        best = (best - mid) % DAY
    if max(_gap_dist(spans[pick[k]], want[k])
           for k in range(len(want)) if want[k] is not None) > _MATCH_TOL_MIN:
        return None

    # a zone the summary skipped takes a leftover candidate from between its
    # named neighbours, placed where an even run of treatments would put it
    taken = set(pick)
    out, i = [], 0
    while i < len(want):
        if want[i] is not None:
            lo_s, hi_s = spans[pick[i]]
            if hi_s - lo_s > _MATCH_TOL_MIN:
                # A long pause holds the zone's printed start, and its middle
                # can be an hour from it: 00227 waited 2 h before zone 4 and
                # the middle put it at 06:26 against a printed 7:28. Cut at
                # the printed start, kept inside the pause the pumps stopped
                # for. A pause of minutes keeps its middle, as it always has.
                out.append(min(max(want[i], lo_s), hi_s))
            else:
                out.append(cands[pick[i]])
            i += 1
            continue
        j = i
        while j < len(want) and want[j] is None:
            j += 1
        lo_c = out[-1] if out else 0.0
        hi_c = cands[pick[j]] if j < len(want) else span_min
        pool = sorted(c for k, c in enumerate(cands)
                      if lo_c < c < hi_c
                      and (k not in taken or i <= _slot_of(pick, k) < j))
        m = j - i
        if len(pool) < m:
            return None
        out.extend(_even(pool, lo_c, hi_c, m))
        i = j
    if len(out) != len(zones) - 1 or any(out[k] >= out[k + 1]
                                        for k in range(len(out) - 1)):
        return None
    return out, best


def _slot_of(pick, k):
    try:
        return pick.index(k)
    except ValueError:
        return -1


def _targets(zones, printed, t0, span_min):
    """Each zone after the first as minutes from the page's own start.

    None where the summary prints no start for that zone. A clock time only
    says where in a DAY the zone began, so on a page longer than a day it
    names two positions; zones run in order, so take the first one past the
    zone before it.
    """
    out, after = [], 0.0
    for z in zones[1:]:
        if z not in printed:
            out.append(None)
            continue
        e = (printed[z] - t0) % DAY
        while e <= after - _MATCH_TOL_MIN:
            e += DAY
        if e > span_min + _MATCH_TOL_MIN:
            return None                 # printed past the end of this page
        out.append(e)
        after = e
    return out


def _assign(cands, want, spans=None):
    """One candidate per zone, in order, closest to the printed times overall.

    -> [candidate INDEX per zone] or None. Matching zone by zone to the
    nearest candidate is what breaks when the fitted origin is a few minutes
    out: one zone takes its neighbour's boundary and every zone after it is
    lost. Choosing the whole set at once cannot do that — a subsequence that
    steals a boundary pays for it at the next zone.

    A zone with no printed start costs nothing and simply consumes one
    candidate, which is what reserves a boundary for it inside the run its
    neighbours bracket.
    """
    nz, nc = len(want), len(cands)
    if nz > nc:
        return None
    if spans is None:
        spans = [(c, c) for c in cands]
    inf = float("inf")
    dp = [[inf] * nc for _ in range(nz)]
    back = [[-1] * nc for _ in range(nz)]
    for i in range(nc):
        dp[0][i] = 0.0 if want[0] is None else _gap_dist(spans[i], want[0])
    for k in range(1, nz):
        run_best, run_arg = inf, -1
        for i in range(1, nc):
            if dp[k - 1][i - 1] < run_best:
                run_best, run_arg = dp[k - 1][i - 1], i - 1
            if run_best == inf:
                continue
            cost = 0.0 if want[k] is None else _gap_dist(spans[i], want[k])
            dp[k][i], back[k][i] = run_best + cost, run_arg
    end = min(range(nc), key=lambda i: dp[nz - 1][i])
    if dp[nz - 1][end] == inf:
        return None
    out, i = [0] * nz, end
    for k in range(nz - 1, -1, -1):
        out[k] = i
        i = back[k][i]
        if i < 0 and k:
            return None
    return out


def _even(cands, lo, hi, m):
    """The m of `cands`, in order, sitting closest to an even split of (lo,hi).

    Which leftover gap is zone 11's boundary and which is a dip inside zone
    10? Nothing printed says, so the tie-break is that treatments on one page
    take comparable times: on 00194 the choice is between 590 and 669 minutes
    for the one zone between boundaries at 500 and 685, and 590 splits that
    stretch nearly in half while 669 leaves a 16-minute treatment.
    """
    if len(cands) == m:
        return list(cands)
    want = [lo + (hi - lo) * (k + 1) / (m + 1) for k in range(m)]
    inf = float("inf")
    # dp[k][i]: least error placing targets 0..k-1 in candidates 0..i-1
    dp = [[inf] * (len(cands) + 1) for _ in range(m + 1)]
    back = [[None] * (len(cands) + 1) for _ in range(m + 1)]
    dp[0][0] = 0.0
    for i in range(len(cands) + 1):
        dp[0][i] = 0.0
    for k in range(1, m + 1):
        for i in range(k, len(cands) + 1):
            skip = dp[k][i - 1]
            take = dp[k - 1][i - 1] + abs(cands[i - 1] - want[k - 1])
            if take <= skip:
                dp[k][i], back[k][i] = take, True
            else:
                dp[k][i], back[k][i] = skip, False
    out, k, i = [], m, len(cands)
    while k > 0:
        if back[k][i]:
            out.append(cands[i - 1])
            k -= 1
        i -= 1
    return list(reversed(out))


def table_split(ztimes, lo, hi, n, sample_sec, span_min):
    """Cut at the times the summary table prints, when the data cannot.

    Zones can run back to back with no break at all — 00017's twelve-zone
    overview pumps almost continuously for 1250 minutes — and then the chart
    holds no boundary to find. The table still records when each zone started,
    and on that page those times are coherent: eleven zones from 3:20 to 23:36,
    1216 minutes across a 1250-minute plot.

    -> ([(start_idx, end_idx)], [zone_no]) or None. The zone list comes from
    the table rather than the caption, which tends to name a wider range than
    the chart actually holds.
    """
    zones, z = [], lo
    while z <= hi and _minutes((ztimes.get(z) or {}).get("start")) is not None:
        zones.append(z)
        z += 1
    if len(zones) < 2:
        return None
    offs, prev, acc = [0.0], _minutes(ztimes[zones[0]]["start"]), 0.0
    for zz in zones[1:]:
        m = _minutes(ztimes[zz]["start"])
        step = (m - prev) % DAY            # a step of 0 means a repeated cell
        if step <= 0:
            return None
        acc += step
        offs.append(acc)
        prev = m
    # The zones must lie along THIS chart: overrunning it means the table
    # describes a different window, and bunching into the first half means the
    # times are chained placeholders rather than real starts.
    if not (span_min * 0.5 <= acc <= span_min * 1.02):
        return None
    cuts = [int(o * 60.0 / sample_sec) for o in offs[1:]]
    if any(c <= 0 or c >= n for c in cuts):
        return None
    return _bounds(cuts, n), zones


def _minutes(hhmm):
    m = _HHMM.match(hhmm or "")
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


DAY = 24 * 60


def zone_start_minutes(times, zone):
    """A zone's printed Start Time as minutes since midnight, or None."""
    return _minutes((times.get(zone) or {}).get("start"))


def anchor_t0(zone_nos, offsets_min, times, tol_min=25.0):
    """Where on the clock the chart starts, from the zones' printed times.

    Rather than stamping each zone with its own table entry, this fits ONE
    origin for the page and reads every zone off the chart's own axis from
    there. The axis is exact and evenly spaced; the printed times are rounded
    to the minute, are missing for some zones, and on some sheets are plain
    wrong. Anchoring uses them for the one thing they are reliable for —
    saying where on the clock the picture sits — and takes the spacing from
    the chart.

    Each zone with a printed start implies an origin of (start - its offset).
    Agreement between those implied origins is the check: zones really pumped
    in the order and spacing the chart shows, so a table that describes this
    chart produces a cluster, and one that does not scatters.

    -> (t0_minutes_since_midnight, n_supporting) or None.
    """
    implied = []
    for zone, off in zip(zone_nos, offsets_min):
        m = _minutes((times.get(zone) or {}).get("start"))
        if m is not None:
            implied.append((m - off) % DAY)
    if len(implied) < 2:
        return None

    def near(a, b):
        d = abs(a - b) % DAY
        return min(d, DAY - d) <= tol_min

    best, best_n = None, 0
    for cand in implied:
        grp = [v for v in implied if near(v, cand)]
        if len(grp) > best_n:
            # average within the cluster, unwrapped around the candidate so a
            # group straddling midnight does not average to the far side
            off = [((v - cand + DAY / 2) % DAY) - DAY / 2 for v in grp]
            best, best_n = (cand + sum(off) / len(off)) % DAY, len(grp)
    # a lone agreeing pair proves nothing; require a real majority
    if best_n < 2 or best_n * 2 < len(implied):
        return None
    return best, best_n
