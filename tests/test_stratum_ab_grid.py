"""web/scripts/grids/ab_grid.py: the Alberta Township System's cells labelled
the way grids.js reads the BC and Saskatchewan ones (township "TWP-RGEW<mer>",
section and LSD numbers), so the map's DLS readout works the same in Alberta.

ATS writes its numbers as decimals in some files ('21.00000000000') and as
integers in others; both must label alike.
"""
import io
import json
import os
import struct
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "web", "scripts", "grids"))
import ab_grid as G  # noqa: E402


def write_shapefile(base, rings, records, fields):
    """a minimal polygon shapefile + dbf: one ring a record, character fields"""
    recs = []
    for i, ring in enumerate(rings, 1):
        pts = b"".join(struct.pack("<2d", x, y) for x, y in ring)
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        content = struct.pack("<i4d2i", 5, min(xs), min(ys), max(xs), max(ys), 1, len(ring)) + struct.pack("<i", 0) + pts
        recs.append(struct.pack(">2i", i, len(content) // 2) + content)
    body = b"".join(recs)
    head = struct.pack(">7i", 9994, 0, 0, 0, 0, 0, (100 + len(body)) // 2) + struct.pack("<2i4d4d", 1000, 5, -120, 49, -110, 60, 0, 0, 0, 0)
    open(base + ".shp", "wb").write(head + body)
    width = 20
    hdr = struct.pack("<4BIHH20x", 3, 126, 12, 16, len(records), 32 + 32 * len(fields) + 1, 1 + width * len(fields))
    for f in fields:
        hdr += f.encode().ljust(11, b"\0") + b"C" + bytes(4) + bytes([width, 0]) + bytes(14)
    rows = b"".join(b" " + b"".join(str(r[f]).encode().ljust(width) for f in fields) for r in records)
    open(base + ".dbf", "wb").write(hdr + b"\r" + rows + b"\x1a")


SQUARE = [(-116.5, 54.4), (-116.5, 54.41), (-116.49, 54.41), (-116.49, 54.4), (-116.5, 54.4)]


class Labels(unittest.TestCase):
    def test_numbers_lose_their_decimals(self):
        self.assertEqual(G.whole("21.00000000000"), "21")
        self.assertEqual(G.whole("4"), "4")
        self.assertEqual(G.whole(""), "")

    def test_a_township_reads_as_the_bc_and_sk_ones_do(self):
        self.assertEqual(G.twp_label({"TWP": "45.0000", "RGE": "10.0000", "MER": "5.0000"}), "45-10W5")
        self.assertEqual(G.twp_label({"TWP": "45", "RGE": "", "MER": "5"}), "")

    def test_lsds_carry_their_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "lsd")
            write_shapefile(base, [SQUARE], [{"LS": "9", "SEC": "12"}], ["LS", "SEC"])
            out = io.StringIO()
            n, blank = G.convert("ab_lsd", base + ".shp", out)
            f = json.loads(out.getvalue())
            self.assertEqual((n, blank), (1, 0))
            self.assertEqual((f["properties"]["label"], f["properties"]["n"], f["properties"]["level"]), ("9", 9, "ab_lsd"))
            self.assertAlmostEqual(f["properties"]["cx"], -116.495, places=4)

    def test_townships_from_a_shapefile(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "twp")
            write_shapefile(base, [SQUARE], [{"TWP": "45.00000000000", "RGE": "10.00000000000", "MER": "5.00000000000"}],
                            ["TWP", "RGE", "MER"])
            out = io.StringIO()
            G.convert("ab_twp", base + ".shp", out)
            self.assertEqual(json.loads(out.getvalue())["properties"]["label"], "45-10W5")


if __name__ == "__main__":
    unittest.main()
