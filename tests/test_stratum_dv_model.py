"""web/scripts/build_dv_model.py: the AGS Duvernay property model along each
Alberta well of FracView's local set, and as maps.

The model and the wells here are invented: a 4 x 3 column basin of three
layers, written as iMOD IDF grids the way the AGS ships them.
"""
import json
import os
import struct
import sys
import tempfile
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import build_dv_model as DM  # noqa: E402

LAT0, LON0 = 54.0, -116.0
X0, Y0 = (float(v) for v in DM.tm_forward_np(np.array(LAT0), np.array(LON0)))
NC, NR, DX = 4, 3, 500.0
XMIN, YMAX = X0 - 1250.0, Y0 + 750.0      # the well sits mid-cell: column 2, row 1
HORIZONS = (-2000.0, -2015.0, -2020.0, -2030.0)
LAYERS = (  # toc wt %, phi, carb (fractions), facies
    (2.0, 0.05, 0.10, 10), (1.0, 0.02, 0.60, 9), (4.0, 0.07, 0.05, 8))


def write_idf(path, value, nodata_col=None):
    a = np.full((NR, NC), value, np.float32)
    if nodata_col is not None:
        a[:, nodata_col] = 1e30
    head = struct.pack("<3i", 1271, NC, NR) + struct.pack(
        "<7f", XMIN, XMIN + NC * DX, YMAX - NR * DX, YMAX, float(np.min(a)), float(np.max(a)), 1e30)
    head += bytes(4) + struct.pack("<2f", DX, DX)
    with open(path, "wb") as fh:
        fh.write(head + a.astype("<f4").tobytes())


def make_model(root):
    b = os.path.join(root, "West_shale_basin")
    imod = os.path.join(b, "iMOD")
    for k, h in enumerate(HORIZONS, 1):
        os.makedirs(os.path.join(imod, "layer_horizons"), exist_ok=True)
        write_idf(os.path.join(imod, "layer_horizons", f"{k}_LAYER_HORIZON.IDF"), h, nodata_col=3)
    for key, sub, _f, _d in DM.PROPS:
        os.makedirs(os.path.join(imod, sub), exist_ok=True)
        i = {"toc": 0, "toc_sd": 0, "phi": 1, "phi_sd": 1, "carb": 2, "carb_sd": 2, "facies": 3}[key]
        for k, layer in enumerate(LAYERS, 1):
            v = layer[i] / (10 if key.endswith("_sd") else 1)
            write_idf(os.path.join(imod, sub, f"{k}_PROPERTY_{key.upper()}.IDF"), v)
    os.makedirs(os.path.join(imod, "properties_2d"))
    write_idf(os.path.join(imod, "properties_2d", "PROPERTY_PGRAD_MEAN.IDF"), 16.5)
    write_idf(os.path.join(imod, "properties_2d", "PROPERTY_TGRAD_MEAN.IDF"), 34.0)
    write_idf(os.path.join(imod, "properties_2d", "PROPERTY_CGR_MEAN.IDF"), 120.0)
    return root


def make_set(root, wells):
    os.makedirs(os.path.join(root, "pads"))
    os.makedirs(os.path.join(root, "wells"))
    json.dump({"types": {"gamma": {"t": "Gamma ray", "u": "API", "wells": 1}}, "scales": {}, "pads": []},
              open(os.path.join(root, "index.json"), "w"))
    pad = {"id": "sk-ab0000001", "wells": []}
    for wa, lat, lon, tvd_end, prov in wells:
        W = {"wa": wa, "prov": prov, "elev_m": 1000.0, "licence": wa[4:]}
        T = {"md": [0.0, 3000.0, 3200.0], "tvd": [0.0, 3000.0, tvd_end],
             "lat": [lat] * 3, "lon": [lon] * 3}
        pad["wells"].append({"well": W, "trajectory": T, "stages": []})
        json.dump({"well": dict(W)}, open(os.path.join(root, "wells", wa + ".json"), "w"))
    json.dump(pad, open(os.path.join(root, "pads", "sk-ab0000001.json"), "w"))
    return root


def quiet(*a, **k):
    pass


class AlongTheWells(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.model = make_model(os.path.join(self.tmp.name, "model"))
        self.set = make_set(os.path.join(self.tmp.name, "set"), [
            ("SKAB0000001", LAT0, LON0, 3025.0, "AB"),     # through all three layers
            ("SKAB0000002", LAT0 + 1, LON0, 3025.0, "AB"),  # far from the model
            ("SK0000003", LAT0, LON0, 3025.0, "SK"),         # not an Alberta well
        ])
        self.basins = DM.load_basins(self.model, log=quiet)

    def tearDown(self):
        self.tmp.cleanup()

    def pad(self):
        return json.load(open(os.path.join(self.set, "pads", "sk-ab0000001.json")))

    def test_the_basin_reads(self):
        b = self.basins[0]
        self.assertEqual((b.g.nc, b.g.nr, b.nh), (NC, NR, 4))
        self.assertEqual(sorted(b.cols), ["cgr", "pgrad", "tgrad"])
        self.assertTrue(np.isnan(b.top[0, 3]))       # the no-data column

    def test_a_well_takes_the_cells_it_passes_through(self):
        DM.apply_to_set(self.set, self.basins, log=quiet)
        w = self.pad()["wells"][0]
        M = w["model"]
        self.assertEqual(M["bin"], 2.0)
        self.assertEqual(M["md0"], 3000.0)
        toc, zone = M["types"]["m:toc"], M["types"]["m:zone"]
        self.assertEqual(len(toc), M["n"])
        # MD 3000-3120 is the upper layer, 3120-3160 the middle, 3160-3200 the lower
        self.assertEqual((toc[0], zone[0]), (2.0, 10))
        self.assertEqual((toc[65], zone[65]), (1.0, 9))
        self.assertEqual((toc[-1], zone[-1]), (4.0, 8))
        self.assertEqual(M["types"]["m:phi"][0], 5.0)       # a fraction, as %
        self.assertEqual(M["types"]["m:carb"][65], 60.0)
        S = w["well"]["dv_model"]
        self.assertEqual(S["zone"], 10)
        self.assertEqual(S["zones"], {"8": 40, "9": 40, "10": 120})
        self.assertEqual((S["m"], S["basin"]), (200, "West"))
        self.assertAlmostEqual(S["toc"], (2.0 * 120 + 1.0 * 40 + 4.0 * 40) / 200, places=2)
        self.assertEqual((S["pgrad"], S["tgrad"], S["cgr"]), (16.5, 34.0, 120.0))
        self.assertNotIn("gor", S)
        wf = json.load(open(os.path.join(self.set, "wells", "SKAB0000001.json")))
        self.assertEqual(wf["well"]["dv_model"], S)

    def test_wells_outside_and_other_provinces_get_none(self):
        DM.apply_to_set(self.set, self.basins, log=quiet)
        far, sk = self.pad()["wells"][1:]
        self.assertNotIn("model", far)
        self.assertNotIn("dv_model", far["well"])
        self.assertNotIn("model", sk)

    def test_the_index_names_the_types(self):
        DM.apply_to_set(self.set, self.basins, log=quiet)
        ix = json.load(open(os.path.join(self.set, "index.json")))
        self.assertEqual(ix["types"]["m:toc"]["wells"], 1)
        self.assertEqual(ix["types"]["m:zone"]["t"], "Duvernay zone (AGS model)")
        self.assertIn("gamma", ix["types"])
        self.assertEqual(ix["zones"]["9"], "middle Duvernay carbonate")
        self.assertIn("m:toc", ix["scales"])
        self.assertNotIn("m:zone", ix["scales"])

    def test_run_twice_changes_nothing(self):
        DM.apply_to_set(self.set, self.basins, log=quiet)
        first = (self.pad(), json.load(open(os.path.join(self.set, "index.json"))))
        DM.apply_to_set(self.set, self.basins, log=quiet)
        self.assertEqual((self.pad(), json.load(open(os.path.join(self.set, "index.json")))), first)

    def test_a_well_that_moves_out_loses_its_model(self):
        DM.apply_to_set(self.set, self.basins, log=quiet)
        pf = os.path.join(self.set, "pads", "sk-ab0000001.json")
        pad = json.load(open(pf))
        pad["wells"][0]["trajectory"]["tvd"] = [0.0, 1000.0, 1100.0]     # now well above the Duvernay
        json.dump(pad, open(pf, "w"))
        DM.apply_to_set(self.set, self.basins, log=quiet)
        w = self.pad()["wells"][0]
        self.assertNotIn("model", w)
        self.assertNotIn("dv_model", w["well"])
        self.assertNotIn("dv_model", json.load(open(os.path.join(self.set, "wells", "SKAB0000001.json")))["well"])
        self.assertNotIn("m:toc", json.load(open(os.path.join(self.set, "index.json")))["types"])


class Maps(unittest.TestCase):
    def test_maps_are_written_on_web_mercator(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = make_model(os.path.join(tmp, "model"))
            basins = DM.load_basins(model, log=quiet)
            doc = DM.build_maps(basins, os.path.join(tmp, "out"), width=48, log=quiet)
            keys = [m["k"] for m in doc["maps"]]
            self.assertEqual(keys, ["toc", "phi", "carb", "pgrad", "tgrad", "cgr"])
            toc = doc["maps"][0]
            # every column holds the same layers: the thickness-weighted mean everywhere
            want = round((2.0 * 15 + 1.0 * 5 + 4.0 * 10) / 30, 2)
            self.assertEqual((toc["lo"], toc["hi"]), (want, want))
            (w, n), _, (e, s), _ = doc["bounds"]
            self.assertTrue(w < LON0 < e and s < LAT0 < n)
            from PIL import Image
            for theme in ("light", "dark"):
                im = Image.open(os.path.join(tmp, "out", "dv_props", f"toc-{theme}.png"))
                self.assertEqual(list(im.size), doc["size"])
                alpha = np.asarray(im)[..., 3]
                self.assertTrue((alpha == 255).any() and (alpha == 0).any())   # the no-data column is clear


if __name__ == "__main__":
    unittest.main()
