"""Liberty chart reader (lib1) — the still-open flags of the 2026-12-06 review.

Every page here is MADE UP: a small Liberty-style landscape chart drawn with
PyMuPDF in the test itself, with invented labels and curves. Each case pins
one defect Carmine reported, reproduced on a sheet that has only that defect.

  * curve ink taken for a gridline — a flat curve, or a pressure falling
    straight down at shut-in, is one thin stroke a hundred points long, and
    the gridline tests counted it. On the value axis it collapsed the label
    snap and every axis read a few percent off (#523, #571, #844); on the
    time axis it broke the frame-edge fit and every channel ended minutes
    early (#677).
  * a stacked label row a whole text line off its gridline, past the
    per-label snap tolerance (#523's third row).
  * two plots on one sheet, each with its own clock (#685).
  * a legend swatch drawn just above the frame, read as curve (#685).
  * a one-sample dropout hidden under a later curve's identical dropout
    (#544).

  python3 -m unittest tests.test_liberty_fixes
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz                                                # noqa: E402
import lib1                                                # noqa: E402

RED = (1, 0, 0)
BLUE = (0, 0, 1)
MAGENTA = (1, 0, 1)
GREY = (0.5, 0.5, 0.5)
RULE = (0.87, 0.87, 0.87)
BLACK = (0, 0, 0)


def _text(page, cx, cy, s, color, size=8):
    """Write `s` so its span's bbox is CENTRED on (cx, cy)."""
    w = fitz.get_text_length(s, fontsize=size)
    page.insert_text((cx - w / 2, cy + 0.388 * size), s, fontsize=size,
                     color=color)


def _line(page, p0, p1, color, width):
    sh = page.new_shape()
    sh.draw_line(p0, p1)
    sh.finish(color=color, width=width, closePath=False)
    sh.commit()


def _pen(page, pts, color, width=1.7):
    sh = page.new_shape()
    sh.draw_polyline(pts)
    sh.finish(color=color, width=width, closePath=False)
    sh.commit()


def _clock(sec):
    sec = int(round(sec)) % 86400
    return "%02d:%02d" % (sec // 3600, sec % 3600 // 60)


class Plot:
    """One made-up plot: frame x0..x1 (time) by top..bot (value)."""

    def __init__(self, page, top, bot, t0, minutes=60, x0=100.0, x1=700.0,
                 minor=30.0, label_inset=12.0):
        self.page, self.top, self.bot = page, top, bot
        self.t0, self.secs, self.x0, self.x1 = t0, minutes * 60, x0, x1
        # value gridlines: the frame's top edge in black, the rest grey; the
        # bottom edge is drawn by no gridline (Liberty does not draw it twice)
        _line(page, (x0, top), (x1, top), BLACK, 1.06)
        y = top + minor
        while y < bot - 1:
            _line(page, (x0, y), (x1, y), RULE, 0.06)
            y += minor
        # time gridlines run the full height of the plot
        _line(page, (x0, top), (x0, bot), BLACK, 2.5)
        _line(page, (x1, top), (x1, bot), BLACK, 2.5)
        x = x0 + 60
        while x < x1 - 1:
            _line(page, (x, top), (x, bot), RULE, 0.06)
            x += 60
        # clock + date under the frame; the outer two inset, as printed
        for frac, cx in ((0.0, x0 + label_inset), (0.5, (x0 + x1) / 2),
                         (1.0, x1 - label_inset)):
            _text(page, cx, bot + 14, "2020/01/01", BLACK)
            _text(page, cx, bot + 24, _clock(t0 + frac * self.secs), BLACK)

    def x(self, sec):
        return self.x0 + sec / self.secs * (self.x1 - self.x0)

    def y(self, v, vmax):
        return self.bot - v / vmax * (self.bot - self.top)

    def ladder(self, color, vmax, step, offset=0.0, cx=80.0):
        v = 0.0
        while v <= vmax + 1e-9:
            _text(self.page, cx, self.y(v, vmax) + offset, "%g" % v, color)
            v += step

    def curve(self, color, vmax, fn, dx=2.0, width=1.7):
        pts, x = [], self.x0
        while x <= self.x1 - 4:
            sec = (x - self.x0) / (self.x1 - self.x0) * self.secs
            pts.append((x, self.y(fn(sec), vmax)))
            x += dx
        _pen(self.page, pts, color, width)
        return pts


def _sheet():
    doc = fitz.open()
    page = doc.new_page(width=792, height=612)
    _text(page, 396, 20, "Liberty Energy", BLACK, 10)
    _text(page, 396, 40, "Made Up Pad - Stage 7", BLACK, 12)
    return doc, page


def _tp(sec):
    """A treating pressure: 0 for five minutes, up to 60 by fifteen, held."""
    m = sec / 60
    if m < 5:
        return 0.0
    if m < 15:
        return (m - 5) * 6.0
    if m < 50:
        return 60.0
    return 20.0


def _tp_held(sec):
    """_tp, but held at 60 to the end of the stage."""
    return min(_tp(sec), 60.0) if sec < 15 * 60 else 60.0


def _read(page):
    meta, samples, data, units = lib1.extract_page(page)
    return meta, np.asarray(samples, float), \
        {k: np.asarray(v, float) for k, v in data.items()}


def _at(meta, samples, series, clock_sec):
    """The reading at a clock time (seconds of day)."""
    h, m, s = (int(x) for x in meta.start_time.split(":"))
    i = int(np.argmin(np.abs(samples + h * 3600 + m * 60 + s - clock_sec)))
    return series[i]


T0 = 10 * 3600


class CurveInkIsNotAGridline(unittest.TestCase):
    """#523, #571, #844: a flat curve sat 6pt from a real gridline.

    The snap tolerance is 45% of the SMALLEST gridline gap, so the fake line
    took it from 13.5pt to 2.7pt; the ladder's labels, printed 11pt above
    their lines, were then fitted where they sit and every reading came out
    11pt (3.7 MPa) low.
    """

    def setUp(self):
        self.doc, page = _sheet()
        plot = Plot(page, 150, 450, T0)
        _text(page, 200, 120, "Treating Pressure (MPa)", RED)
        plot.ladder(RED, 100, 20, offset=-11)
        plot.curve(RED, 100, _tp)
        # an unlabelled grey curve holding one value the whole stage, 6pt
        # under the first interior gridline
        _pen(page, [(plot.x0 + 20 + 5 * i, 186.0) for i in range(110)], GREY)
        self.page = page

    def test_the_page_is_a_liberty_chart(self):
        self.assertTrue(lib1.detect(self.page))

    def test_the_axis_reads_where_the_page_draws_it(self):
        meta, samples, data = _read(self.page)
        tp = data["Treating Pressure"]
        self.assertAlmostEqual(np.nanmax(tp), 60.0, delta=0.6)
        self.assertAlmostEqual(_at(meta, samples, tp, T0 + 30 * 60), 60.0,
                               delta=0.6)
        self.assertLess(np.nanmin(tp), 0.6)


class AStackedRowSnapsAsOne(unittest.TestCase):
    """#523's third label row: 14.4pt below its lines on a 30pt grid.

    That is past the 13.5pt a single label may be snapped, and short of the
    15pt at which it would be nearer the next line. Every label of the row is
    the same distance off, which is what says they are a row off their lines
    and not labels belonging somewhere else.
    """

    def setUp(self):
        self.doc, page = _sheet()
        plot = Plot(page, 150, 450, T0)
        _text(page, 200, 120, "Treating Pressure (MPa)", RED)
        plot.ladder(RED, 100, 20, offset=14.4)
        plot.curve(RED, 100, _tp)
        self.page = page

    def test_the_row_is_read_on_its_lines(self):
        meta, samples, data = _read(self.page)
        self.assertEqual(meta.axes["Treating Pressure"], (0.0, 100.0))
        tp = data["Treating Pressure"]
        self.assertAlmostEqual(np.nanmax(tp), 60.0, delta=0.6)

    def test_the_helper_alone(self):
        grid = [150.0 + 30 * k for k in range(11)]
        row = [(100 - 20 * k, 150.0 + 60 * k + 14.4) for k in range(6)]
        self.assertEqual([x for _v, x in lib1._snap_ladder(row, grid, 13.5)],
                         [150.0 + 60 * k for k in range(6)])
        # a row that sits HALF a step off agrees with nothing and stays put
        half = [(100 - 20 * k, 150.0 + 60 * k + (15.2 if k % 2 else -15.2))
                for k in range(6)]
        self.assertEqual(lib1._snap_ladder(half, grid, 13.5), half)


class ShutInIsNotATimeGridline(unittest.TestCase):
    """#677: the pressure's fall at shut-in is a straight vertical stroke.

    Drawn as its own path, as the template splits long curves, it passed for
    a time gridline 8pt inside the frame's far edge. The last clock label
    (inset 12pt from that edge) then matched the curve instead of the edge,
    the frame-edge calibration was refused, and the fallback ran the clock
    3% fast — every channel ended minutes before the page's curves do.
    """

    def setUp(self):
        self.doc, page = _sheet()
        plot = Plot(page, 150, 450, T0)
        _text(page, 200, 120, "Treating Pressure (MPa)", RED)
        plot.ladder(RED, 100, 20)
        x_drop = plot.x1 - 20
        head = [(x, plot.y(_tp_held((x - plot.x0) * 6.0), 100))
                for x in np.arange(plot.x0, x_drop + 0.1, 2.0)]
        head[-1] = (x_drop, plot.y(60, 100))
        _pen(page, head, RED)
        _pen(page, [(x_drop, y) for y in np.linspace(plot.y(60, 100),
                                                      plot.y(5, 100), 12)],
             RED)
        _pen(page, [(x, plot.y(5, 100)) for x in np.arange(x_drop, plot.x1 - 4, 2.0)],
             RED)
        self.page, self.plot = page, plot

    def test_the_clock_runs_at_the_frames_rate(self):
        meta, samples, data = _read(self.page)
        self.assertAlmostEqual(abs(meta.geom["tb"]), 6.0, delta=0.02)
        self.assertEqual(meta.start_time, "10:00:00")

    def test_the_fall_is_where_the_page_draws_it(self):
        meta, samples, data = _read(self.page)
        tp = data["Treating Pressure"]
        # the stroke stands at 58 of 60 minutes
        self.assertGreater(_at(meta, samples, tp, T0 + 57 * 60 + 30), 55.0)
        self.assertLess(_at(meta, samples, tp, T0 + 58 * 60 + 30), 6.0)


class TwoPlotsTwoClocks(unittest.TestCase):
    """#685: the chemicals plot under the treatment plot runs its own clock.

    Same label positions, different times — read as one axis, every curve on
    the page landed between the two.
    """

    def setUp(self):
        self.doc, page = _sheet()
        top = Plot(page, 90, 240, T0)                     # 10:00 .. 11:00
        low = Plot(page, 320, 470, T0 + 20 * 60)          # 10:20 .. 11:20
        _text(page, 200, 66, "Treating Pressure (MPa)", RED)
        _text(page, 200, 300, "Made Up Conc (L/m3)", BLUE)
        top.ladder(RED, 100, 20)
        low.ladder(BLUE, 5, 1)
        top.curve(RED, 100, lambda s: 20.0 if s < 15 * 60 else 60.0)
        low.curve(BLUE, 5, lambda s: 1.0 if s < 20 * 60 else 3.0)
        self.page = page

    def _step(self, meta, samples, v, level):
        h, m, s = (int(x) for x in meta.start_time.split(":"))
        i = int(np.argmax(np.nan_to_num(v, nan=-1) > level))
        return h * 3600 + m * 60 + s + samples[i]

    def test_each_plot_keeps_its_own_clock(self):
        meta, samples, data = _read(self.page)
        self.assertEqual(meta.start_time, "10:00:00")
        self.assertAlmostEqual(
            self._step(meta, samples, data["Treating Pressure"], 40.0),
            T0 + 15 * 60, delta=30)
        self.assertAlmostEqual(
            self._step(meta, samples, data["Made Up Conc"], 2.0),
            T0 + 40 * 60, delta=30)

    def test_the_window_covers_both_plots(self):
        meta, samples, data = _read(self.page)
        conc = data["Made Up Conc"]
        self.assertGreater(np.isfinite(conc).sum(), 55 * 60)


class TheLegendSwatchIsNotCurve(unittest.TestCase):
    """#685: a dashed legend swatch drawn just above the frame.

    The ink bound is ten points past the outermost tick of ANY colour, and a
    stacked top label sits above the frame, so the swatch fell inside it and
    was read as the series pinned to its axis maximum.
    """

    def setUp(self):
        self.doc, page = _sheet()
        plot = Plot(page, 150, 450, T0)
        _text(page, 260, 130, "Treating Pressure (MPa)", RED)
        plot.ladder(RED, 100, 20, offset=-11)
        plot.curve(RED, 100, lambda s: 40.0 if s > 300 else 0.0)
        sh = page.new_shape()
        for i in range(6):
            sh.draw_line((150 + 6 * i, 135), (153 + 6 * i, 135))
        sh.finish(color=RED, width=1.0, closePath=False)
        sh.commit()
        self.page = page

    def test_the_series_tops_out_where_its_curve_does(self):
        meta, samples, data = _read(self.page)
        self.assertAlmostEqual(np.nanmax(data["Treating Pressure"]), 40.0,
                               delta=0.6)


class APaintedOverDropout(unittest.TestCase):
    """#544: both pressures drop to zero for one sample at the same instant.

    The later curve's drop lies exactly on the earlier one's, so the page
    shows one magenta stroke and the red dip under it is invisible. A red
    dip the page leaves in view is kept.
    """

    def setUp(self):
        self.doc, page = _sheet()
        plot = Plot(page, 150, 450, T0)
        _text(page, 200, 120, "Treating Pressure (MPa)", RED)
        plot.ladder(RED, 100, 20)
        self.x_hidden, self.x_seen = 300.0, 500.0
        # one vertex a point, as the template samples
        red = [(x, plot.y(50, 100)) for x in np.arange(plot.x0, plot.x1 - 4, 1.0)]
        mag = [(x, plot.y(90, 100)) for x in np.arange(plot.x0, plot.x1 - 4, 1.0)]
        for pts in (red, mag):
            pts[int(self.x_hidden - plot.x0)] = (self.x_hidden, plot.bot)
        red[int(self.x_seen - plot.x0)] = (self.x_seen, plot.bot)
        _pen(page, red, RED)
        _pen(page, mag, MAGENTA)          # painted after the red, on top
        self.page, self.plot = page, plot

    def test_the_hidden_dip_is_not_read(self):
        meta, samples, data = _read(self.page)
        tp = data["Treating Pressure"]
        sec = (self.x_hidden - self.plot.x0) * 6.0
        near = tp[(samples >= sec - 20) & (samples <= sec + 20)]
        self.assertGreater(np.nanmin(near), 45.0)

    def test_a_dip_in_plain_view_is_kept(self):
        meta, samples, data = _read(self.page)
        tp = data["Treating Pressure"]
        sec = (self.x_seen - self.plot.x0) * 6.0
        near = tp[(samples >= sec - 20) & (samples <= sec + 20)]
        self.assertLess(np.nanmin(near), 5.0)


if __name__ == "__main__":
    unittest.main()
