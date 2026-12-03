#!/usr/bin/env python3
"""Frac2CSV local app — the web Lab UI running against the local engine.

Serves the SAME lab/public/index.html the web version uses (identical
layout), backed by a 127.0.0.1-only server with direct disk access:

  - raster/scanned templates work (local tesseract), unlike the web
  - TXT drive lists resolve server-side — no folder picker, any browser
  - exports write straight into each PDF's own folder (or, when that folder
    is read-only, the destination folder set in Settings)
  - no upload chunking; original-chart pages served from disk

This is the desktop entrypoint frozen into the Windows EXE.
"""
import base64
import gzip
import hashlib
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "_MEIPASS", None):          # PyInstaller onefile
    PUBLIC = os.path.join(sys._MEIPASS, "lab", "public")
else:
    PUBLIC = os.path.join(HERE, "lab", "public")
sys.path.insert(0, HERE)

import fitz                     # noqa: E402
import numpy as np              # noqa: E402

import aliases                  # noqa: E402
import gaps                     # noqa: E402
from version import VERSION     # noqa: E402
import pipeline                 # noqa: E402
import pipeline_export as pe    # noqa: E402
import wellsight_server as wss  # noqa: E402  WellSight logs -> LAS + printout
import survey_tool                # noqa: E402  Directional Survey tool
import geology_tool               # noqa: E402  Geology tool
import fracview_link as fvl        # noqa: E402  Approve: readings to FracView

PALETTE = ["#1d5bd8", "#b02e2e", "#1e7a34", "#7a3b9b", "#b0731f", "#0f7d7d",
           "#5a5f6e", "#8a2f5e"]
KNOWN = {"Tr Press": "#b02e2e", "Slurry Rate": "#1d5bd8",
         "WH Prop Conc": "#1e7a34", "BH Prop Conc": "#7a3b9b"}

# paths the client may read back (Original chart) — filled by manifest and
# process-path requests so /api/file can't be pointed anywhere else
ALLOWED_FILES = set()


def pick_folder(prompt="Choose the export destination folder"):
    """Open the OS's native folder chooser and return the picked path (or
    None if cancelled). macOS uses osascript; Windows a PowerShell dialog;
    otherwise tkinter."""
    import subprocess
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["osascript", "-e",
                 'POSIX path of (choose folder with prompt "%s")' % prompt],
                capture_output=True, text=True, timeout=120,
                encoding="utf-8", errors="replace")
            return out.stdout.strip() or None
        if os.name == "nt":
            # Two things this needs that the obvious version does not do.
            # Windows Forms must run on an STA thread, so -Sta is required or
            # ShowDialog can throw and nothing appears. And a dialog with no
            # owner opens BEHIND the browser window, which looks exactly like
            # the button doing nothing — so it is given a 1px off-screen
            # topmost owner to pull it to the front.
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms;"
                "Add-Type -AssemblyName System.Drawing;"
                "$o=New-Object System.Windows.Forms.Form;"
                "$o.StartPosition='Manual';"
                "$o.Location=New-Object System.Drawing.Point(-3000,-3000);"
                "$o.Size=New-Object System.Drawing.Size(1,1);"
                "$o.ShowInTaskbar=$false;$o.TopMost=$true;$o.Show();"
                "$f=New-Object System.Windows.Forms.FolderBrowserDialog;"
                "$f.Description='%s';" % prompt +
                "$f.ShowNewFolderButton=$true;"
                "$r=$f.ShowDialog($o);"
                "$o.Close();"
                "if($r -eq [System.Windows.Forms.DialogResult]::OK)"
                "{[Console]::Out.Write($f.SelectedPath)}"
            )
            # a folder path with an accented character would otherwise blow
            # up decoding on the locale codepage
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Sta", "-WindowStyle", "Hidden",
                 "-Command", ps],
                capture_output=True, text=True, timeout=300,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            picked = out.stdout.strip()
            if picked:
                return picked
            # Cancel and failure both come back empty, so only shout about the
            # second one — a silent failure here is indistinguishable from a
            # dead button, which is the bug this is fixing.
            if out.returncode:
                sys.stderr.write(
                    "pick_folder: powershell exited %s: %s\n"
                    % (out.returncode, (out.stderr or "").strip()[:400]))
            return None
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        path = filedialog.askdirectory()
        root.destroy()
        return path or None
    except Exception:
        return None


_WRITABLE = {}


def dir_writable(folder):
    """Can we actually create a file in `folder`? Probed for real (and cached
    per folder) rather than trusting os.access — Carmine's charts live on an
    NTFS external drive macOS mounts read-only, and the write only fails at
    open() time with Errno 30."""
    if not folder:
        return False
    if folder in _WRITABLE:
        return _WRITABLE[folder]
    ok = False
    # thread id in the name: two requests may probe the same folder at once
    # and must not delete each other's probe
    probe = os.path.join(folder, f".frac2csv-writetest-{os.getpid()}-"
                                 f"{threading.get_ident()}")
    try:
        os.makedirs(folder, exist_ok=True)
        with open(probe, "w"):
            pass
        ok = True
    except OSError:
        ok = False
    if ok:
        try:
            os.remove(probe)
        except OSError:
            pass
    _WRITABLE[folder] = ok
    return ok


# ---- results cache -------------------------------------------------------
# One analysis per file, kept until the file or the code changes. Before this
# a report's results lived only in the browser tab that ran it: close the tab
# (or lose the drive mid-batch) and the only way back to an export was to
# analyse the whole list again — for the Gundy cluster, an hour of OCR to get
# at CSVs that had already been on screen. Now a list dropped a second time
# comes straight back from here, and the Export button works from that.
CACHE_MAX_BYTES = 2 * 1024 ** 3        # the newest ~2 GB of results stay
_CODE_STAMP = None


def data_dir(sub):
    """A writable per-user folder for the app's own files (not the log)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "Frac2CSV", sub)
    elif sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), "Library",
                         "Application Support", "Frac2CSV", sub)
    else:
        d = os.path.join(os.path.expanduser("~"), ".frac2csv", sub)
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return None


# modules that read nothing: server plumbing, the version string, the GUI
# shell, and the builders for the website. A change to one of these leaves
# every stored result as good as it was.
# Stratum's builders live in this package but take no part in an extraction,
# so a change to one must not retire results the readers produced. The list is
# by name, so a builder added later is a reader until someone remembers to put
# it here — pad_inputs_from_bcer.py was, and every Stratum commit was quietly
# re-reading 441 wells because of it.
# How many whole-document reads may run at once. Half the cores, at least one
# and never more than three.
#
# ThreadingHTTPServer spawns a thread per request, so four Lab windows each
# dropping a file ran four whole-document reads at once — and fitz, numpy and
# tesseract all release the GIL, so N reads really is N cores (Carmine: 70%
# CPU on four tabs). The work is the same either way; queued, it leaves him a
# usable machine while it happens.
_READ_GATE = threading.BoundedSemaphore(
    max(1, min(3, (os.cpu_count() or 4) // 2)))

_NOT_A_READER = {"localapp.py", "version.py", "frac2csv_gui.py", "well_json.py",
                 "pad_json.py", "stages_from_csv.py", "stages_from_bcer.py",
                 "logs_from_las.py", "pad_inputs_from_bcer.py",
                 # WellSight logs have their own path and no cached analyses
                 "wellsight_app.py", "wellsight_print.py", "wellsight_logviewer.py",
                 "wellsight_server.py", "wellsight_library.py", "wellsight_symbols.py",
                 "wellsight_descriptions.py", "wellsight_layout.py", "log_vocab.py",
                 "wellsight_scales.py", "mudlog_key.py", "mudlog_pdf_app.py",
                 # mudlogs read from their PDF alone: not a frac reader either
                 "mudlog_pdf.py", "pdf_legend.py"}


def code_stamp():
    """The newest reader module in the package: a reader fix retires every
    result the old reader produced, and nothing else does."""
    global _CODE_STAMP
    if _CODE_STAMP is None:
        # A frozen build has no .py files to look at. PyInstaller compiles the
        # modules into the PYZ archive and loads them through its own importer;
        # only data files are written to _MEIPASS, and the spec adds tesseract,
        # alias_table.txt and lab/public — no source. So this loop found
        # nothing, `newest` stayed 0, and the stamp was the string "0" on every
        # build ever shipped. The cache key therefore never changed between
        # versions: a result read by v1.9 was still being served by v1.11, and
        # the v1.10.0 note promising "a new build of the reader is read afresh"
        # was only ever true running from source. It is why the handover trim
        # that shipped in v1.10.0 did not reach Carmine until reuse was removed
        # in v1.11.2, and then arrived across five providers at once.
        #
        # Frozen, the release version IS the code: one build, one stamp.
        if getattr(sys, "frozen", False) or getattr(sys, "_MEIPASS", None):
            _CODE_STAMP = "v" + VERSION
            return _CODE_STAMP
        here = os.path.dirname(os.path.abspath(__file__))
        newest = 0
        for f in os.listdir(here):
            if f.endswith(".py") and f not in _NOT_A_READER:
                try:
                    newest = max(newest, int(os.path.getmtime(os.path.join(here, f))))
                except OSError:
                    pass
        # Running from source with no readers visible would stamp everything
        # the same way the frozen build did; fall back rather than repeat it.
        _CODE_STAMP = str(newest) if newest else "v" + VERSION
    return _CODE_STAMP


def cache_key(path):
    st = os.stat(path)
    raw = f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}|{code_stamp()}"
    # the user's fix file beside the report changes the result as much as
    # the report does (pipeline._apply_fix_file)
    fix = pipeline.fix_file_for_path(path)
    if fix:
        fs = os.stat(fix)
        raw += f"|fix:{fs.st_size}|{int(fs.st_mtime)}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def cache_get(path):
    """The stored payload for this exact file and code, or None."""
    d = data_dir("results")
    if not d:
        return None
    try:
        p = os.path.join(d, cache_key(path) + ".json.gz")
        if not os.path.exists(p):
            return None
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def cache_put(path, payload):
    d = data_dir("results")
    if not d:
        return
    try:
        p = os.path.join(d, cache_key(path) + ".json.gz")
        with gzip.open(p + ".tmp", "wt", encoding="utf-8") as f:
            json.dump(dict(payload, cached_at=datetime.now().isoformat(timespec="seconds"),
                           file=os.path.basename(path)), f, separators=(",", ":"))
        os.replace(p + ".tmp", p)
        _cache_prune(d)
    except (OSError, ValueError, TypeError):
        pass


def _cache_prune(d):
    files = []
    for f in os.listdir(d):
        if f.endswith(".json.gz"):
            fp = os.path.join(d, f)
            try:
                files.append((os.path.getmtime(fp), os.path.getsize(fp), fp))
            except OSError:
                pass
    total = sum(sz for _, sz, _ in files)
    for _, sz, fp in sorted(files):
        if total <= CACHE_MAX_BYTES:
            break
        try:
            os.remove(fp)
            total -= sz
        except OSError:
            pass


def export_folder(preferred, dest_folder=""):
    """Where exports actually land. -> (folder, skipped), where skipped is a
    folder we wanted but had to give up on ("" when none).

    A destination configured in Settings WINS. It used to be only a fallback
    for when `preferred` was read-only, which meant that setting a destination
    did nothing at all whenever the PDF's own folder happened to be writable —
    the export reported success and the chosen folder stayed empty (#113,
    "it reports that the folder was set and that it has exported all the files
    ... but the set destination folder is empty where its putting them I do not
    know"). A setting that is silently ignored most of the time is
    indistinguishable from a broken export, and it cost the client a batch he
    then had to go hunting for.

    With no destination set the old behaviour stands: write beside the PDF,
    and fall back to ~/Downloads then home when that folder is read-only — a
    TXT list routinely names files on a read-only volume, which is what the
    fallback was built for.
    """
    if dest_folder and dir_writable(dest_folder):
        return dest_folder, ""
    if dir_writable(preferred):
        # asked for somewhere we cannot write; say so rather than pretending
        return preferred, dest_folder
    home = os.path.expanduser("~")
    for cand in (os.path.join(home, "Downloads"), home):
        if cand and dir_writable(cand):
            return cand, dest_folder or preferred
    raise OSError(f"no writable export folder — tried {preferred}, "
                  f"{dest_folder or '(no destination set)'}, {home}")


def _true_runs(flags):
    """[start, end) runs of True in a per-sample flag array.

    Tested against None, not for truthiness. The readers hand this a numpy
    bool array, and `flags or ()` raises "truth value of an array with more
    than one element is ambiguous" on every channel that has more than one
    sample — which is all of them. It took a real page to find, because the
    commit that introduced it was written where fitz and pytest could not
    run and was only parsed.
    """
    out, start = [], None
    if flags is None:
        return out
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append([start, i])
            start = None
    if start is not None:
        out.append([start, len(flags)])
    return out


def _channels_payload(data, units=None, labels=None, scales=None,
                      frames=None, deduced=None):
    out, seen = [], set()
    for i, (key, vals) in enumerate(data.items()):
        canonical = aliases.canon(key)
        col = canonical if canonical and canonical not in seen else key
        seen.add(col)
        unit = (units or {}).get(key) or \
            (aliases.canon_unit(canonical) if canonical else "") or ""
        # The axis gaps.py needs to tell a resting pen from a lost trace:
        # the frame reading when the template has one, the printed ticks
        # otherwise. Without either every gap stays UNKNOWN, which is the
        # honest answer rather than a guess.
        _sc, _fr = (scales or {}).get(key), (frames or {}).get(key)
        _axis = None
        for _cand in (_fr, _sc):
            if isinstance(_cand, (list, tuple)) and len(_cand) == 2:
                try:
                    _axis = (float(_cand[0]), float(_cand[1]))
                except (TypeError, ValueError):
                    _axis = None
                break
        if _axis is None and _sc and not isinstance(_sc, (list, tuple)):
            try:
                _axis = (0.0, float(_sc))
            except (TypeError, ValueError):
                _axis = None
        _runs = gaps.find_gaps(vals, _axis)
        _kinds = {}
        for _g in _runs:
            _kinds[_g["kind"]] = _kinds.get(_g["kind"], 0) + 1
        # A pen resting on the axis floor is a reading of zero, not a hole.
        #
        # Where a rate sits shut in, the trace coincides with the frame's
        # bottom rule and the tracer finds no ink, so the channel came out
        # blank — and blank is what reached the CSV while the chart drew a
        # line along the floor. 00218 stage 1: Slurry Rate 46% empty, the
        # longest run 33.7 min, and it decays to 0.089 m3/min going in and
        # resumes at 0.107 coming out on a 0..12.5 axis. It did not go
        # anywhere; it was off. Read into another program those blanks look
        # exactly like the data loss we have spent this week chasing.
        #
        # ONLY at-floor, and only with an axis to measure the floor against.
        # gaps.py already separates a resting pen (both ends within 2% of the
        # floor) from a trace that was lost mid-flight, and MISSING is still
        # left alone — filling that would be inventing a treatment.
        #
        # Filled samples are marked, so they carry the same pulsing-black
        # stretch and the same Isolate Interpolation / delete as anything
        # else the reader supplied rather than read.
        _filled = []
        if _axis:
            vals, _filled = gaps.interpolate(vals, _runs, kinds=(gaps.AT_FLOOR,))
        _ded = (deduced or {}).get(key)
        if _filled:
            _mask = (np.zeros(len(vals), bool) if _ded is None
                     else np.asarray(_ded, bool).copy())
            if len(_mask) < len(vals):
                _mask = np.resize(_mask, len(vals))
            _mask[_filled] = True
            _ded = _mask
        out.append({
            "key": col,
            "label": (labels or {}).get(key, key),
            "unit": unit,
            "color": KNOWN.get(col, PALETTE[i % len(PALETTE)]),
            # the chart axis this channel was drawn against, when the
            # template knows it — the ghost overlay plots against it so it
            # lands on the printed ink instead of being auto-normalised
            # the chart's OWN printed axis for this curve. A pair means the
            # axis is not zero-based (some are inverted or offset), so both
            # ends travel; a bare number is a 0..max axis.
            "axisMin": (lambda v: float(v[0]) if isinstance(v, (list, tuple))
                        else 0.0)((scales or {}).get(key) or 0.0),
            "axisMax": (lambda v: float(v[1]) if isinstance(v, (list, tuple))
                        else (float(v) if v else None))((scales or {}).get(key)),
            # The same axis read at the plot-frame edges: value at the TOP of
            # the frame, then at the BOTTOM. Ghost stretches the source page
            # between exactly those edges, so positioning a curve against this
            # pair puts it on the ink no matter how the per-curve tick fit came
            # out — and it carries an inverted axis the right way up.
            "frameTop": (lambda v: float(v[0]) if isinstance(v, (list, tuple))
                         else None)((frames or {}).get(key)),
            "frameBot": (lambda v: float(v[1]) if isinstance(v, (list, tuple))
                         else None)((frames or {}).get(key)),
            "values": [None if (v is None or not np.isfinite(v))
                       else round(float(v), 4) for v in vals],
            # How much of the stage this channel actually carries, and in how
            # many pieces. A hole in a curve has two completely different
            # causes and they look identical in the Lab: the chart lifted its
            # pen while the pumps were off, or the trace was lost. Three
            # client reports in one evening — 00183 "Missing Data for Slurry",
            # 00180 "missing pieces at beginning, middle and end", 00664's
            # bottom-hole concentration sitting 65% empty because the green
            # curve is painted over it — were all read as parser failures, and
            # only one of them was. Saying so per channel is what tells them
            # apart, and it costs one pass over values we already have.
            **_coverage(vals),
            # _coverage counts the holes; it cannot say what they MEAN, and
            # that is the question every one of those client reports was
            # really asking. gaps.py has classified them since it was written
            # — lead, trail, resting at zero, pinned at full scale, or a
            # genuine loss mid-flight — but nothing on the Lab's own read path
            # ever called it, so the answer existed and never reached the
            # screen. It does now, per channel, in the page's own words.
            "gapKinds": _kinds,
            "gapNote": gaps.note((labels or {}).get(key, key), _runs),
            # Stretches this channel did not draw and the reader deduced from
            # under a curve painted over it. Runs, not a per-sample array:
            # a long stage is hundreds of thousands of samples and this is a
            # handful of spans.
            "deducedRuns": _true_runs(_ded),
        })
    return out


def table_csv_name(base, title, i, used):
    """Name a table's CSV after the table, not its position.

    Tables used to export as -stages-table.csv, -stages-table-2.csv and so on,
    numbered by the order they happened to come out. The number is not stable
    between wells: on Halliburton 00536 -stages-table-13.csv is Cluster Data,
    and on 00789 — which prints no Cluster Data — the same filename is Stage
    Description. Anyone batching a folder of wells and reading "table-13" from
    each was silently combining different tables, and nothing in the file said
    so. Naming from the title makes a well that lacks a table simply lack the
    file.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:48]
    slug = slug.strip("-") or f"table-{i + 1}"
    name = f"{base}-{slug}.csv"
    n = 2
    while name in used:                    # two tables printed under one title
        name = f"{base}-{slug}-{n}.csv"
        n += 1
    used.add(name)
    return name


def _coverage(vals):
    """-> {filled, gaps, gapSamples} for one channel's resampled values."""
    a = np.asarray([np.nan if v is None else v for v in vals], dtype=float)
    n = int(a.size)
    if not n:
        return {"filled": 0.0, "gaps": 0, "gapSamples": 0}
    bad = ~np.isfinite(a)
    miss = int(bad.sum())
    runs = 0
    idx = np.flatnonzero(bad)
    if len(idx):
        runs = 1 + int((np.diff(idx) > 1).sum())
    return {"filled": round(1.0 - miss / float(n), 4),
            "gaps": runs, "gapSamples": miss}


def _handover_payload(h):
    """The handed-over tail as {to, n, channels}, or None."""
    # `samples` is a numpy array: `or ()` raises "truth value of an array with
    # more than one element is ambiguous", which is the same trap _true_runs
    # shipped in v1.10.0 and which cost a release to find. Length, not truth.
    if not h:
        return None
    sm = h.get("samples")
    if sm is None or len(sm) == 0:
        return None
    return {"to": str(h.get("to") or "?"),
            "n": int(len(h["samples"])),
            "channels": _channels_payload(h["data"])}


def serialize(results, notes):
    stages, tables, summary = [], [], []
    for r in results:
        if r["type"] == "series":
            stages.append({
                "kind": "vector", "meta": r["meta"],
                "n": int(len(r["samples"])), "sample_sec": 1.0,
                "channels": _channels_payload(r["data"], r.get("units"),
                                              r.get("labels"), r.get("scales"),
                                              r.get("frames"),
                                              r.get("deduced")),
                "source": r["source"], "page": r.get("page"), "geom": r.get("geom"),
                # The minutes this chart handed to the next one. Not part of
                # the stage — the export cuts them, they belong to the chart
                # that re-plots them — but the chart draws them greyed so it
                # ends where the printed page does. Without this the Lab looked
                # like it had dropped the tail of every handed-over stage
                # (#665, #668, #672, #676, #677).
                "handover": _handover_payload(r.get("handover")),
            })
        elif r["type"] == "summary":
            summary.extend(r.get("groups", []))
        else:
            tables.append({
                "title": r["title"], "well": r.get("well", ""),
                "uwi": r.get("uwi", ""), "formation": r.get("formation", ""),
                "columns": r["columns"], "rows": r["rows"],
                "source": r.get("source", ""), "page": r.get("page"),
                # schedule / log / summary / other — what the table IS, so the
                # Lab can group a 14-table filing into something readable
                "kind": r.get("kind", "other"),
            })
    return stages, tables, notes, summary


def _mudlog_pdf(data, filename):
    """a PDF the frac readers found nothing in, read as a mudlog's printout
    (mudlog_pdf_app.py) when it is one and something on it reads: the
    /api/wellsight response, else None"""
    return _read_printout(data, filename)[0]


def _read_printout(data, filename):
    """a PDF read as a mudlog's printout (mudlog_pdf_app.py) -> (the
    /api/wellsight response, None), or (None, why it is not one) when it is
    not a printout or nothing on it reads"""
    import mudlog_pdf_app as mpa
    try:
        ok, why = mpa.looks_like_mudlog(data)
        if not ok:
            return None, "it does not look like a log printout (%s)" % why
        out = wss.decode_pdf(data, os.path.basename(filename))
    except Exception as e:  # noqa: BLE001 -- not a printout it can read
        return None, "it could not be read as a log printout (%s)" % e
    # a log: a curve the vocabulary knows (gamma, ROP, gas ...), or rocks or
    # symbols named by a legend; a form's "Ground Elevation  0 ... 10" is not
    p = out.get("payload") or {}
    if not (any(c.get("kind") for c in p.get("curves") or []) or p.get("rocks") or p.get("symbols")):
        return None, "no curve, rock or symbol on it that the Lab knows"
    return out, None


def process_bytes(data, filename, job="", fix_text=None):
    doc = fitz.open(stream=data, filetype="pdf")
    results, notes = pipeline.extract_document(doc, filename=filename,
        on_page=lambda d, t: _job_set(job, d, t), fix_text=fix_text or None)
    doc.close()
    return serialize(results, notes)


# Page progress for in-flight extractions, keyed by a job id the client sends.
# A whole report is one server call, so without this the UI can only show
# "extracting" and then jump to done — no use on a 200-page filing.
JOBS = {}
JOBS_LOCK = threading.Lock()


def _job_set(job, done, total):
    if not job:
        return
    with JOBS_LOCK:
        JOBS[job] = (done, total)
        if len(JOBS) > 64:              # keep the dict from growing forever
            for k in list(JOBS)[:-32]:
                JOBS.pop(k, None)


def process_path(path, fmt="both", tabs=True, seq=False, dest_folder="",
                 job="", write=True):
    """Extract one file from disk. With write=False nothing is saved — the
    caller gets the data and decides when and where it lands, which is how a
    dropped file has always behaved. A dropped TXT list used to be the one
    place the app wrote files nobody had asked for yet."""
    doc = fitz.open(path)
    results, notes = pipeline.extract_document(
        doc, filename=os.path.basename(path),
        on_page=lambda d, t: _job_set(job, d, t))
    doc.close()
    _job_set(job, 1, 1)
    stages, tables, notes, summary = serialize(results, notes)

    series = [r for r in results if r["type"] == "series"]
    written = []
    if not write:
        return stages, tables, notes, written, summary, ""
    src_dir = os.path.dirname(path)
    folder, skipped = export_folder(src_dir, dest_folder)
    base = os.path.splitext(os.path.basename(path))[0]
    # per-second curve data is the "seconds" export; the stage tables written
    # below already carry their own suffix, so name this one too rather than
    # leaving the bare well name to mean "whatever this happens to be"
    sec_base = base + "-seconds"
    if series:
        model = pe.build_well(series, fallback_uwi=pe.filename_uwi(
            os.path.basename(path)), seq=seq)
        if fmt != "xlsx":
            with open(os.path.join(folder, sec_base + ".csv"), "w",
                      newline="") as f:
                f.write(pe.well_csv(model))
            written.append(sec_base + ".csv")
        if fmt != "csv":
            with open(os.path.join(folder, sec_base + ".xlsx"), "wb") as f:
                f.write(pe.well_xlsx(model, tabs))
            written.append(sec_base + ".xlsx")
    used_names = set()
    for i, t in enumerate(r for r in results if r["type"] == "table"):
        nm = table_csv_name(base, t.get("title", ""), i, used_names)
        import csv as _csv
        with open(os.path.join(folder, nm), "w", newline="") as f:
            w = _csv.writer(f)
            w.writerow(t["columns"])
            for row in t["rows"]:
                w.writerow(row)
        written.append(nm)
    if written and skipped:
        notes.append(f"{skipped} is read-only — exports saved to {folder} "
                     "instead.")
    return stages, tables, notes, written, summary, folder


_ROOT_CACHE = {}


def _nt_drive_letters():
    """The drive letters that actually EXIST on this machine, minus the ones
    that hang.

    This used to probe A: through Z: unconditionally, and os.path.isdir on a
    letter Windows has no device for is not free: A: and B: go to the floppy
    controller and a MAPPED NETWORK DRIVE whose server is gone blocks until
    the SMB client gives up, tens of seconds each. Twenty-six of those on one
    request is far past any browser's patience, and the only drop that calls
    this is a .txt list — a dropped PDF never resolves a path — so lists came
    back "Failed to fetch" while PDFs worked. Worse, the result cache is only
    written on SUCCESS, so an abandoned request cached nothing and every list
    after it hung the same way.

    GetLogicalDrives gives the letters that exist; GetDriveType drops the
    remote ones, which are the ones that hang and are never where this corpus
    lives (USB and internal disks are REMOVABLE and FIXED). If the call is
    unavailable for any reason, fall back to the old sweep minus A: and B:
    rather than failing outright.
    """
    import string
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        out = []
        for i, d in enumerate(string.ascii_uppercase):
            if not (mask & (1 << i)):
                continue
            # 1 = no root dir, 4 = remote. Skip both.
            if k32.GetDriveTypeW(f"{d}:\\") in (1, 4):
                continue
            out.append(d)
        return out
    except Exception:
        return [d for d in string.ascii_uppercase if d not in ("A", "B")]


wss.lib.DRIVE_LETTERS = _nt_drive_letters if os.name == "nt" else None


def find_drive_roots(manifest_path):
    """Locate the manifest path's top folder (e.g. 'BCER-Frac') on any
    mounted volume (mac) or drive letter (windows) — the drive letter in
    Carmine's lists never has to match the machine."""
    segs = [s for s in re.split(r"[\\/]+", manifest_path) if s]
    if segs and re.fullmatch(r"[A-Za-z]:", segs[0]):
        segs = segs[1:]
    if not segs:
        return []
    name = segs[0]
    if name in _ROOT_CACHE:
        return _ROOT_CACHE[name]
    roots = []
    if sys.platform == "darwin":
        for base in ("/Volumes",):
            if os.path.isdir(base):
                for v in os.listdir(base):
                    p = os.path.join(base, v, name)
                    if os.path.isdir(p):
                        roots.append(p)
    elif os.name == "nt":
        for d in _nt_drive_letters():
            p = f"{d}:\\{name}"
            try:
                if os.path.isdir(p):
                    roots.append(p)
            except OSError:
                continue
    home = os.path.join(os.path.expanduser("~"), name)
    if os.path.isdir(home):
        roots.append(home)
    _ROOT_CACHE[name] = roots
    return roots


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):        # quiet
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, code, data, ctype):
        if data is None:
            self.send_response(code)
            self.end_headers()
            return
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _wellsight_get(self, p):
        """WellSight logs (wellsight_server.py): the stacked view's data and
        the stitched printout. None when the path is not one of them."""
        import urllib.parse
        q = dict(urllib.parse.parse_qsl(self.path.split("?", 1)[1])) \
            if "?" in self.path else {}
        if p == "/api/wellsight-status":
            self._json(*wss.status())
        elif p == "/api/wellsight-view":
            self._json(*wss.view(q))
        elif p == "/api/wellsight-strip":
            self._bytes(*wss.strip_png(q), "image/png")
        elif p == "/api/wellsight-strip.pdf":
            self._bytes(*wss.strip_pdf(q), "application/pdf")
        elif p == "/api/wellsight-header":
            self._json(*wss.header(q))
        elif p == "/api/wellsight-header-page":
            self._bytes(*wss.header_page_png(q), "image/png")
        elif p == "/api/wellsight-header-picture":
            self._bytes(*wss.header_picture_png(q), "image/png")
        else:
            return False
        return True

    def do_GET(self):
        p = self.path.split("?")[0]
        if p.startswith("/api/wellsight") and self._wellsight_get(p):
            return
        if p == "/api/local-info":
            return self._json(200, {"local": True, "version": VERSION,
                                    "raster": pipeline.raster_available()})
        if p == "/api/fracview":
            return self._json(200, fvl.Link(data_dir("fracview")).status())
        if p == "/api/save-check":
            # the Save window: is a file of that name already in that folder,
            # and can the folder be written to (nothing is read or written)
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            folder = (q.get("folder") or [""])[0]
            name = os.path.basename((q.get("name") or [""])[0])
            ok = bool(folder) and os.path.isdir(folder)
            return self._json(200, {"exists": ok and bool(name) and os.path.exists(os.path.join(folder, name)),
                                    "writable": ok and dir_writable(folder)})
        if p == "/api/fracview-uwi":            # a UWI as typed -> the key FracView files it under
            from urllib.parse import urlparse, parse_qs
            text = (parse_qs(urlparse(self.path).query).get("text") or [""])[0]
            return self._json(200, {"uwi": fvl.uwi_key(text)})
        if p == "/api/screenshot":
            shot, why = grab_screen()
            if not shot:
                return self._json(200, {"ok": False, "error": why})
            return self._json(200, {"ok": True, "image": shot})
        if p == "/api/progress":
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            m = re.search(r"job=([^&]+)", q)
            with JOBS_LOCK:
                done, total = JOBS.get(m.group(1) if m else "", (0, 0))
            return self._json(200, {"done": done, "total": total})
        if p == "/api/pick-folder":
            # the prompt is one of these fixed strings, never text from the
            # request: it goes into an osascript / PowerShell command line
            prompt = ("Choose the folder that holds the WellSight printouts"
                      if "for=wellsight" in self.path else
                      "Choose the export destination folder")
            return self._json(200, {"path": pick_folder(prompt) or ""})
        if p == "/api/file":
            q = self.path.split("?", 1)[1] if "?" in self.path else ""
            m = re.search(r"path=([^&]+)", q)
            import urllib.parse
            path = urllib.parse.unquote(m.group(1)) if m else ""
            if path not in ALLOWED_FILES:
                return self._json(403, {"error": "path not allowed"})
            try:
                data = open(path, "rb").read()
            except OSError as e:
                return self._json(404, {"error": str(e)})
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", "inline")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        # static: the shared web UI
        rel = "index.html" if p in ("/", "") else p.lstrip("/")
        full = os.path.normpath(os.path.join(PUBLIC, rel))
        if not full.startswith(os.path.normpath(PUBLIC)) or \
                not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        data = open(full, "rb").read()
        self.send_response(200)
        # The Lab is one HTML file and it changes every release. With no
        # cache header at all a browser caches it heuristically, so a fix can
        # ship, the version badge can read the new number — that comes from
        # /api/local-info, a live fetch — and the page still be running last
        # week's script. That combination cost three releases chasing a bug
        # that was already fixed (#690).
        if full.lower().endswith((".html", ".htm")):
            self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Content-Type", mimetypes.guess_type(full)[0]
                         or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _fracview(self, fn):
        try:
            return self._json(200, fn(fvl.Link(data_dir("fracview"))))
        except fvl.FracViewError as e:
            code = e.status if e.status in (400, 401, 403, 404, 409, 410, 413) else 502
            return self._json(code, {"error": str(e)})

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n))
        except Exception as e:
            return self._json(400, {"error": f"bad request: {e}"})
        try:
            if self.path == "/api/save":
                # write one export file into a folder on disk (desktop only).
                folder = req.get("folder", "") or os.path.join(
                    os.path.expanduser("~"), "Downloads")
                name = os.path.basename(req.get("name", "export.csv"))
                try:
                    # a TXT-batch entry's own folder can be a read-only volume
                    folder, _ = export_folder(folder,
                                              req.get("destFolder", ""))
                    dest = os.path.join(folder, name)
                    if "b64" in req:
                        with open(dest, "wb") as f:
                            f.write(base64.b64decode(req["b64"]))
                    else:
                        with open(dest, "w", newline="") as f:
                            f.write(req.get("text", ""))
                    return self._json(200, {"written": dest})
                except OSError as e:
                    return self._json(500, {"error": str(e)})
            # WellSight logs: decode, stitch a printout, print one with
            # LogViewer, save (wellsight_server.py). One at a time, behind the
            # same gate as a PDF read: LogViewer is a whole program.
            if self.path == "/api/wellsight":
                with _READ_GATE:
                    try:
                        return self._json(*wss.decode(req))
                    except wss.wa.NotWellSight as e:
                        return self._json(422, {"error": str(e)})
            if self.path == "/api/wellsight-printout":
                with _READ_GATE:
                    return self._json(*wss.printout(req))
            if self.path == "/api/wellsight-logviewer":
                with _READ_GATE:
                    return self._json(*wss.logviewer(req))
            if self.path == "/api/wellsight-save":
                return self._json(*wss.save(req, export_folder))
            # the Directional Survey and Geology tools (their own windows,
            # opened from the menu): a survey report / table, or a
            # geologist's report, read -> stations / samples and tops + CSV
            # Approve: link this app to FracView with a code from FracView's
            # Settings, and send a record (fracview_link.py)
            if self.path == "/api/fracview-link":
                return self._fracview(lambda L: L.link(req.get("code"), req.get("base") or None))
            if self.path == "/api/fracview-unlink":
                return self._fracview(lambda L: L.unlink())
            # the Survey and Geology windows hand over the tool's own result
            if self.path == "/api/fracview-approve-tool":
                build = fvl.BUILDERS.get(req.get("kind"))
                uwi = fvl.uwi_key(req.get("uwi"))
                if not build or not isinstance(req.get("result"), dict):
                    return self._json(400, {"error": "Nothing to approve."})
                if not uwi:
                    return self._json(400, {"error": "That is not a UWI FracView can file under."})
                rec = build(req["result"], uwi, req.get("asRead") or req.get("uwi"), req.get("how") or "typed", VERSION)
                return self._fracview(lambda L: L.approve(rec, req.get("note", "")))
            # a log the Lab opened (from its file, or read off its printout)
            if self.path == "/api/fracview-approve-log":
                rec = wss._get(req.get("id"))
                uwi = fvl.uwi_key(req.get("uwi"))
                if not rec:
                    return self._json(404, {"error": "That log is no longer loaded; drop it again."})
                if not uwi:
                    return self._json(400, {"error": "That is not a UWI FracView can file under."})
                las = rec.get("las")
                record = fvl.log_record(rec["payload"], las[1] if las else None, uwi, req.get("asRead") or req.get("uwi"),
                                        req.get("how") or "typed", VERSION, rec.get("native") or rec.get("printout_raw"))
                return self._fracview(lambda L: L.approve(record, req.get("note", "")))
            if self.path == "/api/fracview-approve":
                rec = req.get("record")
                src = req.get("srcPath") or ""
                if isinstance(rec, dict) and isinstance(rec.get("source"), dict) and src in ALLOWED_FILES:
                    rec["source"].update(fvl.file_facts(src))
                return self._fracview(lambda L: L.approve(rec, req.get("note", "")))
            if self.path == "/api/survey":
                with _READ_GATE:
                    return self._json(*survey_tool.api(req))
            if self.path == "/api/geology":
                with _READ_GATE:
                    return self._json(*geology_tool.api(req))
            if self.path == "/api/wellsight-library":
                with _READ_GATE:
                    return self._json(*wss.library(req))
            if self.path == "/api/wellsight-folders":      # the Lab's folder chooser
                return self._json(*wss.folders(req))
            if self.path == "/api/wellsight-find":
                with _READ_GATE:
                    return self._json(*wss.find(req))
            # LAS extraction: a printout PDF read as a log straight away (no
            # frac read first) -> the /api/wellsight response, or why not
            if self.path == "/api/wellsight-pdf":
                data = base64.b64decode(req.get("data") or "")
                if data[:5] != b"%PDF-":
                    return self._json(422, {"error": "Not a PDF."})
                with _READ_GATE:
                    out, why = _read_printout(data, req.get("filename", "file.pdf"))
                if not out:
                    return self._json(422, {"error": "No log read: " + why})
                return self._json(200, out)
            if self.path == "/api/extract":
                data = base64.b64decode(req["data"])
                if data[:5] != b"%PDF-":
                    return self._json(422, {"error": "Not a PDF."})
                # Behind the same gate as /api/process-path, and it always
                # should have been: the gate exists FOR this case. Its own
                # note is "four Lab windows each dropping a file ran four
                # whole-document reads at once", and dropping a file is this
                # endpoint — the other one takes a path off a list. Only the
                # list path was throttled, so a batch dropped across two Lab
                # tabs still ran unthrottled, each read holding a decoded
                # copy of a 40-60 MB PDF while it worked. Carmine's batch of
                # twelve came back with the last seven "Failed to fetch"
                # (#694's screenshot).
                with _READ_GATE:
                    stages, tables, notes, summary = process_bytes(
                        data, req.get("filename", "file.pdf"),
                        str(req.get("job", "")), fix_text=req.get("fix") or None)
                    # Nothing for the frac readers in it: a mudlog's printout
                    # is read as a log instead (curves, rocks, symbols, header)
                    mudlog = _mudlog_pdf(data, req.get("filename", "file.pdf")) \
                        if not stages and not tables else None
                if mudlog:
                    return self._json(200, {"stages": [], "tables": [], "notes": notes,
                                            "summary": summary, "mudlog": mudlog})
                return self._json(200, {"stages": stages, "tables": tables,
                                        "notes": notes, "summary": summary})
            if self.path == "/api/manifest":
                rows = pe.parse_manifest(req.get("text", ""))
                indexes = {}
                out = []
                for uwi, path in rows:
                    real = os.path.exists(path) and path or None
                    if real is None:
                        # the list's drive letter isn't this machine's —
                        # find the named root on any mounted volume/drive
                        for root in find_drive_roots(path):
                            real = pe.resolve_manifest_path(path, root)
                            if real is None:
                                if root not in indexes:
                                    indexes[root] = pe.index_pdfs(root)
                                real = pe.resolve_manifest_path(
                                    path, root, indexes[root])
                            if real:
                                break
                    if real:
                        ALLOWED_FILES.add(real)
                    out.append({"uwi": uwi, "path": path, "real": real})
                return self._json(200, {"rows": out})
            if self.path == "/api/process-path":
                with _READ_GATE:
                    path = req.get("path", "")
                    if path not in ALLOWED_FILES:
                        return self._json(403, {"error": "path not allowed"})
                    write = bool(req.get("write", True))
                    job = str(req.get("job", ""))
                    # a list dropped again comes back from the results cache
                    # (the Export button then works without re-analysing); a run
                    # that must WRITE files goes through the reader, which is
                    # where the export files are built
                    hit = None if write or req.get("reuse") is False else cache_get(path)
                    if hit is not None:
                        _job_set(job, 1, 1)
                        notes = list(hit.get("notes") or [])
                        notes.append(f"Reused the analysis from {hit.get('cached_at', '')[:16]}. "
                                     "To read the file again: Settings, Earlier analyses, "
                                     "Re-read every file.")
                        return self._json(200, {"stages": hit.get("stages", []),
                                                "tables": hit.get("tables", []),
                                                "notes": notes, "written": [],
                                                "summary": hit.get("summary", []),
                                                "outDir": "", "cached": True})
                    stages, tables, notes, written, summary, out_dir = process_path(
                        path, req.get("format", "both"),
                        bool(req.get("xlsxTabs", True)),
                        req.get("stageLabel") == "seq",
                        req.get("destFolder", ""), job, write)
                    cache_put(path, {"stages": stages, "tables": tables,
                                     "notes": notes, "summary": summary})
                    return self._json(200, {"stages": stages, "tables": tables,
                                            "notes": notes, "written": written,
                                            "summary": summary, "outDir": out_dir,
                                            "cached": False})
            return self._json(404, {"error": "unknown endpoint"})
        except (BrokenPipeError, ConnectionResetError):
            # The client hung up before the response went out — a tab closed
            # or navigated away mid-read. There is nobody left to send a
            # status to, and writing one raises the same error again, so this
            # gets one line and is not dressed up as a failure.
            sys.stderr.write(f"[{self.path}] client disconnected before the "
                             f"response was sent\n")
            return
        except Exception as e:
            # A dropped drive is not a bug report, it is an instruction: say
            # which volume, because that is the part the user can act on.
            # Checked before the stack is printed so the log stays readable
            # when a whole batch fails for the one reason.
            vol = _absent_volume(getattr(e, "filename", None) or str(e))
            if vol:
                msg = (f"{vol} is not mounted. Plug the drive back in and try "
                       f"again — the file is on it, it is not missing.")
                sys.stderr.write(f"[{self.path}] {msg}\n")
                return self._json(404, {"error": msg})
            # The client gets one line; the log gets the stack. Without this
            # the traceback died here and a 500 was all anyone ever saw, which
            # is most of why "it did nothing" was unanswerable.
            import traceback
            sys.stderr.write(f"[{self.path}] unhandled {type(e).__name__}\n")
            traceback.print_exc(file=sys.stderr)
            return self._json(500, {"error": f"{type(e).__name__}: {e}"})


def _absent_volume(text):
    """The removable volume named in `text` that is not mounted, or None.

    The corpus lives on external drives and one of them drops mid-run. What
    comes back then is "no such file" about a file that is not missing at
    all — it is on a disk nobody plugged in, and the ten in a row that landed
    in the log on 2026-09-16 were every one of them present the next day.

    Read out of the MESSAGE rather than off the exception, and asked of every
    failure rather than of one class: pymupdf's FileNotFoundError is a
    RuntimeError, is not the builtin, and carries no `filename`. Volume names
    hold spaces, so a name runs to the next separator, not to whitespace.
    """
    if not text:
        return None
    for m in re.finditer(r"/Volumes/[^/'\"]+", str(text)):        # mac
        if not os.path.isdir(m.group(0)):
            return m.group(0)
    for m in re.finditer(r"\b[A-Za-z]:(?=[\\/])", str(text)):     # windows
        if not os.path.isdir(m.group(0) + os.sep):
            return m.group(0)
    return None


def grab_screen(max_edge=1800):
    """Full-screen PNG as a data URL -> (dataurl, None) or (None, reason).

    The desktop build runs its own server on the user's machine, so it can
    capture the screen directly — no browser picker, no extra click. That is
    the point: a report should carry what the user was actually looking at,
    including the source PDF open beside the app.

    The user still sees the image in the dialog before sending, and nothing
    leaves the machine until they press Send.

    Windows grabs via GDI and needs no permission. macOS gates screen capture
    behind Screen Recording (TCC), so say so rather than failing blankly.
    """
    try:
        from PIL import ImageGrab
    except Exception:
        return None, "Pillow is not available in this build"
    img = None
    try:
        # all_screens spans multiple monitors on Windows; ignored elsewhere.
        try:
            img = ImageGrab.grab(all_screens=True)
        except TypeError:
            img = ImageGrab.grab()
    except Exception as e:
        if sys.platform == "darwin":
            return None, ("macOS is blocking screen capture — allow it under "
                          "System Settings > Privacy & Security > Screen "
                          "Recording, then reopen the app")
        return None, f"{type(e).__name__}: {e}"[:120]
    if img is None:
        return None, "screen capture returned nothing"
    try:
        w, h = img.size
        if max(w, h) > max_edge:             # keep it under the 3MB cap
            k = max_edge / float(max(w, h))
            img = img.resize((max(1, int(w * k)), max(1, int(h * k))))
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        import io
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        kind = "png"
        # A detail-dense 4K desktop can push PNG past the endpoint's ceiling.
        # JPEG keeps a screenshot readable at a fraction of the size, so fall
        # back rather than have the report arrive with no image at all.
        if buf.tell() > 2_400_000:
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=85,
                                    optimize=True)
            kind = "jpeg"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"[:120]
    return (f"data:image/{kind};base64,"
            + base64.b64encode(buf.getvalue()).decode()), None


LOG_KEEP = 5                      # how many previous runs to keep
LOG_MAX_BYTES = 4_000_000
_LOG_PATH = None


def log_dir():
    """Where the log goes, in a place the user can actually find and send.

    Beside the EXE is wrong: it is routinely in Program Files or on a
    read-only share. %LOCALAPPDATA%\\Frac2CSV on Windows and
    ~/Library/Logs/Frac2CSV on a Mac are both writable and both somewhere a
    support request can point at without a folder hunt.
    """
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "Frac2CSV", "logs")
    elif sys.platform == "darwin":
        d = os.path.join(os.path.expanduser("~"), "Library", "Logs",
                         "Frac2CSV")
    else:
        d = os.path.join(os.path.expanduser("~"), ".frac2csv", "logs")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return None


def start_logging():
    """Tee stdout and stderr to a per-run log file. -> its path, or None.

    Until now the desktop app wrote errors to stderr and nothing else, which
    on Windows means a console window the user may never look at and cannot
    send anywhere. Every diagnosis therefore depended on the client noticing
    a failure and describing it. A traceback that survives the run turns "it
    did nothing" into evidence.

    Deliberately not the logging module: the point is to capture everything
    already being printed, including third-party warnings and tracebacks from
    threads, without touching a single call site.
    """
    global _LOG_PATH
    d = log_dir()
    if not d:
        return None
    try:
        old = sorted(f for f in os.listdir(d) if f.startswith("frac2csv-"))
        for f in old[:max(0, len(old) - LOG_KEEP + 1)]:
            try:
                os.remove(os.path.join(d, f))
            except OSError:
                pass
        # The pid is what keeps two portals out of one file. The stamp is
        # second-resolution and portals get launched in pairs, so 8801 and
        # 8802 opened the same path "a" and their lines arrived spliced
        # together mid-sentence (2026-09-17 00:56). A log two processes write
        # at once is the one thing this cannot afford to be.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = os.path.join(d, f"frac2csv-{stamp}-{os.getpid()}.log")
        fh = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        return None

    class _Tee:
        def __init__(self, stream):
            self.stream = stream

        def write(self, s):
            if self.stream is not None:
                try:
                    self.stream.write(s)
                except Exception:
                    pass
            try:
                if fh.tell() < LOG_MAX_BYTES:
                    fh.write(s)
            except Exception:
                pass

        def flush(self):
            for t in (self.stream, fh):
                try:
                    if t is not None:
                        t.flush()
                except Exception:
                    pass

    sys.stdout = _Tee(sys.stdout)
    sys.stderr = _Tee(sys.stderr)
    # A frozen build has no console at all, so an exception escaping a thread
    # would vanish entirely. Route both hooks into the same file.
    def _hook(exc_type, exc, tb):
        import traceback
        traceback.print_exception(exc_type, exc, tb, file=sys.stderr)
    sys.excepthook = _hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda a: _hook(a.exc_type, a.exc_value,
                                               a.exc_traceback)
    print(f"=== Frac2CSV {VERSION} "
          f"started {datetime.now().isoformat(timespec='seconds')} ===")
    _LOG_PATH = path
    return path


def main():
    log_path = start_logging()
    # F2C_PORT pins the port (0/unset = let the OS pick, as before), so a
    # second or third portal can be started on a known address.
    want = int(os.environ.get("F2C_PORT") or 0)
    srv = ThreadingHTTPServer(("127.0.0.1", want), Handler)
    port = srv.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Frac2CSV local — {url}  (raster/OCR: "
          f"{'on' if pipeline.raster_available() else 'OFF'})")
    if log_path:
        print(f"Log: {log_path}")
    print("Close this window to stop the app.")
    if not os.environ.get("F2C_NO_BROWSER"):
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
