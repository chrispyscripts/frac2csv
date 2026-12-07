"""Vector STEP charts: a colour's scale is read at the frame's tick marks.

Carmine (#93, also #40 #86 #87 #652) found Btm Prop Conc reading high on
every vector STEP chart: above its ink, and above the surface
concentration drawn on the very same row of the page.

These charts print two value ladders on each side of the plot -- one text row
per colour, stacked -- so no label's centre is the height of the gridline it
names. The frame's own black tick marks are: the first row of labels sits a
couple of points above them, the second row four points below. step_vec fitted
each colour's scale to its label centres, so the second row's colour read
every point of its curve one row-offset high (its zero baseline never came
down to zero) and the first row's a little low.

The page below is made up: one frame, black tick marks at five gridlines,
two 0..1000 ladders stacked the way these charts stack them, and two curves
drawn on exactly the same ink -- zero, then a 200 step, then zero.

  python3 -m unittest tests.test_step_vec_tick_rows
"""
import os
import sys
import unittest

import fitz
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import step_vec                                              # noqa: E402

X0, X1 = 95.0, 492.0            # plot frame, left and right
Y0, Y1 = 100.0, 330.0           # value 1000 and value 0
TICKS = [0, 250, 500, 750, 1000]
GREEN, ORANGE = (0, 1, 0), (1, 0.5, 0)


def _y(v):
    return Y1 - (Y1 - Y0) * v / 1000.0


def _page(tick_marks=True, level=200.0):
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((200, 30), "STEP Energy Services Treatment Analysis", fontsize=9)
    pg.insert_text((150, 70), "Test Pad - Stage 3", fontsize=8)
    pg.insert_text((120, 90), "Surf Prop Conc (kg/m3)", fontsize=7, color=GREEN)
    pg.insert_text((320, 90), "Btm Prop Conc (kg/m3)", fontsize=7, color=ORANGE)
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(X0, Y0, X1, Y1))
    if tick_marks:
        for v in TICKS:
            sh.draw_line((X0 - 3.4, _y(v)), (X0, _y(v)))
            sh.draw_line((X1, _y(v)), (X1 + 3.4, _y(v)))
    sh.finish(color=(0, 0, 0), width=0.06)
    sh.commit()
    # the two stacked ladders on the right: one row just above each tick
    # mark, the next row a few points below it
    for v in TICKS:
        pg.insert_text((500, _y(v) + 0.3), str(v), fontsize=6, color=GREEN)
        pg.insert_text((500, _y(v) + 6.6), str(v), fontsize=6, color=ORANGE)
    # time axis: 0..30 min
    for i, t in enumerate((0, 10, 20, 30)):
        pg.insert_text((X0 + i * (X1 - X0) / 3 - 4, 345), str(t), fontsize=7)
    pg.insert_text((260, 362), "Time (min)", fontsize=7)
    # both curves on the same ink: 0 for 10 min, `level` for 10, 0 for 10
    for col in (GREEN, ORANGE):
        sh = pg.new_shape()
        xs = np.linspace(X0, X1, 241)
        for a, b in zip(xs, xs[1:]):
            t = (a - X0) / (X1 - X0) * 30.0
            y = _y(level if 10.0 <= t < 20.0 else 0.0)
            sh.draw_line((a, y), (b, y))
        sh.finish(color=col, width=1)
        sh.commit()
    return doc


class TheScaleIsReadAtTheTickMarks(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.doc = _page()
        meta, cls.t, cls.out, _u = step_vec.extract_page(cls.doc[0])

    def _plateau(self, name):
        v = self.out[name]
        mid = (self.t > 12 * 60) & (self.t < 18 * 60)
        return float(np.nanmedian(v[mid]))

    def _baseline(self, name):
        v = self.out[name]
        early = (self.t > 2 * 60) & (self.t < 8 * 60)
        return float(np.nanmedian(v[early]))

    def test_the_second_row_colour_reads_its_ink(self):
        self.assertAlmostEqual(self._plateau("Btm Prop Conc"), 200.0, delta=2.0)

    def test_the_first_row_colour_reads_its_ink(self):
        self.assertAlmostEqual(self._plateau("Surf Prop Conc"), 200.0, delta=2.0)

    def test_the_same_ink_reads_the_same_value_in_both_colours(self):
        self.assertAlmostEqual(self._plateau("Btm Prop Conc"),
                               self._plateau("Surf Prop Conc"), delta=1.0)

    def test_a_zero_baseline_reads_zero(self):
        # with the fit at the label centres the second row's baseline read
        # one row-offset (~28 kg/m3 on this page) above zero
        self.assertLess(self._baseline("Btm Prop Conc"), 1.0)
        self.assertLess(self._baseline("Surf Prop Conc"), 1.0)


class WithoutTickMarksTheLabelsStand(unittest.TestCase):

    def test_no_marks_no_change(self):
        ladder = [(0.0, 330.0), (500.0, 215.0), (1000.0, 100.0)]
        self.assertEqual(step_vec._snap_ladder(ladder, []), ladder)

    def test_marks_at_uneven_offsets_are_not_trusted(self):
        ladder = [(0.0, 330.0), (500.0, 215.0), (1000.0, 100.0)]
        rows = [333.0, 215.5, 96.0]
        self.assertEqual(step_vec._snap_ladder(ladder, rows), ladder)

    def test_marks_too_far_from_their_labels_are_not_trusted(self):
        ladder = [(0.0, 330.0), (500.0, 215.0), (1000.0, 100.0)]
        rows = [372.0, 257.0, 142.0]
        self.assertEqual(step_vec._snap_ladder(ladder, rows), ladder)

    def test_a_page_without_marks_still_reads(self):
        doc = _page(tick_marks=False)
        _m, t, out, _u = step_vec.extract_page(doc[0])
        self.assertIn("Btm Prop Conc", out)
        self.assertIn("Surf Prop Conc", out)


if __name__ == "__main__":
    unittest.main()
