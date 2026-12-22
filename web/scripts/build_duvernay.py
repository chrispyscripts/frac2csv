"""Alberta Duvernay wells for FracView's local set, beside the Saskatchewan wells.

None of this is public data: it reads files outside the repo and writes to a
folder outside it, which the local server mounts at /data/sk/
(scripts/serve.py --mount). The Saskatchewan wells already in the set are not
rebuilt: they are copied as they are (their comments, logs and paths kept),
and the Duvernay wells' pads and wells are added beside them.

Reads
  PHA      a Photon Systems ASCII export (.pha) of the Duvernay wells: WELL lines
           (licence, UWI, operator, KB, TD, TVD, NAD83 UTM zone and the surface and
           bottom-hole coordinates ...), DIR_XYZ (the survey), STAGES (each frac
           stage's top, base and date) and WELTOPS_MD (formation tops by MD)
  LAS      a folder searched for the wells' LAS logs, named <UWI>...las. The same
           run often sits in several folders, or twice in one (a renamed copy),
           or once as recorded and once resampled: a run is read once, and a
           file is read only when it adds a curve kind or an interval the
           well's other files do not have.
  SUMMARY  (optional) a stage summary CSV: UWI, StageNum, TopD, BotD, AvgRate,
           AvgP, MaxRate, MaxP, F_ISIP, F_BHISIP (second row: units)
  SECONDS  (optional) a folder of 1-second treatment CSVs, one per well, named
           <16-character UWI>...csv, in the Lab's -seconds.csv layout (UWI,
           STAGE, DATETIME, ELAPSED, TIMESTAMP, LABEL, Tr Press, Slurry Rate,
           WH Prop Conc, BH Prop Conc; second row the units). Each STAGE is a
           chart; its curves go into its well's file as well_json.py writes a
           BC well's, thinned to POINTS values, and the chart stands at the
           export's stage of its label's number. A gap of up to FILL_S with
           the pumps on both sides is filled with a straight line and listed
           in the chart's "filled" (drawn dashed). --curves-only adds them to
           the set already at OUT without building it again.
  SET      the set they join (default ~/dev/fracview-sk), copied, never changed

Writes OUT: SET's files, the Duvernay wells' pads and wells added, and its
index.json and pads.json grown by them. CACHE keeps each well's binned logs
(one JSON per UWI), so a stopped run picks up where it was.

A well with a survey gets its path from the survey, as build_viking.py does.
A well with none is drawn from the surface down to its TVD and out to its
bottom hole, marked path_estimated. Its logs are its LAS curves of a kind
log_vocab knows (through build_sk.curve_kind), each in the kind's own unit,
averaged over BIN-metre bins of MD; gamma ray is the "gamma" type every view
knows. A curve of a kind log_vocab does not know is left out. Its stages are
the export's, with the summary's rates and pressures where a stage matches.
Its formation tops (the export's, or the LAS's own) are notes on the well.
Its pad is named by its surface location (the export's SURFACE_UWI).

Ids: a Duvernay well is SKAB<licence> (an Alberta licence can be the same digits
as a Saskatchewan one; a second well under one licence gets -2), named by its
licence in the views; its pad is sk-ab<licence>.

Usage:
  python3 web/scripts/build_duvernay.py --pha EXPORT.pha --las FOLDER [--summary CSV] [--seconds FOLDER] \
      [--set ~/dev/fracview-sk] [--out ~/dev/fracview-sk-dv] [--cache DIR] [--jobs 4] [--limit N]
  python3 web/scripts/build_duvernay.py --curves-only --seconds FOLDER [--out ~/dev/fracview-sk-dv]
"""
import argparse
import csv
import glob
import gzip
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_sk                      # noqa: E402
import build_viking as BV            # noqa: E402

BIN = build_sk.BIN
SOURCE = "Photon export (Duvernay)"
SAMPLE = 64                          # values a well gives each kind's scale
DEFAULTS = {"pha": "", "las": "", "summary": "", "seconds": "", "set": "~/dev/fracview-sk", "out": "~/dev/fracview-sk-dv",
            "cache": "", "jobs": "4", "limit": "0", "lab": build_sk.DEFAULTS["lab"]}


# ---------------------------------------------------------------- the export

def parse_pha(path):
    """build_viking.parse_pha, quicker on a large export: a row with no quotes
    is split on spaces (shlex only where a row has quoted text)"""
    real = BV.shlex.split
    split = lambda s: s.split() if '"' not in s and "'" not in s and "\\" not in s else real(s)
    BV.shlex.split = split
    try:
        return BV.parse_pha(path)
    finally:
        BV.shlex.split = real


# ---------------------------------------------------------------- LAS

def las_header(path, max_lines=6000):
    """a LAS 2.0 or 3.0 file's header: {strt, stop, step, null, wrap, curves
    [(mnem, unit, desc)], tops [(name, md)], suwi, data (the line its data
    starts after)}, or None when it is not LAS or has no data"""
    out = {"strt": None, "stop": None, "step": None, "null": -999.25, "wrap": False, "curves": [], "tops": [],
           "suwi": "", "data": None}
    sec = ""
    try:
        f = open(path, encoding="latin-1", errors="replace")
    except OSError:
        return None
    with f:
        for i, line in enumerate(f):
            if i > max_lines:
                break
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("~"):
                up = s.upper()
                if up.startswith("~A") or up.startswith("~LOG_DATA"):
                    out["data"] = i
                    break
                sec = "C" if up.startswith("~LOG_DEF") else "T" if up.startswith("~TOPS") else up[1:2]
                continue
            if sec == "T":                                   # ~Tops: name, depth
                m = re.match(r"^(.+?)\s{2,}(-?[\d.]+)", s)
                if m:
                    try:
                        out["tops"].append((m.group(1).strip(), float(m.group(2))))
                    except ValueError:
                        pass
                continue
            m = re.match(r"^([^.\s]+)\s*\.(\S*)\s*(.*?):\s*(.*)$", s)
            if not m:
                continue
            mn, unit, val, desc = m.group(1).upper(), m.group(2), m.group(3).strip(), m.group(4).strip()
            if sec == "C":
                out["curves"].append((m.group(1), unit, desc))
            elif sec == "V" and mn == "WRAP":
                out["wrap"] = val.upper().startswith("Y")
            elif sec == "W":
                key = {"STRT": "strt", "STOP": "stop", "STEP": "step", "NULL": "null"}.get(mn)
                if key:
                    try:
                        out[key] = float(val.split()[0])
                    except (ValueError, IndexError):
                        pass
                elif mn == "SUWI":
                    out["suwi"] = val
    return out if out["curves"] and out["data"] is not None else None


ORIG = re.compile(r"ORIG-mnem/unit\s+(\S+?)/(\S*)", re.I)
DEPTHS = re.compile(r"^(DEPT|DEPTH|MD|TVD|TVDSS|SSTVD|INDEX|TIME|ETIM|TDEP)$", re.I)


def clean_desc(desc):
    """a curve description without its tool codes and notes: "(AIT-M) (3IN)
    Array Induction ..." -> "Array Induction ...", "Tension {F}" -> "Tension",
    "Gamma Ray 2 (borehole corr) | ORIG-mnem/unit GR/API" -> "Gamma Ray 2 (borehole corr)" """
    d = desc.split("|")[0]
    d = re.sub(r"\{[^}]*\}", " ", d)
    d = re.sub(r"\(resampled[^)]*\)", " ", d, flags=re.I)
    d = re.sub(r"^(\s*\([^)]*\))+", " ", d)              # leading (TOOL) (6IN) groups
    d = re.sub(r"^\s*\d+\s+", " ", d)                     # "5 MGS Gamma Ray" (an API-code style description)
    return re.sub(r"\s+", " ", d).strip(" ,-")


# wireline mnemonics log_vocab (a mud-log vocabulary) does not list: the
# service companies' standard ones, by kind. A kind log_vocab has no entry for
# carries its own title and unit.
WIRELINE = [
    (r"RHOZ\d?|RHO8|ZDEN|DEN|DENB|RHOM|HRHO", "bulk_density"),
    (r"HDRA|ZCOR|DCOR|DRH|HDRH", "density_correction"),
    (r"DPHZ|DPOR|DPHS|DPHL|DPH8|DPHI|HDPH", "density_porosity"),
    (r"TNPH|NPOR(_LIM|_SAN|_DOL)?|CNC|CNCF|CNDL|CNLS|CNSS|NPLS|NPSS|NPHS|NPHL|HNPO|APLC|NPRL|CNPOR|NPHI", "neutron_porosity"),
    (r"PEFZ|PEF8|PEFL|PEF", "pe"),
    (r"HCAL|CALI|CAL|CALX|CALY|CAL1|CAL2|LCAL|GHD|HD", "caliper"),
    (r"DTCO|DTC|DT4P|DTLN|DTLF|DT24|AC", "sonic"),
    (r"A[TFO]90|AHT90|AHO90|AHF90|M2R9|M2RX|RLA5|HLLD|LLD|ILD|RILD|IDPH|RDEP|RD", "deep_resistivity"),
    (r"A[TFO](30|60)|AHT(30|60)|AHO(30|60)|M2R[36]|RLA3|HLLS|LLS|ILM|RILM|IMPH|RMED", "medium_resistivity"),
    (r"A[TFO](10|20)|AHT(10|20)|AHO(10|20)|M2R[12]|RXOZ|RXO8|RXO|SFLU|SFL|MSFL|RLA1", "shallow_resistivity"),
    (r"SP|SPAR|SPBR", "sp"),
    (r"SGR|HSGR|ECGR|EHGR|GRC|GR_EDTC|GRD|GRS", "gamma"),
    (r"DAVG_ROP|ROP5|ROPA|ROP_AVG", "rop"),
    (r"HURA|URAN|URA|SPU", ("uranium", "Uranium", "ppm")),
    (r"HTHO|THOR|THO|SPTH", ("thorium", "Thorium", "ppm")),
    (r"HFK|POTA|POT|SPK", ("potassium", "Potassium", "%")),
]
WIRELINE = [(re.compile(r"^(%s)$" % rx, re.I), k) for rx, k in WIRELINE]


def wireline_kind(mnem):
    """(type key, title, unit) for a standard wireline mnemonic, or None"""
    m = (mnem or "").strip().upper()
    for rx, k in WIRELINE:
        if rx.match(m):
            if isinstance(k, tuple):
                return "c:" + k[0], k[1], k[2]
            e = build_sk.V._BY_KEY["curve"].get(k)
            return ("gamma" if k == "gamma" else "c:" + k), (e.name if e else k), (e.extra if e else None)
    return None


def curve_of(mnem, unit, desc):
    """(type key, title, the kind's unit, the file's unit) for one LAS curve of a
    kind log_vocab (or WIRELINE) knows, or None. Standardised files rename curves
    (GR_HRM) and keep the original in the description ("... | ORIG-mnem/unit GR/API")."""
    orig = ORIG.search(desc)
    plain = re.sub(r"_HRM\d*$", "", mnem, flags=re.I)
    if DEPTHS.match(plain) or (orig and DEPTHS.match(orig.group(1))) or unit.strip().lower() in ("m", "ft", "f", "s", "ms"):
        return None
    for m in ((orig.group(1) if orig else None), plain):
        got = wireline_kind(m)
        if got:
            return got + (unit,)
    name = clean_desc(desc)
    for cand in (name, orig.group(1) if orig else None, plain):
        if not cand:
            continue
        k, title, kunit = build_sk.curve_kind(cand, plain)
        if k and not k.startswith("x:"):
            return k, title, kunit, unit
    return None


# unit spellings LAS files use that log_vocab does not list
UNIT_ALIAS = {"KGM3": "kg/m3", "KG/M3": "kg/m3", "K/M3": "kg/m3", "US/F": "us/ft", "USF": "us/ft", "US/FT": "us/ft",
              "USM": "us/m", "G/C3": "g/cm3", "G/CC": "g/cm3", "GCC": "g/cm3", "OHMM": "ohm.m", "M3/M3": "v/v",
              "PERC": "%", "PCT": "%", "PERCENT": "%", "C/MIN": "rpm", "REV/MIN": "rpm"}


NO_UNIT_OK = {"API", "b/e", "units"}


def unit_of(u):
    u = (u or "").strip()
    if re.fullmatch(r"[-.]*", u):                     # "----": no unit
        return ""
    return UNIT_ALIAS.get(u.upper(), u)


def unit_ok(frm, to):
    """how a value in the file's unit becomes the kind's: "same", "convert", or None (unknown)"""
    V = build_sk.V
    frm = unit_of(frm)
    if not to:
        return "same"
    a, b = V.unit(frm)["key"] if frm else None, V.unit(to)["key"]
    if a is None and not (frm or "").strip():
        # no unit given: read as the kind's own only where a number cannot be in
        # another (a caliper could be in inches or mm, a porosity a fraction or %)
        return "same" if V.unit(to)["key"] in NO_UNIT_OK else None
    if a is not None and a == b:
        return "same"
    return "convert" if a is not None and V.convert(1.0, frm, to) is not None else None


def file_kinds(h):
    """{column: (kind, title, kind unit, file unit)} for a header's known curves"""
    out = {}
    for j, (mn, unit, desc) in enumerate(h["curves"]):
        if j == 0:
            continue
        got = curve_of(mn, unit, desc)
        if got:
            out[j] = got
    return out


def choose_runs(paths):
    """[(path, header, kinds)] to read for one well, in the order they count:
    one copy of each file (by size, then by interval and curve kinds: the same
    run as recorded and as standardised), the standardised files
    first, then the longest runs"""
    by_size = {}
    for p in sorted(paths, key=lambda p: (len(p), p)):
        try:
            by_size.setdefault(os.path.getsize(p), p)
        except OSError:
            pass
    cands = []
    for size, p in by_size.items():
        h = las_header(p)
        if not h or h["wrap"] or h["strt"] is None or h["stop"] is None:
            continue
        kinds = file_kinds(h)
        if not kinds:
            continue
        std = any(ORIG.search(c[2]) for c in h["curves"])
        cands.append((0 if std else 1, -abs(h["stop"] - h["strt"]), size, p, h, kinds))
    cands.sort(key=lambda c: c[:3])
    chosen, seen = [], set()
    for *_, p, h, kinds in cands:
        sig = (round(min(h["strt"], h["stop"]), 1), round(max(h["strt"], h["stop"]), 1),
               frozenset(v[0] for v in kinds.values()))
        if sig not in seen:
            seen.add(sig)
            chosen.append((p, h, kinds))
    return chosen


def _bins_pandas(p, h, kinds):
    """{kind: {bin: [sum, n]}} with pandas' C reader (fast on large files)"""
    import numpy as np
    import pandas as pd
    cols = sorted(kinds)
    out = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    rd = pd.read_csv(p, sep=r"\s+", header=None, skiprows=h["data"] + 1, usecols=[0] + cols, engine="c",
                     encoding="latin-1", on_bad_lines="skip", chunksize=200000, comment="#")
    for chunk in rd:
        chunk = chunk.apply(pd.to_numeric, errors="coerce")
        md = chunk[0].to_numpy(dtype=float)
        ok_md = np.isfinite(md)
        b_all = np.floor(md / BIN)
        for j in cols:
            if j not in chunk:
                continue
            v = chunk[j].to_numpy(dtype=float)
            ok = ok_md & np.isfinite(v) & (np.abs(v - h["null"]) > 1e-6)
            if not ok.any():
                continue
            b = b_all[ok].astype(np.int64)
            lo = int(b.min())
            s = np.bincount(b - lo, weights=v[ok])
            n = np.bincount(b - lo)
            k = kinds[j][0]
            for i in np.nonzero(n)[0]:
                cell = out[k][lo + int(i)]
                cell[0] += float(s[i])
                cell[1] += int(n[i])
    return out


def _bins_plain(p, h, kinds):
    """{kind: {bin: [sum, n]}}, the standard library alone"""
    out = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    null = h["null"]
    with open(p, encoding="latin-1", errors="replace") as f:
        for i, line in enumerate(f):
            if i <= h["data"]:
                continue
            parts = line.split()
            if not parts:
                continue
            try:
                md = float(parts[0])
            except ValueError:
                continue
            b = int(math.floor(md / BIN))
            for j, kd in kinds.items():
                if j >= len(parts):
                    continue
                try:
                    v = float(parts[j])
                except ValueError:
                    continue
                if abs(v - null) <= 1e-6 or not math.isfinite(v):
                    continue
                cell = out[kd[0]][b]
                cell[0] += v
                cell[1] += 1
    return out


try:
    import numpy  # noqa: F401
    import pandas  # noqa: F401
    _bins = _bins_pandas
except ImportError:
    _bins = _bins_plain


def bin_well(job):
    """one well's LAS files -> its cache file {uwi, logs (build_sk's form) or None,
    types, tops, suwi, sample, runs, read, dropped}; returns the cache path.
    Each kind's bins are the first file's (choose_runs's order) that has them:
    a later file fills only the bins still empty, so two tools' readings of
    one depth are never blended."""
    uwi, paths, cache = job
    dest = os.path.join(cache, uwi + ".json")
    if os.path.exists(dest):
        return dest
    V = build_sk.V
    means = defaultdict(dict)                         # kind -> {bin: value in the kind's unit}
    types, tops, src, suwi, dropped = {}, [], [], "", Counter()
    runs = choose_runs(paths)
    for p, h, kinds in runs:
        use = {}
        for j, (k, title, kunit, frm) in kinds.items():
            frm = unit_of(frm)
            u = unit_ok(frm, kunit)
            if not u:
                dropped["%s in %s" % (k, frm or "no unit")] += 1
                continue
            use[j] = (k + "\t" + (frm if u == "convert" else ""), title, kunit, frm)
            types.setdefault(k, {"t": title, "u": kunit or frm or ""})
        if not use:
            continue
        try:
            got = _bins(p, h, use)
        except Exception as e:                              # a file the reader cannot take
            dropped["unreadable file (%s)" % type(e).__name__] += 1
            continue
        mine = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
        for kk, by in got.items():
            k, frm = kk.split("\t")
            to = types[k]["u"]
            for b, (sm, n) in by.items():
                if not n:
                    continue
                v = sm / n
                if frm:
                    v = V.convert(v, frm, to)
                    if v is None or not math.isfinite(v):
                        continue
                cell = mine[k][b]
                cell[0] += v
                cell[1] += 1
        added = 0
        for k, by in mine.items():
            have = means[k]
            for b, (sm, n) in by.items():
                if b not in have:
                    have[b] = sm / n
                    added += 1
        if added:
            tops += h["tops"]
            suwi = suwi or h["suwi"]
            src.append({"log": "las", "file": os.path.basename(p), "from": h["strt"], "to": h["stop"], "lith": None})
    logs, sample = None, {}
    means = {k: by for k, by in means.items() if by}
    if means:
        lo = min(min(by) for by in means.values())
        hi = max(max(by) for by in means.values())
        logs = {"bin": BIN, "md0": lo * BIN, "n": hi - lo + 1, "src": src,
                "types": {k: [build_sk.sig(by[b]) if b in by else None for b in range(lo, hi + 1)]
                          for k, by in means.items()}}
        rnd = random.Random(uwi)
        for k, arr in logs["types"].items():
            vals = [v for v in arr if v is not None]
            sample[k] = rnd.sample(vals, min(SAMPLE, len(vals)))
    tmp = dest + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"uwi": uwi, "logs": logs, "types": {k: t for k, t in types.items() if k in means},
                   "tops": tops, "suwi": suwi, "sample": sample, "runs": len(runs), "read": len(src),
                   "dropped": dict(dropped)}, f, separators=(",", ":"))
    os.replace(tmp, dest)
    return dest


def _init_worker(lab):
    build_sk.use_lab(lab)


# ---------------------------------------------------------------- paths, stages, tops

def estimated_path(p):
    """a well with no survey: down from its surface to its TVD, then out to its
    bottom hole (straight down, when the two are close); (traj, lat0, lon0, lats,
    lons) as build_viking.pha_trajectory gives, or None"""
    num, zone = BV.num, int(BV.num(p.get("UTMZONE")) or 11)
    e0, n0 = num(p.get("UTMX")), num(p.get("UTMY"))
    e1, n1 = num(p.get("BottomUTMX")), num(p.get("BottomUTMY"))
    tvd = num(p.get("TVD")) or num(p.get("TD"))
    td = num(p.get("TD")) or tvd
    if e0 is None or n0 is None or not tvd:
        return None
    lat0, lon0 = BV.utm_to_latlon(e0, n0, zone)
    k = math.cos(math.radians(lat0))
    la1, lo1 = BV.utm_to_latlon(e1, n1, zone) if e1 is not None and n1 is not None else (lat0, lon0)
    ns, ew = (la1 - lat0) * 111320, (lo1 - lon0) * 111320 * k
    reach = math.hypot(ns, ew)
    if reach < 100:
        traj = [(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), (max(td, tvd), tvd, ns, ew, 0.0, 0.0)]
        pts = [(lat0, lon0), (la1, lo1)]
    else:
        az = math.degrees(math.atan2(ew, ns)) % 360
        heel = max(tvd, td - reach)
        traj = [(0.0, 0.0, 0.0, 0.0, 0.0, az), (heel, tvd, 0.0, 0.0, 0.0, az), (max(td, heel + reach), tvd, ns, ew, 90.0, az)]
        pts = [(lat0, lon0), (lat0, lon0), (la1, lo1)]
    return traj, lat0, lon0, [a for a, _ in pts], [b for _, b in pts]


def summary_rows(path):
    """{(uwi key, stage): {...}} from a stage summary CSV"""
    out = {}
    if not path:
        return out
    with open(path, newline="", errors="replace") as f:
        rd = csv.reader(f)
        head = [h.strip() for h in next(rd)]
        next(rd, None)                                       # units
        col = {h: i for i, h in enumerate(head)}
        g = lambda r, h: BV.num(r[col[h]]) if h in col and col[h] < len(r) else None
        for r in rd:
            u = BV.uwi_key(r[col["UWI"]]) if "UWI" in col and col["UWI"] < len(r) else None
            n = g(r, "StageNum")
            if u and n is not None:
                out[(u, int(n))] = {"avg_rate_m3_min": g(r, "AvgRate"), "avg_pressure_mpa": g(r, "AvgP"),
                                    "max_rate_m3_min": g(r, "MaxRate"), "max_pressure_mpa": g(r, "MaxP"),
                                    "isip_mpa": g(r, "F_ISIP"), "bh_isip_mpa": g(r, "F_BHISIP")}
    return out


def stages_of(p, summary, source=SOURCE):
    """the export's STAGES rows -> FracView stages, the summary's numbers added"""
    u = BV.uwi_key(p.get("WELLID"))
    out = []
    for r in p["_sec"].get("STAGES") or []:
        if len(r) < 4:
            continue
        n, top, bot = BV.num(r[0]), BV.num(r[2]), BV.num(r[3])
        if n is None or top is None:
            continue
        date = r[5] if len(r) > 5 and re.match(r"^\d{4}-\d\d-\d\d$", r[5]) else None
        s = {"n": int(n), "label": r[1] or str(int(n)), "date": date, "source": source,
             "top_m": top, "base_m": bot if bot is not None else top, "start": date, "end": None,
             "breakdown_mpa": None, "isip_mpa": None, "max_pressure_mpa": None, "avg_pressure_mpa": None,
             "min_pressure_mpa": None, "avg_rate_m3_min": None, "frac_gradient_kpa_m": None, "fluid_m3": None,
             "n2_scm": None, "proppant_t": None, "proppant_pumped_t": None, "proppants": []}
        s.update({k: v for k, v in (summary.get((u, int(n))) or {}).items() if v is not None})
        out.append(s)
    return sorted(out, key=lambda s: s["n"])


def tops_of(p, las_tops):
    """[(name, md)]: the export's formation tops, else the LAS's own"""
    out = []
    for r in p["_sec"].get("WELTOPS_MD") or []:
        md = BV.num(r[1]) if len(r) > 1 else None
        name = (r[4] if len(r) > 4 and r[4] else r[3] if len(r) > 3 and r[3] else r[2] if len(r) > 2 else "").strip()
        if md is not None and name:
            out.append((name, md))
    if not out:
        seen = set()
        for name, md in las_tops:
            if (name, round(md, 1)) not in seen:
                seen.add((name, round(md, 1)))
                out.append((name, md))
    return sorted(out, key=lambda t: t[1])


# ---------------------------------------------------------------- the wells

def las_index(root):
    """{uwi key: [LAS paths]} for every *.las below root"""
    out = defaultdict(list)
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if fn.lower().endswith(".las"):
                m = re.match(r"^([0-9A-Z]{16})", fn.upper())
                if m:
                    out[m.group(1)].append(os.path.join(dirpath, fn))
    return out


def bin_logs(pha, las_root, cache, jobs, lab, rep):
    """every wanted well's logs into CACHE (the wells already there are kept)"""
    las = las_index(las_root) if las_root else {}
    wanted = {BV.uwi_key(p.get("WELLID")) for p in pha}
    todo = [(u, las[u], cache) for u in sorted(wanted) if u in las]
    left = [t for t in todo if not os.path.exists(os.path.join(cache, t[0] + ".json"))]
    print("LAS: %d wells have files, %d to read" % (len(todo), len(left)), file=sys.stderr, flush=True)
    if left:
        with ProcessPoolExecutor(jobs, initializer=_init_worker, initargs=(lab,)) as ex:
            futs = {ex.submit(bin_well, t): t[0] for t in left}
            for i, fut in enumerate(as_completed(futs), 1):
                try:
                    fut.result()
                except Exception as e:
                    rep["wells whose LAS could not be read"] += 1
                    print("  %s: %s" % (futs[fut], e), file=sys.stderr, flush=True)
                if i % 25 == 0 or i == len(left):
                    print("  LAS: %d / %d wells read" % (i, len(left)), file=sys.stderr, flush=True)
    return {t[0] for t in todo}


def _date(v):
    """YYYY-MM-DD from an export's date (2024-06-26 or 20240626), or None"""
    d = re.sub(r"\D", "", v or "")
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:8]) if len(d) >= 8 and d[:4] != "0000" else None


def export_facts(p):
    """what a Photon export holds about a well beyond its place and path: its
    production to date (oil and water m3, gas e3m3, as the export sums them),
    the dates it was licensed, went on production and was given its status,
    the formation it was licensed for and who completed it. Fields the export
    leaves blank (or 0) are left out."""
    out = {}
    for k, f in (("cum_oil_m3", "CUM_OIL_VOL"), ("cum_gas_e3m3", "CUM_GAS_VOL"), ("cum_water_m3", "CUM_WAT_VOL")):
        v = BV.num(p.get(f))
        if v:
            out[k] = round(v, 1)
    for k, f in (("licensed", "LICDATE"), ("on_production", "PRODDATE"), ("status_date", "STATDATE")):
        v = _date(p.get(f))
        if v:
            out[k] = v
    for k, f in (("licensed_for", "PROJFORMATION"), ("completion_company", "COMPLETIONCOMPANY")):
        v = (p.get(f) or "").strip()
        if v:
            out[k] = v
    return out


def build_wells(pha, summary, cache, has_las, rep, source=SOURCE):
    """the wells, each with "logs_file" (its cache file) in place of its logs"""
    wells = []
    for p in pha:
        lic = re.sub(r"[^0-9A-Z]", "", (p.get("LICENSE") or "").upper())
        u = BV.uwi_key(p.get("WELLID"))
        if not lic and not u:
            rep["export wells with no licence or UWI (left out)"] += 1
            continue
        # a path already worked out for the well (build_alberta.check_survey:
        # its survey set aside or mended), else its survey, else an estimate
        got = p.get("_traj") or BV.pha_trajectory(p)
        estimated = bool(p.get("_estimated"))
        if not got:
            got = estimated_path(p)
            estimated = True
        if not got:
            rep["export wells with no survey and no TD (left out)"] += 1
            continue
        traj, lat0, lon0, lats, lons = got
        cf = os.path.join(cache, u + ".json") if u in has_las else None
        meta = {}
        if cf and os.path.exists(cf):
            meta = json.load(open(cf))
            for k, v in (meta.get("dropped") or {}).items():
                rep["LAS curves left out: " + k] += v
            if not meta.get("logs"):
                cf = None
        else:
            cf = None
        st = stages_of(p, summary, source)
        di = [dict(d, source=source) for d in BV.depth_intervals(st)]
        heel = build_sk.heel_of(traj)
        td = max(BV.num(p.get("TD")) or 0, traj[-1][0])
        tops = tops_of(p, meta.get("tops") or [])
        n_types = len(meta.get("types") or {})
        w = {"key": "AB" + (lic or u), "lat": round(lat0, 6), "lon": round(lon0, 6), "types": meta.get("types") or {},
             "sample": meta.get("sample") or {}, "logs_file": cf, "notes": [], "stages": st, "depth_intervals": di,
             "trajectory": BV.trajectory_dict(traj, lats, lons),
             "comments": [{"top": md, "base": md, "text": "%s: %s m MD" % (name, ("%.1f" % md).rstrip("0").rstrip(".")),
                           "kind": "note", "from": "formation tops"} for name, md in tops],
             "well": {"name": p.get("WELLNAME") or lic or u, "licence": lic or None, "uwi": BV.uwi_text(p.get("WELLID")),
                      "prov": "AB", "operator": p.get("COMPANY") or "", "formation": p.get("FORMATION") or "",
                      "pool": p.get("POOL") or "", "field": p.get("FIELD") or "", "status": p.get("STATUS") or "",
                      "fluid": p.get("WELLFLUID") or "", "spud": p.get("SPUDDATE") or "", "rig_release": p.get("RRDATE") or "",
                      "drilling_company": p.get("DRILLINGCOMPANY") or "", "tops": [[n, m] for n, m in tops],
                      "curves": n_types, "logs": 1 if cf else 0, "las_files": meta.get("read") or 0,
                      "vertical": heel is None, "lat": round(lat0, 6), "lon": round(lon0, 6), "td_m": round(td, 1),
                      "tvd_m": round(max(t[1] for t in traj), 1),
                      "lateral_m": round(traj[-1][0] - heel) if heel is not None else 0,
                      "heel_md": round(heel, 1) if heel is not None else None,
                      "year": build_sk.year_of(p.get("SPUDDATE"), p.get("RRDATE")),
                      "elev_m": BV.num(p.get("KB")), "ground_m": BV.num(p.get("GRD")),
                      "surface_loc": p.get("SURFACE_UWI") or meta.get("suwi") or "", "placed_by": "the Photon export's surface coordinates (NAD83 UTM)",
                      "path_from": p.get("_path_from") or "estimated from the export's surface and bottom-hole locations and its TD and TVD" if estimated
                                   else "survey (Photon export)",
                      "path_estimated": estimated, "stages_filed": len(st), **export_facts(p)}}
        wells.append(w)
        rep["wells (path estimated, no survey)" if estimated else "wells with a survey"] += 1
        if cf:
            rep["wells with LAS logs"] += 1
        if st:
            rep["wells with frac stages"] += 1
    return wells


# ---------------------------------------------------------------- written as build_sk.write writes

def write_part(out, wells, skipped, name="Alberta (Duvernay)",
               source="a Photon export of the Duvernay wells and their LAS logs (private, local only)", taken=()):
    """build_sk.write's files for these wells, each well's logs read from its
    cache file only while its pad is written; scales from each well's sample.
    TAKEN: well ids the set they join already has (a well's id counts on past them)"""
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "pads"))
    os.makedirs(os.path.join(out, "wells"))
    PAD_M = build_sk.PAD_M
    wells.sort(key=lambda w: (w["lat"], w["lon"]))
    pads, cells = [], defaultdict(list)
    cell = lambda lat, lon: (int(math.floor(lat * 111320 / PAD_M)), int(math.floor(lon * 111320 * 0.62 / PAD_M)))
    for w in wells:
        k = math.cos(math.radians(w["lat"]))
        cy, cx = cell(w["lat"], w["lon"])
        near = [p for dy in (-1, 0, 1) for dx in (-2, -1, 0, 1, 2) for p in cells.get((cy + dy, cx + dx), ())
                if math.hypot((p["lat"] - w["lat"]) * 111320, (p["lon"] - w["lon"]) * 111320 * k) <= PAD_M]
        if near:
            min(near, key=lambda p: p["i"])["wells"].append(w)
        else:
            p = {"lat": w["lat"], "lon": w["lon"], "wells": [w], "i": len(pads)}
            pads.append(p)
            cells[(cy, cx)].append(p)
    seen = Counter()
    for w in sorted(wells, key=lambda w: (w["key"], w["well"]["uwi"] or "")):
        base = "SK" + re.sub(r"[^A-Z0-9]", "", w["key"].upper())[:24]
        seen[base] += 1
        wa = base if seen[base] == 1 else "%s-%d" % (base, seen[base])
        while wa in taken:
            seen[base] += 1
            wa = "%s-%d" % (base, seen[base])
        w["well"]["wa"] = wa
    pads.sort(key=lambda p: min(w["well"]["wa"] for w in p["wells"]))
    for p in pads:
        p["id"] = "sk-" + min(w["well"]["wa"] for w in p["wells"])[2:].lower()
        ws_ = p["wells"]
        p["lat"] = sum(w["lat"] for w in ws_) / len(ws_)
        p["lon"] = sum(w["lon"] for w in ws_) / len(ws_)
        p["name"] = ws_[0]["well"]["surface_loc"] or ("Licence " + (ws_[0]["well"]["licence"] or p["id"]))
    types, values = {}, defaultdict(list)
    for w in wells:
        for k, t in w["types"].items():
            types.setdefault(k, {"t": t["t"], "u": t["u"], "wells": 0})
            types[k]["wells"] += 1
        for k, vals in w["sample"].items():
            values[k].extend(vals)
    scales = {}
    for k, vals in values.items():
        if len(vals) >= 20:
            lo, mid, hi = build_sk.pct(vals, .02), build_sk.pct(vals, .5), build_sk.pct(vals, .98)
            if hi > lo:
                scales[k] = {"lo": round(lo, 3), "p50": round(mid, 3), "hi": round(hi, 3)}
    dump = lambda path, obj: json.dump(obj, open(os.path.join(out, path), "w"), separators=(",", ":"))
    for p in pads:
        rows = []
        for w in p["wells"]:
            w["logs"] = json.load(open(w["logs_file"]))["logs"] if w["logs_file"] else None
            rows.append(build_sk.compact_well(w))
            w["logs"] = None
        dump("pads/%s.json" % p["id"], {"id": p["id"], "name": p["name"], "lat": round(p["lat"], 6), "lon": round(p["lon"], 6),
                                         "set": "sk", "wells": rows})
        for w in p["wells"]:
            wf = {"well": w["well"], "pad": {"id": p["id"], "name": p["name"]}, "stages": [], "units": {},
                  "log_notes": w["notes"]}
            if w.get("comments"):
                wf["comments"] = w["comments"]
            dump("wells/%s.json" % w["well"]["wa"], wf)

    def plan_path(w):
        t = w["trajectory"]
        n = len(t["md"])
        idx = sorted(set([0, n - 1] + [int(i * (n - 1) / 23) for i in range(24)]))
        return [[t["lon"][i], t["lat"][i]] for i in idx]
    years = lambda p: [y for y in (w["well"]["year"] for w in p["wells"]) if y]
    lat_c = sum(p["lat"] for p in pads) / max(1, len(pads))
    lon_c = sum(p["lon"] for p in pads) / max(1, len(pads))
    dump("pads.json", {"v": 1, "set": "sk", "pads": [
        {"id": p["id"], "name": p["name"], "lat": round(p["lat"], 6), "lon": round(p["lon"], 6), "prov": "AB", "wells": [
            {"wa": w["well"]["wa"], "name": w["well"]["name"], "uwi": w["well"]["uwi"], "td": w["well"]["td_m"], "tvd": w["well"]["tvd_m"],
             "lateral": w["well"]["lateral_m"], "lat": w["well"]["lat"], "lon": w["well"]["lon"], "stations": len(w["trajectory"]["md"]),
             "path": plan_path(w), "stages": len(w["stages"]), "ports": 0, "logs": 1 if w["logs_file"] else 0, "ws": 0,
             "depth_intervals": len(w["depth_intervals"]), "summaries": 0, "file": None, "comments": len(w.get("comments") or []),
             "est": 1 if w["well"]["path_estimated"] else 0, "prov": "AB"}
            for w in p["wells"]]} for p in pads]})
    dump("index.json", {
        "v": 1, "set": "sk", "name": name, "center": [round(lat_c, 4), round(lon_c, 4)],
        "wells": len(wells), "bin_m": BIN, "source": source, "left_out": dict(skipped), "types": types, "scales": scales,
        "rocks": [],
        "pads": [{"id": p["id"], "name": p["name"], "set": "sk", "prov": "AB", "lat": round(p["lat"], 6), "lon": round(p["lon"], 6),
                  "wells": len(p["wells"]),
                  "field": Counter(w["well"].get("field") or w["well"].get("pool") or "" for w in p["wells"]).most_common(1)[0][0],
                  "operator": Counter(w["well"]["operator"] for w in p["wells"]).most_common(1)[0][0],
                  "years": [min(years(p)), max(years(p))] if years(p) else None, "curves": 0,
                  "logs": sum(1 for w in p["wells"] if w["logs_file"]), "stages": sum(len(w["stages"]) for w in p["wells"])}
                 for p in pads]})
    print("wrote %d pads, %d wells to %s" % (len(pads), len(wells), out), file=sys.stderr)


# ---------------------------------------------------------------- into the set

def merge_into(set_dir, part_dir, out, label="Duvernay",
               what="Alberta Duvernay wells from a Photon export and their LAS logs (private, local only)"):
    """OUT = SET with PART's pads and wells added"""
    if os.path.abspath(out) in (os.path.abspath(set_dir), os.path.abspath(part_dir)):
        raise SystemExit("--out must be a new folder")
    if os.path.exists(out):
        shutil.rmtree(out)
    # a copy on write where the disk can (APFS clones), else a plain copy
    if subprocess.run(["cp", "-cR", set_dir, out], capture_output=True).returncode != 0:
        shutil.copytree(set_dir, out)
    ix, px = json.load(open(os.path.join(out, "index.json"))), json.load(open(os.path.join(out, "pads.json")))
    pi, pp = json.load(open(os.path.join(part_dir, "index.json"))), json.load(open(os.path.join(part_dir, "pads.json")))
    have_pads = {p["id"] for p in ix["pads"]}
    have_wells = {os.path.basename(f) for f in glob.glob(os.path.join(out, "wells", "*.json"))}
    clash = [p["id"] for p in pi["pads"] if p["id"] in have_pads]
    clash += [os.path.basename(f) for f in glob.glob(os.path.join(part_dir, "wells", "*.json")) if os.path.basename(f) in have_wells]
    if clash:
        raise SystemExit("ids already in the set: %s" % ", ".join(clash[:5]))
    for sub in ("pads", "wells"):
        for f in glob.glob(os.path.join(part_dir, sub, "*.json")):
            shutil.copy2(f, os.path.join(out, sub, os.path.basename(f)))
    ix["pads"] += pi["pads"]
    px["pads"] += pp["pads"]
    ix["wells"] = ix.get("wells", 0) + pi.get("wells", 0)
    for k, t in (pi.get("types") or {}).items():
        if k in ix["types"]:
            ix["types"][k]["wells"] = ix["types"][k].get("wells", 0) + t.get("wells", 0)
        else:
            ix["types"][k] = t
    for k, s in (pi.get("scales") or {}).items():
        ix["scales"].setdefault(k, s)
    for k, v in (pi.get("left_out") or {}).items():
        ix.setdefault("left_out", {})[label + ": " + k] = v
    ix["name"] = "Saskatchewan and Alberta" + ("" if label == "Alberta" else " (%s)" % label)
    ix["source"] = ix.get("source", "") + "; " + what
    json.dump(ix, open(os.path.join(out, "index.json"), "w"), separators=(",", ":"))
    json.dump(px, open(os.path.join(out, "pads.json"), "w"), separators=(",", ":"))
    return len(pi["pads"]), pi.get("wells", 0)


# ---------------------------------------------------------------- treatment curves

POINTS = 360                         # values a chart keeps per curve, as well_json.py keeps
NULL = -999.0                        # -999.25 and below: no reading
# a column's name (letters and digits, lower case) -> the series it is
CURVE_COLS = {"trpress": "press", "treatmentpressure": "press", "treatingpressure": "press",
              "slurryrate": "rate", "surryrate": "rate",
              "whpropconc": "wh_conc", "bhpropconc": "bh_conc", "dhpropconc": "bh_conc",
              "bhpress": "bh_press", "bhpressure": "bh_press"}
CURVE_UNITS = {"press": "MPa", "rate": "m3/min", "wh_conc": "kg/m3", "bh_conc": "kg/m3", "bh_press": "MPa"}
# a unit as written -> (the series' own unit, the factor to it)
UNIT_TO = {"mpa": 1.0, "kpa": 0.001, "psi": 0.00689476,
           "m3/min": 1.0, "bbl/min": 0.158987, "bpm": 0.158987,
           "kg/m3": 1.0, "lb/gal": 119.826, "ppa": 119.826, "ppg": 119.826}
# readings no chart of that series makes in its own unit: a file this far out
# is in some other unit and its column is left out
CURVE_MAX = {"press": 250.0, "rate": 40.0, "wh_conc": 3000.0, "bh_conc": 3000.0, "bh_press": 250.0}
_alnum = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower())

# A gap in a chart's curve is filled with a straight line only when it is
# short and the pumps ran on both sides of it: a reading dropped mid-stage.
# Cut out of the 21 files' own 1-second readings while pumping, gaps of up to
# 60 s filled that way came back within 2 % of the chart's scale for 95.7 %
# of readings or more on every curve (99 % and up to 30 s); at 300 s only
# 80-90 %. A gap with the pumps off on either side (the pad, the flush, a
# shutdown) is left, and so is a curve resting at its floor on both sides
# (its pen up, as gaps.py says of a chart's), so nothing is invented there.
FILL_S = 60.0                        # seconds of no reading, at most
PUMPING = 1.0                        # m3/min of slurry, both sides
FLOOR = 0.02                         # of FULL: at or under it on both sides, the curve rests
FULL = {"press": 100.0, "rate": 20.0, "wh_conc": 500.0, "bh_conc": 500.0, "bh_press": 100.0}


def fill_gaps(series, step):
    """fill, in place, the short gaps of a chart's thinned curves (bins of
    step seconds; None where a bin had no reading) that FILL_S, PUMPING and
    FLOOR allow -> {key: [[first, last], ...]} the bins filled"""
    rate = series.get("rate")
    filled = {}
    for k, v in series.items():
        have = [i for i, x in enumerate(v) if x is not None]
        for a, b in zip(have, have[1:]):
            if b - a < 2 or (b - a - 1) * step > FILL_S:
                continue
            if not rate or rate[a] is None or rate[b] is None or rate[a] < PUMPING or rate[b] < PUMPING:
                continue
            floor = FLOOR * FULL.get(k, 100.0)
            if v[a] <= floor and v[b] <= floor:
                continue
            for i in range(a + 1, b):
                v[i] = round(v[a] + (v[b] - v[a]) * (i - a) / (b - a), 3)
            filled.setdefault(k, []).append([a + 1, b - 1])
    return filled


def read_seconds(path):
    """A 1-second treatment CSV (the Lab's -seconds.csv layout: UWI, STAGE,
    DATETIME, ELAPSED, TIMESTAMP, LABEL, then a column per curve; second row
    the units) -> {uwi, charts: [{label, date, start, t, series {key: array}}],
    units, dropped}. A chart is one STAGE number's rows, in file order."""
    import numpy as np
    import pandas as pd
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", newline="", encoding="utf-8", errors="replace") as f:
        rd = csv.reader(f)
        head, units = next(rd), next(rd)
    head = [h.strip() for h in head]
    keys, dropped, used = {}, [], set()
    for i, h in enumerate(head[6:], 6):
        k = CURVE_COLS.get(_alnum(h))
        if not k or k in used:
            dropped.append(h)
            continue
        u = (units[i] if i < len(units) else "").strip()
        f = UNIT_TO.get(u.lower().replace(" ", ""))
        # a missing unit, or a placeholder ("units_TreatmentPressure"): the series' own, checked below
        if f is None and u and not u.lower().startswith("units"):
            dropped.append("%s (%s)" % (h, u))
            continue
        keys[h] = (k, f if f is not None else 1.0)
        used.add(k)
    df = pd.read_csv(path, skiprows=[1], low_memory=False, dtype={head[0]: str, head[5]: str})
    df.columns = head[:len(df.columns)]
    for h, (k, f) in list(keys.items()):
        # a copy: pandas 3 (copy-on-write) hands back a read-only view of the column
        v = pd.to_numeric(df[h], errors="coerce").to_numpy(float, copy=True)
        v[v <= NULL] = np.nan
        v = v * f
        fin = v[np.isfinite(v)]
        if fin.size and np.percentile(fin, 99) > CURVE_MAX[k]:
            dropped.append("%s (readings too high for %s)" % (h, CURVE_UNITS[k]))
            del keys[h]
            continue
        df[h] = v
    uwi = str(df[head[0]].dropna().iloc[0]).strip() if len(df) else ""
    el = pd.to_numeric(df[head[3]], errors="coerce")
    if el.isna().all():
        el = pd.to_numeric(df[head[4]], errors="coerce")
    df["_t"] = el
    charts = []
    for _num, g in df.groupby(head[1], sort=False):
        t = g["_t"].to_numpy(float)
        ok = np.isfinite(t)
        if ok.sum() < 2:
            continue
        g, t = g[ok], t[ok] - t[ok].min()
        label = str(g[head[5]].iloc[0]).strip() if head[5] in g and str(g[head[5]].iloc[0]).strip() not in ("", "nan") else str(_num)
        stamp = str(g[head[2]].iloc[0]).strip()
        charts.append({"label": label, "date": stamp[:10], "start": stamp[11:19], "t": t,
                       "series": {k: g[h].to_numpy(float) for h, (k, _f) in keys.items()}})
    return {"uwi": uwi, "charts": charts, "units": {k: CURVE_UNITS[k] for k, _f in keys.values()}, "dropped": dropped}


def chart_stage(c, export):
    """One chart -> a stage entry in the well file's form (well_json.py's):
    each curve averaged into bins of step_s seconds along the chart's own
    clock, POINTS bins at most, None where a bin has no reading. The chart
    is stood at the export's stage of its number (46A and 46B both at 46)."""
    import numpy as np
    t = c["t"]
    dur = float(t.max())
    d = np.diff(np.sort(t))
    native = float(np.median(d[d > 0])) if (d > 0).any() else 1.0
    # a bin holds two samples or more wherever the chart has them
    step = max(math.ceil(dur / (POINTS - 1)) if dur > 0 else 1, 1 if native <= 1.0 else math.ceil(1.5 * native))
    n = int(dur // step) + 1
    b = np.minimum((t // step).astype(int), n - 1)
    series, peaks = {}, {}
    for k, v in c["series"].items():
        ok = np.isfinite(v)
        if not ok.any():
            continue
        cnt = np.bincount(b[ok], minlength=n)
        tot = np.bincount(b[ok], weights=v[ok], minlength=n)
        series[k] = [round(float(s / m), 3) if m else None for s, m in zip(tot, cnt)]
        peaks[k] = round(float(v[ok].max()), 3)
    filled = fill_gaps(series, step)
    m = re.match(r"\s*(\d+)", c["label"])
    num = m.group(1) if m else None
    st = export.get(num) if num else None
    top, base = (st.get("top_m"), st.get("base_m")) if st else (None, None)
    out = {"n": int(num) if num else 10 ** 9, "label": c["label"], "stage": num if st else None,
           "top_m": top, "base_m": base, "placed": top is None,
           "date": c["date"], "start": c["start"], "clock_chart": False,
           "minutes": round(dur / 60.0, 1), "step_s": step, "source": "1-second CSV",
           "series": series, "peaks": peaks,
           "notes": ["interval from the Photon export, matched by stage number"] if st else
                    ["no stage of this number in the Photon export: not placed on the well"]}
    if filled:
        out["filled"] = filled
        out["notes"].append("gaps of up to %d s with the pumps on both sides filled with a straight line: %s"
                            % (FILL_S, ", ".join("%s %d" % (k, len(r)) for k, r in sorted(filled.items()))))
    return out


def add_curves(out, folder, rep=None):
    """The treatment CSVs in FOLDER (named <16-character UWI>...csv, or .csv.gz) as stage
    charts on their wells in the set OUT, matched by UWI: each well file gets
    its stages, units and file; the well's record (well file, pad file,
    pads.json) gets charts = how many. A well's charts are replaced, never
    added to, so a run can be repeated. -> wells given charts."""
    rep = rep if rep is not None else Counter()
    px = json.load(open(os.path.join(out, "pads.json")))
    by_uwi = {}
    for p in px["pads"]:
        for w in p["wells"]:
            if w.get("prov") == "AB" and w.get("uwi"):
                by_uwi.setdefault(re.sub(r"[^0-9A-Z]", "", w["uwi"].upper()), []).append((p, w))
    done = {}
    for path in sorted(glob.glob(os.path.join(folder, "*.csv")) + glob.glob(os.path.join(folder, "*.csv.gz"))):
        name = os.path.basename(path)
        hits = by_uwi.get(name[:16].upper(), [])
        if len(hits) != 1:
            rep["curve files with %s (left out)" % ("no well in the set" if not hits else "two wells of that UWI")] += 1
            continue
        p, row = hits[0]
        wa = row["wa"]
        if wa in done:
            rep["curve files for a well that already has charts from another file (left out)"] += 1
            continue
        got = read_seconds(path)
        for h in got["dropped"]:
            rep["curve columns left out: %s" % h] += 1
        pf = json.load(open(os.path.join(out, "pads", p["id"] + ".json")))
        prow = next(x for x in pf["wells"] if x["well"]["wa"] == wa)
        export = {str(s["label"]): s for s in prow["stages"]}
        stages, seen = [], Counter()
        for c in got["charts"]:
            s = chart_stage(c, export)
            if not s["series"]:
                rep["charts with no readings (left out)"] += 1
                continue
            seen[s["label"]] += 1
            if seen[s["label"]] > 1:           # one label charted twice: the second is told apart
                s["label"] = "%s (%d)" % (s["label"], seen[s["label"]])
            stages.append(s)
        stages.sort(key=lambda s: (s["n"], s["label"]))
        if not stages:
            rep["curve files with no charts (left out)"] += 1
            continue
        rep["charts"] += len(stages)
        rep["charts not placed (no export stage of their number)"] += sum(1 for s in stages if s["stage"] is None)
        wfp = os.path.join(out, "wells", wa + ".json")
        wf = json.load(open(wfp))
        wf.update(stages=stages, units=got["units"], file=name)
        wf["well"]["charts"] = len(stages)
        json.dump(wf, open(wfp, "w"), separators=(",", ":"))
        prow["well"]["charts"] = len(stages)
        json.dump(pf, open(os.path.join(out, "pads", p["id"] + ".json"), "w"), separators=(",", ":"))
        row["charts"] = len(stages)
        done[wa] = len(stages)
    json.dump(px, open(os.path.join(out, "pads.json"), "w"), separators=(",", ":"))
    if done:
        ixp = os.path.join(out, "index.json")
        ix = json.load(open(ixp))
        tail = "; treatment curves for %d Duvernay wells from 1-second CSVs (private, local only)" % len(done)
        ix["source"] = re.sub(r"; treatment curves for \d+ Duvernay wells[^;]*", "", ix.get("source", "")) + tail
        json.dump(ix, open(ixp, "w"), separators=(",", ":"))
    rep["wells with treatment curves"] = len(done)
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k, default=v)
    ap.add_argument("--logs-only", action="store_true", help="read the LAS into CACHE and stop")
    ap.add_argument("--curves-only", action="store_true",
                    help="add --seconds' charts to the set already at --out, and nothing else")
    a = ap.parse_args(argv)
    for k in ("pha", "las", "summary", "seconds", "set", "out", "cache", "lab"):
        setattr(a, k, os.path.expanduser(getattr(a, k)))
    if a.curves_only:
        if not a.seconds:
            ap.error("--curves-only needs --seconds")
        rep = Counter()
        add_curves(a.out, a.seconds, rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if not a.pha:
        ap.error("--pha is needed")
    build_sk.use_lab(a.lab)
    cache = a.cache or a.out.rstrip("/") + "-cache"
    os.makedirs(cache, exist_ok=True)
    rep = Counter()
    _structs, pha = parse_pha(a.pha)
    if int(a.limit):
        pha = pha[:int(a.limit)]
    has_las = bin_logs(pha, a.las, cache, int(a.jobs), a.lab, rep)
    if a.logs_only:
        return
    wells = build_wells(pha, summary_rows(a.summary), cache, has_las, rep)
    for k, v in sorted(rep.items()):
        print("  %6d  %s" % (v, k), file=sys.stderr)
    part = a.out.rstrip("/") + "-part"
    skipped = {k.replace(" (left out)", ""): v for k, v in rep.items() if "left out" in k and "curves" not in k}
    write_part(part, wells, skipped)
    n_pads, n_wells = merge_into(a.set, part, a.out)
    shutil.rmtree(part, ignore_errors=True)
    print("added %d pads, %d wells -> %s" % (n_pads, n_wells, a.out), file=sys.stderr)
    if a.seconds:
        rep = Counter()
        add_curves(a.out, a.seconds, rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)


if __name__ == "__main__":
    main()
