# Status — Issue #97: Lift processing/read.py maintainability and coverage

- [x] Done

Run hands-off in epic #92, stage 2 (`/iflow-run auto 92`). Closed via `close yolo`.

## What's done

- **Tests first** (own commit, on the old code): `tests/test_read_paths.py`, 10 tests covering the 15 lines no test reached:
  - the v9 / non-zip default load;
  - a cell without its table;
  - `raw_uris` without a `test_id`;
  - a cycle filter over missing / non-numeric cycles;
  - retention references over bad values (with and without `retention_ref`);
  - `series_unit` for an unknown name;
  - `aligned` padding;
  - areal values without an area;
  - missing columns.

  One placeholder assertion written in the first draft was replaced by the exact expected result, traced by hand, before committing.
- **Split:** the column layout and its public helpers moved to the new `processing/read_layout.py`: `Table`, `TableLayout`, `ColumnsLayout`, `step_columns`, `series_unit`, `aligned`, `cycle_first`, `vocabulary_values`, `raw_values`, `retention_reference`, `retention_values`, and their private helpers.
  - `read.py` keeps loading, the frame and row selection, the request / input / result types, and `read_cellpy`, which tests patch there. It re-exports all 11 moved names (`X as X`); a test checks they are the same objects.
  - `batbase/formats.py`, the CLI and every test keep their imports.

## Verification

| Measure | Before | After |
| --- | --- | --- |
| MI | `read.py` 30.4 (lowest in the package) | `read.py` **50.3**, `read_layout.py` **41.9** |
| Coverage | `read.py` 94% | 100% / 100% |
| Functions at C | none in `read.py` | none |

- `read_contract.txt` is unchanged; `--help` is identical for all 9 commands.
- 844 passed, 0 warnings, the same with `-W error::DeprecationWarning`. ruff and mypy (51 files) are clean.

## Remaining work

- None for #97. Epic #92's stage 2 review follows.
