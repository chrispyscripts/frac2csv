"""STEP chart pages filed as scans (00427, #730).

00427 files each interval page as ONE picture of the whole printed sheet --
title, Surface Chart, info table, Chemical Chart -- stored on its side under
a /Rotate, sheared a third of a degree, blurred and JPEG'd, with the
scanner's OCR as its only text. The reader took the whole sheet for one
chart ("no frame" on 22 pages) and did not recognise the other 16.

Every sheet here is made up: its title, depths, date, curves and values are
invented. The whole-page cases render real text and need tesseract.

  python3 -m unittest tests.test_r3_step_scanned
"""
import io
import math
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                       # noqa: E402

import ocr_labels                                        # noqa: E402
import step1                                             # noqa: E402

try:
    import fitz                                          # noqa: E402
except ImportError:                                      # pragma: no cover
    fitz = None

# the sheet, at the scan's resolution (portrait, as the page displays it)
SW, SH = 1500, 1940
PANEL = (60, 60, 1440, 1880)
SURF = (300, 250, 1180, 760)          # the surface plot frame
CHEM = (380, 1260, 1180, 1700)        # the chemical plot frame
START = 10 * 3600 + 2 * 60 + 30       # the made-up stage's first second
MINUTES = 50.0                        # ...and its length

RED, BLUE, GREEN = (225, 60, 60), (60, 90, 200), (40, 160, 60)
TAN = (236, 190, 130)                 # Btm Prop Conc, paler than the rest


def _font(size):
    from PIL import ImageFont
    return ImageFont.load_default(size=size)


def _rotated(img, text, cx, cy, ccw, size=18):
    from PIL import Image, ImageDraw
    f = _font(size)
    t = Image.new("RGB", (int(f.getlength(text)) + 6, size + 8), (255, 255, 255))
    ImageDraw.Draw(t).text((3, 2), text, fill=(20, 20, 20), font=f)
    t = t.rotate(90 if ccw else -90, expand=True)
    img.paste(t, (int(cx - t.width / 2), int(cy - t.height / 2)))


def pressure(u):
    """made-up surface pressure, MPa, over the stage (u = 0..1)"""
    return 20.0 + 35.0 * min(1.0, u / 0.08) - (25.0 if u > 0.93 else 0.0)


def rate(u):
    return 2.0 + 7.0 * min(1.0, u / 0.1) - (6.0 if u > 0.93 else 0.0)


def conc(u):
    """made-up proppant ramp: 50 kg/m3 steps to 250, then flush"""
    if u < 0.15 or u > 0.9:
        return 0.0
    return 50.0 * (1 + min(4, int((u - 0.15) / 0.15)))


def btm(u):
    return conc(max(0.0, u - 0.04))


def _plot(d, box, f, dotted=True):
    x0, y0, x1, y1 = box
    for k in range(1, 4):
        y = y0 + k * (y1 - y0) // 4
        if dotted:
            for x in range(x0, x1, 4):
                d.line([(x, y), (x + 1, y)], fill=(40, 40, 40), width=1)
        else:
            d.line([(x0, y), (x1, y)], fill=(40, 40, 40), width=1)
    for k in range(1, 10):
        x = x0 + k * (x1 - x0) // 10
        d.line([(x, y0), (x, y1)], fill=(30, 30, 30), width=2)
    d.rectangle([x0, y0, x1, y1], outline=(30, 30, 30), width=2)
    # the wall clock: a label every five minutes, from the first whole five
    for k in range(0, 11):
        sec = START + 150 + k * 300
        x = x0 + (sec - START) / (MINUTES * 60.0) * (x1 - x0)
        if x > x1 - 10:
            break
        s = "%02d:%02d" % (sec // 3600, sec // 60 % 60)
        d.text((x - f.getlength(s) / 2, y1 + 8), s, fill=(20, 20, 20), font=f)


def sheet(blur=0.9, quality=55, shear_deg=0.35, rot_deg=0.0):
    """A made-up STEP interval sheet as a scanner returns it -> uint8 array
    (SH, SW, 3): sheared by `shear_deg` (the upright rules only), turned by
    `rot_deg`, blurred and JPEG'd."""
    from PIL import Image, ImageDraw, ImageFilter
    img = Image.new("RGB", (SW, SH), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f16, f18, f22, f28 = _font(16), _font(18), _font(22), _font(28)
    d.rectangle(PANEL, outline=(150, 60, 50), width=3)
    d.rectangle([PANEL[0], PANEL[1], PANEL[2], PANEL[1] + 40], fill=(225, 225, 225),
                outline=(150, 60, 50), width=3)
    d.text((660, 68), "Surface Chart", fill=(20, 20, 20), font=f22)
    d.line([(PANEL[0], 170), (PANEL[2], 170)], fill=(150, 60, 50), width=3)
    d.text((660, 108), "Interval 4", fill=(150, 40, 40), font=f28)
    d.text((560, 140), "1,234.50 m - 1,234.60 m", fill=(150, 40, 40), font=f22)
    # surface plot
    _plot(d, SURF, f16)
    x0, y0, x1, y1 = SURF
    for k in range(5):
        y = y0 + k * (y1 - y0) // 4
        s = "%d" % (100 - 25 * k)
        d.text((x0 - 12 - f18.getlength(s), y - 10), s, fill=(20, 20, 20), font=f18)
        s = "%d" % (20 - 5 * k)
        d.text((x1 + 12, y - 10), s, fill=(20, 20, 20), font=f18)
        s = "- %d" % (800 - 200 * k)
        d.text((x1 + 100, y - 10), s, fill=(20, 20, 20), font=f18)
    _rotated(img, "Pressure (MPa)", x0 - 90, (y0 + y1) // 2, ccw=True)
    _rotated(img, "Rate (m3/min)", x1 + 75, (y0 + y1) // 2, ccw=False)
    _rotated(img, "Concentration (kg/m3)", x1 + 180, (y0 + y1) // 2, ccw=False)
    xs = np.arange(x0 + 2, x1 - 1)
    for fn, top, rgb in ((btm, 800.0, TAN), (conc, 800.0, GREEN),
                         (rate, 20.0, BLUE), (pressure, 100.0, RED)):
        pts = [(float(x), y1 - fn((x - x0) / float(x1 - x0)) / top * (y1 - y0)) for x in xs]
        d.line(pts, fill=rgb, width=3)
    d.text((x0, y1 + 40), "Pressure (MPa)    Rate (m3/min)", fill=(20, 20, 20), font=f16)
    d.text((PANEL[0] + 20, y1 + 95),
           "01/02/2030 10:02:30 - 01/02/2030 10:52:30  Range: 50 min",
           fill=(20, 20, 20), font=f16)
    # the info table between the plots
    d.line([(PANEL[0], 900), (PANEL[2], 900)], fill=(150, 60, 50), width=2)
    d.text((PANEL[0] + 20, 910), "Comments:", fill=(20, 20, 20), font=f22)
    for k, s in enumerate(("Customer: Made Up Ltd.", "Job Type: Ball Drop",
                           "Date: 1/2/2030")):
        d.text((1000, 910 + 40 * k), s, fill=(20, 20, 20), font=f22)
    d.line([(PANEL[0], 1060), (PANEL[2], 1060)], fill=(150, 60, 50), width=2)
    # chemical plot: a caption bar and a frame with one pale pen
    d.rectangle([PANEL[0], 1180, PANEL[2], 1220], fill=(225, 225, 225),
                outline=(150, 60, 50), width=2)
    d.text((650, 1188), "Chemical Chart", fill=(20, 20, 20), font=f22)
    _plot(d, CHEM, f16)
    cx0, cy0, cx1, cy1 = CHEM
    for k in range(5):
        y = cy0 + k * (cy1 - cy0) // 4
        s = "%.1f" % (2.0 - 0.5 * k)
        d.text((cx0 - 12 - f18.getlength(s), y - 10), s, fill=(20, 20, 20), font=f18)
    d.line([(float(x), cy1 - 0.3 * (cy1 - cy0)) for x in range(cx0 + 2, cx1 - 1)],
           fill=(150, 220, 120), width=2)
    if rot_deg:
        img = img.rotate(rot_deg, resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    if shear_deg:
        t = math.tan(math.radians(shear_deg))
        img = img.transform(img.size, Image.AFFINE, (1, -t, 0, 0, 1, 0),
                            resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB"))


def scanned_page(arr, text=("Interval 4", "1,234.50 m - 1,234.60 m")):
    """A one-picture PDF page the way 00427 files one: the sheet stored on
    its side across a landscape page, turned up by /Rotate 270, with the
    scanner's OCR as invisible text."""
    from PIL import Image
    doc = fitz.open()
    page = doc.new_page(width=792, height=612)
    side = Image.fromarray(arr).rotate(-90, expand=True)    # as the scanner stored it
    buf = io.BytesIO()
    side.save(buf, "JPEG", quality=92)
    page.insert_image(page.rect, stream=buf.getvalue())
    for k, s in enumerate(text):
        page.insert_text((40, 40 + 16 * k), s, fontsize=10, render_mode=3)
    page.set_rotation(270)
    return doc, page


def _ruled(arr, x, ya, yb, dark=400):
    """Is column x inked over most of rows ya..yb?"""
    return float((np.asarray(arr)[ya:yb, x].astype(int).sum(axis=1) < dark).mean())


class Deskew(unittest.TestCase):
    def test_a_shear_of_the_upright_rules_alone_is_measured_and_undone(self):
        arr = sheet(blur=0.6, quality=80, shear_deg=0.35)
        out, (tv, th) = step1._deskew(arr)
        self.assertAlmostEqual(math.degrees(math.atan(tv)), 0.35, delta=0.03)
        self.assertLess(abs(math.degrees(math.atan(th))), 0.05)
        # straightened, the surface plot's left rule is one column again:
        # some column near it is inked from top to floor
        best = max(_ruled(out, x, SURF[1] + 5, SURF[3] - 5)
                   for x in range(SURF[0] - 12, SURF[0] + 12))
        self.assertGreater(best, 0.97)
        raw = max(_ruled(arr, x, SURF[1] + 5, SURF[3] - 5)
                  for x in range(SURF[0] - 12, SURF[0] + 12))
        self.assertLess(raw, 0.9)

    def test_a_turned_sheet_is_measured_both_ways(self):
        arr = sheet(blur=0.6, quality=80, shear_deg=0.0, rot_deg=0.5)
        _out, (tv, th) = step1._deskew(arr)
        self.assertAlmostEqual(abs(math.degrees(math.atan(tv))), 0.5, delta=0.05)
        self.assertAlmostEqual(abs(math.degrees(math.atan(th))), 0.5, delta=0.05)
        self.assertLess(tv * th, 0)            # a turn shears the two ways apart

    def test_a_straight_sheet_is_left_alone(self):
        arr = sheet(blur=0.6, quality=80, shear_deg=0.0)
        out, (tv, th) = step1._deskew(arr)
        self.assertEqual((tv, th), (0.0, 0.0))
        self.assertIs(out, arr)


class PlotBoxes(unittest.TestCase):
    def test_both_plots_inside_the_panel_and_not_the_panel(self):
        arr, _sh = step1._deskew(sheet())
        boxes = step1._scan_plot_boxes(arr)
        self.assertEqual(len(boxes), 2, boxes)
        for got, want in zip(boxes, (SURF, CHEM)):
            for g, w in zip(got, want):
                self.assertLessEqual(abs(g - w), 6, (got, want))

    def test_the_crop_reaches_the_panel_and_stops_at_the_table(self):
        arr, _sh = step1._deskew(sheet())
        boxes = step1._scan_plot_boxes(arr)
        x0, y0, x1, y1 = step1._scan_chart_crop(arr, boxes[0], boxes)
        self.assertTrue(PANEL[0] < x0 < PANEL[0] + 12, x0)
        self.assertTrue(PANEL[2] - 12 < x1 < PANEL[2], x1)
        self.assertTrue(170 <= y0 < SURF[1] - 15, y0)
        self.assertTrue(SURF[3] + 100 < y1 < 900, y1)


class BtmCheck(unittest.TestCase):
    """Btm Prop Conc is Prop Conc arriving downhole: on a scan, samples of
    its pale pen reading more sand than was pumped are another pen's."""

    def run_check(self, btm_v, prop_v):
        info = {"notes": []}
        chans = [{"label": "Btm Prop Conc", "values": np.asarray(btm_v, float),
                  "axis_frame": (800.0, 0.0), "ends": {"lead": 0}},
                 {"label": "Prop Conc", "values": np.asarray(prop_v, float),
                  "axis_frame": (800.0, 0.0)}]
        out = step1._scan_btm_check(chans, 1.0, info)
        got = {c["label"]: c for c in out}
        return got.get("Btm Prop Conc"), info["notes"]

    def test_sand_downhole_before_any_was_pumped_is_blanked(self):
        n = 3600
        prop = np.zeros(n)
        prop[1200:3000] = 200.0
        btm = np.zeros(n)
        btm[300:540] = 150.0                 # a pressure pen's fringe
        btm[1500:3300] = 200.0               # the real arrival, lagged
        b, notes = self.run_check(btm, prop)
        self.assertIsNotNone(b)
        v = b["values"]
        self.assertTrue(np.isnan(v[300:540]).all())
        self.assertTrue((v[1500:3300] == 200.0).all())
        self.assertIsNone(b["ends"])
        self.assertTrue(any("left blank" in s for s in notes))

    def test_more_than_was_ever_pumped_is_blanked(self):
        prop = np.full(2000, 250.0)
        btm = np.full(2000, 250.0)
        btm[900:960] = 330.0
        b, _notes = self.run_check(btm, prop)
        self.assertTrue(np.isnan(b["values"][900:960]).all())
        self.assertEqual(int(np.isfinite(b["values"]).sum()), 1940)

    def test_a_pen_read_on_too_little_of_the_stage_is_not_read(self):
        prop = np.full(2000, 100.0)
        btm = np.full(2000, np.nan)
        btm[:700] = 100.0
        b, notes = self.run_check(btm, prop)
        self.assertIsNone(b)
        self.assertTrue(any("not read" in s for s in notes))

    def test_a_clean_reading_is_left_as_it_is(self):
        prop = np.r_[np.zeros(500), np.full(1500, 150.0)]
        btm = np.r_[np.zeros(800), np.full(1200, 150.0)]
        b, notes = self.run_check(btm, prop)
        np.testing.assert_array_equal(b["values"], btm)
        self.assertEqual(notes, [])


def _ocr(words):
    """ar.ocr_words standing in for tesseract: every form of the strip
    returns `words` (text, x in the strip's own enlarged pixels, y)."""
    def fake(arr, psm=6, whitelist=""):
        k = arr.shape[0] / 46.0                   # the strip is 46 rows tall
        return [(t, x * k, 20 * k) for t, x in words]
    return fake


class ScanClock(unittest.TestCase):
    BOX = (100, 10, 1100, 500)

    def labels(self, texts, first=150.0, step=100.0):
        # positions in the strip, which starts 40 px left of the frame
        return [(t, first + step * k + 40) for k, t in enumerate(texts) if t]

    def fit(self, texts):
        img = np.full((560, 1200, 3), 255, np.uint8)
        with mock.patch.object(step1.ar, "ocr_words", _ocr(self.labels(texts))):
            return step1._scan_clock(img, self.BOX)

    def test_hours_the_scan_misread_are_put_back_on_the_minutes(self):
        # 08:40 .. 09:25 every 100 px, most hours misread, every minute right
        got = self.fit(["08:40", "03:45", "08:50", "02:55", "00:00", "06:05",
                        "09:10", "09:15", "08:20", "00:25"])
        self.assertIsNotNone(got)
        a, b = got
        self.assertAlmostEqual(b, 3.0, places=3)                  # 5 min / 100 px
        t0 = a + b * 250                                          # first label
        self.assertAlmostEqual(t0, 8 * 3600 + 40 * 60, delta=5)

    def test_a_ladder_over_midnight_keeps_one_day(self):
        a, b = self.fit(["23:45", "23:50", "23:55", "00:00", "00:05", "00:10"])
        self.assertAlmostEqual((a + b * 250) % 86400, 23 * 3600 + 45 * 60, delta=5)
        self.assertAlmostEqual(b, 3.0, places=3)

    def test_too_few_labels_is_no_clock(self):
        self.assertIsNone(self.fit(["10:05", "", "", "", "", "13:25"]))


@unittest.skipIf(fitz is None or not ocr_labels.available(), "needs PyMuPDF and tesseract")
class ScannedPage(unittest.TestCase):
    """The whole path: a scanned sheet in a PDF page, read by extract_page."""

    @classmethod
    def setUpClass(cls):
        cls.doc, cls.page = scanned_page(sheet())
        cls.got = step1.extract_page(cls.page) if step1.detect(cls.page) else None

    def test_the_page_is_a_step_chart_page(self):
        self.assertTrue(step1.detect(self.page))

    def test_its_surface_chart_reads(self):
        self.assertIsNotNone(self.got)
        meta, charts = self.got
        self.assertEqual(meta["stage"], 4)
        self.assertEqual(meta["interval"], "1,234.50-1,234.60 m")
        surf = [c for c in charts if c[0] == "t"]
        self.assertEqual(len(surf), 1, meta.get("skipped"))
        _tag, samples, chans, info = surf[0]
        self.assertAlmostEqual(len(samples) / 60.0, MINUTES, delta=1.0)
        h, m, s = (int(v) for v in info["clock_start"].split(":"))
        self.assertLess(abs(h * 3600 + m * 60 + s - START), 60)
        by = {c["label"]: np.asarray([np.nan if v is None else v for v in c["values"]], float)
              for c in chans}
        for name, fn, tol in (("Surface Pressure", pressure, 2.0), ("Slurry Rate", rate, 0.5),
                              ("Prop Conc", conc, 15.0), ("Btm Prop Conc", btm, 15.0)):
            self.assertIn(name, by)
            v = by[name]
            u = (np.arange(len(v)) + 0.5) / len(v)
            want = np.array([fn(x) for x in u])
            # away from the steps, where a pixel of time is a jump of value
            flat = np.array([abs(fn(min(1, x + 0.01)) - fn(max(0, x - 0.01))) < 1e-9 for x in u])
            ok = np.isfinite(v) & flat
            self.assertGreater(ok.mean(), 0.6, name)
            self.assertLess(float(np.median(np.abs(v[ok] - want[ok]))), tol, name)

    def test_the_geometry_places_the_plot_on_the_turned_page(self):
        _meta, charts = self.got
        g = [c for c in charts if c[0] == "t"][0][3]["geom"]
        self.assertEqual(g["axis"], "y")
        # the plot's left edge, time 0, on the unrotated page: the displayed
        # x of SURF[0] (in sheet px, 612 pt across SW px) is the unrotated y
        y_unrot = -g["ta"] / g["tb"]
        self.assertAlmostEqual(y_unrot, SURF[0] * 612.0 / SW, delta=4.0)
        # and the frame's top (value top) sits nearer the unrotated right
        self.assertGreater(g["v0"], g["v1"])

    def test_the_date_comes_from_the_sheet(self):
        meta, _charts = self.got
        self.assertEqual(meta["date"], "2030-01-02")

    def test_a_page_whose_ocr_kept_both_captions_reads_the_same(self):
        # 00427 p67's OCR kept "Surface Chart" and "Chemical Chart": the old
        # reader recognised it, took the sheet for one chart, found "no frame"
        _doc, page = scanned_page(sheet(), text=(
            "Surface Chart", "Interval 4", "1,234.50 m - 1,234.60 m", "Chemical Chart"))
        self.assertTrue(step1.detect(page))
        meta, charts = step1.extract_page(page)
        self.assertEqual(meta["stage"], 4)
        surf = [c for c in charts if c[0] == "t"]
        self.assertEqual(len(surf), 1, meta.get("skipped"))
        labels = {c["label"] for c in surf[0][2]}
        self.assertTrue({"Surface Pressure", "Slurry Rate", "Prop Conc"} <= labels, labels)

    def test_the_chemical_chart_is_reported_not_guessed(self):
        meta, charts = self.got
        self.assertFalse([c for c in charts if c[0] == "c"])
        self.assertTrue(any("chemical chart" in s for s in meta.get("skipped") or []))


@unittest.skipIf(fitz is None, "needs PyMuPDF")
class NotAScan(unittest.TestCase):
    def test_a_rendered_page_of_chart_images_is_not_taken_for_a_scan(self):
        from PIL import Image
        doc = fitz.open()
        page = doc.new_page(width=612, height=792)
        for r in (fitz.Rect(36, 60, 576, 380), fitz.Rect(36, 420, 576, 740)):
            buf = io.BytesIO()
            Image.new("RGB", (1300, 770), (255, 255, 255)).save(buf, "PNG")
            page.insert_image(r, stream=buf.getvalue())
        self.assertIsNone(step1._scan_image(page))

    def test_a_small_picture_on_a_page_is_not_a_scan(self):
        from PIL import Image
        doc = fitz.open()
        page = doc.new_page(width=612, height=792)
        buf = io.BytesIO()
        Image.new("RGB", (2000, 1500), (255, 255, 255)).save(buf, "PNG")
        page.insert_image(fitz.Rect(36, 60, 576, 465), stream=buf.getvalue())
        self.assertIsNone(step1._scan_image(page))

    def test_another_vendors_scan_without_the_step_title_is_not_claimed(self):
        doc, page = scanned_page(sheet(), text=("Stage 4", "Treating Pressure"))
        self.assertFalse(step1._detect_scanned(page))


if __name__ == "__main__":
    unittest.main()
