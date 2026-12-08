# Status — Issue #62: Refactor `processing/read.py`

- [x] Done

Plan accepted with its two recommendations: `ReadInput` + `ReadRequest`; the row JSON moves to `batbase/formats.py` as `files_row_json`. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #62`).

## What's done

- **Golden test first** (7fc1fa1): `tests/test_read_contract.py` + `tests/data/read_contract.txt`. It has 27 lines over 25 scenarios of both layouts:
  - summary series and units, mass / area nulls, retention references;
  - extra columns, the cycle filter and truncation, steps, meta;
  - load errors, missing files, `raw_uris` slicing.

  It passed before the refactor, and its data file is unchanged since.
- **`processing/read.py`:**
  - `ReadRequest` (one command's options) and `ReadInput` (one file: path, URI, test id, `raw_uris`);
  - `read_cellpy(item, request, *, layout=None, load=...)`: **4 parameters** (was 14);
  - `TableLayout` protocol + `Table`, with `ColumnsLayout` as the default;
  - `_summary_columns` (radon 24) is split into `_summary_table` + `_summary_series` + `retention_values`;
  - the layout helpers are public (`retention_reference`, `series_unit`, `vocabulary_values`, `raw_values`, `aligned`, `cycle_first`, `step_columns`);
  - `ReadResult` lost its `layout` field and `_rows_dict`.
- **`processing/cellpy_meta.py` (new):** `meta_json` + `_cellpy_file_format`, moved verbatim and re-exported from `processing.read`.
- **`batbase/formats.py`:** `FilesRowsLayout` (the former `_batbase_table`) and `files_row_json` (the former `ReadResult._rows_dict`).
- **CLI:** `read` builds one `ReadRequest` per command and a `ReadInput` per file; `--files` uses `FilesRowsLayout` and prints `files_row_json`.
- **`batbase_results`** re-exports `ColumnsLayout`, `ReadInput`, `ReadRequest`. `read_cellpy` has the new signature, a deliberate API change like #44's.
- **Tests:** `test_batbase_read.py` gets a local `read_cellpy` adapter (old keywords → `ReadInput` / `ReadRequest` / layout; rows results expose `files_row_json` as `as_dict()`) and one fake updated. `test_streaming_ingest.py` has one call on the new API.
- **Docs:** `batbase-results.md` (Read row), `connector-base.md` (the leftover is resolved).

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean (51 files).
- `uv run pytest`: 450 passed, 3 skipped (was 424; +26 read-contract tests), 0 warnings.
- `read_contract.txt` unchanged since 7fc1fa1; `--help` of all 9 commands identical.
- radon maintainability index: `processing/read.py` **30.4** (was 15.9); `cellpy_meta.py` 63.7.
- ruff C901 at 10: nothing in `processing/read.py` or `cellpy_meta.py`.
- No BatBase layout code in `processing/` (`test_layers.py` passes).

## Notes

- **`meta_json` moved to its own module (not in the plan):** after the split, `read.py`'s maintainability index was 25.7. `meta_json` (radon 18) is about the file, not about tables, so moving it was the natural cut and reached 30.4.
- **Pre-existing:** `batbase/formats.py` `load_files_map` is complexity 12 at ruff's default of 10 (the project limit is 15); this change didn't touch it.

## Remaining work

- None for #62. Open: #63 (typing; it can now type `ReadRequest` / `Table` / the layouts), #64 (deprecations).
