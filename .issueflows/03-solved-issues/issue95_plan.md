# Plan — Issue #95: Simplify add_soc_columns and plan_ingest (yolo, epic #92 stage 2)

## Goal

`soc.add_soc_columns` (C 16) and `ingest.plan_ingest` (C 13) at radon B or better; `soc.py` and `ingest.py` coverage ≥ 98% (both 95% on cc65b23); `json_contract.txt` unchanged.

## Approach

1. **Tests first** (own commit), in `tests/test_soc_ingest_decisions.py`:
   - every `add_soc_columns` outcome as a table: off, no nominal capacity, carry across tests, invalid settings, re-anchoring off, unsupported, `reanchor_kwargs` failing, re-anchor kwargs empty, re-anchoring used with or without anchors, a failed re-anchor followed by plain SoC, and plain failing. Each row checks the `add` calls and the report's `as_dict()`;
   - the `reanchor_supported` probe when cellpy will not import, and when `add_soc` has no readable signature;
   - every `plan_ingest` decision as a table: create (none / empty), force, skip, append (new stamps in `current` order, including one in the middle), rebuild (size / mtime drift, a missing uri), and no current stamps.
2. **Refactor:**
   - `add_soc_columns` → `_reanchor_plan(soc)` gives mode, reason and extra kwargs; `_add(target, add, nominal, extra)` gives info, used and reason, or the failure. The function then reads as: gate → nominal → plan → add → report;
   - `plan_ingest` → `_prior_changed(prior, current)` and `_new_stamps(prior, current)`.

## Test strategy

The new tests plus `test_batbase_soc.py`, `test_ingest_plan.py`, `test_streaming_ingest.py` and `test_json_contract.py` pass before and after, unchanged. ruff, mypy and pytest pass, with 0 warnings.
