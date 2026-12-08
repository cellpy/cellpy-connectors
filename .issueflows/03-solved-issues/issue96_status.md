# Status — Issue #96: Simplify pipeline._describe and lift pipeline.py MI above 40

- [x] Done

Run hands-off in epic #92, stage 2 (`/iflow-run auto 92`). Closed via `close yolo`.

## What's done

- **Tests first** (own commit, on the old code): `tests/test_pipeline_describe.py`, 10 tests with a fake source and backend. Word for word:
  - no raw files (with the connector's hint);
  - no loader (with its field name);
  - missing files, listed in order;
  - skip mode.

  Also:
  - `raw_inputs` and `largest_raw_mib`;
  - external manifest / delta raws needing no owner files;
  - a manifest without URIs still needing them.
- **`_describe` split** into `_uses_external_raws`, `_checked_loader`, `_owner_paths` and `_stamps`.
- **MI fallback, as planned:** after the split, `pipeline.py` MI was 37.7, so `ProcessResult` moved to the new `processing/results.py`. `pipeline` still exports it (`pipeline.ProcessResult is results.ProcessResult`, tested). `batbase/processing.py`, the CLI and the tests import it unchanged.

## Verification

- `_describe` C (16) → gone; no function in `pipeline.py` at C.
- MI: `pipeline.py` 37.8 → **40.9**; `results.py` 67.5. Coverage: `pipeline.py` 99% → 100%.
- `json_contract.txt` unchanged. 833 passed, 0 warnings, the same with `-W error::DeprecationWarning`. ruff and mypy are clean.

## Remaining work

- None for #96.
