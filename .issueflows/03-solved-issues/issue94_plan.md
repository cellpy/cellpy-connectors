# Plan — Issue #94: Type the bare-Any helpers with protocols; split test_batbase_read.py (yolo, epic #92 stage 1)

## Goal

`noqa: ANN401` 11 → ≤ 7 with no new `type: ignore`; `processing` still imports without cellpy; no test file above ~800 lines; the same collected test names.

## Approach

1. **Protocols in `processing/cellpy_types.py`:**
   - `ParquetFileLike`, with metadata, row-group, column-chunk, statistics and Arrow-table protocols, for the two parquet helpers in `slices.py`;
   - `HasExternalLinks` for `cellmeta._link_cell`;
   - `FrameLike | None` for `_test_frames` / `_CellSlice`, narrowed by `_has` as a `TypeGuard`;
   - `FrameLike.reindex`.
2. **Split `tests/test_batbase_read.py`** with a script (the #87 one, adapted), moving blocks unchanged:
   - the shared fakes go to `tests/read_fakes.py`;
   - the column layout and the integration test stay;
   - the CLI tests go to `test_batbase_read_cli.py`;
   - the `--files` tests go to `test_batbase_read_files.py`.

## Test strategy

mypy and ruff clean; `test_layers` passes; the collected names are compared before and after; 0 warnings.
