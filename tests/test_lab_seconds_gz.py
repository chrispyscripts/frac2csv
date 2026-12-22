"""The Lab's -seconds.csv read gzipped (lab_batch.py --gz) as it is plain:
stages_from_csv.read_seconds and import_lab.stage_count. Invented readings."""
import gzip
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "web", "scripts"))

import import_lab  # noqa: E402
import stages_from_csv as sfc  # noqa: E402

HEAD = "UWI,STAGE,DATETIME,ELAPSED,TIMESTAMP,LABEL,Tr Press,Slurry Rate\n"
UNITS = ",,,s,,,MPa,m3/min\n"


def rows():
    out = []
    for st in (1, 2, 3):
        for t in range(4):
            out.append("100000000000W600,%d,2020-01-01 00:00:%02d,%d,%d,%s,%.1f,%.2f\n"
                       % (st, t, t, t, "%dA" % st if st == 2 else str(st), 40 + st + t, 8 + t / 10))
    return "".join(out)


class SecondsGz(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.plain = os.path.join(self.d, "00001-TEST_99999_COMP-seconds.csv")
        with open(self.plain, "w") as f:
            f.write(HEAD + UNITS + rows())
        self.gz = os.path.join(self.d, "00002-TEST_99999_COMP-seconds.csv.gz")
        with gzip.open(self.gz, "wt") as f:
            f.write(HEAD + UNITS + rows())

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_read_seconds_same(self):
        a, b = sfc.read_seconds(self.plain), sfc.read_seconds(self.gz)
        self.assertEqual(a, b)
        self.assertEqual([k for k, _ in a[2]], ["1", "2A", "3"])

    def test_stage_count_same(self):
        self.assertEqual(import_lab.stage_count(self.plain), 3)
        self.assertEqual(import_lab.stage_count(self.gz), 3)

    def test_both_endings_found(self):
        found = sorted(os.path.basename(p) for end in sfc.SECONDS
                       for p in __import__("glob").glob(os.path.join(self.d, "*" + end)))
        self.assertEqual(found, [os.path.basename(self.plain), os.path.basename(self.gz)])


if __name__ == "__main__":
    unittest.main()
