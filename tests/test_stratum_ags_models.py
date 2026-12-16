"""build_ags_models.py: the AGS formation models cut into tiles for the 3D view.

Invented grids and shapes only: a few cells in a made-up frame, no AGS file.
"""
import gzip
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import build_ags_models as M  # noqa: E402


def ascii_grid(path, x0, y0, cell, rows, nodata=-9999):
    """rows: north row first, as an Esri ASCII grid has them"""
    with open(path, "w") as f:
        f.write(f"ncols {len(rows[0])}\nnrows {len(rows)}\nxllcorner {x0}\nyllcorner {y0}\ncellsize {cell}\nNODATA_value {nodata}\n")
        for r in rows:
            f.write(" ".join(str(v) for v in r) + "\n")


def shp(records):
    """a polygon shapefile's bytes: records = [[ring [(x, y), ...], ...], ...]"""
    body = b""
    for i, rings in enumerate(records):
        pts = [p for r in rings for p in r]
        parts, k = [], 0
        for r in rings:
            parts.append(k)
            k += len(r)
        rec = struct.pack("<i4d2i", 5, 0, 0, 0, 0, len(rings), len(pts)) + struct.pack(f"<{len(parts)}i", *parts) \
            + b"".join(struct.pack("<2d", *p) for p in pts)
        body += struct.pack(">2i", i + 1, len(rec) // 2) + rec
    return b"\0" * 100 + body


class Projection(unittest.TestCase):
    def test_round_trip(self):
        for lat, lon in [(49.1, -110.2), (53.5, -117.2), (59.9, -119.8), (55.0, -115.0)]:
            e, n = M.tm_forward(lat, lon)
            la, lo = M.tm_inverse(e, n)
            # the series holds to a centimetre or so, even 5° off the meridian
            self.assertAlmostEqual(la, lat, places=6)
            self.assertAlmostEqual(lo, lon, places=6)

    def test_central_meridian(self):
        e, n = M.tm_forward(54.0, -115.0)
        self.assertAlmostEqual(e, 500000.0, places=3)        # the false easting on the meridian
        self.assertGreater(n, 5.9e6)


class Grids(unittest.TestCase):
    def test_ascii_grid_and_nodata(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "g.asc")
            ascii_grid(p, 1000, 2000, 50, [[1, 2, 3], [4, -9999, 6]])
            with open(p, "rb") as fh:
                hdr, a = M.read_ascii_grid(fh)
        self.assertEqual((hdr["ncols"], hdr["nrows"], hdr["cell"], hdr["x0"], hdr["y0"]), (3, 2, 50, 1000, 2000))
        self.assertEqual(a[0, 0], 1)
        self.assertTrue(math.isnan(a[1, 1]))

    def test_same_grid_is_flipped(self):
        G = {"x0": 0.0, "y0": 0.0, "cell": 10.0, "ncols": 2, "nrows": 3}
        a = np.array([[1, 2], [3, 4], [5, 6]], dtype=np.float32)      # north row first
        out = M.onto_grid(dict(G), a, G)
        self.assertEqual(out[0].tolist(), [5, 6])                     # row 0 the south row
        self.assertEqual(out[2].tolist(), [1, 2])

    def test_resampled_bilinear_and_empty_cells(self):
        G = {"x0": 0.0, "y0": 0.0, "cell": 10.0, "ncols": 4, "nrows": 1}
        # a source on a 20 m grid, offset: centres at x = 10, 30, 50
        hdr = {"x0": 0.0, "y0": -5.0, "cell": 20.0, "ncols": 3, "nrows": 1}
        a = np.array([[100, 200, np.nan]], dtype=np.float32)
        out = M.onto_grid(hdr, a, G)[0]
        # target centres 5, 15, 25, 35: 5 and 15 lie between source centres -10/10 and 10/30
        self.assertAlmostEqual(float(out[1]), 125.0, places=3)        # a quarter of the way from 100 to 200
        self.assertAlmostEqual(float(out[2]), 175.0, places=3)
        self.assertTrue(math.isnan(out[3]) or out[3] == 200)          # beside an empty cell: nearest decides


class Tiles(unittest.TestCase):
    def test_bytes_round_trip(self):
        st = np.arange(2 * 4 * 4, dtype=np.int16).reshape(2, 4, 4) - 10
        st[1, 2, 3] = M.NODATA
        b = M.tile_bytes(st)
        self.assertEqual(b[:2], b"\x1f\x8b")
        raw = gzip.decompress(b)
        self.assertEqual(raw[:4], b"FVM1")
        self.assertEqual(struct.unpack("<HH", raw[4:8]), (2, 4))
        back = M.read_tile(b)
        self.assertTrue((back == st).all())

    def test_build_pack_delta_and_tiles(self):
        G = {"x0": 0.0, "y0": 0.0, "cell": 100.0, "ncols": 5, "nrows": 3}
        with tempfile.TemporaryDirectory() as d:
            ags, out, work = os.path.join(d, "ags"), os.path.join(d, "out"), os.path.join(d, "work")
            for p in (ags, out, work):
                os.makedirs(p)
            top = [[500, 500, 500, 500, 500], [480, 480, 480, 480, 480], [460, 460, 460, 460, -9999]]
            mid = [[450, 450, 450, 450, 450], [440, 440, 440, 440, 440], [430, 430, 430, 430, 430]]
            ascii_grid(os.path.join(ags, "top.asc"), 0, 0, 100, top)
            ascii_grid(os.path.join(ags, "mid.asc"), 0, 0, 100, mid)
            spec = {"id": "tt", "name": "Test", "delta": True, "layers": [
                {"k": "tt_a", "t": "A top", "c": "#111111", "src": ["top.asc"]},
                {"k": "tt_b", "t": "B top", "c": "#222222", "src": ["mid.asc"]}]}
            e = M.build_pack(ags, spec, out, work, log=lambda *a: None, grid=G, tile=4)
            self.assertEqual(sorted(e["tiles"]), ["0-0", "1-0"])
            self.assertEqual(e["layers"][0]["range"], [460, 500])
            self.assertEqual(e["layers"][1]["dropped"], 1)          # B has a value under A's empty cell
            t = M.read_tile(open(os.path.join(out, "tiles", "tt", "0-0.bin"), "rb").read())
            self.assertEqual(t.shape, (2, 4, 4))
            self.assertEqual(int(t[0, 0, 0]), 460)                   # row 0 the south row
            self.assertEqual(int(t[1, 0, 0]), 460 - 430)             # B kept as metres below A
            self.assertEqual(int(t[1, 2, 0]), 500 - 450)
            self.assertEqual(int(t[0, 3, 0]), M.NODATA)              # past the grid's last row
            self.assertFalse(os.path.exists(os.path.join(work, "tt.i16")))


class Framework(unittest.TestCase):
    DESC = ("cmh_01_Q_sed_top.asc\t Continuous model horizon of the Sediment above bedrock (surficial deposits) top\n"
            "cmh_23_K_Ca_top.asc\t Continuous model horizon of the Cretaceous Cardium Formation top\n"
            "cmh_54_D_Dv_top.asc\t Continuous model horizon of the Devonian Duvernay and Muskwa formations top\n"
            "cmh_55_D_Ld_top.asc\t Continuous model horizon of the Devonian Leduc Formation top\n"
            "not a horizon line\n")

    def test_units_in_order(self):
        u = M.pgf_units(self.DESC)
        self.assertEqual([c for c, *_ in u], ["01", "23", "54", "55"])
        self.assertEqual(u[1][3], "K")
        self.assertEqual(u[3][3], "D")

    def test_pack_colours_and_delta(self):
        p = M.pgf_pack(self.DESC)
        self.assertTrue(p["delta"])
        k = {L["k"]: L for L in p["layers"]}
        self.assertEqual(k["pgf_54"]["c"], "#a0703c")               # the Duvernay's colour in both packs
        self.assertEqual(k["pgf_55"]["c"], "#3d8fd6")
        self.assertTrue(all(L["src"][0][1].endswith("_top.asc") for L in p["layers"]))


class Shelf(unittest.TestCase):
    def test_shapefile_rings_and_feature(self):
        # an invented square 4 km on a side in 10TM, clockwise (an outer), with a hole
        x0, y0 = 450000.0, 5950000.0
        outer = [(x0, y0), (x0, y0 + 4000), (x0 + 4000, y0 + 4000), (x0 + 4000, y0), (x0, y0)]
        hole = [(x0 + 1000, y0 + 1000), (x0 + 3000, y0 + 1000), (x0 + 3000, y0 + 3000), (x0 + 1000, y0 + 3000), (x0 + 1000, y0 + 1000)]
        recs = M.shp_polygons(io.BytesIO(shp([[outer, hole]])))
        self.assertEqual(len(recs), 1)
        self.assertEqual(len(recs[0]), 2)
        f = M.polygons_to_feature(recs[0], {"kind": "reef", "name": "Test reef"})
        self.assertEqual(f["geometry"]["type"], "Polygon")
        self.assertEqual(len(f["geometry"]["coordinates"]), 2)        # the outer and its hole
        lon, lat = f["geometry"]["coordinates"][0][0]
        la, lo = M.tm_inverse(x0, y0)
        self.assertAlmostEqual(lat, la, places=4)
        self.assertAlmostEqual(lon, lo, places=4)

    def test_simplify_keeps_corners(self):
        ring = [(0, 0)] + [(i * 10, 0.5 * (-1) ** i) for i in range(1, 100)] + [(1000, 0), (1000, 1000), (0, 1000), (0, 0)]
        s = M.simplify(ring, 5)
        self.assertLess(len(s), 10)
        self.assertIn((1000, 1000), s)

    def test_tiny_rings_dropped(self):
        tiny = [(0, 0), (0, 10), (10, 10), (10, 0), (0, 0)]
        self.assertIsNone(M.polygons_to_feature([tiny], {}))


class Index(unittest.TestCase):
    def test_index_doc(self):
        d = M.index_doc({"pgf": {"id": "pgf", "layers": []}, "dv": {"id": "dv", "layers": []}})
        self.assertEqual([p["id"] for p in d["packs"]], ["dv", "pgf"])
        self.assertEqual(d["grid"]["tile"], M.TILE)
        self.assertIn("Alberta Geological Survey", d["credit"])
        json.dumps(d)


if __name__ == "__main__":
    unittest.main()
