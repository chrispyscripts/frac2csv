"""web/scripts/stage_tables.py: a completion report's stage tables (the Lab's
exports) as FracView stage numbers, and those put on the wells of a set.

Every well, number and table here is invented, in the layouts the Lab writes.
"""
import csv
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import stage_tables as T  # noqa: E402

BASE = "00001-100010100101W500_0999901_COMP"


def table(folder, kind, rows):
    path = os.path.join(folder, "%s-%s.csv" % (BASE, kind))
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)
    return path


class Tables(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_row_a_stage_in_its_own_units(self):
        p = table(self.d, "treatment-summary", [
            ["UWI", "Zone", "Stage Label", "Job Date", "Interval Top (m)", "Interval Bottom (m)", "Breakdown (kPa)",
             "ISIP (psi)", "Average (MPa)", "Maximum (MPa)", "Slurry Rate Average (bpm)", "Clean Total (bbl)",
             "Programmed (T)", "In Formation Proppant Total (kg)", "Pumped Proppant Total (T)", "Frac Gradient (kPa/m)"],
            ["100010100101W500", "1", "1", "2021-05-01 00:00:00", "3700.0", "3750.0", "45000", "4000", "55.0", "61.0",
             "50", "2000", "999", "60000", "61.0", "22.5"]])
        s = T.read_table(p)[1]
        self.assertEqual(s["breakdown_mpa"], 45.0)
        self.assertAlmostEqual(s["isip_mpa"], 27.579, places=3)          # 4,000 psi
        self.assertAlmostEqual(s["avg_rate_m3_min"], 7.949, places=3)    # 50 bbl/min
        self.assertAlmostEqual(s["fluid_m3"], 317.974, places=3)         # 2,000 bbl
        self.assertEqual((s["proppant_t"], s["proppant_pumped_t"]), (60.0, 61.0))   # the plan (999 t) is not read
        self.assertEqual((s["top_m"], s["base_m"], s["date"]), (3700.0, 3750.0, "2021-05-01"))
        self.assertEqual(s["frac_gradient_kpa_m"], 22.5)

    def test_engineering_data_by_its_column_names(self):
        p = table(self.d, "well-per-stage-engineering-data-trican", [
            ["UWI", "stage", "Stage Label", "date", "depth_m", "avg_mpa", "max_mpa", "rate_avg_m3min", "clean_vol_m3",
             "proppant_surface_t", "proppant_dh_t", "prop_sand_40_70_t", "proppant_types"],
            ["100010100101W500", "7", "7", "2021-05-03", "3400.0", "50.1", "58.0", "9.0", "400.0", "70.0", "69.5",
             "69.5", "Sand 40/70"]])
        s = T.read_table(p)[7]
        self.assertEqual((s["avg_pressure_mpa"], s["max_pressure_mpa"], s["avg_rate_m3_min"]), (50.1, 58.0, 9.0))
        self.assertEqual((s["fluid_m3"], s["proppant_t"], s["proppant_pumped_t"]), (400.0, 69.5, 70.0))
        self.assertEqual(s["top_m"], 3400.0)
        self.assertEqual(s["proppants"], [{"name": "sand 40/70", "pumped_t": None, "placed_t": 69.5}])

    def test_a_row_a_step_is_added_up(self):
        p = table(self.d, "stage-summary", [
            ["UWI", "Interval", "Date", "Interval Label", "Stage Number", "Description", "Pump Time (min)",
             "Avg Treating Pressure (MPa)", "Avg Slurry Rate (m³/min)", "Clean Volume (m³)", "Prop Mass (tonne)"],
            ["100010100101W500", "2", "2021-05-02", "2", "1", "Pad", "10", "40.0", "6.0", "60.0", "0"],
            ["100010100101W500", "2", "2021-05-02", "2", "2", "40/70 @ 100", "30", "60.0", "10.0", "300.0", "30.0"]])
        s = T.read_table(p)[2]                                            # by interval, not step number
        self.assertEqual((s["fluid_m3"], s["proppant_t"]), (360.0, 30.0))
        self.assertEqual(s["avg_pressure_mpa"], 55.0)                    # over pump time: (40*10 + 60*30) / 40
        self.assertEqual(s["avg_rate_m3_min"], 9.0)

    def test_a_proppant_table_by_type_takes_its_total_row(self):
        p = table(self.d, "proppant-by-zone-schlumberger", [
            ["UWI", "Zone", "Stage Label", "Date", "Start Time", "PROP TYPE", "DESIGN TOTAL (T)", "PLACED TOTAL (T)"],
            ["100010100101W500", "1", "1", "2021-05-01", "08:00:00", "40/70 Sand", "30.00", "30.00"],
            ["100010100101W500", "1", "1", "2021-05-01", "08:00:00", "30/50 Sand", "30.00", "29.00"],
            ["100010100101W500", "1", "1", "2021-05-01", "08:00:00", "", "60.00", "59.00"]])
        s = T.read_table(p)[1]
        self.assertEqual(s["proppant_t"], 59.0)                          # its blank-type total, not twice it
        self.assertEqual([x["name"] for x in s["proppants"]], ["40/70 Sand", "30/50 Sand"])

    def test_a_fluid_table_read_in_part_is_not_added_up(self):
        p = table(self.d, "fluid-by-interval-schlumberger", [
            ["UWI", "Interval", "Stage Label", "Date", "Start Time", "STAGE", "FLUID TYPE", "CLEAN TOTAL (m3)"],
            ["100010100101W500", "1", "1", "", "", "PAD", "Water", "80.0"],
            ["100010100101W500", "1", "1", "", "", "SLURRY", "Water", "500.0"],
            ["100010100101W500", "1", "1", "", "", "TOTAL", "", "580.0"],
            ["100010100101W500", "2", "2", "", "", "PUMPDOWN", "Water", "40.0"]])
        got = T.read_table(p)
        self.assertEqual(got[1]["fluid_m3"], 580.0)
        self.assertNotIn(2, got)                                         # stage 2's rows stop short: no total

    def test_stages_numbered_in_another_column(self):
        p = table(self.d, "treatment-summary-ifs", [
            ["UWI", "Interval", "Stage Label", "Top of Treatment (m)", "Surface ISIP (MPa)", "Total Prop (tonne)"]] + [
            ["100010100101W500", "Well 1-%d" % n, "1", str(4000.0 - 50 * n), "28.0", "80.0"] for n in range(1, 13)])
        got = T.read_table(p)
        self.assertEqual(sorted(got), list(range(1, 13)))                # not twelve rows summed as stage 1
        self.assertEqual((got[12]["top_m"], got[12]["proppant_t"]), (3400.0, 80.0))

    def test_what_no_stage_can_be_is_left_out(self):
        p = table(self.d, "interval-summaries", [
            ["UWI", "Interval", "Stage Label", "Post-Frac ISIP (MPa)", "Average Pressure (MPa)", "Breakdown Pressure (MPa)"],
            ["100010100101W500", "1", "1", "0.00", "999.0", "40.0"]])
        s = T.read_table(p)[1]
        self.assertEqual(s, {"breakdown_mpa": 40.0})

    def test_the_one_row_a_stage_summary_wins(self):
        steps = table(self.d, "stage-summary", [
            ["UWI", "Interval", "Interval Label", "Stage Number", "Pump Time (min)", "Avg Treating Pressure (MPa)",
             "Clean Volume (m³)"],
            ["100010100101W500", "1", "1", "1", "10", "50.0", "100.0"]])
        summ = table(self.d, "daily-stage-summary", [
            ["UWI", "Stage", "Stage Label", "Avg (MPa)", "ISIP (MPa)"],
            ["100010100101W500", "1", "1", "52.0", "30.0"]])
        log = table(self.d, "treatment-log", [
            ["UWI", "Interval", "Stage Number", "Blender Proppant Mass (tonne)"],
            ["100010100101W500", "1", "1", "500.0"]])
        s = T.read_report([steps, summ, log], BASE)[1]
        self.assertEqual((s["avg_pressure_mpa"], s["isip_mpa"], s["fluid_m3"]), (52.0, 30.0, 100.0))
        self.assertNotIn("proppant_t", s)                                # a treatment log is not read
        self.assertEqual(s["tables"], ["daily-stage-summary", "stage-summary"])


class Matched(unittest.TestCase):
    """report stages onto the well's own: by depth, then by number"""
    stages = [{"n": n, "top_m": 4000.0 - 50 * n, "base_m": 4040.0 - 50 * n} for n in range(1, 11)]

    def test_a_depth_on_a_boundary_goes_to_the_interval_holding_it(self):
        m, how = T._match({1: {"top_m": 3940.0}}, self.stages)        # stage 2: 3900-3940; stage 1 starts 3950
        self.assertEqual((m[1]["n"], how), (2, "depth"))

    def test_stages_with_no_depth_go_by_number(self):
        table = {n: {} for n in range(1, 11)}
        table[1] = {"top_m": 3955.0}                                  # one printed depth, on stage 1
        m, how = T._match(table, self.stages)
        self.assertEqual(sorted((n, s["n"]) for n, s in m.items()), [(n, n) for n in range(1, 11)])
        self.assertEqual(how, "depth and number")

    def test_numbers_shifted_as_the_depths_show(self):
        table = {n: {} for n in range(11, 21)}                        # the report counts on from 10
        table[11], table[12] = {"top_m": 3955.0}, {"top_m": 3905.0}
        m, _how = T._match(table, self.stages)
        self.assertEqual(m[15]["n"], 5)

    def test_depths_that_land_nowhere_leave_it_to_numbers(self):
        m, how = T._match({1: {"top_m": 9000.0}, 2: {"top_m": 9100.0}, 3: {}}, self.stages)
        self.assertEqual((sorted(m), how), ([3], "number"))           # a depth that disagrees is not overruled


def tiny_set(folder):
    """one pad: a well with two stages from its export, and a well with none"""
    for sub in ("pads", "wells"):
        os.makedirs(os.path.join(folder, sub))
    stage = lambda n, top: {"n": n, "label": str(n), "date": None, "source": "export", "top_m": top,
                            "base_m": top + 40, "isip_mpa": None, "proppant_t": None, "proppants": []}
    wells = [("SKAB0999901", "100/01-01-001-01W5/00", [stage(1, 3700.0), stage(2, 3640.0)]),
             ("SKAB0999902", "100/02-01-001-01W5/00", [])]
    json.dump({"v": 1, "pads": [{"id": "sk-ab0999901", "wells": [
        {"wa": wa, "uwi": uwi, "prov": "AB", "stages": len(st), "summaries": 0} for wa, uwi, st in wells]}]},
        open(os.path.join(folder, "pads.json"), "w"))
    json.dump({"id": "sk-ab0999901", "wells": [{"well": {"wa": wa}, "stages": st, "depth_intervals": []}
                                               for wa, _u, st in wells]},
              open(os.path.join(folder, "pads", "sk-ab0999901.json"), "w"))
    for wa, _u, _st in wells:
        json.dump({"well": {"wa": wa}, "comments": ["kept"]}, open(os.path.join(folder, "wells", wa + ".json"), "w"))


class Attach(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.set, self.reads = os.path.join(t, "set"), os.path.join(t, "reads")
        tiny_set(self.set)
        head = ["UWI", "Zone", "Stage Label", "Interval Top (m)", "Interval Bottom (m)", "ISIP (MPa)",
                "In Formation Proppant Total (T)"]
        for wa, rows in (("SKAB0999901", [["x", "1", "1", "3641.0", "3680.0", "30.0", "60.0"],    # well stage 2 by depth
                                          ["x", "2", "2", "3702.0", "3740.0", "31.0", "70.0"]]),  # well stage 1
                         ("SKAB0999902", [["x", "1", "1", "3500.0", "3540.0", "29.0", "50.0"],
                                          ["x", "2", "2", "", "", "28.0", "40.0"]])):
            d = os.path.join(self.reads, wa)
            os.makedirs(d)
            json.dump({"status": "ok", "stages": 2}, open(os.path.join(d, BASE + ".done"), "w"))
            with open(os.path.join(d, BASE + "-treatment-summary.csv"), "w", newline="") as f:
                csv.writer(f).writerows([head] + rows)
            open(os.path.join(d, BASE + "-seconds.csv"), "w").write("UWI\n")
        self.rep = T.Counter()
        self.done = T.attach(self.set, self.reads, self.rep)

    def tearDown(self):
        self.tmp.cleanup()

    def pad(self):
        return {w["well"]["wa"]: w for w in json.load(open(os.path.join(self.set, "pads", "sk-ab0999901.json")))["wells"]}

    def test_numbers_go_on_the_stage_at_their_depth(self):
        st = {s["n"]: s for s in self.pad()["SKAB0999901"]["stages"]}
        self.assertEqual((st[1]["isip_mpa"], st[1]["proppant_t"]), (31.0, 70.0))   # the report's stage 2 is at stage 1's depth
        self.assertEqual((st[2]["isip_mpa"], st[2]["proppant_t"]), (30.0, 60.0))
        self.assertIn("treatment-summary", st[1]["summary_from"])
        self.assertEqual(self.rep["wells matched by depth"], 1)

    def test_a_well_with_no_stages_gets_them_where_the_report_gives_depths(self):
        st = self.pad()["SKAB0999902"]["stages"]
        self.assertEqual([(s["n"], s["top_m"], s["isip_mpa"]) for s in st], [(1, 3500.0, 29.0)])
        self.assertEqual(self.rep["report stages with no depth, for a well with no stages (left out)"], 1)
        rows = {w["wa"]: w for p in json.load(open(os.path.join(self.set, "pads.json")))["pads"] for w in p["wells"]}
        self.assertEqual((rows["SKAB0999902"]["stages"], rows["SKAB0999902"]["summaries"]), (1, 1))
        wf = json.load(open(os.path.join(self.set, "wells", "SKAB0999902.json")))
        self.assertEqual((wf["well"]["summaries"], wf["comments"]), (1, ["kept"]))

    def test_a_second_run_changes_nothing(self):
        before = open(os.path.join(self.set, "pads", "sk-ab0999901.json")).read()
        T.attach(self.set, self.reads, T.Counter())
        self.assertEqual(open(os.path.join(self.set, "pads", "sk-ab0999901.json")).read(), before)


if __name__ == "__main__":
    unittest.main()
