"""Alberta Geological Survey models for the 3D view: formation surfaces and the
Duvernay's shelf.

The AGS publishes its geological models of Alberta as grids of each horizon's
elevation (metres above sea level, 500 m cells, 10TM): the provincial
framework (62 units from the ground down to the Precambrian) and detailed
models of the Duvernay, Montney and Cardium formations. The Duvernay was laid
down in two shale basins, East and West, between the Leduc reefs and the
carbonate platforms they grew on (the shelf); the model's own extents and the
framework's Leduc extent draw that shelf.

    python3 build_ags_models.py --ags /Volumes/<drive>/.../GFM-of-AB --out ~/dev/fracview-models

writes, into a folder outside the repo (the local server mounts it at
data/models/; it is public data, Open Government Licence - Alberta):

  index.json            the grid, the packs and their layers, the tiles there are
  tiles/<pack>/<tx>-<ty>.bin
                        gzip of: b'FVM1', uint16 layers, uint16 size, then each
                        layer's size x size int16 (row 0 the south row), metres
                        above sea level, -32768 where the layer has no value.
                        A pack marked "delta" keeps layer k > 0 as metres below
                        layer k - 1 instead: its horizons are continuous, so most
                        of those are 0 and the tiles squeeze small.
  shelf.geojson         the Duvernay's shale basins, Leduc reefs and platforms
                        (the carbonate shelf), the West Shale Basin's carbonate
                        zone, the Duvernay and Cooking Lake extents, lon/lat.

Every grid lands on the province's 500 m grid (x0 165300, y0 5415050, 1426 x
2523 cells); a model on another origin is resampled onto it bilinearly (a cell
takes no value where the nearest source cell has none, so an edge stays put).
One grid is held at a time; the packs are built through a disk-backed array,
so the build stays well under 200 MB.
"""
import argparse
import gzip
import io
import json
import math
import os
import re
import struct
import sys
import tempfile
import zipfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "grids"))
from shp2ndjson import dbf_reader  # noqa: E402

GRID = {"x0": 165300.0, "y0": 5415050.0, "cell": 500.0, "ncols": 1426, "nrows": 2523}
TILE = 64
NODATA = -32768
# 10TM (Alberta): NAD83, transverse Mercator about 115 W, scale 0.9992
TM = {"lon0": -115.0, "k0": 0.9992, "fe": 500000.0, "fn": 0.0}
_A, _F = 6378137.0, 1 / 298.257222101

OGL = ("Contains information licensed under the Open Government Licence - Alberta. "
       "Source: Alberta Energy Regulator / Alberta Geological Survey.")


# ---------- 10TM <-> lon/lat (GRS80; Snyder's series, well under a metre here) ----------
def tm_inverse(e, n, tm=TM):
    e2 = _F * (2 - _F)
    ep2 = e2 / (1 - e2)
    k0 = tm["k0"]
    m = (n - tm["fn"]) / k0
    mu = m / (_A * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * math.sin(4 * mu)
          + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    s, c, t = math.sin(p1), math.cos(p1), math.tan(p1)
    c1, t1 = ep2 * c * c, t * t
    n1 = _A / math.sqrt(1 - e2 * s * s)
    r1 = _A * (1 - e2) / (1 - e2 * s * s) ** 1.5
    d = (e - tm["fe"]) / (n1 * k0)
    lat = p1 - (n1 * t / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * ep2) * d ** 4 / 24
                                + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * ep2 - 3 * c1 * c1) * d ** 6 / 720)
    lon = (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * ep2 + 24 * t1 * t1) * d ** 5 / 120) / c
    return math.degrees(lat), tm["lon0"] + math.degrees(lon)


def tm_forward(lat, lon, tm=TM):
    """lon/lat -> (easting, northing); the browser (geo-models.js) does the same"""
    e2 = _F * (2 - _F)
    ep2 = e2 / (1 - e2)
    k0 = tm["k0"]
    p, dl = math.radians(lat), math.radians(lon - tm["lon0"])
    s, c, t = math.sin(p), math.cos(p), math.tan(p)
    n = _A / math.sqrt(1 - e2 * s * s)
    tt, cc, a = t * t, ep2 * c * c, dl * c
    m = _A * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * p - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * math.sin(2 * p)
              + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * math.sin(4 * p) - (35 * e2 ** 3 / 3072) * math.sin(6 * p))
    x = k0 * n * (a + (1 - tt + cc) * a ** 3 / 6 + (5 - 18 * tt + tt * tt + 72 * cc - 58 * ep2) * a ** 5 / 120)
    y = k0 * (m + n * t * (a * a / 2 + (5 - tt + 9 * cc + 4 * cc * cc) * a ** 4 / 24 + (61 - 58 * tt + tt * tt + 600 * cc - 330 * ep2) * a ** 6 / 720))
    return tm["fe"] + x, tm["fn"] + y


# ---------- reading the grids ----------
def read_ascii_grid(fh):
    """An Esri ASCII grid -> (header dict, float32 array, row 0 = NORTH), NaN for no data."""
    hdr = {}
    while len(hdr) < 6:
        line = fh.readline()
        if not line:
            raise ValueError("short ASCII grid header")
        k, v = line.split()[:2]
        hdr[k.decode("latin-1").lower() if isinstance(k, bytes) else k.lower()] = float(v)
    raw = fh.read()
    if isinstance(raw, bytes):
        raw = raw.decode("latin-1")
    nr, nc = int(hdr["nrows"]), int(hdr["ncols"])
    a = np.fromstring(raw, sep=" ", dtype=np.float32)  # noqa: NPY201 (text mode is not deprecated)
    if a.size != nr * nc:
        raise ValueError(f"grid holds {a.size} values, header says {nr} x {nc}")
    a = a.reshape(nr, nc)
    nd = hdr.get("nodata_value")
    if nd is not None:
        a[a == nd] = np.nan
    x0 = hdr.get("xllcorner", hdr.get("xllcenter", 0) - hdr["cellsize"] / 2)
    y0 = hdr.get("yllcorner", hdr.get("yllcenter", 0) - hdr["cellsize"] / 2)
    return {"x0": x0, "y0": y0, "cell": hdr["cellsize"], "ncols": nc, "nrows": nr}, a


def open_source(ags, src):
    """A source is a path under the AGS folder, or (zip path, member) for one inside a zip."""
    if isinstance(src, (list, tuple)):
        z = zipfile.ZipFile(os.path.join(ags, src[0]))
        return z.open(src[1])
    return open(os.path.join(ags, src), "rb")


def onto_grid(hdr, a, grid=GRID):
    """A source grid (row 0 north) on the province grid (row 0 SOUTH), NaN outside it.
    The same grid: a flip. Another origin or cell: bilinear, with a cell left empty
    where the nearest source cell is empty."""
    G = grid
    if (abs(hdr["x0"] - G["x0"]) < 1e-6 and abs(hdr["y0"] - G["y0"]) < 1e-6 and hdr["cell"] == G["cell"]
            and hdr["ncols"] == G["ncols"] and hdr["nrows"] == G["nrows"]):
        return a[::-1].copy()
    out = np.full((G["nrows"], G["ncols"]), np.nan, dtype=np.float32)
    # target cells whose centres fall inside the source
    xs = G["x0"] + (np.arange(G["ncols"]) + .5) * G["cell"]
    ys = G["y0"] + (np.arange(G["nrows"]) + .5) * G["cell"]
    fc = (xs - hdr["x0"]) / hdr["cell"] - .5            # fractional source column
    fr = (ys - hdr["y0"]) / hdr["cell"] - .5            # fractional source row, from the south
    ci = np.nonzero((fc > -.5) & (fc < hdr["ncols"] - .5))[0]
    ri = np.nonzero((fr > -.5) & (fr < hdr["nrows"] - .5))[0]
    if not ci.size or not ri.size:
        return out
    src = a[::-1]                                         # row 0 south
    FC, FR = np.meshgrid(fc[ci], fr[ri])
    c0 = np.clip(np.floor(FC).astype(int), 0, hdr["ncols"] - 1)
    r0 = np.clip(np.floor(FR).astype(int), 0, hdr["nrows"] - 1)
    c1 = np.clip(c0 + 1, 0, hdr["ncols"] - 1)
    r1 = np.clip(r0 + 1, 0, hdr["nrows"] - 1)
    tx = np.clip(FC - c0, 0, 1)
    ty = np.clip(FR - r0, 0, 1)
    v00, v01, v10, v11 = src[r0, c0], src[r0, c1], src[r1, c0], src[r1, c1]
    w = [(1 - tx) * (1 - ty), tx * (1 - ty), (1 - tx) * ty, tx * ty]
    vs = [v00, v01, v10, v11]
    num = np.zeros_like(FC, dtype=np.float64)
    den = np.zeros_like(FC, dtype=np.float64)
    for vv, ww in zip(vs, w):
        ok = ~np.isnan(vv)
        num += np.where(ok, vv * ww, 0)
        den += np.where(ok, ww, 0)
    near = src[np.clip(np.rint(FR).astype(int), 0, hdr["nrows"] - 1), np.clip(np.rint(FC).astype(int), 0, hdr["ncols"] - 1)]
    val = np.where((den > 0) & ~np.isnan(near), num / np.where(den > 0, den, 1), np.nan).astype(np.float32)
    out[np.ix_(ri, ci)] = val
    return out


# ---------- the packs ----------
DV = "Duvernay-Formation/MOD_2019_02/"
MO = "Montney-Formation/Version02/MOD_2020_03/Horizons_ASCII/"
CA = "Upper-Cretaceous-Cardium-Formation/MOD_2020_01/Horizons_ASCII/"
PGF_ZIP = "Version02/MOD_2018_02.zip"
PGF_DIR = "3D_PGF_model_v2_horizons_and_extents/"

# colours: the Duvernay shale brown, its carbonate zone the blue of a limestone;
# Montney and Cardium in their periods' hues
DETAIL_PACKS = [
    {"id": "dv", "name": "Duvernay Formation", "short": "Duvernay",
     "model": "Three-Dimensional Property Model of the Duvernay Formation in Alberta (AGS MOD 2019-02)",
     "layers": [
         {"k": "dv_top", "t": "Duvernay top", "c": "#a0703c",
          "src": [DV + "West_shale_basin/Horizons_ASCII/dmh_1_D_uDv.asc", DV + "East_shale_basin/Horizons_ASCII/dmh_1_D_Dv.asc"]},
         {"k": "dv_mid", "t": "Middle Duvernay top (the carbonate zone, West Shale Basin)", "c": "#4f8fc4",
          "src": [DV + "West_shale_basin/Horizons_ASCII/dmh_2_D_mDv.asc"]},
         {"k": "dv_low", "t": "Lower Duvernay top (West Shale Basin)", "c": "#8a5a2b",
          "src": [DV + "West_shale_basin/Horizons_ASCII/dmh_3_D_lDv.asc"]},
         {"k": "dv_base", "t": "Duvernay base", "c": "#6b4524",
          "src": [DV + "West_shale_basin/Horizons_ASCII/dmh_4_D_bDv.asc", DV + "East_shale_basin/Horizons_ASCII/dmh_2_D_bDv.asc"]},
     ]},
    {"id": "mo", "name": "Montney Formation", "short": "Montney",
     "model": "3D Property Model of the Montney Formation in Alberta, Version 2 (AGS MOD 2020-03)",
     "layers": [
         {"k": "mo_u", "t": "Upper Montney top", "c": "#9b59b6", "src": [MO + "cmh_1_T_uMo.asc"]},
         {"k": "mo_m", "t": "Middle Montney top", "c": "#8e44ad", "src": [MO + "cmh_2_T_mMo.asc"]},
         {"k": "mo_lg", "t": "La Glace sandstone top", "c": "#c39bd3", "src": [MO + "cmh_3_T_Mo-lg.asc"]},
         {"k": "mo_ac", "t": "Anten coquina top", "c": "#b07cc6", "src": [MO + "cmh_4_T_Mo-ac.asc"]},
         {"k": "mo_l", "t": "Lower Montney top", "c": "#7d3c98", "src": [MO + "cmh_5_T_lMo.asc"]},
         {"k": "mo_base", "t": "Montney base (sub-Triassic unconformity)", "c": "#5b2c6f", "src": [MO + "cmh_6_subT.asc"]},
     ]},
    {"id": "ca", "name": "Cardium Formation", "short": "Cardium",
     "model": "Three-Dimensional Property Model of the Upper Cretaceous Cardium Formation (AGS MOD 2020-01)",
     "layers": [
         {"k": "ca_top", "t": "Cardium top", "c": "#5aa83c", "src": [CA + "cmh_1_K_Ca_top.asc"]},
         {"k": "ca_base", "t": "Cardium base", "c": "#3e7f28", "src": [CA + "cmh_2_K_Ca_base.asc"]},
     ]},
]

# the framework's units by age, in the colours geologists use for periods
AGE_COLOURS = {"Q": "#e8d86a", "Pg": "#f2a25c", "K": "#7cbf52", "J": "#3fb3c8", "T": "#9a5ab0",
               "P": "#e0604a", "M": "#6f9a6a", "D": "#c9934a", "E": "#8fbf9f", "C": "#7aa6b8", "PreC": "#d8578f"}
AGE_WORDS = [("Cretaceous/Paleogene", "K"), ("Cretaceous/Jurassic", "J"), ("Jurassic/Permian/Carboniferous", "P"),
             ("Paleogene", "Pg"), ("Cretaceous", "K"), ("Jurassic", "J"), ("Triassic", "T"), ("Mississippian", "M"),
             ("Devonian interval of Elk Point", "E"), ("Devonian", "D"), ("Precambrian", "PreC")]
SHORT = {"01": "Surficial sediments (top: the ground)", "54": "Duvernay / Muskwa", "55": "Leduc (reefs and platforms)",
         "56": "Cooking Lake (platform)", "61": "Elk Point Group to the Cambrian", "62": "Precambrian",
         "35": "Mannville Group (and Spirit River, lower Loon River)", "38": "Wabiskaw, Bluesky, Gething and Cadomin",
         "49b": "Ellis, Ishbel, Stoddart and Rundle groups", "43": "Upper Montney (lower Doig siltstone)",
         "06": "Horseshoe Canyon, St. Mary River and others", "09": "Lower Bearpaw (A)", "11": "Lower Bearpaw (B, below the Strathmore)",
         "12": "Belly River Group (undifferentiated)", "22": "Kaskapau (A, above the Second White Specks)",
         "25": "Kaskapau (B, below the Cardium)", "26": "Second White Specks, Belle Fourche and Fish Scales",
         "27": "Second White Specks and Kaskapau (above the Dunvegan)", "30": "Upper Shaftesbury (Fish Scales zone)",
         "33": "Viking, Bow Island, Pelican and Peace River", "34": "Joli Fou (and the Harmon Member)",
         "37": "Clearwater (less the Wabiskaw)", "46": "Lower Montney (A, below La Glace)", "47": "Anten coquina member",
         "48": "Lower Montney (B, below the Anten coquina)", "51": "Wabamun Group", "53": "Ireton, Fort Simpson and Grosmont"}


def shade(hex_colour, f):
    """a colour lightened (f > 0) or darkened (f < 0) by a fraction"""
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    if f >= 0:
        r, g, b = (round(v + (255 - v) * f) for v in (r, g, b))
    else:
        r, g, b = (round(v * (1 + f)) for v in (r, g, b))
    return "#%02x%02x%02x" % (r, g, b)


def pgf_units(desc_text):
    """the framework's continuous horizons in order: [(code, file, name, age)]"""
    out = []
    for line in desc_text.splitlines():
        m = re.match(r"(cmh_(\d+[ab]?)_[^\t]+?_top\.asc)\t\s*Continuous model horizon of the (.+?)\s+top\s*$", line.strip())
        if not m:
            continue
        f, code, what = m.groups()
        age = next((a for w, a in AGE_WORDS if what.startswith(w)), "Q")
        name = what
        for w, _ in AGE_WORDS:
            if name.startswith(w + " "):
                name = name[len(w) + 1:]
                break
        name = re.sub(r"\s+formations?\s+interval$|\s+formations?$|\s+Formation$", "", name)
        name = SHORT.get(code, name[0].upper() + name[1:])
        out.append((code, f, name, age, what))
    return out


def pgf_pack(desc_text):
    units = pgf_units(desc_text)
    n_age = {}
    layers = []
    for code, f, name, age, what in units:
        i = n_age.get(age, 0)
        n_age[age] = i + 1
        layers.append({"k": "pgf_" + code, "t": name, "d": what[0].upper() + what[1:], "age": age, "unit": True,
                       "c": shade(AGE_COLOURS.get(age, "#999999"), (.22 if i % 2 else -.12) if i else 0),
                       "src": [[PGF_ZIP, PGF_DIR + "Continuous_Model_Horizons/" + f]]})
    # the Leduc and Duvernay keep the shelf's colours, so the two packs read alike
    for L in layers:
        if L["k"] == "pgf_54":
            L["c"] = "#a0703c"
        if L["k"] == "pgf_55":
            L["c"] = "#3d8fd6"
        if L["k"] == "pgf_56":
            L["c"] = "#7fb2de"
    return {"id": "pgf", "name": "Provincial geological framework", "short": "Framework",
            "model": "3D Provincial Geological Framework Model of Alberta, Version 2 (AGS MOD 2018-02)",
            "delta": True, "layers": layers}


# ---------- writing ----------
def tile_bytes(stack):
    """[layers, size, size] int16 -> the gzip'd tile file"""
    n, s, _ = stack.shape
    raw = b"FVM1" + struct.pack("<HH", n, s) + np.ascontiguousarray(stack, dtype="<i2").tobytes()
    return gzip.compress(raw, 9, mtime=0)


def read_tile(blob):
    """the inverse of tile_bytes (for tests and checks)"""
    if blob[:2] == b"\x1f\x8b":
        blob = gzip.decompress(blob)
    assert blob[:4] == b"FVM1"
    n, s = struct.unpack("<HH", blob[4:8])
    return np.frombuffer(blob[8:], dtype="<i2").reshape(n, s, s)


def to_i16(a):
    out = np.where(np.isnan(a), NODATA, np.clip(np.rint(a), -32767, 32767)).astype(np.int16)
    return out


def build_pack(ags, pack, out_dir, work, log=print, grid=GRID, tile=TILE):
    """every layer of a pack on the grid, cut into tiles; returns the pack's index entry"""
    nl = len(pack["layers"])
    shape = (nl, grid["nrows"], grid["ncols"])
    mm = np.memmap(os.path.join(work, pack["id"] + ".i16"), dtype=np.int16, mode="w+", shape=shape)
    mm[:] = NODATA
    prev = None
    entry = {k: v for k, v in pack.items() if k != "layers"}
    entry["layers"] = []
    for li, L in enumerate(pack["layers"]):
        a = None
        for src in L["src"]:
            with open_source(ags, src) as fh:
                hdr, g = read_ascii_grid(fh)
            g = onto_grid(hdr, g, grid)
            a = g if a is None else np.where(np.isnan(a), g, a)
            del g
        valid = ~np.isnan(a)
        info = {k: v for k, v in L.items() if k != "src"}
        info["cells"] = int(valid.sum())
        if valid.any():
            info["range"] = [int(np.nanmin(a)), int(np.nanmax(a))]
        if pack.get("delta") and li:
            # continuous horizons: metres below the one above (0 where the unit above is absent)
            d = np.where(valid & ~np.isnan(prev), prev - a, np.nan)
            lost = int((valid & np.isnan(prev)).sum())
            if lost:
                info["dropped"] = lost
            mm[li] = to_i16(d)
        else:
            mm[li] = to_i16(a)
        prev = a
        entry["layers"].append(info)
        log(f"  {pack['id']} {L['k']}: {info['cells']:,} cells" + (f", range {info.get('range')}" if valid.any() else ""))
    mm.flush()
    # tiles: one file per tile with every layer, where any layer has a value
    tdir = os.path.join(out_dir, "tiles", pack["id"])
    os.makedirs(tdir, exist_ok=True)
    tiles, size = [], 0
    for ty in range(math.ceil(grid["nrows"] / tile)):
        for tx in range(math.ceil(grid["ncols"] / tile)):
            r0, c0 = ty * tile, tx * tile
            blk = np.full((nl, tile, tile), NODATA, dtype=np.int16)
            part = mm[:, r0:r0 + tile, c0:c0 + tile]
            blk[:, :part.shape[1], :part.shape[2]] = part
            if pack.get("delta"):
                has = (blk[0] != NODATA).any()
            else:
                has = (blk != NODATA).any()
            if not has:
                continue
            b = tile_bytes(blk)
            with open(os.path.join(tdir, f"{tx}-{ty}.bin"), "wb") as f:
                f.write(b)
            tiles.append(f"{tx}-{ty}")
            size += len(b)
    del mm
    os.remove(os.path.join(work, pack["id"] + ".i16"))
    entry["tiles"] = tiles
    entry["bytes"] = size
    log(f"  {pack['id']}: {len(tiles)} tiles, {size / 1e6:.1f} MB")
    return entry


# ---------- the shelf: extents as lon/lat polygons ----------
def shp_polygons(fh):
    """a shapefile's polygon records (types 5, 15, 25) -> [[ring [[x, y], ...], ...]] per record"""
    data = fh.read()
    o = 100
    out = []
    while o + 8 <= len(data):
        ln = struct.unpack(">i", data[o + 4:o + 8])[0] * 2
        body = data[o + 8:o + 8 + ln]
        o += 8 + ln
        st = struct.unpack("<i", body[:4])[0]
        if st not in (5, 15, 25):
            out.append(None)
            continue
        nparts, npts = struct.unpack("<ii", body[36:44])
        parts = struct.unpack(f"<{nparts}i", body[44:44 + 4 * nparts])
        p0 = 44 + 4 * nparts
        flat = struct.unpack(f"<{2 * npts}d", body[p0:p0 + 16 * npts])
        rings = []
        for i in range(nparts):
            a = parts[i]
            b = parts[i + 1] if i + 1 < nparts else npts
            rings.append([(flat[2 * j], flat[2 * j + 1]) for j in range(a, b)])
        out.append(rings)
    return out


def simplify(ring, tol):
    """Douglas-Peucker on a closed ring of (x, y) metres"""
    if len(ring) < 5:
        return ring
    keep = [False] * len(ring)
    keep[0] = keep[-1] = True
    stack = [(0, len(ring) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = ring[a]
        bx, by = ring[b]
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy)
        best, bi = -1, -1
        for i in range(a + 1, b):
            px, py = ring[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / L if L else math.hypot(px - ax, py - ay)
            if d > best:
                best, bi = d, i
        if best > tol:
            keep[bi] = True
            stack += [(a, bi), (bi, b)]
    out = [p for p, k in zip(ring, keep) if k]
    return out if len(out) >= 4 else ring


def ring_area(r):
    return sum(r[i][0] * r[i + 1][1] - r[i + 1][0] * r[i][1] for i in range(len(r) - 1)) / 2


def polygons_to_feature(rings, props, tol=60.0):
    """rings in 10TM -> a GeoJSON (Multi)Polygon in lon/lat; clockwise rings are outers"""
    polys = []
    for r in rings:
        if len(r) < 4:
            continue
        r = simplify(r, tol)
        if abs(ring_area(r)) < (tol * tol):
            continue
        ll = [[round(lon, 5), round(lat, 5)] for lat, lon in (tm_inverse(x, y) for x, y in r)]
        if ring_area(r) < 0 or not polys:          # shapefile outers run clockwise
            polys.append([ll])
        else:
            polys[-1].append(ll)
    if not polys:
        return None
    geom = {"type": "Polygon", "coordinates": polys[0]} if len(polys) == 1 else {"type": "MultiPolygon", "coordinates": polys}
    return {"type": "Feature", "geometry": geom, "properties": props}


SHELF = [
    # (kind, name, source shapefile (folder path or zip member, no extension), what it is)
    ("basin", "West Shale Basin", DV + "West_shale_basin/Extents_SHP/AB_D_Dv_3D_PM_WSB_model_extent",
     "The Duvernay model's West Shale Basin: the Duvernay shales west of the Rimbey-Meadowbrook reef trend"),
    ("basin", "East Shale Basin", DV + "East_shale_basin/Extents_SHP/AB_D_Dv_3D_PM_ESB_model_extent",
     "The Duvernay model's East Shale Basin: the Duvernay shales between the reef trend and the Grosmont shelf"),
    ("carb", "Carbonate zone (middle Duvernay)", DV + "West_shale_basin/Extents_SHP/AB_D_Dv_3D_PM_WSB_carbonate_zone_extent",
     "Where the West Shale Basin's middle Duvernay is a carbonate zone"),
    ("reef", "Leduc reef", DV + "West_shale_basin/Extents_SHP/AB_D_Dv_3D_PM_WSB_leduc_reefs_extent",
     "A Leduc reef inside the Duvernay model, where the Duvernay is absent"),
    ("reef", "Leduc reef", DV + "East_shale_basin/Extents_SHP/AB_D_Dv_3D_PM_ESB_leduc_reefs_extent",
     "A Leduc reef inside the Duvernay model, where the Duvernay is absent"),
    ("leduc", "Leduc Formation (reefs and platforms)", (PGF_ZIP, PGF_DIR + "Discrete_Model_Extents/dme_55_D_Ld"),
     "Where the provincial framework has the Leduc Formation: the reefs and carbonate platforms, the shelf"),
    ("duvernay", "Duvernay / Muskwa", (PGF_ZIP, PGF_DIR + "Discrete_Model_Extents/dme_54_D_Dv_Mu"),
     "Where the provincial framework has the Duvernay / Muskwa interval"),
    ("cooking", "Cooking Lake platform", (PGF_ZIP, PGF_DIR + "Discrete_Model_Extents/dme_56_D_CL"),
     "Where the provincial framework has the Cooking Lake Formation, the platform under the Leduc"),
]


def read_shape(ags, src):
    if isinstance(src, tuple):
        z = zipfile.ZipFile(os.path.join(ags, src[0]))
        return shp_polygons(io.BytesIO(z.read(src[1] + ".shp")))
    with open(os.path.join(ags, src + ".shp"), "rb") as fh:
        return shp_polygons(fh)


def build_shelf(ags, out_dir, log=print, tol=60.0):
    feats = []
    for kind, name, src, what in SHELF:
        try:
            recs = read_shape(ags, src)
        except (OSError, KeyError) as e:
            log(f"  shelf: {name}: {e}")
            continue
        n = 0
        for rings in recs:
            if not rings:
                continue
            f = polygons_to_feature(rings, {"kind": kind, "name": name, "what": what}, tol)
            if f:
                feats.append(f)
                n += 1
        log(f"  shelf: {name}: {n} polygons")
    with open(os.path.join(out_dir, "shelf.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats, "credit": OGL}, f, separators=(",", ":"))
    return len(feats)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ags", required=True, help="the GFM-of-AB folder (read only)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--packs", default="dv,mo,ca,pgf", help="which packs (dv, mo, ca, pgf)")
    ap.add_argument("--work", default=None, help="scratch folder for the disk-backed grids")
    a = ap.parse_args(argv)
    out = os.path.expanduser(a.out)
    os.makedirs(out, exist_ok=True)
    work = a.work or tempfile.mkdtemp(prefix="ags-")
    want = a.packs.split(",")
    idx_path = os.path.join(out, "index.json")
    idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {}
    packs = {p["id"]: p for p in idx.get("packs", [])}
    specs = [p for p in DETAIL_PACKS if p["id"] in want]
    if "pgf" in want:
        z = zipfile.ZipFile(os.path.join(a.ags, PGF_ZIP))
        desc = z.read(PGF_DIR + "Metadata/3D_PGF_model_v2_horizons_and_extents_descriptions.txt").decode("latin-1")
        specs.append(pgf_pack(desc))
    for spec in specs:
        print(f"{spec['id']}: {spec['name']}")
        packs[spec["id"]] = build_pack(a.ags, spec, out, work)
        json.dump(index_doc(packs), open(idx_path, "w"), indent=1)
    print("shelf:")
    build_shelf(a.ags, out)
    json.dump(index_doc(packs), open(idx_path, "w"), indent=1)
    print("done:", out)


def index_doc(packs):
    order = ["dv", "mo", "ca", "pgf"]
    return {"v": 1, "proj": {"name": "10TM (NAD83, Alberta)", **TM}, "grid": {**GRID, "tile": TILE},
            "nodata": NODATA, "units": "metres above sea level",
            "packs": sorted(packs.values(), key=lambda p: order.index(p["id"]) if p["id"] in order else 9),
            "shelf": "shelf.geojson", "credit": OGL,
            "source": "Alberta Geological Survey models: MOD 2018-02 (provincial framework v2), MOD 2019-02 (Duvernay), "
                      "MOD 2020-03 (Montney v2), MOD 2020-01 (Cardium)"}


if __name__ == "__main__":
    main()
