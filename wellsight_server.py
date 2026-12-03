"""The local app's WellSight endpoints. localapp.py routes /api/wellsight*
here; this keeps the decoded logs and their stitched printouts in memory for
the Lab and the stacked view (logstack.html).

POST /api/wellsight            {filename, data, printout?}  decode (+ stitch)
POST /api/wellsight-printout   {id, data}                    stitch a dropped printout
POST /api/wellsight-logviewer  {id}                          print with LogViewer, stitch
POST /api/wellsight-save       {id, folder, destFolder}      write the curve track as one LAS
POST /api/wellsight-library    {folder, refresh?}            index a printouts folder
POST /api/wellsight-find       {id, folder}                  stitch the log's printout from it
GET  /api/wellsight-status                                    can LogViewer print here?
GET  /api/wellsight-view?id=                                  what the stacked view draws
GET  /api/wellsight-strip?id=&d0=&d1=&ppm=                    PNG of the strip, by depth
GET  /api/wellsight-strip.pdf?id=                             the stitched PDF
GET  /api/wellsight-header?id=                                the log's header: fields, boxes, pages
GET  /api/wellsight-header-page?id=&page=&w=                  PNG of a page of the printout
GET  /api/wellsight-header-picture?id=&n=                     a picture header stored in the log
"""
import base64
import collections
import os
import shutil
import tempfile
import threading
import uuid

import wellsight_app as wa
import wellsight_print as wp
import wellsight_logviewer as lv
import wellsight_library as lib
import wellsight_layout as wl

_KEEP = 24                      # logs held at once; the oldest goes first
# A PyMuPDF document must not be drawn from two threads at once, and the
# server answers each request on a thread of its own: the printout tiles a
# zoom asks for come in together. One at a time, from the page's display
# list, which draws a piece of a long page several times faster than the
# page itself (the page is read once, not once per tile).
_RENDER = threading.Lock()
_STORE = collections.OrderedDict()
_LOCK = threading.Lock()


def _put(rec):
    with _LOCK:
        _STORE[rec["id"]] = rec
        while len(_STORE) > _KEEP:
            _STORE.popitem(last=False)


def _get(i):
    with _LOCK:
        rec = _STORE.get(i or "")
        if rec:
            _STORE.move_to_end(rec["id"])
        return rec


def _strip_name(rec):
    return rec["payload"]["file"] + ".printout-stitched.pdf"


def _stitch(rec, pdf_bytes, source):
    p = rec["payload"]
    if p["top"] is None:
        raise wp.NoDepthScale("this log stores no depth range, so its printout cannot be placed")
    data, info = wp.stitch(pdf_bytes, p["top"], p["bottom"])
    rec["printout_raw"], rec["printout_doc"] = pdf_bytes, None    # its header pages, for the header window
    info["source"] = source
    info["file"] = _strip_name(rec)
    # For now the views show the curve track alone: the printout's
    # reference for the LAS curves. The whole strip is kept (and saved).
    info["full_width_pt"] = info["width_pt"]
    if info.get("curves_pt"):
        x0, x1 = info["curves_pt"]
        info["width_pt"] = round(x1 - x0, 1)
        info["part"] = "curves"
    else:
        info["part"] = "all"
    # Every track's place across the strip, from the log's own layout, so a
    # view can show the column of the printout a data set is drawn in (a
    # printout read on its own brings the columns it read off itself).
    # (info["turned"], from the stitch, says which way the tracks run across
    # the strip: the layout is laid that way, and the views draw each curve
    # the way the printout does, #855)
    try:
        info["tracks"] = rec["tracks"] if rec.get("tracks") is not None else \
            wl.place(wl.read_tracks(rec["native"]), info.get("lines_pt") or [],
                     info.get("curves_pt"), info["full_width_pt"],
                     wl.curve_track_title(p.get("curves")), turned=info.get("turned"))
    except Exception:  # noqa: BLE001 -- the layout is extra; the curve track still shows
        info["tracks"] = []
    info.pop("lines_pt", None)
    with _RENDER:
        rec["strip"], rec["strip_info"] = data, info
        rec["strip_doc"] = rec["strip_dl"] = rec["strip_cut"] = None
    return info


def _public(rec):
    return {"id": rec["id"], "payload": rec["payload"], "printout": rec.get("strip_info")}


def _las_file(name, data, suffix):
    """(file name, bytes) of the one LAS Save writes, named after the log
    ("0229--LOG.slg" -> "0229--LOG.las"; one read off a printout PDF ->
    "0229--LOG.from-printout.las", so it never overwrites the log's own);
    None when there is nothing to write"""
    if not data:
        return None
    return os.path.splitext(os.path.basename(name))[0] + suffix, data


def decode(req):
    data = base64.b64decode(req["data"])
    name = os.path.basename(req.get("filename") or "log.sl6")
    out = wa.read(data, name)
    rec = {"id": uuid.uuid4().hex[:12], "payload": out["payload"], "files": out["files"],
           "header": out.get("header") or {}, "native": data, "strip": None, "strip_info": None,
           "las": _las_file(name, out["files"].get(name + wa.CURVE_LAS), ".las")}
    resp = _public(rec)
    if req.get("printout"):
        try:
            _stitch(rec, base64.b64decode(req["printout"]),
                    os.path.basename(req.get("printoutName") or "printout.pdf"))
            resp["printout"] = rec["strip_info"]
        except Exception as e:  # noqa: BLE001
            resp["printoutError"] = str(e)
    else:
        # no printout dropped with it: the printouts folder may have one
        found = _from_library(rec, req.get("printoutFolder") or "")
        resp["printout"] = rec.get("strip_info")
        if found:
            resp["printoutLookup"] = found
    _put(rec)
    return 200, resp


def decode_pdf(data, name):
    """a mudlog printout PDF read on its own (mudlog_pdf_app.py), held like
    a decoded log with the PDF stitched as its printout -> the response
    /api/wellsight gives"""
    import mudlog_pdf_app as mpa
    out = mpa.read(data, name)
    tracks = []
    for t in out["reading"].get("tracks") or []:
        tracks.append({"title": t["title"], "keys": t["keys"], "x0": t["x0"], "x1": t["x1"],
                       "snapped": True, "clipped": False})
    rec = {"id": uuid.uuid4().hex[:12], "payload": out["payload"], "files": out["files"],
           "header": out.get("header") or {}, "native": None, "strip": None, "strip_info": None,
           "tracks": tracks, "las": _las_file(name, out["las"] if out["payload"]["curves"] else None,
                                             ".from-printout.las")}
    resp = _public(rec)
    try:
        _stitch(rec, bytes(data), name)
        resp["printout"] = rec["strip_info"]
    except Exception as e:  # noqa: BLE001
        resp["printoutError"] = str(e)
    _put(rec)
    return resp


def _library_folder(folder):
    return (folder or "").strip() or lib.default_folder() or ""


def _from_library(rec, folder):
    """Stitch the log's printout from the printouts folder. Returns a
    sentence for the Lab when it could not, else None."""
    folder = _library_folder(folder)
    if not folder:
        rec["lookup"] = "no printouts folder set (Settings, WellSight printouts)"
        return rec["lookup"]
    try:
        ix = lib.index(folder)
    except OSError as e:
        rec["lookup"] = str(e)
        return rec["lookup"]
    path, kind = lib.find(ix, rec["payload"]["file"])
    if not path:
        rec["lookup"] = kind
        return kind
    try:
        with open(path, "rb") as f:
            data = f.read()
        rel = os.path.relpath(path, ix["folder"])
        _stitch(rec, data, rel)
        rec["strip_info"]["library"] = {"folder": ix["folder"], "path": rel, "kind": kind}
        rec["lookup"] = None
        return None
    except Exception as e:  # noqa: BLE001
        rec["lookup"] = f"{os.path.basename(path)}: {e}"
        return rec["lookup"]


def library(req):
    folder = _library_folder(req.get("folder"))
    if not folder:
        return 200, {"folder": "", "pdfs": 0, "auto": False,
                     "why": "no folder set, and no SK-VIKING\\WellSight folder on any drive"}
    try:
        ix = lib.index(folder, refresh=bool(req.get("refresh")))
    except OSError as e:
        return 404, {"error": str(e)}
    out = lib.summary(ix)
    out["auto"] = not (req.get("folder") or "").strip()
    return 200, out


def folders(req):
    try:
        return 200, lib.folders(req.get("path") or "")
    except OSError as e:
        return 404, {"error": str(e)}


def find(req):
    rec = _get(req.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; drop it again"}
    why = _from_library(rec, req.get("folder") or "")
    if why:
        return 404, {"error": why}
    return 200, {"printout": rec["strip_info"]}


def printout(req):
    rec = _get(req.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; drop it again"}
    data = base64.b64decode(req["data"])
    if data[:5] != b"%PDF-":
        return 422, {"error": "not a PDF"}
    try:
        info = _stitch(rec, data, os.path.basename(req.get("filename") or "printout.pdf"))
    except wp.NoDepthScale as e:
        return 422, {"error": str(e)}
    return 200, {"printout": info}


def logviewer(req):
    rec = _get(req.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; drop it again"}
    tmp = tempfile.mkdtemp(prefix="f2c-lv-")
    try:
        native = os.path.join(tmp, rec["payload"]["file"])
        with open(native, "wb") as f:
            f.write(rec["native"])
        pdf = lv.print_to_pdf(native, os.path.join(tmp, "printout.pdf"))
        with open(pdf, "rb") as f:
            data = f.read()
        rec["printout_raw"] = data
        info = _stitch(rec, data, "LogViewer")
        return 200, {"printout": info}
    except (lv.LogViewerError, wp.NoDepthScale) as e:
        return 422, {"error": str(e)}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def save(req, export_folder):
    rec = _get(req.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; drop it again"}
    folder = req.get("folder") or os.path.join(os.path.expanduser("~"), "Downloads")
    folder, skipped = export_folder(folder, req.get("destFolder", ""))
    written = []
    las = rec.get("las")
    if not las:
        return 422, {"error": "this log has no curves in its curve track to write"}
    files = dict([las])
    if req.get("name"):
        # the name the Save window was given (a .las kept on the end)
        own = os.path.basename(str(req["name"])).strip()
        if own:
            files = {own if own.lower().endswith(".las") else own + ".las": las[1]}
    for name, data in files.items():
        dest = os.path.join(folder, os.path.basename(name))
        with open(dest, "wb") as f:
            f.write(data)
        written.append(os.path.basename(name))
    return 200, {"written": written, "folder": folder, "skipped": skipped or ""}


def status():
    return 200, lv.status()


def view(q):
    rec = _get(q.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; drop it again"}
    return 200, _public(rec)


def _across(rec, q):
    """the part of the strip a view shows: x0..x1 (points across the strip)
    when asked for, every track for part=all, else the curve track"""
    info = rec["strip_info"]
    if q.get("x0") is not None and q.get("x1") is not None:
        full = info.get("full_width_pt") or info["width_pt"]
        try:
            a, b = max(0.0, float(q["x0"])), min(full, float(q["x1"]))
        except ValueError:
            a = b = 0
        if b - a >= 1:
            return (a, b)
    if q.get("part") == "all" or not info.get("curves_pt"):
        return None
    return tuple(info["curves_pt"])


def strip_png(q):
    rec = _get(q.get("id"))
    if not rec or not rec.get("strip"):
        return 404, None
    info = rec["strip_info"]
    d0, d1 = float(q.get("d0", info["top"])), float(q.get("d1", info["bottom"]))
    ppm = min(max(float(q.get("ppm", 20)), 0.05), 400.0)
    w = q.get("w")
    w = min(max(int(float(w)), 16), 4000) if w else None
    if d1 <= d0 or (d1 - d0) * ppm > 12000:
        return 400, None
    with _RENDER:
        if rec.get("strip_dl") is None:
            import fitz
            rec["strip_doc"] = fitz.open(stream=rec["strip"], filetype="pdf")
            rec["strip_dl"] = rec["strip_doc"][0].get_displaylist()
        png = wp.render(rec["strip_dl"], d0, d1, info["top"], info["pt_per_m"], ppm, w,
                        _across(rec, q))
    return (200, png) if png else (400, None)


def _curves_pdf(rec):
    """the curve track of the strip as its own PDF (the whole strip if no
    curve track was found)"""
    ct = rec["strip_info"].get("curves_pt")
    if not ct:
        return rec["strip"]
    with _RENDER:
        if rec.get("strip_cut") is None:
            rec["strip_cut"] = wp.cut(rec["strip"], *ct)
        return rec["strip_cut"]


def strip_pdf(q):
    rec = _get(q.get("id"))
    if not rec or not rec.get("strip"):
        return 404, None
    acr = _across(rec, q)
    if acr is None:
        return 200, rec["strip"]
    if q.get("x0") is not None:                    # one column of the printout
        with _RENDER:
            return 200, wp.cut(rec["strip"], *acr)
    return 200, _curves_pdf(rec)


# ---------------------------------------------------------------- the header window

# the WellSight header page's fields, in its order, with its labels; the
# template's lengths are in metres (its labels say so), a custom page's
# values carry their own units
_HEADER_FIELDS = [
    ("well_name", "Well name", ""), ("well_id", "Well ID", ""), ("location", "Location", ""),
    ("licence", "Licence", ""), ("region", "Region", ""), ("spud_date", "Spud date", ""),
    ("completion_date", "Drilling completed", ""), ("surface_coordinates", "Surface coordinates", ""),
    ("bottom_hole_coordinates", "Bottom hole coordinates", ""),
    ("ground_elevation", "Ground elevation", "m"), ("kb_elevation", "K.B. elevation", "m"),
    ("logged_interval", "Logged interval", "m"), ("total_depth", "Total depth", "m"),
    ("formation", "Formation", ""), ("drilling_fluid", "Drilling fluid", ""),
    ("operator", "Operator", ""), ("geologist_company", "Geologist's company", ""),
]
# what a box's fields are, by the box's kind
_BOX_FIELDS = {2: ("Contact", "Company", "Address"), 3: ("Name", "Company", "Address")}


def header(q):
    rec = _get(q.get("id"))
    if not rec:
        return 404, {"error": "that log is no longer loaded; open it again in the Lab"}
    p, hd = rec["payload"], rec.get("header") or {}
    h = dict(p.get("header") or {})
    template = hd.get("source") == "template"
    top, bottom = h.pop("logged_interval_top", ""), h.pop("logged_interval_bottom", "")
    if top or bottom:
        h["logged_interval"] = "%s to %s" % (top or "?", bottom or "?")
    # the operator and the geologist's company are in their boxes, in full
    titles = {str(b.get("title") or "").strip().upper() for b in hd.get("boxes") or []}
    if "OPERATOR" in titles:
        h.pop("operator", None)
    if "GEOLOGIST" in titles:
        h.pop("geologist_company", None)
    fields, seen = [], set()
    for k, label, unit in _HEADER_FIELDS:
        v = str(h.get(k) or "").strip()
        seen.add(k)
        if v:
            fields.append({"label": label + (" (%s)" % unit if unit and template else ""), "value": v})
    for k, v in h.items():               # anything else the header holds
        if k not in seen and k != "well_id_label" and str(v or "").strip():
            fields.append({"label": k.replace("_", " ").capitalize(), "value": str(v).strip()})
    boxes = []
    for b in hd.get("boxes") or []:
        names = _BOX_FIELDS.get(b.get("kind"), ())
        rows = [{"label": names[i] if i < len(names) else "", "value": f.strip()}
                for i, f in enumerate(b.get("fields") or []) if str(f or "").strip()]
        rows += [{"label": "", "value": ln.strip()} for ln in (b.get("text") or "").split("\n") if ln.strip()]
        if rows:
            boxes.append({"title": b.get("title") or "", "rows": rows})
    info = rec.get("strip_info") or {}
    pages = []
    if rec.get("printout_raw"):
        first_log = min((pl["page"] for pl in info.get("placed") or []), default=None)
        pages = [n for n in info.get("left_out") or [] if first_log is None or n < first_log]
    pics = sorted((n for n in rec.get("files") or {} if ".picture-" in n and n.endswith(".png")),
                  key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0]))
    return 200, {"id": rec["id"], "file": p.get("file"), "well": p.get("well") or "",
                 "source": hd.get("source") or "", "fields": fields, "boxes": boxes,
                 "custom": [ln for ln in hd.get("custom") or []], "pages": pages,
                 "printout": info.get("source") or "", "pictures": len(pics),
                 "lookup": rec.get("lookup")}


def header_page_png(q):
    rec = _get(q.get("id"))
    if not rec or not rec.get("printout_raw"):
        return 404, None
    import fitz
    try:
        n = int(q.get("page") or 1)
        w = max(200, min(2400, int(float(q.get("w") or 1100))))
    except ValueError:
        return 400, None
    with _RENDER:
        if rec.get("printout_doc") is None:
            rec["printout_doc"] = fitz.open(stream=rec["printout_raw"], filetype="pdf")
        doc = rec["printout_doc"]
        if not 1 <= n <= len(doc):
            return 404, None
        pg = doc[n - 1]
        z = w / pg.rect.width
        return 200, pg.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False).tobytes("png")


def header_picture_png(q):
    rec = _get(q.get("id"))
    if not rec:
        return 404, None
    pics = sorted((n for n in rec.get("files") or {} if ".picture-" in n and n.endswith(".png")),
                  key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0]))
    try:
        return 200, rec["files"][pics[int(q.get("n") or 1) - 1]]
    except (ValueError, IndexError):
        return 404, None
