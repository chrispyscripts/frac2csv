"""Curves drawn as filled outlines, on made-up pages.

Some filings reach the regulator with every curve turned from a stroke into
the filled outline of that stroke, and every legend key into a thin filled
bar. Nothing is stroked but the grid, so the chart reader saw no curve at all
and called each chart "raster" (two 2024 MView books, about 56 charts
each, exported nothing).

  python3 -m unittest tests.test_outlined_curves
"""
import os
import sys
import unittest

import fitz
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import frac_core as fc                                       # noqa: E402

FRAME = fitz.Rect(40, 200, 560, 600)
BLUE = (0.0, 0.0, 1.0)
HALF = 0.42                      # half the pen: an 0.84pt line


def _dense(pts, step=0.12):
    """A polyline cut into steps the size of the device grid."""
    out = [pts[0]]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        n = max(1, int(np.hypot(x1 - x0, y1 - y0) / step))
        for k in range(1, n + 1):
            out.append((x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n))
    return out


def _outline_of_steps(levels):
    """The filled outline of a pen drawn along a staircase.

    `levels` is [(x_from, x_to, y)]: flat runs joined by verticals. Out
    along the top edge of the pen, back along the bottom edge.
    """
    top, bot = [], []
    for i, (xa, xb, y) in enumerate(levels):
        up = i + 1 < len(levels) and levels[i + 1][2] < y
        # where the vertical to the next level stands, each edge turns at
        # its own side of it
        xt = xb + (-HALF if up else HALF) if i + 1 < len(levels) else xb
        xbt = xb + (HALF if up else -HALF) if i + 1 < len(levels) else xb
        top += [(xa if not top else top[-1][0], y - HALF), (xt, y - HALF)]
        bot += [(xa if not bot else bot[-1][0], y + HALF), (xbt, y + HALF)]
    ring = _dense(top) + _dense(bot[::-1])
    return ring


def _page(stroked_curve=False):
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((60, 150), "Example Energy Test Pad 1 Surface", fontsize=12)
    pg.draw_rect(FRAME, color=(0.5, 0.5, 0.5), width=0.6)
    # the key: a thin filled bar, its label just after it
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(60, 170, 81, 172))
    sh.finish(color=None, fill=BLUE)
    sh.commit()
    pg.insert_text((84, 174), "Treating Pressure (MPa)", fontsize=8, color=BLUE)
    # the curve: 10 from x 40 to 200, up to 50 until 380, down to 20 to 560
    ring = _outline_of_steps([(FRAME.x0, 200, 560), (200, 380, 400),
                              (380, FRAME.x1, 520)])
    sh = pg.new_shape()
    sh.draw_polyline([fitz.Point(*p) for p in ring])
    sh.finish(color=None, fill=BLUE, closePath=True)
    sh.commit()
    if stroked_curve:
        pg.draw_polyline([fitz.Point(*p) for p in _dense([(40, 300), (560, 300)], 5)],
                         color=(1, 0, 0), width=1)
    return doc


class OutlinedCurve(unittest.TestCase):

    def test_the_curve_is_found_and_the_page_is_vector(self):
        doc = _page()
        self.assertEqual(fc.page_kind(doc[0]), "vector")

    def test_the_key_bar_is_read_as_its_legend_key(self):
        doc = _page()
        mapping, _blocks = fc.detect_legend(doc[0])
        self.assertEqual(mapping, {BLUE: ("Tr Press", "pressure")})

    def test_the_line_down_the_middle_of_the_pen(self):
        doc = _page()
        pts = fc._collect_points(doc[0], FRAME, {BLUE: ("Tr Press", "pressure")},
                                 orient="x")[BLUE]
        flat1 = pts[(pts[:, 0] > 45) & (pts[:, 0] < 195)]
        flat2 = pts[(pts[:, 0] > 205) & (pts[:, 0] < 375)]
        flat3 = pts[(pts[:, 0] > 385) & (pts[:, 0] < 555)]
        for run, y in ((flat1, 560), (flat2, 400), (flat3, 520)):
            self.assertGreater(len(run), 100)
            self.assertLess(np.max(np.abs(run[:, 1] - y)), 0.05)

    def test_a_step_keeps_its_arriving_and_leaving_levels(self):
        # sampled the way extract_page samples, the runs either side of each
        # step stay flat: the vertical is not smeared into a ramp
        doc = _page()
        pts = fc._collect_points(doc[0], FRAME, {BLUE: ("Tr Press", "pressure")},
                                 orient="x")[BLUE]
        t = (pts[:, 0] - FRAME.x0) / FRAME.width * 100.0
        v = (FRAME.y1 - pts[:, 1]) / FRAME.height * 100.0
        order = np.argsort(t, kind="stable")
        grid = np.arange(0, 100, 0.05)
        out = fc._resample(t[order], v[order], grid)
        at = lambda x: float(out[int(round(x / 0.05))])
        self.assertAlmostEqual(at(30.0), 10.0, delta=0.1)
        self.assertAlmostEqual(at(30.6), 10.0, delta=0.1)   # just before the step
        self.assertAlmostEqual(at(31.0), 50.0, delta=0.1)   # just after it
        self.assertAlmostEqual(at(60.0), 50.0, delta=0.1)
        self.assertAlmostEqual(at(66.0), 20.0, delta=0.1)

    def test_a_page_that_strokes_its_curves_is_handed_what_it_always_was(self):
        doc = _page(stroked_curve=True)
        self.assertEqual(fc._fill_strokes(doc[0].get_drawings()), [])
        self.assertEqual(len(fc._drawings(doc[0])), len(doc[0].get_drawings()))

    def test_glyph_sized_fills_are_not_curves(self):
        doc = fitz.open()
        pg = doc.new_page(width=612, height=792)
        sh = pg.new_shape()
        # a letter's outline: plenty of points, but a few points across
        ring = [(100 + 4 * np.cos(a), 100 + 4 * np.sin(a))
                for a in np.linspace(0, 2 * np.pi, 160)]
        sh.draw_polyline([fitz.Point(*p) for p in ring])
        sh.finish(color=None, fill=(0, 0, 0), closePath=True)
        sh.commit()
        self.assertEqual(fc._fill_strokes(pg.get_drawings()), [])


class KeyAndCurveOrNeither(unittest.TestCase):
    """Thin filled bars are table rules as often as legend keys, and big
    filled shapes are logos: only a bar and an outline of one colour count."""

    def test_a_bar_with_no_curve_of_its_colour_is_not_a_key(self):
        doc = _page()
        ds = [d for d in doc[0].get_drawings()
              if not (d.get("type") == "f" and len(d["items"]) > 1)]
        self.assertEqual(fc._fill_strokes(ds), [])

    def test_an_outline_with_no_key_of_its_colour_is_not_a_curve(self):
        doc = _page()
        ds = [d for d in doc[0].get_drawings()
              if not (d.get("type") == "f" and len(d["items"]) == 1)]
        self.assertEqual(fc._fill_strokes(ds), [])


class CentreLine(unittest.TestCase):

    def test_a_sloped_pen_is_followed_too(self):
        # a straight pen rising one point in two, outlined
        n = np.hypot(1, 2)
        nx, ny = -1 / n * HALF, -2 / n * HALF       # unit normal * half pen
        a = np.array([(x, 500 - x / 2) for x in np.arange(100, 300, 0.12)])
        top = a + [nx * -1, ny * -1]
        bot = a - [nx * -1, ny * -1]
        ring = np.vstack([top, bot[::-1]])
        mid = fc._centreline(ring, 0)
        want = 500 - mid[:, 0] / 2
        self.assertLess(np.max(np.abs(mid[:, 1] - want)), 0.05)
        self.assertTrue(np.all(np.diff(mid[:, 0]) >= -1e-9))


if __name__ == "__main__":
    unittest.main()
