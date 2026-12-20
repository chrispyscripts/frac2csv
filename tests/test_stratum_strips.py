"""web/scripts/strips.py: StripView's server side -- a well's mud-log printout
found by name, stitched once (by the Lab's wellsight_print, here a stand-in)
and kept, served only to the local FracView server.

No printout here is real: the PDFs are a few bytes, and the stitch is a
stand-in that records what it was asked.
"""
import gzip
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts"))
import strips  # noqa: E402

STAND_IN = textwrap.dedent('''
    CALLS = []
    class NoDepthScale(Exception):
        pass
    def stitch(pdf, top, bottom):
        CALLS.append((pdf, top, bottom))
        if open(pdf, "rb").read() == b"no labels":
            raise NoDepthScale("no page of the printout carries this log's depth labels")
        return b"%PDF-strip " + str(top).encode() + b"-" + str(bottom).encode(), \\
            {"pt_per_m": 11.81, "width_pt": 595.0, "height_pt": (bottom - top) * 11.81, "lines_pt": [1, 2]}
''')

# the Lab's printout reader, curves only: two curves, made up
READER = textwrap.dedent('''
    CALLS = []
    def read(pdf, parts=None):
        CALLS.append((pdf, tuple(parts or ())))
        return {"curves": [
            {"name": "ROP", "kind": "rop", "units": "min/m", "unit": "min/m", "top": 100.0, "step": 0.1,
             "values": [None, 1.23456, 2.0, 3.0], "scale": [[100.0, 10.0, 0.0]], "colour": "#000000",
             "track_pt": [31.0, 187.0], "past_scale": 0, "recorded_step": 0.5, "shifted_m": 0.25,
             "log_scale_from": [], "lines": 2, "dashed": "not passed on"},
            {"name": "Gas", "kind": "total_gas", "units": "units", "unit": "units", "top": 100.0, "step": 0.1,
             "values": [5.0, 6.0, None, 8.0], "scale": [[100.0, 0.0, 200.0]], "colour": "#ff0000",
             "track_pt": [31.0, 187.0], "past_scale": 1, "recorded_step": 0.5, "shifted_m": 0.25,
             "log_scale_from": [], "lines": 2}]}
''')


class StripsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lab = os.path.join(t, "lab")
        os.makedirs(self.lab)
        open(os.path.join(self.lab, "wellsight_print.py"), "w").write(STAND_IN)
        open(os.path.join(self.lab, "mudlog_pdf.py"), "w").write(READER)
        sys.modules.pop("wellsight_print", None)
        sys.modules.pop("mudlog_pdf", None)
        self.drive = os.path.join(t, "drive", "LAT")
        os.makedirs(self.drive)
        for name, body in (("00001-100000000000W500-WL_0000001__WLS.pdf", b"a printout"),
                           ("00002-100000000000W500-WL_0000002__WLS.pdf", b"no labels")):
            open(os.path.join(self.drive, name), "wb").write(body)
        # the link folders lab_batch reads from: links to the drive's files
        self.links = os.path.join(t, "links")
        os.makedirs(self.links)
        os.symlink(os.path.join(self.drive, "00001-100000000000W500-WL_0000001__WLS.pdf"),
                   os.path.join(self.links, "00001-100000000000W500-WL_0000001__WLS.pdf"))
        os.symlink(os.path.join(self.drive, "gone.pdf"), os.path.join(self.links, "gone.pdf"))
        self.cache = os.path.join(t, "cache")
        self.S = strips.Strips([self.links, os.path.join(t, "drive")], self.lab, self.cache)

    def tearDown(self):
        if self.lab in sys.path:
            sys.path.remove(self.lab)
        sys.modules.pop("wellsight_print", None)
        sys.modules.pop("mudlog_pdf", None)
        self.tmp.cleanup()

    def get(self, route, **q):
        code, ctype, body = self.S.handle(route, {k: [str(v)] for k, v in q.items()})
        return code, ctype, body

    def test_status_counts_the_printouts(self):
        code, _, body = self.get("/api/strips/status")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"ok": True, "printouts": 3})

    def test_only_a_bare_name_found_under_the_folders_is_served(self):
        self.assertTrue(self.S.original("00001-100000000000W500-WL_0000001__WLS.pdf").endswith(".pdf"))
        for bad in ("../secret.pdf", "/etc/passwd", "LAT/00001.pdf", "notthere.pdf", "", None, "a.txt"):
            self.assertIsNone(self.S.original(bad), bad)
        self.assertIsNone(self.S.original("gone.pdf"))          # a link to a file the drive no longer has
        code, _, _ = self.get("/api/strips/original.pdf", file="../secret.pdf")
        self.assertEqual(code, 404)

    def test_a_strip_is_stitched_once_and_kept(self):
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        code, ctype, body = self.get("/api/strips/strip.json", file=name, top=3000, bottom=3100)
        self.assertEqual((code, ctype), (200, "application/json"))
        info = json.loads(body)
        self.assertEqual((info["file"], info["top"], info["bottom"]), (name, 3000.0, 3100.0))
        self.assertNotIn("lines_pt", info)
        code, ctype, path = self.get("/api/strips/strip.pdf", file=name, top=3000, bottom=3100)
        self.assertEqual((code, ctype), (200, "application/pdf"))
        self.assertTrue(open(path, "rb").read().startswith(b"%PDF-strip 3000.0-3100.0"))
        import wellsight_print
        self.assertEqual(len(wellsight_print.CALLS), 1)        # the second ask came from the cache
        self.assertEqual(sorted(os.listdir(self.cache)),
                         ["00001-100000000000W500-WL_0000001__WLS.3000-3100.json",
                          "00001-100000000000W500-WL_0000001__WLS.3000-3100.pdf"])

    def test_another_depth_range_is_another_strip(self):
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        self.get("/api/strips/strip.json", file=name, top=3000, bottom=3100)
        self.get("/api/strips/strip.json", file=name, top=600, bottom=3100)
        self.assertEqual(len([f for f in os.listdir(self.cache) if f.endswith(".pdf")]), 2)

    def test_a_printout_that_cannot_be_placed_says_why(self):
        code, _, body = self.get("/api/strips/strip.json", file="00002-100000000000W500-WL_0000002__WLS.pdf", top=1, bottom=2)
        self.assertEqual(code, 422)
        self.assertIn("depth labels", json.loads(body)["error"])

    def test_bad_asks(self):
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        self.assertEqual(self.get("/api/strips/strip.json", file=name, top=3100, bottom=3000)[0], 400)
        self.assertEqual(self.get("/api/strips/strip.json", file=name, top="x", bottom=3000)[0], 400)
        self.assertEqual(self.get("/api/strips/strip.json", file="nope.pdf", top=1, bottom=2)[0], 404)
        self.assertEqual(self.get("/api/strips/elsewhere")[0], 404)

    def test_a_drive_the_server_may_not_read_says_so(self):
        # macOS keeps an app off an external drive until it is allowed: the
        # file is there, but reading it fails
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        os.chmod(os.path.join(self.drive, name), 0)
        try:
            if os.access(os.path.join(self.drive, name), os.R_OK):
                self.skipTest("this user can read a file with no permissions (root)")
            for route in ("/api/strips/strip.json", "/api/strips/original.pdf", "/api/strips/curves.json"):
                code, _, body = self.get(route, file=name, top=3000, bottom=3100)
                self.assertEqual(code, 403, route)
                self.assertIn("Terminal", json.loads(body)["error"])
        finally:
            os.chmod(os.path.join(self.drive, name), 0o644)

    def test_no_lab_no_strip(self):
        S = strips.Strips([self.links], None, self.cache)
        code, _, body = S.handle("/api/strips/strip.json", {"file": ["00001-100000000000W500-WL_0000001__WLS.pdf"],
                                                           "top": ["1"], "bottom": ["2"]})
        self.assertEqual(code, 422)
        self.assertIn("--lab", json.loads(body)["error"])

    def test_the_curves_on_a_printout_are_read_once_and_placed(self):
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        code, ctype, body = self.get("/api/strips/curves.json", file=name)
        self.assertEqual((code, ctype), (200, "application/json"))
        got = json.loads(body)
        self.assertEqual(got["values"], "lab")              # no readings folder: the Lab's own values
        rop = got["curves"][0]
        self.assertEqual((rop["name"], rop["track_pt"], rop["scale"], rop["colour"]), ("ROP", [31.0, 187.0], [[100.0, 10.0, 0.0]], "#000000"))
        self.assertEqual(rop["values"], [None, 1.235, 2.0, 3.0])
        self.assertNotIn("dashed", rop)
        self.get("/api/strips/curves.json", file=name)
        import mudlog_pdf
        self.assertEqual(mudlog_pdf.CALLS[0][1], ("curves",))
        self.assertEqual(len(mudlog_pdf.CALLS), 1)          # the second ask came from the cache
        self.assertEqual(self.get("/api/strips/curves.json", file="nope.pdf")[0], 404)

    def test_the_curves_carry_fracviews_own_readings(self):
        name = "00001-100000000000W500-WL_0000001__WLS.pdf"
        reads = os.path.join(self.tmp.name, "readings")
        os.makedirs(reads)
        with gzip.open(os.path.join(reads, name[:-4] + ".json.gz"), "wt") as f:
            json.dump({"curves": [{"name": "Gas", "kind": "total_gas", "unit": "units", "top": 100.0, "step": 0.1, "values": [5.5, 6.5, 7.5, 8.5]},
                                  {"name": "Gamma", "kind": "gamma", "unit": "API", "top": 100.0, "step": 0.1, "values": [80.0, 81.0, 82.0, 83.0]}]}, f)
        S = strips.Strips([self.links], self.lab, os.path.join(self.tmp.name, "cache2"), readings=[reads])
        got = json.loads(S.handle("/api/strips/curves.json", {"file": [name]})[2])
        self.assertEqual(got["values"], "fracview")
        by = {c["name"]: c for c in got["curves"]}
        self.assertEqual(by["Gas"]["values"], [5.5, 6.5, 7.5, 8.5])       # FracView's, placed where the Lab finds the line
        self.assertEqual(by["Gas"]["track_pt"], [31.0, 187.0])
        self.assertTrue(by["Gas"]["mine"])
        self.assertEqual(by["ROP"]["values"], [None, 1.235, 2.0, 3.0])     # not in FracView's reading: the Lab's
        self.assertNotIn("mine", by["ROP"])
        self.assertIsNone(by["Gamma"]["track_pt"])                         # FracView's, but the Lab no longer places it

    def test_the_cache_keeps_the_strips_looked_at_last(self):
        os.makedirs(self.cache)
        for i, age in enumerate((300, 200, 100)):
            p = os.path.join(self.cache, "s%d.pdf" % i)
            open(p, "wb").write(b"x" * 600 * 1024)
            open(p[:-4] + ".json", "w").write("{}")
            os.utime(p, (time.time() - age, time.time() - age))
        self.S.cache_mb = 1.0                                   # room for one
        self.assertEqual(self.S.trim(), 2)
        self.assertEqual(sorted(os.listdir(self.cache)), ["s2.json", "s2.pdf"])


if __name__ == "__main__":
    unittest.main()
