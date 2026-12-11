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
        base and date) and WELTOPS_MD (formation tops by MD). Its FRACTURES
        and CLUSTERS are not read: no view shows clusters yet.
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

Usage:
  python3 web/scripts/build_alberta.py --pha EXPORT.pha [--set ~/dev/fracview-sk-dv] [--out ~/dev/fracview-sk-ab]
"""
import argparse
import json
import math
import os
import shutil
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_sk                      # noqa: E402
import build_viking as BV            # noqa: E402
import build_duvernay as BD          # noqa: E402

SOURCE = "Photon export (Alberta)"
LABEL = "Alberta"
WHAT = "Alberta's horizontal wells from a province-wide Photon export (private, local only)"
DEFAULTS = {"pha": "", "set": "~/dev/fracview-sk-dv", "out": "~/dev/fracview-sk-ab", "limit": "0"}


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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k, v in DEFAULTS.items():
        ap.add_argument("--" + k, default=v)
    a = ap.parse_args(argv)
    for k in ("pha", "set", "out"):
        setattr(a, k, os.path.expanduser(getattr(a, k)))
    if not a.pha:
        ap.error("--pha is needed")
    rep = Counter()
    _structs, pha = BD.parse_pha(a.pha)
    print("export: %d wells" % len(pha), file=sys.stderr, flush=True)
    if int(a.limit):
        pha = pha[:int(a.limit)]
    have, taken = set_wells(a.set)
    pha = new_only(pha, have, rep)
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
