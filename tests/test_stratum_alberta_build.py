"""web/scripts/build_alberta.py: Alberta's wells from a province-wide Photon
export, added beside the Saskatchewan and Duvernay wells in FracView's local set.

Every well, licence, location and number here is invented: the export is not
public.
"""
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import build_alberta as A  # noqa: E402
import build_viking as BV  # noqa: E402

E0, N0 = 400000.0, 5500000.0            # an invented surface, NAD83 UTM 11
LAT0, LON0 = BV.utm_to_latlon(E0, N0, 11)


def pha_text(wells):
    fields = ("WELLID", "WELLNAME", "COMPANY", "LICENSE", "TRAJECTORY", "TD", "TVD", "UTMZONE", "UTMX", "UTMY",
              "BottomUTMX", "BottomUTMY", "PROVINCE", "SPUDDATE", "SURFACE_UWI")
    out = ["# Photon Systems ASCII Format", "", "struct WELL {"] + ["    " + f for f in fields] + ["}", ""]
    for name, fs in (("DIR_XYZ", ("TYPE", "UNITS", "X", "Y", "Z", "INCL", "AZIM")),
                     ("STAGES", ("NUMBER", "LABEL", "TOP", "BOT", "TYPE", "DATE")),
                     ("CLUSTERS", ("STAGENUMB", "CLUSTER", "PHASE", "TOP", "BOT", "STAGENAME", "NSHOTSM", "NSHOTSC"))):
        out += ["struct %s[ N ] {" % name] + ["    " + f for f in fs] + ["}", ""]
    for w in wells:
        e, n = E0 + w.get("de", 0.0), N0 + w.get("dn", 0.0)
        out.append('WELL "%s"  "%s"  "Test Energy Ltd."  "%s"  "Horizontal"  3800  2800  11  %s  %s  %s  %s  "AB"  '
                   '"2021-02-01"  "%s"' % (w["uwi"], w["name"], w["lic"], e, n, e, n + 1000, w["suwi"]))
        if w.get("survey"):
            out.append("DIR_XYZ 3")
            out += ["0  m  0.00  0.00  0.00  0.00  0.00", "0  m  0.00  0.00  2500.00  0.00  0.00",
                    "0  m  0.00  1000.00  2800.00  90.00  0.00"]
        if w.get("stages"):
            out.append("STAGES 1")
            out.append('1  "1"  3700.0  3750.0  "FRACTURED"  "2021-05-01"')
            out.append("CLUSTERS 1")
            out.append('1  1  -999.25  3700.0  3701.0  "1"  6.0  24.0')
    return "\r\n".join(out) + "\r\n"


def tiny_set(folder):
    """a set of one Saskatchewan pad and one Alberta (Duvernay) pad, a well each"""
    for sub in ("pads", "wells"):
        os.makedirs(os.path.join(folder, sub))
    row = lambda wa, uwi, lat, lon, prov: {"wa": wa, "name": wa, "uwi": uwi, "td": 3800, "tvd": 2800, "lateral": 1000,
                                           "lat": lat, "lon": lon, "stations": 3, "path": [[lon, lat]], "stages": 0,
                                           "ports": 0, "logs": 1, "ws": 0, "depth_intervals": 0, "summaries": 0,
                                           "file": None, "comments": 0, "est": 0, "prov": prov}
    pads = [{"id": "sk-999901", "name": "01-02-003-04W3", "lat": 50.0, "lon": -105.0, "prov": "",
             "wells": [row("SK999901", "", 50.0, -105.0, "")]},
            {"id": "sk-ab0999901", "name": "16-36-001-01W5", "lat": LAT0, "lon": LON0, "prov": "AB",
             "wells": [row("SKAB0999901", "100/01-01-001-01W5/00", LAT0, LON0, "AB")]}]
    json.dump({"v": 1, "set": "sk", "pads": pads}, open(os.path.join(folder, "pads.json"), "w"))
    json.dump({"v": 1, "set": "sk", "name": "Saskatchewan and Alberta (Duvernay)", "wells": 2, "source": "test",
               "left_out": {}, "types": {"gamma": {"t": "Gamma ray", "u": "API", "wells": 2}}, "scales": {}, "rocks": [],
               "pads": [{"id": p["id"], "name": p["name"], "set": "sk", "prov": p["prov"], "lat": p["lat"], "lon": p["lon"],
                         "wells": 1, "field": "", "operator": "Test", "years": [2019, 2019], "curves": 0, "logs": 1,
                         "stages": 0} for p in pads]},
              open(os.path.join(folder, "index.json"), "w"))
    for p in pads:
        json.dump({"id": p["id"], "name": p["name"], "wells": [{"well": {"wa": p["wells"][0]["wa"]}}]},
                  open(os.path.join(folder, "pads", p["id"] + ".json"), "w"))
        json.dump({"well": {"wa": p["wells"][0]["wa"]}, "pad": {"id": p["id"], "name": p["name"]}, "comments": [{"text": "kept"}]},
                  open(os.path.join(folder, "wells", p["wells"][0]["wa"] + ".json"), "w"))


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.pha, self.set, self.out = (os.path.join(t, x) for x in ("ab.pha", "set", "out"))
        tiny_set(self.set)
        with open(self.pha, "w") as f:
            f.write(pha_text([
                # the set's Duvernay well again: left as the set has it
                {"uwi": "100010100101W500", "name": "TEST DUV", "lic": "0999901", "suwi": "16-36-001-01W5", "survey": True},
                # a second leg under that licence, from the same pad
                {"uwi": "102010100101W500", "name": "TEST DUV LEG", "lic": "0999901", "suwi": "16-36-001-01W5",
                 "de": 20.0, "survey": True, "stages": True},
                # far off, with a location exception in its UWI and no survey
                {"uwi": "1W0010100101W600", "name": "TEST FAR", "lic": "0999950", "suwi": "01-01-001-01W6",
                 "de": 30000.0, "dn": 40000.0},
            ]))
        A.main(["--pha", self.pha, "--set", self.set, "--out", self.out])
        self.ix = json.load(open(os.path.join(self.out, "index.json")))
        self.px = json.load(open(os.path.join(self.out, "pads.json")))

    def tearDown(self):
        self.tmp.cleanup()

    def test_wells_the_set_has_are_kept_as_they_are(self):
        self.assertEqual(self.ix["wells"], 4)
        kept = json.load(open(os.path.join(self.out, "wells", "SKAB0999901.json")))
        self.assertEqual(kept["comments"][0]["text"], "kept")
        self.assertEqual(json.load(open(os.path.join(self.set, "index.json")))["wells"], 2)   # SET never changed
        self.assertEqual(self.ix["name"], "Saskatchewan and Alberta")

    def test_a_new_leg_joins_the_sets_pad_under_its_id(self):
        wf = json.load(open(os.path.join(self.out, "wells", "SKAB0999901-2.json")))
        self.assertEqual(wf["pad"], {"id": "sk-ab0999901", "name": "16-36-001-01W5"})
        pad = json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json")))
        self.assertEqual([w["well"]["wa"] for w in pad["wells"]], ["SKAB0999901", "SKAB0999901-2"])
        row = next(p for p in self.px["pads"] if p["id"] == "sk-ab0999901")
        self.assertEqual([w["wa"] for w in row["wells"]], ["SKAB0999901", "SKAB0999901-2"])
        irow = next(p for p in self.ix["pads"] if p["id"] == "sk-ab0999901")
        self.assertEqual((irow["wells"], irow["stages"], irow["years"]), (2, 1, [2019, 2021]))
        self.assertFalse(os.path.exists(os.path.join(self.out, "pads", "sk-ab0999901-2.json")))
        self.assertEqual(len(self.ix["pads"]), len(self.px["pads"]))

    def test_its_stages_say_where_they_came_from(self):
        pad = json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json")))
        st = pad["wells"][1]["stages"]
        self.assertEqual((len(st), st[0]["source"], st[0]["top_m"]), (1, "Photon export (Alberta)", 3700.0))

    def test_a_far_well_is_a_pad_of_its_own(self):
        wf = json.load(open(os.path.join(self.out, "wells", "SKAB0999950.json")))
        self.assertEqual(wf["pad"]["id"], "sk-ab0999950")
        self.assertEqual(wf["pad"]["name"], "01-01-001-01W6")
        self.assertEqual(wf["well"]["uwi"], "1W0/01-01-001-01W6/00")
        self.assertTrue(wf["well"]["path_estimated"])
        self.assertEqual(wf["well"]["prov"], "AB")


if __name__ == "__main__":
    unittest.main()
