# Plan — Issue #62: Refactor `processing/read.py`

## Goal

Make `processing/read.py` easy to change. It gets:
- a short `read_cellpy` with a parameter object;
- `_summary_columns` split into small steps;
- BatBase's `--files` row layout moved to `batbase/`, behind a small layout protocol (the same dependency inversion as #44's pipeline).

The JSON of `read --file`, `read <test ids>` and `read --files` stays byte-identical.

## Constraints

- **Output pinned first:** a golden test, `tests/test_read_contract.py` + `tests/data/read_contract.txt`, is written and committed **before** the refactor and must pass on both sides with its data file untouched. It is the same method as `test_json_contract.py` for `process`.
- `--help` unchanged (`.issueflows/00-tools/cli_help_snapshot.py`).
- **Layer rule (#45):** `processing/` must not import `batbase/`, and no `_`-prefixed name may cross modules, so helpers the BatBase layout needs become public in `processing/read.py`.
- Out of scope: new `read` options or fields; typing the cellpy objects (#63); deprecating old paths (#64).

### Prior art

- `tests/test_batbase_read.py`: a cellpy-free fake `Frame` / `Cell` / `Units` and the `_read` / `_rows` helpers. The golden scenarios reuse those fakes.
- `tests/test_json_contract.py` (#43): the golden-text method, with placeholders for the temp path and mtime.
- #44 (`ProcessingSource` / `CellpyBackend`): the protocol plus parameter-object pattern.
- `batbase/cli.py` `_ReadInput` (#46): the per-input record for the `--file` / test-id loop.

## Approach

### 1. Golden test (first commit)

The scenarios call `read_cellpy` with the fakes and dump the JSON the CLI prints: `json.dumps(result.as_dict(), ensure_ascii=False)`, and after the refactor the `--files` row JSON. Run-dependent values (temp path, mtime) are replaced by placeholders.

**Column layout:**
- summary with the default series;
- series with gravimetric / areal, with and without mass / area;
- capacity retention with a good reference, a missing one and a zero one;
- extra `--columns` (present and missing);
- `cycles` filter and `max_rows` truncation;
- steps: all columns, and a missing name;
- meta;
- a file not found;
- a load that raises.

**Row layout (`--files`):**
- default summary vocabulary;
- a selection mixing vocabulary, raw names, `capacity_retention` and a missing name;
- steps default;
- meta;
- truncated;
- a failed file;
- `raw_uris` slicing, with pandas, skipped when pandas is missing.

### 2. Parameter objects (`processing/read.py`)

- `ReadRequest(what, series=None, columns=None, cycles=None, retention_ref=None, max_rows=None, path_map=[])` holds the per-command options. The CLI builds it once per command.
- `ReadInput(path, uri, test_id=None, raw_uris=())` describes one file to read. `raw_uris` differs per file in `--files`.
- `read_cellpy(item, request, *, layout=None, load=default_load_cellpy)` has **4 parameters**, down from 14.

### 3. Layout protocol

- `TableLayout` (`Protocol`): `table(cell, frame, request) -> Table`, where `Table` is a `NamedTuple(columns, data, retention_ref_cycle, cycles, warnings)`. `cycles` are the values the row filter uses; today they differ per layout (summary: the `cycle` column, else the frame's cycle numbers; steps: always the frame's).
- `ColumnsLayout` in `processing/read.py` is the `--file` / test-id behaviour: summary vocabulary plus pass-through `--columns`, and steps pass-through. It is the default.
- `FilesRowsLayout` in `batbase/formats.py` takes today's `_batbase_table` (`--files` selection: the default vocabulary or every step column, `cycle` first, `capacity_retention` "derived").
- **Row JSON:** `ReadResult` loses its `layout` field and `_rows_dict`. The BatBase worker's row JSON becomes `files_row_json(result)` in `batbase/formats.py`, and `_read_files_map` in the CLI prints that.
- **Shared helpers** the BatBase layout uses become public in `processing/read.py`: `retention_reference`, `series_unit`, `vocabulary_values`, `raw_values`, `aligned`, `cycle_first`, `step_columns`.

### 4. Split `_summary_columns`

It becomes `_summary_table` plus:
- `_retention` (reference and warning);
- `_summary_series` (one name → column + values + warning), which reuses `series_unit`. That's equivalent for every name `parse_series` accepts; the golden test confirms it.
- `_retention_values`.

Its warning texts stay as they are (summary uses the *source* name in "column … is missing", the row layout the series name), which the golden test pins.

### 5. Callers

- `batbase/cli.py` builds `ReadRequest` once and `ReadInput` per file. Its `_ReadInput` keeps the error path.
- `_read_files_map` passes `FilesRowsLayout()` and prints `files_row_json`.
- `batbase_results.py` re-exports the new names; `read_cellpy` gets the new signature, the same deliberate API change as #44.
- Tests: `_read` / `_rows` helpers in `test_batbase_read.py` build the new objects; expectations unchanged.

## Files to touch

- `cellpy_connectors/processing/read.py`: parameter objects, `TableLayout`, `ColumnsLayout`, split summary, public helpers; the row layout and row JSON are removed.
- `cellpy_connectors/batbase/formats.py`: `FilesRowsLayout`, `files_row_json`.
- `cellpy_connectors/batbase/cli.py`: `read` / `_read_files_map` use `ReadRequest` / `ReadInput` / the layout.
- `cellpy_connectors/batbase_results.py`: re-exports.
- Tests:
  - new `tests/test_read_contract.py` + `tests/data/read_contract.txt`;
  - `tests/test_batbase_read.py`, helper functions only.
- `.issueflows/04-designs-and-guides/batbase-results.md` (read row) and `connector-base.md` (the leftover row: resolved).

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass, 0 warnings.
- `read_contract.txt` unchanged by the refactor commit; `--help` identical.
- radon: `processing/read.py` maintainability index ≥ 30; ruff `C901` at 10 finds nothing in `processing/read.py`; `read_cellpy` has 4 parameters.
- `tests/test_layers.py` passes. A grep for `BatBase` / `batbase` in `processing/read.py` finds no layout code.

## Open questions

1. **`ReadInput` + `ReadRequest` (recommended)** rather than one `ReadRequest` holding everything. `raw_uris`, `test_id` and `uri` change per file in `--files`, while the rest is per command. That split gives `read_cellpy` 4 parameters. Alternative: one object rebuilt per file with `dataclasses.replace`.
2. **The row JSON moves to `batbase/formats.py` as `files_row_json(result)` (recommended)** instead of staying as `ReadResult.as_dict()` with a layout flag. The issue's goal is "no BatBase row layout in `processing/`", and the row JSON is part of that layout. Alternative: keep the flag on `ReadResult`, which would leave the leftover half-resolved.
