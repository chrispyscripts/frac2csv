"""A LogViewer printout stitched into one strip on the log's depth scale.

The printouts are made here, not read from a client file: Letter pages with a
header page, a log that starts low on the legend page, runs on from page to
page, a second depth column printed 9 pt off the gridlines, and round
fifty-metre labels printed 9 pt off as some TVD logs do. A horizontal log is
the same thing turned: depth across a landscape page.

Run: python3 -m unittest tests.test_wellsight_print
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import fitz
except ImportError:          # pragma: no cover
    fitz = None

if fitz:
    import wellsight_print as wp

PPM = 72 / 0.0254 / 240          # points per metre at 1:240


def tracks(pg, landscape, run, curve_color=(1, 0, 0), pinned=False):
    """LogViewer's tracks across a page: the curve track (dark borders, grey
    grid, a red curve in short strokes), then a lithology track (dark
    borders, no colour). Across = x on a portrait page, y on a landscape one.
    pinned: a black curve held at one reading in the curve track as well, a
    short stroke a reading (ROP at its scale's end, say)."""
    def line(a, b, c0, c1, color, width=0.7):
        if landscape:
            pg.draw_line((c0, a), (c1, b), color=color, width=width)
        else:
            pg.draw_line((a, c0), (b, c1), color=color, width=width)
    for a in (CURVE[0], CURVE[1], LITH[0], LITH[1]):
        line(a, a, 0, run, (0, 0, 0))
    for k in range(1, 10):
        x = CURVE[0] + k * (CURVE[1] - CURVE[0]) / 10
        line(x, x, 0, run, (0.5, 0.5, 0.5), 0.4)
    import math as _m
    for i in range(0, int(run) - 4, 4):
        x0 = 100 + 40 * _m.sin(i / 23.0)
        x1 = 100 + 40 * _m.sin((i + 4) / 23.0)
        line(x0, x1, i, i + 4, curve_color, 1.0)
    if pinned:
        for i in range(0, int(run) - 6, 6):
            line(PINNED, PINNED, i, i + 5.9, (0, 0, 0), 1.44)


PINNED = 70.0                                   # across, inside the curve track
CURVE, LITH = (40.0, 190.0), (420.0, 480.0)     # across the page, points


def printout(top, bottom, landscape=False, start_y=560.0, second_column=True,
             round_off=True, with_tracks=False, curve_color=(1, 0, 0), pinned=False,
             stored_turned=False):
    """A fake LogViewer printout, depth down (or across) the pages, and the
    true depth at the start of each of its pages. stored_turned: every page
    stored with /Rotate 90, as some printouts of horizontal logs are (drawn
    portrait, turned for viewing): its words and drawings come back in the
    page's own unturned coordinates, its rect turned."""
    doc = fitz.open()
    starts = {}
    W, H = (792, 612) if landscape else (612, 792)
    pg = doc.new_page(width=W, height=H)                # header page
    pg.insert_text((72, 100), "WELL NAME  TEST 1-1-1-1W4   KB 704.27   TD 1385")
    run = H if not landscape else W                      # page length along depth
    # first log page: legend above, log from start_along to the page end
    along0 = start_y if not landscape else 300.0
    d_at = top - along0 / PPM                            # depth at this page's 0 edge
    while True:
        pg = doc.new_page(width=W, height=H)
        starts[len(doc)] = d_at                          # 1-based page number
        if with_tracks:
            tracks(pg, landscape, run, curve_color, pinned)
        if d_at > bottom:
            break
        d_end = d_at + run / PPM
        first = int(max(top, d_at) // 5 + 1) * 5
        for d in range(first, int(min(bottom, d_end)) + 1, 5):
            c = (d - d_at) * PPM
            if not 4 < c < run - 4:
                continue
            off = 9.0 if (round_off and d % 50 == 0) else 0.0
            if landscape:
                pg.draw_line((c, 20), (c, H - 20), width=0.7)
                pg.insert_text((c + off - 9, 150), str(d), fontsize=8)
            else:
                pg.draw_line((20, c), (W - 20, c), width=0.7)
                # the depth track's label, centred on its gridline
                pg.insert_text((200, c + 3 + off), str(d), fontsize=8)
                if second_column:                       # a second column, 9 pt off
                    pg.insert_text((350, c + 12), str(d), fontsize=8)
        if top > d_at:                                   # legend above the log top
            pg.insert_text((72, 60), "LEGEND  Ss Sh Lmst", fontsize=8)
        d_at = d_end
        if d_at >= bottom:
            break
    if stored_turned:
        for pg in doc:
            pg.set_rotation(90)
    return doc.tobytes(), starts


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Scale(unittest.TestCase):
    """which row of numbers is the depth line, and the printout's scale"""

    def test_most_labels_not_most_pages(self):
        # two header pages each print a plot's axis (5 numbers, 3.16 m/pt);
        # the log itself is one long page of 151 labels at 0.085 m/pt
        self.assertAlmostEqual(wp.common_scale([(-3.156, 5), (-3.156, 5), (-0.0847, 151)]), -0.0847)
        # a paged log: its pages agree, one header page does not
        self.assertAlmostEqual(wp.common_scale([(0.085, 12)] * 5 + [(3.1, 5)]), 0.085)
        # pages a hair apart: their median, as before
        self.assertAlmostEqual(wp.common_scale([(0.0850, 12), (0.0851, 12), (0.0852, 12)]), 0.0851)

    def test_a_row_of_five_labels_before_a_track_scale(self):
        # 250 500 750 1000 (a track's scale) cover more depth than a short
        # log's 140 labels do; the row of five or more is the depth line
        scale_row = [(9885.0, 250.0), (9896.0, 500.0), (9907.0, 750.0), (9918.0, 1000.0)]
        depth_row = [(12610.0 + i * 8.15, 830.0 + 5 * i) for i in range(139)]
        self.assertGreater(wp._axis_key(depth_row), wp._axis_key(scale_row))
        # among rows of five or more, the one covering more depth (a
        # cross-section's TVD scale covers twenty metres)
        tvd = [(100.0 + i * 40, 1000.0 + 2 * i) for i in range(10)]
        self.assertGreater(wp._axis_key(depth_row), wp._axis_key(tvd))

    def test_one_page_the_row_of_most_labels(self):
        # a printout stitched into one page, its header's plot axis
        # (200 400 ... 1000, five labels) covering more depth than the
        # log's 137 labels (805 - 1485): on one page the log's row wins
        plot = [(9211.0 + i * 12, 200.0 * (i + 1)) for i in range(5)]
        depth_row = [(12355.0 + i * 9.36, 805.0 + 5 * i) for i in range(137)]
        self.assertGreater(wp._axis_key(plot), wp._axis_key(depth_row))          # a page of many
        self.assertGreater(wp._axis_key(depth_row, whole=True), wp._axis_key(plot, whole=True))


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Stitch(unittest.TestCase):
    def check(self, top, bottom, **kw):
        pdf, starts = printout(top, bottom, **kw)
        data, info = wp.stitch(pdf, top, bottom)
        # each page lands where it truly starts: a page placed by the wrong
        # column, or pulled by the off-line round labels, misses by 0.75 m
        for pl in info["placed"]:
            self.assertAlmostEqual(pl["from"], max(top, starts[pl["page"]]), delta=0.05,
                                   msg=f"page {pl['page']}")
        self.assertEqual(info["gaps"], [])
        self.assertAlmostEqual(info["pt_per_m"], PPM, delta=0.01)
        self.assertAlmostEqual(info["height_pt"], (bottom - top) * PPM, delta=0.5)
        self.assertLess(info["worst_seam_m"], 0.05)
        c = info["check"]
        self.assertGreater(c["labels"], 10)
        self.assertLess(c["median_m"], 0.05)
        self.assertNotIn(1, [p["page"] for p in info["placed"]])   # header left out
        return data, info

    def test_strip_log_runs_on_page_to_page(self):
        _, info = self.check(575, 815)
        self.assertIs(info["turned"], False)

    def test_log_starting_low_on_the_legend_page_is_placed_from_the_next(self):
        _, info = self.check(575, 815, start_y=740.0)
        first = info["placed"][0]
        self.assertEqual(first["from"], 575.0)
        self.assertTrue(first["inferred"])

    def test_one_depth_column_for_the_whole_printout(self):
        # the column on the gridlines, not the one printed 9 pt below them
        _, info = self.check(1230, 1415, second_column=True)
        self.assertLessEqual(info["check"]["median_m"], 0.02)

    def test_round_labels_printed_off_their_line_do_not_move_the_page(self):
        _, info = self.check(1060, 1383, round_off=True)
        self.assertGreaterEqual(info["check"]["within_0.1m"], 0.85)

    def test_pages_stored_turned_are_placed_whole(self):
        # their words and drawings come in the page's own coordinates, 792 pt
        # down, while pg.rect is the turned page, 612 pt down: taken for the
        # page's edges, each page ended 180 pt short (396 pt on a 1008 pt
        # page, 33 m at 1:240) and the strip had a gap on every page
        _, info = self.check(575, 815, stored_turned=True)
        self.assertGreater(len(info["placed"]), 2)

    def test_horizontal_log_turned_so_depth_runs_down(self):
        data, info = self.check(1330, 1970, landscape=True)
        self.assertEqual(info["depth_axis_on_page"], "across")
        pg = fitz.open(stream=data, filetype="pdf")[0]
        self.assertGreater(pg.rect.height, pg.rect.width)
        # turned a quarter right, its tracks run the other way across (#855)
        self.assertIs(info["turned"], True)

    def test_not_the_printout_of_this_log(self):
        with self.assertRaises(wp.NoDepthScale):
            wp.stitch(printout(575, 815)[0], 2000, 2400)

    def test_render_a_depth_window(self):
        data, info = self.check(575, 815)
        png = wp.render(data, 600, 650, info["top"], info["pt_per_m"], 10)
        self.assertTrue(png.startswith(b"\x89PNG"))



@unittest.skipUnless(fitz, "needs PyMuPDF")
class CurveTrack(unittest.TestCase):
    """For now the views show one compartment of the printout: the track the
    curves are drawn in."""
    def strip(self, landscape):
        pdf, _ = printout(1300, 1400, landscape=landscape, with_tracks=True)
        return wp.stitch(pdf, 1300, 1400)

    def test_the_curve_track_is_found_on_a_strip_log(self):
        data, info = self.strip(False)
        x0, x1 = info["curves_pt"]
        self.assertAlmostEqual(x1 - x0, CURVE[1] - CURVE[0], delta=1.0)

    def test_and_on_a_horizontal_log_turned_to_run_down(self):
        data, info = self.strip(True)
        x0, x1 = info["curves_pt"]
        self.assertAlmostEqual(x1 - x0, CURVE[1] - CURVE[0], delta=1.0)

    def test_only_that_track_is_drawn_and_cut(self):
        data, info = self.strip(False)
        png = wp.render(data, 1320, 1330, 1300, info["pt_per_m"], 20, None, tuple(info["curves_pt"]))
        pm = fitz.Pixmap(png)
        self.assertAlmostEqual(pm.width, round((CURVE[1] - CURVE[0]) * 20 / info["pt_per_m"]), delta=2)
        red = sum(1 for i in range(0, len(pm.samples), 3)
                  if pm.samples[i] > 200 and pm.samples[i + 1] < 80 and pm.samples[i + 2] < 80)
        self.assertGreater(red, 20)                      # the curve is in it
        cut = fitz.open(stream=wp.cut(data, *info["curves_pt"]), filetype="pdf")[0]
        self.assertAlmostEqual(cut.rect.width, CURVE[1] - CURVE[0], delta=1.0)

    def test_a_black_curve_found_by_its_slant(self):
        # a TVD gamma log draws its one curve in black
        pdf, _ = printout(1300, 1400, with_tracks=True, curve_color=(0, 0, 0))
        data, info = wp.stitch(pdf, 1300, 1400)
        x0, x1 = info["curves_pt"]
        self.assertAlmostEqual(x1 - x0, CURVE[1] - CURVE[0], delta=1.0)

    def test_a_curve_held_at_one_reading_is_not_a_border(self):
        # its short strokes make one long dark line down the track; taken
        # for a border, it split the track and the wrong part was shown
        for landscape in (False, True):
            pdf, _ = printout(1300, 1400, landscape=landscape, with_tracks=True, pinned=True)
            data, info = wp.stitch(pdf, 1300, 1400)
            x0, x1 = info["curves_pt"]
            self.assertAlmostEqual(x1 - x0, CURVE[1] - CURVE[0], delta=1.0)
            self.assertFalse(any(x0 + 1 < x < x1 - 1 for x in info["lines_pt"]), info["lines_pt"])

    def test_no_coloured_curve_no_track(self):
        pdf, _ = printout(1300, 1400)                    # gridlines and labels only
        data, info = wp.stitch(pdf, 1300, 1400)
        self.assertIsNone(info["curves_pt"])

    def test_borders_a_fraction_of_a_point_apart_page_to_page(self):
        # three pages placed half a point apart across the strip: each
        # border is three pieces on three x's, a quarter of the strip each
        doc = fitz.open()
        pg = doc.new_page(width=300, height=12000)
        for i, dx in enumerate((0.0, 0.5, 1.0)):
            for x in (50.0, 150.0, 250.0):
                pg.draw_line((x + dx, i * 3000), (x + dx, (i + 1) * 3000), color=(0, 0, 0), width=1)
        strip = fitz.open(stream=doc.tobytes(), filetype="pdf")[0]
        lines = wp.track_lines(strip)
        self.assertEqual(len(lines), 3, lines)
        for want, got in zip((50.0, 150.0, 250.0), lines):
            self.assertLessEqual(abs(want - got), 1.0)

    def test_a_strip_mostly_past_its_pages(self):
        # stitched far wider than the pages reach (a page's length each way on
        # a printout of a few very long pages): the borders run under 30% of
        # the strip, but most of what the pages cover
        pdf, _ = printout(1300, 1400, with_tracks=True)
        data, info = wp.stitch(pdf, 900, 1800)
        spg = fitz.open(stream=data, filetype="pdf")[0]
        self.assertLess(len(wp.track_lines(spg)), 2)    # measured against the strip alone
        self.assertGreaterEqual(len(info["lines_pt"]), 4)  # the two tracks' borders
        x0, x1 = info["curves_pt"]
        self.assertAlmostEqual(x1 - x0, CURVE[1] - CURVE[0], delta=1.0)


if __name__ == "__main__":
    unittest.main()
