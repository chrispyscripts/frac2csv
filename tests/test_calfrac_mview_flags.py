"""CalFrac / MView chart faults from Carmine's flags, on made-up pages and data.

  * #579, #580  The 2021 MView export sets one tick's rate and concentration
    labels a little under 2pt apart. Grouped at a 1.5pt gap every label was
    a run of its own, the value band read as ONE axis, and Slurry Rate was
    scaled on the concentration axis, tens of times too high.
  * #559  A Surface sheet that lists rate, two concentrations and an additive
    prints three columns per tick: the two concentrations share one. Paired
    by position, the formation conc read against the additive's axis.
  * #559  No "Zone" or "Stage" on the page — the stage is the "N/M" line at
    the top of the plot's info box.
  * #580  A zone that printed one sheet kept the sheet's name in its label:
    "1 Surface" beside its neighbours' bare "2", "3".
  * #116, #115  A zone change found on the concentration was cut in the
    middle of the concentration pause, before the flush ended and the rate
    came down — the last minute of one zone handed to the next.
  * #114  Concentration pauses outnumber the zone changes and the rate breaks
    are too short for the rate alone; the pauses that hold a rate break are
    exactly the zone changes.

  python3 -m unittest tests.test_calfrac_mview_flags
"""
import os
import sys
import unittest

import fitz
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import calfrac_progress as cp                                # noqa: E402
import frac_core as fc                                       # noqa: E402
import pipeline                                              # noqa: E402

FONT = 7.0


def _filler(pg):
    # enough plain text that the page is read from its own text layer
    pg.insert_text((90, 20), "Example Energy Test Pad 1 Surface", fontsize=9)


class RateAndConcLabelsAFewPointsApart(unittest.TestCase):
    """#579/#580: the value band of a rotated MView sheet."""

    FRAME = fitz.Rect(80, 57, 582, 754)

    def _page(self, gap):
        doc = fitz.open()
        pg = doc.new_page(width=612, height=792)
        _filler(pg)
        # six ticks right to left; at each, the rate label (red) and then the
        # concentration label (green), `gap` points after it. Each is its own
        # span on the real sheets; set a point off the rate's baseline here
        # so the text extractor keeps them apart too, instead of closing the
        # gap with a space.
        for k in range(6):
            x = 578 - k * 100
            rate, conc = str(4 * k), str(200 * k)
            pg.insert_text((x, 45), rate, fontsize=FONT, color=(1, 0, 0))
            w = fitz.get_text_length(rate, fontsize=FONT)
            pg.insert_text((x + w + gap, 44), conc, fontsize=FONT,
                           color=(0, 0.5, 0))
        return doc

    def test_two_axes_are_read_where_the_labels_sit_apart(self):
        doc = self._page(gap=1.8)
        cols = fc._axis_columns(doc[0], self.FRAME, "y", "value")
        self.assertEqual(cols, [20.0, 1000.0])

    def test_touching_labels_still_read_as_before(self):
        doc = self._page(gap=0.0)
        cols = fc._axis_columns(doc[0], self.FRAME, "y", "value")
        self.assertEqual(cols, [20.0, 1000.0])


class _Meta(object):
    pass


class ConcentrationsShareTheirUnitsAxis(unittest.TestCase):
    """#559: four legend entries, three tick columns."""

    def _per_curve(self, cols, block):
        meta = _Meta()
        meta.axes = {"pressure": [80.0], "value": cols}
        blocks = [block, [((1, 0, 0), "Line Pressure (MPa)", "Tr Press")]]
        return fc._axes_by_curve(meta, blocks)

    def test_the_second_concentration_reads_on_the_concentration_axis(self):
        got = self._per_curve([12.0, 600.0, 18.0], [
            ((0, 0, 1), "Rate A (m³/min)", "Slurry Rate"),
            ((0, .5, .5), "Conc One (kg/m³)", "WH Prop Conc"),
            ((.5, 0, .5), "Conc Two (kg/m³)", "BH Prop Conc"),
            ((.5, 0, 0), "Additive X (L/m³)", None)])
        self.assertEqual(got["Slurry Rate"], 12.0)
        self.assertEqual(got["WH Prop Conc"], 600.0)
        self.assertEqual(got["BH Prop Conc"], 600.0)
        self.assertEqual(got["Tr Press"], 80.0)

    def test_one_column_per_curve_stays_positional(self):
        got = self._per_curve([14.0, 700.0, 700.0, 3.0], [
            ((0, 0, 1), "Rate A (m³/min)", "Slurry Rate"),
            ((0, .5, .5), "Conc One (kg/m³)", "WH Prop Conc"),
            ((.5, 0, .5), "Conc Two (kg/m³)", "BH Prop Conc"),
            ((.5, 0, 0), "Additive X (L/m³)", None)])
        self.assertEqual(got["BH Prop Conc"], 700.0)

    def test_the_older_shared_axis_still_reads(self):
        # rate + two concentrations over two columns: the last column serves
        # both concentrations, by unit or by the old "past the end" rule alike
        got = self._per_curve([12.0, 400.0], [
            ((0, 0, 1), "Rate A (m³/min)", "Slurry Rate"),
            ((0, .5, .5), "Conc One (kg/m³)", "WH Prop Conc"),
            ((.5, 0, .5), "Conc Two (kg/m³)", "BH Prop Conc")])
        self.assertEqual((got["Slurry Rate"], got["WH Prop Conc"],
                          got["BH Prop Conc"]), (12.0, 400.0, 400.0))

    def test_units_that_do_not_count_out_fall_back_to_position(self):
        # three units for two columns: nothing to pair by, positions stand
        self.assertIsNone(fc._columns_by_unit([
            ((0, 0, 1), "Rate A (m³/min)", "Slurry Rate"),
            ((0, .5, .5), "Conc One (kg/m³)", "WH Prop Conc"),
            ((.5, 0, 0), "Additive X (L/m³)", None)], 2))


class StageFromTheInfoBox(unittest.TestCase):
    """#559: "3/12" alone on a line is stage 3 of 12."""

    def _stage(self, lines):
        doc = fitz.open()
        pg = doc.new_page(width=612, height=792)
        _filler(pg)
        y = 80
        for line in lines:
            pg.insert_text((200, y), line, fontsize=9)
            y += 14
        return fc.detect_text_meta(pg).stage

    def test_the_box_line_is_the_stage(self):
        self.assertEqual(self._stage(["3/12", "Proppant: 5t 50/140 Sand",
                                      "Fluid System: Example",
                                      "Nov 2, 2030"]), "3")

    def test_a_date_or_a_mesh_is_not_a_stage(self):
        self.assertEqual(self._stage(["Proppant: 5t 50/140 Sand",
                                      "Export 11/22/2030"]), "")

    def test_a_count_past_its_total_is_not_a_stage(self):
        self.assertEqual(self._stage(["14/12"]), "")

    def test_a_zone_caption_still_wins(self):
        self.assertEqual(self._stage(["Zone 7", "2/12"]), "7")


def _sheet(stage, page):
    return {"type": "series", "source": "CalFrac chart", "page": page,
            "meta": {"stage": stage, "date": "", "start_time": ""},
            "data": {"Tr Press": [1.0], "Slurry Rate": [1.0],
                     "WH Prop Conc": [1.0]}}


class OneSheetZonesLoseTheSheetName(unittest.TestCase):
    """#580: "1 Surface" -> "1" when the zone printed only that sheet."""

    def test_a_lone_surface_sheet(self):
        res = [_sheet("1 Surface", 10)]
        pipeline._pick_variant(res, [])
        self.assertEqual(res[0]["meta"]["stage"], "1")

    def test_a_lone_bottom_hole_sheet(self):
        res = [_sheet("4 BH", 10)]
        pipeline._pick_variant(res, [])
        self.assertEqual(res[0]["meta"]["stage"], "4")

    def test_a_pair_is_still_collapsed_to_one(self):
        res = [_sheet("2 Surface", 10), _sheet("2 BH", 11)]
        pipeline._pick_variant(res, [])
        self.assertEqual([r["meta"]["stage"] for r in res], ["2"])

    def test_an_unproven_reversed_pair_keeps_both_tags(self):
        res = [_sheet("5 BH", 10), _sheet("5 Surface", 11)]
        pipeline._pick_variant(res, [])
        self.assertEqual(sorted(r["meta"]["stage"] for r in res),
                         ["5 BH", "5 Surface"])

    def test_the_bare_number_already_taken_keeps_the_tag(self):
        res = [_sheet("6", 9), _sheet("6 Surface", 10)]
        pipeline._pick_variant(res, [])
        self.assertEqual(sorted(r["meta"]["stage"] for r in res),
                         ["6", "6 Surface"])


def _zones(n_zones, zone_min=40, ball_min=4.0, extra_pause=False):
    """Made-up multi-zone pumping, 1 s samples.

    Each zone: 1 min pad at full rate, sand for 25 min, an 8 min flush at
    full rate, then the rate drops to a ball-drop rate for `ball_min` minutes
    — too short for the rate alone at the 5-minute minimum — before the next
    zone. The concentration pause (flush + ball drop + pad) is 13 minutes
    and its middle falls in the flush, a minute and a half before the rate
    comes down: the shape of 00256 p50.
    With `extra_pause`, every zone also stops its sand for 6 minutes mid-way
    at full rate (a sweep): a concentration pause with no pumping break."""
    rate, conc, breaks = [], [], []
    for z in range(n_zones):
        seg_r = []
        seg_c = []
        seg_r += [8.0] * 60
        seg_c += [0.0] * 60
        if extra_pause:
            seg_r += [8.0] * 600 + [8.0] * 360 + [8.0] * 600
            seg_c += [150.0] * 600 + [0.0] * 360 + [250.0] * 600
        else:
            seg_r += [8.0] * 1500
            seg_c += [200.0] * 1500
        seg_r += [8.0] * 480
        seg_c += [0.0] * 480
        if z < n_zones - 1:
            a = len(rate) + len(seg_r)
            seg_r += [1.2] * int(ball_min * 60)
            seg_c += [0.0] * int(ball_min * 60)
            breaks.append((a, len(rate) + len(seg_r)))
        rate += seg_r
        conc += seg_c
    n = len(rate)
    samples = np.arange(n, dtype=float)
    data = {"Slurry Rate": np.array(rate), "WH Prop Conc": np.array(conc),
            "Tr Press": np.where(np.array(rate) > 2, 40.0, 15.0)}
    return samples, data, breaks


class CutWhereThePumpsCameDown(unittest.TestCase):
    """#116/#115: a concentration-found boundary goes in the rate break."""

    def test_each_cut_lands_in_its_rate_break(self):
        samples, data, breaks = _zones(4)
        bounds = cp.split_page(samples, data, 4)
        self.assertIsNotNone(bounds)
        cuts = [b for _a, b in bounds[:-1]]
        for c, (lo, hi) in zip(cuts, breaks):
            self.assertTrue(lo <= c <= hi, (c, lo, hi))

    def test_the_flush_stays_with_its_zone(self):
        samples, data, breaks = _zones(3)
        bounds = cp.split_page(samples, data, 3)
        second = bounds[1]
        # the next zone opens at the ball-drop rate, not at full rate
        self.assertLess(data["Slurry Rate"][second[0]], 2.0)

    def test_without_a_rate_the_pause_middle_stands(self):
        samples, data, _breaks = _zones(3)
        data = {"WH Prop Conc": data["WH Prop Conc"]}
        self.assertIsNotNone(cp.split_page(samples, data, 3))


class PausesThatHoldAPumpingBreak(unittest.TestCase):
    """#114: more concentration pauses than zone changes."""

    def test_split_page_alone_cannot_choose(self):
        samples, data, _b = _zones(5, extra_pause=True)
        self.assertIsNone(cp.split_page(samples, data, 5))

    def test_the_pauses_with_a_rate_break_are_the_zone_changes(self):
        samples, data, breaks = _zones(5, extra_pause=True)
        bounds = cp.split_page_at_pumps(samples, data, 5)
        self.assertIsNotNone(bounds)
        self.assertEqual(len(bounds), 5)
        for (_a, c), (lo, hi) in zip(bounds[:-1], breaks):
            self.assertTrue(lo <= c <= hi, (c, lo, hi))

    def test_a_count_that_does_not_match_is_refused(self):
        samples, data, _b = _zones(5, extra_pause=True)
        self.assertIsNone(cp.split_page_at_pumps(samples, data, 7))

    def test_no_rate_no_split(self):
        samples, data, _b = _zones(5, extra_pause=True)
        self.assertIsNone(cp.split_page_at_pumps(
            samples, {"WH Prop Conc": data["WH Prop Conc"]}, 5))


if __name__ == "__main__":
    unittest.main()
