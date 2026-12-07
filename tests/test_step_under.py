"""STEP: Btm Prop Conc read from under Prop Conc where the two coincide.

  python3 -m unittest tests.test_step_under

00349 p138 lost 37.9% of Btm Prop Conc (#112) and 01316 stage 45 lost 80%
(#627): orange painted first, green over it, and where they coincide the
page shows green alone. The deduction: a curve with no ink inside its own
span is under another curve's stroke, and that stroke is where it is.
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import step1                                              # noqa: E402

H, W = 300, 400


def stroke(mask, cols, rows, pen=3):
    for c, r in zip(cols, rows):
        mask[int(r) - pen // 2:int(r) + pen // 2 + 1, c] = True


class FillUnder(unittest.TestCase):

    def scene(self, green_rows_in_gap, riser=False):
        o = np.zeros((H, W), bool)
        g = np.zeros((H, W), bool)
        orange_row = np.full(W, 200.0)
        stroke(o, range(0, 150), orange_row[:150])            # orange visible …
        stroke(o, range(250, 400), orange_row[250:])          # … either side of the gap
        stroke(g, range(0, 400), np.full(W, 120.0))           # green somewhere else all along
        if green_rows_in_gap is not None:
            stroke(g, range(150, 250), green_rows_in_gap)     # green over the gap
        if riser:
            g[100:260, 180:184] = True                        # a tall green riser at col 180
        py_o = np.full(W, np.nan)
        py_o[:150] = 200.0
        py_o[250:] = 200.0
        # the cover's OWN trace: where curve_positions would put green — at
        # 120 everywhere, and over the gap wherever the gap stroke is
        py_g = np.full(W, 120.0)
        if green_rows_in_gap is not None:
            py_g[150:250] = np.asarray(green_rows_in_gap, float)
        return o, py_o, g, py_g

    def test_orange_under_green_is_deduced(self):
        o, py_o, g, py_g = self.scene(np.full(100, 201.0))   # green riding where orange is
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertEqual(cols, list(range(150, 250)))
        self.assertTrue(np.all(np.abs(py_o[150:250] - 201.0) < 1e-9))

    def test_green_elsewhere_does_not_fill(self):
        o, py_o, g, py_g = self.scene(None)                  # green stays at 120 in the gap
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertEqual(cols, [])
        self.assertTrue(np.all(np.isnan(py_o[150:250])))

    def test_a_drifting_cover_is_followed_but_a_jump_is_not(self):
        rows = 200.0 + np.linspace(0, 6, 100)                # green drifts 6 px across the gap
        o, py_o, g, py_g = self.scene(rows)
        self.assertEqual(len(step1._fill_under(o, py_o, g, py_g)), 100)
        rows = np.full(100, 230.0)                           # green 30 px away: not the same curve
        o, py_o, g, py_g = self.scene(rows)
        self.assertEqual(step1._fill_under(o, py_o, g, py_g), [])

    def test_a_riser_forces_nothing(self):
        o, py_o, g, py_g = self.scene(np.full(100, 201.0), riser=True)
        py_g[180:184] = 180.0                                # the tracer's median of the tall run
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertNotIn(180, cols)
        self.assertNotIn(183, cols)
        self.assertIn(150, cols)
        self.assertIn(249, cols)                             # reached from the right

    def test_outside_the_span_nothing_is_touched(self):
        o, py_o, g, py_g = self.scene(np.full(100, 201.0))
        py_o[300:] = np.nan                                  # orange ends at 300; green continues
        o[:, 300:] = False
        step1._fill_under(o, py_o, g, py_g)
        self.assertTrue(np.all(np.isnan(py_o[300:])))


class CoverDropouts(unittest.TestCase):
    """01316 stage 45: the cover's trace has single-column dropouts, and the
    walk must step over them — but not over the cover leaving."""

    def scene(self, gap_cols):
        o = np.zeros((H, W), bool); g = np.zeros((H, W), bool)
        py_o = np.full(W, np.nan); py_o[:150] = 200.0; py_o[250:] = 200.0
        stroke(o, range(0, 150), np.full(150, 200.0)); stroke(o, range(250, 400), np.full(150, 200.0))
        stroke(g, range(0, 400), np.full(W, 200.0))          # green rides orange all along
        py_g = np.full(W, 200.0)
        for c in gap_cols:
            py_g[c] = np.nan                                  # the tracer left these columns
        return o, py_o, g, py_g

    def test_a_dropout_column_does_not_end_the_walk(self):
        o, py_o, g, py_g = self.scene([170, 171, 205])
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertEqual(len(cols), 100 - 3)                   # everything but the dropouts themselves
        self.assertTrue(np.all(np.isnan(py_o[[170, 171, 205]])))

    def test_the_cover_leaving_does_end_it(self):
        o, py_o, g, py_g = self.scene(range(180, 220))       # 40 columns with no cover trace
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertTrue(set(range(150, 180)) <= set(cols))    # reached from the left …
        self.assertTrue(set(range(220, 250)) <= set(cols))    # … and from the right
        self.assertFalse(set(range(184, 216)) & set(cols))    # … not across the absence


class NotFromRawInk(unittest.TestCase):
    """00324: an orange glyph kept as a 654 'peak' must not chain along the
    green logo's ink. Only the cover's traced row counts."""

    def test_raw_green_ink_near_a_false_point_is_ignored(self):
        o = np.zeros((H, W), bool); g = np.zeros((H, W), bool)
        py_o = np.full(W, np.nan); py_o[:100] = 250.0; py_o[300:] = 250.0     # orange at the floor-ish
        py_o[100] = 40.0                                                       # a glyph kept as data
        stroke(o, range(0, 101), np.r_[np.full(100, 250.0), 40.0]); stroke(o, range(300, 400), np.full(100, 250.0))
        stroke(g, range(0, 400), np.full(W, 250.0))                            # green rides the floor too …
        g[35:45, 101:110] = True                                               # … and the logo's green sits near the glyph
        py_g = np.full(W, 250.0)                                               # the tracer puts green at the floor
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertTrue(all(abs(py_o[c] - 250.0) < 1e-9 for c in cols))       # nothing deduced near 40
        self.assertEqual(py_o[101], 250.0)          # reached from the right, at the floor — not from the glyph


class Islands(unittest.TestCase):
    """00324: a two-column orange fleck at 650 and a green fleck beside it
    seeded a chain along the logo. Islands seed nothing and cover nothing."""

    def test_an_island_in_either_trace_is_invisible_to_the_walk(self):
        o = np.zeros((H, W), bool); g = np.zeros((H, W), bool)
        py_o = np.full(W, np.nan); py_o[:100] = 250.0; py_o[300:] = 250.0
        py_o[120:122] = 40.0                                                   # an orange fleck near the top
        stroke(o, range(0, 100), np.full(100, 250.0)); stroke(o, range(300, 400), np.full(100, 250.0))
        o[39:42, 120:122] = True
        stroke(g, range(0, 400), np.full(W, 250.0))                            # green rides the floor …
        g[39:42, 122:126] = True                                               # … with a fleck beside the orange one
        py_g = np.full(W, 250.0); py_g[122:125] = 40.0                         # the tracer put green at 40 for 3 columns
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertTrue(all(abs(py_o[c] - 250.0) < 1e-9 for c in cols))        # nothing deduced at 40
        # the orange fleck is GONE, not merely ignored — a fill either side of
        # it would otherwise make it a neighbour of real readings and the
        # export's despeckle would keep it (00324 p130 col 248, 643 kg/m3)
        self.assertEqual(py_o[120], 250.0); self.assertIn(120, cols); self.assertIn(121, cols)
        self.assertTrue(all(c in cols for c in range(100, 122)))              # the walk crosses the whole gap …
        self.assertTrue(all(c in cols for c in range(126, 300)))              # … either side of the cover's own fleck
        self.assertTrue(all(np.isnan(py_o[122:125])))                         # the cover's fleck columns: no cover, dropouts


class PadAndFlush(unittest.TestCase):
    """00025 stage 1 (#643), 01350 s3/6/7 (#641), 01316 s45 (#627): the hidden
    curve's zero sits under the cover's zero line before its first ink and
    after its last. Extend past the span only along the floor."""

    FLOOR = H - 2                                             # the pen at zero, on the frame row

    def scene(self, first_row=None, cover_pad_row=None, cover_flush_row=None):
        import curve_trace as ct
        o = np.zeros((H, W), bool); d = np.zeros((H, W), bool)
        py_w = np.full(W, np.nan)
        ramp = np.linspace(self.FLOOR, 120, 100)
        if first_row is not None: ramp[0] = first_row
        stroke(o, range(150, 250), ramp); py_w[150:250] = ramp           # WH ramps up from 150 …
        stroke(o, range(250, 320), np.full(70, 120.0)); py_w[250:320] = 120.0
        stroke(o, range(320, 340), np.linspace(120, self.FLOOR, 20)); py_w[320:340] = np.linspace(120, self.FLOOR, 20)
        pad = self.FLOOR if cover_pad_row is None else cover_pad_row
        flush = self.FLOOR if cover_flush_row is None else cover_flush_row
        rows_d = np.concatenate([np.full(150, float(pad)), ramp, np.full(70, 120.0),
                                 np.linspace(120, self.FLOOR, 20), np.full(W - 340, float(flush))])
        stroke(d, range(0, W), rows_d)
        return o, py_w, d, rows_d, ct

    def test_the_pad_and_flush_are_read_along_the_floor(self):
        o, py_w, d, py_d, ct = self.scene()
        cols = ct.fill_under(o, py_w, d, py_d, islands=False)
        self.assertTrue(set(range(0, 150)) <= set(cols))              # the pad, back to the start
        self.assertTrue(set(range(340, W)) <= set(cols))              # the flush, to the end
        self.assertTrue(np.all(py_w[:150] == self.FLOOR)); self.assertTrue(np.all(py_w[340:] == self.FLOOR))

    def test_a_first_reading_mid_air_is_not_extended(self):
        o, py_w, d, py_d, ct = self.scene(first_row=100.0)           # WH appears at 100, not at zero
        cols = ct.fill_under(o, py_w, d, py_d, islands=False)
        self.assertFalse(set(range(0, 150)) & set(cols))
        self.assertTrue(set(range(340, W)) <= set(cols))              # the flush edge IS at the floor

    def test_a_cover_off_the_floor_in_the_pad_forces_nothing(self):
        o, py_w, d, py_d, ct = self.scene(cover_pad_row=150)          # DH holding 150 through the pad
        cols = ct.fill_under(o, py_w, d, py_d, islands=False)
        self.assertFalse(set(range(0, 150)) & set(cols))
        self.assertTrue(all(np.isnan(py_w[:150])))


class IslandsOff(unittest.TestCase):
    """Trican: a short run is a reading and seeds the walk."""

    def test_short_runs_seed_when_islands_are_off(self):
        import curve_trace as ct
        o = np.zeros((H, W), bool); d = np.zeros((H, W), bool)
        py_w = np.full(W, np.nan)
        for c in range(100, 300, 10):                        # WH read every tenth column only
            py_w[c] = 200.0; o[199:202, c] = True
        stroke(d, range(0, 400), np.full(W, 200.0)); py_d = np.full(W, 200.0)
        on = ct.fill_under(o, np.array(py_w), d, py_d, islands=True)
        off = ct.fill_under(o, np.array(py_w), d, py_d, islands=False)
        self.assertEqual(on, [])                              # every seed is an island: nothing to walk from
        self.assertEqual(len(off), 191 - 20)                  # span 100..290 is 191 columns; the 20 seeds stay, the walk fills between them


class WhUnderDh(unittest.TestCase):
    """Trican layout B, 01350 p227: WH at the floor under DH's zero line."""

    def test_the_floor_is_deduced_from_the_cover_at_the_floor(self):
        import curve_trace as ct
        o = np.zeros((H, W), bool); d = np.zeros((H, W), bool)
        py_w = np.full(W, np.nan)
        stroke(o, range(0, 60), np.full(60, 120.0)); py_w[:60] = 120.0       # WH ramps down …
        stroke(o, range(60, 80), np.linspace(120, 297, 20)); py_w[60:80] = np.linspace(120, 297, 20)
        stroke(d, range(0, 400), np.full(W, 297.0))                           # DH on the floor all along
        py_d = np.full(W, 297.0)                                              # DH traced on the floor throughout
        cols = ct.fill_under(o, py_w, d, py_d)
        # WH reached the floor at column 79 and DH lies on the floor from there
        # on: that is the flush, read along the floor to the end of the chart
        self.assertEqual(cols, list(range(80, 400)))
        py_w[80:] = np.nan
        stroke(o, range(380, 400), np.full(20, 297.0)); py_w[380:] = 297.0    # … and comes back at the end
        cols = ct.fill_under(o, py_w, d, py_d)
        self.assertEqual(cols, list(range(80, 380)))                          # inside the span; nothing past 399
        self.assertTrue(np.all(py_w[80:380] == 297.0))


class CoverFallingAway(unittest.TestCase):
    """00200 p153 (#651): Prop Conc falls away across four columns and the
    Btm Prop Conc it hid shows just past them. The walk back from there spent
    its dropout columns on the fall and never reached the hold."""

    def test_the_walk_goes_on_behind_the_fall(self):
        o = np.zeros((H, W), bool)
        g = np.zeros((H, W), bool)
        stroke(o, range(0, 60), np.full(60, 150.0))          # orange in view, lower
        stroke(o, range(305, 340), np.full(35, 100.0))       # back in view after the fall
        stroke(g, range(60, 301), np.full(241, 100.0))       # green holding over it
        for k, c in enumerate(range(301, 305)):              # green's fall, four columns
            g[99:150 + 40 * k, c] = True
        stroke(g, range(305, 400), np.full(95, 290.0))       # green on the floor after
        py_o = np.full(W, np.nan)
        py_o[:60] = 150.0
        py_o[305:340] = 100.0
        py_g = np.full(W, np.nan)
        py_g[60:301] = 100.0
        py_g[301:305] = (124.0, 144.0, 164.0, 184.0)         # medians of the fall
        py_g[305:] = 290.0
        cols = step1._fill_under(o, py_o, g, py_g)
        self.assertIn(300, cols)
        self.assertIn(100, cols)
        self.assertTrue(np.all(py_o[100:301] == 100.0))
        for c in range(301, 305):                            # nothing deduced on the fall
            self.assertNotIn(c, cols)


if __name__ == "__main__":
    unittest.main()
