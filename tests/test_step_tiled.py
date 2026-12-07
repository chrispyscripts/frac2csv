"""STEP's 2019 tiled pages: the whole page as image stripes, with a logo and
hairline rules among them (00180-1021).

  python3 -m unittest tests.test_step_tiled
"""
import os
import sys
import unittest

import fitz
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import step1                                             # noqa: E402


class _Page(object):
    def __init__(self, rects, width=612.0, height=792.0):
        self.rect = fitz.Rect(0, 0, width, height)
        self._rects = rects
        self.rotation = 0

    def get_images(self, full=True):
        return [(i, 0, 1101, 79, 8, "DeviceRGB", "", f"im{i}", "", 0) for i in range(len(self._rects))]

    def get_image_rects(self, xref):
        return [fitz.Rect(*self._rects[xref])]


class DetectTiled(unittest.TestCase):

    def test_full_width_stripes_are_tiles(self):
        page = _Page([(25, 94 + 25 * i, 585, 119 + 25 * i) for i in range(20)])
        self.assertTrue(step1._detect_tiled(page))

    def test_a_logo_and_two_rules_among_the_stripes_do_not_break_it(self):
        stripes = [(25, 94 + 25 * i, 585, 119 + 25 * i) for i in range(20)]
        junk = [(18, 763, 120, 770), (49, 769, 51, 769), (55, 769, 56, 769)]
        self.assertTrue(step1._detect_tiled(_Page(stripes + junk)))

    def test_two_different_stripe_widths_are_not_one_tiling(self):
        stripes = [(25, 94 + 25 * i, 585, 119 + 25 * i) for i in range(10)]
        others = [(25, 400 + 25 * i, 480, 425 + 25 * i) for i in range(10)]
        self.assertFalse(step1._detect_tiled(_Page(stripes + others)))

    def test_fewer_than_three_stripes_is_no_tiling(self):
        self.assertFalse(step1._detect_tiled(_Page([(25, 94, 585, 119), (25, 119, 585, 144)])))


if __name__ == "__main__":
    unittest.main()


class _StripPage(_Page):
    """Strips of a chart image, 2011x43 px each (2022, #738-#740)."""

    def get_images(self, full=True):
        return [(i, 0, 2011, 43, 8, "DeviceRGB", "", f"im{i}", "", 0) for i in range(len(self._rects))]


class StripCharts(unittest.TestCase):

    def strips(self, top, n):
        return [(57.1, top + 10.2 * i, 539.8, top + 10.2 * (i + 1)) for i in range(n)]

    def test_strips_running_on_are_one_chart(self):
        got = step1._strip_charts(_StripPage(self.strips(93, 24)))
        self.assertEqual(len(got), 1)
        r, sc = got[0]
        self.assertAlmostEqual(r.y0, 93, 3)
        self.assertAlmostEqual(r.y1, 93 + 10.2 * 24, 3)
        self.assertAlmostEqual(sc, 2011 / (539.8 - 57.1), 3)

    def test_a_gap_between_them_makes_two_charts(self):
        page = _StripPage(self.strips(93, 24) + self.strips(420, 24))
        self.assertEqual(len(step1._strip_charts(page)), 2)

    def test_two_strips_are_not_a_chart(self):
        self.assertEqual(step1._strip_charts(_StripPage(self.strips(93, 2))), [])

    def test_a_tiled_page_is_still_read_as_tiled(self):
        # the 2019 books' full-width stripes go to the tiled reader first
        page = _Page([(25, 94 + 25 * i, 585, 119 + 25 * i) for i in range(20)])
        self.assertTrue(step1._detect_tiled(page))


class FindChartsBrokenRightRule(unittest.TestCase):
    """The surface chart's right rule printed in a grey at the darkness
    cut-off breaks into pieces too short to count, and the box ended at a
    gridline (00119 p145, #761-#763). Made-up page."""

    def page(self):
        img = np.full((1000, 1000, 3), 255, np.uint8)
        for x in (100, 900):
            img[600:900, x] = 0                          # the chart below
        img[100:450, 100] = 0                            # left rule
        img[100:450, 900] = 0                            # right rule,
        for y in (180, 260, 340, 420):
            img[y, 900] = 100                            # broken
        img[100:450, 700] = 40                           # a gridline
        return img

    def test_the_box_takes_the_chart_belows_right_edge(self):
        boxes = step1.find_charts(self.page())
        self.assertEqual(len(boxes), 2)
        self.assertEqual(boxes[0][2], 900)

    def test_a_chart_that_really_ends_there_keeps_its_edge(self):
        img = self.page()
        img[100:450, 900] = 255                          # nothing at 900
        boxes = step1.find_charts(img)
        self.assertEqual(boxes[0][2], 700)
