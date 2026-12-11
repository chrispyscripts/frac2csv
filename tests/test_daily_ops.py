"""The operator's daily report as a date and clock source.

The rows here are copied from the corpus, including their quirks — the two
column layouts, and the comment that ends "Frac Stage #" with no number.

Run: python3 -m unittest discover tests -q
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import daily_ops                                         # noqa: E402

# 00121's layout: start, end, hours+code, activity, comment
PAGE_A = """Regulatory_Daily Completion and Workover
Report #  9.0,  Report Date:   1/30/2019
Time Log
16:00
16:30
0.50 ACID
Acid Wash/Squeeze
Acid Stage #10. Equalized to wellbore pressure and ready to Frac Stage #
16:30
17:15
0.75 inactive
inactive
Waited on adjacent well operations, ready to Frac Stage #10.
17:15
18:30
1.25 FRAC
Frac. Job
Started pumping on Stage #10.
"""

# 00020's layout: an extra cumulative-hours column
PAGE_B = """Daily Completion Operations
Report Date:   6/18/2019
08:00
11:30
3.50
11.50 FRAC
PP
Displaced acid to toe with pump down unit. Frac Stage # 1 (Perforated toe)
11:30
13:00
1.50
13.00 RU/RD
PP
Rigged down.
"""


class Rows(unittest.TestCase):
    def test_a_row_is_bounded_by_the_next_row(self):
        # The trap: a comment ending "Frac Stage #" is followed by the NEXT
        # row's clock, and a regex allowed to run past the boundary reads
        # "16:30" as stage 16.
        r = daily_ops.rows(PAGE_A)
        self.assertEqual([x[0] for x in r], ["16:00", "16:30", "17:15"])
        self.assertNotIn("17:15", r[0][1].split("\n", 1)[1])

    def test_both_column_layouts_are_read(self):
        self.assertEqual([x[0] for x in daily_ops.rows(PAGE_B)],
                         ["08:00", "11:30"])


class StageTimes(unittest.TestCase):
    def test_only_frac_rows_count(self):
        # the ACID row also names stage 10; pumping began at 17:15, not 16:00
        self.assertEqual(daily_ops.stage_times(PAGE_A), {10: "17:15"})

    def test_the_dangling_hash_is_not_read_as_a_stage(self):
        self.assertNotIn(16, daily_ops.stage_times(PAGE_A))

    def test_extra_column_layout(self):
        self.assertEqual(daily_ops.stage_times(PAGE_B), {1: "08:00"})


class ReportDate(unittest.TestCase):
    def test_reads_both_headers(self):
        self.assertEqual(daily_ops.report_date(PAGE_A), "2019-01-30")
        self.assertEqual(daily_ops.report_date(PAGE_B), "2019-06-18")

    def test_rejects_nonsense(self):
        self.assertIsNone(daily_ops.report_date("Report Date:   13/45/1200"))


class Index(unittest.TestCase):
    class _Doc:
        def __init__(self, pages):
            self._p = pages
            self.page_count = len(pages)

        def __getitem__(self, i):
            class _P:
                def __init__(self, t):
                    self._t = t

                def get_text(self):
                    return self._t
            return _P(self._p[i])

    def test_indexes_across_pages(self):
        got = daily_ops.index(self._Doc([PAGE_A, PAGE_B]))
        self.assertEqual(got[10], {"date": "2019-01-30", "start": "17:15:00"})
        self.assertEqual(got[1], {"date": "2019-06-18", "start": "08:00:00"})

    def test_a_stage_claimed_by_two_days_is_dropped(self):
        # An undated chart is a visible gap; a chart stamped off the wrong day
        # is a wrong answer wearing a date.
        other = PAGE_B.replace("6/18/2019", "6/19/2019")
        got = daily_ops.index(self._Doc([PAGE_B, other]))
        self.assertNotIn(1, got)

    def test_ignores_pages_that_are_not_daily_reports(self):
        self.assertEqual(daily_ops.index(self._Doc(["Zone 3 Summary\n08:00\n09:00\nFRAC Stage # 2"])), {})


PAGE_C = """Daily Completion & WS (board report)
Report Date:   1/13/2021
Time Log
00:00
16:30
16.50 INACTIV
INACTIVE
Concurrent Op's
16:30
17:30
1.00 FRAC
Frac. Job
SICP = 0 kPa. Opened master valve and pressured up casing.
Frac stages # 1,   Pump Down stage # 2
"""


class RecognisedByShapeNotTitle(unittest.TestCase):
    """Every new file produced another spelling of the heading.

    00121 "Regulatory_Daily Completion and Workover", 00020 "Daily Completion
    Operations", 00588 "Daily Completion & WS (board report)", 00445 "DC &
    Workover - WellOps Regulatory Report". A page that prints a report date
    and a run of time-log rows IS one, whatever it calls itself.
    """

    def test_an_unknown_heading_is_still_a_daily_report(self):
        text = PAGE_C.replace("Daily Completion & WS (board report)",
                              "Some Heading Nobody Has Seen")
        self.assertTrue(daily_ops.is_daily_report(text))

    def test_a_page_with_no_report_date_is_not(self):
        self.assertFalse(daily_ops.is_daily_report(
            "Zone 3 Summary\n08:00\n09:00\n1.00 FRAC\nStage # 2"))

    def test_00588_shape_yields_NO_stage_and_that_is_correct(self):
        # The frac row does not name its stage. The only mention on the page
        # is a period summary — "Frac stages # 1, Pump Down stage # 2" — which
        # names TWO stages for two different operations and is attached to no
        # row. Reading a stage from it would put the pump-down's number on the
        # frac's clock, so this page must yield nothing.
        self.assertTrue(daily_ops.is_daily_report(PAGE_C))
        self.assertEqual(daily_ops.stage_times(PAGE_C), {})

if __name__ == "__main__":
    unittest.main()


class AmpersandTitles(unittest.TestCase):
    """"&" and "and" are the same title.

    Operators print it both ways and OCR picks whichever it likes. ARC's
    "Daily Completion and WS (board report)" missed the "Daily Completion &
    WS" marker by one word, and missed the shape test too because the time-log
    rows on that scanned page OCR as "| endtime | burt) | Code _]". lib1 read
    the page as a Liberty chart and reported a broken one.
    """

    def test_and_matches_an_ampersand_marker(self):
        self.assertTrue(daily_ops.is_daily_report(
            "ARC RESOURCES LTD. Daily Completion and WS (board report)\n"
            "Report # 15.0, Report Date: 5/8/2022"))

    def test_the_ampersand_form_still_matches(self):
        self.assertTrue(daily_ops.is_daily_report(
            "Daily Completion & WS\nReport Date: 5/8/2022"))

    def test_dc_and_workover_either_way(self):
        self.assertTrue(daily_ops.is_daily_report("DC & Workover\nsomething"))
        self.assertTrue(daily_ops.is_daily_report("DC and Workover\nsomething"))

    def test_a_treatment_chart_is_still_not_a_daily_report(self):
        # what a Liberty chart page's text looks like — no report date, no log
        self.assertFalse(daily_ops.is_daily_report(
            "Liberty Oilfield Services  Stage 13\n"
            "Treating Pressure (MPa)  Slurry Rate (m3/min)\n"
            "2022/04/29 02:32  02:52  03:12"))


# 00664's layout: Strathcona's "Daily Initial Completion Report". Every frac
# row opens its comment with the window IT pumped in and its own stage, then
# goes on to name the NEXT stage it prepared for — so 47 of the file's 53 frac
# rows name two stages and the ambiguity guard refused all of them. It yielded
# 5 stages out of 49.
PAGE_OWN = """Daily Initial Completion Report
Report #  12.0,  Report Date:   8/28/2024
Job Time Log
10:30
12:30
2.00 FRAC
Frac. Job
10:19 - 12:38 - Frac, stage #1 - 6624.0 - 6664.8 mKB. Formation break at 70.9MPa.
Rigged down and moved to stage #2.
19:00
19:45
0.75 FRAC
Frac. Job
16:06 - 19:17 - Frac, stage #2 - 6580.0 - 6613.0 mKB. Formation break at 71.5MPa.
Ready to frac stage #3.
"""

# 00588's row, which is why the guard exists at all: two stages for two
# different OPERATIONS, and no time range claiming either.
PAGE_TWO_OPS = """Daily Completion and Workover
Report #  4.0,  Report Date:   1/30/2019
Time Log
08:00
09:00
1.00 FRAC
Frac
Frac stages # 1,   Pump Down stage # 2
09:00
10:00
1.00 inactive
inactive
Waited on adjacent operations
"""


class OwnStageWindow(unittest.TestCase):
    """A row that says outright which stage is its own."""

    def test_the_stage_in_its_own_pumping_window_is_read(self):
        got = daily_ops.stage_times(PAGE_OWN)
        self.assertEqual(got, {1: "10:30", 2: "19:00"})

    def test_two_operations_in_one_row_still_say_nothing(self):
        # no time range claims either stage, so the guard still refuses
        self.assertEqual(daily_ops.stage_times(PAGE_TWO_OPS), {})

    def test_a_row_naming_one_stage_is_unaffected(self):
        # PAGE_A's FRAC row for stage 10 starts at 17:15 — the 16:00 row above
        # it is an ACID wash, which carries no FRAC code
        self.assertEqual(
            daily_ops.stage_times(PAGE_A).get(10), "17:15")

    def test_two_windows_in_one_row_are_refused(self):
        body = """Daily Initial Completion Report
Report #  1.0,  Report Date:   8/28/2024
10:30
12:30
2.00 FRAC
Frac. Job
10:19 - 12:38 - Frac, stage #1 - 6624.0 mKB. 13:00 - 14:00 - Frac, stage #2 - 6580.0 mKB.
"""
        self.assertEqual(daily_ops.stage_times(body), {})


# The start-and-hours time log (some 2024 operator daily reports). Made-up
# rows in that layout: a start clock, the hours, the running hours with the
# activity after them, the activity wrapped inside its cell ("Stimulat" /
# "ion"), and the sheet dated only by the period it covers.
PAGE_DUR = """Daily Report
Example Energy Test Pad 1
Daily Operations Summary
Frac Stage 3
Time Log
Start 
Time
Dur (hr)
*Cum 
Dur (hr)
Activity
Com
NPT
00:00
2.00
2.00 Frac 
Equip 
RU&RD
Frac Interval # 2 equipment rigged up, pressure tested.
02:00
0.50
2.50 NPT
Frac  Interval # 2 delayed, pump repair.
Equip - 
Surface
02:30
1.50
4.00 Stimulat
ion
Frac  Interval # 3 (Toe)  from 4100.0 - 4020.5 mKB  
Pumped 40m³ pad.  Placed 90 Tonne @ max con of 250kg/m³.
04:00
1.25 5.25 E-Line 
Oper
PD Interval # 4
21:10
2.83 24.00 Stimulat
ion
Frac  Interval # 4 started, continues on the next sheet.
3/14/2023 00:00 to 3/14/2023 23:59
"""

PAGE_DUR_NEXT = """Daily Report
Example Energy Test Pad 1
Time Log
Start 
Time
Dur (hr)
*Cum 
Dur (hr)
Activity
Com
NPT
00:00
0.75
0.75 Stimulat
ion
Frac  Interval # 4   from 4010 - 3930.5 mKB  
Pumped 35m³ pad.
00:45
1.00 1.75 Wait
Waiting on the next interval.
3/15/2023 00:00 to 3/15/2023 08:10
"""


class StartAndHoursLog(unittest.TestCase):
    """The 2024 start-and-hours sheets: no end clock, no FRAC code, no
    "Stage"."""

    def test_each_row_starts_at_its_clock(self):
        got = [h for h, _b in daily_ops.rows(PAGE_DUR)]
        self.assertEqual(got, ["00:00", "02:00", "02:30", "04:00", "21:10"])

    def test_only_the_stimulation_row_is_the_frac(self):
        # the rig-up and the NPT rows name interval 2 too, and are not it;
        # the e-line row's "PD Interval # 4" is the pump-down, not the frac
        self.assertEqual(daily_ops.stage_times(PAGE_DUR),
                         {3: "02:30", 4: "21:10"})

    def test_the_sheet_is_dated_by_its_period(self):
        self.assertEqual(daily_ops.report_date(PAGE_DUR), "2023-03-14")
        self.assertTrue(daily_ops.is_daily_report(PAGE_DUR))

    def test_a_period_that_stops_early_still_dates_it(self):
        self.assertEqual(daily_ops.report_date(PAGE_DUR_NEXT), "2023-03-15")

    def test_a_depth_after_interval_is_not_a_stage(self):
        page = PAGE_DUR.replace("Frac  Interval # 3 (Toe)", "Frac  Interval 4100.0")
        self.assertNotIn(410, daily_ops.stage_times(page))
        self.assertNotIn(3, daily_ops.stage_times(page))

    def test_a_frac_past_midnight_began_the_evening_before(self):
        got = daily_ops.index(Index._Doc([PAGE_DUR, PAGE_DUR_NEXT]))
        self.assertEqual(got[4], {"date": "2023-03-14", "start": "21:10:00"})
        self.assertEqual(got[3], {"date": "2023-03-14", "start": "02:30:00"})

    def test_two_days_apart_is_still_refused(self):
        later = PAGE_DUR_NEXT.replace("3/15/2023", "3/16/2023")
        got = daily_ops.index(Index._Doc([PAGE_DUR, later]))
        self.assertNotIn(4, got)

    def test_a_next_day_row_not_at_midnight_is_still_refused(self):
        later = PAGE_DUR_NEXT.replace("00:00\n0.75", "06:00\n0.75")
        got = daily_ops.index(Index._Doc([PAGE_DUR, later]))
        self.assertNotIn(4, got)

    def test_a_period_past_midnight_puts_early_rows_on_the_next_day(self):
        page = PAGE_DUR.replace("3/14/2023 00:00 to 3/14/2023 23:59",
                                "3/14/2023 06:00 to 3/15/2023 06:00")
        got = daily_ops.index(Index._Doc([page]))
        self.assertEqual(got[3], {"date": "2023-03-15", "start": "02:30:00"})
        self.assertEqual(got[4], {"date": "2023-03-14", "start": "21:10:00"})

    def test_the_two_clock_layout_reads_as_before(self):
        # a two-clock sheet that also prints an hours column is not re-read
        page = PAGE_A.replace("Time Log", "Time Log\nDur (hr)")
        self.assertEqual(daily_ops.stage_times(page), {10: "17:15"})
        self.assertEqual([h for h, _b in daily_ops.rows(page)],
                         [h for h, _b in daily_ops.rows(PAGE_A)])


class FracPastMidnightTwoClockLayout(unittest.TestCase):
    """The same join on the two-clock sheets, and where it must not happen."""

    DAY1 = """Regulatory_Daily Completion and Workover
Report Date:   2/2/2015
Time Log
22:30
00:00
1.50 FRAC
Frac. Job
Frac stage #1.   Slickwater frac.
"""
    DAY2 = """Regulatory_Daily Completion and Workover
Report Date:   2/3/2015
Time Log
00:00
03:45
3.75 FRAC
Frac. Job
Con't Fracing stage # 1.
"""

    def test_a_row_ending_at_midnight_joins_the_next_sheet(self):
        got = daily_ops.index(Index._Doc([self.DAY1, self.DAY2]))
        self.assertEqual(got[1], {"date": "2015-02-02", "start": "22:30:00"})

    def test_a_row_that_stopped_hours_before_midnight_does_not(self):
        # fracced in the morning and again just after the next midnight: two
        # fracs, and nothing here says which one the stage is
        day1 = self.DAY1.replace("22:30\n00:00\n1.50", "07:45\n11:00\n3.25")
        got = daily_ops.index(Index._Doc([day1, self.DAY2]))
        self.assertNotIn(1, got)


class StimulationRowNamesItsOwnInterval(unittest.TestCase):

    def test_the_interval_after_frac_is_the_rows_own(self):
        page = PAGE_DUR.replace(
            "Pumped 40m³ pad.  Placed 90 Tonne @ max con of 250kg/m³.",
            "Pumped 40m³ pad.  Launch 45 mm Ball for interval #4.")
        self.assertEqual(daily_ops.stage_times(page).get(3), "02:30")

    def test_two_frac_intervals_in_one_row_say_nothing(self):
        page = PAGE_DUR.replace("Pumped 40m³ pad.",
                                "Pumped 40m³ pad. Frac interval #9 next.")
        self.assertNotIn(3, daily_ops.stage_times(page))
        self.assertNotIn(9, daily_ops.stage_times(page))
