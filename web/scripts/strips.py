"""StripView's server side: a well's mud-log printout, stitched into one long
strip with depth running down, for the local FracView server (serve.py).

The printouts are the WellSight LogViewer prints the AER's strip logs came as
(the drive's AER-Strip folders). They are not public data: they are read where
they lie and never copied into the repository or onto the live site, so
StripView answers only on a local server that is given --strips.

The stitching is the Lab's own (wellsight_print.stitch: each page placed at its
depth by a fit through its depth labels, header and legend pages left out, the
drawing kept vector), so a strip here is the one the Lab's stacked view shows.
Its folder is given with --lab; it needs PyMuPDF.

    serve.py 8810 --mount /data/sk=... --strips ~/dev/ab-strip-links --lab ~/dev/ab-strip-lab

  GET /api/strips/status                       {ok, printouts}: is StripView here?
  GET /api/strips/strip.json?file=&top=&bottom=  the stitch's info (stitched on first ask)
  GET /api/strips/strip.pdf?file=&top=&bottom=   the stitched strip, one vector page
  GET /api/strips/original.pdf?file=             the printout as it was printed
  GET /api/strips/curves.json?file=              the curves read off it, placed on the strip

The curves are for checking a reading against its printout: each curve's
readings (FracView's own, from the --readings folders, where the printout was
read for the map; else as the Lab reads it now) with what the Lab reads of
where it is drawn: the track across the strip (track_pt, strip pt), the scale's
two ends as they lie on the strip ([depth from, end at track_pt[0], end at
track_pt[1]] for each stretch the log prints a scale for), the stretches drawn
logarithmic, the printout's own colour and the step its line was drawn on,
and (given the log's depth range, so the strip is at hand) whether the line
is drawn in steps -- each reading held level over its interval, as ROP often
is -- or from corner to corner (steps, from the strip's own strokes).

file is a printout's name as a well's log names it (logs.src[].file); only
names found under the --strips folders are served. top and bottom are the
log's depth range (logs.src[].from, .to). Stitched strips are kept in a cache
folder (default ~/dev/fracview-strip-cache), the oldest dropped past CACHE_MB.
"""
import gzip
import json
import os
import re
import sys
import threading

CACHE_MB = 4000
NAME = re.compile(r"^[^/\\]+\.pdf$", re.I)
NO_READ = ("This computer's FracView server cannot read the printouts drive. macOS lets an app read "
           "an external drive only once it is allowed to: start the server from Terminal "
           "(~/dev/fracview-local.sh), or allow the app that started it under System Settings > "
           "Privacy & Security > Files and Folders > Removable Volumes.")


def readable(path):
    """can this process read the file (an external drive needs the app's permission on macOS)"""
    try:
        with open(path, "rb") as f:
            return bool(f.read(5))
    except OSError:
        return False


class Strips:
    def __init__(self, roots, lab, cache=None, cache_mb=CACHE_MB, readings=()):
        self.roots = [os.path.abspath(os.path.expanduser(r)) for r in roots]
        self.readings = [os.path.abspath(os.path.expanduser(r)) for r in readings or ()]
        self.lab = os.path.abspath(os.path.expanduser(lab)) if lab else None
        self.cache = os.path.abspath(os.path.expanduser(cache or "~/dev/fracview-strip-cache"))
        self.cache_mb = cache_mb
        self._index = None
        self._wp = None
        self._mud = None
        self._lock = threading.Lock()
        self._keys = {}
        self._slots = threading.Semaphore(2)      # two stitches at a time: each holds a printout in memory

    # ---------- the printouts ----------
    def index(self):
        """{name: path} of every printout PDF under the roots (links followed);
        the first root that has a name wins"""
        if self._index is None:
            idx = {}
            for root in self.roots:
                for dirpath, _dirs, files in os.walk(root, followlinks=False):
                    for f in files:
                        if f.lower().endswith(".pdf") and f not in idx:
                            idx[f] = os.path.join(dirpath, f)
            self._index = idx
        return self._index

    def original(self, name):
        """the printout's path, or None: only a bare name found under the roots"""
        if not name or not NAME.match(name):
            return None
        p = self.index().get(name)
        return p if p and os.path.exists(p) else None

    # ---------- stitching ----------
    def _lab(self):
        if self._wp is None:
            if not self.lab or not os.path.exists(os.path.join(self.lab, "wellsight_print.py")):
                raise RuntimeError("no Lab with wellsight_print.py given (--lab)")
            if self.lab not in sys.path:
                sys.path.insert(0, self.lab)
            import wellsight_print
            self._wp = wellsight_print
        return self._wp

    def _reader(self):
        if self._mud is None:
            self._lab()
            import mudlog_pdf
            self._mud = mudlog_pdf
        return self._mud

    @staticmethod
    def key(name, top, bottom):
        return "%s.%g-%g" % (os.path.splitext(name)[0], float(top), float(bottom))

    def strip(self, name, top, bottom):
        """(path of the stitched PDF, info), stitching it the first time"""
        src = self.original(name)
        if not src:
            raise FileNotFoundError("no printout named %s here" % name)
        top, bottom = float(top), float(bottom)
        if not bottom > top:
            raise ValueError("the log's depth range runs the wrong way")
        k = self.key(name, top, bottom)
        pdf, meta = os.path.join(self.cache, k + ".pdf"), os.path.join(self.cache, k + ".json")
        with self._lock:
            lock = self._keys.setdefault(k, threading.Lock())
        with lock:
            if os.path.exists(pdf) and os.path.exists(meta):
                os.utime(pdf)
                return pdf, json.load(open(meta))
            if not readable(src):
                raise PermissionError(NO_READ)
            wp = self._lab()
            with self._slots:
                data, info = wp.stitch(src, top, bottom)
            info = {k2: v for k2, v in info.items() if k2 not in ("lines_pt",)}
            info.update(file=name, top=top, bottom=bottom, bytes=len(data))
            os.makedirs(self.cache, exist_ok=True)
            for path, blob in ((pdf, data), (meta, json.dumps(info).encode())):
                tmp = path + ".part"
                with open(tmp, "wb") as f:
                    f.write(blob)
                os.replace(tmp, path)
            self.trim()
            return pdf, info

    # ---------- the curves on a printout ----------
    def reading(self, name):
        """FracView's reading of the printout (read_printouts.py's file), or None"""
        stem = os.path.splitext(name)[0]
        for root in self.readings:
            for f, op in ((stem + ".json.gz", gzip.open), (stem + ".json", open)):
                p = os.path.join(root, f)
                if os.path.exists(p):
                    try:
                        with op(p, "rt") as fh:
                            return json.load(fh)
                    except (OSError, ValueError):
                        return None
        return None

    def curves(self, name, top=None, bottom=None):
        """{file, curves: [...], values} for a printout, read the first time
        (with top and bottom, the log's range, each curve says if it is drawn in steps)"""
        src = self.original(name)
        if not src:
            raise FileNotFoundError("no printout named %s here" % name)
        k = os.path.splitext(name)[0]
        path = os.path.join(self.cache, k + ".curves.json")
        with self._lock:
            lock = self._keys.setdefault(k + ".curves", threading.Lock())
        with lock:
            if os.path.exists(path):
                return json.load(open(path))
            if not readable(src):
                raise PermissionError(NO_READ)
            mud = self._reader()
            with self._slots:
                got = mud.read(src, parts=("curves",))
            if got.get("error"):
                raise ValueError("the Lab could not read this printout's curves: %s" % got["error"])
            out = {"file": name, "curves": once([placed(c) for c in got.get("curves") or []]), "values": "lab"}
            if top is not None and bottom is not None:
                try:
                    pdf, info = self.strip(name, top, bottom)
                    stepped(pdf, out["curves"], info.get("pt_per_m") or 0)
                except Exception:  # noqa: BLE001 -- the steps are extra: the curves still draw, corner to corner
                    pass
            mine = self.reading(name)
            if mine and mine.get("curves"):
                out["values"] = "fracview"
                out["curves"] = with_values(out["curves"], mine["curves"])
            os.makedirs(self.cache, exist_ok=True)
            tmp = path + ".part"
            with open(tmp, "w") as f:
                json.dump(out, f, separators=(",", ":"))
            os.replace(tmp, path)
            return out

    def trim(self):
        """the cache back under cache_mb: the strips looked at longest ago go first"""
        try:
            files = [os.path.join(self.cache, f) for f in os.listdir(self.cache) if f.endswith(".pdf")]
        except FileNotFoundError:
            return 0
        files.sort(key=lambda p: os.stat(p).st_mtime)
        total, gone = sum(os.path.getsize(p) for p in files), 0
        while files and total > self.cache_mb * 1024 * 1024:
            p = files.pop(0)
            total -= os.path.getsize(p)
            for q in (p, p[:-4] + ".json"):
                try:
                    os.remove(q)
                except FileNotFoundError:
                    pass
            gone += 1
        return gone

    # ---------- the routes ----------
    def handle(self, path, query):
        """(status, content type, body bytes or a file path) for a /api/strips/ route"""
        q = {k: v[0] if isinstance(v, list) else v for k, v in query.items()}
        try:
            if path == "/api/strips/status":
                return 200, "application/json", json.dumps({"ok": True, "printouts": len(self.index())}).encode()
            if path == "/api/strips/original.pdf":
                p = self.original(q.get("file"))
                if p and not readable(p):
                    raise PermissionError(NO_READ)
                return (200, "application/pdf", p) if p else (404, "text/plain", b"no such printout here")
            if path == "/api/strips/curves.json":
                rng = (q.get("top"), q.get("bottom")) if q.get("top") is not None and q.get("bottom") is not None else (None, None)
                return 200, "application/json", json.dumps(self.curves(q.get("file"), *rng), separators=(",", ":")).encode()
            if path in ("/api/strips/strip.json", "/api/strips/strip.pdf"):
                pdf, info = self.strip(q.get("file"), q.get("top"), q.get("bottom"))
                if path.endswith(".pdf"):
                    return 200, "application/pdf", pdf
                return 200, "application/json", json.dumps(info).encode()
        except FileNotFoundError as e:
            return 404, "application/json", json.dumps({"error": str(e)}).encode()
        except PermissionError as e:
            return 403, "application/json", json.dumps({"error": str(e), "kind": "no-drive-access"}).encode()
        except (TypeError, ValueError) as e:
            return 400, "application/json", json.dumps({"error": str(e)}).encode()
        except Exception as e:  # noqa: BLE001 -- a printout the stitch cannot place says why
            return 422, "application/json", json.dumps({"error": str(e), "kind": type(e).__name__}).encode()
        return 404, "text/plain", b"not a StripView route"


PLACE = ("name", "kind", "unit", "units", "top", "step", "scale", "colour", "track_pt", "past_scale",
         "log_scale_from", "recorded_step", "shifted_m", "lines")


def _short(values):
    return [None if v is None else round(v, 3) for v in values or []]


def placed(c):
    """a curve of the Lab's reading, as StripView draws it"""
    out = {k: c.get(k) for k in PLACE}
    out["values"] = _short(c.get("values"))
    return out


def once(curves):
    """the curves, a second read of the same line (same name, track, scale and readings) left out"""
    seen, out = set(), []
    for c in curves:
        k = json.dumps([c.get("name"), c.get("kind"), c.get("track_pt"), c.get("scale"), c.get("top"), c.get("step"), c.get("values")])
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


def with_values(placed_curves, mine):
    """the Lab's placed curves with FracView's own readings in them (matched by
    kind, then name); a curve FracView has that the Lab no longer places comes
    unplaced (no track), so it is listed but not drawn"""
    left = list(mine)
    out = []
    for c in placed_curves:
        m = next((x for x in left if x.get("kind") and x.get("kind") == c.get("kind")), None) \
            or next((x for x in left if (x.get("name") or "").lower() == (c.get("name") or "").lower()), None)
        if m is not None:
            left.remove(m)
            c = dict(c, top=m.get("top", c.get("top")), step=m.get("step", c.get("step")), values=_short(m.get("values")), mine=True)
        out.append(c)
    for m in left:
        out.append({"name": m.get("name"), "kind": m.get("kind"), "unit": m.get("unit"), "top": m.get("top"),
                    "step": m.get("step"), "values": _short(m.get("values")), "track_pt": None, "scale": None, "mine": True})
    return out


def _hex_rgb(h):
    h = (h or "").lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else None


def stepped(pdf, curves, pt_per_m):
    """mark each curve drawn in steps on the stitched strip (`steps` True or
    False): the strip's straight strokes in the curve's colour inside its
    track, over 0.08 m long down the log, are most of them level across (a
    reading held over its interval) -- as the Lab's reader tells a step line
    from a line drawn from corner to corner. The track's own edges, and lines
    running far down it, are not the curve."""
    import fitz
    if not pt_per_m:
        return curves
    page = fitz.open(pdf)[0]
    strokes = []
    for d in page.get_drawings():
        col = d.get("color")
        if not col:
            continue
        rgb = tuple(round(x * 255) for x in col[:3])
        for it in d["items"]:
            if it[0] == "l":
                a, b = it[1], it[2]
                strokes.append((rgb, a.x, a.y, b.x, b.y))
    for c in curves:
        want, tr = _hex_rgb(c.get("colour")), c.get("track_pt")
        if not want or not tr:
            continue
        lo, hi = min(tr), max(tr)
        long_ = [s for s in strokes
                 if max(abs(s[0][i] - want[i]) for i in range(3)) <= 12
                 and lo - 1 <= min(s[1], s[3]) and max(s[1], s[3]) <= hi + 1
                 and 0.08 * pt_per_m <= abs(s[4] - s[2]) <= 20 * pt_per_m
                 and not (abs(s[1] - s[3]) < 0.05 and min(abs(s[1] - lo), abs(s[1] - hi)) < 1)]
        if len(long_) >= 20:
            c["steps"] = sum(abs(s[1] - s[3]) < 0.05 for s in long_) > 0.5 * len(long_)
    return curves
