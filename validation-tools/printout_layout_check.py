"""Each log's printout laid on the log's own depth scale and checked the way
the v2.6.4 sweep checked the horizontal logs' printouts, for any kind of log:

    python3 validation-tools/printout_layout_check.py ~/dev/wellsight-answer-key /Volumes/DRIVE/WellSight OUT --kind SLG --jobs 6

The logs and their printouts are the pairs the answer key made
(index.jsonl). For each:

  placed   the printout's log pages placed by their depth labels
           (wellsight_print.stitch): pages placed and left out, gaps, the
           worst seam between two pages, and how far the labels sit from
           their depths on the strip (median, 95th percentile, worst)
  track    the curve track found on the strip against the width the log
           gives its curve track (wellsight_layout, scaled by the shown
           tracks' widths to the strip), and how many of the log's tracks
           snap onto the strip's long lines
  borders  the long lines the strip is split at that are drawn in short
           pieces only: a curve pinned at one reading is printed that way
           and was once taken for a border (v2.6.4); a real border is drawn
           in pieces a page long
  style    each curve the file says LogViewer draws in steps
           (wellsight_scales.stepped) against how the printout draws its
           colour in the curve track: straight strokes only (steps) or
           slanted ones (a line from reading to reading)

OUT gets checks.jsonl (one row per log) and summary.json. They hold well
names: OUT stays out of the repository.
"""
import argparse
import collections
import json
import os
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "wellsight_convert"))

SHORT = 72.0          # pt: a border is drawn in pieces at least this long
BORDER_SHARE = 0.3    # of the strip's length, in such pieces, on every real border seen


def pairs(keys, kind=None):
    out = []
    with open(os.path.join(keys, "index.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            if not r.get("printout") or r.get("status") not in ("ok", "printout_doubtful"):
                continue
            if kind and r["log"].split("/")[0] != kind:
                continue
            out.append((r["log"], r["printout"]))
    return sorted(out)


def _pieces(pg):
    """the dark straight lines down the strip, by across position (0.5 pt):
    the length of each piece"""
    segs = collections.defaultdict(list)
    for d in pg.get_drawings():
        col = d.get("color")
        if not col or max(col) >= 0.35:
            continue
        for it in d["items"]:
            if it[0] == "l":
                p, q = it[1], it[2]
                if abs(p.x - q.x) < 0.3 and abs(p.y - q.y) > 2:
                    segs[round(p.x * 2) / 2].append(abs(p.y - q.y))
            elif it[0] == "re":
                r = it[1]
                segs[round(r.x0 * 2) / 2].append(r.height)
                segs[round(r.x1 * 2) / 2].append(r.height)
    return segs


def _styles(pg, x0, x1):
    """(r, g, b) 0-255 -> [straight strokes, slanted strokes] in the curve
    track, for lines at least 1 pt wide (a curve's main line)"""
    st = collections.defaultdict(lambda: [0, 0])
    for d in pg.get_drawings():
        col = d.get("color")
        if not col or (d.get("width") or 0) < 1.0:
            continue
        key = tuple(int(round(c * 255)) for c in col[:3])
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if not (x0 - 1 <= min(a.x, b.x) and max(a.x, b.x) <= x1 + 1):
                continue
            st[key][0 if (abs(a.x - b.x) < 0.05 or abs(a.y - b.y) < 0.05) else 1] += 1
    return st


def check_one(args):
    rel, prel, root = args
    import fitz
    import wellsight as ws
    import wellsight_app as wa
    import wellsight_layout as wl
    import wellsight_print as wp
    import wellsight_scales as wscale
    t0 = time.time()
    res = {"log": rel, "printout": prel}
    try:
        with open(os.path.join(root, rel), "rb") as f:
            raw = f.read()
        with open(os.path.join(root, prel), "rb") as f:
            pdf = f.read()
        p = wa.read(raw, os.path.basename(rel))["payload"]
        if p["top"] is None:
            return dict(res, status="no depth range in the log")
        strip, info = wp.stitch(pdf, p["top"], p["bottom"])
        ck = info.get("check") or {}
        res["placed"] = {"pages": info["pages"], "log_pages": info["log_pages"], "left_out": len(info["left_out"]),
                         "inferred": len(info["inferred"]), "gaps": len(info["gaps"]),
                         "gap_m": round(sum(b - a for a, b in info["gaps"]), 2),
                         "worst_seam_m": info["worst_seam_m"], "labels": ck.get("labels"),
                         "median_m": ck.get("median_m"), "p95_m": ck.get("p95_m"), "worst_m": ck.get("worst_m"),
                         "pt_per_m": info["pt_per_m"], "turned": info["turned"]}
        pg = fitz.open(stream=strip, filetype="pdf")[0]
        H = pg.rect.height
        # the curve track against the log's own layout
        tr = wl.read_tracks(raw)
        title = wl.curve_track_title(p["curves"])
        ct = next((t for t in tr if t["title"] == title), None)
        shown = [t for t in tr if t["shown"] and t["width_in"]]
        k = info["width_pt"] / (72 * sum(t["width_in"] for t in shown)) if shown else None
        want = ct["width_in"] * 72 * k if ct and ct["width_in"] and k else None
        got = info["curves_pt"][1] - info["curves_pt"][0] if info["curves_pt"] else None
        placed = wl.place(tr, info["lines_pt"], info["curves_pt"], info["width_pt"], title, turned=info["turned"])
        res["track"] = {"curves": len(p["curves"]), "title": title, "got_pt": got and round(got, 1),
                        "want_pt": want and round(want, 1),
                        "ratio": round(got / want, 3) if got and want else None,
                        "tracks": len(placed), "snapped": sum(1 for t in placed if t["snapped"])}
        # the lines the strip is split at, and how they are drawn
        segs = _pieces(pg)
        short = []
        for x in info["lines_pt"]:
            near = [ln for kx, v in segs.items() if abs(kx - x) <= 1.0 for ln in v]
            long_share = sum(ln for ln in near if ln >= SHORT) / H if H else 0
            if near and long_share < BORDER_SHARE:
                short.append({"x": x, "long_share": round(long_share, 3), "max_piece": round(max(near), 1)})
        res["borders"] = {"lines": len(info["lines_pt"]), "short_pieces_only": short}
        # steps or a line, as the file says and as the printout draws it
        style = []
        if info["curves_pt"]:
            st = _styles(pg, *info["curves_pt"])
            L = ws.read_log(raw)
            body, _ = ws.inflate(raw, [])
            steps = wscale.stepped(raw, L["curves"])
            rgbs = []
            for i, c in enumerate(L["curves"]):
                if c["pad"] is None or not c["nonnull"]:
                    continue
                mk = body.rfind(ws._DISPLAY_MARK, max(0, c["offset"] - 260), c["offset"])
                if mk < 0:
                    continue
                rgbs.append((i, c, tuple(body[mk - 8: mk - 5])))
            n_rgb = collections.Counter(r for _i, _c, r in rgbs)
            for i, c, rgb in rgbs:
                s = st.get(rgb)
                if n_rgb[rgb] > 1 or not s or sum(s) < 20:
                    continue                     # a colour two curves share cannot be told apart
                drawn = "steps" if s[1] <= 0.05 * sum(s) else "line"
                style.append({"name": c["name"], "file": "steps" if i in steps else "line", "drawn": drawn,
                              "straight": s[0], "slanted": s[1]})
        res["style"] = style
        res["status"] = "ok"
    except Exception as e:  # noqa: BLE001 - one bad log must not stop the run
        res["status"] = "error %s: %s" % (type(e).__name__, str(e)[:160])
    res["seconds"] = round(time.time() - t0, 2)
    return res


def summarise(rows):
    ok = [r for r in rows if r["status"] == "ok"]
    pl = [r["placed"] for r in ok]
    tk = [r["track"] for r in ok if r["track"]["ratio"]]
    st = [s for r in ok for s in r["style"]]

    def q(v, p):
        v = sorted(x for x in v if x is not None)
        return v[min(len(v) - 1, int(p * len(v)))] if v else None
    ratios = [t["ratio"] for t in tk]
    return {
        "logs": len(rows), "checked": len(ok),
        "not_checked": dict(collections.Counter(r["status"].split(":")[0] for r in rows if r["status"] != "ok")),
        "placed": {
            "all_pages_placed": sum(1 for x in pl if x["left_out"] == 0),
            "with_gaps": sum(1 for x in pl if x["gaps"]),
            "seam_over_0.5m": sum(1 for x in pl if (x["worst_seam_m"] or 0) > 0.5),
            "labels_median_m_p50": q([x["median_m"] for x in pl], 0.5),
            "labels_worst_m_p95": q([x["worst_m"] for x in pl], 0.95),
            "labels_worst_over_0.5m": sum(1 for x in pl if (x["worst_m"] or 0) > 0.5),
        },
        "track": {
            "with_curve_track": sum(1 for r in ok if r["track"]["got_pt"]),
            "no_curve_track_found": sum(1 for r in ok if r["track"]["curves"] and not r["track"]["got_pt"]),
            "compared": len(tk),
            "within_5pct": sum(1 for x in ratios if abs(x - 1) <= 0.05),
            "narrower_over_5pct": sum(1 for x in ratios if x < 0.95),
            "wider_over_5pct": sum(1 for x in ratios if x > 1.05),
            "all_tracks_snapped": sum(1 for r in ok if r["track"]["tracks"] and
                                      r["track"]["snapped"] == r["track"]["tracks"]),
        },
        "borders": {"logs_with_a_short_piece_line": sum(1 for r in ok if r["borders"]["short_pieces_only"]),
                    "short_piece_lines": sum(len(r["borders"]["short_pieces_only"]) for r in ok)},
        "style": {"curves": len(st),
                  "agree": sum(1 for s in st if s["file"] == s["drawn"]),
                  "file_steps_drawn_line": sum(1 for s in st if s["file"] == "steps" and s["drawn"] == "line"),
                  "file_line_drawn_steps": sum(1 for s in st if s["file"] == "line" and s["drawn"] == "steps")},
        "seconds_median": statistics.median([r["seconds"] for r in rows]) if rows else None,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("keys")
    ap.add_argument("root")
    ap.add_argument("out")
    ap.add_argument("--kind", help="SLG or HLG (default: both)")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args(argv)
    keys, root, out = (os.path.expanduser(x) for x in (a.keys, a.root, a.out))
    os.makedirs(out, exist_ok=True)
    ps = pairs(keys, a.kind)[:a.limit]
    print("%d printouts" % len(ps), flush=True)
    rows = []
    t0 = time.time()
    with open(os.path.join(out, "checks.jsonl"), "w", encoding="utf-8") as f, ProcessPoolExecutor(a.jobs) as ex:
        futs = [ex.submit(check_one, (rel, prel, root)) for rel, prel in ps]
        for i, fu in enumerate(as_completed(futs), 1):
            r = fu.result()
            rows.append(r)
            f.write(json.dumps(r) + "\n")
            if i % 100 == 0:
                f.flush()
                print("%d / %d  (%.0f s)" % (i, len(ps), time.time() - t0), flush=True)
    s = summarise(rows)
    s["seconds"] = round(time.time() - t0, 1)
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(s, f, indent=1)
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main()
