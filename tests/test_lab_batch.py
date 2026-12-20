"""web/scripts/lab_batch.py: the Lab run over completion reports, each in a
process of its own, stopped when it runs too long or uses too much memory.

The Lab here is a stand-in (localapp.process_path), so nothing is read.
"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
BATCH = os.path.join(HERE, "..", "web", "scripts", "lab_batch.py")

STAND_IN = textwrap.dedent(r'''
    import os, time
    def process_path(path, fmt="both", tabs=True, seq=False, dest_folder=""):
        how = open(path).read().strip()
        if how == "big":
            hold = bytearray(400 * 1024 * 1024)       # 400 MB, touched
            for i in range(0, len(hold), 4096):
                hold[i] = 1
            time.sleep(60)
        if how == "slow":
            time.sleep(60)
        name = how + "-seconds.csv"
        open(os.path.join(dest_folder, name), "w").write("UWI,STAGE\nUnits,\n" + "100010100101W500,1\n" * 500)
        return [1, 2, 3], [], [], [name], None, dest_folder
''')


class Batch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lab, self.out = os.path.join(t, "lab"), os.path.join(t, "out")
        os.makedirs(self.lab)
        open(os.path.join(self.lab, "localapp.py"), "w").write(STAND_IN)

    def tearDown(self):
        self.tmp.cleanup()

    def batch(self, how, *extra):
        pdf = os.path.join(self.tmp.name, how + ".pdf")
        open(pdf, "w").write(how)
        jobs = os.path.join(self.tmp.name, how + ".tsv")
        with open(jobs, "w", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["WA", "PDF"])
            w.writerow(["SKAB0999901", pdf])
        subprocess.run([sys.executable, BATCH, "--lab", self.lab, "--jobs", jobs, "--out", self.out, "--workers", "1"]
                       + list(extra), check=True, timeout=120)
        return json.load(open(os.path.join(self.out, "SKAB0999901", how + ".done")))

    def test_a_report_read(self):
        res = self.batch("plain")
        self.assertEqual((res["status"], res["stages"]), ("ok", 3))

    def test_gz_keeps_the_seconds_csv_gzipped(self):
        import gzip
        res = self.batch("packed", "--gz")
        self.assertEqual(res["written"], ["packed-seconds.csv.gz"])
        d = os.path.join(self.out, "SKAB0999901")
        self.assertFalse(os.path.exists(os.path.join(d, "packed-seconds.csv")))
        with gzip.open(os.path.join(d, "packed-seconds.csv.gz"), "rt") as f:
            self.assertEqual(f.read().count("100010100101W500,1"), 500)

    def test_a_read_over_the_memory_cap_is_stopped(self):
        res = self.batch("big", "--mem-cap", "200")
        self.assertEqual(res["status"], "memory")
        self.assertLess(res["wall"], 50)

    def test_a_read_over_the_time_limit_is_stopped(self):
        res = self.batch("slow", "--limit", "2")
        self.assertEqual(res["status"], "timeout")
        self.assertLess(res["wall"], 30)



class DriveGone(unittest.TestCase):
    """An unplugged drive: the batch waits for it, not records every PDF on it as missing."""

    def test_it_waits_for_the_folder_to_come_back(self):
        import threading
        sys.path.insert(0, os.path.dirname(BATCH))
        import lab_batch as LB
        with tempfile.TemporaryDirectory() as tmp:
            drive = os.path.join(tmp, "drive")
            pdf = os.path.join(drive, "Frac", "report.pdf")
            said, old = [], LB.DRIVE_WAIT_S
            LB.DRIVE_WAIT_S = 0.05
            try:
                threading.Timer(0.3, lambda: os.makedirs(os.path.dirname(pdf))).start()
                LB.wait_for_drive(pdf, log=said.append)
            finally:
                LB.DRIVE_WAIT_S = old
            self.assertTrue(os.path.isdir(os.path.dirname(pdf)))
            self.assertEqual(len(said), 1)
            self.assertIn("drive gone", said[0])

    def test_a_folder_that_is_there_does_not_wait(self):
        sys.path.insert(0, os.path.dirname(BATCH))
        import lab_batch as LB
        with tempfile.TemporaryDirectory() as tmp:
            said = []
            LB.wait_for_drive(os.path.join(tmp, "report.pdf"), log=said.append)
            self.assertEqual(said, [])


if __name__ == "__main__":
    unittest.main()
