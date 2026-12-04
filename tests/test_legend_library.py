"""The legend library shipped with the app (legend_library.json): pictures
other printouts' legends name, for the pictures a printout's own legend
leaves out. It holds a picture's digest, group, term and size and nothing
else, every term one the app's vocabulary names (a code a legend made up,
"raw:...", can be anything, a company's logo among them), and the app reads
with it unless told not to.

Run: python3 -m unittest tests.test_legend_library
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

try:
    import fitz
except ImportError:          # pragma: no cover
    fitz = None

PATH = os.path.join(ROOT, "legend_library.json")
GROUPS = {"rock", "mineral", "stringer", "fossil", "texture", "show", "porosity", "rounding", "sorting",
          "event", "interval", "directional", "perm", "quality", "photo", "misc"}


class Shipped(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(PATH, encoding="utf-8") as f:
            cls.lib = json.load(f)

    def test_its_form(self):
        self.assertEqual(self.lib["schema"], "frac2csv/legend-library/1")
        self.assertEqual(self.lib["pictures"], len(self.lib["by_digest"]))
        self.assertGreater(len(self.lib["by_digest"]), 1000)

    def test_a_picture_is_its_digest_group_term_and_size_only(self):
        for dig, e in self.lib["by_digest"].items():
            self.assertRegex(dig, r"^[0-9a-f]{32}$")
            self.assertEqual(set(e), {"group", "term", "px"}, dig)
            self.assertIn(e["group"], GROUPS, dig)
            self.assertEqual(len(e["px"]), 2, dig)

    def test_only_terms_the_vocabulary_names(self):
        made_up = sorted({e["term"] for e in self.lib["by_digest"].values() if e["term"].startswith("raw:")})
        self.assertEqual(made_up, [])

    def test_shows_and_porosity_types_are_in_it(self):
        groups = [e["group"] for e in self.lib["by_digest"].values()]
        self.assertGreater(groups.count("show"), 50)
        self.assertGreater(groups.count("porosity"), 50)


@unittest.skipUnless(fitz, "needs PyMuPDF")
class InTheApp(unittest.TestCase):
    def test_the_app_reads_with_it_unless_told_not_to(self):
        import mudlog_pdf_app as A
        with open(PATH, encoding="utf-8") as f:
            want = json.load(f)
        self.assertEqual(A.default_library(), want)
        given = []
        real = A.M.read
        A.M.read = lambda data, library=None, **kw: (given.append(library), {"error": "stopped here"})[1]
        try:
            for lib in (None, False):
                with self.assertRaises(ValueError):
                    A.read(b"%PDF-1.4", "x.pdf", library=lib)
        finally:
            A.M.read = real
        self.assertEqual(given, [want, None])


if __name__ == "__main__":
    unittest.main()
