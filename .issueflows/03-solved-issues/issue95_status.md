# Status — Issue #95: Simplify add_soc_columns and plan_ingest

- [x] Done

Run hands-off in epic #92, stage 2 (`/iflow-run auto 92`). Closed via `close yolo`.

## What's done

- **Tests first**, in two commits on the old code (`f5b95ae`, then the `stream_ingest` paths): `tests/test_soc_ingest_decisions.py`, 37 tests.
  - Every `add_soc_columns` decision as a table, with the exact `add` calls and report: off, no nominal, re-anchoring invalid / off / unsupported, kwargs failing or empty, re-anchoring used with and without anchors, a failed re-anchor then plain SoC, plain failing, and carry across tests.
  - The `reanchor_supported` probe's failure paths.
  - Every `plan_ingest` decision as a table.
  - `stream_ingest` / `ingest_raws`: append via the path map, nothing new to append (copy), the run wrapper, and each "needs a path" / "not found" message.
- **Refactor:**
  - `add_soc_columns` → `_reanchor_plan` (mode, reason, extra keywords) and `_add_soc` (re-anchored, falling back to plain; a failing plain call raises);
  - `plan_ingest` → `_prior_changed` / `_new_stamps`.
- An apparent duplicate `return` in `_existing_cellpy` was an artefact of overlapping `sed` output, not dead code; nothing removed.

## Verification

- `add_soc_columns` C (16) → B (9); `plan_ingest` C (13) → B (7).
- Coverage `soc.py` 95% → 99% (only `_summary_parquet_bytes`' named-index branch is left); `ingest.py` 95% → 100%.
- `json_contract.txt` is unchanged; `test_streaming_ingest.py` (real PEC files) passes. 822 passed, 0 warnings. ruff and mypy are clean.

## Remaining work

- None for #95.
