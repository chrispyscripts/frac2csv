"""Approve: send a reading to FracView, filed under its well's UWI.

The record format is FracView's (https://fracview-file-map.vercel.app/record-format):
one kind of well data for one well, as JSON. The Lab builds a record from what
it read; this module checks it, gives it its id, and hands it to FracView with
the token this app was linked with.

    uwi_key(text)            -> {"key", "display"} or None
    record_id(record)        -> the record's id (sha256 of it without id/approval)
    check_record(record)     -> a list of problems, empty when it can be sent
    pack(record)             -> (gzip bytes, sha256 hex, [parts])
    Link(folder)             the saved link: status(), link(code, base), unlink(),
                             approve(record, note)

Linking: FracView's Settings shows a one-time code; the app trades it for a
token (POST /api/records?a=link) and keeps only that token, in this user's own
app folder. No FracView password ever reaches the app, and the link can be
taken away from FracView's Settings.

Sending: the record is gzip-compressed JSON, sent in parts of at most
4,000,000 bytes (Vercel takes bodies up to 4.5 MB), then approved in one call
that names the parts and their sha256. Standard library only.
"""
import gzip
import hashlib
import json
import os
import re
import secrets
import ssl
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://frac2csv-web.vercel.app"
_AVAILABLE = {}         # base -> (FracView takes linked apps, when asked)
PART_BYTES = 4_000_000
KINDS = ("frac", "log", "survey", "geology")
TIMEOUT = 60

# ---------------------------------------------------------------- UWI ------

# 100/06-12-034-21W4/00, 1F0/06-12-034-21W4/2, 100/4-18-66-5W6/0
_DLS_LONG = re.compile(r"^([1][0-9A-Z]{2})/(\d{1,2})-(\d{1,2})-(\d{1,3})-(\d{1,2})W(\d)(?:/(\d{1,2}))?$")
# 06-12-034-21W4 (no prefix: the usual 100 and event 00 are assumed)
_DLS_BARE = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{1,3})-(\d{1,2})W(\d)$")
_DLS_KEY = re.compile(r"^(1[0-9A-Z]{2})(\d{2})(\d{2})(\d{3})(\d{2})W(\d)(\d{2})$")
# 200/B-045-C/093-P-07/00 and the short forms reports print: b-45-C/93-P-7
_NTS_LONG = re.compile(r"^(?:(2[0-9A-Z]{2})/)?([A-D])-?(\d{1,3})-([A-L])/0?(\d{2,3})-([A-P])-(\d{1,2})(?:/(\d{1,2}))?$")
_NTS_KEY = re.compile(r"^(2[0-9A-Z]{2})([A-D])(\d{3})([A-L])(\d{3})([A-P])(\d{2})(\d{2})$")


def _dls(prefix, lsd, sec, twp, rge, mer, ev):
    lsd, sec, twp, rge, ev = int(lsd), int(sec), int(twp), int(rge), int(ev or 0)
    if not (1 <= lsd <= 16 and 1 <= sec <= 36 and 1 <= twp <= 126 and 1 <= rge <= 34 and 1 <= int(mer) <= 7):
        return None
    key = "%s%02d%02d%03d%02dW%s%02d" % (prefix, lsd, sec, twp, rge, mer, ev)
    return {"key": key, "display": "%s/%02d-%02d-%03d-%02dW%s/%02d" % (prefix, lsd, sec, twp, rge, mer, ev)}


def _nts(prefix, q, unit, blk, sheet, letter, num, ev):
    unit, sheet, num, ev = int(unit), int(sheet), int(num), int(ev or 0)
    if not (1 <= unit <= 100 and 1 <= num <= 16):
        return None
    key = "%s%s%03d%s%03d%s%02d%02d" % (prefix, q, unit, blk, sheet, letter, num, ev)
    return {"key": key, "display": "%s/%s-%03d-%s/%03d-%s-%02d/%02d" % (prefix, q, unit, blk, sheet, letter, num, ev)}


def uwi_key(text):
    """A UWI as people and reports write it -> its 16-character key and the
    usual written form, or None when it is not one. The UWI names the bottom
    hole; the last two characters are the event sequence (00 the first hole)."""
    s = re.sub(r"\s+", "", str(text or "")).upper()
    if not s:
        return None
    m = _DLS_KEY.match(s)
    if m:
        return _dls(*m.groups())
    m = _NTS_KEY.match(s)
    if m:
        return _nts(*m.groups())
    m = _DLS_LONG.match(s)
    if m:
        return _dls(*m.groups())
    m = _DLS_BARE.match(s)
    if m:
        return _dls("100", *m.groups(), None)
    m = _NTS_LONG.match(s)
    if m:
        prefix, *rest = m.groups()
        return _nts(prefix or "200", *rest)
    return None


# ------------------------------------------------------------- records ------

def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_id(record):
    body = {k: v for k, v in record.items() if k not in ("id", "approval")}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def check_record(r):
    """What stops a record from being sent, in plain words (empty = fine)."""
    if not isinstance(r, dict):
        return ["That is not a record."]
    out = []
    if r.get("format") != "fracview-record":
        out.append("The record does not say it is a FracView record.")
    if r.get("version") != 1:
        out.append("The record is not version 1.")
    if r.get("kind") not in KINDS:
        out.append("The record's kind is not one FracView knows.")
    u = r.get("uwi") if isinstance(r.get("uwi"), dict) else {}
    k = uwi_key(u.get("key"))
    if not k or k["key"] != u.get("key"):
        out.append("The record has no UWI FracView can file it under.")
    if not isinstance(r.get("data"), dict):
        out.append("The record holds no data.")
    elif r.get("kind") == "frac" and not r["data"].get("stages"):
        out.append("The record has no stages.")
    elif r.get("kind") == "survey" and not ((r["data"].get("stations") or {}).get("md")):
        out.append("The record has no survey stations.")
    elif r.get("kind") == "geology" and not (r["data"].get("samples") or r["data"].get("tops")):
        out.append("The record has no sample descriptions or formation tops.")
    if r.get("kind") == "log" and isinstance(r.get("data"), dict):
        if r["data"].get("from") not in ("native", "printout"):
            out.append("A log record must say whether it came from the log file or its printout.")
        elif not any(r["data"].get(k) for k in ("curves", "lithology", "descriptions", "tops", "slide")):
            out.append("The record has no curves, rocks, descriptions or tops.")
    return out


def pack(record):
    """(gzip bytes, their sha256, the parts to send)"""
    raw = gzip.compress(canonical(record).encode("utf-8"), compresslevel=6, mtime=0)
    parts = [raw[i:i + PART_BYTES] for i in range(0, len(raw), PART_BYTES)] or [b""]
    return raw, hashlib.sha256(raw).hexdigest(), parts


def file_facts(path):
    """sha256 and size of the source file, when it can be read"""
    try:
        h = hashlib.sha256()
        n = 0
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
                n += len(chunk)
        return {"sha256": h.hexdigest(), "bytes": n}
    except OSError:
        return {}


# ------------------------------------------------- records from the tools ------
#
# The frac record is built in the Lab's page (fracRecord in index.html), from
# the same rows the seconds export writes. The Survey and Geology windows hand
# over the tools' own results, and the record is built here.

def _envelope(kind, uwi, as_read, how, well_name, file, src_type, reader, version, checks, data):
    return {"format": "fracview-record", "version": 1, "kind": kind,
            "uwi": {"key": uwi["key"], "display": uwi["display"], "as_read": str(as_read or ""), "how": how},
            "well": {"name": str(well_name or ""), "province": "BC" if uwi["key"][0] == "2" else None,
                     "wa": None, "licence": None, "surface_location": None, "lat": None, "lon": None},
            "depth": {"units": "m", "ref": "MD", "datum": None},
            "source": {"file": re.split(r"[\\/]", str(file or ""))[-1], "sha256": None, "bytes": None,
                       "type": src_type, "pages": None, "provider": None},
            "tool": {"app": "Frac2CSV", "version": version or "", "reader": reader},
            "approval": None, "checks": checks, "data": data}


def _warns(res):
    return [{"severity": "warn", "kind": "reading", "text": str(w)[:500]} for w in (res.get("warnings") or [])][:200]


def _num(v, nd=None):
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if nd is not None else v


def survey_record(res, uwi, as_read, how, version=""):
    """survey_tool.read()'s result -> a survey record"""
    st = res.get("stations") or []
    col = lambda k, nd: [_num(s.get(k), nd) for s in st]
    tie = {"md": 0.0, "tvd": 0.0, "ns": 0.0, "ew": 0.0}
    if res.get("tie") == "report" and st:
        tie = {k: _num(st[0].get(k), 2) for k in ("md", "tvd", "ns", "ew")}
    data = {"north": None, "method": "minimum curvature", "dls_per_m": 30, "tie": tie,
            "vs_azimuth": _num(res.get("report_vs_azimuth"), 2), "closure_azimuth": _num(res.get("closure_azimuth"), 2),
            "stations": {"md": col("md", 2), "inc": col("inc", 2), "azi": col("azi", 2), "tvd": col("tvd", 2),
                         "ns": col("ns", 2), "ew": col("ew", 2), "dls": col("dls", 2), "vs": col("vs", 2)}}
    name = str(res.get("file") or "")
    src = "survey-pdf" if name.lower().endswith(".pdf") else "survey-table"
    reader = "survey_tool" + (" (%s)" % res["source"] if res.get("source") else "")
    return _envelope("survey", uwi, as_read, how, res.get("well"), name, src, reader, version, _warns(res), data)


def geology_record(res, uwi, as_read, how, version=""):
    """geology_tool.read()'s result -> a geology record"""
    samples = [{"top_m": _num(s.get("top"), 2), "base_m": _num(s.get("base"), 2), "text": str(s.get("text") or ""),
                "rocks": []} for s in (res.get("samples") or [])]
    tops = [{"name": str(x.get("name") or ""), "md_m": _num(x.get("md"), 2), "tvd_m": _num(x.get("tvd"), 2),
             "ss_m": _num(x.get("ss"), 2)} for x in (res.get("tops") or [])]
    return _envelope("geology", uwi, as_read, how, res.get("well"), res.get("file"), "geology-pdf", "geology_tool",
                     version, _warns(res), {"samples": samples, "tops": tops})


def read_las(text):
    """a LAS 2.0 text (as the app writes it) -> {start, step, null, curves:
    [{mnemonic, unit, description}], rows: [[float or None, ...]]}"""
    out = {"start": None, "step": None, "null": -999.25, "curves": [], "rows": []}
    sec = ""
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("~"):
            sec = s[1:2].upper()
            continue
        if sec in ("W", "C"):
            m = re.match(r"^([^.\s]+)\s*\.(\S*)\s*(.*?):\s*(.*)$", s)
            if not m:
                continue
            mn, unit, value, desc = m.group(1).upper(), m.group(2), m.group(3).strip(), m.group(4).strip()
            if sec == "C":
                out["curves"].append({"mnemonic": m.group(1), "unit": unit, "description": desc})
            elif mn in ("STRT", "STEP", "NULL"):
                try:
                    out[{"STRT": "start", "STEP": "step", "NULL": "null"}[mn]] = float(value.split()[0])
                except (ValueError, IndexError):
                    pass
        elif sec == "A":
            row = []
            for v in s.split():
                try:
                    f = float(v)
                except ValueError:
                    f = None
                row.append(None if f is None or abs(f - out["null"]) < 1e-9 else f)
            out["rows"].append(row)
    return out


_HORIZONTAL = (".hl6", ".hlg", ".hl8")


def log_record(payload, las_bytes, uwi, as_read, how, version="", source_bytes=None):
    """a log the Lab opened (wellsight_app's payload, or mudlog_pdf_app's for a
    printout read on its own) and the LAS its Save LAS writes -> a log record.
    The curves are the LAS's, so the record holds what Save LAS writes; the
    rocks, symbols, descriptions and tops come from the same reading."""
    printout = payload.get("source") == "pdf"
    las = read_las(las_bytes.decode("utf-8", "replace")) if las_bytes else None
    curves, slide = [], None
    shown = {str(c.get("mnemonic") or "").upper(): c for c in payload.get("curves") or []}
    if las and las["rows"] and las["step"]:
        step = abs(las["step"])
        for i, c in enumerate(las["curves"]):
            if i == 0:
                continue                                    # depth
            vals = [r[i] if i < len(r) else None for r in las["rows"]]
            if c["mnemonic"].upper() == "SLIDE":
                sl = payload.get("slide") or {}
                slide = {"column": sl.get("column"), "top_m": _num(sl.get("first_m"), 3),
                         "base_m": _num(sl.get("last_m"), 3), "step_m": step,
                         "start_m": _num(las["start"], 4),
                         "values": [None if v is None else int(round(v)) for v in vals],
                         "intervals": [{"top_m": _num(iv.get("top_m"), 3), "base_m": _num(iv.get("base_m"), 3)}
                                       for iv in sl.get("intervals") or []]}
                continue
            p = shown.get(c["mnemonic"].upper()) or {}
            sc = (p.get("scale") or [None])[0]
            curves.append({"mnemonic": c["mnemonic"], "name": p.get("name") or c["description"] or c["mnemonic"],
                           "unit": c["unit"], "top_m": _num(las["start"], 4), "step_m": step, "decimals": 4,
                           "values": [None if v is None else round(v, 4) for v in vals],
                           "display": {"min": sc[1] if sc else None, "max": sc[2] if sc else None,
                                       "log": False, "stepped": bool(p.get("steps"))}})
    lithology = [{"top_m": _num(r.get("top"), 3), "base_m": _num(r.get("base"), 3),
                  "rocks": [{"rock": r.get("rock"), "name": r.get("name"), "pct": None}]}
                 for r in payload.get("rocks") or []]
    # a point symbol is an accessory (mineral, fossil, stringer, texture), a
    # show, or another mark; its group goes along, since some terms (such as
    # "questionable") mean one thing as a show and another as porosity
    point_cat = lambda g: "show" if g == "show" else "accessory" if g in ("mineral", "fossil", "stringer", "texture") else "other"
    symbols = [{"top_m": _num(s.get("depth"), 3), "base_m": _num(s.get("depth"), 3), "symbol": s.get("name"),
                "term": s.get("term"), "category": point_cat(s.get("group")), "group": s.get("group")}
               for s in payload.get("symbols") or []]
    symbols += [{"top_m": _num(s.get("top"), 3), "base_m": _num(s.get("base"), 3), "symbol": s.get("name"),
                 "term": s.get("term"), "category": "show" if s.get("group") == "show" else "other",
                 "group": s.get("group")} for s in payload.get("symbolIntervals") or []]
    d = payload.get("descriptions") or {}
    descriptions = [{"top_m": _num(s.get("top"), 3), "base_m": _num(s.get("base"), 3), "text": str(s.get("text") or "")}
                    for s in d.get("samples") or []]
    tops = [{"name": str(x.get("name") or ""), "md_m": _num(x.get("md") if x.get("md") is not None else x.get("depth"), 2),
             "tvd_m": _num(x.get("tvd"), 2), "ss_m": _num(x.get("ss"), 2)} for x in d.get("tops") or []]
    name = str(payload.get("file") or "")
    horizontal = name.lower().endswith(_HORIZONTAL)
    data = {"from": "printout" if printout else "native",
            "log_type": "horizontal" if horizontal else (None if printout else "strip"),
            "header": {str(k): str(v) for k, v in (payload.get("header") or {}).items()},
            "curves": curves, "slide": slide, "lithology": lithology, "symbols": symbols,
            "descriptions": descriptions, "tops": tops}
    rec = _envelope("log", uwi, as_read, how, payload.get("well"), name,
                    "printout-pdf" if printout else "wellsight",
                    (str(payload.get("version") or "mudlog_pdf") if printout else
                     "wellsight (%s %s)" % (payload.get("app") or "", payload.get("version") or "")).strip(),
                    version, _warns(payload), data)
    rec["well"]["licence"] = str(payload.get("licence") or "") or None
    rec["well"]["surface_location"] = str(payload.get("location") or "") or None
    rec["depth"]["ref"] = "TVD" if str(payload.get("axis") or "").upper() == "TVD" else "MD"
    rec["source"]["provider"] = "WellSight" if not printout else None
    if source_bytes:
        rec["source"]["sha256"] = hashlib.sha256(source_bytes).hexdigest()
        rec["source"]["bytes"] = len(source_bytes)
    return rec


BUILDERS = {"survey": survey_record, "geology": geology_record}


# ---------------------------------------------------------------- HTTP ------

class FracViewError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _context():
    try:
        import certifi                      # present in most Python installs
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()  # Windows: the system's certificates


def _call(base, action, method="GET", body=None, token=None, query=None, raw=None, opener=None):
    q = {"a": action}
    q.update(query or {})
    url = base.rstrip("/") + "/api/records?" + urllib.parse.urlencode(q)
    headers = {"Accept": "application/json", "User-Agent": "Frac2CSV"}
    data = None
    if raw is not None:
        data, headers["Content-Type"] = raw, "application/octet-stream"
    elif body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode("utf-8"), "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        if opener:
            res = opener(req)
        else:
            res = urllib.request.urlopen(req, timeout=TIMEOUT, context=_context())
        with res:
            text = res.read().decode("utf-8", "replace")
        return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace")).get("error")
        except Exception:
            msg = None
        if e.code == 401:
            msg = msg or "FracView did not accept this app's link. Link it again in Settings."
        raise FracViewError(msg or "FracView answered %d." % e.code, e.code)
    except (urllib.error.URLError, socket.timeout, ConnectionError) as e:
        why = getattr(e, "reason", e)
        raise FracViewError("FracView could not be reached (%s). Check the internet connection." % why)


# ---------------------------------------------------------------- link ------

def computer_name():
    """the name FracView's Settings lists this app under"""
    name = os.environ.get("COMPUTERNAME") or socket.gethostname().split(".")[0]
    return "this computer" if not name or name.isdigit() else name


class Link:
    """The saved link to FracView: {base, token, account, link}, in link.json
    in the app's own folder. `opener` stands in for urlopen in tests."""

    def __init__(self, folder, opener=None):
        self.path = os.path.join(folder, "link.json") if folder else None
        self.opener = opener

    def _load(self):
        if not self.path:
            return None
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if d.get("token") else None
        except (OSError, ValueError):
            return None

    def _save(self, d):
        if not self.path:
            raise FracViewError("This computer has no folder for the app's own files.")
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)

    def available(self, base=None):
        """whether FracView takes linked apps yet (its /api/records answers a
        link with a reason, not "not found"); asked at most every ten minutes"""
        base = (base or DEFAULT_BASE).rstrip("/")
        now = time.time()
        hit = _AVAILABLE.get(base)
        if hit and now - hit[1] < 600:
            return hit[0]
        try:
            _call(base, "link", "POST", {"code": "", "device": "check"}, opener=self.opener)
            ok = True
        except FracViewError as e:
            ok = e.status in (400, 409, 410)
        _AVAILABLE[base] = (ok, now)
        return ok

    def status(self):
        d = self._load()
        if not d:
            return {"linked": False, "base": DEFAULT_BASE, "available": self.available()}
        return {"linked": True, "base": d["base"], "account": (d.get("account") or {}).get("name", ""),
                "device": (d.get("link") or {}).get("device", ""), "since": (d.get("link") or {}).get("created", "")}

    def link(self, code, base=None, device=None):
        code = re.sub(r"[^0-9A-Za-z]", "", str(code or "")).upper()
        if len(code) < 6:
            raise FracViewError("Type the code FracView shows in Settings, Linked apps.", 400)
        base = (base or DEFAULT_BASE).strip().rstrip("/")
        if not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?$|^http://(localhost|127\.0\.0\.1)(:\d+)?$", base):
            raise FracViewError("That is not a FracView address.", 400)
        device = (device or "Frac2CSV on %s" % computer_name())[:80]
        out = _call(base, "link", "POST", {"code": code, "device": device}, opener=self.opener)
        if not out.get("token"):
            raise FracViewError("FracView did not hand back a link.")
        self._save({"base": base, "token": out["token"], "account": out.get("account") or {}, "link": out.get("link") or {}})
        return self.status()

    def unlink(self):
        d = self._load()
        if d:
            try:
                _call(d["base"], "unlink", "POST", {}, token=d["token"], opener=self.opener)
            except FracViewError:
                pass                       # forgotten here either way; FracView's Settings can remove it too
        if self.path:
            try:
                os.remove(self.path)
            except OSError:
                pass
        return self.status()

    def approve(self, record, note=""):
        d = self._load()
        if not d:
            raise FracViewError("Link this app to FracView first (Settings, FracView).", 409)
        record = dict(record)
        record["approval"] = None
        problems = check_record(record)
        if problems:
            raise FracViewError(" ".join(problems), 400)
        record["id"] = record_id(record)
        raw, sha, parts = pack(record)
        upload = secrets.token_hex(16)
        for n, part in enumerate(parts):
            _call(d["base"], "part", "POST", token=d["token"], query={"upload": upload, "n": n}, raw=part,
                  opener=self.opener)
        out = _call(d["base"], "approve", "POST", {"upload": upload, "parts": len(parts), "sha256": sha,
                                                   "note": str(note or "")[:500]},
                    token=d["token"], opener=self.opener)
        out.setdefault("id", record["id"])
        out["bytes"] = len(raw)
        out["uwi"] = record["uwi"]
        return out
