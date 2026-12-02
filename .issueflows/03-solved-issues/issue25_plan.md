# Issue #25 plan

1. `cell_metadata(row)` in `batbase_results.py`: map the `api/test-experiment/<id>/` row `process_test` already fetches to `cellpy.get` keywords and post-load meta. Commercial / partner (`specific_basis: null` + `device`) → `full_cell`, absolute nominal capacity, no mass. In-house (`specific_basis` object) → mass, area, `test_mode` cycle mode, nominal capacity when its basis is known. No `specific_basis` key → nothing (old BatBase). Optional `cellpy_meta` block wins key by key.
2. Pass the keywords to `load` (single file) and to `build` / `append` (streamed, forwarded by cellpy to each `cellpy.get`). Set `meta` (`cell_name` from `label`) on the in-memory cell; stamp it on streamed files by reopening with `load_raw=False` and re-saving.
3. Tests: mapping (commercial, in-house half / full, missing), wiring with fakes for single file, create, append, continuation; real cellpy on a synthetic 64 Ah C/4 PEC file showing the inverted CE and 1e7 C-rate without metadata and 99.75 % / 0.25 with it, single file and cell-level create.
4. Docs: README, `batbase-results.md` decision table.
