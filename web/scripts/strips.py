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

file is a printout's name as a well's log names it (logs.src[].file); only
names found under the --strips folders are served. top and bottom are the
log's depth range (logs.src[].from, .to). Stitched strips are kept in a cache
folder (default ~/dev/fracview-strip-cache), the oldest dropped past CACHE_MB.
"""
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
    def __init__(self, roots, lab, cache=None, cache_mb=CACHE_MB):
        self.roots = [os.path.abspath(os.path.expanduser(r)) for r in roots]
        self.lab = os.path.abspath(os.path.expanduser(lab)) if lab else None
        self.cache = os.path.abspath(os.path.expanduser(cache or "~/dev/fracview-strip-cache"))
        self.cache_mb = cache_mb
        self._index = None
        self._wp = None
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
