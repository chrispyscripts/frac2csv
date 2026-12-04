"""The Porosity column read off a printout as the converter reads a log
file's cells (wellsight_cells.py): POR, the porosity where each row's bar
ends, on the reading's grid, and the LAS curve.

The printouts are made here: one log page under a boxed header row (curves,
an eight-cell "Porosity" column labelled 24% 18% 12% 6% from the left, so
its 0 % end is on the right, depth, notes), the log running on down a
second page. The bars are drawn as LogViewer draws them: a run of rows
with a cell filled is one box, all of a page's boxes one path, and the
boxes' ends a few centimetres off their rows (pages are placed by their
depth labels).

Run: python3 -m unittest tests.test_mudlog_porosity
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import fitz
except ImportError:          # pragma: no cover
    fitz = None

if fitz:
    import mudlog_pdf as M
    import mudlog_pdf_app as A

PPM = 72 / 0.0254 / 240          # points per metre at 1:240
TOP = 865.0
COLS = (60.0, 200.0, 248.0, 272.0, 560.0)       # curves | porosity (8 cells) | depth | notes
Y_ROW, Y_LOG = 200.0, 300.0
# (top, base, cells filled): rows every 0.5 m; the last one runs over the page break (906.7 m),
# its boxes cut there
BARS = [(870.0, 872.0, 2), (872.0, 873.5, 3), (880.0, 881.0, 1), (906.0, 907.5, 4)]
OFF = 0.03                       # m: how far off its row each box is drawn


def porosity_log(labels=("24%", "18%", "12%", "6%"), title="Porosity", bars=BARS, shift2=0.0):
    """-> PDF bytes. shift2: page 2's boxes drawn this far (pt) in from the column's edge, as a page
    placed a point or two off across the strip draws them"""
    doc = fitz.open()
    pg = doc.new_page(width=612, height=792)
    pg.draw_rect(fitz.Rect(30, 40, 560, 140), color=(0, 0, 0), width=1)
    pg.insert_text((260, 60), "Comments", fontsize=11)
    for x in COLS:
        pg.draw_line((x, Y_ROW), (x, 792), color=(0, 0, 0), width=1)
    pg.draw_line((COLS[0], Y_ROW), (COLS[-1], Y_ROW), color=(0, 0, 0), width=1)
    pg.draw_line((COLS[0], Y_LOG), (COLS[-1], Y_LOG), color=(0, 0, 0), width=1)
    pg.insert_text((110, 220), "Data Curves", fontsize=9)
    pg.insert_text((75, 235), "Gamma (API)", fontsize=7, color=(0, 0, 1))
    pg.insert_text((COLS[1] + 6, 230), title, fontsize=9)
    w = COLS[2] - COLS[1]
    for i, lab in enumerate(labels):                 # spread across the column, left to right
        pg.insert_text((COLS[1] + 1 + i * w / len(labels), 285), lab, fontsize=5)
    pg.insert_text((252, 250), "Depth", fontsize=9)
    pg.insert_text((350, 255), "Geological Notes", fontsize=9)
    d0s = [TOP - Y_LOG / PPM, TOP + (792 - Y_LOG) / PPM]
    cell = w / 8
    for k, d0 in enumerate(d0s):
        if k:
            pg = doc.new_page(width=612, height=792)
            for x in COLS:
                pg.draw_line((x, 0), (x, 792), color=(0, 0, 0), width=1)

        def y(d, d0=d0):
            return (d - d0) * PPM
        lo = TOP if k == 0 else d0s[1]
        hi = d0 + 792 / PPM
        d = 5 * int(lo / 5)
        while d <= hi:
            if lo <= d and 6 < y(d) < 786:
                pg.insert_text((252, y(d) + 3), "%d" % d, fontsize=7)
            d += 5
        # every box of the page in one path, as LogViewer draws them
        sh = pg.new_shape()
        drawn = False
        for bar in bars:
            a, b, n = bar[:3]
            first = bar[3] if len(bar) > 3 else 0       # a range: cells first..n-1 filled, not from 0 %
            # a box over the page break is cut at the page's edge
            ya = y(a + OFF) if a >= lo else (0 if k else Y_LOG)
            yb = y(b + OFF) if b <= hi else 792
            if yb <= max(ya, 0) or ya >= 792:
                continue
            for c in range(first, n):                # the cells from the 0 % end (the right)
                x1 = COLS[2] - c * cell - (shift2 if k else 0.0)
                sh.draw_rect(fitz.Rect(x1 - cell + 0.3, max(ya, 0), x1 - 0.3, min(yb, 792)))
                drawn = True
        if drawn:
            sh.finish(color=None, fill=(0.2, 0.2, 0.2))
            sh.commit()
        top_y = Y_LOG if k == 0 else 0
        pts = [(COLS[0] + 40 + 30 * ((i % 7) / 7), top_y + 2 * i) for i in range(int((792 - top_y) / 2) + 1)]
        for p, q in zip(pts, pts[1:]):
            pg.draw_line(p, q, color=(0, 0, 1), width=1.44)
    pg = doc[0]
    pg.insert_text((COLS[0] + 2, Y_LOG + 8), "0", fontsize=6, color=(0, 0, 1))
    pg.insert_text((120, Y_LOG + 8), "Gamma (API)", fontsize=6, color=(0, 0, 1))
    pg.insert_text((COLS[1] - 14, Y_LOG + 8), "150", fontsize=6, color=(0, 0, 1))
    return doc.tobytes()


def at(po, d):
    i = int(round((d - po["top"]) / po["step"]))
    return po["values"][i] if 0 <= i < len(po["values"]) else None


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Rules(unittest.TestCase):
    def test_the_scale_from_the_labels(self):
        self.assertEqual(M.porosity_scale([(1, "24%"), (2, "18%"), (3, "12%"), (4, "6%")]), (24.0, "high"))
        self.assertEqual(M.porosity_scale([(1, "0-3"), (2, "3-6"), (3, "18-21"), (4, "21-24+")]), (24.0, "low"))
        self.assertEqual(M.porosity_scale([(1, "18 %"), (6, "3 %")]), (18.0, "high"))
        self.assertIsNone(M.porosity_scale([(1, "Excellent"), (2, "Good"), (3, "Poor")]))
        self.assertIsNone(M.porosity_scale([(1, "Porosity")]))

    def test_the_cell_count_from_the_boxes(self):
        w = 48.0
        self.assertEqual(M._porosity_cells([0, 6, 12, 18], w), 8)       # eighths
        self.assertEqual(M._porosity_cells([0, 8, 16, 32, 40], w), 6)   # sixths
        self.assertEqual(M._porosity_cells([], w), 8)

    def test_box_ends_go_onto_their_rows(self):
        step, snap = M._row_lines([870.03, 872.03, 873.53, 880.03, 881.03, 905.03, 906.03])
        self.assertEqual(step, 0.5)
        self.assertEqual(snap(873.53), 873.5)
        step, _ = M._row_lines([870.0, 870.1, 870.3, 870.4])
        self.assertEqual(step, 0.1)

    def test_which_columns_are_porosity(self):
        cols = M.porosity_columns([{"title": "Porosity"}, {"title": "Porosity Type"}, {"title": "Log Porosity"},
                                   {"title": "Est. Porosity"}, {"title": "Gamma", "keys": ["curves"]}])
        self.assertEqual([c["title"] for c in cols], ["Porosity", "Est. Porosity"])


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Bars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = M.read(porosity_log(), parts=("porosity",))

    def test_the_column_and_its_scale(self):
        po = self.r["porosity"]
        self.assertEqual(po["column"], "Porosity")
        self.assertEqual(po["labels"], ["24%", "18%", "12%", "6%"])
        self.assertEqual((po["largest"], po["cells"], po["per_cell"], po["zero"], po["row_m"]), (24.0, 8, 3.0, "high", 0.5))

    def test_where_each_bar_ends(self):
        po = self.r["porosity"]
        self.assertEqual(at(po, 870.0), 6.0)              # the row's top, though its boxes start 3 cm lower
        self.assertEqual(at(po, 871.9), 6.0)
        self.assertEqual(at(po, 872.0), 9.0)
        self.assertEqual(at(po, 873.4), 9.0)
        self.assertIsNone(at(po, 873.5))                  # nothing marked
        self.assertEqual(at(po, 880.5), 3.0)
        self.assertEqual(at(po, 906.0), 12.0)             # over the page break: cut there, not at a row
        self.assertEqual(at(po, 907.4), 12.0)
        self.assertIsNone(at(po, 907.5))
        self.assertIsNone(at(po, 890.0))

    def test_a_page_placed_off_across(self):
        po = M.read(porosity_log(shift2=1.4), parts=("porosity",))["porosity"]
        self.assertEqual(po["cells"], 8)
        self.assertEqual(at(po, 907.0), 12.0)             # page 2's cells 1.4 pt in: still four cells
        self.assertEqual(at(po, 871.0), 6.0)

    def test_bars_drawn_as_ranges(self):
        # every bar on a page drawn a cell in from 0 % (cells 2 and 3 of
        # three): the porosity is still where the bar ends, three cells
        po = M.read(porosity_log(bars=[(870.0, 872.0, 3, 1), (880.0, 881.0, 4, 2)]), parts=("porosity",))["porosity"]
        self.assertEqual(po["cells"], 8)
        self.assertEqual(at(po, 871.0), 9.0)
        self.assertEqual(at(po, 880.5), 12.0)

    def test_the_labels_say_the_cells(self):
        self.assertEqual(M.porosity_label_cells([(1, "21-24+"), (2, "18-21"), (3, "15-18"), (4, "12-15"), (5, "9-12"),
                                                 (6, "6-9"), (7, "3-6"), (8, "0-3")]), 8)
        self.assertEqual(M.porosity_label_cells([(1, "24%"), (2, "18%"), (3, "12%"), (4, "6%")]), 4)
        self.assertIsNone(M.porosity_label_cells([(1, "24%"), (2, "18%"), (3, "9%")]))

    def test_no_scale_printed(self):
        # no labels over the column: the bars start at its 0 % end (the
        # right), and a cell is taken as 3 %, said so with the reading
        po = M.read(porosity_log(labels=()), parts=("porosity",))["porosity"]
        self.assertEqual((po["zero"], po["cells"], po["per_cell"]), ("high", 8, 3.0))
        self.assertIn("assumed", po["assumed"])
        self.assertEqual(at(po, 871.0), 6.0)
        self.assertIn("no scale printed, so assumed", A.porosity_description(po))

    def test_grades_are_not_read(self):
        r = M.read(porosity_log(labels=("Exc", "Good", "Fair", "Poor")), parts=("porosity",))
        self.assertNotIn("porosity", r)
        self.assertTrue(any("not printed as porosities" in n for n in r["notes"]))

    def test_no_boxes_no_porosity(self):
        r = M.read(porosity_log(bars=[]), parts=("porosity",))
        self.assertNotIn("porosity", r)


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Saved(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = A.read(porosity_log(), "por.pdf")
        cls.las = cls.out["files"]["por.las"].decode()

    def test_por_is_a_curve_after_the_others(self):
        self.assertIn("~ASCII DEPT GAMMA POR", " ".join(self.las.split()))
        self.assertIn(" POR   .%      : Porosity from the printout's Porosity column: where the bar ends, 3 % a cell "
                      "(8 cells, printed 24% 18% 12% 6%; a row every 0.5 m); null where no bar is drawn", self.las)

    def test_its_values(self):
        rows = [ln.split() for ln in self.las.split("~ASCII")[1].splitlines()[1:] if ln.strip()]
        by = {round(float(r[0]), 1): r[-1] for r in rows}
        self.assertEqual(by[871.0], "6.0000")
        self.assertEqual(by[872.5], "9.0000")
        self.assertEqual(by[875.0], "-999.25")


if __name__ == "__main__":
    unittest.main()
