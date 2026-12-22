"""Alberta's horizontal wells, province-wide, for FracView's local set, beside
the Saskatchewan and Duvernay wells already in it.

None of this is public data: it reads files outside the repo and writes to a
folder outside it, which the local server mounts at /data/sk/
(scripts/serve.py --mount). The wells already in the set are not rebuilt:
they are copied as they are.

Reads
  PHA   a Photon Systems ASCII export (.pha) of Alberta's wells, read as
        build_duvernay.py reads its export: WELL lines (licence, UWI, operator,
        KB, TD, TVD, NAD83 UTM zone and the surface and bottom-hole
        coordinates ...), DIR_XYZ (the survey), STAGES (each frac stage's top,
        base and date) and WELTOPS_MD (formation tops by MD). Its CLUSTERS
        and FRACTURES (perforations) are added by --completions; its
        production to date, dates and status to a set built before they were
        read, by --facts.
  SET   the set the wells join (default ~/dev/fracview-sk-dv, the Saskatchewan
        and Duvernay wells), copied, never changed

Writes OUT (default ~/dev/fracview-sk-ab): SET's files with the export's wells
added, and its index.json and pads.json grown by them.

  * A well SET already has (the same UWI) is left as SET has it: the Duvernay
    wells carry LAS logs and treatment curves this export does not.
  * A new well's path comes from its survey, else it is estimated from its
    surface and bottom hole (build_duvernay.estimated_path), marked so.
  * Its id is build_duvernay's (SKAB<licence>), counted on past the ids SET
    has, so a second leg under a licence SET already holds gets -2.
  * A new pad whose centre is within PAD_M of an Alberta pad SET has joins
    that pad, under the pad's own id (links to it still hold); the rest are
    pads of their own, named by their surface location.

Strip logs (--printouts DIR, read_printouts.py's readings of the wells'
WellSight strip-log printouts): each Alberta well in OUT with no log gets
its printouts' curves, rocks and shows, binned along MD as a Saskatchewan
printout's are, matched by UWI, or by licence when one well in OUT holds it.
A well with LAS logs keeps them. OUT is changed in place: its pad files,
well files, pads.json and index.json (the log types, their scales, the rock
list, each pad's count of wells with logs). Run it again after more readings
are in: the wells already given logs are left, the rest are looked at again.

Surveys mended (--mend, with --pha): a well SET had with no survey (drawn
from an estimate), which a later export holds a survey for, is drawn from
that survey, in place in OUT (mend_surveys). Only its path changes.

Several exports (--pha given more than once, or a folder: every .pha below
it) are read as one: each well once, with the longest survey and the most
stages and tops any of them holds (merge_exports). They are read a well at a
time, so a province of exports never sits in memory at once.

Usage:
  python3 web/scripts/build_alberta.py --pha EXPORT.pha [--pha EXPORT2.pha | --pha FOLDER ...] \
      [--set ~/dev/fracview-sk-dv] [--out ~/dev/fracview-sk-ab]
  python3 web/scripts/build_alberta.py --printouts ~/dev/ab-printouts [--out ~/dev/fracview-sk-ab] [--lab LAB] [--redo-printouts]
  python3 web/scripts/build_alberta.py --mend --pha FOLDER [--out ~/dev/fracview-sk-ab]
  python3 web/scripts/build_alberta.py --completions --pha FOLDER [--out ~/dev/fracview-sk-ab]
  python3 web/scripts/build_alberta.py --survey-files FOLDER [--out ~/dev/fracview-sk-ab] [--lab LAB]
  python3 web/scripts/build_alberta.py --las FOLDER [--printouts DIR] [--las-cache DIR] [--out ...] [--lab LAB]
"""
import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_sk                      # noqa: E402
import build_viking as BV            # noqa: E402
import build_duvernay as BD          # noqa: E402
import read_printouts as RP          # noqa: E402

SOURCE = "Photon export (Alberta)"
LABEL = "Alberta"
WHAT = "Alberta's horizontal wells from a province-wide Photon export (private, local only)"
DEFAULTS = {"pha": "", "set": "~/dev/fracview-sk-dv", "out": "~/dev/fracview-sk-ab", "limit": "0",
            "printouts": "", "lab": RP.LAB}


def iter_pha(path):
    """(structs, well) for each well of a Photon export, read a line at a time:
    each well as build_viking.parse_pha gives it (its WELL fields by name and
    "_sec" {section: rows}), without holding the file (a 300 MB export, read
    whole, takes several GB)"""
    split = lambda t: t.split() if '"' not in t and "'" not in t and "\\" not in t else BV.shlex.split(t)
    structs, cur, fields = {}, None, None
    with open(path, errors="replace", newline="") as f:
        lines = (ln.rstrip("\r\n") for ln in f)
        for line in lines:
            m = re.match(r"struct\s+(\w+)(\[\s*N\s*\])?\s*\{", line)
            if m and cur is None:
                fields = []
                for ln in lines:
                    if ln.startswith("}"):
                        break
                    if ln.strip():
                        fields.append(ln.strip())
                structs[m.group(1)] = fields
                continue
            if line.startswith("WELL "):
                if "WELL" not in structs:
                    raise ValueError("%s: not a Photon export (no struct WELL)" % path)
                if cur is not None:
                    yield structs, cur
                cur = dict(zip(structs["WELL"], split(line[5:])))
                cur["_sec"] = {}
                continue
            m = re.match(r"^([A-Z_]+)\s+(\d+)\s*$", line)
            if m and m.group(1) in structs and cur is not None:
                n = int(m.group(2))
                cur["_sec"][m.group(1)] = [split(next(lines, "")) for _ in range(n)]
    if cur is not None:
        yield structs, cur


# the export fields that read as missing when 0 (an export writes 0 for a TD it lacks)
ZERO_IS_BLANK = {"TD", "TVD", "KB", "GRD", "UTMX", "UTMY", "BottomUTMX", "BottomUTMY", "TopUTMX", "TopUTMY"}
SECTIONS = ("DIR_XYZ", "STAGES", "WELTOPS_MD")


def _blank(k, v):
    return v is None or not str(v).strip() or (k in ZERO_IS_BLANK and not BV.num(v))


def pha_files(paths):
    """the .pha files named, and those below any folder named"""
    out = []
    for p in paths:
        p = os.path.expanduser(p)
        if os.path.isdir(p):
            for dirpath, _dirs, files in os.walk(p):
                out += [os.path.join(dirpath, f) for f in files if f.lower().endswith(".pha")]
        else:
            out.append(p)
    return sorted(set(out))


def merge_exports(paths, rep, want=None):
    """every Alberta well in the exports at PATHS (only those whose UWI keys
    are in WANT, when it is given), once each (by UWI), with the most the
    exports hold between them, read a well at a time (two passes):

      * its survey from the export whose survey of it has the most stations,
        its stages and its formation tops from the export with the most of
        each (on a tie, the newest export, by file time)
      * its fields (location, KB, TD ...) from its survey's export, so the
        survey's offsets keep the surface they were made from; a field that
        export leaves blank (or 0, for a depth or coordinate) from the newest
        export that has it
      * a well in another province is left out"""
    order = sorted(paths, key=lambda p: (os.path.getmtime(p), p))       # oldest first: a newer one wins a tie
    rank = {p: i for i, p in enumerate(order)}
    best, seen = {}, Counter()
    for p in order:
        for _st, w in iter_pha(p):
            if (w.get("PROVINCE") or "AB").strip().upper() != "AB":
                rep["wells of another province (left out)"] += 1
                continue
            u = BV.uwi_key(w.get("WELLID"))
            if not u or (want is not None and u not in want):
                continue
            seen[u] += 1
            b = best.setdefault(u, {"last": p})
            b["last"] = p
            for sec in SECTIONS:
                n = len(w["_sec"].get(sec) or [])
                if n and (sec not in b or n >= b[sec][0]):
                    b[sec] = (n, p)
    rep["exports read"] = len(order)
    rep["Alberta wells in more than one export"] = sum(1 for n in seen.values() if n > 1)
    base = {u: (b["DIR_XYZ"][1] if "DIR_XYZ" in b else b["last"]) for u, b in best.items()}
    merged, fill = {}, defaultdict(dict)
    for p in order:
        for _st, w in iter_pha(p):
            if (w.get("PROVINCE") or "AB").strip().upper() != "AB":
                continue
            u = BV.uwi_key(w.get("WELLID"))
            if u not in best:
                continue
            b = best[u]
            fields = {k: v for k, v in w.items() if k != "_sec"}
            fill[u].update({k: v for k, v in fields.items() if not _blank(k, v)})
            m = merged.setdefault(u, {"_sec": {}})
            if base[u] == p:
                m.update(fields)
                m["_from"] = os.path.basename(p)
            for sec in SECTIONS:
                if sec in b and b[sec][1] == p and sec not in m["_sec"]:
                    rows = w["_sec"].get(sec) or []
                    if sec == "DIR_XYZ":
                        # numbers, not strings: a province of surveys held at once
                        rows = [(None, None) + tuple(BV.num(v) for v in r[2:7]) for r in rows if len(r) >= 7]
                    m["_sec"][sec] = rows
                    if p != base[u]:
                        rep["wells given their %s from another export than their fields" % sec] += 1
    out = []
    for u in sorted(merged):
        m = merged[u]
        for k, v in fill[u].items():
            if _blank(k, m.get(k)):
                m[k] = v
        out.append(m)
    rep["Alberta wells from the exports"] = len(out)
    return out


# ---------------------------------------------------------------- surveys checked

# A survey whose last station is this far from the bottom hole the export gives
# is set aside. On the province export, every one of the 44 that were (out of
# 19,643) had the export's bottom hole inside the LSD its UWI names and the
# survey's end outside it: another well's survey, or a survey cut short.
SURVEY_BH_MAX_M = 500.0
# a survey whose columns are shifted one place (its inclination column holds
# azimuths, its azimuth column measured depths) is read that way only when its
# stations then end this close to the export's bottom hole. On the province
# exports all 27 such surveys ended 1-7 m from it.
SHIFTED_BH_MAX_M = 100.0


def _survey_rows(p):
    out = []
    for r in p["_sec"].get("DIR_XYZ") or []:
        if len(r) >= 7:
            v = [BV.num(x) for x in r[2:7]]
            if None not in v:
                out.append(v)                   # x, y, z (TVD), inclination, azimuth
    return out


def _profile_path(p, md, inc, tvd):
    """a survey with no azimuths: its own measured depths, inclinations and
    TVDs, the hole laid along the bearing from the surface to the export's
    bottom hole and stretched to reach it; build_viking.pha_trajectory's
    (traj, lat0, lon0, lats, lons), or None"""
    zone = int(BV.num(p.get("UTMZONE")) or 11)
    e0, n0, eb, nb = (BV.num(p.get(k)) for k in ("UTMX", "UTMY", "BottomUTMX", "BottomUTMY"))
    if None in (e0, n0, eb, nb) or any(b < a for a, b in zip(md, md[1:])):
        return None
    h = [0.0]
    for j in range(1, len(md)):
        i1, i2 = math.radians(inc[j - 1]), math.radians(inc[j])
        dl = abs(i2 - i1)
        rf = 1.0 if dl < 1e-7 else (2 / dl) * math.tan(dl / 2)
        h.append(h[-1] + (md[j] - md[j - 1]) / 2 * (math.sin(i1) + math.sin(i2)) * rf)
    reach = math.hypot(eb - e0, nb - n0)
    if h[-1] < 50 or reach < 50 or not 0.5 <= reach / h[-1] <= 2.0:
        return None
    k, az = reach / h[-1], math.atan2(eb - e0, nb - n0)
    lat0, lon0 = BV.utm_to_latlon(e0, n0, zone)
    cosl = math.cos(math.radians(lat0))
    traj, lats, lons = [], [], []
    for j in range(len(md)):
        la, lo = BV.utm_to_latlon(e0 + h[j] * k * math.sin(az), n0 + h[j] * k * math.cos(az), zone)
        traj.append((md[j], tvd[j], (la - lat0) * 111320, (lo - lon0) * 111320 * cosl, inc[j], math.degrees(az) % 360))
        lats.append(la)
        lons.append(lo)
    return traj, lat0, lon0, lats, lons


def _to_utm(lat, lon, zone, e, n):
    """the UTM point build_viking.utm_to_latlon puts at LAT, LON, from a guess
    E, N (a few Newton steps on that function, so the two agree exactly)"""
    for _ in range(4):
        la, lo = BV.utm_to_latlon(e, n, zone)
        la_e, lo_e = BV.utm_to_latlon(e + 1.0, n, zone)
        la_n, lo_n = BV.utm_to_latlon(e, n + 1.0, zone)
        a, b, c, d = la_e - la, la_n - la, lo_e - lo, lo_n - lo
        det = a * d - b * c
        if not det:
            break
        dla, dlo = lat - la, lon - lo
        e, n = e + (d * dla - b * dlo) / det, n + (a * dlo - c * dla) / det
    return e, n


def _shifted_survey(p, v):
    """a survey whose columns are shifted one place: the inclination column
    holds azimuths (true north) and the azimuth column measured depths, the
    TVDs where they belong (the X/Y the export worked out go nowhere). Its
    stations as (x, y, z, inc, az) rows, x/y their UTM offsets from the
    surface, inclinations worked out from the TVD and MD between stations;
    None when the column reads as inclinations (they fit the TVDs), or the
    stations so read do not end within SHIFTED_BH_MAX_M of the bottom hole"""
    zone = int(BV.num(p.get("UTMZONE")) or 11)
    e0, n0, eb, nb = (BV.num(p.get(k)) for k in ("UTMX", "UTMY", "BottomUTMX", "BottomUTMY"))
    if None in (e0, n0, eb, nb):
        return None
    md, tvd, az = [r[4] for r in v], [r[2] for r in v], [r[3] % 360 for r in v]
    if any(b < a for a, b in zip(md, md[1:])) or md[-1] - md[0] < 50:
        return None
    seg = [(md[j] - md[j - 1], tvd[j] - tvd[j - 1], j) for j in range(1, len(md)) if md[j] - md[j - 1] > 1.0]
    if not seg:
        return None
    # read as inclinations, the column would have the hole drop cos(inc) a
    # metre all the way down, and hold nothing over 120 degrees (a lateral
    # heading east fits along its length: its upper stations do not)
    misfit = sorted(abs(dt / dm - math.cos(math.radians((v[j - 1][3] + v[j][3]) / 2))) for dm, dt, j in seg)
    if max(r[3] for r in v) <= 120.0 and misfit[int(len(misfit) * 0.9)] <= 0.1:
        return None
    lat0, lon0 = BV.utm_to_latlon(e0, n0, zone)
    k = math.cos(math.radians(lat0))
    ns = ew = 0.0
    inc = [0.0] * len(md)
    pos = [(0.0, 0.0)]
    for j in range(1, len(md)):
        dm = md[j] - md[j - 1]
        if dm > 1e-6:
            inc[j] = math.degrees(math.acos(max(-1.0, min(1.0, (tvd[j] - tvd[j - 1]) / dm))))
            a1, a2 = math.radians(az[j - 1]), math.radians(az[j])
            a = math.atan2(math.sin(a1) + math.sin(a2), math.cos(a1) + math.cos(a2))
            h = dm * math.sin(math.radians(inc[j]))
            ns, ew = ns + h * math.cos(a), ew + h * math.sin(a)
        else:
            inc[j] = inc[j - 1]
        pos.append((ns, ew))
    rows = []
    for j, (dn, de) in enumerate(pos):
        e, n = _to_utm(lat0 + dn / 111320, lon0 + de / (111320 * k), zone, e0 + de, n0 + dn)
        rows.append((e - e0, n - n0, tvd[j], inc[j], az[j]))
    if math.hypot(e0 + rows[-1][0] - eb, n0 + rows[-1][1] - nb) > SHIFTED_BH_MAX_M:
        return None
    return rows


def check_survey(p, rep):
    """a survey the export holds that cannot be the well's is not drawn as it:
      * no azimuths (the export's azimuth column holds measured depths, over
        360): if its stations' positions still reach the bottom hole they are
        kept, with azimuths worked out from them (drawn as a survey); if its
        columns are shifted (_shifted_survey: azimuths in the inclination
        column) and so read reach it, drawn as a survey; else its depths and
        inclinations, laid toward the bottom hole
      * its end more than SURVEY_BH_MAX_M from the export's bottom hole: set
        aside, the path estimated from the surface and bottom hole
    Both are marked estimated, saying why (well.path_from)."""
    v = _survey_rows(p)
    if len(v) < 2:
        return
    e0, n0, eb, nb = (BV.num(p.get(k)) for k in ("UTMX", "UTMY", "BottomUTMX", "BottomUTMY"))
    if max(r[4] for r in v) > 360.5 and None not in (e0, n0, eb, nb) and math.hypot(eb - e0, nb - n0) >= 1 \
            and math.hypot(e0 + v[-1][0] - eb, n0 + v[-1][1] - nb) <= SURVEY_BH_MAX_M:
        # the azimuth column holds depths, but the stations' positions reach
        # the bottom hole: they are the survey's, and give its azimuths
        rows, az = [], 0.0
        for j, r in enumerate(v):
            a, b = (r, v[j + 1]) if j + 1 < len(v) else (v[j - 1], r)
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 0.01:
                az = math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360
            rows.append((None, None, r[0], r[1], r[2], r[3], az))
        p["_sec"]["DIR_XYZ"] = rows
        rep["surveys with no azimuths whose stations reach the bottom hole: azimuths from their positions"] += 1
        return
    if max(r[4] for r in v) > 360.5:
        rows = _shifted_survey(p, v)
        if rows:
            p["_sec"]["DIR_XYZ"] = [(None, None) + r for r in rows]
            rep["surveys with shifted columns (azimuths, then MD): read so, inclinations from MD and TVD"] += 1
            return
        p["_sec"]["DIR_XYZ"] = []
        p["_estimated"] = True
        got = _profile_path(p, [r[4] for r in v], [r[3] for r in v], [r[2] for r in v])
        if got:
            p["_traj"] = got
            p["_path_from"] = ("its survey's depths and inclinations, laid toward the export's bottom hole "
                               "(the export gives the survey no azimuths)")
            rep["surveys with no azimuths: drawn from their depths and inclinations toward the bottom hole"] += 1
        else:
            p["_path_from"] = ("estimated from the export's surface and bottom-hole locations and its TD and TVD "
                               "(its survey has no azimuths)")
            rep["surveys with no azimuths: path estimated"] += 1
        return
    if None in (e0, n0, eb, nb) or math.hypot(eb - e0, nb - n0) < 1:
        return
    miss = math.hypot(e0 + v[-1][0] - eb, n0 + v[-1][1] - nb)
    if miss > SURVEY_BH_MAX_M:
        p["_sec"]["DIR_XYZ"] = []
        p["_path_from"] = ("estimated from the export's surface and bottom-hole locations and its TD and TVD: "
                           "its survey ends %d m from that bottom hole, so it was set aside" % round(miss))
        rep["surveys ending over %d m from the export's bottom hole (set aside, path estimated)" % SURVEY_BH_MAX_M] += 1


def set_wells(set_dir):
    """(UWI keys, well ids) of the wells SET has"""
    uwis, was = set(), set()
    for p in json.load(open(os.path.join(set_dir, "pads.json")))["pads"]:
        for w in p["wells"]:
            was.add(w["wa"])
            if w.get("uwi"):
                uwis.add(BV.uwi_key(w["uwi"]))
    return uwis, was


def new_only(pha, have, rep):
    """the export's wells SET does not have"""
    out = []
    for p in pha:
        if BV.uwi_key(p.get("WELLID")) in have:
            rep["wells the set already has (kept as it has them)"] += 1
        else:
            out.append(p)
    return out


# A survey is laid from the export's own surface; one whose surface is further
# than this from where OUT has the well is not put under it.
MEND_SURFACE_MAX_M = 50.0


def mend_surveys(out, paths, rep):
    """In place: an Alberta well OUT draws from an estimate whose survey the
    exports at PATHS hold (the one merge_exports picks, if check_survey keeps
    it) is drawn from that survey. These are wells SET had with no survey
    when it was built (new_only leaves SET's wells as they are) that a later
    export has one for. Only the path changes: the trajectory (pad file), the
    depths it gives and the path note (pad and well files), and the plan path,
    station count and estimate mark (pads.json). Logs, stages and everything
    else are left. Run it again: a well drawn from its survey is not looked at."""
    px_path = os.path.join(out, "pads.json")
    px = json.load(open(px_path))
    est = {}
    for pad in px["pads"]:
        for row in pad["wells"]:
            if row.get("prov") == "AB" and row.get("est") and row.get("uwi"):
                est[BV.uwi_key(row["uwi"])] = (pad, row)
    rep["Alberta wells drawn from an estimate"] = len(est)
    got = {}
    for p in merge_exports(paths, Counter(), want=set(est)):
        check_survey(p, rep)
        t = None if p.get("_estimated") or len(_survey_rows(p)) < 2 else BV.pha_trajectory(p)
        if t:
            got[BV.uwi_key(p.get("WELLID"))] = t
    by_pad = defaultdict(dict)
    for u, t in got.items():
        pad, row = est[u]
        traj, lat0, lon0, _lats, _lons = t
        if _near({"lat": row["lat"], "lon": row["lon"]}, {"lat": lat0, "lon": lon0}) > MEND_SURFACE_MAX_M:
            rep["surveys from a surface over %d m from the well's (left estimated)" % MEND_SURFACE_MAX_M] += 1
            continue
        by_pad[pad["id"]][row["wa"]] = (row, t, "survey (Photon export)")
    _set_paths(out, px, by_pad, rep)


def _set_paths(out, px, by_pad, rep):
    """{pad id: {wa: (pads.json row, (traj, lat0, lon0, lats, lons), path note)}}:
    each well drawn from its survey, in place (pad file, well file, and the
    row of pads.json PX, which is written)"""
    px_path = os.path.join(out, "pads.json")
    for pid, wells in by_pad.items():
        pf = os.path.join(out, "pads", pid + ".json")
        opad = json.load(open(pf))
        for w in opad["wells"]:
            wa = w["well"].get("wa")
            if wa not in wells:
                continue
            row, (traj, _lat0, _lon0, lats, lons), how = wells[wa]
            w["trajectory"] = BV.trajectory_dict(traj, lats, lons)
            heel = build_sk.heel_of(traj)
            fix = {"td_m": round(max(w["well"].get("td_m") or 0, traj[-1][0]), 1),
                   "tvd_m": round(max(t[1] for t in traj), 1),
                   "lateral_m": round(traj[-1][0] - heel) if heel is not None else 0,
                   "heel_md": round(heel, 1) if heel is not None else None,
                   "vertical": heel is None,
                   "path_from": how, "path_estimated": False}
            w["well"].update(fix)
            wf_path = os.path.join(out, "wells", wa + ".json")
            wf = json.load(open(wf_path))
            wf["well"].update(fix)
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
            n = len(w["trajectory"]["md"])
            idx = sorted(set([0, n - 1] + [int(i * (n - 1) / 23) for i in range(24)]))
            row.update(td=fix["td_m"], tvd=fix["tvd_m"], lateral=fix["lateral_m"], stations=n, est=0,
                       path=[[w["trajectory"]["lon"][i], w["trajectory"]["lat"][i]] for i in idx])
            rep["wells now drawn from their survey"] += 1
        json.dump(opad, open(pf, "w"), separators=(",", ":"))
    json.dump(px, open(px_path, "w"), separators=(",", ":"))


# ---------------------------------------------------------------- survey reports

SURVEY_FILE_MAX_M = 500.0    # a survey ending farther than this from the well's bottom hole is another well's
SURVEY_CHECK_MAX_M = 0.5     # a report whose own TVDs our minimum curvature misses by more than this was misread
_NUMBER = re.compile(r"^-?\d[\d,]*\.\d+$")


def compass_stations(path):
    """A COMPASS directional survey report's stations, read by where its
    numbers sit, for the reports whose station rows print a little out of
    line (the azimuth or the rates a few points below the MD), which the
    survey tool does not take as a table. A page's columns are the clusters
    of its numbers' centres: MD, Inc, Azi, TVD, Sub Sea, +N/-S, +E/-W, VS,
    Build, Turn and Dogleg, left to right; a station is an MD and the
    numbers in the other columns from 1 point above to 6 below its top.
    -> [{md, inc, azi, tvd, ns, ew}] in MD order, or []"""
    import fitz
    out = []
    for pg in fitz.open(path):
        nums = [((w[0] + w[2]) / 2, w[1], float(w[4].replace(",", ""))) for w in pg.get_text("words")
                if _NUMBER.match(w[4])]
        if len(nums) < 40:
            continue
        xs = sorted(n[0] for n in nums)
        groups, cur = [], [xs[0]]
        for x in xs[1:]:
            if x - cur[-1] > 12:
                groups.append(cur)
                cur = [x]
            else:
                cur.append(x)
        groups.append(cur)
        groups = [g for g in groups if len(g) >= 5]
        if len(groups) != 11:
            continue
        cols = [sorted(g)[len(g) // 2] for g in groups]
        col = lambda x: min(range(11), key=lambda j: abs(x - cols[j]))
        for a in sorted((n for n in nums if col(n[0]) == 0), key=lambda n: n[1]):
            v = {0: a[2]}
            for n in nums:
                j = col(n[0])
                if j and abs(n[0] - cols[j]) < 10 and -1.0 <= n[1] - a[1] <= 6.0:
                    v.setdefault(j, n[2])
            if all(k in v for k in (1, 2, 3)):
                out.append({"md": v[0], "inc": v[1], "azi": v[2], "tvd": v[3], "ns": v.get(5), "ew": v.get(6)})
    seen, st = set(), []
    for x in sorted(out, key=lambda x: x["md"]):
        if x["md"] not in seen:
            seen.add(x["md"])
            st.append(x)
    return st


def read_survey_file(path):
    """a survey report or table (the Lab's survey tool; a COMPASS report it
    does not take, by compass_stations) -> the survey tool's result (its
    "stations": md, inc, azi, tvd, ns, ew by minimum curvature, true north
    from the surface; "check": how far the report's own TVDs differ), or None"""
    import survey_tool as ST
    try:
        return ST.read(open(path, "rb").read(), os.path.basename(path))
    except Exception:  # noqa: BLE001 - a file the tool cannot read is passed over
        pass
    if path.lower().endswith(".pdf"):
        st = compass_stations(path)
        if len(st) >= 2:
            return ST._finish([dict(x) for x in st], {}, path, None, None, "pdf", [])
    return None


def survey_files_of(folder):
    """{licence or UWI key: [path]} for the survey tables and reports (.csv,
    .pdf) below FOLDER, by the licence (7 digits after DS_ or WL_) or the UWI
    (16 characters) its file name carries, else its folder's name (a folder
    named for one well can hold another well's report: its own name says so)"""
    def keys(name):
        out = []
        m = re.search(r"(?:DS|WL)_(\d{7})_", name)
        if m:
            out.append("L" + BV.lic_key(m.group(1)))
        m = re.match(r"^([0-9A-Z]{16})", name.upper())
        if m:
            out.append("U" + BV.uwi_key(m.group(1)))
        return out
    out = defaultdict(set)
    for dirpath, _dirs, files in os.walk(folder):
        for fn in files:
            if fn.lower().endswith((".csv", ".pdf")):
                for k in keys(fn) or keys(os.path.basename(dirpath)):
                    out[k].add(os.path.join(dirpath, fn))
    return out


def add_survey_files(out, folder, rep):
    """In place: each Alberta well OUT draws from an estimate that a survey
    report or table below FOLDER is for (by its licence or UWI) is drawn
    from that survey: the one that ends nearest the well's bottom hole (the
    end of its estimated path), within SURVEY_FILE_MAX_M, among those read
    whose own TVDs agree with minimum curvature. A survey's offsets are true
    north from the well's surface location, as the reports give them."""
    px = json.load(open(os.path.join(out, "pads.json")))
    files = survey_files_of(folder)
    by_pad = defaultdict(dict)
    for pad in px["pads"]:
        for row in pad["wells"]:
            if row.get("prov") != "AB" or not row.get("est"):
                continue
            paths = set(files.get("L" + _licence_of(row["wa"]), ())) | set(files.get("U" + BV.uwi_key(row.get("uwi")), ()))
            if not paths:
                continue
            rep["estimated wells with survey files"] += 1
            pf = json.load(open(os.path.join(out, "pads", pad["id"] + ".json")))
            cw = next(w for w in pf["wells"] if w["well"].get("wa") == row["wa"])
            t = cw.get("trajectory") or {}
            if not t.get("ns"):
                continue
            bh = (t["ns"][-1], t["ew"][-1])
            best = None
            for p in sorted(paths):
                s = read_survey_file(p)
                st = (s or {}).get("stations") or []
                if len(st) < 2:
                    continue
                chk = s.get("check") or {}
                if chk.get("tvd_max") is not None and chk["tvd_max"] > SURVEY_CHECK_MAX_M:
                    rep["survey files whose own TVDs disagree (misread, passed over)"] += 1
                    continue
                miss = math.hypot(st[-1]["ns"] - bh[0], st[-1]["ew"] - bh[1])
                if best is None or miss < best[0]:
                    best = (miss, p, st)
            if best is None or best[0] > SURVEY_FILE_MAX_M:
                rep["estimated wells whose survey files end far from their bottom hole (left estimated)"] += 1
                continue
            miss, p, st = best
            lat0, lon0 = row["lat"], row["lon"]
            k = math.cos(math.radians(lat0))
            traj = [(x["md"], x["tvd"], x["ns"], x["ew"], x["inc"], x["azi"] % 360) for x in st]
            lats = [lat0 + x["ns"] / 111320 for x in st]
            lons = [lon0 + x["ew"] / (111320 * k) for x in st]
            by_pad[pad["id"]][row["wa"]] = (row, (traj, lat0, lon0, lats, lons),
                                            "survey report (%s)" % os.path.basename(p))
            rep["survey ends this far from the export's bottom hole, m (largest)"] = max(
                rep["survey ends this far from the export's bottom hole, m (largest)"], round(miss))
    _set_paths(out, px, by_pad, rep)


# ---------------------------------------------------------------- perforations

COMPLETIONS = ("CLUSTERS", "FRACTURES")
PERF_PAST_TD_M = 50.0      # a perforation deeper than the well's TD by more than this is another well's


def _depth(v):
    """an export's depth, or None (-999.25 and the like: none)"""
    x = BV.num(v)
    return None if x is None or x <= -999 else x


def completions_of(paths, want):
    """{UWI key: {"CLUSTERS": [row], "FRACTURES": [row]}} for the Alberta wells
    WANT names, each row by its struct's field names; each section from the
    export holding the most rows of it for the well (the newest on a tie),
    read a well at a time"""
    best = {}
    for p in sorted(paths, key=lambda q: (os.path.getmtime(q), q)):
        for st, w in iter_pha(p):
            if (w.get("PROVINCE") or "AB").strip().upper() != "AB":
                continue
            u = BV.uwi_key(w.get("WELLID"))
            if u not in want:
                continue
            for sec in COMPLETIONS:
                rows = w["_sec"].get(sec) or []
                if rows and sec in st and len(rows) >= len(best.get(u, {}).get(sec, ())):
                    best.setdefault(u, {})[sec] = [dict(zip(st[sec], r)) for r in rows]
    return best


def _clusters(rows, td, rep):
    out = []
    for r in rows:
        a, b = _depth(r.get("TOP")), _depth(r.get("BOT"))
        if a is None:
            continue
        b = a if b is None else b
        a, b = min(a, b), max(a, b)
        if td and b > td + PERF_PAST_TD_M:
            rep["perforations deeper than their well's TD (left out)"] += 1
            continue
        n, spm, shots = BV.num(r.get("STAGENUMB")), BV.num(r.get("NSHOTSM")), BV.num(r.get("NSHOTSC"))
        out.append({"top": round(a, 2), "base": round(b, 2),
                    "stage": int(n) if n is not None and n > 0 else None,
                    "stage_name": (r.get("STAGENAME") or "").strip() or None,
                    "cluster": int(BV.num(r.get("CLUSTER")) or 0) or None,
                    "spm": spm if spm is not None and spm > 0 else None,
                    "shots": shots if shots is not None and shots > 0 else None})
    return sorted(out, key=lambda c: (c["top"], c["base"]))


def _perfs(rows, td, rep):
    out = []
    for r in rows:
        a, b = _depth(r.get("TOP")), _depth(r.get("BOT"))
        if a is None:
            continue
        b = a if b is None else b
        a, b = min(a, b), max(a, b)
        if td and b > td + PERF_PAST_TD_M:
            rep["perforations deeper than their well's TD (left out)"] += 1
            continue
        out.append({"top": round(a, 2), "base": round(b, 2), "type": (r.get("TYPE") or "").strip() or None,
                    "date": (r.get("DATE") or "").strip() or None})
    return sorted(out, key=lambda c: (c["top"], c["base"]))


def _stage_of(c, stages):
    """the stage a cluster is in: the one whose interval holds its middle, else
    the one numbered as its row says, when that one is within 100 m of it"""
    mid = (c["top"] + c["base"]) / 2
    for s in stages:
        a, b = s.get("top_m"), s.get("base_m")
        if a is None:
            continue
        b = a if b is None else b
        if min(a, b) - 0.5 <= mid <= max(a, b) + 0.5:
            return s
    if c["stage"] is not None:
        for s in stages:
            if s.get("n") == c["stage"] and s.get("top_m") is not None and abs(s["top_m"] - mid) <= 100:
                return s
    return None


def add_completions(out, paths, rep):
    """In place: each Alberta well in OUT the exports at PATHS hold
    perforations for gets them: its perforation clusters (CLUSTERS: each
    one's depths, stage, shots a metre and shots) and its perforated intervals
    (FRACTURES: depths, type, date) in its well file, how many of each on its
    pad-file row, and each of its stages the number of clusters in it and
    their shots. Run it again: the same rows are written again."""
    px = json.load(open(os.path.join(out, "pads.json")))
    where = {}
    for pad in px["pads"]:
        for row in pad["wells"]:
            if row.get("prov") == "AB" and row.get("uwi"):
                where[BV.uwi_key(row["uwi"])] = (pad["id"], row["wa"])
    got = completions_of(paths, set(where))
    rep["Alberta wells the exports hold perforations for"] = len(got)
    by_pad = defaultdict(dict)
    for u, secs in got.items():
        pid, wa = where[u]
        by_pad[pid][wa] = secs
    for pid, wells in by_pad.items():
        pf = os.path.join(out, "pads", pid + ".json")
        pad = json.load(open(pf))
        for cw in pad["wells"]:
            wa = cw["well"].get("wa")
            if wa not in wells:
                continue
            td = cw["well"].get("td_m")
            cl = _clusters(wells[wa].get("CLUSTERS") or [], td, rep)
            pe = _perfs(wells[wa].get("FRACTURES") or [], td, rep)
            stages = cw.get("stages") or []
            for s in stages:
                s.pop("clusters", None)
                s.pop("shots", None)
            for c in cl:
                s = _stage_of(c, stages)
                if s is None:
                    rep["clusters in none of their well's stages"] += 1
                    continue
                s["clusters"] = s.get("clusters", 0) + 1
                if c["shots"] is not None:
                    s["shots"] = round(s.get("shots", 0) + c["shots"], 1)
            cw["well"].update(clusters=len(cl), perfs=len(pe))
            wf_path = os.path.join(out, "wells", wa + ".json")
            wf = json.load(open(wf_path))
            wf["well"].update(clusters=len(cl), perfs=len(pe))
            wf["clusters"], wf["perfs"] = cl, pe
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
            rep["wells given perforation clusters"] += bool(cl)
            rep["wells given perforated intervals"] += bool(pe)
            rep["perforation clusters"] += len(cl)
            rep["perforated intervals"] += len(pe)
        json.dump(pad, open(pf, "w"), separators=(",", ":"))


# what --facts takes from the exports, each from the newest export that has
# it: production to date grows from one export to the next, and a well's
# status changes (its fluid and status date with it)
FACT_FIELDS = ("CUM_OIL_VOL", "CUM_GAS_VOL", "CUM_WAT_VOL", "LICDATE", "PRODDATE", "PROJFORMATION",
               "COMPLETIONCOMPANY", "POOL")
STATUS_FIELDS = ("STATUS", "WELLFLUID", "STATDATE")
FACT_KEYS = ("cum_oil_m3", "cum_gas_e3m3", "cum_water_m3", "licensed", "on_production", "status_date",
             "licensed_for", "completion_company")


def facts_of(paths, want):
    """{UWI key: fields} for the Alberta wells whose keys are in WANT: each of
    FACT_FIELDS from the newest export (by file time) that has it (a 0 for a
    volume is no volume), STATUS_FIELDS together from the newest that has a
    status"""
    got = defaultdict(dict)
    for p in sorted(paths, key=lambda p: (os.path.getmtime(p), p)):
        for _st, w in iter_pha(p):
            if (w.get("PROVINCE") or "AB").strip().upper() != "AB":
                continue
            u = BV.uwi_key(w.get("WELLID"))
            if u not in want:
                continue
            g = got[u]
            for k in FACT_FIELDS:
                v = (w.get(k) or "").strip()
                if v and (not k.startswith("CUM_") or BV.num(v)):
                    g[k] = v
            if (w.get("STATUS") or "").strip():
                g.update({k: (w.get(k) or "").strip() for k in STATUS_FIELDS})
    return got


def add_facts(out, paths, rep):
    """In place: each Alberta well in OUT the exports at PATHS hold gets their
    facts (BD.export_facts: production to date, the dates it was licensed,
    went on production and was given its status, the formation it was
    licensed for, who completed it) in its well file and its pad file, its
    status and fluid as the newest export gives them, and its pool if it has
    none. Facts no export holds any longer are taken off. Run it again: the
    same facts are written again."""
    px = json.load(open(os.path.join(out, "pads.json")))
    where = defaultdict(list)
    for pad in px["pads"]:
        for row in pad["wells"]:
            if row.get("prov") == "AB" and row.get("uwi"):
                where[BV.uwi_key(row["uwi"])].append((pad["id"], row["wa"]))
    got = facts_of(paths, set(where))
    rep["Alberta wells the exports hold"] = len(got)

    def mend(w, f):
        new = dict(w)
        for k in FACT_KEYS:
            new.pop(k, None)
        new.update(BD.export_facts(f))
        if f.get("STATUS"):
            new["status"], new["fluid"] = f["STATUS"], f.get("WELLFLUID") or ""
        if f.get("POOL") and not (w.get("pool") or "").strip():
            new["pool"] = f["POOL"]
        return new

    by_pad = defaultdict(dict)
    for u, f in got.items():
        for pid, wa in where[u]:
            by_pad[pid][wa] = f
    for pid, wells in sorted(by_pad.items()):
        pf = os.path.join(out, "pads", pid + ".json")
        pad = json.load(open(pf))
        changed = False
        for cw in pad["wells"]:
            wa = cw["well"].get("wa")
            if wa not in wells:
                continue
            new = mend(cw["well"], wells[wa])
            if new == cw["well"]:
                continue
            for k in ("status", "fluid", "pool"):
                rep["wells given a new " + k] += new.get(k) != cw["well"].get(k)
            cw["well"], changed = new, True
            wf_path = os.path.join(out, "wells", wa + ".json")
            wf = json.load(open(wf_path))
            wf["well"] = mend(wf["well"], wells[wa])
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
            rep["wells whose facts changed"] += 1
        if changed:
            json.dump(pad, open(pf, "w"), separators=(",", ":"))
    for k, label in (("cum_oil_m3", "oil"), ("cum_gas_e3m3", "gas"), ("cum_water_m3", "water")):
        rep["Alberta wells with %s to date" % label] = sum(1 for f in got.values() if k in BD.export_facts(f))


def add_aer_wells(out, path, rep):
    """In place: each Alberta well in OUT with no pool (or no field) gets the
    one the AER's well list at PATH (its Well Infrastructure CSV: a row per
    well, by UWI) gives it, in its well file and its pad file. A confidential
    pool ("***") is no pool. Nothing else is changed. Run it again: nothing
    changes."""
    px = json.load(open(os.path.join(out, "pads.json")))
    where = defaultdict(list)
    for pad in px["pads"]:
        for row in pad["wells"]:
            if row.get("prov") == "AB" and row.get("uwi"):
                where[BV.uwi_key(row["uwi"])].append((pad["id"], row["wa"]))
    aer = {}
    with open(path, errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            u = BV.uwi_key(r.get("WellIdentifier") or "")
            if u not in where:
                continue
            g = aer.setdefault(u, {})
            for k, col in (("pool", "PoolDepositName"), ("field", "FieldName")):
                v = (r.get(col) or "").strip()
                if v and not v.startswith("*"):
                    g.setdefault(k, v)
    rep["Alberta wells on the AER's list"] = len(aer)

    def mend(w, g):
        return dict(w, **{k: v for k, v in g.items() if not (w.get(k) or "").strip()})

    by_pad = defaultdict(dict)
    for u, g in aer.items():
        for pid, wa in where[u]:
            by_pad[pid][wa] = g
    for pid, wells in sorted(by_pad.items()):
        pf = os.path.join(out, "pads", pid + ".json")
        pad = json.load(open(pf))
        changed = False
        for cw in pad["wells"]:
            wa = cw["well"].get("wa")
            if wa not in wells or mend(cw["well"], wells[wa]) == cw["well"]:
                continue
            for k in ("pool", "field"):
                rep["wells given the AER's " + k] += not (cw["well"].get(k) or "").strip() and k in wells[wa]
            cw["well"], changed = mend(cw["well"], wells[wa]), True
            wf_path = os.path.join(out, "wells", wa + ".json")
            wf = json.load(open(wf_path))
            wf["well"] = mend(wf["well"], wells[wa])
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
        if changed:
            json.dump(pad, open(pf, "w"), separators=(",", ":"))


def _near(a, b):
    k = math.cos(math.radians(a["lat"]))
    return math.hypot((a["lat"] - b["lat"]) * 111320, (a["lon"] - b["lon"]) * 111320 * k)


def pads_to_join(set_dir, part_dir):
    """{new pad id: SET's Alberta pad} for each new pad within PAD_M of one"""
    PAD_M = build_sk.PAD_M
    cell = lambda p: (int(math.floor(p["lat"] * 111320 / PAD_M)), int(math.floor(p["lon"] * 111320 * 0.62 / PAD_M)))
    grid = defaultdict(list)
    for p in json.load(open(os.path.join(set_dir, "index.json")))["pads"]:
        if p.get("prov") == "AB":
            grid[cell(p)].append(p)
    out = {}
    for p in json.load(open(os.path.join(part_dir, "index.json")))["pads"]:
        cy, cx = cell(p)
        near = [q for dy in (-1, 0, 1) for dx in (-2, -1, 0, 1, 2) for q in grid.get((cy + dy, cx + dx), ())
                if _near(p, q) <= PAD_M]
        if near:
            out[p["id"]] = min(near, key=lambda q: _near(p, q))
    return out


def join_pads(out, joins):
    """move each joining pad's wells onto SET's pad in OUT: its pad file, its
    wells' files, and its rows in pads.json and index.json"""
    if not joins:
        return 0
    ix = json.load(open(os.path.join(out, "index.json")))
    px = json.load(open(os.path.join(out, "pads.json")))
    irow = {p["id"]: p for p in ix["pads"]}
    prow = {p["id"]: p for p in px["pads"]}
    for nid, old in joins.items():
        oid = old["id"]
        npf, opf = (os.path.join(out, "pads", i + ".json") for i in (nid, oid))
        npad, opad = json.load(open(npf)), json.load(open(opf))
        opad["wells"] += npad["wells"]
        json.dump(opad, open(opf, "w"), separators=(",", ":"))
        os.remove(npf)
        for w in prow[nid]["wells"]:
            wf_path = os.path.join(out, "wells", w["wa"] + ".json")
            wf = json.load(open(wf_path))
            wf["pad"] = {"id": oid, "name": opad.get("name") or old["name"]}
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
        prow[oid]["wells"] += prow[nid]["wells"]
        a, b = irow[oid], irow[nid]
        for k in ("wells", "logs", "stages", "curves"):
            a[k] = (a.get(k) or 0) + (b.get(k) or 0)
        ys = [y for r in (a.get("years"), b.get("years")) if r for y in r]
        a["years"] = [min(ys), max(ys)] if ys else None
    gone = set(joins)
    ix["pads"] = [p for p in ix["pads"] if p["id"] not in gone]
    px["pads"] = [p for p in px["pads"] if p["id"] not in gone]
    json.dump(ix, open(os.path.join(out, "index.json"), "w"), separators=(",", ":"))
    json.dump(px, open(os.path.join(out, "pads.json"), "w"), separators=(",", ":"))
    return len(joins)


# ---------------------------------------------------------------- strip logs

def readings_index(folder):
    """{"uwi": {key: [path]}, "lic": {key: [path]}, "leg": {(licence key, event
    sequence): [(UWI key, path)]}} of the readings in FOLDER (and its
    subfolders) that read, from their file names alone"""
    by_uwi, by_lic, by_leg = defaultdict(list), defaultdict(list), defaultdict(list)
    for dirpath, _dirs, files in os.walk(folder):
        for fn in files:
            if not fn.endswith((".json", ".json.gz")):
                continue
            info = RP.parse_name(re.sub(r"\.json(\.gz)?$", "", fn) + ".pdf")
            if not info:
                continue
            path = os.path.join(dirpath, fn)
            u = BV.uwi_key(info["uwi"])
            by_uwi[u].append(path)
            by_lic[BV.lic_key(info["licence"])].append(path)
            by_leg[(BV.lic_key(info["licence"]), u[-2:])].append((u, path))
    return {"uwi": by_uwi, "lic": by_lic, "leg": by_leg}


def _reach(r):
    """the deepest depth a reading's curves (else its page) reach, in m"""
    ends = [c["top"] + c["step"] * (len(c["values"]) - 1) for c in r.get("curves") or [] if c.get("values")]
    return max(ends) if ends else ((r.get("depth") or {}).get("bottom") or 0.0)


def _licence_of(wa):
    """SKAB0999901-2 -> 999901"""
    return BV.lic_key(re.sub(r"-\d+$", "", wa[4:]))


def _as_stored(got, ix, rocks, rix, samples):
    """a printout log (logs_of's) as the set stores it: rocks by their index
    in the set's list (new rocks added to it), curves to 4 significant
    figures; each kind added to the set's types, its values sampled for a
    scale the set lacks. -> the log"""
    for r, name in got["rock_names"].items():
        if r not in rix:
            rix[r] = len(rocks)
            rocks.append(r)
            ix.setdefault("rocks", []).append([r, name])
    L = got["logs"]
    L["types"] = {k: ([rix[x] if x else None for x in arr] if k == "rock" else
                      arr if k == "show" else [build_sk.sig(v) for v in arr])
                  for k, arr in L["types"].items()}
    for k in L["types"]:
        if k not in ("rock", "show"):
            samples[k].extend(v for v in L["types"][k][::max(1, len(L["types"][k]) // 64)] if v is not None)
        ix["types"].setdefault(k, dict(got["types"].get(k) or
                                       {"t": {"rock": "Rock type", "show": "Oil show"}.get(k, k), "u": ""}, wells=0))
    return L


def _count(ix, L, step):
    """the set's count of wells holding each of log L's kinds, up or down by one"""
    for k in (L or {}).get("types") or {}:
        if k in ix["types"]:
            ix["types"][k]["wells"] = max(0, ix["types"][k].get("wells", 0) + step)


def _add_scales(ix, samples):
    for k, vals in samples.items():
        if k not in ix["scales"] and len(vals) >= 20:
            lo, mid, hi = build_sk.pct(vals, .02), build_sk.pct(vals, .5), build_sk.pct(vals, .98)
            if hi > lo:
                ix["scales"][k] = {"lo": round(lo, 3), "p50": round(mid, 3), "hi": round(hi, 3)}


def merge_logs(a, b):
    """one log of two on the same bins: each kind from A where A has that
    kind, else from B (so LAS A keeps its wireline gamma, and printout B
    adds its rocks, gas and drilling curves); the bins span both"""
    if not b or b.get("bin") != a.get("bin"):
        return a
    step = a["bin"]
    lo = min(a["md0"], b["md0"])
    n = int(round((max(a["md0"] + a["n"] * step, b["md0"] + b["n"] * step) - lo) / step))

    def place(L, arr):
        off = int(round((L["md0"] - lo) / step))
        out = [None] * n
        out[off:off + len(arr)] = arr[:n - off]
        return out
    types = {k: place(a, v) for k, v in a["types"].items()}
    for k, v in b["types"].items():
        if k not in types:
            types[k] = place(b, v)
    return dict(a, md0=lo, n=n, src=list(a.get("src") or []) + list(b.get("src") or []), types=types)


def add_las(out, las_root, cache, printouts, rep, bin_m=None):
    """In place: every Alberta well in OUT with LAS files below LAS_ROOT (by
    UWI) drawn with its LAS log (build_duvernay's bins, kept in CACHE), and
    the kinds its printouts hold that its LAS does not (rocks, shows,
    porosity, gas, ROP and the drilling curves) added beside them. A well
    whose LAS bins nothing keeps the log it has. Run it again: the LAS part
    comes from the cache each time, so the log is the same."""
    import build_duvernay as BD
    ix = json.load(open(os.path.join(out, "index.json")))
    px = json.load(open(os.path.join(out, "pads.json")))
    bin_m = bin_m or ix.get("bin_m") or build_sk.BIN
    las = {BV.uwi_key(u): v for u, v in BD.las_index(las_root).items()}
    found = readings_index(printouts) if printouts else {"uwi": {}, "lic": {}}
    os.makedirs(cache, exist_ok=True)
    rocks = [r for r, _ in ix.get("rocks") or []]
    rix = {r: i for i, r in enumerate(rocks)}
    irow = {p["id"]: p for p in ix["pads"]}
    samples = defaultdict(list)
    for prow in px["pads"]:
        mine = [w for w in prow["wells"] if w.get("prov") == "AB" and BV.uwi_key(w.get("uwi")) in las]
        if not mine:
            continue
        pf = os.path.join(out, "pads", prow["id"] + ".json")
        pad = json.load(open(pf))
        cws = {cw["well"]["wa"]: cw for cw in pad["wells"]}
        for w in mine:
            u = BV.uwi_key(w["uwi"])
            c = json.load(open(BD.bin_well((u, sorted(las[u]), cache))))
            if not c.get("logs"):
                rep["wells whose LAS files bin no log (left as they are)"] += 1
                continue
            for k, t in (c.get("types") or {}).items():
                ix["types"].setdefault(k, {"t": t["t"], "u": t["u"], "wells": 0})
            for k, vals in (c.get("sample") or {}).items():
                samples[k].extend(vals)
            rs = [r for r in (RP.load_reading(q) for q in sorted(set(found["uwi"].get(u) or []))) if r.get("ok")]
            got = RP.logs_of(rs, bin_m) if rs else None
            pr = _as_stored(got, ix, rocks, rix, samples) if got else None
            L = merge_logs(c["logs"], pr)
            cw = cws[w["wa"]]
            was_las = bool(cw.get("logs")) and cw["well"].get("log_from") != "printout"
            _count(ix, cw.get("logs"), -1)
            _count(ix, L, +1)
            cw["logs"] = L
            fix = {"logs": 1, "las_files": c.get("read") or 0, "curves": len(c.get("types") or {}),
                   "printouts": len(rs) if pr else 0}
            wf_path = os.path.join(out, "wells", w["wa"] + ".json")
            wf = json.load(open(wf_path))
            for d in (cw["well"], wf["well"]):
                d.update(fix)
                if pr:
                    d["log_from"] = "las+printout"
                else:
                    d.pop("log_from", None)
            if pr:
                wf["printout_notes"] = got["notes"]
            else:
                wf.pop("printout_notes", None)
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
            w["logs"] = 1
            rep["wells with LAS logs" + (" and their printouts' kinds beside them" if pr else "")] += 1
            if not was_las:
                rep["wells given their LAS log for the first time"] += 1
        json.dump(pad, open(pf, "w"), separators=(",", ":"))
        irow[prow["id"]]["logs"] = sum(1 for w in prow["wells"] if w.get("logs"))
    _add_scales(ix, samples)
    json.dump(ix, open(os.path.join(out, "index.json"), "w"), separators=(",", ":"))
    json.dump(px, open(os.path.join(out, "pads.json"), "w"), separators=(",", ":"))


def add_printouts(out, folder, rep, bin_m=None, redo=False):
    """OUT's Alberta wells with no log given their printouts' logs, in place;
    REDO: wells whose logs came off printouts have them built again from all
    their readings (a run read since adds a well's other printouts: its build
    section beside its lateral). Logs of their own (LAS) are never replaced."""
    ix = json.load(open(os.path.join(out, "index.json")))
    px = json.load(open(os.path.join(out, "pads.json")))
    bin_m = bin_m or ix.get("bin_m") or build_sk.BIN
    found = readings_index(folder)
    ab = [w for p in px["pads"] for w in p["wells"] if w.get("prov") == "AB"]
    lic_wells = Counter(_licence_of(w["wa"]) for w in ab)
    # a leg of a licence that holds several wells, whose printouts were filed
    # under the UWI it had before its bottom hole was surveyed (the same
    # licence and event sequence, another location): matched when no other
    # well of the licence has that event sequence, the printouts' UWI is on
    # no well of the set, and they reach no deeper than its TD
    map_uwis = {BV.uwi_key(w.get("uwi")) for w in ab if w.get("uwi")}
    leg_wells = Counter((_licence_of(w["wa"]), BV.uwi_key(w.get("uwi"))[-2:]) for w in ab if w.get("uwi"))
    rocks = [r for r, _ in ix.get("rocks") or []]
    rix = {r: i for i, r in enumerate(rocks)}
    irow = {p["id"]: p for p in ix["pads"]}
    samples = defaultdict(list)
    for prow in px["pads"]:
        todo, pad, kept = {}, None, set()
        pf = os.path.join(out, "pads", prow["id"] + ".json")
        if redo and any(w.get("prov") == "AB" and w.get("logs") for w in prow["wells"]):
            pad = json.load(open(pf))
            kept = {cw["well"]["wa"] for cw in pad["wells"] if cw["well"].get("log_from") != "printout"}
        for w in prow["wells"]:
            if w.get("prov") != "AB" or (w.get("logs") and (not redo or w["wa"] in kept)):
                continue
            paths = found["uwi"].get(BV.uwi_key(w.get("uwi")))
            lic = _licence_of(w["wa"])
            if not paths and lic_wells[lic] == 1:
                paths = found["lic"].get(lic)
                if paths:
                    rep["wells matched by licence (no printout under their UWI)"] += 1
            by_leg = False
            if not paths and w.get("uwi"):
                leg = (lic, BV.uwi_key(w["uwi"])[-2:])
                cand = [(u, p) for u, p in found["leg"].get(leg, ()) if u not in map_uwis]
                if leg_wells[leg] == 1 and len({u for u, _ in cand}) == 1:
                    paths, by_leg = [p for _, p in cand], True
            if not paths:
                continue
            rs = [r for r in (RP.load_reading(p) for p in sorted(set(paths))) if r.get("ok")]
            if by_leg:
                n = len(rs)
                rs = [r for r in rs if not w.get("td") or _reach(r) <= w["td"] * 1.05 + 20]
                rep["leg printouts reaching past their well's TD (not used)"] += n - len(rs)
                rep["wells matched by licence and event sequence (printouts under an earlier UWI)"] += bool(rs)
            got = RP.logs_of(rs, bin_m) if rs else None
            if not got:
                rep["wells whose printouts hold no curve, rock or show"] += 1
                continue
            todo[w["wa"]] = (got, len(rs))
        if not todo:
            continue
        pad = pad or json.load(open(pf))
        for cw in pad["wells"]:
            wa = cw["well"]["wa"]
            if wa not in todo:
                continue
            got, n = todo[wa]
            L = got["logs"]
            old = cw.get("logs")
            # its printout log built again: the old one's kinds no longer count
            _count(ix, old, -1)
            L = _as_stored(got, ix, rocks, rix, samples)
            _count(ix, L, +1)
            cw["logs"] = L
            cw["well"].update(logs=n, log_from="printout")
            wf_path = os.path.join(out, "wells", wa + ".json")
            wf = json.load(open(wf_path))
            wf["well"].update(logs=n, log_from="printout")
            wf["log_notes"] = got["notes"]
            json.dump(wf, open(wf_path, "w"), separators=(",", ":"))
            rep["printout logs built again from all their readings" if old else
                "wells given logs read off their printouts"] += 1
        json.dump(pad, open(pf, "w"), separators=(",", ":"))
        for w in prow["wells"]:
            if w["wa"] in todo:
                w["logs"] = 1
        irow[prow["id"]]["logs"] = sum(1 for w in prow["wells"] if w.get("logs"))
    _add_scales(ix, samples)
    json.dump(ix, open(os.path.join(out, "index.json"), "w"), separators=(",", ":"))
    json.dump(px, open(os.path.join(out, "pads.json"), "w"), separators=(",", ":"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k, v in DEFAULTS.items():
        if k == "pha":
            ap.add_argument("--pha", action="append", default=[], help="an export, or a folder of them (again for more)")
        else:
            ap.add_argument("--" + k, default=v)
    ap.add_argument("--las", help="in place: give OUT's Alberta wells the LAS logs below this folder (by UWI), "
                    "with their printouts' kinds (--printouts) beside them")
    ap.add_argument("--las-cache", default="~/dev/fracview-sk-dv-cache", help="the LAS bins, kept between runs")
    ap.add_argument("--redo-printouts", action="store_true",
                    help="with --printouts: build the printout logs wells have again from all their readings")
    ap.add_argument("--survey-files", help="in place: draw OUT's estimated Alberta wells from the survey "
                    "reports and tables in this folder (by licence or UWI)")
    ap.add_argument("--completions", action="store_true",
                    help="in place: give OUT's Alberta wells the perforation clusters and intervals the exports hold")
    ap.add_argument("--aer-wells", help="in place: give OUT's Alberta wells with no pool (or field) the one "
                    "this AER Well Infrastructure CSV gives them")
    ap.add_argument("--facts", action="store_true",
                    help="in place: give OUT's Alberta wells the exports' production to date, dates and status")
    ap.add_argument("--mend", action="store_true",
                    help="in place: draw OUT's estimated Alberta wells from the surveys the exports hold for them")
    a = ap.parse_args(argv)
    for k in ("set", "out", "printouts", "lab"):
        setattr(a, k, os.path.expanduser(getattr(a, k)))
    if a.las:
        build_sk.use_lab(a.lab)
        rep = Counter()
        add_las(a.out, os.path.expanduser(a.las), os.path.expanduser(a.las_cache), a.printouts or None, rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.survey_files:
        build_sk.use_lab(os.path.expanduser(a.lab))
        rep = Counter()
        add_survey_files(a.out, os.path.expanduser(a.survey_files), rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.completions:
        if not a.pha:
            ap.error("--completions needs --pha")
        rep = Counter()
        add_completions(a.out, pha_files(a.pha), rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.aer_wells:
        rep = Counter()
        add_aer_wells(a.out, os.path.expanduser(a.aer_wells), rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.facts:
        if not a.pha:
            ap.error("--facts needs --pha")
        rep = Counter()
        add_facts(a.out, pha_files(a.pha), rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.mend:
        if not a.pha:
            ap.error("--mend needs --pha")
        rep = Counter()
        mend_surveys(a.out, pha_files(a.pha), rep)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if a.printouts:
        build_sk.use_lab(a.lab)
        rep = Counter()
        add_printouts(a.out, a.printouts, rep, redo=a.redo_printouts)
        for k, v in sorted(rep.items()):
            print("  %6d  %s" % (v, k), file=sys.stderr)
        return
    if not a.pha:
        ap.error("--pha (or --printouts) is needed")
    rep = Counter()
    pha = merge_exports(pha_files(a.pha), rep)
    print("exports: %d, Alberta wells: %d" % (rep["exports read"], len(pha)), file=sys.stderr, flush=True)
    if int(a.limit):
        pha = pha[:int(a.limit)]
    have, taken = set_wells(a.set)
    pha = new_only(pha, have, rep)
    for p in pha:
        check_survey(p, rep)
    wells = BD.build_wells(pha, {}, None, set(), rep, source=SOURCE)
    for k, v in sorted(rep.items()):
        print("  %6d  %s" % (v, k), file=sys.stderr)
    part = a.out.rstrip("/") + "-part"
    skipped = {k.replace(" (left out)", ""): v for k, v in rep.items() if "left out" in k and "curves" not in k}
    BD.write_part(part, wells, skipped, name=LABEL, source=WHAT, taken=taken)
    joins = pads_to_join(a.set, part)
    n_pads, n_wells = BD.merge_into(a.set, part, a.out, label=LABEL, what=WHAT)
    shutil.rmtree(part, ignore_errors=True)
    n_joined = join_pads(a.out, joins)
    print("added %d wells: %d new pads, %d pads joined onto the set's own -> %s"
          % (n_wells, n_pads - n_joined, n_joined, a.out), file=sys.stderr)


if __name__ == "__main__":
    main()
