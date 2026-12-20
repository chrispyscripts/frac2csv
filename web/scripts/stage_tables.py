"""A completion report's stage tables, as FracView's stage numbers.

    python3 web/scripts/stage_tables.py --reads ~/dev/ab-frac-reads --out ~/dev/fracview-sk-ab2

lab_batch.py leaves, beside each report's -seconds.csv, the tables the Lab
read off it: <report>-<kind>.csv, one per table, each in its service
company's own layout (Trican's per-stage engineering data, Calfrac's
treatment summary, Schlumberger's interval summaries and its fluid and
proppant by interval, Halliburton's pressure, proppant and fluid sheets ...),
some thirty kinds and far more header variants. Rather than a layout per
kind, each column is named by what its header says in a unit of the right
kind, and each row by the stage it is for:

  stage   the row's Stage Label, else its interval label, treatment interval,
          treatment number, zone, interval or stage (the first whole number
          in it; never a step number within a stage)
  fields  FracView's stage fields (as build_viking fills them from
          Saskatchewan's frac data): ISIP, breakdown, average, maximum and
          minimum treating pressure, average rate, frac gradient, clean fluid,
          N2, proppant placed and pumped, the proppants by type -- each from
          the first column naming it in a unit of its kind, converted (kPa,
          psi, bbl, L, kg, lb ...). A column marked proposed, designed,
          programmed or planned is the plan, not the job, and is never read.
  depths  the stage's top and base where the table prints them

A table with several rows a stage (a row per pumping step, or per fluid or
proppant type) is added up: volumes and masses summed (its TOTAL rows only
where it has them), pressures and rates averaged over pump time, maxima the
largest. Where tables disagree, the one-row-a-stage summaries win. A value
outside what a stage can be (an ISIP over 150 MPa, 5,000 t in a stage) is
left out, so a misread column cannot colour a well.

In the set (attach), each well read by lab_batch gets its report's numbers on
its stages, matched by depth where the table prints depths and they agree
with the well's stages, else by stage number; a well with no stages gets them
from the table, where it prints their depths. Only fields a stage has no
value for are filled: run it again, nothing changes.
"""
import argparse
import csv
import glob
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_viking as BV  # noqa: E402

PLAN = re.compile(r"propos|design|program|planned|target", re.I)

UNITS = {
    "pressure": {"mpa": 1.0, "kpa": 0.001, "psi": 0.00689476, "bar": 0.1},
    "rate": {"m3/min": 1.0, "m3min": 1.0, "bpm": 0.158987, "bbl/min": 0.158987},
    "volume": {"m3": 1.0, "l": 0.001, "bbl": 0.158987},
    "mass": {"t": 1.0, "tonne": 1.0, "tonnes": 1.0, "metric tonne": 1.0, "kg": 0.001, "lb": 0.000453592,
             "lbs": 0.000453592},
    "gradient": {"kpa/m": 1.0, "psi/ft": 22.6206},
    "gas": {"sm3": 1.0, "scm": 1.0, "m3": 1.0},
    "length": {"m": 1.0},
}

# field, kind, header names it, header ruling it out -- in order: a field
# takes the first column that fits
RULES = [
    ("isip_mpa", "pressure", r"\bisip\b|initial shut ?in", r"\b\d+ ?min\b|\bbh\b|bottom|final|open well"),
    ("breakdown_mpa", "pressure", r"break ?down|\bbd\b|formation break|^break\b", r"ball"),
    ("avg_pressure_mpa", "pressure", r"\bav(?:g|erage)\b|^avg_mpa$",
     r"annul|\bbh\b|bottom|ball|open well|over ?flush|monitor|port open|conc"),
    ("max_pressure_mpa", "pressure", r"\bmax(?:imum)?\b|^max_mpa$", r"annul|\bbh\b|bottom|ball|monitor|conc"),
    ("min_pressure_mpa", "pressure", r"\bmin(?:imum)?\b|^min_mpa$", r"annul|\bbh\b|bottom|ball|\b\d+ ?min\b"),
    ("avg_rate_m3_min", "rate", r"(?:\bav(?:g|erage)\b|rate_avg).*?(?:slurry|treat|combined|wellhead)|^rate_avg|^avg rate",
     r"clean|billing|pad|\bn2\b|co2"),
    ("avg_rate_m3_min", "rate", r"\bav(?:g|erage)\b|rate_avg", r"billing|pad|\bn2\b|co2|break|ball"),
    ("frac_gradient_kpa_m", "gradient", r"frac\w* ?grad|\bf\.? ?g\.?(?:\s|\(|$)", r""),
    ("fluid_m3", "volume", r"clean total|total clean|clean_vol|injected clean|clean fluid|total fluid pumped|\btcv\b"
                           r"|^clean volume", r"pump ?down total|^pad|flush"),
    ("fluid_m3", "volume", r"^water_m3$|^total pumped\b", r""),
    ("proppant_t", "mass", r"placed total|total placed|proppant_dh_t|proppant_placed_t|in formation|sand placed"
                           r"|^placed\b.*\btotal\b|prop(?:pant)? mass|total prop|proppant total|^proppant_t$"
                           r"|^placed \(t\)",
     r"wellbore|\bmax\b|conc|pumped|off surface|\d{2,3}/\d{2,3}|\d{2,3} ?mesh"),
    ("proppant_pumped_t", "mass", r"pumped ?total|proppant_surface_t|off surface|total pumped|pumped proppant total"
                                  r"|^pumped\b.*\btotal\b", r"wellbore|\d{2,3}/\d{2,3}|\d{2,3} ?mesh"),
    ("n2_scm", "gas", r"\bn2\b", r"rate"),
]
SUM = {"fluid_m3", "proppant_t", "proppant_pumped_t", "n2_scm"}
RANGES = {"isip_mpa": (1, 150), "breakdown_mpa": (1, 200), "avg_pressure_mpa": (1, 200), "max_pressure_mpa": (1, 250),
          "min_pressure_mpa": (0.5, 200), "avg_rate_m3_min": (0.1, 40), "frac_gradient_kpa_m": (5, 60),
          "fluid_m3": (0.5, 20000), "n2_scm": (1, 5e6), "proppant_t": (0.01, 3000), "proppant_pumped_t": (0.01, 3000)}
STAGE_COLS = ["stage label", "interval label", "treatment interval", "treatment number", "zone", "interval", "stage"]
TOP = re.compile(r"^top\b|top depth|interval top|top of treat|top perf|frac port|sleeve depth|^depth_m$|depth md", re.I)
BASE = re.compile(r"bottom|^base\b|base depth", re.I)
# the tables of one row a stage first: where tables disagree, theirs wins
ORDER = ["interval-summaries", "treatment-interval-summary", "daily-stage-summary", "treatment-summary",
         "well-per-stage-engineering-data", "per-zone-treatment-summary", "interval-summary-per-stage-sheets",
         "pressure-technical-data", "avg-max-technical-data", "breakdown-technical-data", "proppant-summary",
         "fluid-system-summary", "stage-description", "proppant-by", "fluid-by", "stage-summary", "treatment-log"]
SOURCE = "completion report"
# tables that are no stage summary (a log by the minute, the casing, the
# chemicals, the clusters): not read
SKIP = re.compile(r"treatment-log|event-log|tubular|qa-qc|well-completion|cluster-data|additive|treatment-time", re.I)


def _norm(h):
    return re.sub(r"\s+", " ", (h or "").replace("³", "3").replace("m^3", "m3").strip().lower())


def unit_of(header):
    """(kind, factor) the header's unit gives, or (None, None): from its
    brackets ("Avg Treating Pressure (MPa)"), else a name's tail ("avg_mpa",
    "rate_avg_m3min", "proppant_dh_t"), else a unit word in it ("Rate M3/min")"""
    h = _norm(header)
    cands = [u.strip() for u in re.findall(r"\(([^()]*)\)", h)][::-1]
    if "_" in h:
        cands.append(h.rsplit("_", 1)[-1])
    cands += re.findall(r"(?<![a-z])(m3/min|kpa/m|psi/ft|bbl/min|bpm|sm3|scm|mpa|kpa|psi)(?![a-z])", h)
    for u in cands:
        u = re.sub(r"^metric (tonnes?)$", r"metric tonne", u)
        for kind, table in UNITS.items():
            if u in table:
                return kind, table[u]
    return None, None


def _num(s):
    s = (s or "").strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _stage_no(s, last=False):
    m = re.findall(r"\d+", s or "")
    return int(m[-1] if last else m[0]) if m else None


def _minutes(s):
    s = (s or "").strip()
    m = re.match(r"^(\d+):(\d\d)(?::(\d\d))?$", s)
    if m:
        h, mi, se = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        return h * 60 + mi + se / 60 if m.group(3) else h * 60 + mi
    return _num(s)


def _prop_name(header):
    h = re.sub(r"\([^)]*\)", "", header)
    h = re.sub(r"(?i)\b(placed|pumped|total|prop|proppant_?)\b", "", h.replace("_", " "))
    h = re.sub(r"(?<=\d) (?=\d{2,3}\b)", "/", re.sub(r"\s+t\s*$", "", h))
    return re.sub(r"\s+", " ", h).strip(" -")


def columns(head):
    """(stage column, {field: column}, units, normalised headers) for a table's header"""
    norm = [_norm(h) for h in head]
    sc = next((norm.index(c) for c in STAGE_COLS if c in norm), None)
    units = [unit_of(h) for h in head]
    cols = {}
    if sc is None:
        return None, cols, units, norm
    for field, kind, inc, exc in RULES:
        if field in cols:
            continue
        for i, h in enumerate(norm):
            if i == sc or PLAN.search(h) or units[i][0] != kind or not re.search(inc, h):
                continue
            if exc and re.search(exc, h):
                continue
            cols[field] = i
            break
    return sc, cols, units, norm


def read_table(path):
    """{stage n: {field: value, "top_m", "base_m", "date", "proppants"}} from one table"""
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        rows = [r for r in csv.reader(f)]
    if len(rows) < 2:
        return {}
    head = rows[0]
    sc, cols, units, norm = columns(head)
    if sc is None:
        return {}
    last = False
    distinct = lambda i, l: len({_stage_no(r[i], l) for r in rows[1:] if len(r) > i} - {None})
    if len(rows) > 3 and distinct(sc, False) <= 1:
        # one stage number on every row while another column numbers them
        # ("Well 1-1", "Well 1-2" ... under a Stage Label of 1): that column
        cands = [norm.index(c) for c in STAGE_COLS if c in norm]
        best = max(((distinct(i, l), -k, i, l) for k, i in enumerate(cands) for l in (False, True)))
        if best[0] > 1:
            sc, last = best[2], best[3]
    top = next((i for i, h in enumerate(norm) if TOP.search(h) and "tvd" not in h and units[i][0] in ("length", None)), None)
    base = next((i for i, h in enumerate(norm) if BASE.search(h) and "tvd" not in h and units[i][0] in ("length", None)), None)
    date = next((i for i, h in enumerate(norm) if re.match(r"^(job |start )?date\b", h)), None)
    pump = next((i for i, h in enumerate(norm) if re.search(r"pump(ing)? time", h)), None)
    ptype = next((i for i, h in enumerate(norm) if re.search(r"^prop(pant)? type", h)), None)
    per_type = [i for i, h in enumerate(norm)
                if units[i][0] == "mass" and not PLAN.search(h) and i not in cols.values()
                and re.search(r"\d{2,3}/\d{2,3}|\d{2,3}[ _]\d{2,3}_t$|\d{2,3} ?mesh", h)
                and not re.search(r"\bmax\b|conc|total", h)]
    # a table of a stage's fluids or proppants by type is only whole where it
    # prints the stage's TOTAL; one the Lab read in part (a page cut off) is
    # not added up
    need_total = bool(re.search(r"(fluid|proppant)-by-", os.path.basename(path), re.I))
    groups = defaultdict(list)
    seen = set()
    for r in rows[1:]:
        if len(r) <= sc or tuple(r) in seen:
            continue                     # a row printed twice is one row
        seen.add(tuple(r))
        n = _stage_no(r[sc], last)
        if n is not None:
            groups[n].append(r)
    out = {}
    for n, rs in groups.items():
        cell = lambda r, i: r[i] if i is not None and i < len(r) else ""
        totals = [r for r in rs if any(c.strip().upper() == "TOTAL" for c in r)]
        if not totals and ptype is not None and any(cell(r, ptype).strip() for r in rs):
            # a proppant table's total row can leave its type blank
            totals = [r for r in rs if not cell(r, ptype).strip()]
        s = {}
        for field, i in cols.items():
            f = units[i][1]
            if field in SUM and need_total and not totals:
                continue
            use = totals if field in SUM and totals else [r for r in rs if r not in totals]
            vals = [(v * f, _minutes(cell(r, pump)) if pump is not None else None)
                    for r in use for v in [_num(cell(r, i))] if v is not None]
            if not vals:
                continue
            if field in SUM:
                v = sum(x for x, _w in vals)
            elif field.startswith("max_"):
                v = max(x for x, _w in vals)
            elif field.startswith("min_"):
                v = min(x for x, _w in vals)
            elif len(vals) > 1 and field.startswith("avg_") and all(w for _x, w in vals):
                v = sum(x * w for x, w in vals) / sum(w for _x, w in vals)
            elif len(vals) > 1 and field.startswith("avg_"):
                v = sum(x for x, _w in vals) / len(vals)
            else:
                v = vals[0][0]
            lo, hi = RANGES[field]
            if lo <= v <= hi:
                s[field] = round(v, 3)
        tops = [_num(cell(r, top)) for r in rs if top is not None]
        bases = [_num(cell(r, base)) for r in rs if base is not None]
        tops, bases = [v for v in tops if v and v > 50], [v for v in bases if v and v > 50]
        if tops:
            s["top_m"] = min(tops)
            s["base_m"] = max(bases) if bases else max(tops)
        d = next((cell(r, date)[:10] for r in rs if re.match(r"^\d{4}-\d\d-\d\d", cell(r, date))), None)
        if d:
            s["date"] = d
        props = []
        if ptype is not None:
            placed = next((i for i, h in enumerate(norm) if "placed" in h and units[i][0] == "mass"), None)
            for r in rs:
                name = cell(r, ptype).strip()
                v = _num(cell(r, placed)) if placed is not None else None
                if name and name.upper() != "TOTAL" and v:
                    props.append({"name": name, "pumped_t": None, "placed_t": round(v * units[placed][1], 3)})
        else:
            byname = defaultdict(dict)
            for i in per_type:
                v = sum(x for x in (_num(cell(r, i)) for r in rs) if x is not None) * units[i][1]
                if v:
                    which = "pumped_t" if "pumped" in norm[i] or "surface" in norm[i] else "placed_t"
                    byname[_prop_name(head[i])][which] = round(v, 3)
            props = [{"name": k, "pumped_t": v.get("pumped_t"), "placed_t": v.get("placed_t")} for k, v in byname.items()]
        if props:
            s["proppants"] = props
        if s:
            out[n] = s
    return out


def kind_of(path, base):
    name = os.path.basename(path)
    return name[len(base) + 1:-4] if name.startswith(base + "-") else name[:-4]


def read_report(files, base):
    """{stage n: {field: value, ..., "tables": [kind, ...]}}: the report's
    tables, the one-row-a-stage summaries first, each filling what the
    tables before it left blank"""
    rank = lambda k: next((j for j, o in enumerate(ORDER) if o in k), len(ORDER))
    out = defaultdict(dict)
    for path in sorted(files, key=lambda p: (rank(kind_of(p, base)), p)):
        k = kind_of(path, base)
        if SKIP.search(k):
            continue
        for n, s in read_table(path).items():
            o = out[n]
            got = [f for f, v in s.items() if o.get(f) is None and v is not None]
            for f in got:
                o[f] = s[f]
            if any(f in RANGES or f == "proppants" for f in got):
                o.setdefault("tables", []).append(k)
    # placed where the report gives only what was pumped, as build_viking does
    for o in out.values():
        if o.get("proppant_t") is None and o.get("proppant_pumped_t") is not None:
            o["proppant_t"] = o["proppant_pumped_t"]
    return {n: o for n, o in out.items() if any(f in RANGES for f in o)}


def report_of(wa_dir):
    """(report base, its table files): the report lab_batch read for the well
    that charted the most stages"""
    best = None
    for d in glob.glob(os.path.join(wa_dir, "*.done")):
        try:
            r = json.load(open(d))
        except ValueError:
            continue
        if r.get("status") == "ok" and (best is None or r.get("stages", 0) > best[0]):
            best = (r.get("stages", 0), d[:-5])
    if not best:
        return None, []
    base = best[1]
    files = [p for p in glob.glob(glob.escape(base) + "-*.csv") if not p.endswith("-seconds.csv")]
    return os.path.basename(base), files


EMPTY = {"breakdown_mpa": None, "isip_mpa": None, "max_pressure_mpa": None, "avg_pressure_mpa": None,
         "min_pressure_mpa": None, "avg_rate_m3_min": None, "frac_gradient_kpa_m": None, "fluid_m3": None,
         "n2_scm": None, "proppant_t": None, "proppant_pumped_t": None, "proppants": []}
DEPTH_M = 10.0          # a table stage within this of a well stage's interval is that stage


def _match(table, stages):
    """{table n: the well's stage}, and how: a table stage that prints a depth
    goes on the well stage whose interval holds it (else the one clearly
    nearest, within DEPTH_M), so long as most of the table's depths land; a
    table stage with no depth goes on the well stage of its number, shifted
    as the depths show the two numberings run, where they agree on that"""
    by_n = {s.get("n"): s for s in stages}
    placed = [s for s in stages if s.get("top_m") is not None]
    hit = {}
    for n, t in table.items():
        x = t.get("top_m")
        if x is None or not placed:
            continue
        inside = [s for s in placed if s["top_m"] - 0.5 <= x <= (s.get("base_m") or s["top_m"]) + 0.5]
        if len(inside) == 1:
            hit[n] = inside[0]
            continue
        near = sorted(placed, key=lambda s: abs(s["top_m"] - x))
        d0 = abs(near[0]["top_m"] - x)
        if d0 <= DEPTH_M and (len(near) == 1 or abs(near[1]["top_m"] - x) > d0 + 1.0):
            hit[n] = near[0]
    with_top = sum(1 for t in table.values() if t.get("top_m") is not None)
    if with_top and len(hit) * 2 < with_top:
        hit = {}                                   # its depths do not land on the well's stages
    shifts = Counter(s.get("n") - n for n, s in hit.items() if s.get("n") is not None)
    k = 0
    if shifts:
        k, c = shifts.most_common(1)[0]
        if c * 10 < len(hit) * 9:
            k = None                               # the numberings do not run together
    used = {id(s) for s in hit.values()}
    match = dict(hit)
    if k is not None:
        for n, t in table.items():
            s = by_n.get(n + k)
            if n not in match and t.get("top_m") is None and s is not None and id(s) not in used:
                match[n] = s
                used.add(id(s))
    how = "depth" if hit and len(match) == len(hit) else "depth and number" if hit else "number"
    return match, how


def attach(out, reads, rep=None):
    """In place in the set OUT: each well lab_batch read into READS (READS/<WA>/)
    gets its report's stage numbers on its stages. -> {wa: stages given numbers}"""
    rep = rep if rep is not None else Counter()
    px_path = os.path.join(out, "pads.json")
    px = json.load(open(px_path))
    rows = {w["wa"]: (p, w) for p in px["pads"] for w in p["wells"]}
    done = {}
    pads = {}
    for wd in sorted(glob.glob(os.path.join(reads, "*"))):
        wa = os.path.basename(wd)
        if not os.path.isdir(wd) or wa not in rows:
            continue
        base, files = report_of(wd)
        if not files:
            rep["wells read with no stage tables"] += 1
            continue
        table = read_report(files, base)
        if not table:
            rep["wells whose tables gave no stage numbers"] += 1
            continue
        p, row = rows[wa]
        if p["id"] not in pads:
            pads[p["id"]] = json.load(open(os.path.join(out, "pads", p["id"] + ".json")))
        prow = next(x for x in pads[p["id"]]["wells"] if x["well"]["wa"] == wa)
        stages = prow.setdefault("stages", [])
        src = "%s %s (%s)" % (SOURCE, base, ", ".join(sorted({k for t in table.values() for k in t.get("tables", [])})))
        if stages:
            match, how = _match(table, stages)
            rep["wells matched by %s" % how] += 1
            rep["report stages not matched to a well stage"] += len(table) - len(match)
        else:
            match, how = {}, "new"
            for n in sorted(table):
                t = table[n]
                if t.get("top_m") is None:
                    rep["report stages with no depth, for a well with no stages (left out)"] += 1
                    continue
                s = dict(EMPTY, n=n, label=str(n), date=t.get("date"), source=src, top_m=t["top_m"],
                         base_m=t.get("base_m", t["top_m"]), start=t.get("date"), end=None)
                stages.append(s)
                match[n] = s
            stages.sort(key=lambda s: s["n"])
            if match:
                rep["wells given their stages from the report"] += 1
        n_filled = 0
        for n, s in match.items():
            t = table[n]
            got = False
            for f in RANGES:
                if s.get(f) is None and t.get(f) is not None:
                    s[f] = t[f]
                    got = True
            if not s.get("proppants") and t.get("proppants"):
                s["proppants"] = t["proppants"]
                got = True
            if s.get("date") is None and t.get("date"):
                s["date"] = t["date"]
            if got:
                s["summary_from"] = src
            n_filled += bool(s.get("summary_from"))
        if not n_filled:
            continue
        if how == "new":
            prow["depth_intervals"] = [dict(d, source=src) for d in BV.depth_intervals(stages)]
        for f in RANGES:
            rep["stages with " + f] += sum(1 for s in match.values() if s.get(f) is not None)
        rep["stages given report numbers"] += n_filled
        prow["well"]["summaries"] = n_filled
        row["summaries"] = n_filled
        if how == "new":
            row["stages"] = len(stages)
            row["depth_intervals"] = len(prow["depth_intervals"])
        wfp = os.path.join(out, "wells", wa + ".json")
        wf = json.load(open(wfp))
        wf["well"]["summaries"] = n_filled
        json.dump(wf, open(wfp, "w"), separators=(",", ":"))
        done[wa] = n_filled
    for pid, pad in pads.items():
        json.dump(pad, open(os.path.join(out, "pads", pid + ".json"), "w"), separators=(",", ":"))
    json.dump(px, open(px_path, "w"), separators=(",", ":"))
    rep["wells given report stage numbers"] = len(done)
    return done


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--reads", required=True, help="lab_batch.py's --out (one folder a well)")
    ap.add_argument("--out", required=True, help="the set, changed in place")
    a = ap.parse_args(argv)
    rep = Counter()
    attach(os.path.expanduser(a.out), os.path.expanduser(a.reads), rep)
    for k, v in sorted(rep.items()):
        print("  %7d  %s" % (v, k), file=sys.stderr)


if __name__ == "__main__":
    main()
