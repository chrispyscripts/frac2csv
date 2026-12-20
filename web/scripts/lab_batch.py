"""Run the Lab over completion-report PDFs, headless and resumable.

    python3 web/scripts/lab_batch.py --lab <Lab checkout> --jobs jobs.tsv --out <dir> [--workers 4]

jobs.tsv has a header and one row per PDF: WA <tab> PDF path. A well can have
several PDFs (a frac report and a tubing job, say); each is read, and
stages_from_csv later takes the export with the most stages.

Every PDF goes through localapp.process_path -- the desktop Lab's own read and
export, from the checkout passed as --lab, so a batch is pinned to one Lab
release -- in a process of its own with a time limit, writing
<out>/<WA>/<pdf name>-seconds.csv (.csv.gz with --gz) plus the stage tables the Lab finds. A PDF
leaves a .done marker (status, stages, seconds taken) whether or not it read,
so a batch stopped at any point picks up where it left off. One line per PDF
goes to <out>/progress.log. A PDF over the time limit (--limit, 1800 s) is
marked timed out; run again with --retry-timeouts and a longer --limit to
give those another go.

Memory: no PDF is started while the machine is short of it (under
read_printouts.MIN_FREE_PCT free), and a read using more than --mem-cap MB
is stopped and marked "memory" (on a 16 GB machine a few big reports read
at once run it out, and macOS force-quits apps). --retry-timeouts gives
those another go too: with --workers 1 and a higher --mem-cap, alone.
"""
import argparse
import csv
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from read_printouts import MIN_FREE_PCT, _free_pct, _rss_mb  # noqa: E402

LIMIT_S = 1800          # a PDF that takes longer than this is recorded as timed out
MEM_CAP_MB = 3072       # a read using more than this is stopped (0: no cap)


def one(lab, pdf, out_dir, gz=False):
    """Child process: read one PDF with the Lab, export beside nothing but out_dir.
    gz: its -seconds.csv gzipped (<name>-seconds.csv.gz), a tenth the size."""
    sys.path.insert(0, lab)
    os.chdir(lab)
    import localapp
    t0 = time.time()
    stages, tables, notes, written, summary, folder = localapp.process_path(pdf, fmt="csv", dest_folder=out_dir)
    if gz:
        import gzip
        import shutil
        for i, name in enumerate(written):
            src = os.path.join(out_dir, name)
            if name.endswith("-seconds.csv") and os.path.exists(src):
                with open(src, "rb") as f, gzip.open(src + ".gz", "wb", compresslevel=6) as g:
                    shutil.copyfileobj(f, g)
                os.remove(src)
                written[i] = name + ".gz"
    print(json.dumps({"status": "ok", "stages": len(stages), "tables": len(tables), "written": written,
                      "seconds": round(time.time() - t0, 1)}))


DRIVE_WAIT_S = 60       # how often to look again for a drive that has gone


def wait_for_drive(pdf, log=print):
    """The folder a PDF is in has gone (its drive unplugged): wait for it to
    come back rather than record this and every PDF after it as missing."""
    folder, said = os.path.dirname(pdf), False
    while not os.path.isdir(folder):
        if not said:
            log(f"{time.strftime('%H:%M:%S')} waiting for {folder} (drive gone?)")
            said = True
        time.sleep(DRIVE_WAIT_S)


def done(args, marker):
    """A PDF already tried; with --retry-timeouts one that ran out of time isn't."""
    if not os.path.exists(marker):
        return False
    if args.retry_timeouts:
        try:
            return json.load(open(marker)).get("status") not in ("timeout", "memory")
        except ValueError:
            return False
    return True


def run(args, row):
    wa, pdf = row
    out_dir = os.path.join(args.out, wa)
    base = os.path.splitext(os.path.basename(pdf))[0]
    marker = os.path.join(out_dir, base + ".done")
    if done(args, marker):
        return None
    os.makedirs(out_dir, exist_ok=True)
    wait_for_drive(pdf)
    while _free_pct() < MIN_FREE_PCT:
        time.sleep(30)                 # memory is short: wait rather than add to it
    t0 = time.time()
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--one", pdf, "--lab", args.lab, "--out", out_dir]
                         + (["--gz"] if args.gz else []),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stopped = None
    while True:
        try:
            out, err = p.communicate(timeout=5)
            break
        except subprocess.TimeoutExpired:
            if time.time() - t0 > args.limit:
                stopped = {"status": "timeout"}
            elif args.mem_cap and _rss_mb(p.pid) > args.mem_cap:
                stopped = {"status": "memory", "error": "used over %d MB" % args.mem_cap}
            if stopped:
                p.kill()
                p.communicate()
                break
    if stopped:
        res = stopped
    else:
        last = (out.strip().splitlines() or [""])[-1]
        res = json.loads(last) if p.returncode == 0 and last.startswith("{") else \
            {"status": "error", "error": (err.strip().splitlines() or ["no output"])[-1][:300]}
    res.update(wa=wa, pdf=pdf, wall=round(time.time() - t0, 1))
    json.dump(res, open(marker, "w"))
    with open(os.path.join(args.out, "progress.log"), "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {wa} {res['status']:7} {res.get('stages', 0):3} stages "
                f"{res['wall']:6.0f}s {os.path.basename(pdf)}\n")
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lab", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--one")
    ap.add_argument("--gz", action="store_true", help="gzip each report's -seconds.csv (a tenth the size)")
    ap.add_argument("--limit", type=int, default=LIMIT_S, help="seconds before a PDF is recorded as timed out")
    ap.add_argument("--mem-cap", type=int, default=MEM_CAP_MB, help="MB a read may use before it is stopped (0: no cap)")
    ap.add_argument("--retry-timeouts", action="store_true",
                    help="read again the PDFs that timed out or went over the memory cap before")
    a = ap.parse_args()
    if a.one:
        return one(a.lab, a.one, a.out, a.gz)
    rows = [(r["WA"].zfill(5), r["PDF"]) for r in csv.DictReader(open(a.jobs), delimiter="\t")]
    os.makedirs(a.out, exist_ok=True)
    todo = [r for r in rows if not done(a, os.path.join(a.out, r[0], os.path.splitext(os.path.basename(r[1]))[0] + ".done"))]
    with open(os.path.join(a.out, "progress.log"), "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} batch {os.path.basename(a.jobs)}: {len(rows)} PDFs, {len(todo)} to read, {a.workers} workers\n")
    with ThreadPoolExecutor(a.workers) as ex:
        for _ in ex.map(lambda r: run(a, r), todo):
            pass
    with open(os.path.join(a.out, "progress.log"), "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} batch {os.path.basename(a.jobs)} finished\n")


if __name__ == "__main__":
    main()
