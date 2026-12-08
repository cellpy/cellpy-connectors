# Plan — Issue #97: Lift processing/read.py maintainability and coverage (yolo, epic #92 stage 2)

## Goal

Every module that comes out of `read.py` at MI ≥ 40 with no function at C; `read.py` coverage 94% → ≥ 97%; `read_contract.txt` and `--help` unchanged; no import in the package or tests needs to change.

## Approach

1. **Tests first** (own commit): `tests/test_read_paths.py` covers the 15 uncovered lines on 19c6b8d:
   - the non-zip (HDF5) load;
   - a cell without `data` or without the frame;
   - a cycle filter over `None` / non-numeric cycles;
   - non-numeric capacities in the retention reference, with and without `retention_ref`;
   - `series_unit` for an unknown name;
   - `aligned` padding;
   - areal values without an area;
   - a missing vocabulary column;
   - `raw_uris` without a `test_id`.
2. **Split:** the column layout and its public helpers (`Table`, `TableLayout`, `ColumnsLayout`, `step_columns`, `series_unit`, `aligned`, `cycle_first`, `vocabulary_values`, `raw_values`, `retention_reference`, `retention_values`, and their private helpers) move to `processing/read_layout.py`.
   - `read.py` keeps `default_load_cellpy`, the frame and row selection, `ReadRequest` / `ReadInput` / `ReadResult` and `read_cellpy`, which stays here because tests patch `processing.read.read_cellpy`. It re-exports every moved public name (`X as X`), so `batbase/formats.py` and every test keep their imports.
   - `ReadRequest` stays in `read.py`; the layout module only needs it for type hints (`TYPE_CHECKING`), which avoids an import cycle.

## Test strategy

The new tests, `test_read_contract.py` (the golden `read` JSON) and the `read` / `--files` tests pass before and after. A test checks that the re-exported names are the same objects. `--help` is unchanged. ruff, mypy and pytest pass, with 0 warnings.
