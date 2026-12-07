"""Trican layout A and Halliburton treatment plots — three readings, each on
made-up data.

  Trican layout A ("Trican-2"), the treatment chart's zero (#50, #104, #581):
        the frame's side rules run four rows past its bottom rule as tick
        marks, and the value axes were anchored on where THEY end. Every
        reading sat about 1.4% of full scale high at zero, so a conc pen
        resting on the rule never read zero. Zero is the rule.

  Trican layout A, the STAGE INFORMATION join (00266): the sheets carry no
        stage number and are numbered in document order, so in a book that
        jumps ahead in its stage numbers every stage after the jump took
        another stage's sheet, the last of them none, and exported undated.
        Each chart's sheet is the one printed after it.

  Halliburton (#715): the chocolate Slurry Prop Conc pen's final drop to
        zero and its stretch on the floor, drawn in the pen's own darkest
        ink, were not in its mask.

Every chart and every page here is synthetic; the axis OCR is answered
exactly, so what is under test is the reading.

  python3 -m unittest tests.test_r2_trican_hal
"""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import auto_raster as ar                                   # noqa: E402
import hal1                                                # noqa: E402
import trican2                                             # noqa: E402
import trican_charts as tc                                 # noqa: E402

# ------------------------------------------------- Trican layout A: zero

A_IH, A_IW = 480, 900
AX0, AY0, AX1, AY1 = 100, 60, 800, 360          # the frame's RULES
TICK = 4                                         # side rules run on this far
A_PRESS, A_RATE = 80.0, 10.0                     # MPa; m3/min = 100 kg/m3
SEC_PER_PX = 6.0
SURFACE, RATE, WH_CONC = (255, 0, 0), (0, 116, 191), (34, 139, 34)


def _arow(value, top):
    """The row a value sits on, zero ON the bottom rule."""
    return int(round(AY1 - (AY1 - AY0) * value / top))


def _a_chart():
    """A frame whose side rules run TICK rows past the bottom rule, with a
    row of elapsed-time ticks under it, as the template draws it."""
    img = np.full((A_IH, A_IW, 3), 255, np.uint8)
    img[AY0, AX0:AX1 + 1] = 0
    img[AY1, AX0:AX1 + 1] = 0
    img[AY0:AY1 + TICK + 1, AX0] = 0
    img[AY0:AY1 + TICK + 1, AX1] = 0
    for x in range(AX0 + 70, AX1, 70):
        img[AY1:AY1 + TICK + 1, x] = 0
    return img


def _flat(img, c0, c1, row, colour):
    img[row - 1:row + 2, c0:c1] = colour


def _a_ticks(img, xa, xb, y0, y1, side):
    top = A_PRESS if side == "left" else A_RATE
    return [(top * k / 5.0, _arow(top * k / 5.0, top)) for k in range(6)]


def _a_read(img):
    with mock.patch.object(tc, "time_axis",
                           lambda im, x0, x1, y1: (0.0, SEC_PER_PX / 60.0)), \
            mock.patch.object(tc, "clock_axis", lambda *a: None), \
            mock.patch.object(tc, "_ocr_column", _a_ticks):
        samples, chans, info = tc.extract_image(img)
    return {c["key"]: c for c in chans}, samples, info


def _a_at(col):
    return int(round((col - AX0) * SEC_PER_PX))


class ZeroIsTheBottomRule(unittest.TestCase):
    """#50, #104, #581: WH/DH Prop Conc at rest never read zero."""

    def _chart(self):
        img = _a_chart()
        mid = AX0 + 350
        # the conc pen at rest: two rows straddling the rule, the frame
        # painted over the upper one, so only the row under the rule shows
        img[AY1:AY1 + 2, AX0 + 1:mid] = WH_CONC
        img[AY1, AX0:AX1 + 1] = 0
        img[_arow(3.0, A_RATE):AY1, mid] = WH_CONC        # the climb
        _flat(img, mid, AX1, _arow(3.0, A_RATE), WH_CONC)  # 300 kg/m3
        _flat(img, AX0 + 1, AX1, _arow(60.0, A_PRESS), SURFACE)
        _flat(img, AX0 + 1, AX1, _arow(5.0, A_RATE), RATE)
        return img, mid

    def test_a_pen_on_the_rule_reads_zero(self):
        img, mid = self._chart()
        got, s, _info = _a_read(img)
        v = np.asarray(got["wh_conc"]["values"], float)
        rest = v[_a_at(AX0 + 10):_a_at(mid - 10)]
        self.assertGreater(np.isfinite(rest).mean(), 0.95)
        self.assertLess(float(np.nanmax(np.abs(rest))), 0.5)

    def test_the_rest_of_the_scale_still_matches_the_axis(self):
        img, mid = self._chart()
        got, s, _info = _a_read(img)
        top = np.asarray(got["wh_conc"]["values"], float)[
            _a_at(mid + 10):_a_at(AX1 - 10)]
        self.assertAlmostEqual(float(np.nanmedian(top)), 300.0, delta=4.0)
        surf = np.asarray(got["surface"]["values"], float)
        self.assertAlmostEqual(float(np.nanmedian(surf)), 60.0, delta=0.3)
        rate = np.asarray(got["rate"]["values"], float)
        self.assertAlmostEqual(float(np.nanmedian(rate)), 5.0, delta=0.05)

    def test_the_plot_and_axis_frames_quote_the_rule(self):
        """The ghost overlay stretches the page between the plot's top and
        bottom rows and draws each channel against its axis_frame: both
        must be the rule, or the curves sit off their ink."""
        img, _mid = self._chart()
        got, _s, info = _a_read(img)
        self.assertEqual(info["plot"][3], AY1)
        for key in ("wh_conc", "surface", "rate"):
            self.assertAlmostEqual(got[key]["axis_frame"][1], 0.0, places=6)


class FrameFloor(unittest.TestCase):

    def test_the_rule_above_the_tick_ends(self):
        img = _a_chart().astype(int)
        self.assertEqual(tc._frame_floor(img, (AX0, AY0, AX1, AY1 + TICK)), AY1)

    def test_a_box_that_ends_on_its_rule_is_kept(self):
        """A scanned page's frame (scan_frames) already ends on the rule."""
        img = _a_chart().astype(int)
        self.assertEqual(tc._frame_floor(img, (AX0, AY0, AX1, AY1)), AY1)

    def test_a_dark_pen_at_rest_under_the_rule_is_not_the_rule(self):
        img = _a_chart()
        img[AY1 + 1, AX0:AX1 + 1] = (116, 0, 0)
        self.assertEqual(
            tc._frame_floor(img.astype(int), (AX0, AY0, AX1, AY1 + TICK)), AY1)


# ------------------------------------- Trican layout A: each chart's sheet

def _book(pages):
    """A text-only PDF, one page per string."""
    import fitz
    doc = fitz.open()
    for text in pages:
        pg = doc.new_page()
        y = 72
        for line in text.split("\n"):
            pg.insert_text((72, y), line, fontsize=10)
            y += 14
    return doc


def _chart_page(stage):
    return (f"Stage {stage}: {1000 + stage}.0 - {1000 + stage}.1 m\n"
            "PRESSURES, RATES, AND CONCENTRATIONS\nCHEMICAL CONCENTRATIONS")


SHEET = "STAGE INFORMATION\nDesigned\nAs Pumped\nTIME"
WHOLE_JOB = "CONTINUOUS PRESSURES, RATES, AND CONCENTRATIONS"

# stages 1-3, then the book jumps to 17; 20 is printed before 19; stage 21's
# chart has no sheet; a whole-job page closes it
PAGES = ["cover",
         _chart_page(1), SHEET, _chart_page(2), SHEET, _chart_page(3), SHEET,
         _chart_page(17), SHEET, _chart_page(18), SHEET,
         _chart_page(20), SHEET, _chart_page(19), SHEET,
         _chart_page(21), _chart_page(22), SHEET, WHOLE_JOB]


def _page_of(stage):
    return PAGES.index(_chart_page(stage)) + 1


class SheetAfterChart(unittest.TestCase):

    def test_each_chart_page_names_the_sheet_printed_after_it(self):
        got = tc.sheet_after_chart(_book(PAGES))
        want = {_page_of(1): 1, _page_of(2): 2, _page_of(3): 3,
                _page_of(17): 4, _page_of(18): 5, _page_of(20): 6,
                _page_of(19): 7, _page_of(22): 8}
        self.assertEqual(got, want)

    def test_the_numbers_are_trican2s_own(self):
        """The value is the sheet's place among the book's sheets, which is
        what trican2.parse_document numbers rows by and stage_clock keys
        on."""
        doc = _book(PAGES)
        sheets = [p + 1 for p in range(len(doc)) if trican2.detect(doc[p])]
        got = tc.sheet_after_chart(doc)
        for chart, n in got.items():
            self.assertEqual(sheets[n - 1], chart + 1)


def _clocks():
    """stage_clock's answer for PAGES: keyed by SHEET number, made-up times
    one hour apart from 06:00 on the first day."""
    out = {}
    for n in range(1, 9):
        h = 5 + n
        out[n] = {"date": f"2001-02-{3 + h // 24:02d}",
                  "start": f"{h % 24:02d}:00:00"}
    return out


def _chart_result(stage, **meta):
    md = {"stage": str(stage), "date": "", "start_time": "00:00:00",
          "warnings": []}
    md.update(meta)
    return {"type": "series", "source": "Trican treatment chart (raster)",
            "meta": md, "page": _page_of(stage)}


class EachChartTakesItsOwnSheet(unittest.TestCase):
    """00266: stages after a gap in the book's numbering came out undated,
    and the ones before it dated from other stages' sheets."""

    def _run(self, results):
        import pipeline
        notes = []
        with mock.patch.object(trican2, "stage_clock", lambda doc: _clocks()):
            pipeline._trican_clock(_book(PAGES), results, notes)
        return {r["meta"]["stage"]: r["meta"] for r in results}

    def test_a_stage_past_the_gap_is_dated_from_its_own_sheet(self):
        got = self._run([_chart_result(s) for s in (1, 2, 3, 17, 18, 22)])
        c = _clocks()
        for stage, sheet in ((1, 1), (2, 2), (3, 3), (17, 4), (18, 5), (22, 8)):
            self.assertEqual(got[str(stage)]["date"], c[sheet]["date"], stage)
            self.assertEqual(got[str(stage)]["start_time"], c[sheet]["start"],
                             stage)

    def test_a_stage_printed_out_of_order_keeps_its_own_sheet(self):
        got = self._run([_chart_result(s) for s in (19, 20)])
        c = _clocks()
        self.assertEqual(got["20"]["start_time"], c[6]["start"])
        self.assertEqual(got["19"]["start_time"], c[7]["start"])

    def test_a_chart_without_a_sheet_takes_none(self):
        got = self._run([_chart_result(21)])
        self.assertEqual(got["21"]["date"], "")
        self.assertEqual(got["21"]["start_time"], "00:00:00")

    def test_a_chart_clocked_from_its_own_axis_is_dated_by_its_own_sheet(self):
        got = self._run([_chart_result(17, start_time="09:01:00",
                                       clock_chart=True)])
        c = _clocks()[4]
        self.assertEqual(got["17"]["sheet_start"], c["start"])
        self.assertEqual(got["17"]["date"], c["date"])
        self.assertEqual(got["17"]["start_time"], "09:01:00")
        self.assertFalse(any("off the chart" in w
                             for w in got["17"]["warnings"]))


# ------------------------------------------- Halliburton: the chocolate's end

H_IH, H_IW = 600, 900
HX0, HY0, HX1, HY1 = 100, 50, 800, 550             # plot is 700 x 500
H_AXES = {"press": 100.0, "conc": 1500.0, "rate": 25.0}
CRIMSON = (200, 20, 60)        # Treating Pressure: b > g
CHOC = (180, 80, 60)           # chocolate, g - b = 20: always read
CHOC_DARK = (150, 100, 87)     # the same pen's darkest ink, g - b = 13


def _hrow(value, top):
    return int(round(HY1 - (HY1 - HY0) * value / top))


def _h_blank():
    img = np.full((H_IH, H_IW, 3), 255, np.uint8)
    img[HY0, HX0:HX1 + 1] = 0
    img[HY1, HX0:HX1 + 1] = 0
    img[HY0:HY1 + 1, HX0] = 0
    img[HY0:HY1 + 1, HX1] = 0
    return img


def _h_ticks(img, xa, xb, y0, y1):
    axis = "rate" if xa == 0 else ("conc" if xa < HX1 else "press")
    top = H_AXES[axis]
    return [(top * k / 5.0, _hrow(top * k / 5.0, top), True) for k in range(6)]


def _h_read(img):
    with mock.patch.object(ar, "time_calibration_ex",
                           lambda im, x0, x1, y1: (0.0, SEC_PER_PX, "elapsed")), \
            mock.patch.object(hal1, "_ocr_column", _h_ticks), \
            mock.patch.object(hal1, "axis_caption_date", lambda *a: None):
        samples, chans, _info = hal1.extract_image(img)
    return {c["label"]: np.asarray(c["values"], float) for c in chans}


def _h_at(col):
    return int(round((col - HX0) * SEC_PER_PX))


class ChocolateFallsToTheFloor(unittest.TestCase):
    """#715: Slurry Prop Conc stopped at the top of its final drop. The drop
    and the stretch on the floor after it are drawn in the pen's darkest
    ink, whose green clears its blue by less than the mask asked."""

    def _chart(self):
        img = _h_blank()
        top, drop, end = HX0 + 100, HX0 + 500, HX0 + 560
        img[_hrow(250, 1500) - 1:_hrow(250, 1500) + 2, top:drop] = CHOC
        img[_hrow(250, 1500) - 1:HY1, drop:drop + 2] = CHOC_DARK      # the fall
        img[HY1 - 2:HY1, drop:end] = CHOC_DARK                         # the floor
        img[_hrow(40, 100) - 1:_hrow(40, 100) + 2, HX0 + 1:HX1] = CRIMSON
        return img, drop, end

    def test_the_fall_and_the_floor_are_read(self):
        img, drop, end = self._chart()
        v = _h_read(img)["Slurry Prop Conc"]
        floor = v[_h_at(drop + 5):_h_at(end - 3)]
        self.assertGreater(np.isfinite(floor).mean(), 0.95, "the floor is blank")
        self.assertLess(float(np.nanmax(floor)), 8.0)

    def test_the_level_before_it_is_unchanged(self):
        img, drop, _end = self._chart()
        v = _h_read(img)["Slurry Prop Conc"]
        self.assertAlmostEqual(float(np.nanmedian(v[_h_at(HX0 + 150):_h_at(drop - 20)])),
                               250.0, delta=4.0)

    def test_crimson_is_still_not_chocolate(self):
        """The pressure pen and its blends carry blue over green; none of
        it may land in the chocolate mask."""
        img, _drop, _end = self._chart()
        got = _h_read(img)
        self.assertAlmostEqual(float(np.nanmedian(got["Treating Pressure"])),
                               40.0, delta=0.5)
        v = got["Slurry Prop Conc"]
        self.assertFalse(np.isfinite(v[_h_at(HX0 + 600):_h_at(HX1 - 5)]).any())



class TableStageFromTheChartBefore(unittest.TestCase):
    """A STAGE INFORMATION sheet's stage is the one its chart page names,
    not its place among the sheets (00266 runs 1-3 then 17-44)."""

    def book(self, stages):
        import fitz
        doc = fitz.open()
        for st in stages:
            pg = doc.new_page()
            pg.insert_text((50, 60), "PRESSURES, RATES, AND CONCENTRATIONS")
            pg.insert_text((50, 80), f"Stage {st}: 1000.0 - 1001.0 m")
            sh = doc.new_page()
            sh.insert_text((50, 60), "STAGE INFORMATION")
            sh.insert_text((50, 80), "As Pumped")
        return doc

    def test_the_table_takes_the_charts_stage(self):
        import trican2
        _h, rows = trican2.parse_document(self.book([1, 2, 17, 18]))
        self.assertEqual([r["stage"] for r in rows], [1, 2, 17, 18])
        self.assertEqual([r["sheet"] for r in rows], [1, 2, 3, 4])

    def test_a_sheet_with_no_chart_before_it_keeps_its_place(self):
        import fitz, trican2
        doc = fitz.open()
        for _ in range(2):
            sh = doc.new_page()
            sh.insert_text((50, 60), "STAGE INFORMATION")
            sh.insert_text((50, 80), "As Pumped")
        _h, rows = trican2.parse_document(doc)
        self.assertEqual([r["stage"] for r in rows], [1, 2])


if __name__ == "__main__":
    unittest.main()
