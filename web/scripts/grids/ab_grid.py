#!/usr/bin/env python3
"""Alberta survey grid (AltaLIS ATS v4.1 polygons) -> newline-delimited GeoJSON.

  ab_grid.py <level> <shapefile.shp> <out.geojsonl | ->

  level   ab_twp | ab_sec | ab_lsd
  -       write to stdout, so build_abgrid.sh can pipe straight into tippecanoe
          and no intermediate GeoJSON ever touches the disk (ab_lsd alone would
          be well over 1 GB of it)

The Alberta Township System polygons are published by AltaLIS for the Province
under the Open Government Licence - Alberta, which allows them to be shown with
its attribution (grids.js carries it).  They are large, so the archives live in
a folder outside the repository, like the Saskatchewan set: build_abgrid.sh
writes them there, the local server mounts it (scripts/serve.py --mount
/data/abgrid=...), and the deploy copies it to data/abgrid/.

The output has the shape of shp2ndjson.py's BC DLS output, so grids.js treats
all three provinces alike: `label` in the BC style for the same level (township
"TWP-RGEW<mer>", section number, LSD number), cx/cy (the cell's centroid), and
`n` (the integer LSD number) on LSDs.  ATS numbers every cell and is NAD83
lon/lat (EPSG:4269), so nothing is infilled or reprojected.
"""
import json, sys

from shp2ndjson import dbf_reader, shp_reader, to_feature


def whole(s):
    """'21.00000000000' -> '21'; a blank or odd value passes through."""
    try:
        f = float(s)
    except (TypeError, ValueError):
        return (s or "").strip()
    return str(int(f)) if f == int(f) else (s or "").strip()


def twp_label(a):
    twp, rge, mer = whole(a.get("TWP")), whole(a.get("RGE")), whole(a.get("MER") or a.get("M"))
    return "%s-%sW%s" % (twp, rge, mer) if twp and rge and mer else ""


LEVELS = {
    "ab_twp": ({"TWP", "RGE", "MER"}, twp_label),
    "ab_sec": ({"SEC"}, lambda a: whole(a["SEC"])),
    "ab_lsd": ({"LS"}, lambda a: whole(a["LS"])),
}


def convert(level, shp_path, out):
    fields, label = LEVELS[level]
    n = blank = 0
    for rings, attrs in zip(shp_reader(shp_path), dbf_reader(shp_path[:-4] + ".dbf", fields)):
        if not rings:
            continue
        lab = label(attrs)
        props = {"label": lab, "level": level}
        f = to_feature(rings, props)
        if f is None:
            continue
        if level == "ab_lsd" and lab.isdigit():
            props["n"] = int(lab)        # after cx/cy, the key order BC's LSDs have
        blank += not lab
        out.write(json.dumps(f, separators=(",", ":")) + "\n")
        n += 1
        if n % 500000 == 0:
            print("  %s: %d" % (level, n), file=sys.stderr)
    return n, blank


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] not in LEVELS:
        sys.exit(__doc__)
    level, shp, dest = sys.argv[1:]
    if dest == "-":
        n, blank = convert(level, shp, sys.stdout)
        sys.stdout.flush()
    else:
        with open(dest, "w") as out:
            n, blank = convert(level, shp, out)
    print("%s: %d features, %d without a label" % (level, n, blank), file=sys.stderr)
