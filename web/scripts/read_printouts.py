#!/usr/bin/env python3
"""Mud-log printouts read to LAS, and their logs for FracView.

The printouts are lithology-log PDFs as filed with Saskatchewan (file names
like <seq>-<UWI>.<licence>--SK<doc>_LAT_LITH_LOG_<date>-<maker>.PDF) or with
Alberta (<seq>-<UWI>-WL_<licence>__<maker>.pdf, a folder for each part of
the well: LAT for the lateral, BLD for the build). Most
have no WellSight file to decode, so their curves, rocks and shows are read
off the printout by the Lab's reader (mudlog_pdf_app, the EXE's "LAS
extraction" for a PDF on its own). None of this is public data: it reads and
writes outside the repo.

  read     every printout in the folders given -> OUT/<stem>.las (the curves)
           and OUT/<stem>.json (the reading FracView needs: depth, curves on
           their step, rocks, shows, notes). A printout stitched into one page
           (a "-Stitch" copy) is read in place of its paged copy when both are
           given: its legend names the rocks the paged copy's often cannot.
  attach   (build_viking.py --printouts OUT) each well with no WellSight log
           gets its printouts' logs, binned along MD as build_sk.py bins a
           WellSight log's.

Each printout is read in a worker process of its own; one that crashes or
runs past --timeout is noted as failed and its worker started again, so one
bad file never stops a run. A run stopped part way picks up where it was.
--no-las leaves the LAS files out and --gz writes each reading gzipped (a
reading is 0.3-1 MB of JSON, its LAS twice that: tens of thousands of
printouts need it). --lab reads with another copy of the Lab (a release
checkout, so a run of hours is not reading code being changed).

Usage:
  python3 web/scripts/read_printouts.py read --out ~/dev/viking-printouts [--library LIB.json] DIR [DIR ...]
  python3 web/scripts/read_printouts.py read --out ~/dev/ab-printouts --no-las --gz --lab LAB DIR [DIR ...]

A legend library (the Lab's validation-tools/pdf_legend_library.py run over
the same printouts) names the pictures of printouts whose own legend is
missing or leaves them out: on the Viking set, 12 of 20 such printouts
gained rocks.
"""
import argparse
import gzip
import json
import math
import os
import queue
import re
import select
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict

HOME = os.path.expanduser("~")
LAB = os.path.join(HOME, "dev", "frac-wt", "wellsight")
NAME = re.compile(r"^(\d+)-(\w{16})\.(_+)(\w+?)--SK(\d+)_LAT_LITH_LOG_(\d{8})-(WLS|TRI|GEO)(-Stitch)?\.PDF$", re.I)
MEM_CAP_MB = 2048          # a worker using more than this on one printout is stopped
NAME_AB = re.compile(r"^(\d+)-(\w{16})-WL_(\w+?)__(WLS|TRI|GEO)\.PDF$", re.I)
SHOW_RANK = {"dead": 0, "questionable": 1, "trace": 1, "poor": 1, "weak": 1, "spotty": 2, "fair": 2,
             "moderate": 3, "good": 4, "strong": 4, "excellent": 4}


def parse_name(fn):
    m = NAME.match(os.path.basename(fn))
    if not m:
        a = NAME_AB.match(os.path.basename(fn))
        if a:
            return {"seq": a.group(1), "uwi": a.group(2).upper(), "licence": a.group(3).upper(), "doc": a.group(1),
                    "date": "", "maker": a.group(4).upper(), "stitched": False, "prov": "AB"}
        return None
    return {"seq": m.group(1), "uwi": m.group(2).upper(), "licence": m.group(4).upper(), "doc": m.group(5),
            "date": m.group(6), "maker": m.group(7).upper(), "stitched": bool(m.group(8))}


def _dump(rec, path, gz=False):
    """written beside and moved into place: a run stopped mid-write leaves no
    half a reading that the next run would take as read"""
    final = path + ".gz" if gz else path
    part = final + ".part"
    if gz:
        with gzip.open(part, "wt") as f:
            json.dump(rec, f, separators=(",", ":"))
    else:
        with open(part, "w") as f:
            json.dump(rec, f, separators=(",", ":"))
    os.replace(part, final)


def reading_path(out, stem):
    """the reading of printout STEM in OUT, gzipped or not, or None"""
    for p in (os.path.join(out, stem + ".json"), os.path.join(out, stem + ".json.gz")):
        if os.path.exists(p):
            return p
    return None


def load_reading(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt") as f:
            return json.load(f)
    return json.load(open(path))


def _read_one(path, out, library=None, las=True, gz=False):
    if LAB not in sys.path:
        sys.path.insert(0, LAB)
    import mudlog_pdf_app as mpa
    t0 = time.time()
    stem = os.path.splitext(os.path.basename(path))[0]
    rec = {"file": os.path.basename(path), **(parse_name(path) or {})}
    try:
        res = mpa.read(open(path, "rb").read(), os.path.basename(path), library=library)
    except Exception as e:  # noqa: BLE001
        rec.update(ok=False, error="%s: %s" % (type(e).__name__, str(e)[:300]), seconds=round(time.time() - t0, 1))
        _dump(rec, os.path.join(out, stem + ".json"), gz)
        return rec["file"], False
    pl, rd = res["payload"], res.get("reading") or {}
    curves = []
    for c in rd.get("curves") or []:
        curves.append({"name": c.get("name"), "kind": c.get("kind"), "unit": c.get("unit"), "top": c.get("top"),
                       "step": c.get("step"), "values": [None if v is None else round(v, 3) for v in c.get("values") or []]})
    rec.update(ok=True, depth=rd.get("depth"), printout=rd.get("printout"), curves=curves,
               rocks=[{"top": r["top"], "base": r["base"], "rock": r["rock"], "name": r.get("name") or r["rock"]}
                      for r in pl.get("rocks") or []],
               shows=[{"depth": s["depth"], "term": s["term"]} for s in pl.get("symbols") or [] if s.get("group") == "show"],
               notes=list((rd.get("notes") or [])), seconds=round(time.time() - t0, 1))
    po, sl = rd.get("porosity"), rd.get("slide")
    if po and po.get("values"):
        # the Porosity column's bars, % where each row's bar ends, on the reading's step
        rec["porosity"] = {"top": po.get("top", (rd.get("depth") or {}).get("top")), "step": po.get("step"),
                           "values": [None if v is None else round(v, 2) for v in po["values"]],
                           "column": po.get("column"), "per_cell": po.get("per_cell"), "cells": po.get("cells"),
                           "assumed": po.get("assumed")}
    if sl and sl.get("intervals"):
        rec["slides"] = [{"top": iv["top_m"], "base": iv["base_m"]} for iv in sl["intervals"]]
    ds = (pl.get("descriptions") or {}).get("samples") or []
    if ds:
        # the written samples as the app reads them off the log's notes: each
        # one's text, its rocks and share, and the show it names
        rec["descriptions"] = [{"top": d.get("top"), "base": d.get("base"), "text": d.get("text"),
                                "rocks": [{"rock": r.get("rock"), "pct": r.get("pct")} for r in d.get("rocks") or []],
                                "show": (d.get("show") or {}).get("name")} for d in ds]
    if las and res.get("las"):
        las = res["las"]
        with open(os.path.join(out, stem + ".las"), "wb") as f:
            f.write(las if isinstance(las, bytes) else las.encode())
    _dump(rec, os.path.join(out, stem + ".json"), gz)
    return rec["file"], True


def read_all(dirs, out, jobs=6, redo=False, library=None, las=True, gz=False, timeout=900, retry=False,
             mem_cap_mb=MEM_CAP_MB):
    os.makedirs(out, exist_ok=True)
    files = {}
    for d in dirs:
        for fn in sorted(os.listdir(d)):
            info = parse_name(fn)
            if not info:
                continue
            if info.get("prov") == "AB":
                # a part folder's own numbering: the same log can sit in two
                # folders (and under two numbers), read once
                key = (info["uwi"], info["licence"], os.path.getsize(os.path.join(d, fn)))
            else:
                key = (info["uwi"], info["doc"], info["date"])       # one log, paged or stitched
            if key not in files or (info["stitched"] and not files[key][1]["stitched"]):
                files[key] = (os.path.join(d, fn), info)
    def wanted(p):
        got = reading_path(out, os.path.splitext(os.path.basename(p))[0])
        return redo or not got or (retry and not load_reading(got).get("ok"))
    todo = [p for p, _ in files.values() if wanted(p)]
    print("%d logs, %d to read" % (len(files), len(todo)), file=sys.stderr, flush=True)
    done = Counter()
    for i, ok in enumerate(supervise(todo, out, jobs, library, las, gz, timeout, mem_cap_mb), 1):
        done["read" if ok else "failed" if ok is False else "not there"] += 1
        if i % 100 == 0 or i == len(todo):
            print("%s %d/%d %s" % (time.strftime("%H:%M"), i, len(todo), dict(done)), file=sys.stderr, flush=True)
    print("done: %s" % dict(done), file=sys.stderr)
    if done["not there"]:
        print("%d printouts were not there (a drive unplugged?): run it again to read them" % done["not there"],
              file=sys.stderr)


def _rss_mb(pid):
    """a process's memory footprint, MB (what macOS counts when it runs out:
    resident plus compressed, as top's MEM column; ps's resident size alone
    shrinks as memory is compressed); 0 if it cannot be told"""
    try:
        out = subprocess.run(["top", "-l", "1", "-pid", str(pid), "-stats", "pid,mem"], capture_output=True,
                             text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    for line in out.splitlines():
        bits = line.split()
        if len(bits) == 2 and bits[0] == str(pid):
            m = re.match(r"^([\d.]+)([KMGB])\+?-?$", bits[1])
            if m:
                return float(m.group(1)) * {"B": 1 / 1048576.0, "K": 1 / 1024.0, "M": 1.0, "G": 1024.0}[m.group(2)]
    return 0.0


MIN_FREE_PCT = 20         # below this much free memory (macOS's count) no new printout is started
_free = {"t": 0.0, "pct": 100.0}
_free_lock = threading.Lock()


def _free_pct():
    """the system's free memory, %, as memory_pressure counts it (asked at
    most every 15 s; 100 when it cannot be told)"""
    with _free_lock:
        if time.time() - _free["t"] > 15:
            try:
                out = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True, timeout=30).stdout
                m = re.search(r"free percentage:\s*(\d+)", out)
                _free["pct"] = float(m.group(1)) if m else 100.0
            except (OSError, subprocess.SubprocessError):
                _free["pct"] = 100.0
            _free["t"] = time.time()
        return _free["pct"]


def supervise(paths, out, jobs, library=None, las=True, gz=False, timeout=900, mem_cap_mb=MEM_CAP_MB):
    """read PATHS in JOBS worker processes (this script's "worker"); yields
    each one's ok (None: the file is not there). A worker that dies or takes
    past TIMEOUT seconds on a file is killed, the file noted as failed, and a
    new worker started; so is one using more than MEM_CAP_MB of memory (a
    printout of millions of drawn paths: on a 16 GB machine a few of those
    at once run it out of memory), noted "used over N MB" to read alone later."""
    todo = queue.Queue()
    for p in paths:
        todo.put(p)
    results = queue.Queue()
    cmd = [sys.executable, os.path.abspath(__file__), "worker", "--out", out, "--lab", LAB]
    cmd += (["--library", library] if library else []) + ([] if las else ["--no-las"]) + (["--gz"] if gz else [])

    def slot():
        proc = None
        while True:
            try:
                p = todo.get_nowait()
            except queue.Empty:
                break
            while _free_pct() < MIN_FREE_PCT:
                # memory is short: wait rather than add to it (the machine
                # force-quits apps when it runs out)
                time.sleep(30)
            if not os.path.exists(p):
                # its folder went away (a drive unplugged): no reading is
                # written, so the next run reads it
                results.put(None)
                continue
            if proc is None or proc.poll() is not None:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, bufsize=1)
            line, how, t0 = "", None, time.time()
            try:
                proc.stdin.write(p + "\n")
                proc.stdin.flush()
                while time.time() - t0 < timeout:
                    if select.select([proc.stdout], [], [], 5)[0]:
                        line = proc.stdout.readline()
                        break
                    if mem_cap_mb and _rss_mb(proc.pid) > mem_cap_mb:
                        how = "used over %d MB" % mem_cap_mb
                        break
            except (BrokenPipeError, OSError):
                pass
            if line.startswith(("ok", "failed")):
                results.put(line.startswith("ok"))
                continue
            how = how or ("ran past %d s" % timeout if proc.poll() is None else "the reader crashed (exit %s)" % proc.poll())
            proc.kill()
            proc.wait()
            proc = None
            rec = {"file": os.path.basename(p), **(parse_name(p) or {}), "ok": False, "error": how}
            _dump(rec, os.path.join(out, os.path.splitext(os.path.basename(p))[0] + ".json"), gz)
            results.put(False)
        if proc is not None:
            proc.stdin.close()
            proc.wait()

    threads = [threading.Thread(target=slot, daemon=True) for _ in range(max(1, jobs))]
    for t in threads:
        t.start()
    for _ in paths:
        yield results.get()
    for t in threads:
        t.join()


def worker(out, library=None, las=True, gz=False):
    """read the printouts named on stdin, one a line; "ok" or "failed" for each
    (on the real stdout: anything the reader itself prints goes to stderr)"""
    proto = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    for line in sys.stdin:
        p = line.strip()
        if not p:
            continue
        try:
            _, ok = _read_one(p, out, library, las, gz)
        except Exception:  # noqa: BLE001
            ok = False
        print("ok" if ok else "failed", file=proto, flush=True)


# ---------------------------------------------------------------- attach

def logs_of(rs, bin_m=2.0):
    """one well's printout readings RS binned along MD, as build_sk bins a
    WellSight log: {"logs", "types", "rock_names", "notes"}, or None when they
    hold no curve, rock, porosity or show. Porosity (a reading's Porosity
    column, %) is the mean of each bin's rows, as a curve's is"""
    import build_sk
    binned = defaultdict(dict)      # type -> {bin: [values]}
    types, srcs, names = {}, [], {}
    for r in rs:
        # one curve of each kind from a printout: a log can print three
        # gammas (Gamma, Gamma Up, Gamma Down in CPS); the plainest name
        mine = {}
        for c in sorted(r["curves"], key=lambda c: len(c.get("name") or "")):
            k, title, unit = build_sk.curve_kind(c.get("name"), c.get("kind"))
            if k and k not in mine:
                mine[k] = (c, title, unit)
        for k, (c, title, unit) in mine.items():
            if c.get("top") is None or not c.get("step"):
                continue
            types.setdefault(k, {"t": title, "u": unit or c.get("unit") or ""})
            for i, v in enumerate(c["values"]):
                if v is not None:
                    binned[k].setdefault(int(math.floor((c["top"] + i * c["step"]) / bin_m)), []).append(v)
        for rk in r["rocks"]:
            names[rk["rock"]] = rk.get("name") or rk["rock"]
            b0, b1 = int(math.floor(rk["top"] / bin_m)), int(math.floor(rk["base"] / bin_m))
            for b in range(b0, b1 + 1):
                mid = (b + 0.5) * bin_m
                if rk["top"] <= mid < rk["base"]:
                    binned["rock"].setdefault(b, []).append(rk["rock"])
        po = r.get("porosity")
        if po and po.get("top") is not None and po.get("step"):
            types.setdefault("por", {"t": "Porosity", "u": "%"})
            for i, v in enumerate(po["values"]):
                if v is not None:
                    binned["por"].setdefault(int(math.floor((po["top"] + i * po["step"]) / bin_m)), []).append(v)
        shows = sorted(r["shows"], key=lambda s: s["depth"])
        for j, s in enumerate(shows):
            lvl = SHOW_RANK.get(str(s["term"]).lower())
            if lvl is None:
                continue
            end = shows[j + 1]["depth"] if j + 1 < len(shows) else s["depth"] + bin_m
            for b in range(int(math.floor(s["depth"] / bin_m)), int(math.floor(end / bin_m)) + 1):
                binned["show"].setdefault(b, []).append(lvl)
        d = r.get("depth") or {}
        srcs.append({"log": "printout", "from": d.get("top"), "to": d.get("bottom"), "lith": bool(r["rocks"]),
                     "maker": r.get("maker"), "file": r["file"]})
    merged = {}
    for k, by_bin in binned.items():
        if k == "rock":
            merged[k] = {b: Counter(v).most_common(1)[0][0] for b, v in by_bin.items()}
        elif k == "show":
            merged[k] = {b: max(v) for b, v in by_bin.items()}
        else:
            merged[k] = {b: round(sum(v) / len(v), 3) for b, v in by_bin.items()}
    merged = {k: v for k, v in merged.items() if v}
    if not merged:
        return None
    lo = min(min(v) for v in merged.values())
    hi = max(max(v) for v in merged.values())
    return {"logs": {"bin": bin_m, "md0": lo * bin_m, "n": hi - lo + 1, "src": srcs,
                     "types": {k: [v.get(b) for b in range(lo, hi + 1)] for k, v in merged.items()}},
            "types": {k: t for k, t in types.items() if k in merged},
            "rock_names": {r: names.get(r, r) for r in set(merged.get("rock", {}).values())},
            "notes": sorted({n for r in rs for n in r.get("notes") or []})}


def attach(wells, folder, rep, bin_m=2.0):
    """wells with no log get their printouts' logs (build_sk.write's form)"""
    import build_sk
    from build_viking import lic_key
    build_sk.use_lab(LAB)
    by = defaultdict(list)
    for fn in sorted(os.listdir(folder)):
        if fn.endswith((".json", ".json.gz")):
            r = load_reading(os.path.join(folder, fn))
            if r.get("ok") and r.get("licence"):
                by[lic_key(r["licence"])].append(r)
    rep["printout readings"] = sum(len(v) for v in by.values())
    for w in wells:
        if w.get("logs") or not w.get("key"):
            continue
        rs = by.get(lic_key(w["key"]))
        if not rs:
            continue
        got = logs_of(rs, bin_m)
        if not got:
            rep["printouts with nothing to show (no curves, rocks or shows)"] += 1
            continue
        w["logs"], w["types"], w["rock_names"], w["notes"] = got["logs"], got["types"], got["rock_names"], got["notes"]
        w["well"]["logs"] = len(rs)
        w["well"]["log_from"] = "printout"
        rep["wells given logs read off their printouts"] += 1


def main(argv=None):
    global LAB
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("dirs", nargs="+")
    r.add_argument("--timeout", type=int, default=900, help="seconds a printout may take")
    r.add_argument("--retry", action="store_true", help="read again the printouts whose reading failed")
    r.add_argument("--mem-cap", type=int, default=MEM_CAP_MB, help="MB a worker may use on one printout (0: no cap)")
    r.add_argument("--out", default=os.path.join(HOME, "dev", "viking-printouts"))
    r.add_argument("--jobs", type=int, default=6)
    r.add_argument("--redo", action="store_true")
    for sp in (r, sub.add_parser("worker")):
        sp.add_argument("--lab", default=LAB, help="the Lab checkout to read with")
        sp.add_argument("--no-las", action="store_true", help="write no LAS files")
        sp.add_argument("--gz", action="store_true", help="write each reading gzipped")
        if sp is not r:
            sp.add_argument("--out", required=True)
            sp.add_argument("--library")
    r.add_argument("--library", help="a legend library (validation-tools/pdf_legend_library.py, built from the "
                   "printouts themselves, kept outside the repo): names pictures a printout's own legend leaves out")
    args = ap.parse_args(argv)
    LAB = os.path.expanduser(args.lab)
    lib = os.path.expanduser(args.library) if args.library else None
    if args.cmd == "read":
        read_all([os.path.expanduser(d) for d in args.dirs], os.path.expanduser(args.out), args.jobs, args.redo,
                 lib, not args.no_las, args.gz, args.timeout, args.retry, args.mem_cap)
    elif args.cmd == "worker":
        worker(os.path.expanduser(args.out), lib, not args.no_las, args.gz)


if __name__ == "__main__":
    main()
