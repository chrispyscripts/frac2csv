"""The operator's daily report as a source of dates and clocks.

Every vendor reader here dates its charts from a sheet the VENDOR prints — a
Stimulation Service Report, a Zone Summary, a Treatment Summary grid, a Daily
Stage Summary. When that sheet is not in the document, the reader has nothing,
and that is not rare:

  - 00020 is 493 pages with no Treatment Summary grid anywhere, and its charts
    plot "Time (min)" from 0, so nothing on the vendor side can clock them.
    81 charts, every one dated, not one with a start time.
  - 00121 carries no Service Report, no Zone Summary and no Frac Stage Details
    — its PRC charts print a clock and no calendar.
  - Across the 184 pure-vector filings, 173 carry NONE of the four sheets.

The operator's daily report is the answer to all of them, and it is the same
answer because it is the same document: whoever pumped the job, the operator
files a day-by-day log, and its rows carry a start, an end, an activity code
and the stage in the comment, under the page's own report date.

    00121:  17:15 | 18:30 | 1.25 FRAC | Frac. Job | Started pumping on Stage #10.
    00020:  08:00 | 11:30 | 3.50 | 11.50 FRAC | PP  | ... | Frac Stage # 1 (...)

Same shape, one extra cumulative-hours column. So this reads rows structurally
— two clocks, then whatever, then the text up to the next row — rather than by
counting columns.

WHAT THIS IS NOT. It is a LAST RESORT, below anything the chart or the vendor
sheet says. Where a chart prints its own clock, that clock wins and this only
fills what is missing — and on 00121 the two can be compared, which is how the
lost-PM bug surfaced. Where the chart plots elapsed minutes there is nothing
to check against, so a caller taking a time from here should say so.
"""
import re

# The wordings seen so far — and the list is NOT the test, because it kept
# being wrong. 00121 says "Regulatory_Daily Completion and Workover", 00020
# "Daily Completion Operations", 00588 "Daily Completion & WS (board report)",
# 00445 "DC & Workover - WellOps Regulatory Report". Every new file found a
# fifth spelling, and 00588's 15 charts went undated for no better reason than
# a title this list had not met yet.
MARKERS = (
    "Regulatory_Daily Completion and Workover",
    "Daily Completion Operations",
    "Daily Completion and Workover",
    "Daily Completion & WS",
    "DC & Workover",
)

_REPORT_DATE = re.compile(
    r"(?i)Report\s*(?:#\s*[\d.]+,\s*)?Report\s*Date:\s*(\d{1,2})/(\d{1,2})/(\d{4})")
_ANY_DATE = re.compile(r"(?i)Report\s*Date:\s*(\d{1,2})/(\d{1,2})/(\d{4})")
_CLOCK_LINE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
# The stage number, read ONLY from inside a row. A comment that ends "ready to
# Frac Stage #" is followed by the next cell — a clock — and a regex allowed to
# run past the row boundary reads "16:30" as stage 16.
# Plural too — "Frac stages # 1" is a stage mention and pretending it is not
# would leave the row looking unambiguous when it is not. See stage_times.
_STAGE = re.compile(r"(?i)stages?\s*#?\s*(\d{1,3})(?!\s*:)")
# The activity CODE, not the word. Every row's code sits on its own line with
# its hours — "1.25 FRAC", "11.50 FRAC", "0.50 ACID" — and the word "frac"
# turns up in the COMMENTS of rows that are not frac rows at all: the acid row
# on 00121 p30 ends "ready to Frac Stage #", and matching the bare word made
# that row answer for stage 10 at 16:00 when pumping began at 17:15.
# How many lines after its start clock a row's own comment can run. Comments
# are wordy but bounded; the page furniture that follows a time log is not.
_MAX_ROW_LINES = 12

_FRAC_CODE = re.compile(r"(?im)^\s*[\d.]+\s+FRAC\s*$")
# A row whose comment OPENS with its own time range and its own stage:
#   "10:19 - 12:38 - Frac, stage #1 - 6624.0 - 6664.8 mKB."
# Strathcona's "Daily Initial Completion Report" writes every frac row that
# way and then goes on to mention the NEXT stage it prepared for, so 47 of
# 00664's 53 frac rows name two stages and the guard below refused all of
# them — the file yielded 5 stages out of 49. The time range is what makes
# this specific rather than "take the first number": it is the row saying
# when IT pumped, and the stage immediately after it is the one that pumped.
_OWN_STAGE = re.compile(r"\b\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}\s*-\s*"
                        r"[^\n]*?\bstage\s*#?\s*(\d{1,3})\b", re.I)

# Some 2024 operator daily reports (00853, 00858) keep a time log of a
# different shape: a start clock, the hours, the running hours and the
# activity, with no end clock —
#
#     HH:MM | 1.50 | 9.25 Stimulation | Frac  Interval # 3 ...
#
# and each sheet dates itself only by the period it covers, "3/14/2031 00:00
# to 3/14/2031 23:59" (a last sheet stops early: "... 3/20/2031 09:40").
# Nothing in it matched: no two clocks in a row, no FRAC code, no "Stage",
# no "Report Date:" — so 00853 and 00858 gave up 28 and 39 dated frac starts.
# Read only where the page prints that log's own "Dur (hr)" column and no row
# of the two-clock shape, so no page read today reads any differently.
_PERIOD = re.compile(
    r"(\d{1,2})/(\d{1,2})/(\d{4})\s+([01]?\d|2[0-3]):([0-5]\d)\s+to\s+"
    r"(\d{1,2})/(\d{1,2})/(\d{4})\s+([01]?\d|2[0-3]):([0-5]\d)")
_DUR_HEAD = re.compile(r"Dur\s*\(hr\)")
_DUR_LINE = re.compile(r"^\d{1,2}\.\d{2}\b")
# The activity column wraps inside its cell, so "Stimulation" arrives as
# "Stimulat" / "ion". "Frac Equip RU&RD" and the NPT rows also say "Frac" and
# are not the frac; only the stimulation row is.
_STIM_CODE = re.compile(r"(?m)^[\d.\s]*\bStimulat(?:ion|[ \t]*\n[ \t]*ion)\b")
# The interval the row fracced, always written with its "#": "Interval # 12".
# The "#" is required — "Interval 4100.5" is a depth.
_INTERVAL = re.compile(r"(?i)\b(?:interval|stage)\s*#\s*(\d{1,3})\b")
_FRAC_INTERVAL = re.compile(r"(?i)\bfrac\s+(?:interval|stage)\s*#\s*(\d{1,3})\b")


def is_daily_report(text):
    """Is this page a daily operations sheet?

    Recognised by SHAPE first and title second: a page that prints a report
    date and a run of time-log rows IS a daily report whatever its heading
    says. Over-matching is cheap here — stage_times() then requires a FRAC
    code row naming a stage, so a page that merely looks like one contributes
    nothing — while under-matching costs a whole file its clocks.
    """
    # "&" and "and" are the same title. Operators print it both ways and OCR
    # picks whichever it likes, so ARC's "Daily Completion and WS (board
    # report)" missed the "Daily Completion & WS" marker by one word — and
    # then missed the shape test too, because the time-log rows on that
    # scanned page OCR as "| endtime | burt) | Code _]". lib1 read it as a
    # Liberty chart and reported a broken one.
    flat = text.replace("&", "and")
    if any(m.replace("&", "and") in flat for m in MARKERS):
        return True
    return report_date(text) is not None and len(rows(text)) >= 2


def _ymd(mo, dy, yr):
    mo, dy, yr = int(mo), int(dy), int(yr)
    if not (1 <= mo <= 12 and 1 <= dy <= 31 and 1990 <= yr <= 2100):
        return None
    return f"{yr:04d}-{mo:02d}-{dy:02d}"


def report_date(text):
    """-> 'YYYY-MM-DD' for this daily sheet, or None.

    The "Report Date:" a sheet prints, or else the first day of the period
    it covers (see _PERIOD).
    """
    m = _ANY_DATE.search(text)
    if m:
        return _ymd(m.group(1), m.group(2), m.group(3))
    p = _period(text)
    return p[0] if p else None


def _period(text):
    """-> (first day, 'HH:MM' it starts, last day) of the period a sheet
    covers, or None. Only the shape _PERIOD describes."""
    m = _PERIOD.search(text)
    if not m:
        return None
    a = _ymd(m.group(1), m.group(2), m.group(3))
    b = _ymd(m.group(6), m.group(7), m.group(8))
    if not a or not b or b < a:
        return None
    return a, f"{int(m.group(4)):02d}:{m.group(5)}", b


def rows(text):
    """-> [(start_hhmm, body)] for each time-log row on the page.

    A row begins where a clock line is followed by another clock line, and
    runs to the start of the next row. Bounding the body matters more than
    parsing the columns: the stage number has to be read from THIS row and
    not from the next row's clock.
    """
    lines = text.splitlines()
    starts = []
    for i in range(len(lines) - 1):
        a = _CLOCK_LINE.match(lines[i].strip())
        b = _CLOCK_LINE.match(lines[i + 1].strip())
        if a and b:
            starts.append((i, f"{int(a.group(1)):02d}:{a.group(2)}"))
    if not starts and _DUR_HEAD.search(text):
        # the start-and-hours log (see _PERIOD): a clock, then the hours
        for i in range(len(lines) - 1):
            a = _CLOCK_LINE.match(lines[i].strip())
            if a and _DUR_LINE.match(lines[i + 1].strip()) and \
                    not (i and _CLOCK_LINE.match(lines[i - 1].strip())):
                starts.append((i, f"{int(a.group(1)):02d}:{a.group(2)}"))
    out = []
    for n, (i, hhmm) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        # The LAST row would otherwise run to the end of the page and swallow
        # whatever follows the time log. On 00588 what follows is a period
        # summary — "Frac stages # 1, Pump Down stage # 2" — and absorbing it
        # put the PUMP-DOWN stage's number on the FRAC row's clock. A row's
        # own comment is a handful of lines; anything further down the page
        # belongs to something else.
        end = min(end, i + _MAX_ROW_LINES)
        out.append((hhmm, "\n".join(lines[i:end])))
    return out


def stage_times(text):
    """-> {stage: 'HH:MM'} from this page's FRAC rows."""
    return {s: v[0] for s, v in _stage_rows(text).items()}


def _stage_rows(text):
    """-> {stage: ('HH:MM', runs to midnight)} from this page's FRAC rows.

    The second item says whether any of the stage's rows on this sheet ends
    at midnight — what lets index() join a frac the next sheet carries on.

    The EARLIEST frac row for a stage is the one kept: a stage is named again
    in later rows ("ready to Frac Stage #11", "Started pumping on Stage #11")
    and the first is where pumping began.
    """
    got = {}
    for hhmm, body in rows(text):
        if not _FRAC_CODE.search(body):
            # the start-and-hours log names its frac "Stimulation" and the
            # stage "Interval # N" (see _PERIOD); one interval or nothing
            if _DUR_HEAD.search(text) and _STIM_CODE.search(body):
                # the interval the row opens with, "Frac interval #3: ...",
                # before any it goes on to mention ("Launch ... Ball for
                # interval #4", the pump-down of the next)
                found = {int(x) for x in _FRAC_INTERVAL.findall(body)} or \
                    {int(x) for x in _INTERVAL.findall(body)}
                if len(found) == 1:
                    _keep(got, found.pop(), hhmm, body)
            continue
        found = {int(x) for x in _STAGE.findall(body)}
        # A row that names TWO stages names neither. 00588's frac row sits
        # beside "Frac stages # 1,   Pump Down stage # 2" — two stages for two
        # different operations — and taking either one puts a clock on the
        # wrong stage. This is the whole reason the row is read rather than
        # the page: when even the row is ambiguous, it has to say nothing.
        if len(found) == 1:
            stage = found.pop()
        else:
            # ...unless the row says outright which stage is ITS OWN, by
            # opening with the window it pumped in. Tried only where the test
            # above has already given up, so no row that resolves today
            # resolves differently. Still refuses when there are two such
            # openers in one row.
            own = _OWN_STAGE.findall(body)
            if len(own) != 1:
                continue
            stage = int(own[0])
        _keep(got, stage, hhmm, body)
    return got


def _keep(got, stage, hhmm, body):
    start, late = got.get(stage, ("99:99", False))
    got[stage] = (min(start, hhmm), late or _ends_at_midnight(hhmm, body))


def _ends_at_midnight(hhmm, body):
    """Does this row run to the end of its sheet's day?

    Its end clock is "00:00" or "24:00", or, on the start-and-hours log, its
    start plus its hours reach 24:00 (a 22:30 row of 1.50 h).
    """
    lines = [l.strip() for l in body.splitlines()]
    if len(lines) < 2:
        return False
    if lines[1] in ("00:00", "24:00"):
        return True
    m = _DUR_LINE.match(lines[1])
    if m and not _CLOCK_LINE.match(lines[1]):
        h, mi = int(hhmm[:2]), int(hhmm[3:])
        return h * 60 + mi + round(float(m.group(0)) * 60) >= 24 * 60 - 1
    return False


def index(doc):
    """{stage: {'date','start'}} over a whole document's daily reports.

    A stage claimed by two DIFFERENT days is dropped rather than resolved.
    An undated chart is a visible gap; a chart stamped off the wrong day is a
    wrong answer wearing a date — the same rule slb.service_report_index uses.
    """
    seen = {}
    for pno in range(doc.page_count):
        try:
            text = doc[pno].get_text()
        except Exception:
            continue
        if not is_daily_report(text):
            continue
        day = report_date(text)
        if not day:
            continue
        period = None if _ANY_DATE.search(text) else _period(text)
        for stage, (hhmm, late) in _stage_rows(text).items():
            on = day
            # a period that runs past midnight ("06:00 to 06:00"): a row
            # clocked before the period began is the next day's
            if period and period[2] != period[0] and hhmm < period[1]:
                on = period[2]
            days = seen.setdefault(stage, {})
            was, was_late = days.get(on, ("99:99", False))
            days[on] = (min(hhmm, was), late or was_late)
    out = {}
    for stage, days in seen.items():
        if len(days) == 2:
            # ...except a frac that runs past midnight. The sheet closes at
            # midnight and the next one carries the same row on from 00:00 —
            # a frac row that runs to the end of one sheet and the same
            # interval's frac row opening the next at 00:00 (00853 p32-33).
            # That is one frac, and it began the night before. Only when the first day's row runs right up to midnight:
            # 00018 fracs stage 4 from 07:45 to 11:00 and again at 00:00 the
            # next day, and which of those is the stage nothing here can say.
            (d1, (h1, late1)), (d2, (h2, _l2)) = sorted(days.items())
            if late1 and h2 == "00:00" and _next_day(d1) == d2:
                days = {d1: (h1, late1)}
        if len(days) != 1:
            continue                       # two days claim it: say nothing
        day, (hhmm, _late) = next(iter(days.items()))
        out[stage] = {"date": day, "start": f"{hhmm}:00"}
    return out


def _next_day(ymd):
    from datetime import date, timedelta
    y, m, d = (int(x) for x in ymd.split("-"))
    return (date(y, m, d) + timedelta(days=1)).isoformat()
