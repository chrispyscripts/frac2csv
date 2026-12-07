"""Layout A's CHEMICAL CONCENTRATIONS chart, read one pen per channel from
its own legend (Carmine, #50, #104, #581, #679, #680, #777, #778, #779: the
chemical channels were missing — the chart under each stage's treatment
chart was never read).

Every chart here is made up: a white render the size of the real one, a
black frame whose side rules run four pixels past the bottom rule (as the
real render's do), grey gridlines, a legend above the plot — a short rule in
each pen's colour and a block of "text" after it — and made-up pens with
made-up values. The OCR is stood in for, so the names are whatever the
test says the legend prints ("CHEM-A" ...).

  python3 -m unittest tests.test_trican_chem_legend
"""
import copy
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                       # noqa: E402

import pipeline                                          # noqa: E402
import pipeline_export as pe                             # noqa: E402
import trican_charts as tc                               # noqa: E402

BLACK, CYAN, RED, GREEN = (0, 0, 0), (0, 255, 255), (255, 0, 0), (0, 128, 0)
X0, Y0, X1, FLOOR = 107, 130, 898, 419          # the frame: rules at these
TB = 4.0                                        # seconds per pixel
T0 = 600.0                                      # elapsed seconds at X0


def row_of(v, top=1.0):
    return FLOOR - v / top * (FLOOR - Y0)


def chart(pens, legend=True, top=1.0):
    """pens: [(rgb, values per column x0+1..x1-1)] painted in that order
    (the legend's), each a 2 px stroke. -> HxWx3 int image."""
    img = np.full((483, 977, 3), 255, int)
    for k in range(1, 5):                       # gridlines, light grey
        img[int(round(Y0 + k * (FLOOR - Y0) / 5)), X0:X1 + 1] = 211
    for rgb, vals in pens:
        prev = None
        for i, v in enumerate(vals):
            x = X0 + 1 + i
            if v is None or not np.isfinite(v):
                prev = None
                continue
            r = int(round(row_of(v, top)))
            lo, hi = (r, r + 1) if prev is None else (min(prev, r), max(prev, r) + 1)
            img[max(Y0 + 1, lo):min(FLOOR + 2, hi + 1), x] = rgb
            prev = r
    # the frame over the pens, the side rules running on past the bottom rule
    img[Y0, X0:X1 + 1] = 0
    img[FLOOR, X0:X1 + 1] = 0
    img[Y0:FLOOR + 5, X0] = 0
    img[Y0:FLOOR + 5, X1] = 0
    for v in np.linspace(0, top, 6):            # the tick labels, left
        r = int(round(row_of(v, top)))
        img[r - 4:r + 5, 88:102:2] = 0
    img[220:330:2, 40:52] = 0                   # the axis title, rotated
    if legend:
        for k, (rgb, _v) in enumerate(pens):
            y = 38 + 21 * k
            img[y:y + 2, 80:109] = rgb               # the rule
            img[y - 5:y + 6, 117:160:3] = 0          # the name: dark strokes
    return img


def ref():
    """The treatment chart's info, as extract_page returns it."""
    return {"time_cal": (T0 - TB * X0, TB), "t0_seconds": T0,
            "plot": (X0, Y0, X1, FLOOR + 4)}


def ticks(top=1.0):
    return [(round(top * k / 5, 4), int(round(row_of(top * k / 5, top))))
            for k in range(6)]


N = X1 - X0 - 1                                   # columns inside the frame
SAMPLES = np.arange(int(TB * (X1 - X0)), dtype=float)


def at(values, col):
    """A channel's reading at a column inside the frame (0-based)."""
    return float(values[int(round((col + 1) * TB))])


def read(img, names, time=(T0 - TB * X0, TB), top=1.0, ref_info=None):
    """extract_chem_image with the OCR stood in for: the legend prints
    `names`, the value axis `ticks`, the elapsed axis `time` (seconds)."""
    lines = list(names) + ["Chemical Conc. (l/m?)"] * 3
    tm = None if time is None else (time[0] / 60.0, time[1] / 60.0)
    with mock.patch.object(tc.ar, "ocr_line", side_effect=lines), \
            mock.patch.object(tc, "time_axis", return_value=tm), \
            mock.patch.object(tc, "_ocr_column", return_value=ticks(top)):
        return tc.extract_chem_image(img, SAMPLES, ref_info or ref())


class LegendIsRead(unittest.TestCase):
    def setUp(self):
        cols = np.arange(N)
        self.a = np.full(N, 0.6)                              # flat
        self.b = 0.2 + 0.2 * cols / N                         # a ramp
        self.c = 0.3 + 0.02 * np.sin(cols / 3.0)              # noisy
        self.c[400] = 1.0                                     # a spike, full scale
        self.img = chart([(BLACK, self.a), (CYAN, self.b), (RED, self.c)])

    def test_one_channel_per_pen_named_as_printed(self):
        chans, info = read(self.img, ["CHEM-A", "CHEM-B Rate", "CHEM-C (kg/m3)"])
        self.assertEqual([c["label"] for c in chans],
                         ["CHEM-A", "CHEM-B Rate", "CHEM-C"])
        # the unit the legend prints, else the value axis title's
        self.assertEqual([c["unit"] for c in chans], ["L/m3", "L/m3", "kg/m3"])
        self.assertEqual([c["color"] for c in chans],
                         ["#000000", "#00ffff", "#ff0000"])

    def test_each_pen_follows_its_own_line(self):
        chans, _info = read(self.img, ["CHEM-A", "CHEM-B", "CHEM-C"])
        by = {c["label"]: c["values"] for c in chans}
        for col in (50, 300, 600, 750):
            self.assertAlmostEqual(at(by["CHEM-A"], col), self.a[col], delta=0.01)
            self.assertAlmostEqual(at(by["CHEM-B"], col), self.b[col], delta=0.01)
            self.assertAlmostEqual(at(by["CHEM-C"], col), self.c[col], delta=0.01)

    def test_a_spike_to_full_scale_is_read_to_the_top(self):
        chans, _info = read(self.img, ["CHEM-A", "CHEM-B", "CHEM-C"])
        self.assertGreater(np.nanmax(chans[2]["values"]), 0.98)

    def test_the_axis_is_the_frames_rules_not_the_tick_ends(self):
        chans, info = read(self.img, ["CHEM-A", "CHEM-B", "CHEM-C"])
        self.assertEqual(info["plot"][3], FLOOR)
        self.assertAlmostEqual(chans[0]["axis_frame"][1], 0.0, places=6)
        self.assertAlmostEqual(chans[0]["axis_frame"][0], 1.0, places=6)

    def test_the_samples_are_the_treatment_charts(self):
        chans, info = read(self.img, ["CHEM-A", "CHEM-B", "CHEM-C"])
        self.assertEqual(info["time_cal"], ref()["time_cal"])
        for c in chans:
            self.assertEqual(len(c["values"]), len(SAMPLES))


class AtZeroAndUnderAnother(unittest.TestCase):
    def test_a_pen_resting_on_the_floor_reads_zero(self):
        # the frame's side rules end four pixels under the bottom rule; read
        # against them, a pen at zero came out a hair above it
        img = chart([(BLACK, np.full(N, 0.5)), (RED, np.zeros(N))])
        chans, _info = read(img, ["CHEM-A", "CHEM-B"])
        self.assertLess(np.nanmax(np.abs(chans[1]["values"])), 0.004)

    def test_a_pen_painted_over_is_deduced_and_says_so(self):
        cols = np.arange(N)
        a = np.where((cols >= 200) & (cols < 500), 0.5, 0.25)
        b = np.full(N, 0.5)                       # covers a for 300 columns
        img = chart([(CYAN, a), (RED, b)])
        chans, info = read(img, ["CHEM-A", "CHEM-B"])
        ded = chans[0].get("deduced")
        self.assertIsNotNone(ded)
        self.assertGreater(ded.sum(), 0)
        self.assertAlmostEqual(at(chans[0]["values"], 350), 0.5, delta=0.01)
        self.assertAlmostEqual(at(chans[0]["values"], 100), 0.25, delta=0.01)
        self.assertTrue(any("deduced" in n for n in info["notes"]))


class WhatIsNotGuessed(unittest.TestCase):
    def test_two_pens_too_close_to_tell_apart_are_left_out(self):
        img = chart([(BLACK, np.full(N, 0.7)), (RED, np.full(N, 0.4)),
                     ((235, 12, 12), np.full(N, 0.2))])
        chans, info = read(img, ["CHEM-A", "CHEM-B", "CHEM-C"])
        self.assertEqual([c["label"] for c in chans], ["CHEM-A"])
        self.assertTrue(any("too close" in n and "CHEM-B" in n and "CHEM-C" in n
                            for n in info["notes"]))

    def test_the_same_hue_lighter_is_too_close(self):
        self.assertEqual(tc._too_close([GREEN, (0, 255, 0)]), {0, 1})
        self.assertEqual(tc._too_close([BLACK, (70, 70, 70)]), {0, 1})
        self.assertEqual(tc._too_close([BLACK, CYAN, RED, GREEN]), set())

    def test_no_legend_no_channels(self):
        img = chart([(BLACK, np.full(N, 0.5))], legend=False)
        self.assertIsNone(read(img, []))

    def test_an_unread_name_leaves_its_pen_out(self):
        img = chart([(BLACK, np.full(N, 0.7)), (CYAN, np.full(N, 0.3))])
        chans, info = read(img, ["", "CHEM-B"])
        self.assertEqual([c["label"] for c in chans], ["CHEM-B"])
        self.assertAlmostEqual(at(chans[0]["values"], 100), 0.3, delta=0.01)
        self.assertTrue(any("did not read" in n for n in info["notes"]))

    def test_a_value_axis_that_does_not_read_raises(self):
        img = chart([(BLACK, np.full(N, 0.7))])
        with mock.patch.object(tc.ar, "ocr_line", side_effect=["CHEM-A"]), \
                mock.patch.object(tc, "time_axis", return_value=None), \
                mock.patch.object(tc, "_ocr_column", return_value=[]):
            with self.assertRaises(ValueError):
                tc.extract_chem_image(img, SAMPLES, ref())

    def test_a_scale_that_is_not_round_is_kept(self):
        # auto-scaled to 1.64 with ticks at 0.328: not snapped to 1.6
        img = chart([(BLACK, np.full(N, 0.984))], top=1.64)
        chans, info = read(img, ["CHEM-A"], top=1.64)
        self.assertAlmostEqual(info["chem_axis"][1], 1.64, places=6)
        self.assertAlmostEqual(at(chans[0]["values"], 200), 0.984, delta=0.01)


class Time(unittest.TestCase):
    def test_on_the_treatment_charts_frame_its_time_axis_is_taken(self):
        # the page prints both charts on one frame over the same minutes:
        # the treatment chart's elapsed axis, not a second OCR of the labels
        img = chart([(BLACK, np.full(N, 0.5))])
        with mock.patch.object(tc.ar, "ocr_line", side_effect=["CHEM-A"] + ["(l/m?)"] * 3), \
                mock.patch.object(tc, "time_axis") as ta, \
                mock.patch.object(tc, "_ocr_column", return_value=ticks()):
            chans, info = tc.extract_chem_image(img, SAMPLES, ref())
        ta.assert_not_called()
        self.assertEqual(info["time_cal"], ref()["time_cal"])
        self.assertAlmostEqual(at(chans[0]["values"], 100), 0.5, delta=0.01)

    def test_framed_apart_and_unreadable_is_not_guessed(self):
        img = chart([(BLACK, np.full(N, 0.5))])
        other = dict(ref(), plot=(100, Y0, X1, FLOOR + 4))
        with self.assertRaises(ValueError):
            read(img, ["CHEM-A"], time=None, ref_info=other)

    def test_a_chart_framed_apart_is_placed_by_its_own_axis(self):
        # its frame opens 60 s later on the job's clock than the treatment
        # chart's; sample s is elapsed T0 + s on both
        img = chart([(BLACK, np.linspace(0.2, 0.8, N))])
        other = dict(ref(), plot=(100, Y0, X1, FLOOR + 4))
        chans, _info = read(img, ["CHEM-A"], time=(T0 + 60 - TB * X0, TB),
                            ref_info=other)
        v = chans[0]["values"]
        self.assertTrue(np.isnan(v[:60]).all())
        col = 10                                  # elapsed T0 + 60 + 4 * 11
        want = np.linspace(0.2, 0.8, N)[col]
        self.assertAlmostEqual(float(v[60 + int(TB * (col + 1))]), want, delta=0.01)


class Units(unittest.TestCase):
    def test_units_as_ocr_returns_them(self):
        self.assertEqual(tc._chem_units("l/m?"), "L/m3")
        self.assertEqual(tc._chem_units("L/m3"), "L/m3")
        self.assertEqual(tc._chem_units("kg/m*"), "kg/m3")
        self.assertEqual(tc._chem_units("l/m3 and kg/m3"), "L/m3 or kg/m3")
        self.assertEqual(tc._chem_units("hours"), "")

    def test_names(self):
        self.assertEqual(tc._chem_name("CHEM-A Conc. (L/m3)"), ("CHEM-A Conc", "L/m3"))
        self.assertEqual(tc._chem_name("CHEM-B / CHEM-C Rate"), ("CHEM-B / CHEM-C Rate", ""))
        self.assertIsNone(tc._chem_name("|"))


def _twin(n=100):
    meta = {"title": "Stage 3", "stage": "3", "date": "", "uwi": "",
            "start_time": "10:00:00", "clock_chart": True,
            "duration_min": n / 60.0, "warnings": []}
    return pipeline._series(meta, np.arange(n, dtype=float),
                            {"BH Pressure": np.linspace(10, 50, n),
                             "WH Rate": np.sin(np.arange(n) / 7.0)},
                            "Trican treatment chart (raster)", 12,
                            {"BH Pressure": "MPa", "WH Rate": "m3/min"},
                            geom={"axis": "x", "ta": 0.0, "tb": 2.0, "v0": 1, "v1": 2})


def _chem_got(n=100):
    chans = [{"label": "CHEM-A", "unit": "L/m3", "values": np.arange(n) * 0.01,
              "axis_frame": (1.0, 0.0), "deduced": np.zeros(n, bool)}]
    return chans, {"notes": [], "geom": {"axis": "x", "ta": 0.0, "tb": 2.0,
                                          "v0": 3, "v1": 4}}


class FollowsItsTreatmentChart(unittest.TestCase):
    def setUp(self):
        self.twin = _twin()
        self.results = [self.twin]
        self.chem, self.notes = [], []
        with mock.patch.object(pipeline.tcharts, "extract_chem_page",
                               return_value=_chem_got()):
            pipeline._trican_chem_read(object(), 11, self.twin, {},
                                       self.twin["samples"], self.chem, self.notes)

    def test_held_out_of_the_results_until_the_passes_are_done(self):
        self.assertEqual(len(self.chem), 1)
        self.assertEqual(self.results, [self.twin])
        self.assertEqual(self.chem[0]["source"], "Trican chemical chart (raster)")

    def test_takes_the_cut_and_the_clock_and_leaves_the_twin_alone(self):
        t = self.twin
        # what _hand_over_tails does: a head handed back, a tail handed on,
        # the start moved
        t["samples"] = t["samples"][5:90] - t["samples"][5]
        t["data"] = {k: v[5:90] for k, v in t["data"].items()}
        t["meta"]["start_time"] = "10:00:05"
        t["meta"]["date"] = "2001-02-03"
        t["handover"] = {"to": "4", "samples": np.arange(90, 100, dtype=float),
                         "data": {}}
        before = copy.deepcopy(t)
        pipeline._trican_chem_follow(self.results, self.chem, self.notes)
        self.assertEqual(len(self.results), 2)
        self.assertIs(self.results[0], t)
        c = self.results[1]
        np.testing.assert_allclose(c["data"]["CHEM-A"], np.arange(5, 90) * 0.01)
        np.testing.assert_array_equal(c["samples"], t["samples"])
        self.assertEqual(c["meta"]["start_time"], "10:00:05")
        self.assertEqual(c["meta"]["date"], "2001-02-03")
        self.assertEqual(c["meta"]["stage"], "3")
        self.assertAlmostEqual(c["geom"]["ta"], -5.0)
        np.testing.assert_allclose(c["handover"]["data"]["CHEM-A"],
                                   np.arange(90, 100) * 0.01)
        self.assertNotIn("_tri_twin", c)
        # the treatment chart is exactly as the passes left it
        self.assertEqual(t["meta"], before["meta"])
        for k in before["data"]:
            np.testing.assert_array_equal(t["data"][k], before["data"][k])

    def test_goes_with_its_treatment_chart(self):
        self.results.remove(self.twin)
        pipeline._trican_chem_follow(self.results, self.chem, self.notes)
        self.assertEqual(self.results, [])

    def test_never_exports_and_never_lengthens_the_stage(self):
        pipeline._trican_chem_follow(self.results, self.chem, self.notes)
        alone = pe.well_csv(pe.build_well([self.twin]))
        both = pe.well_csv(pe.build_well(self.results))
        self.assertEqual(alone, both)


if __name__ == "__main__":
    unittest.main()
