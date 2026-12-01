# Issue #20 status

- [ ] Done

## Done

- 2026-12-01: Added `plan_ingest` / `load_merged_cell` / `stamps_match` in `batbase_results.py` with offline tests in `tests/test_ingest_plan.py`. Documented in `batbase-results.md`.

## Remaining

- Wire helpers into `process_test` / CLI (`existing`, mode, delta raws) once BatBase passes the new contract (#1247).
- Integration test against real cellpy `merge` (optional; needs cellpy in the env).
