# Plan — Issue #96: Simplify pipeline._describe and lift pipeline.py MI above 40 (yolo, epic #92 stage 2)

## Goal

No function in `pipeline.py` at C (`_describe` 16); `pipeline.py` MI 37.8 → ≥ 40; error texts unchanged and asserted; `json_contract.txt` unchanged.

## Approach

1. **Tests first** (own commit): `tests/test_pipeline_describe.py` pins each `_describe` / `_plan` outcome through `process_test`, using a fake source and backend:
   - the exact error texts: no raw files (with the connector's hint), no loader (with the connector's field name), files not found, and ingest mode `skip`;
   - external raws (a create manifest or an append delta) needing no owner files;
   - `files`, `loader`, `raw_inputs` (uri, size, mtime) and `largest_raw_mib`.
2. **Refactor `_describe`** into `_uses_external_raws(spec)`, `_check_job(test_id, job, external)`, `_owner_paths(...)` (with the missing-file check) and `_stamps(uris, paths)`.
3. **If MI is still below 40:** move the result type (`ProcessResult` and its `as_dict`) into `processing/results.py`, re-exported from `pipeline`, as #74 / #84 did.

## Test strategy

The new tests, `test_pipeline.py`, the BatBase process tests, `test_json_contract.py` and `test_streaming_ingest.py` pass before and after. ruff, mypy and pytest pass, with 0 warnings.
