"""build_fluor.py: the fluorescence in a well's sample descriptions, for the map
and the 3D view. Invented descriptions, wells and printout readings only.
"""
import gzip
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import build_fluor as F  # noqa: E402


class Grade(unittest.TestCase):
    CASES = [
        ("SS: lt gy, vf gr, bright gold fluorescence, instant streaming cut", 3),
        ("SS: wh, ptchy lt brn o stn w dull to mod yel flor w slow, wk, yelwh cut", 2),
        ("even bri yel flor, fast bluewh cut", 3),
        ("tr spotty dull yel flor", 1),
        ("dull yel flor w strong cut", 2),           # a strong cut lifts a dull fluorescence
        ("v slow wk milky cut", 1),                   # a cut alone
        ("fast streaming cut", 2),
        ("yellow fluorescent cut", 1),                # names the cut, not the sample's fluorescence
        ("even brn o stn, gold flor", 2),             # no strength stated
        ("LS: no vis por or shows; no flor", 0),
        ("SH: dk gy, NO SHOWS", 0),
        ("NSFOC", 0),
        ("no stain or flor", 0),
        ("dull strw mineral flor, nvs", 0),           # mineral fluorescence is not oil
        ("SLTST: gy, calc, rr pyr", None),            # says nothing of it
        ("", None),
    ]

    def test_cases(self):
        for text, want in self.CASES:
            with self.subTest(text=text):
                self.assertEqual(F.grade(text), want)


class Runs(unittest.TestCase):
    def test_overlaps_take_the_highest(self):
        r = F.runs([(100, 110, 1), (105, 120, 3), (120, 130, 0)])
        self.assertEqual(r, [[100.0, 105.0, 1], [105.0, 120.0, 3], [120.0, 130.0, 0]])

    def test_neighbours_merge(self):
        self.assertEqual(F.runs([(10, 20, 2), (20, 30, 2)]), [[10.0, 30.0, 2]])

    def test_positive_over_none(self):
        self.assertEqual(F.runs([(10, 20, 0), (10, 20, 2)]), [[10.0, 20.0, 2]])

    def test_sample_span(self):
        self.assertEqual(F.sample_span(500, 500), (500.0, 501.0))     # a single depth gets a metre
        self.assertEqual(F.sample_span(510, 500), (500.0, 510.0))
        self.assertEqual(F.sample_span(None, 3), (None, None))


class Sources(unittest.TestCase):
    def test_printout_descriptions_and_symbols(self):
        doc = {"ok": True, "depth": {"unit": "m"},
               "descriptions": [{"top": 800, "base": 805, "text": "SS: bright yel flor"},
                                {"top": 805, "base": 810, "text": "SH: gy"}],
               "shows": [{"depth": 900, "term": "fluorescence"}, {"depth": 950, "term": "cut"}, {"depth": 990, "term": "even"}]}
        items, n = F.from_printout(doc)
        self.assertEqual(n, 3)
        self.assertIn((800.0, 805.0, 3), items)
        self.assertIn((897.5, 902.5, 2), items)
        self.assertIn((947.5, 952.5, 1), items)

    def test_printout_in_feet_and_unread(self):
        items, _ = F.from_printout({"ok": True, "depth": {"unit": "ft"}, "descriptions": [{"top": 1000, "base": 1010, "text": "gold flor"}]})
        self.assertAlmostEqual(items[0][0], 304.8)
        self.assertEqual(F.from_printout({"ok": False, "descriptions": [{"top": 1, "base": 2, "text": "flor"}]}), ([], 0))

    def test_comments(self):
        items, n = F.from_comments([{"kind": "description", "top": 700, "base": 710, "text": "SS: dull flor"},
                                    {"kind": "note", "top": 650, "base": 650, "text": "TOP X: 650 m MD"}])
        self.assertEqual((items, n), ([(700.0, 710.0, 1)], 1))


class Paths(unittest.TestCase):
    TRAJ = {"md": [0, 1000, 1500, 2000, 2500], "lat": [55.0, 55.0, 55.001, 55.002, 55.003],
            "lon": [-117.0, -117.0, -117.0, -117.0, -117.0]}

    def test_path_md(self):
        path = [[-117.0, 55.0], [-117.0, 55.001], [-117.0, 55.003]]
        self.assertEqual(F.path_md(path, self.TRAJ), [0, 1500, 2500])

    def test_vertical(self):
        self.assertEqual(F.path_md([[-117.0, 55.0], [-117.0, 55.0]], {"md": [0, 900], "lat": [55, 55], "lon": [-117, -117]}), [0, 900])

    def test_runs_as_fractional_indices(self):
        pmd = [0, 1500, 2500]
        self.assertEqual(F.path_runs(pmd, [[1500, 2000, 3], [2000, 2500, 3], [100, 200, 0]]), [[1.0, 2.0, 3]])
        self.assertEqual(F.path_runs(pmd, [[750, 1500, 1]]), [[0.5, 1.0, 1]])


class Names(unittest.TestCase):
    def test_uwi_keys(self):
        self.assertEqual(F.norm_uwi("100/01-02-003-04W5/00"), "100010200304W500")
        self.assertEqual(F.norm_uwi("100010200304W500"), "100010200304W500")
        self.assertIsNone(F.norm_uwi("not a uwi"))


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f)


class Build(unittest.TestCase):
    """a two-pad set: an invented Alberta horizontal matched to a printout by its
    UWI, and an invented Saskatchewan vertical with described comments"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.set, self.pr = os.path.join(d, "set"), os.path.join(d, "printouts")
        os.makedirs(self.pr)
        traj = {"md": [0, 1000, 1500, 2000, 2500], "tvd": [0, 1000, 1400, 1450, 1460], "ns": [0] * 5, "ew": [0] * 5,
                "lat": [55.0, 55.0, 55.001, 55.002, 55.003], "lon": [-117.0] * 5}
        ab = {"wa": "SKAB9990001", "name": "TEST AB 1", "uwi": "100/01-02-003-04W5/00", "prov": "AB", "lateral": 1000,
              "path": [[-117.0, 55.0], [-117.0, 55.001], [-117.0, 55.003]], "comments": 0, "logs": 1}
        sk = {"wa": "SK9990002", "name": "TEST SK 2", "uwi": "", "lateral": 0, "path": [[-104.0, 50.0], [-104.0, 50.0]], "comments": 2, "logs": 0}
        write(os.path.join(self.set, "pads.json"), {"v": 1, "set": "sk", "pads": [
            {"id": "sk-ab9990001", "name": "A", "lat": 55, "lon": -117, "prov": "AB", "wells": [ab]},
            {"id": "sk-9990002", "name": "B", "lat": 50, "lon": -104, "wells": [sk]}]})
        write(os.path.join(self.set, "index.json"), {"v": 1, "pads": [{"id": "sk-ab9990001", "wells": 1}, {"id": "sk-9990002", "wells": 1}]})
        write(os.path.join(self.set, "pads", "sk-ab9990001.json"), {"id": "sk-ab9990001", "wells": [
            {"well": {"name": "TEST AB 1", "uwi": "100/01-02-003-04W5/00"}, "trajectory": traj, "logs": {"src": []}}]})
        write(os.path.join(self.set, "pads", "sk-9990002.json"), {"id": "sk-9990002", "wells": [
            {"well": {"name": "TEST SK 2", "uwi": ""}, "trajectory": {"md": [0, 900], "lat": [50, 50], "lon": [-104, -104]}, "logs": None}]})
        write(os.path.join(self.set, "wells", "SK9990002.json"), {"comments": [
            {"kind": "description", "top": 600, "base": 610, "text": "SS: dull yel flor"},
            {"kind": "description", "top": 610, "base": 620, "text": "SH: no shows"}]})
        reading = {"ok": True, "depth": {"unit": "m"}, "descriptions": [
            {"top": 1500, "base": 2000, "text": "SS: bright gold fluorescence"}, {"top": 2000, "base": 2500, "text": "SS: no flor"}], "shows": []}
        with gzip.open(os.path.join(self.pr, "00001-100010200304W500-WL_9990001__WLS.json.gz"), "wt") as f:
            json.dump(reading, f)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, *p):
        with open(os.path.join(self.set, *p)) as f:
            return json.load(f)

    def test_build_and_rerun(self):
        quiet = lambda *a: None
        s = F.build(self.set, self.pr, log=quiet)
        self.assertEqual((s["fluor"], s["described"], s["levels"]["3"], s["levels"]["1"]), (2, 2, 1, 1))
        rows = {w["wa"]: w for p in self.read("pads.json")["pads"] for w in p["wells"]}
        self.assertEqual(rows["SKAB9990001"]["fl"], 3)
        self.assertEqual(rows["SKAB9990001"]["flr"], [[1.0, 1.5, 3]])   # half way along the map path's second leg
        self.assertEqual(rows["SK9990002"]["fl"], 1)
        self.assertNotIn("flr", rows["SK9990002"])                     # a vertical well: a dot, no run
        e = self.read("pads", "sk-ab9990001.json")["wells"][0]
        self.assertEqual(e["fluor"]["iv"], [[1500.0, 2000.0, 3], [2000.0, 2500.0, 0]])
        self.assertEqual(e["fluor"]["src"], ["printout"])
        e2 = self.read("pads", "sk-9990002.json")["wells"][0]
        self.assertEqual(e2["fluor"]["iv"], [[600.0, 610.0, 1], [610.0, 620.0, 0]])
        idx = self.read("index.json")
        self.assertEqual({r["id"]: r.get("fl") for r in idx["pads"]}, {"sk-ab9990001": 1, "sk-9990002": 1})
        self.assertEqual(idx["fluor"]["wells"], 2)
        # rerunnable: the same answer, no fields doubled
        F.build(self.set, self.pr, log=quiet)
        self.assertEqual(self.read("pads", "sk-ab9990001.json")["wells"][0]["fluor"], e["fluor"])
        self.assertEqual(self.read("index.json")["fluor"], idx["fluor"])
        # and a run without the printouts takes the AB well's back out
        F.build(self.set, None, log=quiet)
        rows = {w["wa"]: w for p in self.read("pads.json")["pads"] for w in p["wells"]}
        self.assertNotIn("fl", rows["SKAB9990001"])
        self.assertNotIn("fluor", self.read("pads", "sk-ab9990001.json")["wells"][0])


if __name__ == "__main__":
    unittest.main()
