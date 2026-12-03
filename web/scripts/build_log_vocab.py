#!/usr/bin/env python3
"""FracView's copy of the log vocabulary, for the browser: web/public/log-vocab.json.

An approved log record (records.js) is binned on the page the way
build_sk.py bins a WellSight log, so its curves have to be named the way
build_sk.py names them: log_vocab.curve() on the curve's name, then its
mnemonic. This writes the parts of the Lab's log_vocab.txt that takes:

  curve       normalised spelling -> kind, and each kind's name and unit
  qualifier   the words that say which version of a curve it is (token runs)
  source      the companies whose name heads a curve (token runs)
  unit        normalised unit spelling -> unit; and the conversions between units
  show        each oil-show term's name and rank (0 dead .. 4 strong), and the
              terms another symbol group also uses under the same name

Run it again when log_vocab.txt changes:

    python3 -I web/scripts/build_log_vocab.py [--lab ~/dev/frac-wt/wellsight]
"""
import argparse
import json
import os
import sys

HOME = os.path.expanduser("~")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "public", "log-vocab.json")


def build(V):
    curves = {e.key: [e.name or e.key, e.extra or None] for e in V.entries("curve")}
    seqs = lambda section: sorted(([list(V._tokens(sp)), e.key] for e in V.entries(section) for sp in e.spellings
                                   if V._tokens(sp)), key=lambda x: -len(x[0]))
    convert = [[e.key, e.spellings[0], e.spellings[1]] for e in V.entries("convert")]
    show = {e.key: [e.name or e.key, V.rank(e.extra)] for e in V.entries("show")}
    # a show term another group also has under the same name ("questionable" porosity):
    # a symbol that says only its term and name could be either. Terms refiled as shows
    # (mineral:BITUMEN) are shows wherever they are filed.
    refiled = set()
    for e in V.entries("refile"):
        if e.key == "show":
            for sp in e.spellings:
                k = V.key("show", sp.split(":", 1)[1])
                if k:
                    refiled.add(k)
    shared = sorted(t for t, (nm, _r) in show.items() if t not in refiled and any(
        V.entry(g, t) and V.name(g, t) == nm for g in V.SYMBOL_GROUPS if g != "show"))
    return {"v": 1, "from": "log_vocab.txt (frac2csv, wellsight branch)",
            "curve": {"index": V.INDEX["curve"], "kinds": curves},
            "qualifier": seqs("curve qualifier"), "source": seqs("curve source"),
            "unit": V.INDEX["unit"], "convert": convert,
            "value_units": sorted(V._VALUE_UNITS),
            "show": show, "show_shared": shared}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--lab", default=os.path.join(HOME, "dev", "frac-wt", "wellsight"),
                    help="the frac2csv wellsight branch, for log_vocab.py and log_vocab.txt")
    ap.add_argument("-o", "--out", default=OUT)
    a = ap.parse_args(argv)
    sys.path.insert(0, a.lab)
    import log_vocab as V
    doc = build(V)
    with open(a.out, "w") as f:
        json.dump(doc, f, separators=(",", ":"), sort_keys=True)
        f.write("\n")
    print("%s: %d curve spellings, %d kinds, %d units" % (a.out, len(doc["curve"]["index"]), len(doc["curve"]["kinds"]),
                                                          len(doc["unit"])), file=sys.stderr)


if __name__ == "__main__":
    main()
