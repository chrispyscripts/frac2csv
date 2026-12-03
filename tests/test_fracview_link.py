"""Approve's sending side (fracview_link.py): a UWI read the way FracView files
it, a record checked and given its id, and the link and the send carried out
against a stand-in for FracView.

Run: python3 -m unittest tests.test_fracview_link
"""
import gzip
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import fracview_link as fv     # noqa: E402

with open(os.path.join(HERE, "fixtures", "uwi_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)["cases"]


def record(**over):
    r = {"format": "fracview-record", "version": 1, "kind": "frac",
         "uwi": {"key": "100061203421W400", "display": "100/06-12-034-21W4/00", "as_read": "x", "how": "read"},
         "well": {"name": "EXAMPLE HZ"}, "depth": {"units": "m", "ref": "MD", "datum": None},
         "source": {"file": "example.pdf"}, "tool": {"app": "Frac2CSV"}, "approval": None, "checks": [],
         "data": {"stages": [{"label": "1", "channels": [{"name": "Tr Press", "values": [1.5, None, 2.25]}]}],
                  "tables": []}}
    r.update(over)
    return r


class Uwi(unittest.TestCase):
    def test_the_shared_cases(self):
        for text, key, display in CASES:
            got = fv.uwi_key(text)
            if key is None:
                self.assertIsNone(got, text)
            else:
                self.assertEqual(got, {"key": key, "display": display}, text)


class Records(unittest.TestCase):
    def test_id_leaves_out_id_and_approval(self):
        a = record()
        b = dict(record(), id="whatever", approval={"by": "someone"})
        self.assertEqual(fv.record_id(a), fv.record_id(b))
        self.assertRegex(fv.record_id(a), r"^[0-9a-f]{64}$")
        self.assertNotEqual(fv.record_id(a), fv.record_id(record(kind="survey")))

    def test_problems_in_plain_words(self):
        self.assertEqual(fv.check_record(record()), [])
        self.assertTrue(fv.check_record(record(format="x")))
        self.assertTrue(fv.check_record(record(uwi={"key": "100/06-12-034-21W4/00"})), "the key, not a written form")
        self.assertTrue(fv.check_record(record(data={"stages": []})))
        self.assertTrue(fv.check_record(record(kind="log", data={"from": "elsewhere"})))
        self.assertTrue(fv.check_record(record(kind="log", data={"from": "printout"})), "an empty log")
        self.assertEqual(fv.check_record(record(kind="log", data={"from": "printout", "tops": [{"name": "x"}]})), [])

    def test_pack_splits_and_round_trips(self):
        big = record(data={"stages": [{"label": str(i), "channels": [{"name": "Tr Press",
                                                                       "values": [round((i * 3001 + j) * 0.0137 % 97, 4) for j in range(3000)]}]}
                                      for i in range(60)], "tables": []})
        keep = fv.PART_BYTES
        fv.PART_BYTES = 5000
        try:
            raw, sha, parts = fv.pack(big)
        finally:
            fv.PART_BYTES = keep
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(p) <= 5000 for p in parts))
        self.assertEqual(b"".join(parts), raw)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
        self.assertEqual(json.loads(gzip.decompress(raw)), big)


class ToolRecords(unittest.TestCase):
    UWI = {"key": "100061203421W400", "display": "100/06-12-034-21W4/00"}

    def test_survey(self):
        res = {"file": "example-survey.pdf", "uwi": "100/06-12-034-21W4/0", "well": "EXAMPLE HZ", "source": "text",
               "tie": "report", "closure_azimuth": 180.61, "report_vs_azimuth": 181.2, "warnings": ["Two tables; the longer kept"],
               "stations": [{"md": 512.0, "inc": 1.2, "azi": 175.3, "tvd": 511.97, "ns": -5.35, "ew": 0.44, "dls": 0.07, "vs": 5.34},
                            {"md": 540.0, "inc": 4.8, "azi": 178.9, "tvd": 539.93, "ns": -6.81, "ew": 0.52, "dls": 3.88, "vs": 6.8}],
               "csv": "ignored"}
        r = fv.survey_record(res, self.UWI, res["uwi"], "read", "2.6.5")
        self.assertEqual(fv.check_record(r), [])
        self.assertEqual((r["kind"], r["source"]["type"], r["tool"]["reader"]), ("survey", "survey-pdf", "survey_tool (text)"))
        self.assertEqual(r["data"]["tie"], {"md": 512.0, "tvd": 511.97, "ns": -5.35, "ew": 0.44})
        self.assertEqual(r["data"]["stations"]["azi"], [175.3, 178.9])
        self.assertEqual((r["data"]["dls_per_m"], r["data"]["vs_azimuth"]), (30, 181.2))
        self.assertEqual(r["checks"][0]["severity"], "warn")
        self.assertEqual(fv.survey_record(dict(res, file="table.csv", tie="surface"), self.UWI, "", "typed")["data"]["tie"],
                         {"md": 0.0, "tvd": 0.0, "ns": 0.0, "ew": 0.0})
        self.assertTrue(fv.check_record(fv.survey_record(dict(res, stations=[]), self.UWI, "", "typed")))

    def test_geology(self):
        res = {"file": "C:\\reports\\example-geology.pdf", "uwi": "", "warnings": [],
               "samples": [{"top": 812.5, "base": 835.0, "text": "SANDSTONE (20%): light gray"}],
               "tops": [{"name": "Example Fm", "md": 812.4, "tvd": 801.2, "ss": -120.5}]}
        r = fv.geology_record(res, {"key": "200B045C093P0700", "display": "200/B-045-C/093-P-07/00"}, "", "typed")
        self.assertEqual(fv.check_record(r), [])
        self.assertEqual((r["source"]["file"], r["well"]["province"]), ("example-geology.pdf", "BC"))
        self.assertEqual(r["data"]["samples"], [{"top_m": 812.5, "base_m": 835.0, "text": "SANDSTONE (20%): light gray", "rocks": []}])
        self.assertEqual(r["data"]["tops"], [{"name": "Example Fm", "md_m": 812.4, "tvd_m": 801.2, "ss_m": -120.5}])
        self.assertTrue(fv.check_record(fv.geology_record(dict(res, samples=[], tops=[]), self.UWI, "", "typed")))
        self.assertEqual(sorted(fv.BUILDERS), ["geology", "survey"])


LAS = """~Version
 VERS.   2.0 :
~Well
 STRT.M  900.0000 :
 STOP.M  900.4000 :
 STEP.M  0.1000 :
 NULL.   -999.25 : NULL VALUE
~Curve
 DEPT.M  : DEPTH
 GR.API  : Gamma Ray
 ROP.min/m : Rate of penetration
 SLIDE.  : 1 = sliding (oriented drilling), 0 = rotating
~Other
 SLIDE: 1 = sliding ...
~ASCII
 900.0000 88.21 -999.25 -999.25
 900.1000 90.04 4.5 1
 900.2000 -999.25 4.75 1
 900.3000 91.5 5.0 0
 900.4000 92.0 5.25 -999.25
"""


class LogRecords(unittest.TestCase):
    UWI = {"key": "191030701209W200", "display": "191/03-07-012-09W2/00"}

    def payload(self, **over):
        p = {"file": "0001--LAT.hlg", "app": "HorizontalLog", "version": "6", "well": "EXAMPLE HZ", "licence": "X0001",
             "uwi": "191/03-07-012-09W2/0", "location": "14-01-012-09W2", "header": {"Operator": "Example Oil Ltd."},
             "axis": "MD", "warnings": ["One curve past its scale"],
             "curves": [{"mnemonic": "GR", "name": "Gamma Ray", "scale": [[900.0, 0, 150]], "steps": False},
                        {"mnemonic": "ROP", "name": "ROP", "scale": None, "steps": True}],
             "slide": {"column": "Slide / Rotate", "first_m": 900.1, "last_m": 900.3, "intervals": [{"top_m": 900.1, "base_m": 900.3}]},
             "rocks": [{"top": 900.0, "base": 900.2, "rock": "sandstone", "name": "Sandstone"}],
             "symbols": [{"depth": 900.1, "term": "pyrite", "name": "Pyrite", "group": "mineral"},
                         {"depth": 900.2, "term": "questionable", "name": "Questionable show", "group": "show"}],
             "symbolIntervals": [{"top": 900.2, "base": 900.3, "term": "show_fair", "name": "Fair show", "group": "show"}],
             "descriptions": {"samples": [{"top": 900.0, "base": 900.4, "text": "SS (70%): lt gy"}],
                              "tops": [{"name": "Example Fm", "md": 900.2, "tvd": 880.1}]}}
        p.update(over)
        return p

    def test_from_the_log_file(self):
        native = b"STRIP.LOG example bytes"
        r = fv.log_record(self.payload(), LAS.encode(), self.UWI, "191/03-07-012-09W2/0", "read", "2.6.5", native)
        self.assertEqual(fv.check_record(r), [])
        d = r["data"]
        self.assertEqual((d["from"], d["log_type"], r["source"]["type"], r["source"]["provider"]), ("native", "horizontal", "wellsight", "WellSight"))
        self.assertEqual([c["mnemonic"] for c in d["curves"]], ["GR", "ROP"], "SLIDE is its own part, not a curve")
        gr = d["curves"][0]
        self.assertEqual((gr["top_m"], gr["step_m"], gr["unit"], gr["values"]), (900.0, 0.1, "API", [88.21, 90.04, None, 91.5, 92.0]))
        self.assertEqual(gr["display"], {"min": 0, "max": 150, "log": False, "stepped": False})
        self.assertTrue(d["curves"][1]["display"]["stepped"])
        self.assertEqual(d["slide"]["values"], [None, 1, 1, 0, None])
        self.assertEqual((d["slide"]["column"], d["slide"]["top_m"], d["slide"]["base_m"], d["slide"]["start_m"]), ("Slide / Rotate", 900.1, 900.3, 900.0))
        self.assertEqual(d["lithology"][0]["rocks"][0]["rock"], "sandstone")
        self.assertEqual([(s["category"], s["group"]) for s in d["symbols"]],
                         [("accessory", "mineral"), ("show", "show"), ("show", "show")], "a point show says so")
        self.assertEqual(d["tops"], [{"name": "Example Fm", "md_m": 900.2, "tvd_m": 880.1, "ss_m": None}])
        self.assertEqual((r["well"]["licence"], r["well"]["surface_location"], r["depth"]["ref"]), ("X0001", "14-01-012-09W2", "MD"))
        self.assertEqual(r["source"]["sha256"], hashlib.sha256(native).hexdigest())
        self.assertEqual(r["checks"][0]["text"], "One curve past its scale")

    def test_read_off_a_printout(self):
        p = self.payload(source="pdf", app="PDF printout", version="geosteer", file="0001--LAT.pdf", axis="")
        r = fv.log_record(p, LAS.encode(), self.UWI, "", "typed")
        self.assertEqual(fv.check_record(r), [])
        self.assertEqual((r["data"]["from"], r["data"]["log_type"], r["source"]["type"], r["tool"]["reader"]),
                         ("printout", None, "printout-pdf", "geosteer"))

    def test_no_curves_still_a_record_when_it_says_something(self):
        r = fv.log_record(self.payload(curves=[], slide=None), None, self.UWI, "", "typed")
        self.assertEqual(r["data"]["curves"], [])
        self.assertEqual(fv.check_record(r), [])
        bare = self.payload(curves=[], slide=None, rocks=[], descriptions={})
        self.assertTrue(fv.check_record(fv.log_record(bare, None, self.UWI, "", "typed")))


class FakeFracView:
    """Answers the calls fracview_link makes, as urlopen would."""

    def __init__(self):
        self.calls, self.parts, self.fail = [], {}, None

    def __call__(self, req):
        from urllib.parse import urlparse, parse_qs
        q = {k: v[0] for k, v in parse_qs(urlparse(req.full_url).query).items()}
        a = q["a"]
        auth = req.headers.get("Authorization", "")
        self.calls.append((a, auth))
        if self.fail:
            code, msg = self.fail
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(json.dumps({"error": msg}).encode()))
        if a == "link":
            body = json.loads(req.data)
            if body["code"] != "ABCD2345":
                raise urllib.error.HTTPError(req.full_url, 400, "x", {}, io.BytesIO(b'{"error":"That code is not right."}'))
            out = {"token": "tok-1", "link": {"id": "l1", "device": body["device"], "created": "2026-12-02"},
                   "account": {"name": "Example Person"}}
        elif a == "part":
            assert auth == "Bearer tok-1"
            self.parts[int(q["n"])] = req.data
            out = {"ok": True, "n": int(q["n"]), "bytes": len(req.data)}
        elif a == "approve":
            body = json.loads(req.data)
            raw = b"".join(self.parts[i] for i in range(body["parts"]))
            assert hashlib.sha256(raw).hexdigest() == body["sha256"]
            self.received = json.loads(gzip.decompress(raw))
            out = {"entry": {"id": self.received["id"], "approved_at": "2026-12-02T20:00:00Z"},
                   "replaced": None, "same": False}
        elif a == "unlink":
            out = {"ok": True}
        else:
            raise AssertionError(a)
        return io.BytesIO(json.dumps(out).encode())


class LinkAndApprove(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.fake = FakeFracView()
        self.link = fv.Link(self.dir, opener=self.fake)

    def test_not_linked_yet(self):
        fv._AVAILABLE.clear()
        s = self.link.status()
        self.assertFalse(s["linked"])
        self.assertTrue(s["available"], "FracView answers a link with a reason: it takes linked apps")
        fv._AVAILABLE.clear()
        self.fake.fail = (404, "Not found.")
        self.assertFalse(self.link.status()["available"], "not yet: Approve stays hidden")
        self.fake.fail = None
        self.assertFalse(self.link.status()["available"], "asked at most every ten minutes")
        fv._AVAILABLE.clear()
        with self.assertRaises(fv.FracViewError):
            self.link.approve(record())

    def test_link_keeps_only_the_token(self):
        with self.assertRaises(fv.FracViewError) as e:
            self.link.link("WRONG-CODE")
        self.assertIn("not right", str(e.exception))
        s = self.link.link("abcd-2345", device="Frac2CSV test")
        self.assertEqual((s["linked"], s["account"], s["device"]), (True, "Example Person", "Frac2CSV test"))
        path = os.path.join(self.dir, "link.json")
        with open(path) as f:
            self.assertEqual(json.load(f)["token"], "tok-1")
        if os.name == "posix":
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with self.assertRaises(fv.FracViewError):
            self.link.link("abcd-2345", base="ftp://elsewhere")

    def test_approve_sends_parts_then_approves(self):
        self.link.link("ABCD2345")
        keep = fv.PART_BYTES
        fv.PART_BYTES = 300
        try:
            out = self.link.approve(record(), note="checked against the printed summary")
        finally:
            fv.PART_BYTES = keep
        kinds = [a for a, _ in self.fake.calls]
        self.assertEqual(kinds[0], "link")
        self.assertGreater(kinds.count("part"), 1)
        self.assertEqual(kinds[-1], "approve")
        self.assertEqual(self.fake.received["id"], fv.record_id(record()))
        self.assertIsNone(self.fake.received["approval"])
        self.assertEqual(out["uwi"]["key"], "100061203421W400")

    def test_a_bad_record_is_not_sent(self):
        self.link.link("ABCD2345")
        with self.assertRaises(fv.FracViewError):
            self.link.approve(record(uwi={"key": "nope"}))
        self.assertNotIn("part", [a for a, _ in self.fake.calls])

    def test_a_refused_link_says_so(self):
        self.link.link("ABCD2345")
        self.fake.fail = (401, None)
        with self.assertRaises(fv.FracViewError) as e:
            self.link.approve(record())
        self.assertIn("Link it again", str(e.exception))

    def test_unlink_forgets_even_when_fracview_is_unreachable(self):
        self.link.link("ABCD2345")
        self.fake.fail = (503, "down")
        self.assertFalse(self.link.unlink()["linked"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, "link.json")))


if __name__ == "__main__":
    unittest.main()
