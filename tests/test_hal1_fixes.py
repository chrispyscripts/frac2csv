"""Halliburton treatment plot (hal1) — five readings the page draws and the
reader dropped or bent, each on a made-up chart.

Every chart here is synthetic: a white image, a black frame, and pens in the
template's colour families drawn where the test wants them. The two OCR steps
(the time axis and the three tick ladders) are replaced by exact answers, so
what is under test is the tracing alone.

  #715  the chocolate Slurry Prop Conc pen on the ORANGE side of
        auto_raster's red/orange cut is still Slurry Prop Conc
  #107  the flat top of a narrow pressure test is read, not blanked as a
        spike
  #108  a one-pixel dot left where a grey rule crosses the pressure pen is
        not a reading
  #72   a thin spike at the end of a stage reaches its own top
  #73   Slurry Rate at zero under the concentration pens through the pad is
        zero, not blank

  python3 -m unittest tests.test_hal1_fixes
"""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import auto_raster as ar                                   # noqa: E402
import hal1                                                # noqa: E402

# image and plot frame
IH, IW = 600, 900
X0, Y0, X1, Y1 = 100, 50, 800, 550           # plot is 700 x 500
SEC_PER_PX = 6.0

CRIMSON = (200, 20, 60)        # Treating Pressure: red family, b >= g
CHOC_RED = (180, 80, 60)       # chocolate inside the red family (g - b = 20)
CHOC_ORANGE = (200, 110, 40)   # chocolate past the cut (g - b = 70)
PURPLE = (150, 50, 200)        # BH Prop Conc: magenta family
GREEN = (40, 180, 60)          # Slurry Rate

AXES = {"press": 100.0, "conc": 1500.0, "rate": 25.0}


def _row(value, top):
    """The image row a value sits on, against a 0..top axis on the frame."""
    return int(round(Y1 - (Y1 - Y0) * value / top))


def _blank():
    img = np.full((IH, IW, 3), 255, np.uint8)
    img[Y0, X0:X1 + 1] = 0
    img[Y1, X0:X1 + 1] = 0
    img[Y0:Y1 + 1, X0] = 0
    img[Y0:Y1 + 1, X1] = 0
    return img


def _pen(img, cols, rows, colour, thick=3):
    """A pen `thick` rows tall through (col, row) points, each column joined
    to the last by a vertical stroke so the line is connected."""
    h = thick // 2
    prev = None
    for c, r in zip(cols, rows):
        lo, hi = r - h, r + h
        if prev is not None:
            lo, hi = min(lo, prev - h), max(hi, prev + h)
        img[max(Y0 + 1, lo):min(Y1, hi + 1), c] = colour
        prev = r


def _ticks(img, xa, xb, y0, y1):
    """Stand-in for the tick-ladder OCR: six exact ticks per axis, picked by
    which strip hal1 asks for."""
    axis = "rate" if xa == 0 else ("conc" if xa < X1 else "press")
    top = AXES[axis]
    return [(top * k / 5.0, _row(top * k / 5.0, top), True) for k in range(6)]


def _read(img):
    """hal1.extract_image with the OCR answered -> {label: (samples, values)}."""
    with mock.patch.object(ar, "time_calibration_ex",
                           lambda im, x0, x1, y1: (0.0, SEC_PER_PX, "elapsed")), \
            mock.patch.object(hal1, "_ocr_column", _ticks), \
            mock.patch.object(hal1, "axis_caption_date", lambda *a: None):
        samples, chans, _info = hal1.extract_image(img)
    return {c["label"]: np.asarray(c["values"], float) for c in chans}, samples


def _at(samples, col):
    """Sample index of an image column."""
    return int(round((col - X0) * SEC_PER_PX))


class ChocolateOnTheOrangeSide(unittest.TestCase):
    """#715: on a washed-out page the chocolate pen lands in auto_raster's
    ORANGE family and Slurry Prop Conc came out in fragments."""

    def test_the_whole_pen_is_read(self):
        img = _blank()
        cols = np.arange(X0 + 100, X0 + 600)
        vals = np.linspace(20, 300, len(cols))
        _pen(img, cols, [_row(v, 1500) for v in vals], CHOC_ORANGE)
        # a little crimson so the red family exists on the page
        _pen(img, np.arange(X0 + 1, X1), [_row(40, 100)] * (X1 - X0 - 1),
             CRIMSON)
        got, s = _read(img)
        self.assertIn("Slurry Prop Conc", got)
        v = got["Slurry Prop Conc"]
        span = v[_at(s, X0 + 110):_at(s, X0 + 590)]
        self.assertGreater(np.isfinite(span).mean(), 0.95)
        self.assertAlmostEqual(np.nanmax(v), 300, delta=8)

    def test_red_side_chocolate_still_reads(self):
        img = _blank()
        cols = np.arange(X0 + 100, X0 + 600)
        _pen(img, cols, [_row(250, 1500)] * len(cols), CHOC_RED)
        _pen(img, np.arange(X0 + 1, X1), [_row(40, 100)] * (X1 - X0 - 1),
             CRIMSON)
        got, _s = _read(img)
        self.assertAlmostEqual(np.nanmax(got["Slurry Prop Conc"]), 250, delta=5)


class PressureTestTop(unittest.TestCase):
    """#107: the flat top of a narrow pressure test was blanked by the spike
    guard, leaving a hole wider than resample bridges across the peak."""

    def test_the_top_is_read(self):
        img = _blank()
        cols = list(range(X0 + 1, X1))
        rows = [_row(2, 100)] * len(cols)
        top, base = _row(69, 100), _row(2, 100)
        start = X0 + 200 - (X0 + 1)
        climb = [base - (base - top) * k // 4 for k in range(1, 5)]
        seq = climb + [top] * 8 + climb[::-1]
        rows[start:start + len(seq)] = seq
        _pen(img, cols, rows, CRIMSON)
        got, s = _read(img)
        v = got["Treating Pressure"]
        flat = v[_at(s, X0 + 204):_at(s, X0 + 211)]
        self.assertTrue(np.isfinite(flat).all(), "a hole across the top")
        self.assertAlmostEqual(float(np.nanmax(v)), 69, delta=1.0)


class DotOnAGreyRule(unittest.TestCase):
    """#108: a grey rule blends the pressure pen out of its family for one
    column, and the one stray pixel left there was read as a dip."""

    def test_the_dot_is_not_a_reading(self):
        img = _blank()
        cols = np.arange(X0 + 1, X1)
        _pen(img, cols, [_row(20, 100)] * len(cols), CRIMSON)
        rule = X0 + 300
        img[Y0 + 1:Y1, rule] = (200, 200, 200)
        img[_row(20, 100) + 11, rule] = CRIMSON
        got, s = _read(img)
        v = got["Treating Pressure"]
        near = v[_at(s, rule - 3):_at(s, rule + 3)]
        self.assertTrue(np.isfinite(near).all())
        self.assertLess(float(np.nanmax(np.abs(near - 20))), 0.5)


class EndOfStageSpike(unittest.TestCase):
    """#72: a two-column spike from the plateau straight down to zero is one
    run per column, read at its foot, and the spike top was lost."""

    def test_the_spike_top_is_read(self):
        img = _blank()
        cols = list(range(X0 + 1, X0 + 600))
        rows = [_row(400, 1500)] * len(cols)
        _pen(img, cols, rows, PURPLE)
        tip, floor = _row(480, 1500), Y1 - 2
        for c in (X0 + 600, X0 + 601):
            img[tip:floor + 1, c] = PURPLE
        _pen(img, list(range(X0 + 602, X1)), [floor] * (X1 - X0 - 602), PURPLE)
        _pen(img, list(range(X0 + 1, X1)), [_row(60, 100)] * (X1 - X0 - 1),
             CRIMSON)
        got, _s = _read(img)
        v = got["BH Prop Conc"]
        self.assertAlmostEqual(float(np.nanmax(v)), 480, delta=8)

    def test_a_steady_climb_gains_no_tips(self):
        """Every column of a steep climb reaches higher than the last; none
        of them is a turn, and the climb reads no higher than its top."""
        img = _blank()
        cols = list(range(X0 + 1, X1))
        rows = [_row(2, 100)] * len(cols)
        start = 300
        for k in range(6):
            rows[start + k] = _row(2 + 3 * (k + 1), 100)
        for k in range(start + 6, len(rows)):
            rows[k] = _row(20, 100)
        _pen(img, cols, rows, CRIMSON)
        got, s = _read(img)
        v = got["Treating Pressure"]
        self.assertLessEqual(float(np.nanmax(v)), 20.5)


class RateUnderTheConcPens(unittest.TestCase):
    """#73/#107: through the pad the rate pen is at zero on the floor and the
    concentration pens are drawn over it; it exported blank there."""

    def test_the_pad_reads_zero(self):
        img = _blank()
        floor = Y1 - 2
        # the rate climbs out of the floor at X0+300; before that it is under
        # the conc pens and not in the picture
        rcols = list(range(X0 + 300, X1))
        rrows = [floor] * 3 + [_row(min(12, 1 + k * 0.5), 25)
                               for k in range(len(rcols) - 3)]
        _pen(img, rcols, rrows, GREEN)
        # BH Prop Conc at zero across the whole chart, painted over the rate
        _pen(img, list(range(X0 + 50, X1)), [floor] * (X1 - X0 - 50), PURPLE)
        # a pressure pen so the page has its usual families
        _pen(img, list(range(X0 + 1, X1)), [_row(30, 100)] * (X1 - X0 - 1),
             CRIMSON)
        got, s = _read(img)
        v = got["Slurry Rate"]
        pad = v[_at(s, X0 + 60):_at(s, X0 + 290)]
        self.assertGreater(np.isfinite(pad).mean(), 0.95)
        self.assertLess(float(np.nanmax(np.abs(pad))), 0.3)


if __name__ == "__main__":
    unittest.main()
