"""Halliburton IFS chart reader — the still-open flags of the 2026-12-06 review.

All data here is MADE UP: tick ladders, legend rows and whole chart pages
built in the test. Each case pins one defect Carmine reported.

  * a concentration ladder read ten times too small, because the welded-
    digit repair sized its tolerance off a MISREAD label (#697, #701);
  * a legend letter OCR swallowed into a word of another colour, refused as
    "already read", so the rate lost its axis and its channel (#711);
  * event-marker rings read as the black N2 rate, which dropped from its
    steady line to the bottom of the plot and back dozens of times (#632,
    #673).

  python3 -m unittest tests.test_ifs_fixes
"""
import copy
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz                                                # noqa: E402
import halliburton_ifs as ifs                              # noqa: E402
import ocr_labels                                          # noqa: E402


class WeldedTickTolerance(unittest.TestCase):
    """A made-up 0..2000 ladder, 30pt a step, three labels misread.

    The leading 1 of 1600, 1400 and 1000 comes back as a 4. Sized off the
    largest reading (4600) the repair's window was 276 either side of the
    line, wide enough that the whole ladder divided by ten fitted it, and the
    labels were rewritten 200, 180, ... — a concentration ten times small.
    """

    PRINTED = [2000 - 200 * k for k in range(11)]
    MISREAD = {1600: "4600", 1400: "4400", 1000: "4000"}

    def _spans(self):
        return [{"t": self.MISREAD.get(v, str(v)), "cx": 700.0,
                 "cy": 150.0 + 30 * k, "color": 0, "ocr": True}
                for k, v in enumerate(self.PRINTED)]

    def test_the_ladder_is_not_divided_by_ten(self):
        spans = self._spans()
        ifs._unweld_tick_digit(spans)
        got = [s["t"] for s in spans]
        for v in (2000, 1800, 1200, 800):
            self.assertIn(str(v), got)

    def test_the_column_reads_the_printed_scale(self):
        cols = ifs._axis_columns(self._spans())
        self.assertEqual(len(cols), 1)
        # 200 per 30pt, downward
        self.assertAlmostEqual(cols[0]["b"], -200 / 30.0, places=3)
        self.assertAlmostEqual(cols[0]["a"] + cols[0]["b"] * 450.0, 0.0,
                               delta=1.0)

    def test_a_real_weld_is_still_repaired(self):
        # the trailing-digit weld this repair exists for, on a made-up
        # 10..90 ladder: four labels carry a stray 5
        read = {80: "805", 70: "705", 50: "505", 20: "205"}
        spans = [{"t": read.get(v, str(v)), "cx": 90.0, "cy": 150.0 + 30 * k,
                  "color": 0, "ocr": True}
                 for k, v in enumerate(range(90, 0, -10))]
        ifs._unweld_tick_digit(spans)
        self.assertEqual([s["t"] for s in spans],
                         [str(v) for v in range(90, 0, -10)])


TEAL = (0, 0.5, 0.5)


def _fill(page, rect, color):
    sh = page.new_shape()
    sh.draw_rect(fitz.Rect(rect))
    sh.finish(fill=color, color=None)
    sh.commit()


class ALetterInAnotherColoursWord(unittest.TestCase):
    """The rate entry's teal letter, swallowed into a black OCR word.

    The black word also holds the axis letter printed over the rate ladder
    and a tick stub; it says nothing about the teal glyph, which nothing
    read. The name's own glyphs sit inside a teal word and stay out.
    """

    def setUp(self):
        self.doc = fitz.open()
        page = self.doc.new_page(width=792, height=612)
        for i in range(6):                      # the name, "Slurry"
            _fill(page, (300 + 7 * i, 96, 305 + 7 * i, 104), TEAL)
        _fill(page, (400, 96, 407, 104), TEAL)  # the legend letter
        _fill(page, (412, 96, 419, 104), (0, 0, 0))   # axis letter
        _fill(page, (414, 101, 418, 104), (0, 0, 0))  # tick stub
        self.page = page
        self.words = [{"rect": (298, 94, 342, 106), "text": "Slurry"},
                      {"rect": (398, 94, 425, 106), "text": "xB"}]
        self.rows = [{"t": "Slurry Rate (m3/min)", "cx": 300.0, "cy": 100.0,
                      "color": 0x008080}]

    def test_the_letter_is_read_off_its_glyph(self):
        with mock.patch.object(ocr_labels, "available", return_value=True), \
                mock.patch.object(ocr_labels, "words", return_value=self.words), \
                mock.patch.object(ocr_labels, "span_texts",
                                  side_effect=lambda p, items: ["B"] * len(items)):
            self.assertEqual(ifs._glyph_letters(self.page, self.rows, False),
                             {0: "B"})

    def test_a_glyph_inside_its_own_inks_word_is_still_read(self):
        # the teal word covers the letter too: then it WAS read, as part of
        # a word, and is no candidate
        words = self.words + [{"rect": (396, 94, 409, 106), "text": "B"}]
        with mock.patch.object(ocr_labels, "available", return_value=True), \
                mock.patch.object(ocr_labels, "words", return_value=words), \
                mock.patch.object(ocr_labels, "span_texts",
                                  side_effect=lambda p, items: ["B"] * len(items)):
            self.assertEqual(ifs._glyph_letters(self.page, self.rows, False),
                             {})


RED = (1, 0, 0)
OLIVE = (0.5, 0.5, 0)
BLACK = (0, 0, 0)
GRID = (0.85, 0.85, 0.85)


def _text(page, cx, cy, s, color, size=8):
    w = fitz.get_text_length(s, fontsize=size)
    page.insert_text((cx - w / 2, cy + 0.388 * size), s, fontsize=size,
                     color=color)


def _line(page, p0, p1, color, width=0.5):
    sh = page.new_shape()
    sh.draw_line(p0, p1)
    sh.finish(color=color, width=width, closePath=False)
    sh.commit()


def _pen(page, pts, color, width=1.0):
    sh = page.new_shape()
    sh.draw_polyline(pts)
    sh.finish(color=color, width=width, closePath=False)
    sh.commit()


def _ifs_page():
    """A made-up upright IFS chart: 40 minutes, A = 0..80 MPa on the left,
    C = 0..800 on the right, frame x 100..700 by y 150..450."""
    doc = fitz.open()
    page = doc.new_page(width=792, height=612)
    _text(page, 300, 60, "Interval 9 - Entire Treatment", BLACK, 10)
    _text(page, 700, 580, "(IFS v 7.0)", BLACK)
    _text(page, 200, 100, "Treating Pressure (MPa)", RED)
    _text(page, 330, 100, "A", RED)
    _text(page, 200, 112, "BH Proppant Conc (kg/m3)", OLIVE)
    _text(page, 330, 112, "C", OLIVE)
    _text(page, 200, 124, "N2 Standard Rate (scmm)", BLACK)
    _text(page, 330, 124, "C", BLACK)
    _text(page, 85, 138, "A", BLACK)
    _text(page, 715, 138, "C", BLACK)
    top, bot, x0, x1 = 150.0, 450.0, 100.0, 700.0
    for k in range(9):
        y = bot - k * (bot - top) / 8
        _text(page, 85, y, str(10 * k), BLACK)
        _text(page, 715, y, str(100 * k), BLACK)
        if 0 < k < 8:
            _line(page, (x0, y), (x1, y), GRID, 0.3)
    for k in range(5):
        x = x0 + k * 150
        _text(page, x, 462, "10:%02d" % (10 * k), BLACK)
        _line(page, (x, top), (x, bot), GRID if 0 < k < 4 else BLACK, 0.5)
    _text(page, x0, 474, "2020-01-01", BLACK)
    _line(page, (x0, top), (x1, top), BLACK)
    _line(page, (x0, bot), (x1, bot), BLACK)

    def y_c(v):
        return bot - v / 800.0 * (bot - top)

    def y_a(v):
        return bot - v / 80.0 * (bot - top)

    xs = np.arange(x0 + 2, x1 - 2, 1.5)
    _pen(page, [(x, y_a(50 + 5 * np.sin(x / 40))) for x in xs], RED)
    _pen(page, [(x, y_c(min(400.0, max(0.0, (x - 200) * 1.2)))) for x in xs],
         OLIVE)
    # the N2 rate: a steady 200 the whole interval
    _pen(page, [(x, y_c(200 + 10 * np.sin(x / 25))) for x in xs], BLACK)
    # numbered event markers ringed in black along the bottom of the plot,
    # a little over the old 10pt glyph limit
    for i, x in enumerate(np.arange(130, 680, 45)):
        sh = page.new_shape()
        sh.draw_oval(fitz.Rect(x, 418, x + 11, 430 + (5 if i % 3 == 0 else 0)))
        sh.finish(color=BLACK, width=0.06, closePath=False)
        sh.commit()
    return doc, page


class EventMarkerRings(unittest.TestCase):
    """#632, #673: the rings are black, so the black series took them."""

    @classmethod
    def setUpClass(cls):
        cls.doc, cls.page = _ifs_page()
        cls.meta, cls.samples, cls.data, cls.info = ifs.extract_page(cls.page)

    def test_the_page_is_an_ifs_chart(self):
        self.assertTrue(ifs.detect(self.page))

    def test_the_n2_rate_holds_its_line(self):
        v = np.asarray(self.data["N2 Standard Rate"], float)
        v = v[np.isfinite(v)]
        self.assertGreater(len(v), 30 * 60)
        self.assertGreater(v.min(), 185.0)
        self.assertLess(v.max(), 215.0)

    def test_the_other_channels_still_read(self):
        self.assertAlmostEqual(np.nanmax(self.data["BH Prop Conc"]), 400.0,
                               delta=8.0)
        self.assertAlmostEqual(np.nanmax(self.data["Tr Press"]), 55.0,
                               delta=1.0)


if __name__ == "__main__":
    unittest.main()
