"""Where a printout marks the hole as slid rather than rotated, read as the
converter reads a log file's slide column: the SLIDE curve (1 = sliding,
0 = rotating, null outside the column's marks), its record and its note.

The printouts are made here: one log page under a boxed header row whose
titles name the columns (curves, a narrow "Slide / Rotate" column, depth,
notes), the log running on down a second page. A slide is marked the ways
LogViewer prints them: a box filled black, a box filled red, or a picture
(a lithology fill) in the column, with white pictures for the cells marked
but not slid.

Run: python3 -m unittest tests.test_mudlog_slide
"""
import os
import re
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
COLS = (60.0, 220.0, 232.0, 256.0, 560.0)       # curves | slide / rotate | depth | notes
Y_ROW, Y_LOG = 200.0, 300.0
SLIDES = [(870.0, 874.5), (880.0, 881.0), (905.0, 911.5), (930.5, 933.0)]   # the last two on page 2
ROTATED = [(875.0, 879.5), (920.0, 925.0)]      # cells marked, not slid (pictures only)


def _picture(rgb):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False)
    pix.set_rect(pix.irect, rgb)
    return pix


def slide_log(how="black", title="Slide / Rotate"):
    """-> PDF bytes. how: "black" or "red" filled boxes, "path" (black
    boxes, all of a page's in one path, as LogViewer often draws them),
    "pictures" (a black fill picture per slide, a white one per rotated
    stretch), or "none" (the column left empty)"""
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
    if title:
        pg.insert_text((229, 290), title, fontsize=7, rotate=90)    # up the narrow column
    pg.insert_text((235, 250), "Depth", fontsize=9)
    pg.insert_text((350, 255), "Geological Notes", fontsize=9)
    d0s = [TOP - Y_LOG / PPM, TOP + (792 - Y_LOG) / PPM]           # the depth at each page's top edge
    black, white = _picture((0, 0, 0)), _picture((255, 255, 255))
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
                pg.insert_text((236, y(d) + 3), "%d" % d, fontsize=7)
                # a depth label's white ground reaches over the slide column
                pg.draw_rect(fitz.Rect(COLS[1] + 1, y(d) - 3, COLS[2] + 20, y(d) + 3),
                             color=None, fill=(1, 1, 1), overlay=False)
            d += 5
        x0, x1 = COLS[1] + 1, COLS[2] - 1
        sh = pg.new_shape() if how == "path" else None
        for a, b in SLIDES:
            a, b = max(a, lo), min(b, hi)
            if b <= a:
                continue
            r = fitz.Rect(x0, y(a), x1, y(b))
            if how == "black":
                pg.draw_rect(r, color=None, fill=(0, 0, 0))
            elif how == "path":
                sh.draw_rect(r)
            elif how == "red":
                pg.draw_rect(r, color=None, fill=(0.5, 0, 0))
                pg.insert_text((COLS[1] - 18, y(a) + 6), "90L", fontsize=6)    # its toolface, beside
            elif how == "pictures":
                pg.insert_image(r, pixmap=black, keep_proportion=False)
        if sh is not None and len(sh.draw_cont or "") > 0:
            sh.finish(color=None, fill=(0, 0, 0))
            sh.commit()
        if how == "pictures":
            for a, b in ROTATED:
                a, b = max(a, lo), min(b, hi)
                if b > a:
                    pg.insert_image(fitz.Rect(x0, y(a), x1, y(b)), pixmap=white, keep_proportion=False)
        # a gamma line, so the page is a log
        top_y = Y_LOG if k == 0 else 0
        pts = [(COLS[0] + 40 + 30 * ((i % 7) / 7), top_y + 2 * i) for i in range(int((792 - top_y) / 2) + 1)]
        for p, q in zip(pts, pts[1:]):
            pg.draw_line(p, q, color=(0, 0, 1), width=1.44)
    pg = doc[0]
    pg.insert_text((COLS[0] + 2, Y_LOG + 8), "0", fontsize=6, color=(0, 0, 1))
    pg.insert_text((120, Y_LOG + 8), "Gamma (API)", fontsize=6, color=(0, 0, 1))
    pg.insert_text((COLS[1] - 14, Y_LOG + 8), "150", fontsize=6, color=(0, 0, 1))
    return doc.tobytes()


def at(sl, d):
    """the SLIDE value at depth d"""
    i = int(round((d - sl["_top"]) / M.STEP))
    return sl["values"][i]


@unittest.skipUnless(fitz, "needs PyMuPDF")
class OnePath(unittest.TestCase):
    """a page's slide boxes drawn as one path: each box is a slide, the
    rotated stretches between them are not (the path's outline runs from
    the first box to the last)"""
    @classmethod
    def setUpClass(cls):
        r = M.read(slide_log("path"), parts=("tracks", "slide"))
        cls.sl = dict(r["slide"], _top=r["depth"]["top"])

    def test_each_box_a_slide(self):
        self.assertEqual(at(self.sl, 872.0), 1)
        self.assertEqual(at(self.sl, 880.5), 1)
        self.assertEqual(at(self.sl, 908.0), 1)

    def test_between_them_rotating(self):
        self.assertEqual(at(self.sl, 877.0), 0)
        self.assertEqual(at(self.sl, 890.0), 0)
        self.assertEqual(len(self.sl["intervals"]), len(SLIDES))


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Boxes(unittest.TestCase):
    """slides marked as boxes filled across the column"""
    @classmethod
    def setUpClass(cls):
        cls.r = {how: M.read(slide_log(how), parts=("tracks", "slide")) for how in ("black", "red")}

    def sl(self, how):
        sl = dict(self.r[how]["slide"])
        sl["_top"] = self.r[how]["depth"]["top"]
        return sl

    def test_the_column_is_found_by_its_title(self):
        for how in self.r:
            self.assertEqual(self.r[how]["slide"]["column"], "Slide / Rotate")
            self.assertEqual(self.r[how]["slide"]["category"], "Slide / rotate")

    def test_each_slide_from_its_top_to_its_base(self):
        for how in self.r:
            got = [(iv["top_m"], iv["base_m"]) for iv in self.r[how]["slide"]["intervals"]]
            self.assertEqual(len(got), len(SLIDES), how)
            for (a, b), (ga, gb) in zip(SLIDES, got):
                self.assertAlmostEqual(ga, a, delta=0.05)
                self.assertAlmostEqual(gb, b, delta=0.05)
            self.assertAlmostEqual(self.r[how]["slide"]["slide_m"], sum(b - a for a, b in SLIDES), delta=0.3)

    def test_the_values_as_the_converter_writes_them(self):
        sl = self.sl("black")
        self.assertIsNone(at(sl, 866.0))                # above the column's first mark
        self.assertEqual(at(sl, 872.0), 1)
        self.assertEqual(at(sl, 877.0), 0)              # between slides: rotating
        self.assertEqual(at(sl, 908.0), 1)              # on the next page
        self.assertEqual(at(sl, 931.0), 1)
        self.assertIsNone(at(sl, 934.0))                # below its last mark
        self.assertAlmostEqual(sl["first_m"], 870.0, delta=0.05)
        self.assertAlmostEqual(sl["last_m"], 933.0, delta=0.05)

    def test_a_white_label_ground_is_no_slide(self):
        sl = self.sl("black")
        self.assertEqual(at(sl, 890.0), 0)              # the 890 label's white box

    def test_no_slide_column_no_record(self):
        self.assertIsNone(M.read(slide_log("none"), parts=("tracks", "slide"))["slide"])
        self.assertIsNone(M.read(slide_log("black", title=None), parts=("tracks", "slide"))["slide"])


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Pictures(unittest.TestCase):
    """a slide bar drawn with a lithology fill: a filled cell is a slide,
    a blank one only marked"""
    @classmethod
    def setUpClass(cls):
        r = M.read(slide_log("pictures"), parts=("tracks", "slide"))
        cls.sl = dict(r["slide"])
        cls.sl["_top"] = r["depth"]["top"]

    def test_filled_pictures_are_slides(self):
        got = [(iv["top_m"], iv["base_m"]) for iv in self.sl["intervals"]]
        self.assertEqual(len(got), len(SLIDES))
        self.assertEqual(at(self.sl, 910.0), 1)

    def test_blank_pictures_are_marked_not_slid(self):
        self.assertEqual(at(self.sl, 877.0), 0)
        self.assertEqual(at(self.sl, 922.0), 0)


class Swatch:
    def __init__(self, group, term, label):
        self.group, self.term, self.label = group, term, label


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Symbols(unittest.TestCase):
    """slide symbols from the legend in an intervals column that also holds
    cores: SLIDE / ORIENT SLIDE mark slides, ROTATE marks the hole rotated"""
    def test_slide_symbols_in_an_intervals_column(self):
        P = M.Page({"page": 1, "from": 0.0, "to": 100.0, "depth": {"coord": "y", "a": 0.1, "b": 0.0},
                    "across": {"coord": "x", "origin": 0.0, "sign": 1}})
        tracks = [{"title": "Intervals", "keys": ["interval"], "x0": 10.0, "x1": 30.0},
                  {"title": "Notes", "keys": ["descriptions"], "x0": 30.0, "x1": 200.0}]
        pics = [M.Mark(P, 10.0, 12.0, 12, 28, Swatch("directional", "slide", "ORIENT SLIDE")),
                M.Mark(P, 12.0, 15.0, 12, 28, Swatch("directional", "rotate", "ROTATE")),
                M.Mark(P, 15.0, 16.0, 12, 28, Swatch("directional", "slide", "SLIDE")),
                M.Mark(P, 20.0, 21.0, 12, 28, Swatch("interval", "core", "CORE"))]
        sl = M.read_slide(None, [P], tracks, pics, 0.0, 30.0)
        self.assertEqual(sl["column"], "Intervals")
        self.assertEqual(sl["category"], "Intervals")
        self.assertIn("ORIENT SLIDE", sl["how"])
        self.assertEqual([(iv["top_m"], iv["base_m"]) for iv in sl["intervals"]], [(10.0, 12.0), (15.0, 16.0)])
        self.assertEqual(sl["values"][int(13.0 / M.STEP)], 0)
        self.assertEqual(sl["values"][int(10.5 / M.STEP)], 1)
        self.assertIsNone(sl["values"][int(9.0 / M.STEP)])
        self.assertIsNone(sl["values"][int(17.0 / M.STEP)])

    def test_the_column_with_most_sliding_is_read(self):
        P = M.Page({"page": 1, "from": 0.0, "to": 100.0, "depth": {"coord": "y", "a": 0.1, "b": 0.0},
                    "across": {"coord": "x", "origin": 0.0, "sign": 1}})
        tracks = [{"title": "Intervals", "keys": ["interval"], "x0": 10.0, "x1": 30.0},
                  {"title": "Events", "keys": [], "x0": 30.0, "x1": 50.0}]
        pics = [M.Mark(P, 10.0, 11.0, 12, 28, Swatch("directional", "slide", "SLIDE")),
                M.Mark(P, 10.0, 18.0, 32, 48, Swatch("directional", "slide", "SLIDE"))]
        sl = M.read_slide(None, [P], tracks, pics, 0.0, 30.0)
        self.assertEqual(sl["column"], "Events")
        self.assertEqual(sl["other_columns"], ["Intervals"])


@unittest.skipUnless(fitz, "needs PyMuPDF")
class Saved(unittest.TestCase):
    """the LAS and payload of a printout with slides, as a log file's"""
    @classmethod
    def setUpClass(cls):
        cls.out = A.read(slide_log("black"), "slides.pdf")
        cls.las = cls.out["files"]["slides.las"].decode()

    def test_slide_is_the_last_curve(self):
        self.assertIn("~ASCII DEPT GAMMA SLIDE", self.las.replace("  ", " "))
        self.assertIn(" SLIDE .       : SLIDE 1 = SLIDING (ORIENTED), 0 = ROTATING (from the Slide / Rotate "
                      "column, read off the printout every 0.1 m)", self.las)

    def test_the_converters_note(self):
        note = ('~Other\n SLIDE: 1 = sliding (oriented drilling), 0 = rotating, from the log\'s "Slide / Rotate" '
                "column (boxes or pictures filled across the column; a filled one means sliding). A value "
                "holds from its depth down to the next SLIDE sample. Null above ")
        self.assertTrue(note in self.las, "the converter's SLIDE note under ~Other")
        m = re.search(r"Null above ([\d.]+) m and below ([\d.]+) m, where the column has no marks\.\n", self.las)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(float(m.group(1)), 870.0, delta=0.05)
        self.assertAlmostEqual(float(m.group(2)), 933.0, delta=0.05)

    def test_its_values(self):
        rows = [ln.split() for ln in self.las.split("~ASCII")[1].splitlines()[1:] if ln.strip()]
        by = {round(float(r[0]), 1): r[-1] for r in rows}
        self.assertEqual(by[872.0], "1")
        self.assertEqual(by[877.0], "0")
        self.assertEqual(by[866.0], "-999.25")

    def test_the_payload(self):
        p = self.out["payload"]
        self.assertEqual(p["slide"]["column"], "Slide / Rotate")
        self.assertNotIn("values", p["slide"])
        runs = [iv for iv in p["symbolIntervals"] if iv["group"] == "directional"]
        self.assertEqual(len(runs), len(SLIDES))
        self.assertTrue(all(iv["term"] == "slide" for iv in runs))

    def test_none_marked_no_slide_curve(self):
        out = A.read(slide_log("none"), "plain.pdf")
        self.assertIsNone(out["payload"]["slide"])
        las = out["files"]["plain.las"].decode()
        self.assertNotIn("SLIDE", las)
        self.assertNotIn("~Other", las)


if __name__ == "__main__":
    unittest.main()
