#!/usr/bin/env bash
# Alberta survey grid (AltaLIS ATS v4.1 polygons) -> one pmtiles archive per
# level, written OUTSIDE this repository (they are large: ab_lsd is 5.7M cells).
#
#   build_abgrid.sh <ats-dir> [out-dir [level ...]]
#
# <ats-dir> holds the NAD83 (EPSG:4269) township, section and LSD shapefiles
# (AB_Township_grid_ATS4*.shp, AB_sections_ATS4*.shp, AB_LSD_grid_ATS4*.shp or
# V4-1_LSD.shp); out-dir defaults to ~/dev/fracview-abgrid; naming levels
# (ab_twp ab_sec ab_lsd) rebuilds just those.
#
# LICENCE: Open Government Licence - Alberta.  The grid may be shown, with its
# attribution, which grids.js puts in the map's attribution and the legend.
# The local server mounts the folder (scripts/serve.py --mount
# /data/abgrid=<out-dir>) and the deploy copies it to public/data/abgrid.
#
# Same zoom bands as the Saskatchewan set (build_skgrid.sh): township z8-10,
# section z11-13, LSD z13; MapLibre overzooms each past its -z.  Set
# TIPPECANOE_MAX_THREADS to share the machine.
set -euo pipefail
SRC="${1:?usage: build_abgrid.sh <ats-dir> [out-dir [level ...]]}"
OUT="${2:-$HOME/dev/fracview-abgrid}"
ONLY=" ${*:3} "
HERE="$(cd "$(dirname "$0")" && pwd -P)"
REPO="$(cd "$HERE/../../.." && pwd -P)"
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd -P)"
case "$OUT/" in
  "$REPO/"*) echo "refusing to write the Alberta grid tiles inside the repo ($OUT)" >&2; exit 1 ;;
esac
TMP="$OUT/.tmp"
mkdir -p "$TMP"
trap 'rm -rf -- "${TMP:?}"' EXIT
NOTICE="Contains information licensed under the Open Government Licence - Alberta (ATS v4.1, AltaLIS)."

shp () { # the NAD83 shapefile of one level: the first pattern that matches
  local f p
  for p in "$@"; do
    for f in "$SRC"/$p; do
      [ -f "$f" ] && { echo "$f"; return; }
    done
  done
  echo "no shapefile for $* under $SRC" >&2; exit 1
}

tile () { # level minzoom maxzoom pattern...
  local lvl="$1" lo="$2" hi="$3"; shift 3
  [ "$ONLY" = "  " ] || [[ "$ONLY" == *" $lvl "* ]] || return 0
  local src; src="$(shp "$@")"
  echo "--- $lvl  Z$lo-z$hi  ($(basename "$src"))"
  python3 "$HERE/ab_grid.py" "$lvl" "$src" - |
    tippecanoe -o "$OUT/$lvl.pmtiles" -l "$lvl" -n "$lvl" -A "$NOTICE" -Z"$lo" -z"$hi" -t "$TMP" \
      --no-tile-size-limit --no-feature-limit --detect-shared-borders \
      --simplification=2 --force --quiet
}
tile ab_twp 8  10 'AB_Township_grid_ATS4*4269*.shp' 'AB_Township_grid_ATS4*.shp'
tile ab_sec 11 13 'AB_sections_ATS4*4269*.shp' 'AB_sections_ATS4*.shp'
tile ab_lsd 13 13 'AB_LSD_grid_ATS4*4269*.shp' 'V4-1_LSD.shp'

ls -la "$OUT"
for f in "$OUT"/ab_*.pmtiles; do
  head -c 7 "$f" | grep -q PMTiles || { echo "NOT A PMTILES ARCHIVE: $f" >&2; exit 1; }
done
echo "all archives carry the PMTiles magic"
