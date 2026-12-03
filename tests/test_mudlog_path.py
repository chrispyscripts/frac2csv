"""A horizontal log's rock, read off its printout along the hole's path
(mudlog_pdf: section_track, _scale_rows, _path_from_line, rocks_from_path).
Synthetic tracks, words and pictures only.

Run: python3 -m unittest tests.test_mudlog_path
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import mudlog_pdf as M     # noqa: E402

SEC = {"title": "Well Bore Cross Section", "keys": {"rock"}, "x0": 100.0, "x1": 400.0}


def tile(d0, d1, rock, a0, a1, page=1, xref=0):
    return (d0, d1, a1 - a0, rock, "rock", a0, a1, page, xref)


def straight(across, top=1000.0, base=1100.0, how="line"):
    return {"how": how, "at": lambda md: across if top <= md <= base else None, "top": top, "base": base}


class Section(unittest.TestCase):
    def test_the_cross_section_column(self):
        tracks = [{"title": "Lithology", "keys": {"rock"}, "x0": 0, "x1": 40},
                  SEC, {"title": "Gamma ROP", "keys": {"curves"}, "x0": 400, "x1": 500}]
        self.assertIs(M.section_track(tracks), SEC)
        self.assertIsNone(M.section_track(tracks[:1]), "a strip log has no cross-section")


class Scale(unittest.TestCase):
    def test_a_row_printed_sideways(self):
        # "700.00 TVD 705.00 710.00": the word TVD lower down the log than its values,
        # and a station's values (after MD, TVD, INC, AZ) are no part of the scale
        k = 1
        words = [("700.00", 800.83, 412.2, (0, 0, k)), ("TVD", 802.26, 412.2, (0, 0, k + 1)),
                 ("705.00", 800.83, 268.2, (0, 0, k + 2)), ("710.00", 800.83, 124.2, (0, 0, k + 3)),
                 ("MD", 834.6, 371.2, (1, 0, 0)), ("850.00", 835.7, 371.2, (1, 0, 1)),
                 ("TVD", 836.9, 371.2, (1, 0, 2)), ("702.50", 838.1, 371.2, (1, 0, 3))]
        rows = M._scale_rows(words)
        self.assertEqual(len(rows), 1)
        d, slope, b = rows[0]
        self.assertAlmostEqual(d, 800.83)
        self.assertAlmostEqual(slope, -28.8, places=3)
        self.assertAlmostEqual(slope * 705.00 + b, 268.2, places=3)


class Line(unittest.TestCase):
    def test_the_thickest_line_is_the_path(self):
        lines = {((0, 0, 0), 2.24): [(1000.0, 1100.0, 250.0, 260.0)],
                 ((0, 0, 0), 1.5): [(1000.0, 1100.0, 150.0, 150.0)]}
        p = M._path_from_line(lines, 100.0)
        self.assertEqual(p["how"], "line")
        self.assertAlmostEqual(p["at"](1050.0), 255.0)
        self.assertIsNone(p["at"](990.0))

    def test_no_line_stands_out(self):
        lines = {((0, 0, 0), 1.44): [(1000.0, 1100.0, 250.0, 260.0), (1000.0, 1100.0, 150.0, 150.0),
                                     (1000.0, 1100.0, 300.0, 300.0)]}
        self.assertIsNone(M._path_from_line(lines, 100.0), "the path and the formation lines all alike")


class Rocks(unittest.TestCase):
    def test_the_bed_under_the_path(self):
        # a wide sandstone bed beside the hole, a thin shale bed it runs through
        tiles = [tile(1000, 1010, "sandstone", 100, 240), tile(1000, 1010, "shale", 240, 260),
                 tile(1000, 1010, "sandstone", 260, 400)]
        self.assertEqual(M.rocks_from_tiles(tiles)[0]["rock"], "sandstone", "the old rule: drawn widest")
        got = M.rocks_from_path(tiles, straight(250.0, 1000, 1010), SEC)
        self.assertEqual({r["rock"] for r in got}, {"shale"})
        self.assertAlmostEqual(got[0]["top"], 1000.0)
        self.assertAlmostEqual(got[-1]["base"], 1010.0)

    def test_a_band_split_by_share(self):
        # 70% shale, 30% sandstone side by side in a 20 pt band; the path runs over the sandstone
        tiles = [tile(1000, 1010, "shale", 240, 254), tile(1000, 1010, "sandstone", 254, 260)]
        self.assertEqual({r["rock"] for r in M.rocks_from_path(tiles, straight(257.0, 1000, 1010), SEC)}, {"sandstone"})
        band = M.rocks_from_path(tiles, straight(257.0, 1000, 1010, "stations"), SEC, band_pt=10)
        self.assertEqual({r["rock"] for r in band}, {"shale"}, "the rock filling most of the band")

    def test_no_picture_at_the_path(self):
        tiles = [tile(1000, 1010, "siltstone", 270, 290)]
        got = M.rocks_from_path(tiles, straight(250.0, 1000, 1010), SEC)
        self.assertEqual({r["rock"] for r in got}, set(), "20 pt away: nothing under the path or near it")
        tiles = [tile(1000, 1010, "siltstone", 256, 290)]
        self.assertEqual({r["rock"] for r in M.rocks_from_path(tiles, straight(250.0, 1000, 1010), SEC)}, {"siltstone"})

    def test_outside_the_path_no_rock(self):
        tiles = [tile(990, 1010, "shale", 240, 260)]
        got = M.rocks_from_path(tiles, straight(250.0, 1000, 1010), SEC)
        self.assertGreaterEqual(got[0]["top"], 1000.0 - 1e-9)


if __name__ == "__main__":
    unittest.main()
