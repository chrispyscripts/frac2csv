"""web/scripts/build_duvernay.py: Alberta wells from a Photon export and their
LAS logs, added beside the Saskatchewan wells in FracView's local set.

Every well, licence, location, curve and number here is invented: the export
and the logs are not public.
"""
import csv
import json
import math
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import build_sk as B  # noqa: E402
import build_duvernay as D  # noqa: E402

LAB = os.path.expanduser("~/dev/frac-wt/wellsight")
HAS_LAB = os.path.exists(os.path.join(LAB, "log_vocab.py")) and os.path.exists(os.path.join(LAB, "wellsight_symbols.py"))
if HAS_LAB:
    B.use_lab(LAB)
try:
    import pandas  # noqa: F401
    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

E0, N0 = 400000.0, 5500000.0            # an invented surface, NAD83 UTM 11


def pha_text(wells):
    """a small Photon export, the fields the Duvernay export carries"""
    fields = ("WELLID", "WELLNAME", "COMPANY", "LICENSE", "TRAJECTORY", "FIELD", "POOL", "FORMATION", "GRD", "KB", "TD", "TVD",
              "UTMZONE", "UTMX", "UTMY", "BottomUTMX", "BottomUTMY", "STATUS", "SPUDDATE", "RRDATE", "SURFACE_UWI")
    out = ["# Photon Systems ASCII Format", "", "struct WELL {"] + ["    " + f for f in fields] + ["}", ""]
    for name, fs in (("WELTOPS_MD", ("UNITS", "FMNDEPTH", "KEYNAME", "SNAME", "LNAME")),
                     ("DIR_XYZ", ("TYPE", "UNITS", "X", "Y", "Z", "INCL", "AZIM")),
                     ("STAGES", ("NUMBER", "LABEL", "TOP", "BOT", "TYPE", "DATE"))):
        out += ["struct %s[ N ] {" % name] + ["    " + f for f in fs] + ["}", ""]
    for w in wells:
        out.append('WELL "%s"  "%s"  "Test Energy Ltd."  "%s"  "Horizontal"  "Testfield"  "Test Shale Pool"  "Testshale"  '
                   '800.0  809.0  %s  %s 11  %s  %s  %s  %s  "Active"  "2019-02-01"  "2019-03-15"  "16-36-001-01W5"'
                   % (w["uwi"], w["name"], w["lic"], w["td"], w["tvd"], E0, N0, w.get("be", E0), w.get("bn", N0)))
        if w.get("tops"):
            out.append("WELTOPS_MD  %d" % len(w["tops"]))
            out += ['"M"  %.2f  "%s"  "%s"  "%s"' % (d, t, t, t) for t, d in w["tops"]]
        if w.get("xyz"):
            out.append("DIR_XYZ %d" % len(w["xyz"]))
            out += ["0  m  %.2f  %.2f  %.2f  %.2f  %.2f" % r for r in w["xyz"]]
        if w.get("stages"):
            out.append("STAGES %d" % len(w["stages"]))
            out += ['%d  "%d"  %.1f  %.1f  "FRACTURED"  "2019-05-0%d"' % (n, n, a, b, n) for n, a, b in w["stages"]]
    return "\r\n".join(out) + "\r\n"


def lateral(r=300.0, n=30, reach=1000.0):
    """straight down to 2500 m, a quarter circle to horizontal, then north"""
    st = [(0.0, 0.0, 0.0, 0.0, 0.0), (0.0, 0.0, 2500.0, 0.0, 0.0)]
    for i in range(1, n + 1):
        a = math.pi / 2 * i / n
        st.append((0.0, r * (1 - math.cos(a)), 2500.0 + r * math.sin(a), math.degrees(a), 0.0))
    st.append((0.0, r + reach, 2500.0 + r, 90.0, 0.0))
    return st


def las_text(curves, rows, strt, stop, step=0.5, std=True, version="2.0"):
    """a LAS file: curves [(mnem, unit, description)] after DEPT; rows of values"""
    out = ["~Version Information", "VERS.   %s : CWLS LOG ASCII STANDARD" % version, "WRAP.   NO : One line per depth step",
           "~Well Information", "STRT.m   %.2f : Start Depth" % strt, "STOP.m   %.2f : Stop Depth" % stop,
           "STEP.m   %.2f : Step" % step, "NULL.   -999.25 : NULL Value", "UWI .   100010100101W500 : Unique Well ID",
           "~Curve Information", "DEPT.m   : Measured Depth"]
    out += ["%s.%s   : %s" % c for c in curves]
    out += ["~ASCII"]
    out += ["  ".join("%.2f" % v for v in r) for r in rows]
    return "\n".join(out) + "\n"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class Curves(unittest.TestCase):
    def test_descriptions_lose_tool_codes_and_notes(self):
        self.assertEqual(D.clean_desc("(AIT-M)   (3IN)   Array Induction Resistivity"), "Array Induction Resistivity")
        self.assertEqual(D.clean_desc("Tension {F}"), "Tension")
        self.assertEqual(D.clean_desc("Gamma Ray 2 (borehole corr) | ORIG-mnem/unit GR/API"), "Gamma Ray 2 (borehole corr)")
        self.assertEqual(D.clean_desc("(resampled from 0.5 m data step) | ORIG-mnem/unit GR/API"), "")
        self.assertEqual(D.clean_desc("5 MGS Gamma Ray"), "MGS Gamma Ray")

    @unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
    def test_kinds(self):
        k = lambda *a: (D.curve_of(*a) or (None,))[0]
        self.assertEqual(k("GR_HRM", "GAPI", "Gamma Ray | ORIG-mnem/unit GR/API"), "gamma")
        self.assertEqual(k("GRX_HRM", "GAPI", "(resampled from 0.5 m data step) | ORIG-mnem/unit SGR/GAPI"), "gamma")
        self.assertEqual(k("AT90", "OHM.M", "(AIT-M) (3IN) ARRAY INDUCTION TWO FOOT RESISTIVITY A90"), "c:deep_resistivity")
        self.assertEqual(k("AT10", "OHM.M", "(AIT-M) (3IN) ARRAY INDUCTION TWO FOOT RESISTIVITY A10"), "c:shallow_resistivity")
        self.assertEqual(k("RHOZ", "K/M3", "STANDARD RESOLUTION FORMATION DENSITY"), "c:bulk_density")
        self.assertEqual(k("TNPH", "V/V", "THERMAL NEUTRON POROSITY"), "c:neutron_porosity")
        self.assertEqual(k("HURA", "PPM", "URANIUM CONCENTRATION"), "c:uranium")
        self.assertEqual(k("ROP", "m/hr", "Rate of Penetration"), "c:rop")
        # not geology, or a depth: left out
        self.assertIsNone(D.curve_of("TENS", "LBF", "Tension {F}"))
        self.assertIsNone(D.curve_of("CCL", "MV", "CCL"))
        self.assertIsNone(D.curve_of("TVD", "M", "True Vertical Depth"))
        self.assertIsNone(D.curve_of("DEPTH", "m", "True Vertical Depth"))
        # a mud log's C1 is methane, never a caliper
        self.assertNotEqual(k("C1", "%", "Methane"), "c:caliper")

    @unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
    def test_units(self):
        self.assertEqual(D.unit_ok("G/C3", "kg/m3"), "convert")
        self.assertEqual(D.unit_ok(D.unit_of("KGM3"), "kg/m3"), "same")
        self.assertEqual(D.unit_ok("GAPI", "API"), "same")
        self.assertEqual(D.unit_ok("", "API"), "same")
        self.assertIsNone(D.unit_ok("furlongs", "API"))
        self.assertEqual(D.unit_ok(D.unit_of("PERC"), "%"), "same")
        self.assertEqual(D.unit_ok(D.unit_of("----"), "b/e"), "same")      # a PE with no unit
        self.assertIsNone(D.unit_ok(D.unit_of("----"), "mm"))               # a caliper with none: inches or mm?
        self.assertIsNone(D.unit_ok(D.unit_of(""), "%"))                    # a porosity with none: fraction or %?


@unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
class Runs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def gamma_file(self, name, lo, hi, value, std=True, extra=()):
        curves = [("GR_HRM" if std else "GR", "GAPI", "Gamma Ray | ORIG-mnem/unit GR/API" if std else "Gamma Ray")] + list(extra)
        rows = []
        d = lo
        while d <= hi + 1e-9:
            rows.append([d, value] + [10.0] * len(extra))
            d += 0.5
        p = os.path.join(self.dir, name)
        write(p, las_text(curves, rows, lo, hi))
        return p

    def test_one_copy_of_each_run(self):
        a = self.gamma_file("A/100010100101W500.las", 1000, 1100, 80)
        b = self.gamma_file("A/RenameLAS/100010100101W500.las", 1000, 1100, 80)      # the same bytes
        c = self.gamma_file("B/100010100101W500-INDEX-1.LAS", 1000, 1100, 80, std=False)  # as recorded
        d = self.gamma_file("B/100010100101W500-INDEX-2.LAS", 1000, 1100, 80, extra=[("RHOZ", "K/M3", "FORMATION DENSITY")])
        runs = D.choose_runs([a, b, c, d])
        self.assertEqual(len(runs), 2)                  # a (or b), and the file that adds density
        self.assertTrue(any(p == d for p, _, _ in runs))
        self.assertFalse(any(p == c for p, _, _ in runs))

    def test_the_first_file_wins_each_bin(self):
        a = self.gamma_file("100010100101W500.1.las", 1000, 1100, 80)      # the longer run: read first
        b = self.gamma_file("100010100101W500.2.las", 1050, 1120, 40, std=False)
        os.makedirs(os.path.join(self.dir, "cache"))
        f = D.bin_well(("100010100101W500", [a, b], os.path.join(self.dir, "cache")))
        r = json.load(open(f))
        L = r["logs"]
        self.assertEqual(L["md0"], 1000.0)
        g = L["types"]["gamma"]
        at = lambda md: g[int((md - L["md0"]) // L["bin"])]
        self.assertEqual(at(1060), 80)                  # both files: the first's
        self.assertEqual(at(1110), 40)                  # only the second's
        self.assertEqual(r["types"]["gamma"]["u"], "API")
        self.assertEqual(r["read"], 2)
        self.assertTrue(r["sample"]["gamma"])

    def test_units_are_the_kinds(self):
        p = os.path.join(self.dir, "100010100101W500.las")
        write(p, las_text([("RHOB", "G/C3", "Bulk Density"), ("ROP", "m/hr", "Rate of Penetration")],
                          [[1000 + i * 0.5, 2.5, 30.0] for i in range(9)], 1000, 1004))
        os.makedirs(os.path.join(self.dir, "cache"))
        r = json.load(open(D.bin_well(("100010100101W500", [p], os.path.join(self.dir, "cache")))))
        self.assertAlmostEqual(r["logs"]["types"]["c:bulk_density"][0], 2500, places=0)
        self.assertAlmostEqual(r["logs"]["types"]["c:rop"][0], 2.0, places=3)     # 30 m/h = 2 min/m

    @unittest.skipUnless(HAS_PANDAS, "pandas reads large files; the plain reader is the fallback")
    def test_both_readers_agree(self):
        p = self.gamma_file("100010100101W500.las", 1000, 1031, 0, extra=[("RHOB", "K/M3", "Bulk Density")])
        h = D.las_header(p)
        kinds = {1: ("gamma\t", "Gamma ray", "API", "GAPI"), 2: ("c:bulk_density\t", "Bulk density", "kg/m3", "K/M3")}
        a, b = D._bins_pandas(p, h, kinds), D._bins_plain(p, h, kinds)
        self.assertEqual({k: dict(v) for k, v in a.items()}, {k: dict(v) for k, v in b.items()})


class Paths(unittest.TestCase):
    def test_no_survey_goes_down_then_out(self):
        got = D.estimated_path({"UTMZONE": "11", "UTMX": str(E0), "UTMY": str(N0), "BottomUTMX": str(E0),
                                "BottomUTMY": str(N0 + 1500), "TD": "4500", "TVD": "2800"})
        traj, lat0, lon0, lats, lons = got
        self.assertEqual(len(traj), 3)
        self.assertAlmostEqual(traj[1][1], 2800)                 # the heel at TVD
        self.assertAlmostEqual(traj[1][0], 4500 - math.hypot(traj[2][2], traj[2][3]), places=3)
        self.assertAlmostEqual(traj[2][0], 4500)
        self.assertGreater(traj[2][2], 1400)                     # north
        self.assertEqual(B.heel_of(traj), traj[1][0])

    def test_a_vertical_stays_down(self):
        traj, *_ = D.estimated_path({"UTMZONE": "11", "UTMX": str(E0), "UTMY": str(N0), "BottomUTMX": str(E0 + 20),
                                     "BottomUTMY": str(N0), "TD": "2900", "TVD": "2890"})
        self.assertEqual(len(traj), 2)
        self.assertIsNone(B.heel_of(traj))


def tiny_sk_set(folder):
    """a Saskatchewan set of one pad, one well"""
    for sub in ("pads", "wells"):
        os.makedirs(os.path.join(folder, sub))
    well = {"wa": "SK999901", "name": "Test SK well", "uwi": "", "td": 1500, "tvd": 900, "lateral": 0, "lat": 50.0, "lon": -105.0,
            "stations": 2, "path": [[-105.0, 50.0], [-105.0, 50.0]], "stages": 0, "ports": 0, "logs": 1, "ws": 1,
            "depth_intervals": 0, "summaries": 0, "file": None, "comments": 3}
    json.dump({"v": 1, "set": "sk", "pads": [{"id": "sk-999901", "name": "01-02-003-04W3", "lat": 50.0, "lon": -105.0,
                                               "wells": [well]}]}, open(os.path.join(folder, "pads.json"), "w"))
    json.dump({"v": 1, "set": "sk", "name": "Saskatchewan", "center": [50.0, -105.0], "wells": 1, "bin_m": 2.0, "source": "test",
               "left_out": {}, "types": {"gamma": {"t": "Gamma ray", "u": "API", "wells": 1}, "rock": {"t": "Rock type", "u": "", "wells": 1}},
               "scales": {"gamma": {"lo": 10, "p50": 60, "hi": 150}}, "rocks": [["SS", "Sandstone"]],
               "pads": [{"id": "sk-999901", "name": "01-02-003-04W3", "set": "sk", "lat": 50.0, "lon": -105.0, "wells": 1,
                         "field": "", "operator": "Test Oil", "years": None, "curves": 0, "logs": 1, "stages": 0}]},
              open(os.path.join(folder, "index.json"), "w"))
    json.dump({"id": "sk-999901", "wells": []}, open(os.path.join(folder, "pads", "sk-999901.json"), "w"))
    json.dump({"well": {"wa": "SK999901"}, "comments": [{"top": 1, "base": 1, "text": "kept"}]},
              open(os.path.join(folder, "wells", "SK999901.json"), "w"))


@unittest.skipUnless(HAS_LAB, "needs the Lab's log_vocab")
class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.pha, self.las, self.sk, self.out = (os.path.join(t, x) for x in ("wells.pha", "las", "sk", "out"))
        self.summary = os.path.join(t, "summary.csv")
        write(self.pha, pha_text([
            {"uwi": "100/01-01-001-01W5/00", "name": "TEST HZ ONE", "lic": "0999901", "td": 3800, "tvd": 2800,
             "xyz": lateral(), "stages": [(1, 3700, 3750), (2, 3640, 3690)], "tops": [("TEST SHALE", 2795.0)]},
            {"uwi": "100/02-01-001-01W5/00", "name": "TEST HZ TWO", "lic": "0999902", "td": 4500, "tvd": 2800,
             "bn": N0 + 1500},
        ]))
        rows = [[2000 + i * 0.5, 50 + (i % 20)] for i in range(3000)]
        write(os.path.join(self.las, "A", "100010100101W500.0999901.3500-2000.las"),
              las_text([("GR_HRM", "GAPI", "Gamma Ray | ORIG-mnem/unit GR/API")], rows, 2000, 3499.5))
        write(os.path.join(self.las, "A", "RenameLAS", "100010100101W500.0999901.3500-2000.las"),
              las_text([("GR_HRM", "GAPI", "Gamma Ray | ORIG-mnem/unit GR/API")], rows, 2000, 3499.5))
        with open(self.summary, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["UWI", "StageNum", "TopD", "BotD", "AvgRate", "AvgP", "MaxRate", "MaxP", "F_ISIP", "F_BHISIP"])
            w.writerow(["Units", "", "(m)", "(m)", "(m3/min)", "(Mpa)", "(m3/min)", "(Mpa)", "(Mpa)", "(Mpa)"])
            w.writerow(["100010100101W500", "1", "3700", "3750", "8.5", "70.1", "10.2", "75.3", "40.0", "71.0"])
        tiny_sk_set(self.sk)
        D.main(["--pha", self.pha, "--las", self.las, "--summary", self.summary, "--set", self.sk, "--out", self.out,
                "--jobs", "1", "--lab", LAB])

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_set_keeps_its_wells_and_gains_the_alberta_ones(self):
        ix = json.load(open(os.path.join(self.out, "index.json")))
        self.assertEqual(ix["wells"], 3)
        ids = {p["id"] for p in ix["pads"]}
        self.assertIn("sk-999901", ids)
        self.assertIn("sk-ab0999901", ids)
        self.assertEqual(ix["types"]["gamma"]["wells"], 2)               # the SK well's and the AB well's
        self.assertEqual(ix["scales"]["gamma"], {"lo": 10, "p50": 60, "hi": 150})  # the set's own scale kept
        self.assertIn("rock", ix["types"])
        self.assertIn("Alberta", ix["name"])
        kept = json.load(open(os.path.join(self.out, "wells", "SK999901.json")))
        self.assertEqual(kept["comments"][0]["text"], "kept")
        # the set it was built from is never changed
        self.assertEqual(json.load(open(os.path.join(self.sk, "index.json")))["wells"], 1)

    def test_an_alberta_well(self):
        pads = json.load(open(os.path.join(self.out, "pads.json")))["pads"]
        row = next(w for p in pads for w in p["wells"] if w["wa"] == "SKAB0999901")
        self.assertEqual(row["prov"], "AB")
        self.assertEqual(row["logs"], 1)
        self.assertEqual(row["stages"], 2)
        wf = json.load(open(os.path.join(self.out, "wells", "SKAB0999901.json")))
        self.assertEqual(wf["well"]["licence"], "0999901")
        self.assertEqual(wf["well"]["uwi"], "100/01-01-001-01W5/00")
        self.assertFalse(wf["well"]["path_estimated"])
        self.assertEqual(wf["comments"][0]["text"], "TEST SHALE: 2795 m MD")
        self.assertEqual(wf["pad"]["name"], "16-36-001-01W5")              # named by its surface location
        pad = json.load(open(os.path.join(self.out, "pads", wf["pad"]["id"] + ".json")))
        w = next(x for x in pad["wells"] if x["well"]["wa"] == "SKAB0999901")
        self.assertEqual(w["logs"]["md0"], 2000.0)
        self.assertEqual(w["logs"]["src"][0]["log"], "las")
        self.assertEqual(len(w["logs"]["src"]), 1)                     # the renamed copy is not read twice
        st = {s["n"]: s for s in w["stages"]}
        self.assertEqual(st[1]["avg_rate_m3_min"], 8.5)
        self.assertEqual(st[1]["isip_mpa"], 40.0)
        self.assertNotIn("avg_rate_m3_min", st[2])                     # no summary row: left out (compact_well)
        self.assertEqual(st[2]["date"], "2019-05-02")

    def test_a_well_with_no_survey(self):
        wf = json.load(open(os.path.join(self.out, "wells", "SKAB0999902.json")))
        self.assertTrue(wf["well"]["path_estimated"])
        self.assertIn("estimated from the export", wf["well"]["path_from"])
        self.assertEqual(wf["well"]["logs"], 0)

    def test_a_second_run_reads_no_log_again(self):
        cache = self.out + "-cache"
        before = {f: os.path.getmtime(os.path.join(cache, f)) for f in os.listdir(cache)}
        D.main(["--pha", self.pha, "--las", self.las, "--set", self.sk, "--out", self.out, "--jobs", "1", "--lab", LAB])
        after = {f: os.path.getmtime(os.path.join(cache, f)) for f in os.listdir(cache)}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
