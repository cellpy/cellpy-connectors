# Issue #20 status

- [x] Done

## Done

- 2026-12-01: Added `plan_ingest` / `load_merged_cell` / `stamps_match` in `batbase_results.py` with offline tests in `tests/test_ingest_plan.py`. Documented in `batbase-results.md`.
- 2026-12-01 (#24): `process_test` takes `{target, mode, existing, manifest, delta}` targets and resolves sibling-test raw URIs (#23).
- 2026-12-02: Cell-level create / rebuild / append now stream through cellpy's bounded-memory API (jepegit/cellpy#1234): `build_cellpy_file(mode="campaign")` and `append_to_cellpy_file(mode="campaign")`. Several raw files of one test use `build_cellpy_file(mode="continuation")`. `load_merged_cell` (in-memory campaign fold) removed. Readings come from the written file opened with `load_raw=False` plus its last raw row; `read` opens v9 files with `load_raw=False`. Dev group pins cellpy to the #1234 merge commit; real-cellpy integration tests on three vendored PEC files in `tests/test_streaming_ingest.py`.

## Remaining

- None for this issue. Follow-ups outside it: readings for multi-test cells are still posted under the owner test id; BatBase must refresh its `uv.lock` (cellpy + cellpy-connectors) to pick this up.
