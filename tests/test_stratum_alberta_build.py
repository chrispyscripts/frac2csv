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


FACTS = ("STATUS", "WELLFLUID", "POOL", "CUM_OIL_VOL", "CUM_GAS_VOL", "CUM_WAT_VOL", "LICDATE", "PRODDATE", "STATDATE",
         "PROJFORMATION", "COMPLETIONCOMPANY")


def pha_text(wells):
    fields = ("WELLID", "WELLNAME", "COMPANY", "LICENSE", "TRAJECTORY", "TD", "TVD", "UTMZONE", "UTMX", "UTMY",
              "BottomUTMX", "BottomUTMY", "PROVINCE", "SPUDDATE", "SURFACE_UWI") + FACTS
    out = ["# Photon Systems ASCII Format", "", "struct WELL {"] + ["    " + f for f in fields] + ["}", ""]
    for name, fs in (("DIR_XYZ", ("TYPE", "UNITS", "X", "Y", "Z", "INCL", "AZIM")),
                     ("STAGES", ("NUMBER", "LABEL", "TOP", "BOT", "TYPE", "DATE")),
                     ("FRACTURES", ("NUMBER", "TOP", "BOT", "TYPE", "DATE")),
                     ("CLUSTERS", ("STAGENUMB", "CLUSTER", "PHASE", "TOP", "BOT", "STAGENAME", "NSHOTSM", "NSHOTSC"))):
        out += ["struct %s[ N ] {" % name] + ["    " + f for f in fs] + ["}", ""]
    for w in wells:
        e, n = E0 + w.get("de", 0.0), N0 + w.get("dn", 0.0)
        out.append('WELL "%s"  "%s"  "Test Energy Ltd."  "%s"  "Horizontal"  3800  2800  11  %s  %s  %s  %s  "AB"  '
                   '"2021-02-01"  "%s"' % (w["uwi"], w["name"], w["lic"], e, n, e, n + 1000, w["suwi"])
                   + "".join('  "%s"' % (w.get("facts") or {}).get(f, "") for f in FACTS))
        if w.get("survey"):
            out.append("DIR_XYZ 3")
            out += ["0  m  0.00  0.00  0.00  0.00  0.00", "0  m  0.00  0.00  2500.00  0.00  0.00",
                    "0  m  0.00  1000.00  2800.00  90.00  0.00"]
        if w.get("stages"):
            out.append("STAGES 1")
            out.append('1  "1"  3700.0  3750.0  "FRACTURED"  "2021-05-01"')
        cl = w.get("clusters", ['1  1  -999.25  3700.0  3701.0  "1"  6.0  24.0'] if w.get("stages") else [])
        if cl:
            out += ["CLUSTERS %d" % len(cl)] + cl
        fr = w.get("fractures") or []
        if fr:
            out += ["FRACTURES %d" % len(fr)] + fr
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


def export(path, wells, mtime):
    """a small export of the fields merge_exports weighs; WELLS: (uwi, td, prov, survey stations, stages)"""
    out = ["# Photon Systems ASCII Format", "struct WELL {", "    WELLID", "    LICENSE", "    TD", "    TVD", "    UTMZONE",
           "    UTMX", "    UTMY", "    BottomUTMX", "    BottomUTMY", "    PROVINCE", "    SURFACE_UWI", "}",
           "struct DIR_XYZ[ N ] {", "    TYPE", "    UNITS", "    X", "    Y", "    Z", "    INCL", "    AZIM", "}",
           "struct STAGES[ N ] {", "    NUMBER", "    LABEL", "    TOP", "    BOT", "    TYPE", "    DATE", "}"]
    for uwi, td, prov, n_dir, n_st in wells:
        out.append('WELL "%s" "0999%s" %s 2800 11 %s %s %s %s "%s" "01-01-001-01W5"'
                   % (uwi, uwi[5:8], td, E0, N0, E0, N0 + 1000, prov))
        if n_dir:
            out.append("DIR_XYZ %d" % n_dir)
            out += ["0 m 0.00 %.2f %.2f %.2f 0.00" % (1000.0 * i / (n_dir - 1), 2800.0 * i / (n_dir - 1), 90.0 * i / (n_dir - 1))
                    for i in range(n_dir)]
        if n_st:
            out.append("STAGES %d" % n_st)
            out += ['%d "%d" %.1f %.1f "FRACTURED" "2021-05-01"' % (k + 1, k + 1, 3700.0 - 50 * k, 3740.0 - 50 * k) for k in range(n_st)]
    with open(path, "w") as f:
        f.write("\r\n".join(out) + "\r\n")
    os.utime(path, (mtime, mtime))


class Merge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.old, self.new = os.path.join(t, "a", "old.pha"), os.path.join(t, "b", "new.pha")
        os.makedirs(os.path.dirname(self.old))
        os.makedirs(os.path.dirname(self.new))
        export(self.old, [("100010100101W500", 3800, "AB", 3, 4), ("100030300303W600", 2000, "BC", 5, 0)], 1000)
        export(self.new, [("100010100101W500", 0, "AB", 6, 0), ("100020200202W500", 3500, "AB", 0, 2)], 2000)
        self.rep = A.Counter()
        self.wells = {BV.uwi_key(w["WELLID"]): w for w in A.merge_exports(A.pha_files([self.tmp.name]), self.rep)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_well_once_with_the_most_any_export_holds(self):
        w = self.wells["100010100101W500"]
        self.assertEqual(len(w["_sec"]["DIR_XYZ"]), 6)                 # the newer export's longer survey
        self.assertEqual(len(w["_sec"]["STAGES"]), 4)                  # the older export's stages
        self.assertEqual(w["_from"], "new.pha")                        # its fields from its survey's export
        self.assertEqual(w["TD"], "3800")                              # the newer one's 0 is no TD: filled
        self.assertEqual(self.rep["Alberta wells in more than one export"], 1)

    def test_a_well_in_one_export_and_another_province_left_out(self):
        self.assertIn("100020200202W500", self.wells)
        self.assertNotIn("100030300303W600", self.wells)
        self.assertEqual(self.rep["wells of another province (left out)"], 1)

    def test_the_merged_survey_reads_as_a_path(self):
        traj = BV.pha_trajectory(self.wells["100010100101W500"])[0]
        self.assertAlmostEqual(traj[-1][1], 2800.0)                    # TVD
        self.assertAlmostEqual(traj[-1][2], 1000.0, delta=1.0)         # 1 km north



def well(rows, be=E0 + 2000.0, bn=N0, tvd=2800.0):
    """an export well as parse_pha gives it: its surface at E0, N0, its bottom hole at BE, BN"""
    return {"WELLID": "100010100101W500", "UTMZONE": "11", "UTMX": str(E0), "UTMY": str(N0), "BottomUTMX": str(be),
            "BottomUTMY": str(bn), "TD": "5000", "TVD": str(tvd), "_sec": {"DIR_XYZ": [["0", "m"] + [str(x) for x in r] for r in rows]}}


def east(n=40, reach=2000.0, tvd=2800.0):
    """down to TVD, then a lateral east: (x, y, z, inc, az)"""
    rows = [(0.0, 0.0, tvd * i / 10, 0.0, 0.0) for i in range(11)]
    return rows + [(reach * i / n, 0.0, tvd, 90.0, 90.0) for i in range(1, n + 1)]


class SurveyChecked(unittest.TestCase):
    def test_a_survey_that_reaches_its_bottom_hole_is_drawn_as_it_is(self):
        p, rep = well(east()), A.Counter()
        A.check_survey(p, rep)
        self.assertEqual(len(p["_sec"]["DIR_XYZ"]), 51)
        self.assertNotIn("_traj", p)
        self.assertFalse(rep)

    def test_another_wells_survey_is_set_aside(self):
        rows = [(-x, y, z, i, (a + 180) % 360) for x, y, z, i, a in east()]      # runs west; the bottom hole is east
        p, rep = well(rows), A.Counter()
        A.check_survey(p, rep)
        self.assertEqual(p["_sec"]["DIR_XYZ"], [])
        self.assertIn("4000 m from that bottom hole", p["_path_from"])
        self.assertEqual(sum(rep.values()), 1)

    def test_no_azimuths_the_depths_laid_toward_the_bottom_hole(self):
        # the azimuth column holds MD; the X/Y the export worked out from it go nowhere
        rows, md = [], 0.0
        for i in range(11):
            md = 2800.0 * i / 10
            rows.append((0.0, 0.0, md, 0.0, md))
        for i in range(1, 41):
            rows.append((-5.0, 3.0, 2800.0, 90.0, 2800.0 + 50.0 * i))
        p, rep = well(rows), A.Counter()
        A.check_survey(p, rep)
        traj, lat0, lon0, lats, lons = p["_traj"]
        self.assertTrue(p["_estimated"])
        self.assertIn("no azimuths", p["_path_from"])
        la, lo = BV.utm_to_latlon(E0 + 2000.0, N0, 11)
        self.assertLess(math.hypot((lats[-1] - la) * 111320, (lons[-1] - lo) * 111320 * 0.6), 1.0)   # ends on the bottom hole
        self.assertAlmostEqual(traj[-1][0], 4800.0)                                                   # its own MD
        self.assertAlmostEqual(traj[-1][1], 2800.0)                                                   # and TVD

    def test_no_azimuths_but_stations_that_reach_the_bottom_hole_are_its_survey(self):
        rows = [(x, y, z, i, 2800.0 + 50.0 * k) for k, (x, y, z, i, _a) in enumerate(east())]       # depths for azimuths
        p, rep = well(rows), A.Counter()
        A.check_survey(p, rep)
        self.assertFalse(p.get("_estimated"))
        self.assertEqual(len(p["_sec"]["DIR_XYZ"]), 51)
        traj = BV.pha_trajectory(p)[0]
        self.assertAlmostEqual(traj[-1][5], 90.0)                                                     # heading east
        self.assertAlmostEqual(traj[-1][3], 2000.0, delta=5.0)                                        # 2 km east (grid vs true metres)
        self.assertAlmostEqual(traj[-1][0], 4800.0, delta=10.0)       # MD from its stations (+5.5 m: the 90° turn in one 50 m step)


def shifted(heading=60.0, reach=2000.0, tvd=2800.0, n=40):
    """the columns shifted one place: X/Y that go nowhere, TVD, then the
    azimuth (true north) where the inclination belongs and MD where the
    azimuth does; down to TVD (its azimuths whatever the tool read), then a
    lateral on HEADING. With the bottom hole that lateral reaches."""
    rows = [(0.0, 0.0, tvd * i / 10, (37.0 * i) % 360 if i < 10 else heading, tvd * i / 10) for i in range(11)]
    rows += [(-5.0, 3.0, tvd, heading, tvd + reach * i / n) for i in range(1, n + 1)]
    lat0, lon0 = BV.utm_to_latlon(E0, N0, 11)
    k = math.cos(math.radians(lat0))
    dn, de = reach * math.cos(math.radians(heading)), reach * math.sin(math.radians(heading))
    be, bn = A._to_utm(lat0 + dn / 111320, lon0 + de / (111320 * k), 11, E0 + de, N0 + dn)
    return rows, be, bn


class ShiftedColumns(unittest.TestCase):
    def test_azimuths_in_the_inclination_column_are_read_as_its_survey(self):
        rows, be, bn = shifted()
        p, rep = well(rows, be=be, bn=bn), A.Counter()
        A.check_survey(p, rep)
        self.assertFalse(p.get("_estimated"))
        self.assertEqual(len(p["_sec"]["DIR_XYZ"]), 51)
        self.assertEqual(sum(rep.values()), 1)
        traj, lat0, lon0, lats, lons = BV.pha_trajectory(p)
        la, lo = BV.utm_to_latlon(be, bn, 11)
        self.assertLess(math.hypot((lats[-1] - la) * 111320, (lons[-1] - lo) * 111320 * 0.65), 1.0)   # on the bottom hole
        self.assertAlmostEqual(traj[-1][1], 2800.0)                                                   # its TVD
        self.assertAlmostEqual(traj[-1][4], 90.0, delta=0.01)                                         # level in the lateral
        self.assertAlmostEqual(traj[-1][5], 60.0, delta=0.01)                                         # on its heading
        self.assertAlmostEqual(traj[5][4], 0.0, delta=0.01)                                           # straight down above

    def test_a_lateral_heading_east_is_read_so_too(self):
        # its lateral's azimuths (90) would fit as inclinations; the stations above it do not
        rows, be, bn = shifted(heading=90.0)
        p, rep = well(rows, be=be, bn=bn), A.Counter()
        A.check_survey(p, rep)
        self.assertFalse(p.get("_estimated"))
        self.assertAlmostEqual(BV.pha_trajectory(p)[0][-1][5], 90.0, delta=0.01)

    def test_shifted_columns_that_miss_the_bottom_hole_are_not_its_survey(self):
        rows, be, bn = shifted()
        p, rep = well(rows, be=E0 - 1500.0, bn=N0 + 800.0), A.Counter()     # another well's bottom hole
        A.check_survey(p, rep)
        self.assertTrue(p["_estimated"])
        self.assertIn("no azimuths", p["_path_from"])

    def test_a_second_check_changes_nothing(self):
        rows, be, bn = shifted()
        p, rep = well(rows, be=be, bn=bn), A.Counter()
        A.check_survey(p, rep)
        once = [tuple(r) for r in p["_sec"]["DIR_XYZ"]]
        A.check_survey(p, rep)
        self.assertEqual([tuple(r) for r in p["_sec"]["DIR_XYZ"]], once)


class SurveysMended(unittest.TestCase):
    """a well the set drew from an estimate, which a later export has a survey for"""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set = os.path.join(t, "set")
        tiny_set(self.set)
        self.px_path = os.path.join(self.set, "pads.json")
        px = json.load(open(self.px_path))
        ab = px["pads"][1]
        ab["wells"][0].update(est=1, stations=2)
        ab["wells"].append(dict(ab["wells"][0], wa="SKAB0999902", uwi="100/02-02-002-02W5/00"))
        json.dump(px, open(self.px_path, "w"))
        self.pf = os.path.join(self.set, "pads", ab["id"] + ".json")
        json.dump({"id": ab["id"], "name": ab["name"], "wells": [
            {"well": {"wa": "SKAB0999901", "td_m": 3000.0, "path_estimated": True, "path_from": "estimated"},
             "trajectory": {"md": [0.0, 3000.0]}, "stages": [{"top": 3700}], "logs": {"kept": 1}},
            {"well": {"wa": "SKAB0999902", "path_estimated": True}, "trajectory": {"md": [0.0, 3000.0]}}]}, open(self.pf, "w"))
        self.exports = os.path.join(t, "later")
        os.makedirs(self.exports)
        export(os.path.join(self.exports, "later.pha"),
               [("100010100101W500", 3800, "AB", 6, 0), ("100020200202W500", 3500, "AB", 0, 2)], 2000)
        self.rep = A.Counter()
        A.mend_surveys(self.set, A.pha_files([self.exports]), self.rep)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        return {r["wa"]: r for r in json.load(open(self.px_path))["pads"][1]["wells"]}

    def test_its_survey_draws_it_now(self):
        r = self.rows()["SKAB0999901"]
        self.assertEqual((r["est"], r["stations"]), (0, 6))
        la, _lo = BV.utm_to_latlon(E0, N0 + 1000.0, 11)
        self.assertAlmostEqual(r["path"][-1][1], la, places=5)              # ends on the bottom hole, 1 km north
        pw = json.load(open(self.pf))["wells"][0]
        self.assertEqual(len(pw["trajectory"]["md"]), 6)
        self.assertEqual(pw["well"]["path_from"], "survey (Photon export)")
        self.assertFalse(pw["well"]["path_estimated"])
        self.assertEqual(self.rep["wells now drawn from their survey"], 1)

    def test_only_its_path_changes(self):
        pw = json.load(open(self.pf))["wells"][0]
        self.assertEqual(pw["logs"], {"kept": 1})
        self.assertEqual(pw["stages"], [{"top": 3700}])
        wf = json.load(open(os.path.join(self.set, "wells", "SKAB0999901.json")))
        self.assertEqual(wf["comments"], [{"text": "kept"}])
        self.assertFalse(wf["well"]["path_estimated"])

    def test_a_well_no_export_has_a_survey_for_stays_estimated(self):
        self.assertEqual(self.rows()["SKAB0999902"]["est"], 1)
        self.assertTrue(json.load(open(self.pf))["wells"][1]["well"]["path_estimated"])

    def test_a_second_run_changes_nothing(self):
        before = open(self.pf).read()
        rep = A.Counter()
        A.mend_surveys(self.set, A.pha_files([self.exports]), rep)
        self.assertEqual(rep["Alberta wells drawn from an estimate"], 1)
        self.assertEqual(rep["wells now drawn from their survey"], 0)
        self.assertEqual(open(self.pf).read(), before)


class FactsAdded(unittest.TestCase):
    """--facts: the exports' production to date, dates and status onto the set's wells"""
    LEG = {"uwi": "102010100101W500", "name": "TEST LEG", "lic": "0999901", "suwi": "16-36-001-01W5", "de": 20.0,
           "survey": True}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set, self.out, self.exports = (os.path.join(t, x) for x in ("set", "out", "exports"))
        tiny_set(self.set)
        first = os.path.join(t, "first.pha")
        open(first, "w").write(pha_text([dict(self.LEG, facts={"STATUS": "Drilled And Cased", "WELLFLUID": "Not Applicable"})]))
        A.main(["--pha", first, "--set", self.set, "--out", self.out])
        os.makedirs(self.exports)
        older, newer = (os.path.join(self.exports, x) for x in ("older.pha", "newer.pha"))
        open(older, "w").write(pha_text([dict(self.LEG, facts={
            "STATUS": "Drilled And Cased", "WELLFLUID": "Not Applicable", "STATDATE": "2021-03-01", "POOL": "Test A",
            "CUM_OIL_VOL": "100.0", "CUM_GAS_VOL": "40.0", "CUM_WAT_VOL": "900.0", "LICDATE": "20210115",
            "PROJFORMATION": "Testzone", "COMPLETIONCOMPANY": "Test Frac"})]))
        open(newer, "w").write(pha_text([dict(self.LEG, facts={
            "STATUS": "Pumping", "WELLFLUID": "Crude Oil", "STATDATE": "2021-06-10", "PRODDATE": "2021-06-10",
            "CUM_OIL_VOL": "5200.5", "CUM_GAS_VOL": "0", "CUM_WAT_VOL": "1800.0", "LICDATE": "2021-01-15"})]))
        os.utime(older, (1e9, 1e9))
        os.utime(newer, (2e9, 2e9))
        self.rep = A.Counter()
        A.main(["--out", self.out, "--facts", "--pha", self.exports])
        self.pf = os.path.join(self.out, "pads", "sk-ab0999901.json")
        self.wf = os.path.join(self.out, "wells", "SKAB0999901-2.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_newest_export_gives_production_to_date_and_status(self):
        w = json.load(open(self.wf))["well"]
        self.assertEqual((w["cum_oil_m3"], w["cum_water_m3"]), (5200.5, 1800.0))
        self.assertEqual(w["cum_gas_e3m3"], 40.0)                         # the newer export's 0 is no volume
        self.assertEqual((w["status"], w["fluid"], w["status_date"]), ("Pumping", "Crude Oil", "2021-06-10"))
        self.assertEqual((w["licensed"], w["on_production"]), ("2021-01-15", "2021-06-10"))   # dates as YYYY-MM-DD
        self.assertEqual((w["licensed_for"], w["completion_company"], w["pool"]), ("Testzone", "Test Frac", "Test A"))

    def test_the_pad_file_holds_the_same_well(self):
        leg = next(w for w in json.load(open(self.pf))["wells"] if w["well"]["wa"] == "SKAB0999901-2")
        self.assertEqual(leg["well"], json.load(open(self.wf))["well"])

    def test_the_rest_of_the_well_file_is_kept(self):
        wf = json.load(open(self.wf))
        self.assertEqual(wf["pad"]["id"], "sk-ab0999901")
        self.assertEqual((wf["well"]["licence"], wf["well"]["td_m"]), ("0999901", 3800.0))

    def test_a_second_run_changes_nothing(self):
        pad, wf = open(self.pf).read(), open(self.wf).read()
        rep = A.Counter()
        A.add_facts(self.out, A.pha_files([self.exports]), rep)
        self.assertEqual(rep["wells whose facts changed"], 0)
        self.assertEqual((open(self.pf).read(), open(self.wf).read()), (pad, wf))


class AerWellsAdded(unittest.TestCase):
    """--aer-wells: the AER well list's pool and field for wells the exports gave none"""
    LEG = {"uwi": "102010100101W500", "name": "TEST LEG", "lic": "0999901", "suwi": "16-36-001-01W5", "de": 20.0,
           "survey": True}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set, self.out = os.path.join(t, "set"), os.path.join(t, "out")
        tiny_set(self.set)
        first = os.path.join(t, "first.pha")
        open(first, "w").write(pha_text([self.LEG]))
        A.main(["--pha", first, "--set", self.set, "--out", self.out])
        self.csv = os.path.join(t, "wells.csv")
        self.write([("102010100101W500", "TEST B", "TESTFIELD"), ("100010100101W500", "***", "DUVFIELD"),
                    ("100020200202W500", "ELSEWHERE", "ELSEFIELD")])        # a well not on the map
        self.rep = A.Counter()
        A.main(["--out", self.out, "--aer-wells", self.csv])
        self.pf = os.path.join(self.out, "pads", "sk-ab0999901.json")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rows):
        with open(self.csv, "w", newline="") as f:
            f.write("WellID,WellIdentifier,FieldName,PoolDepositName,LicenseeName\n")
            for u, pool, field in rows:
                f.write("ABWI%s,%s,%s,%s,Test Energy Ltd.\n" % (u, u, field, pool))

    def well(self, wa):
        return json.load(open(os.path.join(self.out, "wells", wa + ".json")))["well"]

    def test_a_well_with_no_pool_gets_the_aers(self):
        w = self.well("SKAB0999901-2")
        self.assertEqual((w["pool"], w["field"]), ("TEST B", "TESTFIELD"))
        leg = next(c for c in json.load(open(self.pf))["wells"] if c["well"]["wa"] == "SKAB0999901-2")
        self.assertEqual(leg["well"], w)

    def test_a_confidential_pool_is_no_pool(self):
        w = self.well("SKAB0999901")
        self.assertFalse(w.get("pool"))
        self.assertEqual(w["field"], "DUVFIELD")

    def test_a_pool_the_well_has_is_kept(self):
        self.write([("102010100101W500", "TEST C", "OTHERFIELD")])
        A.add_aer_wells(self.out, self.csv, A.Counter())
        self.assertEqual((self.well("SKAB0999901-2")["pool"], self.well("SKAB0999901-2")["field"]), ("TEST B", "TESTFIELD"))

    def test_a_second_run_changes_nothing(self):
        before = open(self.pf).read()
        A.add_aer_wells(self.out, self.csv, A.Counter())
        self.assertEqual(open(self.pf).read(), before)


class PerforationsAdded(unittest.TestCase):
    """--completions: the exports' CLUSTERS and FRACTURES onto the set's wells"""
    LEG = {"uwi": "102010100101W500", "name": "TEST LEG", "lic": "0999901", "suwi": "16-36-001-01W5", "de": 20.0,
           "survey": True, "stages": True}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set, self.out, self.exports = (os.path.join(t, x) for x in ("set", "out", "exports"))
        tiny_set(self.set)
        first = os.path.join(t, "first.pha")
        open(first, "w").write(pha_text([self.LEG]))
        A.main(["--pha", first, "--set", self.set, "--out", self.out])
        os.makedirs(self.exports)
        older, newer = (os.path.join(self.exports, x) for x in ("older.pha", "newer.pha"))
        open(older, "w").write(pha_text([dict(self.LEG, clusters=['1  1  -999.25  3700.0  3701.0  "1"  6.0  24.0'])]))
        open(newer, "w").write(pha_text([dict(self.LEG, clusters=[
            '1  1  -999.25  3700.0  3701.0  "1"  6.0  24.0',
            '1  2  -999.25  3720.0  3721.0  "1"  6.0  24.0',
            '1  3  60.0  3745.5  3746.0  "1"  6.0  -999.25',        # its shots not given
            '2  1  -999.25  3600.0  3601.0  "2"  6.0  24.0',        # no stage of the well holds it
            '3  1  -999.25  3900.0  3901.0  "3"  6.0  24.0'],       # past TD (3800 m): another well's
            fractures=['1  3700.0  3701.0  "JET PERFORATION"  2021-04-30',
                       '2  3720.0  3721.0  "JET PERFORATION"  2021-04-30'])]))
        os.utime(older, (1e9, 1e9))
        os.utime(newer, (2e9, 2e9))
        self.rep = A.Counter()
        A.add_completions(self.out, A.pha_files([self.exports]), self.rep)
        self.pf = os.path.join(self.out, "pads", "sk-ab0999901.json")
        self.wf = os.path.join(self.out, "wells", "SKAB0999901-2.json")

    def tearDown(self):
        self.tmp.cleanup()

    def leg(self):
        return next(w for w in json.load(open(self.pf))["wells"] if w["well"]["wa"] == "SKAB0999901-2")

    def test_the_well_file_holds_its_clusters_and_perforated_intervals(self):
        wf = json.load(open(self.wf))
        self.assertEqual([c["top"] for c in wf["clusters"]], [3600.0, 3700.0, 3720.0, 3745.5])   # the export with the most
        self.assertEqual((wf["clusters"][1]["stage"], wf["clusters"][1]["spm"], wf["clusters"][1]["shots"]), (1, 6.0, 24.0))
        self.assertIsNone(wf["clusters"][3]["shots"])
        self.assertEqual([(p["top"], p["type"]) for p in wf["perfs"]], [(3700.0, "JET PERFORATION"), (3720.0, "JET PERFORATION")])
        self.assertEqual((wf["well"]["clusters"], wf["well"]["perfs"]), (4, 2))
        self.assertEqual(self.rep["perforations deeper than their well's TD (left out)"], 1)

    def test_each_stage_counts_its_clusters_and_shots(self):
        w = self.leg()
        s = next(s for s in w["stages"] if s["n"] == 1)
        self.assertEqual((s["clusters"], s["shots"]), (3, 48.0))
        self.assertEqual((w["well"]["clusters"], w["well"]["perfs"]), (4, 2))
        self.assertEqual(self.rep["clusters in none of their well's stages"], 1)

    def test_a_second_run_changes_nothing(self):
        pad, wf = open(self.pf).read(), open(self.wf).read()
        A.main(["--completions", "--pha", self.exports, "--out", self.out])
        self.assertEqual((open(self.pf).read(), open(self.wf).read()), (pad, wf))


LAB = os.path.expanduser("~/dev/frac-wt/wellsight")
HAS_LAB = os.path.exists(os.path.join(LAB, "log_vocab.py"))


def survey_csv(azimuth=0.0, tvd_column=False):
    """an invented survey table: vertical to 2,500 m, built to horizontal by
    2,830 m, then a lateral to 3,620 m along AZIMUTH (it ends 1,000 m out)"""
    st = [(m, 0.0) for m in range(0, 2501, 100)] + [(2500 + i * 10, min(90.0, i * 90 / 33)) for i in range(1, 34)] \
        + [(m, 90.0) for m in range(2900, 3621, 60)]
    head = "MD,Inclination,Azimuth" + (",TVD" if tvd_column else "")
    # a TVD column copied from MD: what a misread table looks like
    return "\n".join([head] + ["%.1f,%.2f,%.2f%s" % (m, i, azimuth, ",%.1f" % m if tvd_column else "") for m, i in st]) + "\n"


@unittest.skipUnless(os.path.exists(os.path.join(LAB, "survey_tool.py")), "needs the Lab's survey tool")
class SurveyFilesUsed(unittest.TestCase):
    """--survey-files: survey reports and tables for wells drawn from an estimate"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set, self.out, self.dir = (os.path.join(t, x) for x in ("set", "out", "surveys"))
        tiny_set(self.set)
        pha = os.path.join(t, "ab.pha")
        open(pha, "w").write(pha_text([
            # no survey in the export: drawn from its surface to its bottom hole, 1,000 m north
            {"uwi": "100030300303W500", "name": "TEST EST", "lic": "0999960", "suwi": "01-03-003-03W5",
             "de": 50000.0, "dn": 0.0},
            {"uwi": "100040400404W500", "name": "TEST SURVEYED", "lic": "0999970", "suwi": "01-04-004-04W5",
             "de": 90000.0, "dn": 0.0, "survey": True}]))
        A.main(["--pha", pha, "--set", self.set, "--out", self.out])
        os.makedirs(os.path.join(self.dir, "100030300303W500"))
        for name, text in (("DS_0999960_00-01-03-003-03W5-0_1.csv", survey_csv(0.0)),            # the well's
                           ("DS_0999960_00-01-03-003-03W5-2_2.csv", survey_csv(90.0)),           # a leg going east
                           ("DS_0999960_00-01-03-003-03W5-0_3-misread.csv", survey_csv(0.0, True)),
                           ("DS_0999970_00-01-04-004-04W5-0_4.csv", survey_csv(0.0))):           # a surveyed well's
            open(os.path.join(self.dir, "100030300303W500", name), "w").write(text)
        self.rep = A.Counter()
        A.build_sk.use_lab(LAB)
        A.add_survey_files(self.out, self.dir, self.rep)

    def tearDown(self):
        self.tmp.cleanup()

    def row(self, wa):
        return next(w for p in json.load(open(os.path.join(self.out, "pads.json")))["pads"] for w in p["wells"]
                    if w["wa"] == wa)

    def pad_well(self, wa):
        pid = next(p["id"] for p in json.load(open(os.path.join(self.out, "pads.json")))["pads"]
                   for w in p["wells"] if w["wa"] == wa)
        return next(w for w in json.load(open(os.path.join(self.out, "pads", pid + ".json")))["wells"]
                    if w["well"]["wa"] == wa)

    def test_the_estimated_well_is_drawn_from_the_survey_that_ends_at_its_bottom_hole(self):
        w = self.pad_well("SKAB0999960")
        t = w["trajectory"]
        self.assertEqual(len(t["md"]), 72)
        self.assertAlmostEqual(t["ns"][-1], 1000.0, delta=2)
        self.assertAlmostEqual(t["ew"][-1], 0.0, delta=1)
        self.assertAlmostEqual(t["tvd"][-1], 2710.0, delta=2)
        self.assertEqual(w["well"]["path_from"], "survey report (DS_0999960_00-01-03-003-03W5-0_1.csv)")
        self.assertFalse(w["well"]["path_estimated"])
        self.assertEqual((self.row("SKAB0999960")["est"], self.row("SKAB0999960")["stations"]), (0, 72))
        self.assertEqual(self.rep["survey files whose own TVDs disagree (misread, passed over)"], 1)

    def test_a_well_drawn_from_its_survey_is_left_as_it_is(self):
        self.assertEqual(self.pad_well("SKAB0999970")["well"]["path_from"], "survey (Photon export)")

    def test_a_survey_ending_far_from_the_bottom_hole_is_not_used(self):
        for f in os.listdir(os.path.join(self.dir, "100030300303W500")):
            if f.endswith("_1.csv"):
                os.remove(os.path.join(self.dir, "100030300303W500", f))
        tmp_out = self.out + "-again"
        A.main(["--pha", os.path.join(self.tmp.name, "ab.pha"), "--set", self.set, "--out", tmp_out])
        rep = A.Counter()
        A.add_survey_files(tmp_out, self.dir, rep)
        self.assertEqual(rep["estimated wells whose survey files end far from their bottom hole (left estimated)"], 1)
        self.assertEqual(next(w for p in json.load(open(os.path.join(tmp_out, "pads.json")))["pads"]
                              for w in p["wells"] if w["wa"] == "SKAB0999960")["est"], 1)

    def test_a_second_run_changes_nothing(self):
        before = json.dumps(self.pad_well("SKAB0999960"))
        A.add_survey_files(self.out, self.dir, A.Counter())
        self.assertEqual(json.dumps(self.pad_well("SKAB0999960")), before)


class LogsMerged(unittest.TestCase):
    def test_each_kind_from_the_first_log_that_has_it_on_bins_spanning_both(self):
        a = {"bin": 2.0, "md0": 100.0, "n": 3, "src": [{"log": "las"}], "types": {"gamma": [1, 2, 3]}}
        b = {"bin": 2.0, "md0": 96.0, "n": 3, "src": [{"log": "printout"}],
             "types": {"gamma": [9, 9, 9], "rock": [0, 1, 2]}}
        m = A.merge_logs(a, b)
        self.assertEqual((m["md0"], m["n"]), (96.0, 5))
        self.assertEqual(m["types"]["gamma"], [None, None, 1, 2, 3])
        self.assertEqual(m["types"]["rock"], [0, 1, 2, None, None])
        self.assertEqual([x["log"] for x in m["src"]], ["las", "printout"])
        self.assertIs(A.merge_logs(a, None), a)


class CompassReport(unittest.TestCase):
    """compass_stations: a survey report whose station rows print out of line"""

    def test_a_row_is_its_md_and_the_numbers_just_below_it(self):
        try:
            import fitz
        except ImportError:
            self.skipTest("needs PyMuPDF")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "report.pdf")
        doc = fitz.open()
        pg = doc.new_page(width=640, height=900)
        xs = [70, 124, 177, 231, 277, 338, 390, 442, 511, 549, 601]
        for i in range(60):
            md = i * 50.0
            vals = [md, 1.5, 45.0 + i, md - 0.5, 700.0 - md, i * 0.9, i * 0.8, i * 1.1, 0.1, 0.2, 0.3]
            y = 60 + i * 13
            for j, (x, v) in enumerate(zip(xs, vals)):
                dy = 2.0 if j in (2, 8, 9) else 4.0 if j == 10 else 0.0     # the azimuth and rates a little lower
                text = "%.2f" % v
                pg.insert_text((x - len(text) * 2.2, y + dy), text, fontsize=7)
        doc.save(path)
        st = A.compass_stations(path)
        self.assertEqual(len(st), 60)
        self.assertEqual((st[5]["md"], st[5]["inc"], st[5]["azi"], st[5]["tvd"]), (250.0, 1.5, 50.0, 249.5))
        self.assertEqual((st[5]["ns"], st[5]["ew"]), (4.5, 4.0))



def reading(uwi, lic, seq, curves=(), rocks=(), shows=()):
    """a printout's reading as read_printouts.py writes it"""
    name = "%05d-%s-WL_%s__WLS.pdf" % (seq, uwi, lic)
    return name, {"file": name, "seq": "%05d" % seq, "uwi": uwi, "licence": lic, "maker": "WLS", "prov": "AB", "ok": True,
                  "depth": {"unit": "m", "top": 3000.0, "bottom": 3010.0},
                  "curves": [{"name": n, "kind": k, "unit": u, "top": 3000.0, "step": 1.0, "values": v} for n, k, u, v in curves],
                  "rocks": [{"top": a, "base": b, "rock": r, "name": r.title()} for a, b, r in rocks],
                  "shows": [{"depth": d, "term": t} for d, t in shows], "notes": ["TEST NOTE"]}


@unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
class LegPrintouts(unittest.TestCase):
    """a licence's legs whose printouts were filed under the UWI each had before
    its bottom hole was surveyed: matched by licence and event sequence"""
    def setUp(self):
        import gzip
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.pha, self.set, self.out, self.prt = (os.path.join(t, x) for x in ("ab.pha", "set", "out", "printouts"))
        tiny_set(self.set)
        legs = [{"uwi": "1020101001%sW5%s" % (lsd, seq), "name": "TEST LEG " + seq, "lic": "0999901",
                 "suwi": "16-36-001-01W5", "de": 20.0 * i, "survey": True}
                for i, (lsd, seq) in enumerate((("01", "00"), ("01", "02"), ("01", "03"), ("01", "04")), 1)]
        legs.append(dict(legs[3], uwi="103010100101W504", name="TEST LEG 04 TOO", de=100.0))   # a second /04
        open(self.pha, "w").write(pha_text(legs))
        A.main(["--pha", self.pha, "--set", self.set, "--out", self.out])
        os.makedirs(self.prt)
        gamma = [50.0 + i for i in range(11)]
        deep = reading("100090100101W503", "0999901", 3, [("Gamma", "gamma", "API", gamma)])
        for c in deep[1]["curves"]:
            c["top"] = 5000.0                                  # past its TD (3800 m): not this leg's alone
        for name, rec in (reading("100090100101W502", "0999901", 2, [("Gamma", "gamma", "API", gamma)]), deep,
                          reading("100090100101W504", "0999901", 4, [("Gamma", "gamma", "API", gamma)])):
            with gzip.open(os.path.join(self.prt, name[:-4] + ".json.gz"), "wt") as f:
                json.dump(rec, f)
        self.rep = A.Counter()
        A.build_sk.use_lab(LAB)
        A.add_printouts(self.out, self.prt, self.rep)

    def tearDown(self):
        self.tmp.cleanup()

    def logs(self, uwi):
        for fn in os.listdir(os.path.join(self.out, "pads")):
            for w in json.load(open(os.path.join(self.out, "pads", fn)))["wells"]:
                if w["well"].get("uwi") == uwi:
                    return w.get("logs")
        raise KeyError(uwi)

    def test_the_leg_gets_the_printout_filed_under_its_earlier_uwi(self):
        L = self.logs("102/01-01-001-01W5/02")
        self.assertEqual((L["md0"], L["types"]["gamma"][0]), (3000.0, 50.5))
        self.assertEqual(self.rep["wells matched by licence and event sequence (printouts under an earlier UWI)"], 1)

    def test_a_printout_past_the_legs_td_is_not_used(self):
        self.assertIsNone(self.logs("102/01-01-001-01W5/03"))
        self.assertEqual(self.rep["leg printouts reaching past their well's TD (not used)"], 1)

    def test_two_legs_with_that_event_sequence_get_neither(self):
        self.assertIsNone(self.logs("102/01-01-001-01W5/04"))
        self.assertIsNone(self.logs("103/01-01-001-01W5/04"))


@unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
class StripLogs(unittest.TestCase):
    def setUp(self):
        import gzip
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.pha, self.set, self.out, self.prt = (os.path.join(t, x) for x in ("ab.pha", "set", "out", "printouts"))
        tiny_set(self.set)
        with open(self.pha, "w") as f:
            f.write(pha_text([
                {"uwi": "102010100101W500", "name": "TEST LEG", "lic": "0999901", "suwi": "16-36-001-01W5", "de": 20.0,
                 "survey": True},
                {"uwi": "100020200202W500", "name": "TEST FAR", "lic": "0999950", "suwi": "01-02-002-02W5",
                 "de": 30000.0, "dn": 40000.0, "survey": True},
            ]))
        A.main(["--pha", self.pha, "--set", self.set, "--out", self.out])
        os.makedirs(os.path.join(self.prt, "LAT"))
        gamma = [50.0 + i for i in range(11)]
        leg = reading("102010100101W500", "0999901", 1, [("Gamma", "gamma", "API", gamma)],
                      [(3000.0, 3006.0, "sandstone"), (3006.0, 3010.0, "raw:TESTROCK")], [(3002.0, "good")])
        # the Porosity column's bars: rows every 0.1 m, 3000-3004 m, 12 % then 6 %
        leg[1]["porosity"] = {"top": 3000.0, "step": 0.1, "values": [12.0] * 20 + [6.0] * 20 + [None] * 61,
                              "column": "Porosity", "per_cell": 3.0, "cells": 8, "assumed": None}
        for name, rec in (
                leg,
                # filed under another UWI than the set has: matched by its licence
                reading("100020200202W502", "0999950", 2, [("Gamma", "gamma", "API", gamma)]),
                # a well with LAS logs keeps them
                reading("100010100101W500", "0999901", 3, [("Gamma", "gamma", "API", gamma)])):
            with gzip.open(os.path.join(self.prt, "LAT", name[:-4] + ".json.gz"), "wt") as f:
                json.dump(rec, f)
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB])
        self.ix = json.load(open(os.path.join(self.out, "index.json")))

    def tearDown(self):
        self.tmp.cleanup()

    def well(self, wa, pad):
        p = json.load(open(os.path.join(self.out, "pads", pad + ".json")))
        return next(w for w in p["wells"] if w["well"]["wa"] == wa)

    def test_a_well_gets_its_printouts_curves_rocks_and_shows(self):
        w = self.well("SKAB0999901-2", "sk-ab0999901")
        L = w["logs"]
        self.assertEqual((L["md0"], L["src"][0]["log"]), (3000.0, "printout"))
        self.assertEqual(L["types"]["gamma"][0], 50.5)                   # 2 m bins: the mean of 50 and 51
        rocks = [r for r, _ in self.ix["rocks"]]
        self.assertEqual(rocks[L["types"]["rock"][0]], "sandstone")
        self.assertEqual(rocks[L["types"]["rock"][3]], "raw:TESTROCK")    # 3006-3008 m
        self.assertIsNone(L["types"]["rock"][5])                         # past the rocks, gamma only
        self.assertEqual(set(rocks), {"sandstone", "raw:TESTROCK"})      # new rocks added to the set's list
        self.assertEqual(L["types"]["show"][1], 4)
        self.assertEqual(L["types"]["por"][:3], [12.0, 6.0, None])          # each 2 m bin's mean
        self.assertEqual(self.ix["types"]["por"]["u"], "%")
        wf = json.load(open(os.path.join(self.out, "wells", "SKAB0999901-2.json")))
        self.assertEqual((wf["well"]["log_from"], wf["log_notes"]), ("printout", ["TEST NOTE"]))
        row = next(w for p in json.load(open(os.path.join(self.out, "pads.json")))["pads"] for w in p["wells"]
                   if w["wa"] == "SKAB0999901-2")
        self.assertEqual(row["logs"], 1)
        irow = next(p for p in self.ix["pads"] if p["id"] == "sk-ab0999901")
        self.assertEqual(irow["logs"], 2)

    def test_matched_by_licence_when_one_well_holds_it(self):
        self.assertEqual(self.well("SKAB0999950", "sk-ab0999950")["logs"]["types"]["gamma"][0], 50.5)

    def test_a_well_with_las_logs_keeps_them(self):
        w = json.load(open(os.path.join(self.out, "wells", "SKAB0999901.json")))
        self.assertNotIn("log_from", w["well"])
        self.assertEqual(self.ix["types"]["gamma"]["wells"], 4)          # the set's 2, and 2 new

    def test_a_second_run_changes_nothing(self):
        before = json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json")))
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB])
        self.assertEqual(json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json"))), before)
        self.assertEqual(json.load(open(os.path.join(self.out, "index.json")))["types"]["gamma"]["wells"], 4)

    def las_beside(self):
        """the leg's LAS file: wireline gamma (90 API) and density, 2990-3020 m"""
        from test_stratum_duvernay_build import las_text
        rows = [[2990 + i * 0.5, 90.0, 2650.0] for i in range(61)]
        d = os.path.join(self.tmp.name, "las", "A")
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, "102010100101W500.0999901.3020-2990.las"), "w").write(
            las_text([("GR", "GAPI", "Gamma Ray"), ("RHOB", "K/M3", "Bulk Density")], rows, 2990, 3020))
        A.main(["--las", os.path.join(self.tmp.name, "las"), "--las-cache", os.path.join(self.tmp.name, "cache"),
                "--printouts", self.prt, "--out", self.out, "--lab", LAB])

    def test_las_and_printouts_side_by_side(self):
        before = self.well("SKAB0999901-2", "sk-ab0999901")["logs"]
        self.las_beside()
        w = self.well("SKAB0999901-2", "sk-ab0999901")
        L = w["logs"]
        self.assertEqual((L["md0"], L["bin"]), (2990.0, 2.0))
        self.assertEqual(L["types"]["gamma"][5], 90.0)                    # 3000-3002 m: the LAS's gamma, not the printout's
        self.assertGreater(len(L["types"]), len(before["types"]))         # the LAS's density beside
        self.assertEqual(L["types"]["rock"][5], before["types"]["rock"][0])   # the printout's rocks, where they were
        self.assertEqual(L["types"]["por"][5:7], [12.0, 6.0])
        self.assertEqual({x["log"] for x in L["src"]}, {"las", "printout"})
        self.assertEqual((w["well"]["log_from"], w["well"]["las_files"], w["well"]["printouts"]), ("las+printout", 1, 1))
        ix = json.load(open(os.path.join(self.out, "index.json")))
        self.assertEqual(ix["types"]["gamma"]["wells"], 4)                # the same well, counted once

    def test_las_twice_changes_nothing(self):
        self.las_beside()
        pad = open(os.path.join(self.out, "pads", "sk-ab0999901.json")).read()
        types = json.load(open(os.path.join(self.out, "index.json")))["types"]
        self.las_beside()
        self.assertEqual(open(os.path.join(self.out, "pads", "sk-ab0999901.json")).read(), pad)
        self.assertEqual(json.load(open(os.path.join(self.out, "index.json")))["types"], types)

    def test_a_printout_redo_leaves_las_wells_alone(self):
        self.las_beside()
        pad = open(os.path.join(self.out, "pads", "sk-ab0999901.json")).read()
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB, "--redo-printouts"])
        self.assertEqual(open(os.path.join(self.out, "pads", "sk-ab0999901.json")).read(), pad)

    def build_section_read_later(self):
        """the leg's other printout (its build section, 3010-3020 m) read after the first run"""
        import gzip
        name, rec = reading("102010100101W500", "0999901", 4, [("Gamma", "gamma", "API", [80.0 + i for i in range(11)])])
        rec["depth"] = {"unit": "m", "top": 3010.0, "bottom": 3020.0}
        rec["curves"][0]["top"] = 3010.0
        os.makedirs(os.path.join(self.prt, "BLD"))
        with gzip.open(os.path.join(self.prt, "BLD", name[:-4] + ".json.gz"), "wt") as f:
            json.dump(rec, f)

    def test_a_printout_read_later_is_added_only_when_asked(self):
        self.build_section_read_later()
        before = self.well("SKAB0999901-2", "sk-ab0999901")["logs"]
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB])
        self.assertEqual(self.well("SKAB0999901-2", "sk-ab0999901")["logs"], before)
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB, "--redo-printouts"])
        w = self.well("SKAB0999901-2", "sk-ab0999901")
        g = w["logs"]["types"]["gamma"]
        self.assertEqual(w["well"]["logs"], 2)
        self.assertEqual(g[0], 50.5)                                     # the lateral's printout, as before
        self.assertEqual(g[6], 82.5)                                     # 3012-3014 m: the build section's
        self.assertEqual(w["logs"]["types"]["rock"][0], before["types"]["rock"][0])
        ix = json.load(open(os.path.join(self.out, "index.json")))
        self.assertEqual(ix["types"]["gamma"]["wells"], 4)               # the same wells, counted once
        self.assertEqual(ix["types"]["por"]["wells"], self.ix["types"]["por"]["wells"])
        self.assertNotIn("log_from", json.load(open(os.path.join(self.out, "wells", "SKAB0999901.json")))["well"])

    def test_redo_twice_changes_nothing(self):
        self.build_section_read_later()
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB, "--redo-printouts"])
        pad = json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json")))
        ix = json.load(open(os.path.join(self.out, "index.json")))
        A.main(["--printouts", self.prt, "--out", self.out, "--lab", LAB, "--redo-printouts"])
        self.assertEqual(json.load(open(os.path.join(self.out, "pads", "sk-ab0999901.json"))), pad)
        self.assertEqual(json.load(open(os.path.join(self.out, "index.json")))["types"], ix["types"])


if __name__ == "__main__":
    unittest.main()
