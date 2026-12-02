# Issue #25 status

- [x] Done

## Done

- 2026-12-02: `cell_metadata` / `apply_cell_meta` in `batbase_results.py`. `process_test` passes the `cellpy.get` keywords to the single-file load and to the streamed create / rebuild / append / continuation builds, sets `cell_name` (test `label`) on the in-memory cell, and stamps it on streamed files. Tests in `tests/test_cell_metadata.py` (offline mapping and wiring; real cellpy on a synthetic C/4 PEC file). Docs: README, `batbase-results.md`. `uv run pytest`: 198 passed.
- 2026-12-02 (Bugbot on PR #27): the streamed stamp no longer reopens and re-saves the file, which wrote default `cellpy_units` over the stored ones. It rewrites only `meta.json` (`stamp_meta_document`) and copies the parquet members byte for byte. Tests check that units, nominal capacity, `loaded_from` and the parquet members are unchanged after stamping. `uv run pytest`: 200 passed.

## Remaining (outside this repo)

- BatBase's API does not expose what commercial cells need: devices have no endpoint, and `ElectroChemicalExperiment.save()` forces `nominal_capacity_unit` to the specific unit for cells, so a test cannot carry `64 Ah`. Until BatBase sends `cellpy_meta` (e.g. `{"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute", "cell_name": ..., "cell_type": ..., "material": ...}`) or an absolute nominal capacity on the test, commercial cells get the right CE (full_cell) but cellpy's default C-rate basis.
- In-house: the row has no cell topology, so normal-mode cells load as `cathode` (same polarity as `full_cell`). BatBase could add `cell_type` (hc/fc) or a `cycle_mode` in `cellpy_meta`. `specific_basis` has `mass` / `area` but not `nominal_gravimetric` / `nominal_areal` (read when present).
- `.cellpy` files built before this change keep their inverted CE when appended to; BatBase should rebuild them once.
- cellpy: reopening a v9 file does not restore `cellpy_units` from `meta.json`, so a later `make_summary` on a file loaded with `nominal_capacity="64.0 Ah"` fails (stored summary is correct), and saving a reopened cell writes the default units. With a `cell_name` keyword on `cellpy.get` / `build_cellpy_file`, the `meta.json` stamp here could go.
