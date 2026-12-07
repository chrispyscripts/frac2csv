"""Liberty chart reader (lib1) — round 2 of the 2026-12-06 flag review.

Every page and every label here is MADE UP: small Liberty-style charts drawn
with PyMuPDF in the test itself, invented titles ("Stage 4 XYZ"), invented
tick values. Each case pins one defect Carmine reported.

  * the stage read off the report's page header instead of the chart's own
    title, so the title's suffix was lost and two charts of one stage fused
    under one label (#541, #832, #834, #835, #842, #843, #844).
  * a legend entry whose unit OCR mangled, dropped with its channel (#691,
    #713).
  * a legend word OCR never returned, leaving two entries one name and the
    second numbered "#2" (#694, #706).
  * a misread bottom tick label taken as the axis floor (#713).

  python3 -m unittest tests.test_r2_liberty
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import fitz                                                # noqa: E402
import lib1                                                # noqa: E402
import ocr_labels                                          # noqa: E402

RED = (1, 0, 0)
BLACK = (0, 0, 0)
RULE = (0.87, 0.87, 0.87)


def _text(page, cx, cy, s, color, size=8):
    """Write `s` so its span's bbox is CENTRED on (cx, cy)."""
    w = fitz.get_text_length(s, fontsize=size)
    page.insert_text((cx - w / 2, cy + 0.388 * size), s, fontsize=size,
                     color=color)


def _line(page, p0, p1, color, width):
    sh = page.new_shape()
    sh.draw_line(p0, p1)
    sh.finish(color=color, width=width, closePath=False)
    sh.commit()


def _chart(doc, header, title, title_tail=None):
    """One made-up Liberty treatment chart: a small report header, a large
    chart title, one red channel on a 0..100 ladder, an hour of clock.

    `title_tail`, when given, is printed as a SEPARATE run on the title's
    line, the way some sheets print a tag after the title."""
    page = doc.new_page(width=792, height=612)
    _text(page, 396, 16, header, BLACK, 8)
    _text(page, 600, 36, "Liberty Energy", BLACK, 8)
    tsize = 20
    w = fitz.get_text_length(title, fontsize=tsize)
    page.insert_text((300, 70), title, fontsize=tsize, color=BLACK)
    if title_tail:
        page.insert_text((300 + w + 6, 70), title_tail, fontsize=tsize,
                         color=BLACK)
    top, bot, x0, x1 = 150.0, 450.0, 100.0, 700.0
    _line(page, (x0, top), (x1, top), BLACK, 1.06)
    y = top + 30
    while y < bot - 1:
        _line(page, (x0, y), (x1, y), RULE, 0.06)
        y += 30
    _line(page, (x0, top), (x0, bot), BLACK, 2.5)
    _line(page, (x1, top), (x1, bot), BLACK, 2.5)
    x = x0 + 60
    while x < x1 - 1:
        _line(page, (x, top), (x, bot), RULE, 0.06)
        x += 60
    for cx, clock in ((x0 + 12, "10:00"), ((x0 + x1) / 2, "10:30"),
                      (x1 - 12, "11:00")):
        _text(page, cx, bot + 14, "2020/01/01", BLACK)
        _text(page, cx, bot + 24, clock, BLACK)
    _text(page, 200, 120, "Treating Pressure (MPa)", RED)
    for v in range(0, 101, 20):
        _text(page, 80, bot - v / 100 * (bot - top) - 11, "%d" % v, RED)
    pts = [(xx, bot - 0.6 * (bot - top)) for xx in range(int(x0), int(x1) - 4, 2)]
    sh = page.new_shape()
    sh.draw_polyline(pts)
    sh.finish(color=RED, width=1.7, closePath=False)
    sh.commit()
    return page


def _stage(header, title, title_tail=None):
    doc = fitz.open()
    page = _chart(doc, header, title, title_tail)
    return lib1.extract_page(page)[0].stage


class TheChartTitleNamesTheStage(unittest.TestCase):
    """The page header says "Stage 4"; the chart's own title says more."""

    def test_a_spaced_tag(self):
        # 00517 p181 (#844)
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4 XYZ"), "4 XYZ")

    def test_an_unspaced_tag_is_kept_as_printed(self):
        # 00517 p163 (#843): kept in its printed form, as for #714
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4QZ"), "4QZ")

    def test_mixed_case_words(self):
        # 00519 p164 (#832)
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4 Rinse Out"),
                         "4 Rinse Out")

    def test_the_second_chart_s_letter(self):
        # 00519 p166 (#832), 00521 p162 (#834): read off the header, both
        # charts of the stage had one label
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4A"), "4A")

    def test_a_tag_where_the_stage_should_be(self):
        # 00517 p147 (#842): the title names no stage, only a tag
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - XYZ QRS"), "4 XYZ QRS")

    def test_a_tag_printed_as_a_second_run_on_the_title_line(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4", "-XYZ"), "4 -XYZ")

    def test_the_number_keeps_the_form_it_was_read_in(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 04A"), "4A")

    def test_a_part_reads_as_an_attempt(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4 Part II"),
                         "4 Attempt 2")


class WhatTheTitleDoesNotChange(unittest.TestCase):

    def test_a_plain_title_is_the_plain_stage(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4"), "4")

    def test_header_and_title_disagreeing_on_the_number(self):
        # left exactly as it was read: the header's
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 5 XYZ"), "4")

    def test_a_decimal_is_not_a_name(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4.1"), "4")

    def test_the_of_n_title_reads_as_before(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - Stage 4 of 9"), "4")

    def test_a_tag_in_lowercase_words_is_not_taken(self):
        self.assertEqual(_stage("Made Up Pad Stage 4",
                                "Made Up Zone - plot of the job"), "4")

    def test_no_title_at_all(self):
        self.assertEqual(lib1._stage_from_title([], "4"), "4")
        self.assertIsNone(lib1._stage_from_title([(20.0, "Zone - XYZ")], None))


class TwoChartsOfOneStageStayTwo(unittest.TestCase):
    """#832/#834: the A chart "was not extracted" — under one label the two
    charts fuse downstream (same-key charts merge by sample index)."""

    def test_through_the_pipeline(self):
        import pipeline
        doc = fitz.open()
        _chart(doc, "Made Up Pad Stage 4", "Made Up Zone - Stage 4 XYZ")
        _chart(doc, "Made Up Pad Stage 4", "Made Up Zone - Stage 4A")
        res, _notes = pipeline.extract_document(doc, enable_raster=False)
        got = [r["meta"]["stage"] for r in res if r.get("type") == "series"]
        self.assertEqual(got, ["4 XYZ", "4A"])


def _ocr(t, cx, cy, color):
    return {"t": t, "cx": cx, "cy": cy, "color": color, "ocr": True}


class AnEntryWhoseUnitDidNotRead(unittest.TestCase):
    """#691, #713: "GORV Pressure (MPa)" read as the name on its row and the
    bracket as junk a line off it — the entry was dropped."""

    MAG, RED_, BLUE = 0xFF00FF, 0xFF0000, 0x0000FF

    def _legend(self, extra=()):
        return [_ocr("Treating", 300, 50, self.RED_),
                _ocr("Pressure", 345, 50, self.RED_),
                _ocr("(MPa)", 385, 50, self.RED_),
                _ocr("GORV", 300, 70, self.MAG),
                _ocr("Pressure", 345, 70, self.MAG),
                _ocr("qx", 381, 61, self.MAG)] + list(extra)

    def test_the_unit_of_its_kind_on_the_same_legend(self):
        got = {s["t"] for s in lib1._ocr_legend_spans(self._legend())}
        self.assertIn("GORV Pressure (MPa)", got)

    def test_no_entry_of_its_kind_no_unit(self):
        spans = [s for s in self._legend() if s["color"] != self.RED_] + [
            _ocr("Slurry", 300, 90, self.BLUE), _ocr("Rate", 345, 90, self.BLUE),
            _ocr("(m3/min)", 385, 90, self.BLUE)]
        got = {s["t"] for s in lib1._ocr_legend_spans(spans)}
        self.assertNotIn("GORV Pressure (MPa)", got)
        self.assertFalse(any(t.startswith("GORV") for t in got))

    def test_a_row_that_is_no_channel_name_stays_dropped(self):
        spans = self._legend()
        spans[3] = _ocr("Wobble", 300, 70, self.MAG)
        got = {s["t"] for s in lib1._ocr_legend_spans(spans)}
        self.assertFalse(any("Wobble" in t for t in got))


class AMisreadBottomLabel(unittest.TestCase):
    """#713: a ladder stepping evenly down to 0 read its 0 as another number,
    which became the axis floor and clipped a curve lying on zero up to it."""

    LADDER = [(250.0, 100.0, 0), (200.0, 160.0, 0), (150.0, 220.0, 0),
              (100.0, 280.0, 0), (50.0, 340.0, 0)]

    def test_the_label_that_is_no_rung_is_dropped(self):
        got = lib1._drop_a_misread(self.LADDER + [(13.0, 405.0, 0)])
        self.assertEqual(got, self.LADDER)

    def test_a_true_zero_printed_off_its_line_is_kept(self):
        pts = self.LADDER + [(0.0, 405.0, 0)]
        self.assertEqual(lib1._drop_a_misread(pts), pts)

    def test_two_bad_labels_change_nothing(self):
        pts = self.LADDER[:4] + [(31.0, 340.0, 0), (13.0, 405.0, 0)]
        self.assertEqual(lib1._drop_a_misread(pts), pts)

    def test_short_ladders_are_left_to_the_other_rules(self):
        pts = self.LADDER[:3] + [(13.0, 405.0, 0)]
        self.assertEqual(lib1._drop_a_misread(pts), pts)

    def test_the_floor_is_zero_through_a_blurred_label(self):
        # labels read a fraction off still sit on the 50 step
        self.assertEqual(lib1._ocr_floor([250, 200.3, 150, 100, 50.3], 50.3),
                         0.0)
        self.assertEqual(lib1._ocr_floor([25, 20, 15, 10], 10), 0.0)
        self.assertEqual(lib1._ocr_floor([25, 20, 15, 10.4], 10.4), 10.4)


@unittest.skipUnless(ocr_labels.available(), "tesseract is not installed")
class ALegendWordOcrNeverReturned(unittest.TestCase):
    """#694, #706: two entries came out with one name; read alone in its own
    ink, the second one's line prints the word the page read lost."""

    DARK, LIGHT = (0, 0.5, 0), (0.5, 1, 0)

    def test_the_line_read_alone_in_its_ink(self):
        doc = fitz.open()
        page = doc.new_page(width=792, height=612)
        page.insert_text((420, 90), "Prop Conc (kg/m3)", fontsize=9,
                         color=self.DARK)
        page.insert_text((420, 103), "BH Prop Conc (kg/m3)", fontsize=9,
                         color=self.LIGHT)
        k = ocr_labels.DPI / 72.0
        words = page.get_text("words")

        def boxes(y, skip=()):
            return [tuple(v * k for v in w[:4]) for w in words
                    if abs(w[3] - y) < 4 and w[4] not in skip]

        named = {(0x008000, 0): {"name": "Prop Conc", "unit": "kg/m3",
                                 "rboxes": boxes(90)},
                 # the page read lost "BH": only the other three words
                 (0x80FF00, 0): {"name": "Prop Conc", "unit": "kg/m3",
                                 "rboxes": boxes(103, skip=("BH",))}}
        lib1._reread_clashes(page, named)
        self.assertEqual(named[(0x008000, 0)]["name"], "Prop Conc")
        self.assertEqual(named[(0x80FF00, 0)]["name"], "BH Prop Conc")

    def test_no_clash_no_reread(self):
        named = {(1, 0): {"name": "Prop Conc", "unit": "kg/m3", "rboxes": None},
                 (2, 0): {"name": "BH Prop Conc", "unit": "kg/m3", "rboxes": None}}
        lib1._reread_clashes(None, named)
        self.assertEqual([v["name"] for v in named.values()],
                         ["Prop Conc", "BH Prop Conc"])


if __name__ == "__main__":
    unittest.main()
