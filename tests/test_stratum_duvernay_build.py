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


LAB_HEAD = ["UWI", "STAGE", "DATETIME", "ELAPSED", "TIMESTAMP", "LABEL", "Tr Press", "Slurry Rate", "WH Prop Conc", "BH Prop Conc"]
LAB_UNITS = ["", "", "YYYY-mm-dd HH:MM:SS", "secs", "secs", "", "MPa", "m3/Min", "Kg/m3", "Kg/m3"]


def seconds_csv(path, charts, uwi="100010100101W500", head=LAB_HEAD, units=LAB_UNITS):
    """a treatment CSV: charts = [(label, "YYYY-mm-dd HH:MM:SS", seconds, f(t) -> the curve columns)];
    f returns None for a second with no row at all"""
    from datetime import datetime, timedelta
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(head)
        w.writerow(units)
        for i, (label, start, n, f) in enumerate(charts, 1):
            t0 = datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
            for t in range(n):
                vals = f(t)
                if vals is None:
                    continue
                at = t0 + timedelta(seconds=t)
                w.writerow([uwi, i, at.strftime("%Y-%m-%d %H:%M:%S"), "%.5f" % t, int(at.timestamp()), label] + list(vals))


def tiny_ab_set(folder):
    """a set of one Alberta well, stages 1 and 2 from its export, beside a Saskatchewan one"""
    for sub in ("pads", "wells"):
        os.makedirs(os.path.join(folder, sub))
    json.dump({"v": 1, "set": "sk", "pads": [
        {"id": "sk-999901", "name": "01-02-003-04W3", "wells": [{"wa": "SK999901", "uwi": "", "stages": 0}]},
        {"id": "sk-ab0999901", "name": "16-36-001-01W5", "prov": "AB",
         "wells": [{"wa": "SKAB0999901", "uwi": "100/01-01-001-01W5/00", "stages": 2, "prov": "AB"}]}]},
        open(os.path.join(folder, "pads.json"), "w"))
    json.dump({"v": 1, "set": "sk", "source": "test", "pads": []}, open(os.path.join(folder, "index.json"), "w"))
    json.dump({"id": "sk-ab0999901", "wells": [{"well": {"wa": "SKAB0999901"}, "stages": [
        {"n": 1, "label": "1", "top_m": 3700.0, "base_m": 3750.0}, {"n": 2, "label": "2", "top_m": 3640.0, "base_m": 3690.0}]}]},
        open(os.path.join(folder, "pads", "sk-ab0999901.json"), "w"))
    json.dump({"well": {"wa": "SKAB0999901"}, "pad": {"id": "sk-ab0999901"}, "stages": [], "units": {}},
              open(os.path.join(folder, "wells", "SKAB0999901.json"), "w"))


@unittest.skipUnless(HAS_PANDAS, "needs pandas")
class Seconds(unittest.TestCase):
    """the 1-second treatment CSVs, as stage charts"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = os.path.join(self.tmp.name, "sec", "100010100101W500-0999901-test.csv")
        seconds_csv(self.csv, [
            # stage 1: pressure steps 50..59 every ten seconds, no sand reading for its first 100 s
            ("1", "2019-05-01 08:00:00", 1000, lambda t: (50 + t % 10, 10.0, -999.25 if t < 100 else 200.0, 200.0)),
            # stage 2 in two parts, the second label with a trailing space: 2A, then 2B with no rows for 200 s
            ("2A ", "2019-05-02 09:30:00", 120, lambda t: (60.0, 12.0, 0.0, 0.0)),
            ("2B", "2019-05-02 10:00:00", 1200, lambda t: None if 200 <= t < 400 else (65.0, 12.5, 150.0, 150.0)),
            # no stage 9 in the export
            ("9", "2019-05-09 07:00:00", 300, lambda t: (70.0, 9.0, 0.0, 0.0)),
            # stage 1 charted a second time
            ("1", "2019-05-01 12:00:00", 300, lambda t: (55.0, 8.0, 0.0, 0.0)),
        ])
        self.export = {"1": {"top_m": 3700.0, "base_m": 3750.0}, "2": {"top_m": 3640.0, "base_m": 3690.0}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_charts_and_units(self):
        got = D.read_seconds(self.csv)
        self.assertEqual(got["uwi"], "100010100101W500")
        self.assertEqual([c["label"] for c in got["charts"]], ["1", "2A", "2B", "9", "1"])
        self.assertEqual(got["units"], {"press": "MPa", "rate": "m3/min", "wh_conc": "kg/m3", "bh_conc": "kg/m3"})
        self.assertEqual(got["dropped"], [])
        self.assertEqual((got["charts"][1]["date"], got["charts"][1]["start"]), ("2019-05-02", "09:30:00"))

    def test_a_chart_is_thinned_to_bin_means(self):
        s = D.chart_stage(D.read_seconds(self.csv)["charts"][0], self.export)
        self.assertEqual(s["step_s"], 3)                                # 999 s in at most 360 bins
        self.assertEqual(len(s["series"]["press"]), 334)
        self.assertEqual(s["series"]["press"][0], 51.0)                 # (50 + 51 + 52) / 3
        self.assertIsNone(s["series"]["wh_conc"][0])                    # -999.25: no reading
        self.assertEqual(s["series"]["wh_conc"][33], 200.0)             # 99 s is none, 100 and 101 are 200
        self.assertEqual(s["peaks"]["press"], 59.0)
        self.assertEqual((s["top_m"], s["base_m"], s["stage"], s["placed"]), (3700.0, 3750.0, "1", False))
        self.assertEqual(s["minutes"], round(999 / 60, 1))

    def test_a_gap_stays_a_gap_and_parts_stand_at_their_stage(self):
        charts = D.read_seconds(self.csv)["charts"]
        b = D.chart_stage(charts[2], self.export)
        self.assertEqual((b["label"], b["stage"], b["top_m"]), ("2B", "2", 3640.0))
        k = 300 // b["step_s"]
        self.assertIsNone(b["series"]["press"][k])                      # no rows from 200 to 400 s
        self.assertEqual(b["series"]["press"][0], 65.0)
        nine = D.chart_stage(charts[3], self.export)
        self.assertEqual((nine["stage"], nine["top_m"], nine["placed"]), (None, None, True))

    def test_other_headers_and_units(self):
        path = os.path.join(self.tmp.name, "png", "100010100101W500__other.csv")
        seconds_csv(path, [("1", "2019-05-01 08:00:00", 60, lambda t: (10000.0, 100.0, 50.0, 1.0))],
                    head=LAB_HEAD[:5] + ["STAGENAME", "TreatmentPressure", "SurryRate", "WHPropConc", "DHPropConc"],
                    units=["UNITS", "stage#", "YYYY-mm-dd HH:MM:SS", "secs", "secs", "stagename",
                           "psi", "units_SurryRate", "units_WHPropConc", "lb/gal"])
        got = D.read_seconds(path)
        s = D.chart_stage(got["charts"][0], {})
        self.assertAlmostEqual(s["peaks"]["press"], 68.948, places=3)   # 10,000 psi
        self.assertEqual(s["peaks"]["wh_conc"], 50.0)                   # no unit given: the series' own
        self.assertAlmostEqual(s["peaks"]["bh_conc"], 119.826, places=3)  # 1 lb/gal
        self.assertNotIn("rate", s["series"])                           # 100 "m3/min" is no slurry rate
        self.assertEqual(len(got["dropped"]), 1)

    def test_short_gaps_while_pumping_are_filled(self):
        s = {"press": [60.0, None, None, 66.0, None, None, None, None, 70.0],
             "rate": [10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
             "wh_conc": [0.0, None, 0.0, 200.0, None, 200.0, 0.5, None, 0.0]}
        filled = D.fill_gaps(s, 20)
        self.assertEqual(s["press"][1:3], [62.0, 64.0])                 # 40 s: a straight line
        self.assertEqual(s["press"][4:8], [None] * 4)                   # 80 s: too long, left
        self.assertEqual(filled["press"], [[1, 2]])
        self.assertIsNone(s["wh_conc"][1])                              # resting at nothing both sides: left
        self.assertEqual(s["wh_conc"][4], 200.0)
        self.assertEqual(filled["wh_conc"], [[4, 4]])
        idle = {"press": [5.0, None, 60.0], "rate": [0.0, None, 10.0]}
        self.assertEqual(D.fill_gaps(idle, 20), {})                     # the pumps off on one side
        self.assertIsNone(idle["press"][1])

    def test_a_chart_says_what_it_filled(self):
        path = os.path.join(self.tmp.name, "short", "100010100101W500-short.csv")
        # a 30 s dropout of every curve in the middle of a 20-minute stage
        seconds_csv(path, [("3", "2019-05-03 08:00:00", 1200,
                            lambda t: (-999.25,) * 4 if 600 <= t < 630 else (70.0 + t / 100.0, 12.0, 150.0, 150.0))])
        s = D.chart_stage(D.read_seconds(path)["charts"][0], {})
        self.assertEqual(set(s["filled"]), {"press", "rate", "wh_conc", "bh_conc"})
        self.assertTrue(all(v is not None for v in s["series"]["press"]))
        self.assertIn("filled with a straight line", s["notes"][-1])

    def test_charts_go_on_their_well_in_the_set(self):
        out = os.path.join(self.tmp.name, "set")
        tiny_ab_set(out)
        seconds_csv(os.path.join(self.tmp.name, "sec", "100090100101W500-nowell.csv"),
                    [("1", "2019-05-01 08:00:00", 60, lambda t: (50.0, 10.0, 0.0, 0.0))], uwi="100090100101W500")
        for _ in range(2):                                              # a second run replaces, never adds
            rep = D.Counter()
            done = D.add_curves(out, os.path.join(self.tmp.name, "sec"), rep)
        self.assertEqual(done, {"SKAB0999901": 5})
        self.assertEqual(rep["curve files with no well in the set (left out)"], 1)
        wf = json.load(open(os.path.join(out, "wells", "SKAB0999901.json")))
        self.assertEqual([s["label"] for s in wf["stages"]], ["1", "1 (2)", "2A", "2B", "9"])
        self.assertEqual(wf["well"]["charts"], 5)
        self.assertEqual(wf["file"], "100010100101W500-0999901-test.csv")
        self.assertEqual(wf["units"]["press"], "MPa")
        pad = json.load(open(os.path.join(out, "pads", "sk-ab0999901.json")))
        self.assertEqual(pad["wells"][0]["well"]["charts"], 5)
        self.assertEqual(len(pad["wells"][0]["stages"]), 2)             # the export's stages kept as they were
        rows = {w["wa"]: w for p in json.load(open(os.path.join(out, "pads.json")))["pads"] for w in p["wells"]}
        self.assertEqual(rows["SKAB0999901"]["charts"], 5)
        self.assertNotIn("charts", rows["SK999901"])
        src = json.load(open(os.path.join(out, "index.json")))["source"]
        self.assertEqual(src.count("treatment curves for 1 Duvernay wells"), 1)

    def test_a_gzipped_csv_reads_the_same(self):
        import gzip
        import shutil
        gz = os.path.join(self.tmp.name, "gz", "100010100101W500-0999901-test.csv.gz")
        os.makedirs(os.path.dirname(gz))
        with open(self.csv, "rb") as f, gzip.open(gz, "wb") as g:
            shutil.copyfileobj(f, g)
        a, b = D.read_seconds(self.csv), D.read_seconds(gz)
        self.assertEqual((b["uwi"], b["units"]), (a["uwi"], a["units"]))
        self.assertEqual([D.chart_stage(c, self.export)["series"] for c in b["charts"]],
                         [D.chart_stage(c, self.export)["series"] for c in a["charts"]])
        out = os.path.join(self.tmp.name, "set")
        tiny_ab_set(out)
        self.assertEqual(D.add_curves(out, os.path.dirname(gz), D.Counter()), {"SKAB0999901": 5})


if __name__ == "__main__":
    unittest.main()
