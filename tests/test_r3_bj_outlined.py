"""BJ-1 charts with outlined labels whose bar glyphs were MERGED (#311, #312,
#313, #354).

  python3 -m pytest -q -p no:cacheprovider tests/test_r3_bj_outlined.py

00956-00959 are 2025 BJ books flattened like the #774 filings (every label a
filled path, no text layer), and bj1 already reads that shape. Two things
still kept every chart of theirs out, so each book came back "No extractable
data" with its 50-odd chart pages "skipped as schematics or tables that draw
like charts":

- The flattening merged a RUN of glyphs that are bare rectangles into one
  path. The title's "ll" of "Well", a well letter "I" and the dash after it
  became one path of four rectangles, wider than any glyph, so
  ocr_labels dropped it: the title came apart into "<id> - We" and
  "Stage NN" and detect, which wants the well id and the stage on ONE line,
  found neither (00956 p193).
- The well id is NTS-named with its quarter unit in lower case, which the
  well-id pattern did not allow.

The page here is built the way the template draws one, outlined the way the
filings were (the #774 recipe in test_bj_outline), and then has its bar
glyph run merged the way these books have it. Everything on it is made up.
"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz                                              # noqa: E402
import numpy as np                                       # noqa: E402

import bj1                                               # noqa: E402
import ocr_labels                                        # noqa: E402

X0, Y_TOP, X1, Y_BOT = 100.7, 197.6, 554.5, 572.3
TICK0, STEP = 131.28, 55.2                 # 09:00, then every 15 minutes
SEC_PER_PT = 900.0 / STEP
T_FIRST, T_LAST = 121.6, 533.5            # where the curves start and end
DAY = "Jun-14"
TITLE = "200/b-012-C-034-D-05 - Well I  - Stage 07"     # a made-up NTS id
TITLE_SIZE = 10.0
NAMES = (("Treat Press (MPa)", (1, 0, 0), 100.0),
         ("Slurry Rate (m3/min)", (0, 0, 1), 25.0),
         ("Surf Density (kg/m3)", (0, 0.5, 0), 2000.0),
         ("Perf Density (kg/m3)", (1, 0.55, 0), 2000.0))


def _t(x):
    return 9 * 3600 + (x - TICK0) * SEC_PER_PT


def _ramp(t, t0, secs, top):
    return float(np.clip((t - (9 * 3600 + t0)) / secs, 0, 1) * top)


def _press(t):
    return _ramp(t, 180, 600, 66.0)


def _rate(t):
    return _ramp(t, 300, 1500, 9.0)


def _surf(t):         # steps of 100 every 20 minutes from 09:20
    return float(min(max(0, int((t - (9 * 3600 + 1200)) // 1200) + 1), 4) * 100.0) \
        if t >= 9 * 3600 + 1200 else 0.0


def _perf(t):         # the same steps four minutes later
    return _surf(t - 240)


CURVES = (_press, _rate, _surf, _perf)


def _y(v, vmax):
    return Y_BOT - (Y_BOT - Y_TOP) * v / vmax


def _chart_page(doc):
    page = doc.new_page(width=612, height=792)
    sh = page.new_shape()
    for r in ((X0, Y_TOP, X0 + 0.72, Y_BOT), (X1 - 0.72, Y_TOP, X1, Y_BOT),
              (X0, Y_TOP, X1, Y_TOP + 0.72), (X0, Y_BOT - 0.72, X1, Y_BOT)):
        sh.draw_rect(fitz.Rect(r))
    sh.finish(fill=(0, 0, 0), color=None)
    sh.commit()
    for k in range(8):
        x = TICK0 + k * STEP
        sh = page.new_shape()
        sh.draw_line((x, Y_TOP + 0.4), (x, Y_BOT))
        sh.finish(color=(0.7, 0.7, 0.7), width=0.72, dashes="[2.28 .96] 0")
        sh.commit()
        sh = page.new_shape()
        sh.draw_line((x, Y_BOT - 6.1), (x, Y_BOT))
        sh.finish(color=(0, 0, 0), width=0.72)
        sh.commit()
        label = "%s %02d:%02d" % ((DAY,) + divmod(9 * 60 + 15 * k, 60))
        w = fitz.get_text_length(label, fontname="helv", fontsize=8)
        end = fitz.Point(x - 1.0, Y_BOT + 18)
        start = end + (-w * math.cos(math.radians(30)), w * math.sin(math.radians(30)))
        page.insert_text(start, label, fontsize=8, fontname="helv",
                         morph=(start, fitz.Matrix(30)))
    for k in range(6):                         # 0..100, 0..25 left; 0..2000 right
        y = _y(k, 5)
        for txt, right in ((str(20 * k), 52.6), (str(5 * k), 97.9)):
            w = fitz.get_text_length(txt, fontname="helv", fontsize=8)
            page.insert_text((right - w, y + 2.8), txt, fontsize=8, fontname="helv")
        page.insert_text((557.0, y + 2.8), str(400 * k), fontsize=8, fontname="helv")
    page.insert_text((36.0, 418.0), NAMES[0][0], fontsize=8, fontname="helv", rotate=90)
    page.insert_text((85.5, 432.0), NAMES[1][0], fontsize=8, fontname="helv", rotate=90)
    # both densities share the right-hand axis, their names stacked up it
    page.insert_text((578.5, 470.0), NAMES[2][0], fontsize=8, fontname="helv", rotate=90)
    page.insert_text((578.5, 385.0), NAMES[3][0], fontsize=8, fontname="helv", rotate=90)
    page.insert_text((241.9, 193.4), TITLE, fontsize=TITLE_SIZE, fontname="helv")
    for i, (name, col, _vmax) in enumerate(NAMES):
        y = 212.3 + 11.1 * i
        sh = page.new_shape()
        sh.draw_line((435.6, y), (451.0, y))
        sh.finish(color=col, width=1.4)
        sh.commit()
        page.insert_text((457.3, y + 2.8), name, fontsize=8, fontname="helv")
    xs = np.arange(T_FIRST, T_LAST + 0.01, 0.5)
    for fn, (_name, col, vmax) in zip(CURVES, NAMES):
        sh = page.new_shape()
        sh.draw_polyline([fitz.Point(x, _y(fn(_t(x)), vmax)) for x in xs])
        sh.finish(color=col, width=0.72, closePath=False)
        sh.commit()
    return page


def _outlined(page):
    svg = page.get_svg_image(text_as_path=True)
    return fitz.open("pdf", fitz.open("svg", svg.encode()).convert_to_pdf())


def _bar(d):
    """The rectangle a filled glyph path IS, or None."""
    if d.get("type") != "f" or d.get("fill") is None:
        return None
    r = fitz.Rect(d["rect"])
    if r.width > ocr_labels.OUTLINE_GLYPH_MAX or r.height > ocr_labels.OUTLINE_GLYPH_MAX:
        return None
    its = d["items"]
    if len(its) == 1 and its[0][0] == "re":
        return r
    if len(its) == 4 and all(it[0] == "l" for it in its) and all(
            abs(it[1].x - it[2].x) < 1e-3 or abs(it[1].y - it[2].y) < 1e-3 for it in its):
        return r
    return None


def _replay(page, merge=True):
    """The page drawn again path by path, with every run of two or more bar
    glyphs merged into ONE path of rectangles — what 00956-00959's
    flattening did. Returns the new document."""
    out = fitz.open()
    new = out.new_page(width=page.rect.width, height=page.rect.height)
    drs = page.get_drawings()

    def emit(d):
        sh = new.new_shape()
        for it in d["items"]:
            k = it[0]
            if k == "l":
                sh.draw_line(it[1], it[2])
            elif k == "c":
                sh.draw_bezier(*it[1:5])
            elif k == "re":
                sh.draw_rect(it[1])
            elif k == "qu":
                sh.draw_quad(it[1])
        fill = d.get("fill") if d.get("type") in ("f", "fs") else None
        color = d.get("color") if d.get("type") in ("s", "fs") else None
        sh.finish(fill=fill, color=color, width=d.get("width") or 0.0,
                  dashes=d.get("dashes") if color is not None else None,
                  even_odd=bool(d.get("even_odd")),
                  closePath=bool(d.get("closePath")))
        sh.commit()

    i = 0
    while i < len(drs):
        r = _bar(drs[i]) if merge else None
        j = i
        if r is not None:
            while j + 1 < len(drs):
                q = _bar(drs[j + 1])
                if q is None or drs[j + 1]["fill"] != drs[i]["fill"] \
                        or q.y0 > r.y1 or q.y1 < r.y0 or q.x0 - _bar(drs[j]).x1 > 8:
                    break
                j += 1
        if j > i:
            sh = new.new_shape()
            for d in drs[i:j + 1]:
                sh.draw_rect(_bar(d))
            sh.finish(fill=drs[i]["fill"], color=None)
            sh.commit()
            i = j + 1
            continue
        emit(drs[i])
        i += 1
    return out


def _built():
    src = fitz.open()
    _chart_page(src)
    return src, _replay(_outlined(src[0])[0])


class _Built(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src, cls.doc = _built()
        cls.page = cls.doc[0]


class TheShape(_Built):
    """What the pages are, from geometry alone — no OCR needed."""

    def test_the_page_has_no_text_and_a_merged_bar_run(self):
        self.assertEqual(self.page.get_text().strip(), "")
        runs = [d for d in self.page.get_cdrawings()
                if d.get("type") == "f" and len(d["items"]) >= 2
                and all(it[0] == "re" for it in d["items"])
                and fitz.Rect(d["rect"]).width > ocr_labels.OUTLINE_GLYPH_MAX
                and fitz.Rect(d["rect"]).height < ocr_labels.OUTLINE_GLYPH_MAX]
        # the title's "ll", "I" and "-": one path, wider than any glyph
        self.assertEqual([len(d["items"]) for d in runs], [4])

    def test_the_title_regroups_as_one_string(self):
        groups = ocr_labels.outline_groups(self.page)
        row = [g for g in groups if g["dir"] == (1.0, 0.0)
               and abs((g["rect"].y0 + g["rect"].y1) / 2 - 189.5) < 4]
        glyphs = sum(1 for ch in TITLE if not ch.isspace())
        self.assertEqual([g["n"] for g in row], [glyphs])
        self.assertTrue(bj1._clock_slant(groups))

    def test_the_lower_case_quarter_unit_is_a_well_id(self):
        self.assertIsNotNone(bj1._WELL_ID.search(TITLE))
        self.assertEqual(bj1.parse_title(TITLE), ("200B012C034D0500", "7"))
        # the upper-case form reads as it always did
        self.assertEqual(bj1.parse_title(TITLE.replace("/b-", "/B-")),
                         ("200B012C034D0500", "7"))

    def test_bars_with_nothing_written_beside_them_stay_out(self):
        # a dashed rule drawn as one filled path of dashes, and four tick
        # marks drawn as one path wider than a glyph with a word drawn right
        # after it, but far below: neither is a run of letters
        doc = fitz.open()
        page = doc.new_page(width=300, height=300)
        sh = page.new_shape()
        for k in range(40):
            sh.draw_rect(fitz.Rect(150, 20 + 6 * k, 150.7, 23 + 6 * k))
        sh.finish(fill=(0, 0, 0), color=None)
        sh.commit()
        sh = page.new_shape()
        for k in range(4):
            sh.draw_rect(fitz.Rect(40 + 6.0 * k, 50, 40.8 + 6.0 * k, 57))
        sh.finish(fill=(0, 0, 0), color=None)
        sh.commit()
        page.insert_text((60, 120), "Stage", fontsize=8, fontname="helv")
        flat = _outlined(page)
        self.assertEqual(sorted(g["n"] for g in ocr_labels.outline_groups(flat[0])), [5])

    def test_a_bar_run_inside_a_word_is_split_into_its_glyphs(self):
        # five bar glyphs in a row ("ll lI-"), merged into one path wider
        # than any glyph, between an "e" and an "s" of the same ink
        doc = fitz.open()
        page = doc.new_page(width=300, height=100)
        page.insert_text((40, 50), "Hell lI-s", fontsize=12, fontname="helv")
        merged = _replay(_outlined(page)[0])
        groups = ocr_labels.outline_groups(merged[0])
        self.assertEqual([g["n"] for g in groups], [8])


@unittest.skipUnless(ocr_labels.available(), "tesseract not installed")
class TheReading(_Built):
    """Read through bj1 and the pipeline, against the page as drawn."""

    def test_detect_fires(self):
        self.assertTrue(bj1.detect(self.page))

    def test_the_chart_reads_as_drawn(self):
        meta, samples, data, units = bj1.extract_page(self.page)
        self.assertEqual(meta.uwi, "200B012C034D0500")
        self.assertEqual(meta.stage, "7")
        names = [n.split(" (")[0] for n, _c, _v in NAMES]
        self.assertEqual(sorted(data), sorted(names))
        self.assertEqual(units, {n.split(" (")[0]: n.split("(")[1].rstrip(")")
                                 for n, _c, _v in NAMES})
        self.assertEqual(meta.axes["Treat Press"], (0.0, 100.0))
        self.assertEqual(meta.axes["Slurry Rate"], (0.0, 25.0))
        self.assertEqual(meta.axes["Perf Density"], (0.0, 2000.0))
        h, m, s = (int(v) for v in meta.start_time.split(":"))
        start = h * 3600 + m * 60 + s
        self.assertAlmostEqual(start, _t(T_FIRST), delta=20)
        self.assertAlmostEqual(meta.duration_min * 60,
                               _t(T_LAST) - _t(T_FIRST), delta=60)
        for clock in (9 * 3600 + 600, 9 * 3600 + 1500, 9 * 3600 + 2700,
                      10 * 3600 + 1800, 10 * 3600 + 2400):
            i = int(clock - start)
            for fn, (name, _c, vmax) in zip(CURVES, NAMES):
                # a density step's riser is vertical: read either side of
                # it a minute away, never on it
                self.assertAlmostEqual(data[name.split(" (")[0]][i], fn(clock),
                                       delta=0.015 * vmax, msg=(name, clock))

    def test_the_pipeline_exports_one_bj_chart(self):
        import pipeline
        _src, doc = _built()
        res, notes = pipeline.extract_document(
            doc, sample_sec=1.0, enable_raster=True,
            filename="09999-200B012C034D0500_99999_COMP_2025AUG01.PDF")
        series = [r for r in res if r.get("type") == "series"]
        self.assertEqual(len(series), 1, notes)
        self.assertEqual(series[0]["source"], "BJ chart")
        self.assertEqual(series[0]["meta"]["stage"], "7")
        self.assertEqual(series[0]["meta"]["date"], "2025-06-14")
        self.assertFalse(any("draw like charts" in n for n in notes), notes)


if __name__ == "__main__":
    unittest.main()
