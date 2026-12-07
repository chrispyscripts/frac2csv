"""STEP's lettered chemical charts, read one pen per channel from their own key.

The 2020-2025 books print, under each Surface Chart, a "Chemical Chart" with
lettered value axes ("C - Chem Conc", "B - Chem Conc", "A - Chem Conc" on the
left, "D - Clean Rate" on the right) and a key UNDER the plot that lists each
axis's pens under a header carrying its letter. Read through the hue
families, one "Chem Conc (green)" on the innermost axis jumped between
different pens' lines (Carmine, #728, #732, #733), 01135 p145 read no
chemical at all (#734) and 01308 p120 the clean rate alone (#735).

Every chart here is made up: its pens, names and values are invented. The
whole-chart cases render real text and need tesseract.

  python3 -m unittest tests.test_step_chem_lettered
"""
import io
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

W, H = 1100, 850
BOX = (230, 10, 1000, 680)
LEFT = (("B", "Chem Conc (L/m3)", 5.0, 150), ("A", "Chem Conc (L/m3)", 1.0, None))
RIGHT = (("C", "Clean Rate (m3/min)", 20.0, None),)

GREEN, PALE_GREEN, DARK_GREEN = (60, 180, 40), (120, 235, 50), (30, 110, 10)
BROWN, CYAN = (150, 80, 40), (110, 225, 230)


def _font(size):
    from PIL import ImageFont
    return ImageFont.load_default(size=size)


def _rotated(img, text, cx, cy, ccw):
    from PIL import Image, ImageDraw
    f = _font(12)
    t = Image.new("RGB", (int(f.getlength(text)) + 4, 18), (255, 255, 255))
    ImageDraw.Draw(t).text((2, 1), text, fill=(40, 40, 40), font=f)
    t = t.rotate(90 if ccw else -90, expand=True)
    img.paste(t, (int(cx - t.width / 2), int(cy - t.height / 2)))


def chart(pens, left=LEFT, right=RIGHT, legend=None, plain=False):
    """A made-up chemical chart image (H, W, 3), JPEG'd as the books are.

    pens: [(name, unit, rgb, axis letter, value(t) for t in 0..1, or None)].
    legend: its columns, each [("hdr", text) | ("pen", index) | ("gap",
    None)]; by default
    one column per axis, its header then its pens. plain=True prints the
    headers without "Chem" or letters (a key this reader does not take)."""
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = BOX
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    f11, f12 = _font(11), _font(12)
    for k in range(1, 4):
        y = y0 + k * (y1 - y0) // 4
        d.line([(x0, y), (x1, y)], fill=(0, 0, 0), width=1)
    for k in range(1, 10):
        x = x0 + k * (x1 - x0) // 10
        d.line([(x, y0), (x, y1)], fill=(0, 0, 0), width=1)
    tops, prev = {}, 0
    for letter, title, top, rule in left:
        edge = rule if rule is not None else x0
        if rule is not None:
            d.line([(rule, y0), (rule, y1)], fill=(205, 205, 205), width=1)
        for k in range(5):
            y = y0 + k * (y1 - y0) // 4
            s = "%.2f" % (top * (4 - k) / 4.0)
            d.text((edge - 8 - f12.getlength(s), y - 7), s, fill=(0, 0, 0), font=f12)
        _rotated(img, f"{letter} - {title}", prev + 14, (y0 + y1) // 2, ccw=True)
        tops[letter], prev = top, edge
    for letter, title, top, _rule in right:
        for k in range(5):
            y = y0 + k * (y1 - y0) // 4
            d.text((x1 + 6, y - 7), "%g" % (top * (4 - k) / 4.0), fill=(0, 0, 0), font=f12)
        _rotated(img, f"{letter} - {title}", x1 + 60, (y0 + y1) // 2, ccw=False)
        tops[letter] = top
    for k in range(11):
        x = x0 + k * (x1 - x0) // 10
        s = "%02d:%02d" % (10 + (k * 10) // 60, (k * 10) % 60)
        d.text((x - f11.getlength(s) / 2, y1 + 5), s, fill=(0, 0, 0), font=f11)
    xs = np.arange(x0 + 1, x1 - 1)
    for _name, _unit, rgb, letter, fn in pens:
        if fn is None:
            continue
        ys = [y1 - fn((x - x0) / float(x1 - x0)) / tops[letter] * (y1 - y0) for x in xs]
        d.line([(float(x), float(y)) for x, y in zip(xs, ys)], fill=tuple(rgb), width=2)
    d.rectangle([x0, y0, x1, y1], outline=(0, 0, 0), width=2)
    if legend is None:
        legend = [[("hdr", f"{l} - {t}")] + [("pen", i) for i, p in enumerate(pens) if p[3] == l]
                  for l, t, _top, _r in list(left) + list(right)]
    cx = x0 + 10
    for col in legend:
        y, widest = y1 + 30, 0
        for kind, val in col:
            if kind == "gap":
                y += 16
                continue
            if kind == "hdr":
                if plain:
                    val = val.split(" - ", 1)[-1].replace("Chem ", "")
                d.text((cx, y), val, fill=(0, 0, 0), font=f11)
                widest = max(widest, f11.getlength(val))
            else:
                name, unit, rgb, _l, _fn = pens[val]
                d.rectangle([cx, y + 3, cx + 6, y + 9], fill=tuple(rgb))
                s = f"{name} ({unit})"
                d.text((cx + 10, y), s, fill=(60, 60, 60), font=f11)
                widest = max(widest, 10 + f11.getlength(s))
            y += 16
        cx += int(widest) + 40
    d.text((5, H - 15), "01/02/2030 10:00:00 - 01/02/2030 11:40:00", fill=(0, 0, 0), font=f11)
    d.text((W // 2 - 40, H - 15), "Chemical Chart", fill=(0, 0, 0), font=f12)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return np.asarray(Image.open(io.BytesIO(buf.getvalue())).convert("RGB"))


def page_of(img):
    """A one-chart page as the 2024 books lay it out: "Interval N" over the
    chart, "Chemical Chart" captioning it, "Surface Chart" elsewhere."""
    from PIL import Image
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((60, 40), "Interval 3", fontsize=12)
    page.insert_text((60, 96), "Chemical Chart", fontsize=10)
    page.insert_text((60, 760), "Surface Chart", fontsize=10)
    buf = io.BytesIO()
    Image.fromarray(np.asarray(img, np.uint8)).save(buf, "PNG")
    page.insert_image(fitz.Rect(60, 110, 552, 490), stream=buf.getvalue())
    return doc, page


def channels(img):
    """The chemical chart's channels as the page reader exports them."""
    doc, page = page_of(img)
    _meta, out = step1.extract_page(page)
    if not out:
        return {}, {"notes": []}
    _tag, _samples, chans, info = out[0]
    return {c["label"]: c for c in chans}, info


def med(c):
    return float(np.nanmedian(np.asarray(c["values"], float)))


def wobble(level, amp=0.1):
    return lambda t: level + amp * np.sin(t * 40)


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class EachPenOnItsOwnAxis(unittest.TestCase):
    """Three pens, three axes: a friction reducer at 2.0 on B (0..5), an
    additive at 0.3 on A (0..1), the clean rate on C (0..20). The hue reader
    read the green on A — 0.4 — under a colour's name."""

    @classmethod
    def setUpClass(cls):
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("CHEM-A", "L/m3", BROWN, "A", lambda t: 0.3),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: min(10.0, 30 * t))]
        cls.got, cls.info = channels(chart(pens))

    def test_one_channel_per_pen_named_from_the_key(self):
        self.assertEqual(set(self.got), {"FR-X", "CHEM-A", "Combined Clean Rate"})

    def test_each_on_its_own_axis(self):
        self.assertAlmostEqual(med(self.got["FR-X"]), 2.0, delta=0.15)
        self.assertEqual(tuple(round(v, 2) for v in self.got["FR-X"]["axis_frame"]), (5.0, 0.0))
        self.assertAlmostEqual(med(self.got["CHEM-A"]), 0.3, delta=0.03)
        self.assertEqual(tuple(round(v, 2) for v in self.got["CHEM-A"]["axis_frame"]), (1.0, 0.0))
        v = np.asarray(self.got["Combined Clean Rate"]["values"], float)
        self.assertAlmostEqual(float(np.nanmax(v)), 10.0, delta=0.4)

    def test_units_from_the_key(self):
        self.assertEqual(self.got["FR-X"]["unit"], "L/m3")
        self.assertEqual(self.got["Combined Clean Rate"]["unit"], "m3/min")


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class NoChannelJumpsBetweenTwoGreens(unittest.TestCase):
    """A pale and a dark green on one axis, 3.0 and 1.0: each channel stays
    on its own line (the hue reader's one green took either)."""

    @classmethod
    def setUpClass(cls):
        pens = [("FR-L", "L/m3", PALE_GREEN, "B", wobble(3.0, 0.15)),
                ("FR-D", "L/m3", DARK_GREEN, "B", wobble(1.0, 0.15)),
                ("CHEM-A", "L/m3", BROWN, "A", lambda t: 0.3),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        cls.got, cls.info = channels(chart(pens))

    def test_both_read_apart(self):
        for name, level in (("FR-L", 3.0), ("FR-D", 1.0)):
            v = np.asarray(self.got[name]["values"], float)
            v = v[np.isfinite(v)]
            self.assertAlmostEqual(float(np.median(v)), level, delta=0.15)
            # never onto the other line, two units away
            self.assertLess(float(np.abs(v - level).max()), 0.6, name)


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class OneColourTwoPens(unittest.TestCase):
    """Two pens the key draws in all but the same green are not guessed
    between: on one axis one channel labelled as a mix, on two axes none,
    and a note names them."""

    def test_on_one_axis_a_mix(self):
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("FR-Y", "L/m3", (66, 176, 46), "B", None),
                ("CHEM-A", "L/m3", BROWN, "A", lambda t: 0.3),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        got, info = channels(chart(pens))
        self.assertNotIn("FR-X", got)
        self.assertNotIn("FR-Y", got)
        self.assertIn("FR-X / FR-Y (mixed)", got)
        self.assertAlmostEqual(med(got["FR-X / FR-Y (mixed)"]), 2.0, delta=0.15)
        self.assertTrue(any("FR-X" in n and "FR-Y" in n and "one colour" in n
                            for n in info["notes"]), info["notes"])

    def test_on_two_axes_neither(self):
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("FR-Y", "L/m3", (66, 176, 46), "A", lambda t: 0.5),
                ("CHEM-A", "L/m3", BROWN, "A", lambda t: 0.3),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        got, info = channels(chart(pens))
        self.assertFalse(any("FR-" in k for k in got), sorted(got))
        self.assertIn("CHEM-A", got)
        self.assertTrue(any("FR-X" in n and "FR-Y" in n and "different axes" in n
                            for n in info["notes"]), info["notes"])


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class AGroupRunsOnIntoTheNextColumn(unittest.TestCase):
    """A group too long for its column runs on at the top of the next, under
    no header of its own (00703 p223): those pens are still the last
    header's, on its axis."""

    def test_the_run_on_pen_keeps_its_axis(self):
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("CHEM-A", "L/m3", BROWN, "A", lambda t: 0.3),
                ("CHEM-Z", "L/m3", (200, 30, 200), "A", lambda t: 0.8),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        legend = [[("hdr", "B - Chem Conc (L/m3)"), ("pen", 0),
                   ("hdr", "A - Chem Conc (L/m3)"), ("pen", 1)],
                  [("gap", None), ("pen", 2)],
                  [("hdr", "C - Clean Rate (m3/min)"), ("pen", 3)]]
        got, _info = channels(chart(pens, legend=legend))
        self.assertAlmostEqual(med(got["FR-X"]), 2.0, delta=0.15)
        self.assertAlmostEqual(med(got["CHEM-A"]), 0.3, delta=0.03)
        # on A (0..1), not B (0..5), where it would read 4.0
        self.assertAlmostEqual(med(got["CHEM-Z"]), 0.8, delta=0.05)
        self.assertEqual(tuple(round(v, 2) for v in got["CHEM-Z"]["axis_frame"]), (1.0, 0.0))


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class AShutdownIsOnTheFloor(unittest.TestCase):
    """Every pen drops to zero for a fifth of the chart and nothing is drawn
    above the floor: each reads zero there, not a gap the bridging would
    cross with a slope from one height to the next."""

    def test(self):
        down = lambda level: (lambda t: 0.0 if 0.4 <= t <= 0.6 else level)
        pens = [("FR-X", "L/m3", GREEN, "B", down(2.0)),
                ("CHEM-A", "L/m3", BROWN, "A", down(0.3)),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", down(12.0))]
        got, _info = channels(chart(pens))
        for name, level in (("FR-X", 2.0), ("CHEM-A", 0.3)):
            v = np.asarray(got[name]["values"], float)
            mid = v[int(0.45 * len(v)):int(0.55 * len(v))]
            self.assertTrue(np.isfinite(mid).all(), name)
            self.assertLess(float(np.abs(mid).max()), 0.1 * level, name)
            self.assertAlmostEqual(float(np.nanmedian(v[:int(0.3 * len(v))])), level,
                                   delta=0.15 * level)


@unittest.skipUnless(ocr_labels.available() and fitz, "needs tesseract and PyMuPDF")
class AKeyThatDoesNotReadFallsBack(unittest.TestCase):
    """No lettered chemical key, no new reading: the chart goes to the reader
    it always went to, and comes out exactly as that reads it."""

    def test_as_before(self):
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        img = chart(pens, plain=True)
        self.assertIsNone(step1._lettered_chem_chart(img))
        got, _info = channels(img)
        with mock.patch.object(step1, "_lettered_chem_chart", return_value=None):
            old, _info = channels(img)
        self.assertEqual(sorted(got), sorted(old))
        for k, c in old.items():
            np.testing.assert_array_equal(got[k]["values"], c["values"])

    def test_an_unlettered_key_is_the_older_books_and_left_to_them(self):
        # the 2017 books print "Chem Conc (L/m3)" headers with no letter and
        # order their key by other rules (_legend_below_channels)
        pens = [("FR-X", "L/m3", GREEN, "B", wobble(2.0)),
                ("COMBINED CLEAN RATE", "m3/min", CYAN, "C", lambda t: 12.0)]
        legend = [[("hdr", "Chem Conc (L/m3)"), ("pen", 0)],
                  [("hdr", "Clean Rate (m3/min)"), ("pen", 1)]]
        self.assertIsNone(step1._lettered_chem_chart(chart(pens, legend=legend)))


class AxisLetters(unittest.TestCase):
    def test_titles_and_headers(self):
        f = step1._axis_letter
        self.assertEqual(f("C - Chem Conc (kg/m3)/(L/m3)")[:2], ("C", "conc"))
        self.assertEqual(f("D - Clean Rate (m3/min)")[:2], ("D", "rate"))
        self.assertEqual(f("Cc - Chem Conc (kg/m*)")[:2], ("C", "conc"))
        self.assertEqual(f("A.- Chem Conc (L/m*)")[:2], ("A", "conc"))
        self.assertEqual(f("4. ~ Clean Rate (m3/min)")[:2], ("A", "rate"))
        self.assertEqual(f("B - Chemical Concentration (kg/m3)/(L/m3)")[:2], ("B", "conc"))
        self.assertEqual(f("Clean Rate (m3/min)")[:2], (None, "rate"))
        self.assertEqual(f("Pressure (MPa)")[:2], (None, "pressure"))

    def test_entry_names(self):
        f = step1._lettered_entry_name
        self.assertEqual(f("FR-X (L/m3)"), ("FR-X", "L/m3"))
        self.assertEqual(f("CHEM-A Cone. (Lim?)"), ("CHEM-A Conc", "L/m3"))
        self.assertEqual(f("XQ-7 kg/m\")"), ("XQ-7", "kg/m3"))
        self.assertEqual(f("COMBINED CLEAN RATE (m*/min)"), ("Combined Clean Rate", "m3/min"))


class GroupsToAxes(unittest.TestCase):
    def g(self, letter, qty="conc"):
        return {"letter": letter, "qty": qty, "header": "", "entries": [{}]}

    def a(self, letter, qty="conc"):
        return {"letter": letter, "qty": qty, "cal": (1.0, -0.01, 5)}

    def test_by_letter(self):
        groups = [self.g("C"), self.g("B"), self.g("A"), self.g("D", "rate")]
        axes = [self.a("C"), self.a("B"), self.a("A"), self.a("D", "rate")]
        self.assertEqual(step1._axes_for_groups(groups, axes), [0, 1, 2, 3])
        # the key's order need not be the axes' where every letter read
        self.assertEqual(step1._axes_for_groups([self.g("A"), self.g("C")],
                                                [self.a("C"), self.a("A")]), [1, 0])

    def test_by_position_where_a_letter_did_not_read(self):
        groups = [self.g("A"), self.g("B"), self.g(None, "rate")]
        axes = [self.a(None), self.a("B"), self.a(None, "rate")]
        self.assertEqual(step1._axes_for_groups(groups, axes), [0, 1, 2])

    def test_refused_where_they_disagree(self):
        self.assertIsNone(step1._axes_for_groups([self.g("A"), self.g("B")],
                                                 [self.a(None), self.a(None), self.a(None)]))
        self.assertIsNone(step1._axes_for_groups([self.g("A", "rate"), self.g(None)],
                                                 [self.a(None, "conc"), self.a(None)]))


class SamePen(unittest.TestCase):
    def test_close_colours_are_one_pen(self):
        self.assertTrue(step1._same_pen((137, 224, 49), (127, 236, 18)))
        self.assertTrue(step1._same_pen((140, 132, 142), (135, 136, 136)))

    def test_apart(self):
        self.assertFalse(step1._same_pen((77, 213, 10), (75, 163, 6)))
        self.assertFalse(step1._same_pen((135, 135, 135), (141, 80, 61)))


class ADryAdditiveIsNotProppant(unittest.TestCase):
    """A pen the chemical key lists in kg/m3 on a 0..2 axis is a dry
    additive; a "kg/m3" curve on so small an axis from anywhere else is still
    a misnamed proppant concentration and is refused."""

    def test(self):
        chem = {"key": "series-chem-xq-7", "label": "XQ-7", "unit": "kg/m3",
                "axis_frame": (2.0, 0.0)}
        self.assertIsNone(step1.impossible_axis(chem))
        other = dict(chem, key="series-green", label="Prop Conc")
        self.assertIsNotNone(step1.impossible_axis(other))



class HiddenUnderAnotherPen(unittest.TestCase):
    """A pen out of sight between two of its readings, where another pen's ink
    keeps its row, is held at that height rather than bridged by a slope
    (00703 p223, #728)."""

    def scene(self):
        import numpy as np
        sub = np.zeros((100, 120), bool)
        other = np.zeros((100, 120), bool)
        py = np.full(120, np.nan)
        sub[49:52, 0:21] = True
        py[0:21] = 50.0
        return np, sub, other, py

    def test_held_at_its_own_height(self):
        np, sub, other, py = self.scene()
        sub[49:52, 80:101] = True
        py[80:101] = 50.0
        other[49:52, 15:86] = True
        out, n = step1._hold_hidden(py, sub, other)
        self.assertEqual(n, 59)
        self.assertTrue(np.all(out[21:80] == 50.0))

    def test_steps_where_the_first_height_stops_being_inked(self):
        np, sub, other, py = self.scene()
        sub[69:72, 80:101] = True
        py[80:101] = 70.0
        other[49:52, 15:41] = True
        other[69:72, 41:86] = True
        out, n = step1._hold_hidden(py, sub, other)
        self.assertTrue(np.all(out[21:41] == 50.0))
        self.assertTrue(np.all(out[41:80] == 70.0))

    def test_no_other_ink_is_left_for_the_bridging(self):
        np, sub, other, py = self.scene()
        sub[69:72, 80:101] = True
        py[80:101] = 70.0
        out, n = step1._hold_hidden(py, sub, other)
        self.assertEqual(n, 0)
        self.assertTrue(np.all(np.isnan(out[21:80])))

    def test_both_heights_inked_throughout_says_nothing(self):
        np, sub, other, py = self.scene()
        sub[69:72, 80:101] = True
        py[80:101] = 70.0
        other[49:52, 15:86] = True
        other[69:72, 15:86] = True
        out, n = step1._hold_hidden(py, sub, other)
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
