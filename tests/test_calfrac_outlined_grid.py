"""CalFrac books that print their Treatment Summary as glyph outlines, on
made-up cells, dates and times.

  * The grid's letters are filled outlines, so the page has no text layer
    and its zone start times were never read. Read off the redrawn glyphs,
    its cells come back as OCR boxes; they line up by CENTRE, not left edge.
  * A start taken from the grid comes with the grid's day when the chart's
    own date is one day off it (the chart's box dated a frac that began late
    in the evening on the next day).
  * A zone charted twice under one number: the grid's single column times
    the run on the grid's day, and the other run gets no borrowed start.
  * A caption line that lost a digit to an outline is read again only when
    the reading adds to what the text layer kept.

  python3 -m unittest tests.test_calfrac_outlined_grid
"""
import os
import sys
import unittest

import fitz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import calfrac_summary as cs                                 # noqa: E402
import frac_core as fc                                       # noqa: E402
import pipeline                                              # noqa: E402


def _cell(x0, y, text, w=None):
    w = w if w is not None else 5.0 * len(text)
    return (fitz.Rect(x0, y - 4, x0 + w, y + 4), text)


def _grid_cells(zones, dates, starts):
    """One grid page's cells: labels at the left, a 65pt column per zone,
    every value centred in its column (as OCR boxes hug the ink)."""
    cells = [_cell(30, 30, "Treatment Summary"),
             _cell(440, 33, "Calfrac Service Line: FRAC"),
             _cell(110, 75, "Zone"), _cell(229, 75, "UofM", 20)]
    for k, (z, d, s) in enumerate(zip(zones, dates, starts)):
        cx = 290 + 65 * k
        for y, t in ((75, z), (108, d), (186, s)):
            w = 5.0 * len(t)
            cells.append((fitz.Rect(cx - w / 2, y - 4, cx + w / 2, y + 4), t))
    cells += [_cell(30, 108, "Job Date"), _cell(30, 186, "Start Time:"),
              _cell(230, 186, "hh:mm", 22)]
    return cells


def _book(pages):
    """A document of blank, textless pages whose outlined grid cells are
    already read (stands in for the OCR of the redrawn glyphs)."""
    doc = fitz.open()
    for _ in pages:
        doc.new_page(width=612, height=792)
    store = {}
    doc._ocr_label_cache = store
    for pno, cells in enumerate(pages):
        store[("calfrac_outlined", pno)] = cells
        store[("garbled", pno)] = True
    return doc


class OutlinedGrid(unittest.TestCase):

    def test_zone_clocks_are_read_from_the_cells(self):
        doc = _book([_grid_cells(["6", "7", "8"],
                                 ["3/14/2031", "3/14/2031", "3/15/2031"],
                                 ["16:40", "22:50", "4:15"])])
        got = cs.zone_clock(doc)
        self.assertEqual(got["7"], {"start": "22:50:00", "date": "2031-03-14"})
        self.assertEqual(got["8"], {"start": "04:15:00", "date": "2031-03-15"})

    def test_columns_stitch_across_pages(self):
        doc = _book([_grid_cells(["1", "2"], ["3/1/2031"] * 2, ["1:00", "9:00"]),
                     _grid_cells(["3"], ["3/2/2031"], ["4:30"])])
        self.assertEqual(sorted(cs.zone_clock(doc)), ["1", "2", "3"])
        table = cs.parse_treatment_summary(doc)
        self.assertEqual([r[0] for r in table["rows"]], ["1", "2", "3"])

    def test_the_text_only_gate_does_not_read_outlines(self):
        doc = _book([_grid_cells(["1"], ["3/1/2031"], ["1:00"])])
        self.assertFalse(cs.detect(doc))           # no OCR for a bare detect
        self.assertTrue(cs.is_treatment_page(doc[0], outlined=True))

    def test_words_join_into_cells(self):
        words = [(fitz.Rect(30, 100, 50, 108), "Start"),
                 (fitz.Rect(52, 100, 74, 108), "Time:"),
                 (fitz.Rect(280, 100, 300, 108), "1:16")]
        self.assertEqual([t for _r, t in cs._cells(words)],
                         ["Start Time:", "1:16"])


def _clocked(stage, page, date, start="", grid=None):
    md = {"stage": stage, "date": date, "start_time": start}
    if grid:
        md.update(clock_from="treatment summary", grid_date=grid[0],
                  date_was=grid[1])
    return {"type": "series", "source": "CalFrac chart", "page": page,
            "meta": md, "data": {"Tr Press": [1.0], "Slurry Rate": [1.0],
                                 "WH Prop Conc": [1.0], "BH Prop Conc": [1.0]}}


class ZoneChartedTwice(unittest.TestCase):

    def test_the_run_on_the_grids_day_keeps_the_grid_clock(self):
        # run 1's pages print the 1st, run 2's the 2nd; the grid: 2nd 19:20
        g = ("2031-12-02", None)
        res = [_clocked("1 Surface", 10, "2031-12-02", "19:20:00", (g[0], "2031-12-01")),
               _clocked("1 BH", 11, "2031-12-02", "19:20:00", (g[0], "2031-12-01")),
               _clocked("1 Surface", 20, "2031-12-02", "19:20:00", (g[0], "2031-12-02")),
               _clocked("1 BH", 21, "2031-12-02", "19:20:00", (g[0], "2031-12-02"))]
        notes = []
        pipeline._pick_variant(res, notes)
        got = {r["meta"]["stage"]: (r["meta"]["date"], r["meta"]["start_time"])
               for r in res}
        self.assertEqual(got["1"], ("2031-12-01", ""))
        self.assertEqual(got["1 (2)"], ("2031-12-02", "19:20:00"))

    def test_runs_on_one_day_leave_the_first_its_clock(self):
        g = "2031-11-09"
        res = [_clocked("27 Surface", 10, g, "07:45:00", (g, g)),
               _clocked("27 BH", 11, g, "07:45:00", (g, g)),
               _clocked("27 Surface", 14, g, "07:45:00", (g, g)),
               _clocked("27 BH", 15, g, "07:45:00", (g, g))]
        notes = []
        pipeline._pick_variant(res, notes)
        got = {r["meta"]["stage"]: r["meta"]["start_time"] for r in res}
        self.assertEqual(got, {"27": "07:45:00", "27 (2)": ""})
        self.assertTrue(any("27 (2)" in n for n in notes))

    def test_a_zone_charted_once_is_untouched(self):
        g = "2031-11-09"
        res = [_clocked("5 Surface", 10, g, "07:45:00", (g, "2031-11-10")),
               _clocked("5 BH", 11, g, "07:45:00", (g, "2031-11-10"))]
        pipeline._pick_variant(res, [])
        self.assertEqual([(r["meta"]["stage"], r["meta"]["date"],
                           r["meta"]["start_time"]) for r in res],
                         [("5", g, "07:45:00")])


class GridDayNote(unittest.TestCase):

    def test_only_charts_left_on_the_grids_day_are_named(self):
        res = [_clocked("8", 1, "2031-11-01", "22:40:00", ("2031-11-01", "2031-11-02")),
               _clocked("9", 2, "2031-11-02", "06:00:00", ("2031-11-02", "2031-11-02")),
               # re-dated by something else since: not the grid's doing
               _clocked("10", 3, "2031-11-04", "13:00:00", ("2031-11-02", "2031-11-03"))]
        notes = []
        pipeline._note_grid_days(res, notes)
        self.assertEqual(len(notes), 1)
        self.assertIn("stage(s) 8 take the day", notes[0])

    def test_days_apart(self):
        self.assertEqual(pipeline._days_apart("2031-11-02", "2031-11-01"), 1)
        self.assertEqual(pipeline._days_apart("2031-11-01", "2031-11-03"), 2)
        self.assertIsNone(pipeline._days_apart("", "2031-11-01"))


class LostGlyphs(unittest.TestCase):

    def test_a_reading_that_adds_the_lost_digit(self):
        self.assertTrue(fc._adds_to("Zone 4", "Zone 47"))
        self.assertTrue(fc._adds_to("November  2031", "November 7, 2031"))

    def test_a_reading_that_changes_what_was_kept_is_refused(self):
        self.assertFalse(fc._adds_to("Zone 4", "Zone 8"))
        self.assertFalse(fc._adds_to("Zone 4", "Zone 4"))
        self.assertFalse(fc._adds_to("Zone 4", "Stage 47"))
        self.assertFalse(fc._adds_to("November  2031", "December 7, 2031"))

    def test_a_page_with_no_outlined_glyphs_keeps_its_text(self):
        doc = fitz.open()
        pg = doc.new_page(width=612, height=792)
        pg.insert_text((100, 100), "Zone 3", fontsize=8)
        pg.insert_text((100, 120), "November 7, 2031", fontsize=8)
        text = pg.get_text()
        self.assertEqual(fc._mend_lost_glyphs(pg, text), text)


if __name__ == "__main__":
    unittest.main()


class DailyLogLeavesLaterRunsAlone(unittest.TestCase):

    def test_a_later_run_is_not_read_as_stage_n_followed_by_its_run(self):
        res = [{"type": "series", "source": "CalFrac chart", "page": 5,
                "meta": {"stage": "3 (2)", "date": "2031-05-16", "start_time": ""}}]
        real = pipeline.daily_ops.index
        pipeline.daily_ops.index = lambda doc: {
            32: {"date": "2031-05-16", "start": "05:23:00"}}
        try:
            pipeline._daily_ops_fill(None, res, [])
        finally:
            pipeline.daily_ops.index = real
        self.assertEqual(res[0]["meta"]["start_time"], "")
