"""SLIDE in the printout-against-source check (validation-tools/las_compare):
no curve on a scale, so it is left out of the curve pairing and marked on
its own: where the two mark the hole slid alike, the metres each finds and
how close the printout's slide edges come to the source's.

Run: python3 -m unittest tests.test_las_compare_slide
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "validation-tools"))

import las_compare as C       # noqa: E402


def las(step, top, cols):
    """a LAS 2.0 text: cols {mnem: [values or None]} from top every step"""
    names = list(cols)
    n = max(len(v) for v in cols.values())
    lines = ["~Version", " VERS. 2.0 :", "~Well", " STRT.M %.4f :" % top, " STEP.M %.4f : STEP" % step,
             " NULL. -999.25 : NULL VALUE", "~Curve", " DEPT .M : DEPTH"]
    lines += [" %s . : %s" % (m, m) for m in names]
    lines.append("~ASCII")
    for i in range(n):
        row = ["%.4f" % (top + i * step)]
        for m in names:
            v = cols[m][i] if i < len(cols[m]) else None
            row.append("-999.25" if v is None else "%g" % v)
        lines.append(" ".join(row))
    return C.read_las("\n".join(lines) + "\n")


class Slide(unittest.TestCase):
    def test_marked_alike(self):
        # source on 0.5 m: rotating, slid 101-103, rotating; the printout on 0.1 m
        src = las(0.5, 100.0, {"SLIDE": [0, 0, 1, 1, 1, 1, 0, 0]})
        pdf = las(0.1, 100.0, {"SLIDE": [0] * 10 + [1] * 20 + [0] * 10})
        r = C.compare_slide(src, pdf)
        self.assertEqual(r["agree"], 1.0)
        self.assertEqual(r["source_m"], 2.0)
        self.assertEqual(r["both_m"], 2.0)
        self.assertEqual((r["recall"], r["precision"]), (1.0, 1.0))
        self.assertEqual(r["edges"], 2)
        self.assertEqual(r["edges_near"], 1.0)

    def test_an_edge_read_off(self):
        src = las(0.5, 100.0, {"SLIDE": [0, 0, 1, 1, 1, 1, 0, 0]})
        pdf = las(0.1, 100.0, {"SLIDE": [0] * 15 + [1] * 15 + [0] * 10})     # starts 0.5 m late
        r = C.compare_slide(src, pdf)
        self.assertEqual(r["recall"], 0.75)
        self.assertEqual(r["edges_near"], 0.5)
        self.assertAlmostEqual(r["edge_m_median"], 0.5, places=6)

    def test_only_one_side_has_it(self):
        src = las(0.5, 100.0, {"GR": [50] * 8})
        pdf = las(0.1, 100.0, {"SLIDE": [0] * 10 + [1] * 20 + [0] * 10})
        self.assertEqual(C.compare_slide(src, pdf), {"source": False, "pdf": True, "pdf_m": 2.0})
        self.assertIsNone(C.compare_slide(src, las(0.1, 100.0, {"GR": [50] * 40})))
        r = C.compare_slide(pdf, src)
        self.assertEqual((r["source"], r["pdf"], r["n"], r["source_m"]), (True, False, 0, 2.0))

    def test_not_a_curve_to_pair(self):
        src = las(0.5, 100.0, {"GR": [50] * 8, "SLIDE": [0, 1] * 4})
        pdf = las(0.1, 100.0, {"GR": [50] * 40, "SLIDE": [0, 1] * 20})
        cmp = C.compare(src, pdf, {"gr": [(100.0, 0.0, 150.0)]})
        self.assertEqual([c["source"] for c in cmp["curves"]], ["GR"])
        self.assertEqual(cmp["extra"], [])


if __name__ == "__main__":
    unittest.main()
