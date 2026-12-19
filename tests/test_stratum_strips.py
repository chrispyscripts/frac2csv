"""web/scripts/strips.py: StripView's server side -- a well's mud-log printout
found by name, stitched once (by the Lab's wellsight_print, here a stand-in)
and kept, served only to the local FracView server.

No printout here is real: the PDFs are a few bytes, and the stitch is a
stand-in that records what it was asked.
"""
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


class StripsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.lab = os.path.join(t, "lab")
        os.makedirs(self.lab)
        open(os.path.join(self.lab, "wellsight_print.py"), "w").write(STAND_IN)
        sys.modules.pop("wellsight_print", None)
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
            for route in ("/api/strips/strip.json", "/api/strips/original.pdf"):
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
