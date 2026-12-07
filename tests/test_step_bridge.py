"""STEP: no broken stretches in a curve the chart draws whole.

  python3 -m unittest tests.test_step_bridge
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                       # noqa: E402

import pipeline                                          # noqa: E402

NAN = float("nan")


def chart(data, source="STEP surface chart (raster)", axes=None):
    n = len(next(iter(data.values())))
    return {"type": "series", "source": source, "page": 7, "meta": {"stage": "1"},
            "samples": np.arange(n, dtype=float),
            "data": {k: np.asarray(v, float) for k, v in data.items()},
            "scales": axes or {}, "frames": axes or {}, "deduced": {}}


class Bridge(unittest.TestCase):

    def run1(self, r):
        notes = []
        pipeline._bridge_step_gaps([r], notes)
        return r, notes

    def test_a_mid_flight_gap_is_interpolated_and_marked(self):
        p = [60.0] * 10 + [NAN] * 5 + [70.0] * 10
        r, notes = self.run1(chart({"Surface Pressure": p}, axes={"Surface Pressure": (100.0, 0.0)}))
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.isfinite(v).all())
        self.assertAlmostEqual(v[12], 60 + 10 * 3 / 6, places=6)
        self.assertEqual(int(r["deduced"]["Surface Pressure"].sum()), 5)
        self.assertTrue(any("bridged" in n for n in notes))

    def test_a_curve_resting_on_the_floor_is_carried_to_where_the_chart_ends(self):
        # pressure falls to 0.4 at sample 9 and the ink stops; the rate curve
        # carries on to sample 19; after that the frame is empty
        p = [60.0] * 9 + [0.4] + [NAN] * 15
        q = [8.0] * 15 + [0.1] * 5 + [NAN] * 5
        r, _ = self.run1(chart({"Surface Pressure": p, "Slurry Rate": q},
                               axes={"Surface Pressure": (100.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.isfinite(v[:20]).all())
        self.assertTrue(np.allclose(v[10:20], 0.4))
        self.assertTrue(np.isnan(v[20:]).all(), "the empty margin stays empty")

    def test_a_lead_on_the_floor_starts_where_the_chart_starts(self):
        c = [NAN] * 3 + [NAN] * 7 + [0.0] * 5 + [300.0] * 10
        q = [NAN] * 3 + [5.0] * 22
        r, _ = self.run1(chart({"Prop Conc": c, "Slurry Rate": q},
                               axes={"Prop Conc": (1000.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        v = r["data"]["Prop Conc"]
        self.assertTrue(np.isnan(v[:3]).all())
        self.assertTrue(np.allclose(v[3:10], 0.0))

    def test_a_pressure_on_the_stroke_takes_the_low_it_reached(self):
        # 53560 p357: down to 32.6, then back up to 62.8 on the stroke's top
        p = [74.0] * 30 + [56.6, 42.0, 35.2, 32.6, 40.1, 51.5, 62.8] + [NAN] * 10
        q = [8.0] * 47
        r, _ = self.run1(chart({"Surface Pressure": p, "Slurry Rate": q},
                               axes={"Surface Pressure": (100.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        self.assertTrue(np.allclose(r["data"]["Surface Pressure"][37:], 32.6))

    def test_a_pressure_that_reached_the_floor_is_on_the_floor(self):
        # 53559 p322: 2.7, 0.6, then 11.7 on the stroke
        p = [24.0] * 30 + [13.0, 5.4, 2.7, 0.6, 11.7] + [NAN] * 10
        q = [8.0] * 45
        r, _ = self.run1(chart({"Surface Pressure": p, "Slurry Rate": q},
                               axes={"Surface Pressure": (100.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        self.assertTrue(np.allclose(r["data"]["Surface Pressure"][35:], 0.0))

    def test_a_pressure_that_stops_in_mid_air_holds_its_last_reading(self):
        # the shutdown's near-vertical stroke is not traced; pressure holds
        # near its shut-in level, it does not fall to zero
        p = [60.0] * 9 + [27.7] + [NAN] * 10
        q = [8.0] * 20
        r, notes = self.run1(chart({"Surface Pressure": p, "Slurry Rate": q},
                                   axes={"Surface Pressure": (100.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        self.assertTrue(np.allclose(r["data"]["Surface Pressure"][10:], 27.7))
        self.assertTrue(any("mid-air" in n for n in notes))

    def test_a_rate_that_stops_in_mid_air_drops_to_the_floor(self):
        q = [8.0] * 9 + [6.6] + [NAN] * 10
        c = [1.5] * 20
        r, _ = self.run1(chart({"Slurry Rate": q, "Btm Prop Conc": c},
                               axes={"Slurry Rate": (25.0, 0.0), "Btm Prop Conc": (500.0, 0.0)}))
        self.assertTrue(np.allclose(r["data"]["Slurry Rate"][10:], 0.0))

    def test_a_curve_that_starts_in_mid_air_rose_from_the_floor(self):
        p = [NAN] * 8 + [40.6] + [65.0] * 11
        c = [1.5] * 20
        r, _ = self.run1(chart({"Surface Pressure": p, "Btm Prop Conc": c},
                               axes={"Surface Pressure": (100.0, 0.0), "Btm Prop Conc": (500.0, 0.0)}))
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.allclose(v[:8], 0.0))
        self.assertEqual(v[8], 40.6)

    def test_a_curve_still_under_another_pen_holds_its_height(self):
        # 00108 p282: the page keeps the last reading's height inked to the
        # end; the curve is under another pen there, not on the floor
        q = [0.1] * 8 + [NAN] * 12
        c = [0.4] * 20
        ch = chart({"Chem Conc (orange)": q, "Chem Conc (green)": c},
                   axes={"Chem Conc (orange)": (1.0, 0.0), "Chem Conc (green)": (1.0, 0.0)})
        ch["held_ends"] = {"Chem Conc (orange)": {"lead": None, "trail": 14}}
        r, _ = self.run1(ch)
        v = r["data"]["Chem Conc (orange)"]
        self.assertTrue(np.allclose(v[8:15], 0.1))     # held while inked
        self.assertTrue(np.allclose(v[15:], 0.0))      # then down to the floor
        self.assertTrue(r["deduced"]["Chem Conc (orange)"][8:].all())
        self.assertNotIn("held_ends", r)

    def test_a_lead_under_another_pen_holds_back_to_where_the_ink_says(self):
        p = [NAN] * 10 + [162.0] * 10
        q = [150.0] * 20
        ch = chart({"Prop Conc": p, "Btm Prop Conc": q},
                   axes={"Prop Conc": (1000.0, 0.0), "Btm Prop Conc": (1000.0, 0.0)})
        ch["held_ends"] = {"Prop Conc": {"lead": 4, "trail": None}}
        r, _ = self.run1(ch)
        v = r["data"]["Prop Conc"]
        self.assertTrue(np.allclose(v[:4], 0.0) and np.allclose(v[4:10], 162.0))

    def test_nothing_is_carried_past_where_every_curve_ends(self):
        p = [60.0] * 9 + [27.7] + [NAN] * 10
        q = [8.0] * 12 + [NAN] * 8
        r, _ = self.run1(chart({"Surface Pressure": p, "Slurry Rate": q},
                               axes={"Surface Pressure": (100.0, 0.0), "Slurry Rate": (16.0, 0.0)}))
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.isfinite(v[:12]).all() and np.isnan(v[12:]).all())

    def test_off_the_top_stays_blank(self):
        p = [99.5] * 5 + [NAN] * 5 + [99.6] * 5
        r, _ = self.run1(chart({"Surface Pressure": p}, axes={"Surface Pressure": (100.0, 0.0)}))
        self.assertTrue(np.isnan(r["data"]["Surface Pressure"][5:10]).all())

    def test_other_templates_are_untouched(self):
        p = [60.0] * 10 + [NAN] * 5 + [70.0] * 10
        r, notes = self.run1(chart({"Tr Press": p}, source="Liberty chart", axes={"Tr Press": (100.0, 0.0)}))
        self.assertTrue(np.isnan(r["data"]["Tr Press"][10:15]).all())
        self.assertEqual(notes, [])

    def test_an_earlier_deduced_mark_is_kept(self):
        p = [60.0] * 10 + [NAN] * 5 + [70.0] * 10
        r = chart({"Surface Pressure": p}, axes={"Surface Pressure": (100.0, 0.0)})
        prior = np.zeros(25, bool); prior[0] = True
        r["deduced"]["Surface Pressure"] = prior
        self.run1(r)
        self.assertTrue(r["deduced"]["Surface Pressure"][0])
        self.assertEqual(int(r["deduced"]["Surface Pressure"].sum()), 6)


class OffTheTop(unittest.TestCase):
    """#97: off the top of its axis is blank, not a line between the climb
    out and the fall back; a shutdown puts a rate or additive on the floor."""

    def test_a_gap_off_the_top_stays_blank(self):
        p = [30.0] * 10 + [NAN] * 20 + [40.0] * 10
        r = chart({"Surface Pressure": p}, axes={"Surface Pressure": (60.0, 0.0)})
        r["off_top"] = {"Surface Pressure": [(12, 27)]}
        pipeline._bridge_step_gaps([r], [])
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.isnan(v[10:30]).all())
        self.assertNotIn("off_top", r)

    def test_other_gaps_on_the_same_curve_are_still_bridged(self):
        p = [30.0] * 10 + [NAN] * 5 + [32.0] * 10 + [NAN] * 20 + [40.0] * 10
        r = chart({"Surface Pressure": p}, axes={"Surface Pressure": (60.0, 0.0)})
        r["off_top"] = {"Surface Pressure": [(27, 42)]}
        pipeline._bridge_step_gaps([r], [])
        v = r["data"]["Surface Pressure"]
        self.assertTrue(np.isfinite(v[10:15]).all())
        self.assertTrue(np.isnan(v[25:45]).all())

    def test_the_reader_says_where_a_curve_is_off_the_top(self):
        import auto_raster as ar
        sub = np.zeros((50, 100), bool)
        sub[0, 40:60] = True                      # along the frame's top row
        sub[0, 80:82] = True                      # a peak just grazing it
        t_cols = np.arange(100) * 2.0             # two seconds a column
        spans = ar.off_top(sub, t_cols, np.arange(200, dtype=float))
        self.assertEqual(spans, [(80, 118)])

    def test_a_shutdown_puts_an_additive_on_the_floor(self):
        n = 2000
        a = np.full(n, 0.75); a[300:1700] = NAN; a[1700:] = 0.3      # both ends in mid-air
        b = np.full(n, 0.6); b[310:1690] = 0.0                       # another additive, on the floor
        q = np.full(n, 3.0); q[305:1695] = 0.0                       # the clean rate, on the floor
        r = chart({"SSI Conc": a, "FR Conc": b, "Clean Rate": q},
                  source="STEP chemical chart (raster)",
                  axes={"SSI Conc": (2.0, 0.0), "FR Conc": (2.0, 0.0), "Clean Rate": (10.0, 0.0)})
        pipeline._bridge_step_gaps([r], [])
        v = r["data"]["SSI Conc"]
        self.assertTrue(np.allclose(v[300:1700], 0.0))

    def test_a_long_gap_while_the_job_pumps_is_still_a_line(self):
        n = 2000
        a = np.full(n, 0.75); a[300:1700] = NAN; a[1700:] = 0.3
        b = np.full(n, 0.6)                                          # another additive, pumping
        q = np.full(n, 3.0)
        r = chart({"SSI Conc": a, "FR Conc": b, "Clean Rate": q},
                  source="STEP chemical chart (raster)",
                  axes={"SSI Conc": (2.0, 0.0), "FR Conc": (2.0, 0.0), "Clean Rate": (10.0, 0.0)})
        pipeline._bridge_step_gaps([r], [])
        v = r["data"]["SSI Conc"]
        self.assertAlmostEqual(float(v[1000]), 0.75 + (0.3 - 0.75) * 701 / 1401, places=6)


if __name__ == "__main__":
    unittest.main()
