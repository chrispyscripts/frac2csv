"""Trican treatment charts — readings the page draws and the reader dropped,
or drew where the page has nothing, each on a made-up chart.

Layout A (the POST-FRAC SUMMARY render, Carmine's "Trican-2"):

  #104  a rounded top on a steep climb, ending on a straight drop, is read
        and not blanked as a spike
  #679  the short tail a curve runs on after its shutdown fall, to the right
        edge of the frame, is read
  #779  the same tail when the frame's last column steps back up and the
        fall into the tail is too pale for the mask

Layout B (the "Stage # N" render, "Trican-1"):

  #742  a blend of the red and blue pens where they cross lands in Monitor
        Pressure's colour; it is not Monitor, and the real Monitor trace is
        kept
  #725  Mainline Pressure's fall at shutdown, hidden under the rate's fall,
        and the short tail after it are read

Every chart is synthetic: white image, pens in the template's palette drawn
where the test wants them. The axis OCR is answered exactly, so what is
under test is the tracing.

  python3 -m unittest tests.test_trican_fixes
"""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import trican_charts as tc                                 # noqa: E402

SEC_PER_PX = 6.0


def _pen(img, cols, rows, colour, y0, y1, thick=3):
    """A pen `thick` rows tall through (col, row) points, each column joined
    to the last by a vertical stroke."""
    h = thick // 2
    prev = None
    for c, r in zip(cols, rows):
        lo, hi = r - h, r + h
        if prev is not None:
            lo, hi = min(lo, prev - h), max(hi, prev + h)
        img[max(y0 + 1, lo):min(y1, hi + 1), c] = colour
        prev = r


# ------------------------------------------------------------- layout A

A_IH, A_IW = 480, 900
AX0, AY0, AX1, AY1 = 100, 60, 800, 360          # plot 700 x 300
A_PRESS, A_RATE = 80.0, 10.0
SURFACE, BH, RATE = (255, 0, 0), (116, 0, 0), (0, 116, 191)


def _arow(value, top):
    return int(round(AY1 - (AY1 - AY0) * value / top))


def _a_blank():
    img = np.full((A_IH, A_IW, 3), 255, np.uint8)
    img[AY0, AX0:AX1 + 1] = 0
    img[AY1, AX0:AX1 + 1] = 0
    img[AY0:AY1 + 1, AX0] = 0
    img[AY0:AY1 + 1, AX1] = 0
    return img


def _a_ticks(img, xa, xb, y0, y1, side):
    top = A_PRESS if side == "left" else A_RATE
    return [(top * k / 5.0, _arow(top * k / 5.0, top)) for k in range(6)]


def _a_read(img):
    with mock.patch.object(tc, "time_axis",
                           lambda im, x0, x1, y1: (0.0, SEC_PER_PX / 60.0)), \
            mock.patch.object(tc, "clock_axis", lambda *a: None), \
            mock.patch.object(tc, "_ocr_column", _a_ticks):
        samples, chans, _info = tc.extract_image(img)
    return {c["key"]: np.asarray(c["values"], float) for c in chans}, samples


def _a_at(col):
    """Sample index of an image column (sample 0 is the column after x0)."""
    return int(round((col - AX0) * SEC_PER_PX))


class RoundedTopOnAClimb(unittest.TestCase):
    """#104: the rounded top sat ~56 rows off a median the climb had not
    pulled up, and its pen-thin columns were dropped as a spike."""

    def test_the_top_is_read(self):
        img = _a_blank()
        cols = list(range(AX0 + 1, AX1))
        vals = [30.0] * len(cols)
        k0 = 300
        for k in range(10):                        # the climb, 30 -> 49
            vals[k0 + k] = 30.0 + 2.0 * (k + 1)
        for k, v in enumerate((49.5, 50.0, 50.0, 50.0, 49.5, 49.0)):
            vals[k0 + 10 + k] = v                  # the rounded top
        for k in range(k0 + 16, len(vals)):        # straight down, and on
            vals[k] = 35.0
        _pen(img, cols, [_arow(v, A_PRESS) for v in vals], BH, AY0, AY1)
        _pen(img, cols, [_arow(10.0, A_PRESS)] * len(cols), SURFACE, AY0, AY1)
        got, s = _a_read(img)
        v = got["bh"]
        top = v[_a_at(AX0 + 1 + k0 + 10):_a_at(AX0 + 1 + k0 + 15)]
        self.assertTrue(np.isfinite(top).all(), "a hole across the top")
        self.assertAlmostEqual(float(np.nanmax(v)), 50.0, delta=0.6)


class TailAtTheRightEdge(unittest.TestCase):
    """#679: the curve falls a few columns before the frame and runs on at
    its new level to the frame; those columns were dropped."""

    def test_the_tail_is_read(self):
        img = _a_blank()
        cols = list(range(AX0 + 1, AX1))
        n = len(cols)
        vals = [60.0] * (n - 8) + [40.0, 22.0] + [20.0] * 6
        _pen(img, cols, [_arow(v, A_PRESS) for v in vals], SURFACE, AY0, AY1)
        got, s = _a_read(img)
        v = got["surface"]
        tail = v[_a_at(AX1 - 5):_a_at(AX1 - 1)]
        self.assertTrue(np.isfinite(tail).all(), "the tail is blank")
        self.assertLess(float(np.nanmax(np.abs(tail - 20.0))), 0.6)

    def test_a_stray_past_the_end_is_not_a_tail(self):
        """Two lone columns of ink well past the trace are not read: a tail
        must END on a level of at least three columns."""
        img = _a_blank()
        cols = list(range(AX0 + 1, AX1 - 12))
        _pen(img, cols, [_arow(60.0, A_PRESS)] * len(cols), SURFACE, AY0, AY1)
        img[_arow(20.0, A_PRESS), AX1 - 10] = SURFACE
        img[_arow(30.0, A_PRESS), AX1 - 9] = SURFACE
        got, s = _a_read(img)
        v = got["surface"]
        self.assertGreater(float(np.nanmin(v)), 59.0)


class TailBeforeALastColumnStep(unittest.TestCase):
    """#779: the frame's last column steps back up, so the tail is inside
    the trace, and the fall into it is too pale for the mask."""

    def test_the_tail_is_read(self):
        img = _a_blank()
        cols = list(range(AX0 + 1, AX1 - 9))
        _pen(img, cols, [_arow(60.0, A_PRESS)] * len(cols), BH, AY0, AY1)
        tail = list(range(AX1 - 8, AX1 - 1))       # after two pale columns
        _pen(img, tail, [_arow(20.0, A_PRESS)] * len(tail), BH, AY0, AY1)
        img[_arow(40.0, A_PRESS):_arow(20.0, A_PRESS) + 2, AX1 - 1] = BH
        img[_arow(60.0, A_PRESS) + 2:_arow(20.0, A_PRESS) - 1,
            AX1 - 10:AX1 - 8] = (235, 205, 205)    # the pale fall
        _pen(img, list(range(AX0 + 1, AX1)),
             [_arow(5.0, A_PRESS)] * (AX1 - AX0 - 1), SURFACE, AY0, AY1)
        got, s = _a_read(img)
        v = got["bh"]
        mid = v[_a_at(AX1 - 7):_a_at(AX1 - 3)]
        self.assertTrue(np.isfinite(mid).all(), "the tail is blank")
        self.assertLess(float(np.nanmax(np.abs(mid - 20.0))), 0.6)


# ------------------------------------------------------------- layout B

B_IH, B_IW = 500, 900
BX0, BY0, BX1, BY1 = 59, 9, 791, 418
B_PRESS, B_RATE = 70.0, 14.0
MAIN = (255, 0, 0)
MONITOR = (189, 153, 153)
WHRATE = (78, 173, 228)
DHCONC = (199, 204, 51)
BLEND = (162, 123, 152)        # what the red and blue pens make where they cross


def _brow(value, top):
    return int(round(BY1 - (BY1 - BY0) * value / top))


def _b_read(img):
    rows = [BY0, BY1]
    pts = {"press": [(B_PRESS * k / 5.0, _brow(B_PRESS * k / 5.0, B_PRESS))
                     for k in range(6)],
           "rate": [(B_RATE * k / 7.0, _brow(B_RATE * k / 7.0, B_RATE))
                    for k in range(8)]}
    with mock.patch.object(tc, "b_box",
                           lambda im: (BX0, BY0, BX1, BY1, rows)), \
            mock.patch.object(tc, "b_time_axis",
                              lambda *a, **k: (36000.0 - BX0 * SEC_PER_PX,
                                               SEC_PER_PX)), \
            mock.patch.object(tc, "b_tick_points", lambda *a: pts):
        samples, chans, _info = tc.extract_image_b(img)
    return {c["key"]: np.asarray(c["values"], float) for c in chans}, samples


def _b_at(col):
    return int(round((col - BX0 - 1) * SEC_PER_PX))


def _b_blank():
    return np.full((B_IH, B_IW, 3), 255, np.uint8)


class BlendIsNotMonitor(unittest.TestCase):
    """#742: where the red Mainline crosses the blue WH Slurry Rate the
    anti-aliased overlap lands within Monitor's colour radius."""

    def _chart(self, monitor_up=False):
        img = _b_blank()
        cols = list(range(BX0 + 1, BX1))
        n = len(cols)
        # rate climbs through the mainline at plot column ~300
        rvals = [2.0] * 290 + [2.0 + 0.6 * k for k in range(15)] + \
            [11.0] * (n - 305)
        mvals = [45.0] * n
        # Monitor at zero on the floor, under DH Prop Conc at zero: it shows
        # a row above the conc pen in some stretches and not at all around
        # the crossing, where the blend is then the only "Monitor" ink
        for a, b in ((0, 220), (420, n)):
            _pen(img, cols[a:b], [BY1 - 3] * (b - a), MONITOR, BY0, BY1)
        if monitor_up:
            # a real Monitor excursion, core-coloured
            up = list(range(BX0 + 500, BX0 + 620))
            _pen(img, up, [_brow(30.0, B_PRESS)] * len(up), MONITOR, BY0, BY1)
            img[_brow(30.0, B_PRESS):BY1 - 2, BX0 + 500] = MONITOR
            img[_brow(30.0, B_PRESS):BY1 - 2, BX0 + 619] = MONITOR
        _pen(img, cols, [_brow(m, B_PRESS) for m in mvals], MAIN, BY0, BY1)
        _pen(img, cols, [_brow(r, B_RATE) for r in rvals], WHRATE, BY0, BY1)
        _pen(img, cols, [BY1 - 1] * n, DHCONC, BY0, BY1, thick=1)
        # the crossing's blend: a short vertical stroke and a few dots
        x = BX0 + 1 + 296
        img[_brow(46.0, B_PRESS):_brow(38.0, B_PRESS), x] = BLEND
        for k, v in enumerate((40.0, 42.0, 44.0)):
            img[_brow(v, B_PRESS), x - 6 + 3 * k] = BLEND
        return img

    def test_the_blend_is_not_read(self):
        got, s = _b_read(self._chart())
        v = got["monitor"]
        self.assertLess(float(np.nanmax(v)), 1.5)

    def test_a_real_monitor_excursion_stays(self):
        got, s = _b_read(self._chart(monitor_up=True))
        v = got["monitor"]
        mid = v[_b_at(BX0 + 520):_b_at(BX0 + 600)]
        self.assertTrue(np.isfinite(mid).all())
        self.assertLess(float(np.nanmax(np.abs(mid - 30.0))), 1.0)


class MainlineTailAfterShutdown(unittest.TestCase):
    """#725: Mainline falls under the WH Slurry Rate's own fall and runs on
    for a few columns before the curves end; the tail was dropped."""

    def test_the_tail_is_read(self):
        img = _b_blank()
        end = BX0 + 1 + 650
        cols = list(range(BX0 + 1, end))
        n = len(cols)
        mvals = [52.0] * n
        _pen(img, cols, [_brow(m, B_PRESS) for m in mvals], MAIN, BY0, BY1)
        tail = list(range(end + 2, end + 8))
        _pen(img, tail, [_brow(16.0, B_PRESS)] * len(tail), MAIN, BY0, BY1)
        # the rate falls over the mainline's fall, two columns wide
        rcols = list(range(BX0 + 1, end))
        _pen(img, rcols, [_brow(10.5, B_RATE)] * len(rcols), WHRATE, BY0, BY1)
        img[_brow(10.5, B_RATE):BY1, end:end + 2] = WHRATE
        got, s = _b_read(img)
        v = got["mainline"]
        t = v[_b_at(end + 3):_b_at(end + 7)]
        self.assertTrue(np.isfinite(t).all(), "the tail is blank")
        self.assertLess(float(np.nanmax(np.abs(t - 16.0))), 1.0)


if __name__ == "__main__":
    unittest.main()
