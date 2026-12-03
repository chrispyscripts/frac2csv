# wellsight_convert (vendored)

These three files are wellsight-convert's decoder and LAS writers, copied
**unchanged** so a fix there can be copied over again:

| File | From | sha1 when copied |
|---|---|---|
| `wellsight.py` | wellsight-convert (`TOOL = 'wellsight-convert 1.5'`) | 8e16b1165b98fee215b943d683b49624e3d5abea |
| `convert.py` | same | 9a35367bf8fd135b5f8f50cdfce5e7cc64bb7c04 |
| `export_las.py` | `export_las 1.1` | 9d61a09a9f897902550356bda0d56b7d3af67f7d |

Copied 2026-11-12 from `~/Documents/Chris Vault/wellsight-convert/`; copied again
2026-12-01 for 1.5, which adds the SLIDE curve (1 = sliding, 0 = rotating) from
the column where the log marks its slides.

They are standard library only, and they import each other as top-level
modules (`import wellsight`, `import convert`). `wellsight_app.py` puts this
folder on `sys.path`, and the Windows build passes
`--paths wellsight_convert` with hidden imports for all three so PyInstaller
packs them.

To update: copy the three files over, update the hashes above, and run
`python3 -m unittest tests.test_wellsight_app` with the WellSight drive
mounted (or `F2C_WS_SAMPLES` pointing at a folder of logs).

What Frac2CSV adds around them lives at the top level:
`wellsight_app.py` (one dropped file to LAS + what the Lab draws),
`wellsight_print.py` (a LogViewer printout stitched into one strip on the
LAS depth scale), `wellsight_logviewer.py` (prints with the LogViewer
installed on the PC, Windows) and `wellsight_server.py` (the local app's
endpoints).
