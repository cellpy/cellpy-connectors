# Status — Issue #94: Type the bare-Any helpers with protocols; split test_batbase_read.py

- [x] Done

Run hands-off in epic #92, stage 1 (`/iflow-run auto 92`). Closed via `close yolo`.

## What's done

- **Typing:** new protocols in `processing/cellpy_types.py`, written without importing pyarrow or cellpy:
  - `ParquetFileLike`, `ParquetMetadataLike`, `ParquetRowGroupLike`, `ParquetColumnChunkLike`, `ParquetStatisticsLike`, `ArrowTableLike`;
  - `HasExternalLinks`.

  Changes to existing types:
  - `FrameLike` gains `reindex`;
  - `slices._last_row_without_test_id` / `_row_groups_with` take `ParquetFileLike`;
  - `_test_frames` and `_CellSlice` take `FrameLike | None`, with `_has` a `TypeGuard`;
  - `cellmeta._link_cell` takes `HasExternalLinks`.
- **Test split:** `tests/test_batbase_read.py` (805 lines) moved unchanged by a script into:
  - `tests/read_fakes.py` (95 lines);
  - `test_batbase_read.py` (240): the column layout and the real-file integration test;
  - `test_batbase_read_cli.py` (93);
  - `test_batbase_read_files.py` (360).

  `test_read_contract.py` and `test_batbase_cli_output.py` import from `tests.read_fakes`. The registry rows point at the new files.

## Verification

- `noqa: ANN401` 11 → **7**; `type: ignore` 0; mypy (49 files) and ruff are clean; `test_layers` passes.
- The same 785 test names are collected before and after; the largest test file is now 501 lines.
- 785 passed, 0 warnings, the same with `-W error::DeprecationWarning`. The golden files are unchanged.

## Remaining work

- None for #94.
