#!/usr/bin/env python3
"""Fluorescence in the samples, for a built FracView well set (data/sk).

A wellsite geologist writes what the cuttings showed under the UV lamp:

    ... ptchy lt brn o stn w dull to mod yel flor w slow, wk, yelwh cut; ...
    ... SANDSTONE: ... bright gold fluorescence, instant streaming cut ...
    ... no vis por or shows; ... no flor ...

This reads those words, from

  * an Alberta printout's reading (the JSON a strip-log reader wrote beside
    the PDF): its sample descriptions, and the Fluorescence and Cut show
    symbols beside the depth track;
  * a well's own comments (wells/<wa>.json): the sample descriptions a
    Saskatchewan printout or geological report carried;

and grades each sample:

    3  bright (bright, strong, intense)
    2  fluorescence (moderate, or no strength stated); a strong cut
    1  weak (dull, faint, pale, trace); a cut with no fluorescence named
    0  none: the sample says no fluorescence, no show or no cut
       (a mineral fluorescence alone counts as none)

Where nothing was described the depth has no value. A well's runs go into
its pad file as `fluor: {iv: [[top, base, level], ...], n, src}` (MD, metres,
the description's own interval), its pads.json row gets `fl` (the highest
level) and `flr` (the fluorescent runs along its map path, as fractional
path indices: [[i0, i1, level], ...]), and each index.json pad row `fl`, the
wells with fluorescence. index.json gets `fluor` (counts, how it was read).

It works in place on a copy of the set: run it on a clone, never on the live
folder (cp -cR on APFS costs no space). Rerunnable: it removes what an earlier
run wrote before it writes. It reads one well's sources at a time.

    python3 build_fluor.py --set ~/dev/fracview-sk-ab2-fluor --printouts ~/dev/ab-printouts

Standard library only.
"""
import argparse
import gzip
import json
import math
import os
import re
import sys
import time

# ------------------------------------------------------------- the words

_FLOR = re.compile(r"\bfl(?:uo|ou|o)?r(?:o|escence|esence|escent|esc|es)?\b|\bflr\b|\bfluor\w*|\bflour\w*", re.I)
_FLORT_CUT = re.compile(r"\bfl(?:uo|ou|o|u)?r(?:t|esc\w*)\s+cut\b", re.I)
_CUT = re.compile(r"\bcuts?\b", re.I)
_NO = re.compile(r"\bno?\s+(?:vis(?:ible)?\s+)?(?:hydc\s+|hc\s+|oil\s+|o\s+)?(?:shows?|flu?o?r\w*|flr|fluor\w*|cut)\b|"
                 r"\bnil\s+(?:fl\w*|shows?|cut)\b|\bn/s\b|\bnsfoc\b|\bnsofc\b|\bnfoc\b|\bnsoc\b|\bnsfc\b|"
                 r"\bno\s+(?:stn|stain|odou?r)\s*(?:,|or|&|and|/)\s*(?:flu?o?r\w*|cut)\b|"
                 r"\b(?:shows?|flu?o?r\w*|fluor\w*|cut)\s*:\s*(?:none|nil|no)\b", re.I)
_MINERAL = re.compile(r"\bmin(?:eral|l|rl)?\.?\s+(?:\w+\s+){0,2}flu?o?r\w*|\bmnrl\b|\bmineral\b", re.I)
_BRIGHT = re.compile(r"\bbri(?:ght|t)?\b|\bbrt\b|\bbrill\w*|\bstr(?:o?ng|g)\b|\bint(?:ense)?\b|\bv\s*gd\b", re.I)
_MOD = re.compile(r"\bmod(?:erate|ly)?\b|\bmed(?:ium)?\b|\bgd\b|\bgood\b|\bfr\b|\bfair\b", re.I)
_DULL = re.compile(r"\bdull\b|\bfnt\b|\bfaint\b|\bpale\b|\bwk\b|\bweak\b|\bpr\b|\bpoor\b|\bv\s*dull\b", re.I)
_TRACE = re.compile(r"\btr(?:ace)?\b|\brr\b|\brare\b|\bspec(?:k|ks)?\b|\bpinpoint\b|\bpinpt\b", re.I)
_CUT_STRONG = re.compile(r"\binst\w*|\bimmed\w*|\bfast\b|\brpd\b|\brapid\w*|\bstr(?:o?ng|g)\b|\bstr(?:ea)?mi?n?g\b|\bstmg\b|"
                         r"\bbl(?:oo)?mi?n?g\b|\bflash\b", re.I)

# a fluorescence's own words stop at the stain or porosity before it and the
# cut after it
_BEFORE_STOP = re.compile(r"\bcut\b|\bst(?:n|ng|ain\w*)\b|\bpor\w*|\bodou?r\b", re.I)
_AFTER_STOP = re.compile(r"\bw/?\b|\bwith\b|\bcut|&|\band\b|\bstn\b|\bpor\w*", re.I)


def _clauses(t):
    return [c.strip() for c in re.split(r"[,;]|\.\s|\s\|\s", t) if c.strip()]


def grade(text):
    """a description's fluorescence: 3 bright .. 1 weak, 0 an explicit none,
    None where it does not say"""
    if not text:
        return None
    best, none = None, False
    for cl in _clauses(text):
        flor = _FLOR.findall(cl)
        cut = bool(_CUT.search(cl)) and not re.search(r"\bno\s+(?:\w+\s+)?cut", cl, re.I)
        if not flor and not cut:
            if _NO.search(cl):
                none = True
            continue
        if _NO.search(cl) and not re.search(r"\bbut\b|\bwith\b|\bw/?\s", cl, re.I):
            # "no shows or cut", "no flor": what the clause names, it denies
            none = True
            continue
        if flor and _MINERAL.search(cl):
            # mineral fluorescence is not oil
            none = True
            flor = []
            if not cut:
                continue
        # "fluorescent cut" names the cut, not the sample's fluorescence
        fm = [m for m in _FLOR.finditer(cl) if not _FLORT_CUT.match(cl, m.start())] if flor else []
        lv = None
        for m in fm:
            # the words just before a fluorescence and just after it grade it
            before = _BEFORE_STOP.split(cl[max(0, m.start() - 45):m.start()])[-1]
            after = _AFTER_STOP.split(cl[m.end():m.end() + 20])[0]
            near = before + cl[m.start():m.end()] + after
            g = 3 if _BRIGHT.search(near) else 2 if _MOD.search(near) else \
                1 if (_DULL.search(near) or _TRACE.search(near)) else 2
            lv = g if lv is None else max(lv, g)
        if cut:
            # a cut alone is a weak show; a strong one, a show
            c = 2 if _CUT_STRONG.search(cl) else 1
            lv = c if lv is None else max(lv, c)
        if lv is not None:
            best = lv if best is None else max(best, lv)
    if best is not None:
        return best
    return 0 if none else None


# the show symbols beside a printout's depth track
SYMBOL = {"fluorescence": 2, "cut": 1}
SYMBOL_SPAN = 2.5          # m either side of a symbol's depth


# ------------------------------------------------------------- intervals

def runs(items, step=0.5):
    """[(top, base, level)] -> merged [[top, base, level]]: where samples
    overlap, the highest level; a positive level wins over an explicit none"""
    items = [(float(t), float(b), int(l)) for t, b, l in items if t is not None and b is not None and l is not None]
    if not items:
        return []
    # cut the depth axis at every edge, and grade each piece
    edges = sorted({round(x, 2) for t, b, _ in items for x in (t, b)})
    out = []
    for a, b in zip(edges, edges[1:]):
        if b - a <= 1e-6:
            continue
        mid = (a + b) / 2
        lv = None
        for t, bb, l in items:
            if t <= mid < bb:
                lv = l if lv is None else max(lv, l)
        if lv is None:
            continue
        if out and out[-1][2] == lv and abs(out[-1][1] - a) < 1e-6:
            out[-1][1] = b
        else:
            out.append([a, b, lv])
    return [[round(t, 1), round(b, 1), l] for t, b, l in out if b - t >= step / 5]


def sample_span(top, base, minimum=1.0):
    """a description's interval; a single depth gets a metre"""
    if top is None:
        return None, None
    top = float(top)
    base = float(base) if base is not None else top
    if base < top:
        top, base = base, top
    if base - top < minimum:
        base = top + minimum
    return top, base


def from_printout(doc):
    """a printout reading -> [(top, base, level)] and the descriptions it graded"""
    if not doc or not doc.get("ok"):
        return [], 0
    unit = ((doc.get("depth") or {}).get("unit") or "m").lower()
    f = 0.3048 if unit in ("ft", "feet", "f") else 1.0
    items, n = [], 0
    for d in doc.get("descriptions") or []:
        lv = grade(d.get("text"))
        if lv is None:
            continue
        t, b = sample_span(d.get("top"), d.get("base"))
        if t is None:
            continue
        items.append((t * f, b * f, lv))
        n += 1
    for s in doc.get("shows") or []:
        lv = SYMBOL.get(str(s.get("term") or "").lower())
        if lv is None or s.get("depth") is None:
            continue
        z = float(s["depth"]) * f
        items.append((z - SYMBOL_SPAN, z + SYMBOL_SPAN, lv))
        n += 1
    return items, n


def from_comments(comments):
    items, n = [], 0
    for c in comments or []:
        if c.get("kind") not in ("description", "note"):
            continue
        lv = grade(c.get("text"))
        if lv is None:
            continue
        t, b = sample_span(c.get("top"), c.get("base"))
        if t is None:
            continue
        items.append((t, b, lv))
        n += 1
    return items, n


# ------------------------------------------------------------- the map path

def path_md(path, traj):
    """the MD at each point of a pads.json path ([[lon, lat], ...]), from the
    trajectory it was cut from: each point is the nearest station at or after
    the one before"""
    md, la, lo = traj.get("md") or [], traj.get("lat") or [], traj.get("lon") or []
    if not path or len(md) < 2 or len(la) != len(md) or len(lo) != len(md):
        return None
    if len(path) == 2 and path[0] == path[1]:
        return [md[0], md[-1]]
    out, j = [], 0
    for k, (x, y) in enumerate(path):
        best, bj = None, j
        # a forward window: the path never doubles back on the stations
        for i in range(j, len(md)):
            c = math.cos(math.radians(y))
            d = ((lo[i] - x) * c) ** 2 + (la[i] - y) ** 2
            if best is None or d < best - 1e-18:
                best, bj = d, i
            elif d > best * 4 + 1e-10 and i > bj + 3:
                break
        if k == len(path) - 1:
            # the last point is the bottom of the hole
            bj = max(bj, len(md) - 1) if best is not None and best < 1e-9 else bj
        out.append(md[bj])
        j = bj
    # strictly rising where the stations allow
    for k in range(1, len(out)):
        if out[k] < out[k - 1]:
            out[k] = out[k - 1]
    return out


def path_runs(pmd, iv):
    """fluorescent runs (level >= 1) along a path: [[i0, i1, level]] as
    fractional path indices"""
    if not pmd or len(pmd) < 2 or not iv:
        return []
    def frac(z):
        if z <= pmd[0]:
            return 0.0
        for k in range(1, len(pmd)):
            if z <= pmd[k]:
                a, b = pmd[k - 1], pmd[k]
                return round(k - 1 + ((z - a) / (b - a) if b > a else 0.0), 3)
        return float(len(pmd) - 1)
    out = []
    for t, b, lv in iv:
        if lv < 1 or b < pmd[0] or t > pmd[-1]:
            continue
        i0, i1 = frac(t), frac(b)
        if out and out[-1][2] == lv and abs(out[-1][1] - i0) < 1e-3:
            out[-1][1] = i1
        else:
            out.append([i0, i1, lv])
    return out


# ------------------------------------------------------------- matching

def norm_uwi(u):
    """'100/01-02-003-04W5/00' and '100010200304W500' -> the same key"""
    s = re.sub(r"[^0-9A-Za-z]", "", str(u or "")).upper()
    return s if re.fullmatch(r"\d{2,3}\d{2}\d{2}\d{3}\d{2}W\d\d{2}", s) else None


_NAME = re.compile(r"^\d+-(?P<uwi>\d{3}\d{2}\d{2}\d{3}\d{2}W\d\d{2})-[A-Z]+_(?P<lic>[0-9A-Z]+)_")


def index_printouts(folder):
    """the readings by UWI and by licence, from their file names alone"""
    by_uwi, by_lic, stems = {}, {}, set()
    if not folder or not os.path.isdir(folder):
        return by_uwi, by_lic, stems
    for f in os.listdir(folder):
        if not f.endswith(".json.gz"):
            continue
        stem = f[:-8]
        stems.add(stem)
        m = _NAME.match(stem)
        if not m:
            continue
        by_uwi.setdefault(m.group("uwi"), []).append(stem)
        by_lic.setdefault(m.group("lic").lstrip("0"), []).append(stem)
    return by_uwi, by_lic, stems


def read_json(path):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def dump(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, separators=(",", ":"))
    os.replace(tmp, path)


# ------------------------------------------------------------- the build

def build(set_dir, printouts=None, limit=None, log=print):
    t0 = time.time()
    pads_path = os.path.join(set_dir, "pads.json")
    index_path = os.path.join(set_dir, "index.json")
    doc = read_json(pads_path)
    if not doc or "pads" not in doc:
        raise SystemExit(f"{pads_path}: not a FracView set")
    by_uwi, by_lic, stems = index_printouts(printouts)
    log(f"{len(doc['pads'])} pads; {len(stems)} printout readings")
    stats = {"wells": 0, "described": 0, "fluor": 0, "levels": {"1": 0, "2": 0, "3": 0}, "printouts": 0,
             "comments": 0, "pads": 0}
    pad_fl = {}
    cache_doc = {}
    for pi, p in enumerate(doc["pads"]):
        if limit and pi >= limit:
            break
        pf_path = os.path.join(set_dir, "pads", p["id"] + ".json")
        pf = read_json(pf_path)
        entries = pf.get("wells") if pf else None
        changed = False
        if entries:
            for e in entries:
                if "fluor" in e:
                    del e["fluor"]
                    changed = True
        nfl = 0
        for wi, w in enumerate(p["wells"]):
            w.pop("fl", None)
            w.pop("flr", None)
            stats["wells"] += 1
            e = None
            if entries:
                if wi < len(entries) and (entries[wi].get("well") or {}).get("name") == w.get("name"):
                    e = entries[wi]
                else:
                    e = next((x for x in entries if (x.get("well") or {}).get("uwi") == w.get("uwi")
                              and (x.get("well") or {}).get("name") == w.get("name")), None)
            items, nsrc, srcs = [], 0, []
            # an Alberta printout's reading
            if printouts and w.get("prov") == "AB":
                want = []
                L = (e or {}).get("logs") or {}
                for s in L.get("src") or []:
                    if s.get("log") == "printout" and s.get("file"):
                        st = re.sub(r"\.pdf$", "", s["file"], flags=re.I)
                        if st in stems:
                            want.append(st)
                u = norm_uwi(w.get("uwi"))
                if u and u in by_uwi:
                    want += by_uwi[u]
                elif not want:
                    lic = str(w.get("wa") or "")[4:].lstrip("0") if str(w.get("wa") or "").startswith("SKAB") else ""
                    if lic and lic in by_lic and len({_NAME.match(x).group("uwi") for x in by_lic[lic]}) == 1:
                        want += by_lic[lic]
                for st in dict.fromkeys(want):
                    r = read_json(os.path.join(printouts, st + ".json.gz"))
                    it, n = from_printout(r)
                    if n:
                        items += it
                        nsrc += n
                        stats["printouts"] += 1
                        if "printout" not in srcs:
                            srcs.append("printout")
            # the well's own comments
            if w.get("comments"):
                wf = read_json(os.path.join(set_dir, "wells", w["wa"] + ".json"))
                it, n = from_comments((wf or {}).get("comments"))
                if n:
                    items += it
                    nsrc += n
                    stats["comments"] += 1
                    if "comments" not in srcs:
                        srcs.append("comments")
            iv = runs(items)
            if not iv:
                continue
            stats["described"] += 1
            top = max(l for _, _, l in iv)
            if e is not None:
                e["fluor"] = {"iv": iv, "n": nsrc, "src": srcs}
                changed = True
            if top >= 1:
                stats["fluor"] += 1
                stats["levels"][str(top)] += 1
                nfl += 1
                w["fl"] = top
                path = w.get("path") or []
                # a vertical well's path is one point on the map: it gets a dot, no runs
                flat = all(pt == path[0] for pt in path) if path else True
                pmd = path_md(path, (e or {}).get("trajectory") or {}) if e and not flat else None
                fr = path_runs(pmd, iv) if pmd else []
                if fr:
                    w["flr"] = fr
        if nfl:
            pad_fl[p["id"]] = nfl
            stats["pads"] += 1
        if changed and pf is not None:
            dump(pf_path, pf)
        if (pi + 1) % 1000 == 0:
            log(f"  {pi + 1} pads, {stats['fluor']} wells with fluorescence, {time.time() - t0:.0f} s")
    dump(pads_path, doc)
    idx = read_json(index_path)
    if idx and isinstance(idx.get("pads"), list):
        for r in idx["pads"]:
            r.pop("fl", None)
            if r.get("id") in pad_fl:
                r["fl"] = pad_fl[r["id"]]
        idx["fluor"] = {"wells": stats["fluor"], "described": stats["described"], "levels": stats["levels"],
                        "pads": stats["pads"],
                        "how": "the sample descriptions' words for fluorescence and cut, and the printouts' "
                               "Fluorescence and Cut symbols: 3 bright, 2 fluorescence, 1 weak or a cut alone, "
                               "0 none stated"}
        dump(index_path, idx)
    stats["seconds"] = round(time.time() - t0, 1)
    log(json.dumps(stats))
    return stats


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--set", required=True, help="a built set folder (a copy: it is changed in place)")
    ap.add_argument("--printouts", help="the Alberta printout readings (*.json.gz)")
    ap.add_argument("--limit", type=int, help="the first N pads only (a trial)")
    a = ap.parse_args(argv)
    build(os.path.expanduser(a.set), os.path.expanduser(a.printouts) if a.printouts else None, a.limit)


if __name__ == "__main__":
    sys.exit(main())
