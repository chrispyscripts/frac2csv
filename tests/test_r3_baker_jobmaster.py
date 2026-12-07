"""Baker Hughes JobMaster charts (#666, #719: "No extractable data").

  python3 -m pytest -q -p no:cacheprovider tests/test_r3_baker_jobmaster.py

The 2015 Baker Hughes books (00065, 00066) end in JobMaster chart pages:
"Baker Hughes JobMaster Program Version 4.xx" banner, "Job Start: <date>"
footer, value axes with no legend — each axis' tick labels and title printed
in its pen's colour, a shared axis stacking its pens' titles outward of one
tick column — and "Elapsed Time (min)" from the job's start, so stage 2's
chart is drawn at 60-90 min, not from zero. A treatment chart titled
"... - Frac #N", a "Chemical Additives" chart over the same minutes, and the
pair again for the whole job. Nothing read any of it.

These tests draw such a book with fitz — made-up names, well id, values and
dates throughout — and check every reading against what the page was DRAWN
with, not against another reading.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz                                              # noqa: E402
import numpy as np                                       # noqa: E402

import pipeline                                          # noqa: E402
import pipeline_export as pe                             # noqa: E402

try:
    import baker_jobmaster as bk                         # noqa: E402
except ImportError:                                      # the reader is new
    bk = None

BLUE, RED, GREEN, ORANGE, BLACK = (0, 0, 1), (1, 0, 0), (0, 0.5, 0), (1, 0.5, 0), (0, 0, 0)
PURPLE, MAGENTA, GREY = (0.5, 0, 0.5), (1, 0, 1), (0.5, 0.5, 0.5)

Y0, Y1 = 141.4, 465.2             # the frame's top and bottom
YT, YB = 142.3, 464.3             # the top and bottom ticks, a point inside it
TL, TR = 55.9, 101.6              # elapsed minutes at the frame's two sides
SPIKE_T, SPIKE_TOP = 70.0, 53.0   # one pixel column climbs to this and back

WELL = "Sample Co - 100/01-02-003-04W5/00"
FOOT = "Job Start:   Monday, March 2, 2026"


def press(t):
    if t < 58:
        return 0.0
    if t < 62:
        return 45.0 * (t - 58) / 4
    if t < 95:
        return 45.0 - 5.0 * (t - 62) / 33
    return 10.0


def rate(t):
    if t < 58.5:
        return 0.0
    if t < 61:
        return 9.0 * (t - 58.5) / 2.5
    return 9.0 if t < 96 else 0.0


def dens(t):
    return 450.0 * (t - 65) / 29 if 65 <= t < 94 else 0.0


def perfs(t):
    return dens(t - 1.0)


def n2(t):
    return 200.0 if 60 <= t < 96 else 0.0


def chem_a(t):
    return 1.0 if 59 <= t < 96 else 0.0


def chem_b(t):
    return 2.0 if 59 <= t < 96 else 0.0


def chem_c(t):
    # off the top of its 0-3 axis between 80 and 82 min
    if 80 <= t < 82:
        return 4.0
    return 0.5 if 59 <= t < 96 else 0.0


def _y(v, lo, hi):
    return YB - (v - lo) / (hi - lo) * (YB - YT)


class _Chart(object):
    """One JobMaster chart page as the program draws it."""

    def __init__(self, doc, x0, x1, tl, tr, title, labels, foot=FOOT):
        self.p = doc.new_page(width=792, height=612)
        self.x0, self.x1, self.tl, self.tr = x0, x1, tl, tr
        p = self.p
        p.insert_text((138.5, 60), "Baker Hughes JobMaster Program Version 9.99", fontsize=6)
        p.insert_text((138.5, 67), "Job Number:   TEST0001", fontsize=6)
        p.insert_text((138.5, 74), "Customer:     SAMPLE CO", fontsize=6)
        p.insert_text((138.5, 81), "Well Name:    SAMPLE WELL A-1", fontsize=6)
        p.insert_text((54, 557), "Baker Hughes", fontsize=6)
        p.insert_text((617, 557), foot, fontsize=6)
        p.insert_text((250, 136), title, fontsize=12)
        for a, b in (((54, 110.5), (730.8, 110.5)), ((54, 537.3), (730.8, 537.3)),
                     ((54, 124.3), (702, 124.3)), ((54, 502.3), (702, 502.3)),
                     ((54, 124.3), (54, 502.3)), ((702, 124.3), (702, 502.3)),
                     ((x0, Y0), (x1, Y0)), ((x0, Y1), (x1, Y1)),
                     ((x0, Y0), (x0, Y1)), ((x1, Y0), (x1, Y1))):
            self.line(a, b, BLACK)
        for v in labels:                            # time labels + their ticks
            x = self.x(v)
            s = "%g" % v
            w = fitz.get_text_length(s, fontsize=11)
            p.insert_text((x - w / 2, 478.8), s, fontsize=11)
            self.line((x, YT), (x, YT + 6), BLACK)
            self.line((x, YB - 6), (x, YB), BLACK)
            self.line((x, YT + 6), (x, YB - 6), GREY)
        p.insert_text((x0 + (x1 - x0) / 2 - 50, 495), "Elapsed Time (min)", fontsize=12)
        for k in range(1, 15):                      # horizontal grid
            y = YB - k * (YB - YT) / 15
            self.line((x0 + 7, y), (x1 - 1, y), GREY)

    def x(self, t):
        return self.x0 + (t - self.tl) / (self.tr - self.tl) * (self.x1 - self.x0)

    def line(self, a, b, color, width=0.96):
        sh = self.p.new_shape()
        sh.draw_line(a, b)
        sh.finish(color=color, width=width, closePath=False)
        sh.commit()

    def axis(self, side, xr, color, ticks, titles, outer=False, title_x=None):
        """A tick column of `ticks` in `color`: right edge at xr on the left
        of the frame, left edge at xr on its right; its titles beside it,
        turned on their side, each [(text, colour, y bottom, column offset)]."""
        lo, hi = ticks[0], ticks[-1]
        for v in ticks:
            s = "%g" % v
            y = _y(v, lo, hi)
            w = fitz.get_text_length(s, fontsize=11)
            self.p.insert_text((xr - w if side == "l" else xr, y + 3.4), s,
                               fontsize=11, color=color)
            if side == "l":
                tx = (xr + 2, xr + 14) if outer else (self.x0 + 1, self.x0 + 13)
            else:
                tx = (self.x1 - 13, self.x1 - 1)
            self.line((tx[0], y), (tx[1], y), BLACK)
        if outer and side == "l":
            self.line((xr + 2, YT), (xr + 2, YB), BLACK)
        for text, col, ybot, k in titles:
            if side == "l":
                px = xr - fitz.get_text_length(s, fontsize=11) - 3 - 15 * k
            else:
                px = (title_x or xr + 26) + 15 * k
            self.p.insert_text((px, ybot), text, fontsize=12, color=col, rotate=90)

    def pen(self, f, lo, hi, color, t0, t1, spike=None):
        """The pen as JobMaster strokes it: one short path per pixel step."""
        xs = np.arange(self.x(t0), self.x(t1), 0.96)
        pts = [(x, _y(f(self.tl + (x - self.x0) / (self.x1 - self.x0) * (self.tr - self.tl)),
                      lo, hi)) for x in xs]
        sh = self.p.new_shape()

        def seg(a, b):
            sh.draw_line(a, b)
            sh.finish(color=color, width=0.96, closePath=False)
        prev = None
        for x, y in pts:
            if prev is not None:
                if spike and abs(self.tl + (x - self.x0) / (self.x1 - self.x0)
                                 * (self.tr - self.tl) - spike[0]) < 0.05:
                    top = _y(spike[1], lo, hi)
                    seg(prev, (x, prev[1]))
                    seg((x, prev[1]), (x, top))
                    seg((x, top), (x, y))
                    prev = (x, y)
                    continue
                if abs(prev[1] - y) > 0.01:              # a step: vertical first
                    seg(prev, (x, prev[1]))
                    seg((x, prev[1]), (x, y))
                else:
                    seg(prev, (x, y))
            prev = (x, y)
        sh.commit()


def treatment_page(doc, stage=3, tl=TL, tr=TR, labels=(60, 70, 80, 90, 100),
                   foot=FOOT, tail=" - Frac #3"):
    c = _Chart(doc, 136.1, 638.9, tl, tr, WELL + tail, labels, foot=foot)
    c.axis("l", 89.2, BLUE, [0, 20, 40, 60], [("WH Press (MPa)", BLUE, 360, 0)], outer=True)
    c.axis("l", 135.3, RED, [0, 5, 10, 15], [("Comb Rate (m³/min)", RED, 371, 0)])
    c.axis("r", 640.0, GREEN, [0, 500, 1000, 1500, 2000],
           [("WH Density (kg/m³)", GREEN, 442, 0), ("Density at Perfs (kg/m³)", ORANGE, 320, 0),
            ("N2 Std Rate (scm/min)", BLACK, 384, 1)], title_x=680.7)
    c.pen(press, 0, 60, BLUE, tl + 0.05, tr - 0.1, spike=(SPIKE_T, SPIKE_TOP))
    c.pen(rate, 0, 15, RED, tl + 0.05, tr - 0.1)
    c.pen(dens, 0, 2000, GREEN, tl + 0.05, tr - 0.1)
    c.pen(perfs, 0, 2000, ORANGE, tl + 0.05, tr - 0.1)
    c.pen(n2, 0, 2000, BLACK, tl + 0.05, tr - 0.1)
    return c


def chemical_page(doc, tl=TL, tr=TR, labels=(60, 70, 80, 90, 100)):
    c = _Chart(doc, 130.1, 616.9, tl, tr, "Chemical Additives", labels)
    c.axis("l", 83.2, BLACK, [0, 1, 2, 3],
           [("CHEM-A (L/m³)", BLACK, 396, 0), ("CHEM-B (L/m³)", GREEN, 292, 0)], outer=True)
    c.axis("r", 619.0, MAGENTA, [0, 1, 2, 3], [("CHEM-C (L/m³)", MAGENTA, 343, 0)],
           title_x=655.6)
    c.pen(chem_a, 0, 3, BLACK, tl + 0.05, tr - 0.1)
    c.pen(chem_b, 0, 3, GREEN, tl + 0.05, tr - 0.1)
    c.pen(chem_c, 0, 3, MAGENTA, tl + 0.05, tr - 0.1)
    return c


def whole_page(doc):
    return treatment_page(doc, tl=-1.6, tr=205.0, labels=(0, 50, 100, 150, 200),
                          tail=" - All Fracs")


def whole_chemical_page(doc):
    return chemical_page(doc, tl=-1.6, tr=205.0, labels=(0, 50, 100, 150, 200))


_BOOKS = {}


def book(*kinds):
    if kinds not in _BOOKS:
        doc = fitz.open()
        for k in kinds:
            {"t": treatment_page, "c": chemical_page, "w": whole_page,
             "W": whole_chemical_page}[k](doc)
        _BOOKS[kinds] = doc.tobytes()
    return fitz.open("pdf", _BOOKS[kinds])


def _at(r, t_min):
    """The sample at elapsed minute t_min of a series (axis_t0_s placed)."""
    i = int(round(t_min * 60 - r["axis_t0_s"]))
    return i


class Reader(unittest.TestCase):

    def setUp(self):
        self.assertIsNotNone(bk, "baker_jobmaster is missing")

    def test_detects_baker_hughes_jobmaster_and_no_other(self):
        doc = book("t", "c")
        self.assertTrue(bk.detect(doc[0]))
        self.assertTrue(bk.detect(doc[1]))

        class P(object):
            def __init__(self, t):
                self.t = t

            def get_text(self, *a, **k):
                return self.t
        bj = "JobMaster Program Version 4.02C1\nBJ Services\nElapsed Time (min)\n"
        self.assertFalse(bk.detect(P(bj)))                     # BJ's own: bj1's
        self.assertFalse(bk.detect(P("Baker Hughes JobMaster Program Version 4.02\n"
                                     "Treatment Summary\n")))  # not a chart

    def test_titles(self):
        self.assertEqual(bk.parse_title(WELL + " - Frac #12"), ("treatment", "12", "Frac #12"))
        self.assertEqual(bk.parse_title(WELL + " - Basin - Slick Water - Frac #4"),
                         ("treatment", "4", "Frac #4"))
        self.assertEqual(bk.parse_title(WELL + " - Basin - Slick Water - All Fracs")[0], "whole")
        self.assertEqual(bk.parse_title(WELL)[0], "whole")
        self.assertEqual(bk.parse_title("Chemical Additives")[0], "chemical")
        self.assertEqual(bk.parse_uwi(WELL), "100010200304W500")
        self.assertEqual(bk.parse_uwi("Sample - 200/A-001-B/094-C-01/00 - Frac #1"),
                         "200A001B094C0100")

    def test_job_start(self):
        self.assertEqual(bk.parse_start(FOOT), ("2026-03-02", None))
        self.assertEqual(bk.parse_start("Job Start: Monday, March 2, 2026 7:30 PM"),
                         ("2026-03-02", 19 * 3600 + 30 * 60))

    def test_treatment_chart_reads_what_was_drawn(self):
        g = bk.extract_page(book("t")[0])
        m = g["meta"]
        self.assertEqual((g["kind"], m.stage, m.title), ("treatment", "3", "Frac #3"))
        self.assertEqual(m.uwi, "100010200304W500")
        # the footer prints a date and no clock: dated, not clocked, and said
        self.assertEqual((m.date, m.start_time), ("2026-03-02", "00:00:00"))
        self.assertFalse(getattr(m, "clock_chart", False))
        self.assertTrue(any("no clock" in w for w in m.warnings))
        # sample 0 sits where the pens start on the job's elapsed axis
        self.assertAlmostEqual(g["t0_s"] / 60, TL + 0.05, delta=0.1)
        self.assertEqual(set(g["data"]), {"WH Press", "Comb Rate", "WH Density",
                                          "Density at Perfs", "N2 Std Rate"})
        self.assertEqual(g["units"]["Comb Rate"], "m³/min")
        want = {"WH Press": (press, 60), "Comb Rate": (rate, 15), "WH Density": (dens, 2000),
                "Density at Perfs": (perfs, 2000), "N2 Std Rate": (n2, 2000)}
        for name, (f, full) in want.items():
            v = g["data"][name]
            for t in (57.0, 60.5, 66.0, 75.0, 88.0, 93.0, 98.0):
                if abs(t - SPIKE_T) < 0.5:
                    continue
                i = int(round(t * 60 - g["t0_s"]))
                self.assertAlmostEqual(v[i], f(t), delta=0.006 * full + 0.002 * full,
                                       msg=f"{name} at {t} min")
        # N2 has no ticks of its own: it is on the density axis it stacks beside
        self.assertEqual(g["scales"]["N2 Std Rate"], (0.0, 2000.0))
        self.assertEqual(g["scales"]["WH Press"], (0.0, 60.0))

    def test_a_pixel_columns_spike_keeps_its_top(self):
        g = bk.extract_page(book("t")[0])
        self.assertAlmostEqual(float(np.nanmax(g["data"]["WH Press"])), SPIKE_TOP, delta=0.5)

    def test_off_the_top_is_blank_not_the_axis_end(self):
        g = bk.extract_page(book("c")[0])
        self.assertEqual(g["kind"], "chemical")
        v = g["data"]["CHEM-C"]
        i = int(round(81.0 * 60 - g["t0_s"]))
        self.assertTrue(np.isnan(v[i]))
        self.assertAlmostEqual(v[int(round(70.0 * 60 - g["t0_s"]))], 0.5, delta=0.03)
        self.assertTrue(any("CHEM-C runs off its printed axis" in w for w in g["meta"].warnings))
        # two pens on one black tick column, told apart by colour
        self.assertAlmostEqual(g["data"]["CHEM-A"][i], 1.0, delta=0.03)
        self.assertAlmostEqual(g["data"]["CHEM-B"][i], 2.0, delta=0.03)

    def test_a_tall_black_jump_is_not_the_frame(self):
        # a black pen that jumps most of its axis' height near the frame's
        # edge is not the frame's side (00066 p61 moved two minutes on one)
        doc = fitz.open()
        c = _Chart(doc, 130.1, 616.9, TL, TR, "Chemical Additives", (60, 70, 80, 90, 100))
        c.axis("l", 83.2, BLACK, [0, 1, 2, 3], [("CHEM-A (L/m³)", BLACK, 396, 0)], outer=True)
        c.pen(lambda t: 2.9 if 57.5 <= t < 99.5 else 0.1, 0, 3, BLACK, TL + 0.05, TR - 0.1)
        g = bk.extract_page(fitz.open("pdf", doc.tobytes())[0])
        w0, w1 = (x / 60 for x in g["window_s"])
        self.assertAlmostEqual(w0, TL, delta=0.05)
        self.assertAlmostEqual(w1, TR, delta=0.05)
        v = g["data"]["CHEM-A"]
        self.assertAlmostEqual(v[int(round(75 * 60 - g["t0_s"]))], 2.9, delta=0.03)
        self.assertAlmostEqual(v[int(round(56.5 * 60 - g["t0_s"]))], 0.1, delta=0.03)

    def test_a_printed_clock_is_used(self):
        doc = fitz.open()
        treatment_page(doc, foot="Job Start: Monday, March 2, 2026 19:30")
        g = bk.extract_page(fitz.open("pdf", doc.tobytes())[0])
        m = g["meta"]
        self.assertTrue(m.clock_chart)
        self.assertEqual(m.date, "2026-03-02")
        secs = 19 * 3600 + 30 * 60 + g["t0_s"]
        self.assertEqual(m.start_time, "%02d:%02d:%02d" % (secs // 3600, secs % 3600 // 60, secs % 60))


class Pipeline(unittest.TestCase):

    def test_a_book_reads_a_stage_and_its_chemicals(self):
        res, notes = pipeline.extract_document(book("t", "c", "w", "W"),
                                               filename="00000-TEST.PDF")
        ser = [r for r in res if r.get("type") == "series"]
        self.assertEqual(len(ser), 2, notes)
        tr = next(r for r in ser if r["source"] == "Baker Hughes JobMaster chart")
        ch = next(r for r in ser if r["source"] == "Baker Hughes JobMaster chemical chart")
        self.assertEqual((tr["meta"]["stage"], tr["meta"]["title"]), ("3", "Frac #3"))
        self.assertEqual((ch["meta"]["stage"], ch["meta"]["title"]), ("3", "Frac #3 (chemical)"))
        self.assertEqual(tr["meta"]["date"], "2026-03-02")
        # the chemical chart is on its treatment chart's samples
        self.assertEqual(len(ch["samples"]), len(tr["samples"]))
        i = _at(tr, 75.0)
        self.assertAlmostEqual(ch["data"]["CHEM-B"][i], 2.0, delta=0.03)
        # the treatment names map to the four canonical columns
        data, _units = pe.canon_series(tr)
        for c in pe.CANON:
            self.assertIn(c, data)
        self.assertAlmostEqual(data["Tr Press"][i], press(75.0), delta=0.5)
        # the whole-job pair is not a stage, and says so
        self.assertTrue(any("whole-job chart(s) not exported" in n for n in notes), notes)
        self.assertFalse(any("No extractable" in n for n in notes), notes)

    def test_the_day_is_the_books_fracture_summary_not_the_footer(self):
        doc = book("t", "c")
        doc = fitz.open("pdf", doc.tobytes())
        pg = doc.new_page()
        pg.insert_text((50, 60), "Fracture Summary")
        pg.insert_text((50, 90), "#3 Zone")
        pg.insert_text((50, 110), "Pump Start Time 2026-Mar-01 21:15")
        res, notes = pipeline.extract_document(doc, filename="00000-TEST.PDF")
        ser = [r for r in res if r.get("type") == "series"]
        self.assertTrue(ser, notes)
        for r in ser:                          # the footer says 2026-03-02
            self.assertEqual(r["meta"]["date"], "2026-03-01", r["source"])
        self.assertTrue(any("Fracture Summary" in n for n in notes), notes)

    def test_a_whole_job_chart_alone_is_kept_as_the_whole_job(self):
        res, notes = pipeline.extract_document(book("w", "W"), filename="00000-TEST.PDF")
        ser = [r for r in res if r.get("type") == "series"]
        self.assertEqual(len(ser), 2, notes)
        md = ser[0]["meta"]
        self.assertEqual((md["stage"], md["title"]), ("", "Whole job (continuous)"))
        self.assertTrue(md.get("continuous"))
        self.assertEqual(ser[1]["meta"]["title"], "Whole job (continuous) (chemical)")


if __name__ == "__main__":
    unittest.main()
