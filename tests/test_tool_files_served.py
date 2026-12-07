"""The tool windows' file list and PDF pane (#856) as the desktop app serves
them: survey.html and geology.html load the shared toolfiles.js, and the
pane draws the PDF with the app's own copy of pdf.js, so it works on a
machine with no internet, as the Lab's source-page view does (#694).

The behaviour itself (Clear all, the × on a file, Open PDF only for a PDF)
is tested in tests/test_tool_files.js."""
import os
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import localapp  # noqa: E402


class ServedToTheToolWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), localapp.Handler)
        cls.base = "http://127.0.0.1:%d/" % cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def test_the_helper_is_served_as_a_script(self):
        code, kind, body = self.get("toolfiles.js")
        self.assertEqual(code, 200)
        self.assertTrue(kind.endswith("javascript"), kind)
        self.assertIn(b"F2CFiles", body)

    def test_pdfjs_is_the_apps_own(self):
        # the pane asks for vendor/ first and goes to unpkg only without it
        for f in ("vendor/pdf.min.js", "vendor/pdf.worker.min.js"):
            code, kind, body = self.get(f)
            self.assertEqual(code, 200, f)
            self.assertTrue(kind.endswith("javascript"), (f, kind))
            self.assertGreater(len(body), 100000, f)
        _, _, helper = self.get("toolfiles.js")
        first = helper.index(b'add("vendor/pdf.min.js", "vendor/pdf.worker.min.js")')
        self.assertLess(first, helper.index(b".catch(() => add(cdn + "), "unpkg only when the app's copy fails")

    def test_each_tool_window_loads_it(self):
        for page in ("survey.html", "geology.html"):
            code, _, body = self.get(page)
            self.assertEqual(code, 200, page)
            self.assertIn(b'<script src="toolfiles.js"></script>', body, page)
            self.assertIn(b'id="clearall"', body, page)
            self.assertIn(b'<div id="pdfpane" hidden></div>', body, page)

    def test_the_lab_keeps_its_own(self):
        code, _, body = self.get("")
        self.assertEqual(code, 200)
        self.assertNotIn(b"toolfiles.js", body)
        for el in (b'id="clearall"', b'id="origopen"', b'class="del"'):
            self.assertIn(el, body)


if __name__ == "__main__":
    unittest.main()
