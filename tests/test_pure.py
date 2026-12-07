"""Unit tests for the pure logic — no PDFs, so these run anywhere.

Every case here is a defect this project actually shipped and then fixed. The
point is not coverage; it is that the SPECIFIC mistakes already paid for
cannot come back silently. Each test names the commit or client report it
comes from.

Run: python3 -m pytest tests/ -q      (or: python3 -m unittest discover tests)
"""
import datetime
import os
import re
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import auto_raster as ar          # noqa: E402
import halliburton_ifs as hifs   # noqa: E402
import slb                       # noqa: E402
import trican_charts as tc       # noqa: E402
import fitz                       # noqa: E402
import frac_core                  # noqa: E402
import halliburton_ifs as ifs     # noqa: E402
import bj1                        # noqa: E402
import bj_fracturing as bjf       # noqa: E402
import canyon                     # noqa: E402
import hal1                       # noqa: E402
import hal1_tables                # noqa: E402
import lib1                       # noqa: E402
import liberty_summary            # noqa: E402
import localapp                   # noqa: E402
import ocr_labels                 # noqa: E402
import pipeline                   # noqa: E402
import pipeline_export as pe      # noqa: E402
import trican2                    # noqa: E402


class ResampleKeepsSteps(unittest.TestCase):
    """frac_core._resample averaged the two vertices of a step into a
    mid-level point, corrupting both ends of every flat run. Mean ink error
    1.008 -> 0.004, and it was also why CalFrac stages would not separate.
    """

    def test_flat_run_is_not_averaged_away(self):
        # _resample(t_min, values, sample_min): vertices in minutes, then the
        # sample GRID in minutes. A step is TWO vertices at the same instant,
        # one per level: flat at 10 for 5 min, step at t=5, flat at 20.
        t_min = [0.0, 5.0, 5.0, 10.0]
        values = [10.0, 10.0, 20.0, 20.0]
        grid = np.arange(0.0, 11.0, 1.0)
        out = frac_core._resample(t_min, values, grid)
        out = np.asarray(out, float)
        self.assertAlmostEqual(out[0], 10.0, places=6)
        self.assertAlmostEqual(out[4], 10.0, places=6,
                               msg="last sample of the low run was averaged")
        self.assertAlmostEqual(out[5], 20.0, places=6,
                               msg="first sample of the high run was averaged")
        self.assertAlmostEqual(out[-1], 20.0, places=6)
        # and nothing in between invented a ramp
        self.assertTrue(np.all((out <= 20.0 + 1e-9) & (out >= 10.0 - 1e-9)))


class ExportFolderPrecedence(unittest.TestCase):
    """#113 — a destination set in Settings was only ever a FALLBACK, so it
    did nothing whenever the PDF's own folder was writable, and the export
    reported success while the chosen folder stayed empty.
    """

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "src")
        self.dest = os.path.join(self.tmp, "dest")
        for d in (self.src, self.dest):
            os.makedirs(d)
        localapp._WRITABLE.clear()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_destination_wins_when_set(self):
        got, _ = localapp.export_folder(self.src, self.dest)
        self.assertEqual(got, self.dest)

    def test_source_used_when_no_destination(self):
        got, _ = localapp.export_folder(self.src, "")
        self.assertEqual(got, self.src)

    def test_readonly_source_still_falls_back(self):
        ro = os.path.join(self.tmp, "ro")
        os.makedirs(ro)
        os.chmod(ro, 0o500)
        try:
            localapp._WRITABLE.clear()
            got, skipped = localapp.export_folder(ro, self.dest)
            self.assertEqual(got, self.dest)
            self.assertEqual(skipped, "")
        finally:
            os.chmod(ro, 0o700)


class TricanYearFromReportSpan(unittest.TestCase):
    """A STAGE INFORMATION cell prints "Feb 10, 10:09 AM" and no year. The
    year comes from the span of dates the report prints about itself. 00156 is
    the case a "use the filing year" rule gets wrong: filed 2019DEC06, printed
    dates 2019-10-19..2020-01-30, job in NOVEMBER 2019.
    """

    def test_parses_the_cell(self):
        self.assertEqual(trican2._parse_start("Feb 10, 10:09 AM"),
                         (2, 10, 10, 9))
        self.assertEqual(trican2._parse_start("Feb 10, 12:05 AM"),
                         (2, 10, 0, 5))    # midnight is 00, not 12
        self.assertEqual(trican2._parse_start("Jul 1, 12:30 PM"),
                         (7, 1, 12, 30))   # noon stays 12
        self.assertIsNone(trican2._parse_start("not a time"))

    def test_year_spanning_new_year(self):
        from datetime import date
        span = [date(2019, 10, 19), date(2020, 1, 30)]
        self.assertEqual(trican2._year_for(11, 14, span), 2019)
        self.assertEqual(trican2._year_for(1, 20, span), 2020)

    def test_no_printed_dates_means_no_guess(self):
        self.assertIsNone(trican2._year_for(2, 10, []))


class OffScaleBlanking(unittest.TestCase):
    """#97 — a curve clipped at the top of its axis was traced as a flat line
    at the axis maximum and exported as though measured. The BOTTOM edge must
    NOT be blanked: concentration legitimately rests at zero there.
    """

    def _mask(self, rows, cols, lit_top=(), lit_bottom=()):
        m = np.zeros((rows, cols), bool)
        m[rows // 2, :] = True                 # a curve across the middle
        for c in lit_top:
            m[0, c] = True
        for c in lit_bottom:
            m[rows - 1, c] = True
        return m

    def test_top_run_is_blanked(self):
        cols = list(range(10, 10 + ar.EDGE_RUN + 3))
        m = self._mask(40, 60, lit_top=cols)
        py = ar.curve_positions(m, edge_blank=True)
        self.assertTrue(np.all(np.isnan(py[cols])),
                        "a clipped run at the top must not export a value")

    def test_bottom_run_is_kept(self):
        cols = list(range(10, 10 + ar.EDGE_RUN + 3))
        m = self._mask(40, 60, lit_bottom=cols)
        py = ar.curve_positions(m, edge_blank=True)
        self.assertTrue(np.all(np.isfinite(py[cols])),
                        "a curve resting at zero is data, not a clip")


class BlackAxisColumn(unittest.TestCase):
    """A black Liberty series used to borrow a colored axis of the same unit,
    because black tick labels are indistinguishable from axis, grid and title
    ink. The borrow is wrong whenever the two axes disagree: 00374's black
    PFR-ZC FR CONC prints 0.00-1.00 across the same span the colored L/m3
    axes use for 0.00-0.50, so every value shipped at HALF size; 01397's
    black Hydr Pressure prints 10..110 running the other way beside a red
    0..100, which pinned a ~19 MPa curve to 90-100.

    lib1._axis_column is the gate that decides a black column is a printed
    axis. It must accept a real one and reject the black numerics that are
    not — or the fit it enables invents a scale.
    """

    @staticmethod
    def _column(values, x0=137.4, pitch=66.7, cy=94.6):
        return [(v, x0 + i * pitch, cy) for i, v in enumerate(values)]

    def test_accepts_a_printed_tick_column(self):
        # 00374 p45: black PFR-ZC FR CONC, six evenly stepped ticks in one row
        self.assertTrue(lib1._axis_column(
            self._column([1.00, 0.80, 0.60, 0.40, 0.20, 0.00])))

    def test_accepts_an_inverted_column(self):
        # 01397: 10..110 increasing DOWN the page — monotonic is enough
        self.assertTrue(lib1._axis_column(
            self._column([10.0, 30.0, 50.0, 70.0, 90.0, 110.0])))

    def test_rejects_scattered_black_numerics(self):
        # page numbers and a well name's digits: same count, different rows
        pts = self._column([1.0, 2.0, 3.0, 4.0])
        pts = [(v, x, cy + i * 40) for i, (v, x, cy) in enumerate(pts)]
        self.assertFalse(lib1._axis_column(pts))

    def test_rejects_uneven_value_steps(self):
        # 0, 1, 2, 10 is not an axis even when the labels line up
        self.assertFalse(lib1._axis_column(self._column([0.0, 1.0, 2.0, 10.0])))

    def test_rejects_uneven_spacing(self):
        pts = self._column([0.0, 0.2, 0.4, 0.6])
        pts[2] = (pts[2][0], pts[2][1] + 25.0, pts[2][2])
        self.assertFalse(lib1._axis_column(pts))

    def test_rejects_too_few_labels(self):
        self.assertFalse(lib1._axis_column(self._column([0.0, 0.5, 1.0])))


class LibertySummaryKinds(unittest.TestCase):
    """Carmine ran 299 Liberty files and got the Summary view on 10.

    Two mechanisms, both fixed: the view was gated on a Liberty CHART having
    extracted, and the sheet names it knew were the old vintage's only. The
    2025 filings print "Time Log", "24 Hour Summary:" and "Completion Field
    Report" and carry no STIMULATION SUMMARY page at all, so every one of them
    came up empty.
    """

    def test_old_vintage_sheets_still_match(self):
        for text, kind in [("STIMULATION SUMMARY\nStage: 1", "stimulation"),
                           ("PROPPANT SUMMARY", "proppant"),
                           ("LIBERTY", "timetracker"),
                           ("Cement Report", "cement")]:
            self.assertEqual(liberty_summary._page_kind(text), kind, text[:20])

    def test_2025_vintage_sheets_match(self):
        for text, kind in [("Time Log\nTime From\nTime To", "timelog"),
                           ("24 Hour Summary:", "dailysummary"),
                           ("24 Hr Summary:", "dailysummary"),
                           ("Completion Field Report", "fieldreport")]:
            self.assertEqual(liberty_summary._page_kind(text), kind, text[:20])

    def test_well_completion_summary_is_not_dropped(self):
        # on the OLD vintage, beside STIMULATION SUMMARY in all 12 files
        # sampled, and it matched nothing before
        self.assertEqual(liberty_summary._page_kind("WELL COMPLETION SUMMARY"),
                         "wellcompletion")

    def test_a_chart_page_is_not_a_summary_sheet(self):
        self.assertIsNone(liberty_summary._page_kind(
            "OVV HZ SUNRISE F5-26-78-17 Stage 13\nLiberty Energy\nPRC"))

    def test_every_kind_has_a_title(self):
        # a kind with no title renders in the Lab as its bare slug
        for kind, _pat in liberty_summary.SUMMARY_KINDS:
            self.assertIn(kind, liberty_summary.KIND_TITLES)


class TableCsvNaming(unittest.TestCase):
    """Table CSVs were numbered by position, and the position moves between
    wells. Halliburton 00536 prints 14 tables and 00789 prints 13 — the same
    set minus Cluster Data — so -stages-table-13.csv is Cluster Data in one
    well and Stage Description in the other. Batching a folder and reading
    "table-13" from each silently mixed two different tables.
    """

    def test_named_from_the_title(self):
        used = set()
        self.assertEqual(
            localapp.table_csv_name("00536", "Cluster Data (Hal-1)", 12, used),
            "00536-cluster-data-hal-1.csv")

    def test_same_table_gets_the_same_name_in_a_different_well(self):
        # the whole point: position differs, name does not
        a = localapp.table_csv_name("00536", "Stage Description (Hal-1)", 13, set())
        b = localapp.table_csv_name("00789", "Stage Description (Hal-1)", 12, set())
        self.assertEqual(a.split("-", 1)[1], b.split("-", 1)[1])

    def test_duplicate_titles_do_not_overwrite(self):
        used = set()
        first = localapp.table_csv_name("w", "Treatment Log", 0, used)
        second = localapp.table_csv_name("w", "Treatment Log", 1, used)
        self.assertNotEqual(first, second)
        self.assertEqual(second, "w-treatment-log-2.csv")

    def test_untitled_table_falls_back_to_its_index(self):
        self.assertEqual(localapp.table_csv_name("w", "", 4, set()),
                         "w-table-5.csv")
        self.assertEqual(localapp.table_csv_name("w", "///", 0, set()),
                         "w-table-1.csv")

    def test_name_is_filesystem_safe(self):
        nm = localapp.table_csv_name("w", "Avg / Max Technical Data (Hal-1)",
                                     0, set())
        self.assertNotIn("/", nm[1:])
        self.assertEqual(nm, "w-avg-max-technical-data-hal-1.csv")


class TableKind(unittest.TestCase):
    """A Halliburton filing parses 14 tables and they all arrived as an
    undifferentiated list, so "where is the schedule" meant reading every
    title. pipeline.table_kind classifies once, centrally, from the title.
    """

    def test_schedules(self):
        for t in ["Pumping Schedule (design)",          # ifs_tables
                  "Stage Summary (pumped schedule)",    # ifs_tables
                  "Actual Design (pump schedule)",      # hal1_tables, deferred
                  "Job Design"]:                        # Liberty, not parsed yet
            self.assertEqual(pipeline.table_kind(t), "schedule", t)

    def test_schedule_beats_summary_when_the_title_says_both(self):
        # the ordering trap: this one is a schedule with "Summary" in its name
        self.assertEqual(pipeline.table_kind("Stage Summary (pumped schedule)"),
                         "schedule")

    def test_logs(self):
        for t in ["Event log (Hal-1)", "Treatment Log", "Time Log",
                  "TimeTracker Log"]:
            self.assertEqual(pipeline.table_kind(t), "log", t)

    def test_summaries(self):
        for t in ["Proppant Summary (Hal-1)", "Interval summaries",
                  "Totals — per-interval frac summary", "Treatment Details",
                  "Completion Details",
                  "well — per-stage engineering data (Trican)"]:
            self.assertEqual(pipeline.table_kind(t), "summary", t)

    def test_unknown_titles_are_other_not_a_guess(self):
        for t in ["Tubular Data (Hal-1)", "Cluster Data (Hal-1)", "", None]:
            self.assertEqual(pipeline.table_kind(t), "other", str(t))


class CanyonOverviewPage(unittest.TestCase):
    """Canyon prints a per-day OVERVIEW plot covering several stages. Those
    pages carry no depth, so the bare "#N" fallback read each as the FIRST
    stage of its range: 00011 handed back stages 1, 7, 15 and 22 twice, the
    second copy 420/528/414/241 minutes long against a 68-minute median, and
    the Lab merged them by key and drew stage 1 on a 7-hour axis.

    The depth form must keep winning — "#1 - 3689.04m" is a real stage, and
    3689 must never read as the end of a range.
    """

    RANGE = re.compile(r"#\s*(\d+)\s*-\s*(\d+)(?![\d.,])(?!\s*m\b)")

    def _is_overview(self, text):
        m = self.RANGE.search(text)
        return bool(m and int(m.group(2)) > int(m.group(1)))

    def test_ranges_are_overviews(self):
        for t in ["Interval: #1 - 6", "Interval: #7-14",
                  "Interval: #15 - 21", "Interval: #22 - 25"]:
            self.assertTrue(self._is_overview(t), t)

    def test_a_depth_is_not_a_range(self):
        # the trap: "3689" is a plausible second number, ".04m" is what says no
        for t in ["Interval: #1 - 3689.04m", "Interval: #2 - 3638.03m",
                  "Interval: #12 - 3,709.32 m"]:
            self.assertFalse(self._is_overview(t), t)

    def test_bare_stage_is_not_a_range(self):
        # the 2017 layouts print "#1" alone and must keep working
        for t in ["Interval: #1", "#14", "Ticket#: 40-010822"]:
            self.assertFalse(self._is_overview(t), t)

    def test_descending_pair_is_not_a_range(self):
        self.assertFalse(self._is_overview("#6 - 1"))

    def test_the_module_raises_a_distinct_type(self):
        self.assertTrue(issubclass(canyon.NotAStageChart, ValueError))


class IfsDoubledPage(unittest.TestCase):
    """#336 "extreme spikes". Some IFS pages draw the whole chart, paint an
    OPAQUE WHITE rectangle over the plot, and draw it again at a different
    scale. Both copies sit in the content stream with the same colours, same
    clip and full opacity, so the collector saw two of every curve and two of
    every tick column: 181 dips on Treating Pressure on 00002 p339, 178 of
    them a single sample long, against a printed curve that is smooth.

    _axis_columns used to take the LONGEST tick chain. The two label sets have
    the SAME length, so that chose between them arbitrarily and read the peak
    as 81.68 MPa where the page prints 77.9. Given the visible plot box it now
    takes the chain that spans it.
    """

    @staticmethod
    def _labels(values, y_at_zero, y_at_max, cx=90.0):
        # a tick column: value -> cy, linear between the two anchors
        top, bot = float(y_at_max), float(y_at_zero)
        hi = max(values)
        return [{"color": 0, "t": str(v), "cx": cx,
                 "cy": bot - (bot - top) * (v / hi)} for v in values]

    def test_box_picks_the_visible_tick_column(self):
        vals = [0, 20, 40, 60, 80, 100]
        hidden = self._labels(vals, y_at_zero=395.0, y_at_max=130.0)
        visible = self._labels(vals, y_at_zero=469.0, y_at_max=135.2)
        box = fitz.Rect(110.4, 135.2, 642.8, 468.4)      # the last white fill
        cols = ifs._axis_columns(hidden + visible, box)
        self.assertTrue(cols, "no tick column found")
        c = cols[0]
        # value at the box bottom must be ~0 and at its top ~100
        self.assertAlmostEqual(c["a"] + c["b"] * 469.0, 0.0, delta=1.0)
        self.assertAlmostEqual(c["a"] + c["b"] * 135.2, 100.0, delta=1.5)

    def test_without_a_box_behaviour_is_unchanged(self):
        vals = [0, 20, 40, 60, 80, 100]
        cols = ifs._axis_columns(self._labels(vals, 469.0, 135.2), None)
        self.assertTrue(cols)
        self.assertAlmostEqual(cols[0]["a"] + cols[0]["b"] * 469.0, 0.0, delta=1.0)

    def test_a_single_draw_page_hides_nothing(self):
        # one ordinary background fill at the top of the stream: the cut index
        # must not exclude the chart that follows it
        doc = fitz.open()
        page = doc.new_page(width=792, height=612)
        page.draw_rect(fitz.Rect(72, 87, 719, 527), color=None,
                       fill=(1, 1, 1), overlay=True)
        page.draw_line(fitz.Point(120, 200), fitz.Point(600, 210),
                       color=(1, 0, 0))
        cut, box = ifs.visible_plot_box(page)
        n_paths = len(page.get_drawings())
        self.assertLess(cut, n_paths - 1,
                        "the only curve on the page was cut away")
        self.assertIsNotNone(box)
        doc.close()


class GreyPlotFrame(unittest.TestCase):
    """#341 — "No charts extracted, only tables". ARC's Alberta MView pages
    rule their plot box in mid grey (0.5, 0.5, 0.5), and _black_segments only
    accepted near-black, so 00089 p62 yielded ONE segment and _detect_frame
    returned None on a perfectly readable chart. 0 series -> 123.

    The widening is strictly additive and must stay that way: the old rule's
    ink still qualifies, an all-black frame still wins outright, and a dark
    COLOURED curve must never qualify as frame ink.
    """

    def test_near_black_still_qualifies(self):
        for c in [(0.0, 0.0, 0.0), (0.1, 0.1, 0.1), (0.0, 0.0, 0.2)]:
            self.assertTrue(frac_core._frame_ink(c), str(c))

    def test_neutral_grey_now_qualifies(self):
        self.assertTrue(frac_core._frame_ink((0.5, 0.5, 0.5)))

    def test_a_coloured_curve_is_not_frame_ink(self):
        # dark green, dark red: below the level cap but not neutral
        for c in [(0.0, 0.5, 0.0), (0.5, 0.0, 0.0), (0.0, 0.0, 0.5),
                  (0.0, 0.5, 0.5)]:
            self.assertFalse(frac_core._frame_ink(c), str(c))

    def test_light_grey_gridlines_are_not_frame_ink(self):
        for c in [(0.76, 0.76, 0.76), (0.87, 0.87, 0.87), (1.0, 1.0, 1.0)]:
            self.assertFalse(frac_core._frame_ink(c), str(c))


class MviewSurfaceAndBottomHole(unittest.TestCase):
    """MView prints each zone twice — "… Surface" and "… Bottom Hole" — as
    different charts carrying different channels. Both are wanted, but they
    share a zone number and BOTH carry Treating Pressure, so under one key they
    merge and that channel gets two sets of values. Same collision as Canyon's
    overview plot. 00089: 123 series, 61 distinct keys -> 122.
    """

    def test_titles_are_tagged(self):
        cases = [("ARC Resources Ltd 102/02-12-066-25W5/00 Surface", " Surface"),
                 ("ARC Resources Ltd 102/02-12-066-25W5/00 Bottom Hole", " BH"),
                 ("ARC Resources Ltd 102/02-12-066-25W5/00 BottomHole", " BH")]
        for head, want in cases:
            page = type("P", (), {"get_text": lambda self, h=head: h})()
            self.assertEqual(pipeline._mview_variant(page), want, head)

    def test_an_untitled_page_is_left_alone(self):
        page = type("P", (), {"get_text": lambda self: "Zones 1-2"})()
        self.assertEqual(pipeline._mview_variant(page), "")


class LibertyStageKeywordCase(unittest.TestCase):
    """#346 — "Stage ? showed as last stage". ARC's Alberta Liberty filings
    title their charts "MIDDLE MONTNEY - STAGE 2", in caps. The fallback stage
    pattern is deliberately case-SENSITIVE, because it reads a trailing
    ALL-CAPS token as part of the name ("1A HRF"), so it matched neither
    "Stage" nor "STG": 32 of 56 charts on 00269 came back with no stage at all
    and collapsed under one blank key. Only the KEYWORD is case-insensitive.
    """

    def _stage(self, text):
        m = (re.search(rf"{lib1._STAGE}\s+([A-Za-z0-9][A-Za-z0-9\- ]*?)\s+of\s+\d+",
                       text, re.I)
             or re.search(rf"{lib1._STAGE}\s+((?:[A-Z]{{2,4}}\s+)?\d+[A-Z]?"
                          r"(?:\s*-\s*[A-Z]{2,4})?(?:[ \t]+[A-Z]{2,4})?)\b()",
                          text))
        return " ".join(m.group(1).split()) if m else None

    def test_all_caps_stage_is_read(self):
        self.assertEqual(self._stage("MIDDLE MONTNEY - STAGE 2"), "2")

    def test_the_spellings_that_already_worked_still_do(self):
        self.assertEqual(self._stage("OVV HZ SUNRISE F5 Stage 13"), "13")
        self.assertEqual(self._stage("Upper Montney - STG 1"), "1")

    def test_an_all_caps_suffix_is_still_part_of_the_name(self):
        # the reason the pattern cannot simply be given re.I
        self.assertEqual(self._stage("Stage 1A HRF"), "1A HRF")

    def test_lowercase_prose_does_not_invent_a_stage(self):
        self.assertIsNone(self._stage("pumped down the stage seven times"))


class BjFracturingSheets(unittest.TestCase):
    """00058 is 218 pages that reported "No extractable data" for weeks
    (#332, #360, #361). It holds no treatment charts at ALL — zero pages carry
    plotted-curve ink — and 66 pages of BJ "Fracturing-Acidizing Treatment"
    sheets nothing read. The pumped schedule is one row per step, in a text
    layer, needing no OCR: 124 rows across 21 fracs on that file.
    """

    def test_cells_lose_wraps_and_thousands_separators(self):
        self.assertEqual(bjf._cell("1,022.97"), "1022.97")
        self.assertEqual(bjf._cell("Slickwater FRP\n@1"), "Slickwater FRP @1")
        self.assertEqual(bjf._cell(None), "")
        # a name that merely contains digits is not a number
        self.assertEqual(bjf._cell("SAND, WHITE, 40/70"), "SAND, WHITE, 40/70")

    def test_completion_type_drops_the_timing_paragraph(self):
        # the header block merges a cell and the timings ride along
        got = bjf._BLEED.sub("", "Plug & Perf Total Time (hrs): 9.2 "
                                 "Non-Pump Time (hrs): 2.6").strip()
        self.assertEqual(got, "Plug & Perf")

    def test_only_numbered_steps_become_rows(self):
        rows = [["#", "Placement"], ["", "Vol."], ["", "(m3)"],
                ["1", "Acid"], ["2", "Pad"], ["", "carried over"]]
        out = bjf._schedule_rows(rows, 1)
        self.assertEqual([r[0] for r in out], ["1", "2"])
        self.assertTrue(all(len(r) == 12 for r in out))

    def test_a_schedule_header_is_recognised(self):
        self.assertTrue(bjf._is_schedule_head(
            [["#", "Placement", "Fluid System"]]))
        self.assertFalse(bjf._is_schedule_head([["Additive", "Volume", "Unit"]]))
        self.assertFalse(bjf._is_schedule_head([]))


class FrameCandidateCap(unittest.TestCase):
    """#362 — "1-30 not seperated". The candidate lists are capped at 16 a side
    because the pairing is quadratic. On a gridded plot every gridline is the
    SAME length as the frame edge, so "longest first" ranks them arbitrarily:
    on 00090 p65 all 21 qualifying horizontals were 492.3pt and the real top
    edge landed at index 18. The frame lost its top, came out 17% short, and 30
    printed zone times were matched against a 1125-minute window on a chart
    whose axis reads 1350 — so no split was possible and the page was left
    whole. Keeping the two OUTERMOST candidates as well fixes it, because a
    frame's edges ARE the extreme lines.
    """

    @staticmethod
    def _cap(cands):
        keep = cands[:16]
        for extreme in (min(cands, key=lambda s: s[1]),
                        max(cands, key=lambda s: s[1])):
            if extreme not in keep:
                keep.append(extreme)
        return keep

    def test_the_outermost_survive_a_full_cap(self):
        # 21 equal-length gridlines: the real edges are first and last by
        # POSITION, and neither is in the first 16 by order
        cands = [(True, 100.0 + i * 37.0, 0.0, 492.3, False) for i in range(21)]
        cands = cands[5:] + cands[:5]          # arbitrary order, as sorting gives
        keep = self._cap(cands)
        ys = [c[1] for c in keep]
        self.assertIn(min(c[1] for c in cands), ys)
        self.assertIn(max(c[1] for c in cands), ys)

    def test_a_short_list_is_untouched(self):
        cands = [(True, 100.0, 0.0, 400.0, True), (True, 700.0, 0.0, 400.0, True)]
        self.assertEqual(len(self._cap(cands)), 2)

    def test_the_cap_stays_small(self):
        cands = [(True, float(i), 0.0, 400.0, False) for i in range(80)]
        self.assertLessEqual(len(self._cap(cands)), 18)


class LibertyCompanyRename(unittest.TestCase):
    """#372-#375 — four ARC files reporting no extractable data. They ARE
    Liberty; the company renamed. Filings before it print "Liberty Oilfield
    Services LLC", detect required the literal "Liberty Energy", and nothing
    else on the page identifies the template. 00313: 0 series -> 84.
    """

    def test_both_names_detect(self):
        for name in ["Liberty Energy", "Liberty Oilfield Services LLC",
                     "LIBERTY OILFIELD SERVICES", "liberty energy"]:
            self.assertTrue(lib1._LIBERTY.search(name), name)

    def test_an_unrelated_liberty_does_not(self):
        for name in ["Liberty Mutual", "Statue of Liberty", "Libertyville"]:
            self.assertIsNone(lib1._LIBERTY.search(name), name)


class BjWellIdForms(unittest.TestCase):
    """#371 — "there are charts stages for these BJ that are only reporting
    tables". A well is named two ways in this corpus: the prairie DLS grid
    ("100/12-15-081-18W6") and the northeast-BC NTS form
    ("200/C-022-C-094-G-01"). detect required DLS, so an NTS-named filing
    failed on every page: 01215 read 35 chart pages as nothing. 0 series -> 58
    across 29 stages, and the UWI it derives matches the filename exactly.
    """

    def test_both_forms_are_well_ids(self):
        self.assertTrue(bj1._WELL_ID.search("100/12-15-081-18W6"))
        self.assertTrue(bj1._WELL_ID.search("200/C-022-C-094-G-01"))

    def test_prose_and_part_numbers_are_not(self):
        for s in ["no well here", "123/45", "Rate (m3/min)", "2025/01/18"]:
            self.assertIsNone(bj1._WELL_ID.search(s), s)

    def test_the_id_sits_inside_a_title_line(self):
        line = "200/C-022-C-094-G-01 - Well D - Stage 14"
        self.assertTrue(bj1._WELL_ID.search(line))

    def test_the_separator_is_a_slash_or_a_hyphen(self):
        # 00633 titles its charts "100-12-27-079-16W6 - Well D - Stage 03",
        # which matched nothing: its 10 chart pages read as an empty file with
        # no failure note, because detect never fired (#319)
        self.assertTrue(bj1._WELL_ID.search("100-12-27-079-16W6"))
        self.assertTrue(bj1._WELL_ID.search("200-C-022-C-094-G-01"))

    def test_a_plain_date_is_not_a_well_id(self):
        self.assertIsNone(bj1._WELL_ID.search("2025-01-18"))


class WhyNothingCameOut(unittest.TestCase):
    """"No extractable charts or tables found" is true of a scanned daily
    report and true of a broken parser, and nobody can tell them apart from
    the outside — which is most of what the "No extractable data" backlog is.
    #376 is the case: 140 pages, every one a picture, no treatment charts in
    the file at all, reported in the same words a real failure would use.
    """

    class _Page:
        def __init__(self, text="", curves=False):
            self._t, self._c = text, curves

        def get_text(self, *_a):
            return self._t

        def get_drawings(self):
            if not self._c:
                return []
            return [{"color": (1, 0, 0), "fill": None,
                     "items": [("l",)] * 600}]

    READABLE = "Treating Pressure (MPa) Slurry Rate stage 4 of 20"
    # what a Type3 font with no ToUnicode hands back: the page LOOKS fine
    GARBLED = "\x00\x01\x02\x01\x03\x04\x05\x06\x07" * 25

    class _Doc:
        def __init__(self, pages): self._p = pages
        def __getitem__(self, i): return self._p[i]

    def _note(self, pages, raster=True):
        return pipeline._why_nothing(self._Doc(pages), len(pages), raster)

    def test_scanned_with_no_curves_says_picture_and_ocr(self):
        n = self._note([self._Page() for _ in range(140)])
        self.assertIn("no text layer", n)
        self.assertIn("OCR", n)

    def test_text_but_no_curves_says_there_are_no_charts(self):
        # a real daily-report page carries hundreds of characters; the stub
        # this used to pass ("Daily Time Log") is shorter than any page in the
        # corpus and would be judged unreadable, which is the right call
        page = self._Page(text="Daily Time Log  Start Time  End Time  Code "
                               "Comments  Frac Stage 13 pumped as designed")
        self.assertIn("no treatment charts here to miss",
                      self._note([page for _ in range(50)]))

    def test_curves_but_no_text_says_ocr_the_labels(self):
        n = self._note([self._Page(curves=True) for _ in range(50)])
        self.assertIn("OCR of the labels", n)

    def test_the_ordinary_case_still_reports_plainly(self):
        pages = [self._Page(text=self.READABLE, curves=True) for _ in range(20)]
        self.assertTrue(self._note(pages).startswith(
            "No extractable charts or tables found in 20 pages"))

    def test_garbled_chart_text_is_not_a_text_layer(self):
        # 00035/00051: Type3 fonts, no ToUnicode, 200 of 344 chars are control
        # codes. Counting "has text" would call these parseable and hide the
        # real remedy.
        pages = [self._Page(text=self.GARBLED, curves=True) for _ in range(30)]
        n = self._note(pages)
        self.assertIn("OCR of the labels", n)

    def test_a_readable_cover_does_not_excuse_unreadable_charts(self):
        # 00217: the vendor name is on 54 cover sheets and not one readable
        # character is on any of its 167 chart pages. The CHART pages decide.
        pages = ([self._Page(text=self.READABLE) for _ in range(10)]
                 + [self._Page(text="", curves=True) for _ in range(30)])
        n = self._note(pages)
        self.assertIn("OCR of the labels", n)
        self.assertIn("draw plotted curves", n)


class BjLegendAxisSide(unittest.TestCase):
    """#319-#329. The 2022 filings append the axis SIDE to each legend label —
    "CMB SLR Rate (m3/min) (left)", "WH Press (MPa) (outer l.)" — while the
    axis is titled without it. The matcher asks whether the legend name sits
    INSIDE the axis name, and the qualifier makes it longer, so no curve found
    an axis and the page raised "no curves matched" with 3,677 items of blue
    ink on it. 01359: 47 treatment pages, 0 series -> 94.
    """

    SIDE = re.compile(r"\s*\((?:left|right|outer|inner)[^)]*\)\s*$", re.I)

    def _strip(self, name):
        return self.SIDE.sub("", re.sub(r"\s+", " ", name)).strip()

    def test_the_side_comes_off(self):
        for raw, want in [("CMB SLR Rate (m3/min) (left)", "CMB SLR Rate (m3/min)"),
                          ("WH Press (MPa) (outer l.)", "WH Press (MPa)"),
                          ("Density at Perfs (kg/m3) (right)",
                           "Density at Perfs (kg/m3)")]:
            self.assertEqual(self._strip(raw), want)

    def test_the_unit_survives(self):
        # the unit is what tells two curves on one axis apart, so it must NOT
        # be stripped along with the side
        self.assertIn("(m3/min)", self._strip("CMB SLR Rate (m3/min) (left)"))

    def test_a_label_with_no_side_is_untouched(self):
        self.assertEqual(self._strip("WH Press (MPa)"), "WH Press (MPa)")

    def test_only_a_trailing_side_is_stripped(self):
        self.assertEqual(self._strip("Rate (left) (MPa)"), "Rate (left) (MPa)")


class FilenameUwiWins(unittest.TestCase):
    """Carmine, report #517: the UWI printed inside a filing can be an older
    designation for the same hole; the file name is kept against the current
    register. So the file name leads and the printed value is the fallback —
    the reverse of what shipped through v1.1.2."""

    def test_filename_uwi_beats_the_printed_one(self):
        series = [{"meta": {"uwi": "100010203040W500", "stage": "1",
                            "date": "2020-01-01", "start_time": "00:00:00"},
                   "samples": np.array([0.0, 1.0]),
                   "data": {"Tr Press": np.array([1.0, 2.0])},
                   "units": {}, "labels": {}, "source": "CalFrac chart"}]
        m = pe.build_well(series, fallback_uwi="103050108116W600")
        uwis = {row[0] for blk in m["blocks"] for row in blk["rows"]}
        self.assertEqual(uwis, {"103050108116W600"})

    def test_printed_uwi_still_used_when_the_name_carries_none(self):
        series = [{"meta": {"uwi": "100010203040W500", "stage": "1",
                            "date": "2020-01-01", "start_time": "00:00:00"},
                   "samples": np.array([0.0, 1.0]),
                   "data": {"Tr Press": np.array([1.0, 2.0])},
                   "units": {}, "labels": {}, "source": "CalFrac chart"}]
        m = pe.build_well(series, fallback_uwi="")
        uwis = {row[0] for blk in m["blocks"] for row in blk["rows"]}
        self.assertEqual(uwis, {"100010203040W500"})

    def test_table_uwi_column_is_overridden_when_it_holds_one_well(self):
        res = [{"type": "table", "title": "Stimulation Summary",
                "columns": ["UWI", "Stage"],
                "rows": [["100010203040W500", "1"], ["100010203040W500", "2"]]}]
        pipeline._normalise_tables(res, "01574-103050108116W600_47516_COMP.pdf")
        self.assertEqual({r[0] for r in res[0]["rows"]}, {"103050108116W600"})

    def test_a_multi_well_table_keeps_its_own_uwis(self):
        """A pad summary lists several holes. Stamping the file's own UWI over
        that column would merge different wells into one."""
        res = [{"type": "table", "title": "Pad Summary",
                "columns": ["UWI", "Stage"],
                "rows": [["100010203040W500", "1"], ["102010203040W500", "1"]]}]
        pipeline._normalise_tables(res, "01574-103050108116W600_47516_COMP.pdf")
        self.assertEqual({r[0] for r in res[0]["rows"]},
                         {"100010203040W500", "102010203040W500"})


class HourlyTimeAxisIsNotMinutes(unittest.TestCase):
    """#368's neighbours. A Halliburton treatment plot long enough for hour
    ticks labels its axis "08-15 18", and the dash was not in the OCR
    whitelist — so the label arrived as "081518", fell through to the
    plain-number branch and was read as 81,518 MINUTES. Every one of those
    pages reported a ~6-minute treatment (351s, 359s, 388s, 402s on four of
    the 187 plots sampled) for a job the event log times in hours, and the
    curves were resampled onto that fictional axis before export.
    """

    def test_month_day_hour_reads_as_day_and_hour(self):
        # 15th at 18:00, in hal1's own units: day-of-month * 86400 + sod
        self.assertEqual(ar._md_hour("08-15 18".replace(" ", "")),
                         15 * 86400 + 18 * 3600)

    def test_the_dash_may_be_lost_in_ocr(self):
        self.assertEqual(ar._md_hour("081518"), 15 * 86400 + 18 * 3600)

    def test_a_six_digit_number_that_is_not_a_date_is_refused(self):
        # month 12, day 34 — not a date, so not a clock either
        self.assertIsNone(ar._md_hour("123456"))
        self.assertIsNone(ar._md_hour("08-1599"))   # hour 99
        self.assertIsNone(ar._md_hour("99-1518"))   # month 99
        self.assertIsNone(ar._md_hour("0815"))      # too short to be one


class TreatmentPlotStartDateIsReadWhole(unittest.TestCase):
    """#368 — "can we now add in smarts to get the times and dates at least
    on ones like this that have it on the image". The date is printed under
    the axis and nowhere else on the page, and it is matched as the whole
    printed phrase: a bare date floating under a chart could be a tick label.
    """

    def test_the_printed_caption_is_matched(self):
        m = hal1._START_DATE.search("Pump Time (Start Date: 2025-08-30)")
        self.assertEqual(m.groups(), ("2025", "08", "30"))

    def test_a_loose_date_is_not_a_start_date(self):
        self.assertIsNone(hal1._START_DATE.search("2025-08-30"))
        self.assertIsNone(hal1._START_DATE.search("Start Date: 2025-08-30"))


class ChartDatetimeRefusesWhatItCannotCorroborate(unittest.TestCase):
    """#368 — the treatment plots exported dated 2000-01-01 00:00:00 because
    a raster chart's time axis is an origin, not a clock. It can be turned
    into one, but only where the picture and the report agree: a plausible
    wrong date in a CSV is worse than a blank one.
    """

    EV = [{"name": "Start Pumping", "time": "2025-08-30 04:14:08"},
          {"name": "Pump Acid", "time": "2025-08-30 04:16:22"},
          {"name": "ISIP", "time": "2025-08-30 05:47:34"},
          {"name": "Stop Pumping", "time": "2025-08-30 05:50:46"}]

    def test_report_368_gets_its_date_and_time(self):
        # 01282 p212: axis labelled "03:30 04:00 ...", left edge 03:16:07,
        # caption "Pump Time (Start Date: 2025-08-30)"
        got = hal1_tables.chart_datetime(11767.1, "sod", 9733,
                                         datetime.date(2025, 8, 30), self.EV)
        self.assertEqual(got, ("2025-08-30", "03:16:07"))

    def test_an_elapsed_axis_yields_no_clock_at_all(self):
        self.assertEqual(
            hal1_tables.chart_datetime(0.0, "elapsed", 9733,
                                       datetime.date(2025, 8, 30), self.EV),
            (None, None))

    def test_a_chart_that_opened_before_midnight_is_dated_the_day_before(self):
        # 00424 p115: axis "09 00:00 ...", left edge 8th at 23:54, caption
        # says the 9th. The axis names the day, so the left edge wins.
        self.assertEqual(
            hal1_tables.chart_datetime(777287.5, "day_sod", 6932,
                                       datetime.date(2023, 11, 9), None),
            ("2023-11-08", "23:54:48"))

    def test_axis_day_disagreeing_with_the_caption_is_refused(self):
        # axis says the 15th, caption says the 1st: one of the two is misread
        self.assertEqual(
            hal1_tables.chart_datetime(1360678.8, "day_sod", 21080,
                                       datetime.date(2024, 8, 1), None),
            (None, None))

    def test_an_event_log_a_month_away_from_the_caption_is_refused(self):
        far = [{"name": "Start Pumping", "time": "2025-07-30 04:14:08"}] * 4
        self.assertEqual(
            hal1_tables.chart_datetime(11767.1, "sod", 9733,
                                       datetime.date(2025, 8, 30), far),
            (None, None))

    def test_with_no_calendar_anywhere_nothing_is_invented(self):
        self.assertEqual(
            hal1_tables.chart_datetime(11767.1, "sod", 9733, None, None),
            (None, None))


class GarbledTextLayerIsNotATextLayer(unittest.TestCase):
    """00035/00051 (Paramount): 45 chart pages of real vector curves set in a
    Type3 font with no ToUnicode. The page LOOKS fine and extracts as control
    characters, so nothing named the zone, the date, the axes or the curves
    and the whole file reported "no extractable data".
    """

    class _Page:
        def __init__(self, text):
            self._t = text

        def get_text(self, *_a):
            return self._t

    def test_control_characters_are_not_text(self):
        self.assertTrue(ocr_labels.garbled(
            self._Page("\x00\x01\x02\x03\x04\x05\x06\x07" * 40)))

    def test_an_empty_page_has_no_text_layer_either(self):
        self.assertTrue(ocr_labels.garbled(self._Page("")))

    def test_a_readable_chart_is_never_sent_to_ocr(self):
        # the gate every entry point in ocr_labels hangs off: a false True
        # here would render and OCR every page of every filing
        self.assertFalse(ocr_labels.garbled(self._Page(
            "Progress c-B055-B/094-G-08 Bottom Hole  Time (min)  "
            "Pressure (MPa)  Treating Pressure  Zone 4  April 3, 2020")))


class OcrTickColumnsMustBeStraight(unittest.TestCase):
    """An OCR'd tick column becomes an axis full scale, which multiplies
    every value in that channel. "900" read as "9000" at the top of a
    concentration axis does not look wrong in a list of numbers — it looks
    like a bigger axis — so a reading that misses the column's own line is
    thrown away rather than trusted.
    """

    def test_a_tenfold_misread_is_dropped(self):
        pts = [(100.0, 9000.0), (200.0, 800.0), (300.0, 700.0),
               (400.0, 600.0), (500.0, 500.0), (600.0, 400.0)]
        kept = ocr_labels.axis_column_ok(pts)
        self.assertIsNotNone(kept)
        self.assertNotIn(9000.0, [v for _p, v in kept])
        self.assertEqual(max(v for _p, v in kept), 800.0)

    def test_a_clean_column_survives_intact(self):
        pts = [(100.0, 900.0), (200.0, 800.0), (300.0, 700.0),
               (400.0, 600.0), (500.0, 500.0)]
        self.assertEqual(len(ocr_labels.axis_column_ok(pts)), 5)

    def test_numbers_that_are_not_an_axis_are_refused(self):
        # a caption's numbers that wandered into the band
        pts = [(100.0, 20.0), (180.0, 50.0), (260.0, 3.0), (340.0, 2020.0)]
        self.assertIsNone(ocr_labels.axis_column_ok(pts))


class OcrTimeAxisIsFittedNotMaximised(unittest.TestCase):
    """On an OCR'd chart the duration cannot be "the largest label seen": one
    tick the OCR missed shortens the stage — 140 minutes for a 160-minute job
    — and squeezes every curve on the page to match, with nothing in the
    output to show it happened. 00035 p114 loses two of its nine time labels.
    """

    def test_a_missing_last_tick_is_extrapolated_to_the_frame(self):
        # ticks 20..140 at 81pt apart, frame edge one tick beyond the last
        pts = [(681.5, 20.0), (600.8, 40.0), (519.8, 60.0), (438.9, 80.0),
               (357.7, 100.0), (276.8, 120.0), (196.0, 140.0)]
        self.assertEqual(frac_core._fit_time_axis(pts, 115.19), 160)

    def test_the_last_tick_printed_on_the_edge_reads_as_itself(self):
        pts = [(681.5, 20.0), (600.8, 40.0), (519.8, 60.0), (357.7, 100.0),
               (276.8, 120.0), (196.0, 140.0), (115.0, 160.0)]
        self.assertEqual(frac_core._fit_time_axis(pts, 115.19), 160)

    def test_labels_that_do_not_make_a_line_give_no_duration(self):
        pts = [(681.5, 20.0), (600.8, 900.0), (519.8, 3.0), (357.7, 2020.0)]
        self.assertIsNone(frac_core._fit_time_axis(pts, 115.19))



class CalfracVariantPick(unittest.TestCase):
    """Carmine, #550: Calfrac prints each zone twice, as a "Surface" sheet and
    a "Bottom Hole" sheet, and BOTH were exported as stages. His rule: use
    Surface when it carries all four channels, Bottom Hole when Surface has
    only one conc curve. Keeping the two under separate keys is still right —
    both carry Treating Pressure with different values (#341) — this only
    settles which of them IS the stage.
    """

    @staticmethod
    def _s(stage, chans):
        return {"type": "series", "source": "CalFrac chart",
                "meta": {"stage": stage}, "data": {c: [1.0] for c in chans}}

    ALL4 = ("Tr Press", "Slurry Rate", "WH Prop Conc", "BH Prop Conc")
    THIN = ("Tr Press", "Slurry Rate", "WH Prop Conc")

    def test_surface_wins_when_it_has_all_four(self):
        res = [self._s("2 Surface", self.ALL4), self._s("2 BH", self.ALL4)]
        notes = []
        pipeline._pick_variant(res, notes)
        self.assertEqual([r["meta"]["stage"] for r in res], ["2"])
        self.assertEqual(set(res[0]["data"]), set(self.ALL4))

    def test_bottom_hole_wins_when_surface_has_one_conc(self):
        """00100 zone 2: the Surface sheet carries only one conc curve, so the
        reading is on the Bottom Hole sheet."""
        res = [self._s("2 Surface", self.THIN), self._s("2 BH", self.ALL4)]
        notes = []
        pipeline._pick_variant(res, notes)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["meta"]["stage"], "2")
        self.assertEqual(set(res[0]["data"]), set(self.ALL4))

    def test_a_zone_printed_once_is_left_alone(self):
        """Nothing to choose between, so nothing is dropped and nothing is
        said. Its label does lose the sheet's name, "3 Surface" -> "3": the
        tag is the sheet's, not the stage's, and Carmine reported it in the
        label as a fault (#580)."""
        res = [self._s("3 Surface", self.THIN)]
        notes = []
        pipeline._pick_variant(res, notes)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["meta"]["stage"], "3")
        self.assertEqual(notes, [])

    def test_other_providers_are_untouched(self):
        res = [{"type": "series", "source": "Liberty chart",
                "meta": {"stage": "2 Surface"}, "data": {"Tr Press": [1.0]}}]
        pipeline._pick_variant(res, [])
        self.assertEqual(res[0]["meta"]["stage"], "2 Surface")

    def test_the_discarded_sheet_is_named_in_the_notes(self):
        res = [self._s("2 Surface", self.THIN), self._s("2 BH", self.ALL4)]
        notes = []
        pipeline._pick_variant(res, notes)
        self.assertTrue(any("kept BH" in n for n in notes), notes)

    def test_each_zone_is_decided_on_its_own_sheets(self):
        res = [self._s("1 Surface", self.ALL4), self._s("1 BH", self.ALL4),
               self._s("2 Surface", self.THIN), self._s("2 BH", self.ALL4)]
        notes = []
        pipeline._pick_variant(res, notes)
        self.assertEqual(sorted(r["meta"]["stage"] for r in res), ["1", "2"])
        # zone 1 kept Surface, zone 2 kept BH
        self.assertEqual(len(res), 2)


class LibertyDatelessTimeAxis(unittest.TestCase):
    """#549: three Liberty files failed "time labels not found" on every chart
    page. The time labels were there — twelve a page, pure black. What was
    missing was the DATE labels a working sheet prints beside them, so every
    time label was skipped for want of a date partner and the axis came out
    empty. These sheets print a bare "Time" axis and no date anywhere.
    """

    @staticmethod
    def _t(text, cy):
        return {"t": text, "cx": 0.0, "cy": float(cy), "color": 0}

    def test_axis_is_fitted_from_clock_labels_alone(self):
        spans = [self._t(x, cy) for x, cy in
                 [("10:00", 100), ("10:30", 200), ("11:00", 300)]]
        ab, date0, _win = lib1._time_axis(spans)
        self.assertIsNotNone(ab)
        a, b = ab
        self.assertAlmostEqual(a + b * 300 - (a + b * 100), 3600.0, places=3)
        self.assertEqual(date0, "")     # not printed, so not invented

    def test_midnight_is_unwrapped(self):
        """00930 p115 runs 22:56 -> 00:10. Evenly spaced here so the fit is
        exact and the assertion is about the rollover, not least squares."""
        spans = [self._t(x, cy) for x, cy in
                 [("23:00", 100), ("23:30", 200), ("00:00", 300), ("00:30", 400)]]
        ab, _d, _w = lib1._time_axis(spans)
        a, b = ab
        span_min = ((a + b * 400) - (a + b * 100)) / 60.0
        self.assertAlmostEqual(span_min, 90.0, delta=0.1)   # not -1350

    def test_direction_is_judged_on_monotonicity_not_rollover_count(self):
        """Read backwards those labels are 00:10, 23:55, 23:26, 22:56 — which
        never steps back by an hour, so a rollover COUNT scores it zero
        against the correct order's one and picks it. That fitted a negative
        slope and made p115 a 926-minute stage against 18-95 for the well."""
        spans = [self._t(x, cy) for x, cy in
                 [("22:56", 100), ("23:26", 200), ("23:55", 300), ("00:10", 400)]]
        ab, _d, _w = lib1._time_axis(spans)
        self.assertGreater(ab[1], 0, "time must increase with cy here")

    def test_dates_still_win_when_the_sheet_prints_them(self):
        """The fallback must not touch the 631 Liberty files that do."""
        spans = [self._t(x, cy) for x, cy in
                 [("10:00", 100), ("10:30", 200), ("11:00", 300)]]
        spans += [{"t": "2022/04/04", "cx": 0.0, "cy": cy, "color": 0}
                  for cy in (100, 200, 300)]
        ab, date0, _w = lib1._time_axis(spans)
        self.assertEqual(date0, "2022-04-04")
        self.assertIsNotNone(ab)

    def test_too_few_labels_still_refuses(self):
        spans = [self._t("10:00", 100), self._t("10:30", 200)]
        self.assertEqual(lib1._time_axis(spans), (None, "", None))


class ChemicalOnlyChartDropped(unittest.TestCase):
    """Carmine, #553: "it is double plotting the stages with the 2nd one being
    the chemical, we should only display OUR TERMS". Liberty and BJ print a
    treatment plot and then a chemical plot on the next page, both captioned
    with the same stage — 01792 has 106 charts for 53 stages, 00627 has 42 for
    21, and every key is doubled. A chart carrying none of the four channels
    is not a second stage.
    """

    @staticmethod
    def _s(stage, chans, source="BJ chart", page=1):
        return {"type": "series", "source": source, "page": page,
                "meta": {"stage": stage}, "data": {c: [1.0] for c in chans}}

    TREAT = ("WH 2 Press", "CMB SLR Rate", "WH Density", "Density at Perfs")
    CHEM = ("Comb FR Ratio",)

    def test_the_chemical_sheet_is_dropped(self):
        res = [self._s("1", self.TREAT, page=187), self._s("1", self.CHEM, page=188)]
        notes = []
        pipeline._drop_chemical_only(res, notes)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["page"], 187)
        self.assertTrue(notes)

    def test_liberty_named_chemicals_too(self):
        res = [self._s("1", ("Treating Pressure", "Slurry Rate"), "Liberty chart", 105),
               self._s("1", ("B487 CONC", "B701 CONC"), "Liberty chart", 106)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual([r["page"] for r in res], [105])

    def test_a_chemicals_only_well_is_left_whole(self):
        """If NO chart under the key carries a treatment channel there is
        nothing to prefer, so everything is kept — otherwise a chemicals-only
        well would lose every chart it has."""
        res = [self._s("1", ("B487 CONC",), page=1), self._s("1", ("B701 CONC",), page=2)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual(len(res), 2)

    def test_numpy_values_do_not_break_the_comparison(self):
        """The unit tests used plain lists and passed; the real corpus holds
        numpy arrays, and two charts under one stage can carry identical meta,
        so `in`/remove() reached `samples` and raised "truth value of an array
        is ambiguous". Caught on 01792, not here — hence this test."""
        def s(stage, chans, page):
            return {"type": "series", "source": "BJ chart", "page": page,
                    "meta": {"stage": stage},          # identical on purpose
                    "samples": np.arange(10.0),
                    "data": {c: np.zeros(10) for c in chans}}
        res = [s("1", self.TREAT, 187), s("1", self.CHEM, 188)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual([r["page"] for r in res], [187])

    def test_a_lone_chart_is_never_touched(self):
        res = [self._s("1", self.CHEM, page=1)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual(len(res), 1)

    def test_different_stages_do_not_interact(self):
        res = [self._s("1", self.TREAT, page=1), self._s("2", self.CHEM, page=2)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual(len(res), 2)

    def test_two_treatment_charts_both_survive(self):
        """Calfrac's Surface/BH pair both carry the four channels; choosing
        between those is _pick_variant's job, not this one's."""
        res = [self._s("1", self.TREAT, page=1), self._s("1", self.TREAT, page=2)]
        pipeline._drop_chemical_only(res, [])
        self.assertEqual(len(res), 2)


class IFSAxisDate(unittest.TestCase):
    """The date printed under an IFS time axis (#575).

    HAL-2 vector charts came through with no date at all on the AER Montney
    set: the axis label is ISO there and only "3/3/2019" was read. Measured on
    00328 p102/p103/p107, the label sits one row under the clock labels and
    appears TWICE — left end and right end of the plotted window.
    """
    @staticmethod
    def _s(t, cx, cy):
        return {"t": t, "cx": cx, "cy": cy, "x0": cx, "x1": cx, "color": 0}

    def _row(self):
        # the winning clock-label row, as _time_axis hands it over
        return [self._s("07:30", 141.0, 477.0), self._s("07:40", 212.7, 477.0),
                self._s("07:50", 284.5, 477.0)]

    def test_iso_under_the_axis(self):
        """00328 p102: ISO at both ends, and the LEFT one is where it starts."""
        row = self._row()
        spans = row + [self._s("2021-10-27", 136.0, 489.0),
                       self._s("2021-10-27", 566.3, 489.0)]
        self.assertEqual(hifs._axis_date(spans, row), "2021-10-27")

    def test_left_end_wins_over_right(self):
        """A chart running past midnight prints two different days."""
        row = self._row()
        spans = row + [self._s("2021-11-14", 566.3, 489.0),   # right end first
                       self._s("2021-11-13", 136.0, 489.0)]
        self.assertEqual(hifs._axis_date(spans, row), "2021-11-13")

    def test_slash_form_still_read(self):
        """The BC filings this was written for are unchanged."""
        row = self._row()
        spans = row + [self._s("3/3/2019", 136.0, 489.0)]
        self.assertEqual(hifs._axis_date(spans, row), "2019-03-03")

    def test_slash_form_off_the_axis_still_found(self):
        """Fallback: a label that does not sit under the axis is read as before,
        so no filing that worked can stop working."""
        row = self._row()
        spans = row + [self._s("3/3/2019", 40.0, 120.0)]      # up in a header
        self.assertEqual(hifs._axis_date(spans, row), "2019-03-03")

    def test_iso_off_the_axis_is_ignored(self):
        """294 ISO dates sit in 00328's tables. Only the axis row may date a
        chart — a page-wide ISO scan would let a table cell win."""
        row = self._row()
        spans = row + [self._s("2021-11-10", 40.0, 120.0)]
        self.assertEqual(hifs._axis_date(spans, row), "")

    def test_row_above_the_axis_is_ignored(self):
        """Only BENEATH the clock. The plot area is above it."""
        row = self._row()
        spans = row + [self._s("2021-10-27", 136.0, 460.0)]
        self.assertEqual(hifs._axis_date(spans, row), "")

    def test_day_first_slashes_are_not_guessed_at(self):
        """00328 prints "14/11/2021" on p91. Widening the slash rule to accept
        day-first would mean guessing which half is the month, and a wrong
        guess moves a stage to another month silently. Month 14 is not a
        month, so this must not become a date."""
        row = self._row()
        spans = row + [self._s("14/11/2021", 136.0, 489.0)]
        got = hifs._axis_date(spans, row)
        self.assertNotEqual(got[:7] if got else "", "2021-14")

    def test_nothing_printed(self):
        row = self._row()
        self.assertEqual(hifs._axis_date(row, row), "")


class IFSStartStamp(unittest.TestCase):
    """The axis date labels the FIRST TICK, not the first sample (#575).

    00328 p227 draws ticks 00:00, 00:10, 00:20 all labelled 2021-11-10 while
    the chart's own data begins at 23:54:55 — six minutes earlier, on the 9th.
    Taken verbatim that stage is filed a day late, and ONE stage out of order
    makes the whole well's clock non-monotonic, which is what sends FracView
    to its synthetic axis and takes every void off the Real Time view.
    """
    def test_starts_before_the_first_tick(self):
        """p227, measured: t_min_all is -305s against a 00:00 first tick."""
        self.assertEqual(hifs._start_stamp("2021-11-10", -305.0),
                         ("2021-11-09", "23:54:55"))

    def test_ordinary_chart_is_untouched(self):
        self.assertEqual(hifs._start_stamp("2021-10-27", 3600.0),
                         ("2021-10-27", "01:00:00"))

    def test_late_evening_start_stays_on_its_own_day(self):
        """23:54:55 measured FORWARD from a midnight origin is the same day —
        only the sign of the offset moves the date."""
        self.assertEqual(hifs._start_stamp("2021-11-10", 86095.0),
                         ("2021-11-10", "23:54:55"))

    def test_starts_after_a_midnight_the_axis_crossed(self):
        self.assertEqual(hifs._start_stamp("2021-11-10", 90000.0),
                         ("2021-11-11", "01:00:00"))

    def test_month_and_year_roll_over(self):
        self.assertEqual(hifs._start_stamp("2022-01-01", -1.0),
                         ("2021-12-31", "23:59:59"))

    def test_exactly_midnight(self):
        self.assertEqual(hifs._start_stamp("2021-11-10", 0.0),
                         ("2021-11-10", "00:00:00"))


class SLBServiceReport(unittest.TestCase):
    """Dating a PRC chart off the Stimulation Service Report (#574).

    The PRC chart page carries a clock and no calendar. _zone_sheet_start
    answers the day from a "Zone N Summary" sheet, and the AER Montney
    filings print none: 00011 has 54 service reports and zero zone summaries,
    so all 52 of its intervals came through undated.
    """
    class _Page:
        """Just enough of a fitz page for _rows_by_y."""
        def __init__(self, spans):
            self._spans = spans

        def get_text(self, kind=None):
            return {"blocks": [{"lines": [{"spans": [
                {"text": t, "bbox": (x, y, x + 40, y + 8)}
                for t, x, y in self._spans]}]}]}

    def test_value_is_the_cell_right_of_the_label(self):
        """00011 p205, measured: label at x=382.5 y=112.9, value at x=444.5.

        The text stream orders these by drawing order, so the value arrives
        nowhere near its label in it — position is the only way to pair them.
        """
        page = self._Page([("Job Start Date", 382.5, 112.9),
                           ("7/9/2018", 444.5, 112.5),
                           ("Job End Date", 385.9, 126.9),
                           ("7/10/2018", 444.5, 126.6)])
        self.assertEqual(slb._service_report_start(page), datetime.date(2018, 7, 9))

    def test_end_date_is_not_taken_for_the_start(self):
        """Interval 1 ran across midnight: start 7/9, end 7/10. Reading the
        wrong row dates the whole interval a day late."""
        page = self._Page([("Job End Date", 385.9, 126.9),
                           ("7/10/2018", 444.5, 126.6),
                           ("Job Start Date", 382.5, 112.9),
                           ("7/9/2018", 444.5, 112.5)])
        self.assertEqual(slb._service_report_start(page), datetime.date(2018, 7, 9))

    def test_a_date_left_of_the_label_is_not_its_value(self):
        page = self._Page([("7/9/2018", 100.0, 112.5),
                           ("Job Start Date", 382.5, 112.9)])
        self.assertIsNone(slb._service_report_start(page))

    def test_no_label(self):
        page = self._Page([("Customer: Seven Generations", 8.4, 20.4)])
        self.assertIsNone(slb._service_report_start(page))

    def test_interval_read_from_the_header(self):
        for text, want in (("License: 0483281 // Interval 1", "1"),
                           ("License: 0483281 // Interval 52", "52"),
                           ("License: 0483281 //Interval 7", "7")):
            m = slb._SSR_INTERVAL.search(text)
            self.assertIsNotNone(m, text)
            self.assertEqual(m.group(1), want)

    def test_letter_suffixed_interval_keys_on_the_number(self):
        """00011 p575 heads a re-treatment "// Interval 42 B". The chart is
        keyed by the number alone, so both reports land on 42."""
        m = slb._SSR_INTERVAL.search("License: 0483281 // Interval 42 B")
        self.assertEqual(m.group(1), "42")

    def test_agreeing_duplicates_are_kept(self):
        """00011 prints two reports each for intervals 5 and 42, and every
        measured pair agrees."""
        self.assertEqual(slb._resolve_service_dates({5: {"2018-07-11"}}),
                         {5: "2018-07-11"})

    def test_disagreeing_duplicates_are_dropped(self):
        """A re-treatment on another day must not date the first one. An
        undated chart is a visible gap; a chart dated off the wrong treatment
        is a wrong answer wearing a date."""
        got = slb._resolve_service_dates({42: {"2018-08-01", "2018-08-03"},
                                          5: {"2018-07-11"}})
        self.assertEqual(got, {5: "2018-07-11"})


class SsrLabelKey(unittest.TestCase):
    """A treatment is named by its number AND whatever follows it (#766).

    00021 charts "50" and "50 High Rate Flush" as two stages and prints a
    service report for each, a day apart. It also re-treats five intervals and
    heads those reports "// Interval 20b", "23B", "25b", "34B Hi Rate Flush"
    and "38B".

    Keyed by the number alone all nine charts came through with NO DATE: the
    50s and 51s because their two reports disagreed and the interval was
    dropped, and the five letters because the old pattern wanted a word
    boundary after the digits — "20b" has none, 0 and b are both word
    characters, so those pages matched nothing and were skipped entirely.
    """

    def test_a_bare_number_keys_on_itself(self):
        self.assertEqual(slb.ssr_label_key("50"), "50")
        self.assertEqual(slb.ssr_label_key("// Interval 50"), "50")

    def test_the_two_sides_of_one_treatment_meet(self):
        """the report's heading and the chart's printed label."""
        self.assertEqual(slb.ssr_label_key("50 High Rate Flush"),
                         slb.ssr_label_key("// Interval 50 High Rate Flush"))
        self.assertEqual(slb.ssr_label_key("20 b"),
                         slb.ssr_label_key("// Interval 20b"))
        self.assertEqual(slb.ssr_label_key("34 B Hi Rate Flush"),
                         slb.ssr_label_key("// Interval 34B Hi Rate Flush"))

    def test_a_suffix_is_not_the_same_treatment(self):
        self.assertNotEqual(slb.ssr_label_key("50"),
                            slb.ssr_label_key("50 High Rate Flush"))
        self.assertNotEqual(slb.ssr_label_key("20"), slb.ssr_label_key("20b"))

    def test_nothing_to_key_on(self):
        for raw in ("", None, "Interval", "zone"):
            self.assertIsNone(slb.ssr_label_key(raw))


class ZoneCaptionHash(unittest.TestCase):
    """"Zone #1" is a zone caption too (#579).

    MView heads its 2021 Strathcona charts "102/06-21 - Zone #1". The pattern
    required whitespace between the word and the number, so none of them
    matched: 00525 came through with the stage unknown on all 100 of its
    charts and every one merged under a single "?" key.

    A separator is still required. "Zone1" must not match, which is what the
    original \\s+ was protecting against.
    """
    PAT = re.compile(r"(?:Zone|Stage)(?:\s*#\s*|\s+)(\d+)")

    def _stage(self, text):
        m = self.PAT.search(text)
        return m.group(1) if m else None

    def test_the_hash_form(self):
        self.assertEqual(self._stage("102/06-21 - Zone #1"), "1")
        self.assertEqual(self._stage("Zone #12"), "12")
        self.assertEqual(self._stage("Zone # 9"), "9")

    def test_the_plain_form_still_reads(self):
        self.assertEqual(self._stage("Zone 8"), "8")
        self.assertEqual(self._stage("Stage 05"), "05")
        self.assertEqual(self._stage("Stage  7"), "7")

    def test_a_separator_is_required(self):
        """"Zone1" is not a caption, and neither is Zone inside a longer
        token."""
        self.assertIsNone(self._stage("Zone1"))

    def test_a_range_caption_is_left_to_its_own_reader(self):
        """"Zones 5 - 24" is a multi-zone Progress page — ZONES_CAPTION owns
        it, and matching "Zone" here would claim the page as a single stage."""
        self.assertIsNone(self._stage("Zones 5 - 24"))


class VectorNoText(unittest.TestCase):
    """Identifying a filing whose CHARTS draw their labels instead of writing
    them (#548, #569, #582).

    The question has to be asked of the pages that draw curves, not of the
    document, and that is the whole trick. 00121 carries 288,439 characters
    over 577 pages with 129 of them holding text — by any document-wide count
    it is a text PDF. But none of that text is on a chart. Measured on the
    chart pages alone the separation is absolute:

        00121  21 chart pages,  0 with text,  median   0 chars
        00011  10 chart pages, 10 with text,  median 323
        00494  29 chart pages, 29 with text,  median 376

    So 100 is not a tuned threshold, it is the middle of a chasm.
    """
    class _Doc:
        """Enough of a fitz document for vector_no_text."""
        def __init__(self, pages): self._p = pages
        def __len__(self): return len(self._p)
        def __getitem__(self, i): return self._p[i]

    class _Page:
        def __init__(self, chars, curvey):
            self._t = "x" * chars
            self._c = curvey
        def get_text(self, _kind="text"): return self._t
        def get_drawings(self):
            if not self._c: return []
            return [{"color": (1.0, 0.0, 0.0), "items": [0] * 600}]

    def _doc(self, spec):
        return self._Doc([self._Page(c, k) for c, k in spec])

    def test_charts_with_no_text_at_all(self):
        """00121: text everywhere EXCEPT the charts."""
        d = self._doc([(2000, False)] * 10 + [(0, True)] * 20)
        got = pipeline.vector_no_text(d)
        self.assertTrue(got["verdict"])
        self.assertEqual(got["with_text"], 0)

    def test_a_normal_filing_is_not_claimed(self):
        d = self._doc([(2000, False)] * 10 + [(376, True)] * 20)
        self.assertFalse(pipeline.vector_no_text(d)["verdict"])

    def test_a_text_heavy_document_does_not_hide_it(self):
        """The document-wide count is the trap: masses of text on cover pages
        says nothing about whether a chart can be read."""
        d = self._doc([(20000, False)] * 50 + [(0, True)] * 5)
        self.assertTrue(pipeline.vector_no_text(d)["verdict"])

    def test_no_chart_pages_claims_nothing(self):
        """A raster filing draws no vector curves, so this has no opinion —
        it must not call every scanned report vector-no-text."""
        d = self._doc([(1000, False)] * 20)
        got = pipeline.vector_no_text(d)
        self.assertFalse(got["verdict"])
        self.assertEqual(got["chart_pages"], 0)

    def test_empty_document(self):
        self.assertFalse(pipeline.vector_no_text(self._doc([]))["verdict"])

    def test_a_stray_labelled_chart_does_not_rescue_the_file(self):
        """One chart page in twenty carrying a caption is still a file whose
        charts cannot be read — the median decides, not the maximum."""
        d = self._doc([(0, True)] * 19 + [(800, True)])
        self.assertTrue(pipeline.vector_no_text(d)["verdict"])


class TricanDroppedDecimal(unittest.TestCase):
    """The decimal point OCR loses off an elapsed-time label (#581).

    00016 p48 cost a whole stage. This vintage prints one decimal place on
    every tick, and tesseract dropped it on five of the eight: 4140, 4240,
    4340, 4440, 4540 against an intact 394.0, 404.0 and 467.2. Five agreeing
    misreads outvoted three correct labels, RANSAC fitted a slope ten times
    too steep, the frame anchor could not help because it takes its ends from
    the inliers — and the stage came out 732 minutes against its neighbours'
    64 to 84, tripped the duration guard and left the export.
    """
    def test_the_real_p48_row(self):
        pts = [(394.0, 107), (404.0, 215), (4140, 323), (4240, 431),
               (4340, 539), (4440, 647), (4540, 755), (467.2, 898)]
        dotted = [True, True, False, False, False, False, False, True]
        got = tc._fix_dropped_points(pts, dotted)
        self.assertEqual([v for v, _x in got],
                         [394.0, 404.0, 414.0, 424.0, 434.0, 444.0, 454.0, 467.2])

    def test_an_all_decimal_row_is_untouched(self):
        pts = [(320.0, 107), (330.0, 205), (340.0, 303)]
        got = tc._fix_dropped_points(pts, [True, True, True])
        self.assertEqual(got, pts)

    def test_an_integer_axis_is_untouched(self):
        """Nothing carries a point, so nothing lost one."""
        pts = [(10, 107), (20, 205), (30, 303)]
        got = tc._fix_dropped_points(pts, [False, False, False])
        self.assertEqual(got, pts)

    def test_a_dotless_value_that_is_not_a_multiple_of_ten_is_left(self):
        """A lost point always leaves a multiple of ten behind. 417 cannot
        have come from one, so it is some other misread and not ours to
        'fix'."""
        pts = [(394.0, 107), (417, 323), (467.2, 898)]
        got = tc._fix_dropped_points(pts, [True, False, True])
        self.assertEqual([v for v, _x in got], [394.0, 417, 467.2])

    def test_mismatched_bookkeeping_changes_nothing(self):
        pts = [(394.0, 107), (4140, 323)]
        self.assertEqual(tc._fix_dropped_points(pts, [True]), pts)


class TricanDerivedConcAxis(unittest.TestCase):
    """The borrowed concentration axis, and the check it has to pass (#564).

    Layout B's concentration axis prints ONE label and it is "0" — rendering
    00583 p33's right margin shows ten ticks on Wellhead Rate and a lone zero
    on Concentration (kg/m3). A fit needs three, so both conc channels were
    dropped on every page of the file.

    The axis is not missing, it is shared: layout A's own SERIES table reads
    its conc traces against the "rate" axis at 100x, which is why layout B
    bothers to print only the zero. Derived that way and checked against the
    "Conc Average .. Maximum .." the page prints for itself, three pages land
    within 0.6% — 480.4 against 483.1, 539.1 against 537.0, 553.8 against
    552.2.
    """
    @staticmethod
    def _chan(key, peak):
        return {"key": key, "label": key, "values": np.array([0.0, peak, 0.0])}

    def _run(self, printed, peaks):
        chans = [{"key": "mainline", "label": "Mainline Pressure",
                  "values": np.array([1.0, 2.0])}]
        chans += [self._chan(k, p) for k, p in peaks]
        meta = {"printed": {} if printed is None else {"conc_max": printed}}
        info = {"notes": []}
        out = tc._check_derived_conc(chans, meta, info)
        return [c["key"] for c in out], info["notes"]

    def test_agreeing_with_the_printed_maximum_is_kept(self):
        """p33: traced 480.4 against a printed 483.1."""
        keys, notes = self._run(483.1, [("wh_conc", 470.0), ("dh_conc", 480.4)])
        self.assertIn("dh_conc", keys)
        self.assertIn("wh_conc", keys)
        self.assertTrue(any("read from the rate axis" in n for n in notes))

    def test_disagreeing_is_dropped_not_shipped(self):
        """A concentration on a borrowed scale that contradicts the sheet is a
        plausible wrong number, and those are the ones that get believed."""
        keys, notes = self._run(483.1, [("wh_conc", 120.0), ("dh_conc", 118.0)])
        self.assertNotIn("dh_conc", keys)
        self.assertNotIn("wh_conc", keys)
        self.assertIn("mainline", keys)
        self.assertTrue(any("did not agree" in n for n in notes))

    def test_no_printed_maximum_means_nothing_to_check_against(self):
        keys, notes = self._run(None, [("dh_conc", 480.4)])
        self.assertNotIn("dh_conc", keys)
        self.assertTrue(any("prints no Conc Maximum" in n for n in notes))

    def test_a_page_with_no_conc_channels_is_untouched(self):
        keys, notes = self._run(483.1, [])
        self.assertEqual(keys, ["mainline"])
        self.assertEqual(notes, [])

    def test_either_curve_may_carry_the_printed_peak(self):
        """The two share one axis, so one of them matching settles the scale —
        the printed Maximum does not say which curve it belongs to."""
        keys, _ = self._run(483.1, [("wh_conc", 480.4), ("dh_conc", 120.0)])
        self.assertIn("dh_conc", keys)


class TricanRuleRow(unittest.TestCase):
    """Telling a dotted rule from a curve that lies on the same row.

    Trican layout B tints each axis's gridlines to match that axis's CURVE, so
    colour cannot separate them. Every row in the detected list used to be
    blanked full-width whether it held a rule or not: on 00583 p33 rows 132
    and 136 are adjacent, only 132 is a rule, and blanking 136 took the rate
    curve out for its whole width — WH Slurry Rate fell from 96.6% of columns
    carrying ink to 59.9%, leaving 41.6% of the exported series NaN.

    Along the row the two are nothing alike. Measured on that page: a rule is
    ~360 runs of ONE pixel; the curve at row 136 is 8 runs of median 22.
    """
    @staticmethod
    def _mask(row_pixels, r=5, h=12, x0=0, x1=None):
        w = len(row_pixels) + 10
        m = np.zeros((h, w), bool)
        m[r, 5:5 + len(row_pixels)] = row_pixels
        return m

    def test_dotted_rule_fires(self):
        """1-on-1-off across the plot — 00583's rules exactly."""
        row = np.zeros(720, bool)
        row[::2] = True
        m = self._mask(row)
        self.assertTrue(tc._is_rule_row(m, 5, 0, m.shape[1]))

    def test_the_curve_row_is_spared(self):
        """p33 row 136: 8 runs, median 22, longest 46."""
        row = np.zeros(720, bool)
        for start in (10, 90, 170, 250, 330, 410, 490, 570):
            row[start:start + 22] = True
        m = self._mask(row)
        self.assertFalse(tc._is_rule_row(m, 5, 0, m.shape[1]))

    def test_a_flat_curve_lying_along_a_rule_row_is_spared(self):
        """The dangerous case: one long unbroken run is a curve, not a rule,
        however much of the row it covers."""
        row = np.zeros(720, bool)
        row[100:500] = True
        m = self._mask(row)
        self.assertFalse(tc._is_rule_row(m, 5, 0, m.shape[1]))

    def test_too_little_ink_is_not_a_rule(self):
        """A handful of specks must not license blanking the row."""
        row = np.zeros(720, bool)
        row[::40] = True                      # 18 dashes, under the floor
        m = self._mask(row)
        self.assertFalse(tc._is_rule_row(m, 5, 0, m.shape[1]))

    def test_empty_row(self):
        m = self._mask(np.zeros(720, bool))
        self.assertFalse(tc._is_rule_row(m, 5, 0, m.shape[1]))

    def test_three_pixel_dashes_still_read_as_a_rule(self):
        """Not every vintage dots at one pixel; 00583 shows runs up to 3."""
        row = np.zeros(720, bool)
        for i in range(0, 720, 6):
            row[i:i + 3] = True
        m = self._mask(row)
        self.assertTrue(tc._is_rule_row(m, 5, 0, m.shape[1]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
