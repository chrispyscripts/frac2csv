#!/usr/bin/env python3
"""The Alberta Geological Survey's Duvernay property model (AGS MOD 2019-02)
in FracView: along every Alberta well that passes through the Duvernay, and as
maps of the formation.

The model is two 3D grids, the West and East Shale Basins, of 500 m columns
cut into thin layers (248 in the West, 99 in the East), each cell with the mean
and standard deviation of 100 simulations of total organic carbon (TOC, wt %),
porosity and carbonate (volume fractions) and a facies code: upper Duvernay
shale, middle Duvernay carbonate and lower Duvernay shale in the West basin,
shale in the East, and the Leduc reefs.  Per column it adds the pressure
gradient, temperature gradient and condensate-gas ratio (CGR).  The AGS ships
it as iMOD IDF grids, one a layer, and as text.  (Its gas-oil ratio is left
out: the text file's runs from no-data (-9999) and 0 to billions of m3/m3.)

    python3 build_dv_model.py --model <...>/Duvernay-Formation/MOD_2019_02 \
        --set ~/dev/fracview-sk-ab2 [--maps ~/dev/fracview-models]

--set   every Alberta well of the set (pad files, prov AB) whose path passes
        through the model: its path is followed every 2 m of MD (the logs'
        bin) and each point takes the cell it is in, by its elevation (the
        well's KB elevation less its TVD) between the layer horizons.  The
        pad file's well gains `model` -- {src, bin, md0, n, types: {m:toc,
        m:phi, m:carb, m:zone}} (TOC wt %, porosity and carbonate %, the
        facies code) -- which logs.js offers beside the logs; the well (pad
        file and well file) gains `dv_model`, a summary of the points: the
        zone it spends the most metres in, metres per zone, the mean TOC,
        porosity, carbonate (and their simulations' spread) and the column
        properties.  The set's index gains the m: types, scales and zone
        names.  Run it again: every Alberta well's model is rebuilt.
--maps  writes dv_props.json and dv_props/<property>-<light|dark>.png into the
        models folder (outside the repo; the server mounts it at
        data/models/): each 3D property's thickness-weighted mean over the
        layers, and the column properties, resampled onto Web Mercator so the
        map lays them on as images.

The model is public data (Open Government Licence - Alberta; the AER/AGS is
named wherever it is shown).  It is a model: each value is the mean of its
simulations in a 500 m cell, not a measurement at the well, and the vertical
datums (KB elevation vs CGVD2013) can differ by under a metre.
"""
import argparse
import glob
import json
import math
import os
import re
import struct
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_ags_models import OGL, TM, _A, _F, tm_inverse  # noqa: E402

SRC = "AGS MOD 2019-02"
MODEL = "Three-Dimensional Property Model of the Duvernay Formation in Alberta (AGS MOD 2019-02)"
BIN = 2.0
BASINS = (("West", "West_shale_basin"), ("East", "East_shale_basin"))
FACIES = {10: "upper Duvernay shale", 9: "middle Duvernay carbonate", 8: "lower Duvernay shale",
          3: "East Shale Basin shale", 4: "Leduc reef"}
# 3D properties: key, iMOD folder, factor (to wt % or %), digits kept
PROPS = (("toc", "property_toc_mean", 1.0, 2), ("toc_sd", "property_toc_stdev", 1.0, 2),
         ("phi", "property_phi_mean", 100.0, 2), ("phi_sd", "property_phi_stdev", 100.0, 2),
         ("carb", "property_carb_mean", 100.0, 1), ("carb_sd", "property_carb_stdev", 100.0, 1),
         ("facies", "property_facies", None, 0))
# column properties: key, IDF in properties_2d
PROPS2 = (("pgrad", "PROPERTY_PGRAD_MEAN.IDF"), ("tgrad", "PROPERTY_TGRAD_MEAN.IDF"),
          ("cgr", "PROPERTY_CGR_MEAN.IDF"))
TYPES = {"m:toc": {"t": "TOC (AGS model)", "u": "wt %"},
         "m:phi": {"t": "Porosity (AGS model)", "u": "%"},
         "m:carb": {"t": "Carbonate (AGS model)", "u": "%"},
         "m:zone": {"t": "Duvernay zone (AGS model)", "u": ""}}
MAPS = (("toc", "TOC", "wt %", "mean over the Duvernay's thickness"),
        ("phi", "Porosity", "%", "mean over the Duvernay's thickness"),
        ("carb", "Carbonate", "%", "mean over the Duvernay's thickness"),
        ("pgrad", "Pressure gradient", "kPa/m", "the formation's"),
        ("tgrad", "Temperature gradient", "°C/km", "the formation's"),
        ("cgr", "Condensate-gas ratio", "m³/10⁶m³", "the formation's"))
# one hue, light (little) to dark (much); on the dark map the other way round
RAMP = {"light": ["#fbe6d6", "#f7bf98", "#f0915c", "#eb6834", "#c24a1c", "#8f3210", "#5c1f09"],
        "dark": ["#3a1d10", "#6b2f14", "#a2421a", "#d95926", "#f08a52", "#f7b688", "#fde0c8"]}


# ---------- iMOD IDF grids ----------
class Idf:
    """An equidistant iMOD IDF grid's header: row 0 is the NORTH row."""

    def __init__(self, path):
        with open(path, "rb") as fh:
            b = fh.read(52)
        lahey, self.nc, self.nr = struct.unpack("<3i", b[:12])
        if lahey != 1271:
            raise ValueError("not a single-precision IDF: " + path)
        self.xmin, self.xmax, self.ymin, self.ymax = struct.unpack("<4f", b[12:28])
        if b[40]:
            raise ValueError("non-equidistant IDF: " + path)
        self.dx, self.dy = struct.unpack("<2f", b[44:52])
        self.path = path

    def same(self, o):
        return (self.nc, self.nr, self.xmin, self.ymax, self.dx) == (o.nc, o.nr, o.xmin, o.ymax, o.dx)

    def cell(self, x, y):
        """(col, row, inside) for 10TM points"""
        c = np.floor((x - self.xmin) / self.dx).astype(np.int64)
        r = np.floor((self.ymax - y) / self.dy).astype(np.int64)
        ok = (c >= 0) & (c < self.nc) & (r >= 0) & (r < self.nr)
        return np.where(ok, c, 0), np.where(ok, r, 0), ok


def read_idf(path, g=None):
    g = g or Idf(path)
    a = np.fromfile(path, dtype="<f4", offset=52, count=g.nc * g.nr)
    if a.size != g.nc * g.nr:
        raise ValueError("short IDF: " + path)
    a = a.reshape(g.nr, g.nc).astype(np.float32)
    a[~np.isfinite(a) | (np.abs(a) > 1e29)] = np.nan
    return a


def numbered(folder):
    """{layer number: path} for the IDFs in a folder named <n>_..."""
    out = {}
    for p in glob.glob(os.path.join(folder, "*.IDF")) + glob.glob(os.path.join(folder, "*.idf")):
        m = re.match(r"(\d+)_", os.path.basename(p))
        if m:
            out[int(m.group(1))] = p
    return out


class Basin:
    def __init__(self, name, folder):
        self.name, self.folder = name, folder
        imod = os.path.join(folder, "iMOD")
        self.horizons = numbered(os.path.join(imod, "layer_horizons"))
        self.nh = max(self.horizons)
        if sorted(self.horizons) != list(range(1, self.nh + 1)):
            raise ValueError(f"{name}: layer horizons are not numbered 1..{self.nh}")
        self.props = {}
        for key, sub, _f, _d in PROPS:
            files = numbered(os.path.join(imod, sub))
            if sorted(files) != list(range(1, self.nh)):
                raise ValueError(f"{name}: {sub} does not hold layers 1..{self.nh - 1}")
            self.props[key] = files
        self.g = Idf(self.horizons[1])
        self.top = read_idf(self.horizons[1], self.g)
        self.base = read_idf(self.horizons[self.nh], self.g)
        self.cols = {}
        for key, name2 in PROPS2:
            if name2:
                p = os.path.join(imod, "properties_2d", name2)
                if os.path.exists(p):
                    gi = Idf(p)
                    if not gi.same(self.g):
                        raise ValueError(f"{name}: {name2} is on another grid")
                    self.cols[key] = read_idf(p, gi)


# ---------- projections ----------
def tm_forward_np(lat, lon, tm=TM):
    """lon/lat arrays -> 10TM easting, northing (build_ags_models.tm_forward, vectorised)"""
    e2 = _F * (2 - _F)
    ep2 = e2 / (1 - e2)
    k0 = tm["k0"]
    p, dl = np.radians(lat), np.radians(lon - tm["lon0"])
    s, c, t = np.sin(p), np.cos(p), np.tan(p)
    n = _A / np.sqrt(1 - e2 * s * s)
    tt, cc, a = t * t, ep2 * c * c, dl * c
    m = _A * ((1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256) * p - (3 * e2 / 8 + 3 * e2 ** 2 / 32 + 45 * e2 ** 3 / 1024) * np.sin(2 * p)
              + (15 * e2 ** 2 / 256 + 45 * e2 ** 3 / 1024) * np.sin(4 * p) - (35 * e2 ** 3 / 3072) * np.sin(6 * p))
    x = k0 * n * (a + (1 - tt + cc) * a ** 3 / 6 + (5 - 18 * tt + tt * tt + 72 * cc - 58 * ep2) * a ** 5 / 120)
    y = k0 * (m + n * t * (a * a / 2 + (5 - tt + 9 * cc + 4 * cc * cc) * a ** 4 / 24 + (61 - 58 * tt + tt * tt + 600 * cc - 330 * ep2) * a ** 6 / 720))
    return tm["fe"] + x, tm["fn"] + y


# ---------- the wells ----------
def well_points(w):
    """(mds, lat, lon, z) at the bin centres along a well's path, or None"""
    W, T = w.get("well") or {}, w.get("trajectory") or {}
    md, tvd, lat, lon = (T.get(k) for k in ("md", "tvd", "lat", "lon"))
    if not md or not tvd or not lat or not lon or len(md) < 2:
        return None
    elev = W.get("elev_m")
    if elev is None:
        return None
    md, tvd, lat, lon = (np.asarray(v, dtype=np.float64) for v in (md, tvd, lat, lon))
    j = np.arange(0, int(math.ceil(md[-1] / BIN)))
    mds = (j + 0.5) * BIN
    mds = mds[(mds >= md[0]) & (mds <= md[-1])]
    if not mds.size:
        return None
    return (mds, np.interp(mds, md, lat), np.interp(mds, md, lon), float(elev) - np.interp(mds, md, tvd))


def sample(basins, wells, log=print):
    """wells: [(key, w)] -> {key: {mds, vals: {prop: array}, basin}} for the
    wells with points inside the model"""
    zmax = max(float(np.nanmax(b.top)) for b in basins) + 1
    zmin = min(float(np.nanmin(b.base)) for b in basins) - 1
    keys, MD, X, Y, Z = [], [], [], [], []
    for key, w in wells:
        pts = well_points(w)
        if pts is None:
            continue
        mds, la, lo, z = pts
        k = (z <= zmax) & (z >= zmin)
        if not k.any():
            continue
        x, y = tm_forward_np(la[k], lo[k])
        # keep only the points inside some basin's columns, between its top and base
        near = np.zeros(x.size, bool)
        for b in basins:
            c, r, ok = b.g.cell(x, y)
            zz = z[k]
            near |= ok & (zz <= b.top[r, c] + 1) & (zz >= b.base[r, c] - 1)
        if not near.any():
            continue
        keys.append((key, int(near.sum())))
        MD.append(mds[k][near]); X.append(x[near]); Y.append(y[near]); Z.append(z[k][near])
    if not keys:
        return {}
    MD, X, Y, Z = (np.concatenate(a) for a in (MD, X, Y, Z))
    owner = np.repeat(np.arange(len(keys)), [n for _, n in keys])
    P = MD.size
    vals = {key: np.full(P, np.nan, np.float32) for key, *_ in PROPS}
    cols = {key: np.full(P, np.nan, np.float32) for key, _ in PROPS2}
    basin_of = np.full(P, -1, np.int8)
    for bi, b in enumerate(basins):
        c, r, ok = b.g.cell(X, Y)
        free = basin_of < 0
        top, base = b.top[r, c], b.base[r, c]
        inside = ok & free & (Z <= top) & (Z >= base)
        idx = np.nonzero(inside)[0]
        log(f"  {b.name}: {idx.size:,} points inside, {len(set(owner[idx].tolist())):,} wells")
        if not idx.size:
            continue
        basin_of[idx] = bi
        ci, ri, zi = c[idx], r[idx], Z[idx]
        # the layer each point is in: the horizons at or above it, counted
        cnt = np.zeros(idx.size, np.int32)
        for k in range(1, b.nh + 1):
            h = read_idf(b.horizons[k], b.g)[ri, ci]
            cnt += (h >= zi)
        cnt = np.clip(cnt, 1, b.nh - 1)
        order = np.argsort(cnt, kind="stable")
        bounds = np.searchsorted(cnt[order], np.arange(1, b.nh + 1))
        for key, _sub, f, _d in PROPS:
            for k in range(1, b.nh):
                sel = order[bounds[k - 1]:bounds[k]]
                if not sel.size:
                    continue
                v = read_idf(b.props[key][k], b.g)[ri[sel], ci[sel]]
                vals[key][idx[sel]] = v * f if f else v
        for key, grid in b.cols.items():
            cols[key][idx] = grid[ri, ci]
    out = {}
    starts = np.concatenate([[0], np.cumsum([n for _, n in keys])])
    for i, (key, n) in enumerate(keys):
        s = slice(starts[i], starts[i + 1])
        hit = basin_of[s] >= 0
        if not hit.any():
            continue
        out[key] = {"mds": MD[s][hit], "vals": {k: v[s][hit] for k, v in vals.items()},
                    "cols": {k: v[s][hit] for k, v in cols.items()},
                    "basin": basins[int(np.bincount(basin_of[s][hit]).argmax())].name}
    return out


def rnd(v, d):
    return None if v is None or not np.isfinite(v) else (int(round(float(v))) if d == 0 else round(float(v), d))


def track_of(got):
    """the `model` a pad file's well carries"""
    j = np.floor(got["mds"] / BIN).astype(np.int64)
    j0 = int(j.min())
    n = int(j.max()) - j0 + 1
    types = {}
    for k, key, d in (("m:toc", "toc", 2), ("m:phi", "phi", 2), ("m:carb", "carb", 1), ("m:zone", "facies", 0)):
        arr = [None] * n
        for jj, v in zip(j, got["vals"][key]):
            arr[jj - j0] = rnd(v, d)
        if any(v is not None for v in arr):
            types[k] = arr
    return {"src": SRC, "bin": BIN, "md0": round(j0 * BIN, 3), "n": n, "types": types}


def summary(got):
    v, c = got["vals"], got["cols"]
    fac = v["facies"]
    zones = {}
    for code in np.unique(fac[np.isfinite(fac)]).astype(int):
        zones[str(code)] = round(float((fac == code).sum()) * BIN)
    s = {"src": SRC, "basin": got["basin"], "m": round(len(got["mds"]) * BIN),
         "from": round(float(got["mds"].min()) - BIN / 2, 1), "to": round(float(got["mds"].max()) + BIN / 2, 1),
         "zones": zones, "zone": int(max(zones, key=zones.get)) if zones else None}
    for key, _sub, _f, d in PROPS:
        if key != "facies":
            a = v[key][np.isfinite(v[key])]
            s[key] = rnd(a.mean(), d) if a.size else None
    for key, _ in PROPS2:
        a = c[key][np.isfinite(c[key])]
        if a.size:
            s[key] = rnd(a.mean(), 2 if key == "pgrad" else 1)
    return s


def pct(vals, q):
    a = np.sort(np.asarray(vals, dtype=np.float64))
    return float(a[min(len(a) - 1, max(0, int(round(q * (len(a) - 1)))))])


def apply_to_set(out, basins, log=print):
    ix_path = os.path.join(out, "index.json")
    ix = json.load(open(ix_path))
    pad_paths = sorted(glob.glob(os.path.join(out, "pads", "*.json")))
    log(f"reading {len(pad_paths):,} pad files")
    ab_pads, n_ab = [], [0]

    def wells():
        # one pad file at a time: only each well's sampled points are kept
        for pf in pad_paths:
            pad = json.load(open(pf))
            mine = [i for i, w in enumerate(pad.get("wells") or []) if (w.get("well") or {}).get("prov") == "AB"]
            if mine:
                ab_pads.append(pf)
                n_ab[0] += len(mine)
            for i in mine:
                yield (pf, i), pad["wells"][i]
    got = sample(basins, wells(), log)
    log(f"{n_ab[0]:,} Alberta wells on {len(ab_pads):,} pads; {len(got):,} pass through the model")
    by_pad, samples = {}, {k: [] for k in TYPES if k != "m:zone"}
    for (pf, i), g in got.items():
        by_pad.setdefault(pf, {})[i] = g
    counts = {k: 0 for k in TYPES}
    zone_wells = {}
    changed = 0
    for pf in ab_pads:
        pad = json.load(open(pf))
        mine = by_pad.get(pf, {})
        dirty = False
        for i, w in enumerate(pad.get("wells") or []):
            W = w.get("well") or {}
            if W.get("prov") != "AB":
                continue
            had = "model" in w or "dv_model" in W
            w.pop("model", None)
            W.pop("dv_model", None)
            g = mine.get(i)
            if g is not None:
                T = track_of(g)
                if T["types"]:
                    w["model"] = T
                    S = summary(g)
                    W["dv_model"] = S
                    for k, arr in T["types"].items():
                        counts[k] += 1
                        if k in samples:
                            samples[k].extend(v for v in arr[::max(1, len(arr) // 64)] if v is not None)
                    if S.get("zone") is not None:
                        zone_wells[S["zone"]] = zone_wells.get(S["zone"], 0) + 1
            if had or "model" in w:
                dirty = True
                wf = os.path.join(out, "wells", (W.get("wa") or "") + ".json")
                if W.get("wa") and os.path.exists(wf):
                    d = json.load(open(wf))
                    d.setdefault("well", {}).pop("dv_model", None)
                    if "dv_model" in W:
                        d["well"]["dv_model"] = W["dv_model"]
                    json.dump(d, open(wf, "w"), separators=(",", ":"))
        if dirty:
            json.dump(pad, open(pf, "w"), separators=(",", ":"))
            changed += 1
    for k, t in TYPES.items():
        ix["types"].pop(k, None)
        ix.get("scales", {}).pop(k, None)
        if counts[k]:
            ix["types"][k] = dict(t, wells=counts[k], model=SRC)
    for k, vals in samples.items():
        if len(vals) >= 20:
            lo, mid, hi = pct(vals, .02), pct(vals, .5), pct(vals, .98)
            if hi > lo:
                ix.setdefault("scales", {})[k] = {"lo": round(lo, 3), "p50": round(mid, 3), "hi": round(hi, 3)}
    ix["zones"] = {str(k): v for k, v in FACIES.items()}
    note = "the AGS Duvernay property model along the Alberta wells (MOD 2019-02, Open Government Licence - Alberta)"
    src = ix.get("source") or ""
    if note not in src:
        ix["source"] = (src + "; " if src else "") + note
    json.dump(ix, open(ix_path, "w"), separators=(",", ":"))
    log(f"{changed:,} pad files written; wells per type {counts}; by zone " +
        ", ".join(f"{FACIES.get(k, k)} {n:,}" for k, n in sorted(zone_wells.items(), key=lambda kv: -kv[1])))
    return {"wells": len(got), "types": counts, "zones": zone_wells}


# ---------- the maps ----------
def column_means(b, log=print):
    """each 3D property's thickness-weighted mean over the layers, per column"""
    acc = {k: np.zeros((b.g.nr, b.g.nc), np.float64) for k in ("toc", "phi", "carb")}
    wsum = {k: np.zeros((b.g.nr, b.g.nc), np.float64) for k in acc}
    f = {key: fac for key, _s, fac, _d in PROPS}
    h_prev = read_idf(b.horizons[1], b.g)
    for k in range(1, b.nh):
        h = read_idf(b.horizons[k + 1], b.g)
        thk = np.nan_to_num(h_prev - h, nan=0.0)
        thk[thk < 0] = 0
        for key in acc:
            v = read_idf(b.props[key][k], b.g) * f[key]
            ok = np.isfinite(v) & (thk > 0)
            acc[key][ok] += v[ok] * thk[ok]
            wsum[key][ok] += thk[ok]
        h_prev = h
    out = {}
    for key in acc:
        with np.errstate(invalid="ignore", divide="ignore"):
            m = acc[key] / wsum[key]
        m[wsum[key] <= 0] = np.nan
        out[key] = m.astype(np.float32)
    out.update(b.cols)
    return out


def hex_rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def colourise(v, lo, hi, stops):
    """values -> RGBA (uint8), transparent where there is none"""
    rgb = np.array([hex_rgb(s) for s in stops], np.float64)
    f = np.nan_to_num(np.clip((v - lo) / ((hi - lo) or 1), 0, 1)) * (len(stops) - 1)
    i = np.clip(np.floor(f).astype(np.int64), 0, len(stops) - 2)
    t = (f - i)[..., None]
    col = rgb[i] * (1 - t) + rgb[i + 1] * t
    out = np.zeros(v.shape + (4,), np.uint8)
    ok = np.isfinite(v)
    out[..., :3] = np.where(ok[..., None], np.round(col), 0).astype(np.uint8)
    out[..., 3] = np.where(ok, 255, 0)
    return out


def build_maps(basins, folder, width=1600, log=print):
    from PIL import Image
    grids = []
    for b in basins:
        log(f"  {b.name}: column means over {b.nh - 1} layers")
        grids.append((b, column_means(b, log)))
    # the image's lon/lat box: every basin grid's edge, projected
    lons, lats = [], []
    for b, _ in grids:
        g = b.g
        for t in np.linspace(0, 1, 41):
            for x, y in ((g.xmin + t * (g.xmax - g.xmin), g.ymin), (g.xmin + t * (g.xmax - g.xmin), g.ymax),
                         (g.xmin, g.ymin + t * (g.ymax - g.ymin)), (g.xmax, g.ymin + t * (g.ymax - g.ymin))):
                la, lo = tm_inverse(x, y)
                lats.append(la); lons.append(lo)
    w_, e_, s_, n_ = min(lons), max(lons), min(lats), max(lats)
    merc = lambda la: np.log(np.tan(np.pi / 4 + np.radians(la) / 2))  # noqa: E731
    my0, my1 = float(merc(s_)), float(merc(n_))
    height = int(round(width * (my1 - my0) / np.radians(e_ - w_)))
    px_lon = w_ + (np.arange(width) + 0.5) / width * (e_ - w_)
    px_my = my1 - (np.arange(height) + 0.5) / height * (my1 - my0)
    px_lat = np.degrees(2 * np.arctan(np.exp(px_my)) - np.pi / 2)
    LON, LAT = np.meshgrid(px_lon, px_lat)
    X, Y = tm_forward_np(LAT, LON)
    cells = [(b.g.cell(X, Y), G) for b, G in grids]
    os.makedirs(os.path.join(folder, "dv_props"), exist_ok=True)
    maps = []
    for key, title, unit, what in MAPS:
        img = np.full(X.shape, np.nan, np.float32)
        for (c, r, ok), G in cells:
            if key not in G:
                continue
            v = np.where(ok, G[key][r, c], np.nan)
            fill = np.isnan(img) & np.isfinite(v)
            img[fill] = v[fill]
        vals = img[np.isfinite(img)]
        if not vals.size:
            continue
        lo, mid, hi = (float(np.percentile(vals, q)) for q in (2, 50, 98))
        for theme, stops in RAMP.items():
            Image.fromarray(colourise(img, lo, hi, stops)).save(
                os.path.join(folder, "dv_props", f"{key}-{theme}.png"), optimize=True)
        d = 0 if abs(hi) >= 100 else 1 if abs(hi) >= 10 else 2
        maps.append({"k": key, "t": title, "u": unit, "what": what,
                     "lo": round(lo, d), "p50": round(mid, d), "hi": round(hi, d)})
        log(f"  map {key}: {title} {maps[-1]['lo']}–{maps[-1]['hi']} {unit}")
    doc = {"v": 1, "model": MODEL, "credit": OGL, "size": [width, height],
           "bounds": [[w_, n_], [e_, n_], [e_, s_], [w_, s_]],
           "ramp": RAMP, "maps": maps, "zones": {str(k): v for k, v in FACIES.items()},
           "built": time.strftime("%Y-%m-%d")}
    json.dump(doc, open(os.path.join(folder, "dv_props.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    return doc


def load_basins(model, log=print):
    basins = []
    for name, sub in BASINS:
        folder = os.path.join(model, sub)
        if os.path.isdir(folder):
            b = Basin(name, folder)
            log(f"{name} Shale Basin: {b.g.nc} x {b.g.nr} columns of {b.g.dx:g} m, {b.nh - 1} layers, "
                f"column properties {sorted(b.cols)}")
            basins.append(b)
    if not basins:
        raise SystemExit("no West_shale_basin or East_shale_basin under " + model)
    return basins


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model", required=True, help="the MOD_2019_02 folder")
    ap.add_argument("--set", help="a FracView set folder (pads/, wells/, index.json) to add the model to")
    ap.add_argument("--maps", help="the models folder to write dv_props.json and dv_props/ into")
    a = ap.parse_args(argv)
    if not a.set and not a.maps:
        ap.error("give --set, --maps or both")
    t0 = time.time()
    basins = load_basins(a.model)
    if a.set:
        apply_to_set(a.set, basins)
    if a.maps:
        build_maps(basins, a.maps)
    print(f"done in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
