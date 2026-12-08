# Status — Issue #64: Deprecate the old import paths and the test adapters

- [x] Done

Plan accepted with its three recommendations: removal in 0.4.0; an issue (not a PR) in ife-bat/batbase; per-file test helpers kept, in the new terms. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #64`).

## What's done

- **Warnings:** `cellpy_connectors/_deprecated.py` holds `warn_moved(old, new)` and `REMOVED_IN = "0.4.0"`.
  - Every old-path module calls it: `batbase_results`, `batbase_source`, `batbase_cli`, `reading_names`, and `batbase_mcp` with its `server`, `session`, `tools` and `__main__`.
  - The `DeprecationWarning` names the new path and the removal version. It points at the importing code, so Python shows it by default in scripts.
  - Run with `python -m cellpy_connectors.batbase_mcp`, `__main__` attributes the warning to itself, so it is shown there too, and the server still starts.
- **Tests on the current API:**
  - `tests/_process.py` is deleted, along with its `add_soc_columns` helper.
  - The local `read_cellpy` adapter and `_RowsView` in `test_batbase_read.py` are gone too.
  - 76 `process_test` calls now use `process_test(BatBaseProcessingSource(...), DefaultCellpyBackend(...), test_id, target=CellpyTargetSpec(...), extract=..., settings=ProcessSettings.from_env(...))`, with `dataclasses.replace` for `memory`.
  - The 12 read calls use `read_cellpy(ReadInput(...), ReadRequest(...), layout=FilesRowsLayout(), load=...)`. Row results are checked through `files_row_json(...)`.
  - The `soc_columns` calls pass `soc=ProcessingSettings.from_env().soc`.
  - The per-file helpers (`_process`, `_streamed_create`) keep only test defaults, and their parameters are the new API's (`target`, `settings`, `extract`, `DefaultCellpyBackend` fields).
  - One test passed both `extract=` and `reading_names=`. The adapter ignored `reading_names` when `extract` was given, so that line was dropped. Behaviour is unchanged.
  - Old-path imports in tests now point at the new modules.
- **Compatibility tests:** `tests/test_old_import_paths.py` is the only module that imports old paths. It checks that:
  - each old path warns with the new path and 0.4.0, the warning points at the importer, and its `__all__` names still resolve;
  - `batbase_mcp.__main__.main` is the new `main`;
  - `python -m cellpy_connectors.batbase_mcp --help` exits 0 and warns;
  - `batbase_results._meta is processing.read.meta_json`.
- **Guard:** `tests/test_layers.py::test_no_module_imports_an_old_path`. The old-path test that was there moved into the new file.
- **Docs:** the README package-layout paragraph; the `connector-base.md` "Old paths" row; `this-project.md`.
- **BatBase:** filed ife-bat/batbase#1312. It asks to point `cellpy_reference_check.py` at `cellpy_connectors.processing.read.meta_json` when BatBase's pin moves to 0.3. 0.2.0 has only the old path, so it cannot switch earlier.

## Verification

- `uv run pytest`: 451 passed, 3 skipped, 0 warnings. That is 450 before, minus the 11 old-path tests that moved, plus the 12 new ones. With `-W error::DeprecationWarning` the result is the same.
- `uv run ruff check .` and `uv run mypy` (53 files) are clean.
- The golden files (`json_contract.txt`, `read_contract.txt`, `mcp_tools.json`) are unchanged. `--help` is identical for all 9 commands (`cli_help_snapshot.py` before and after).
- `grep` finds no `tests._process` and no old-path import in `tests/`, apart from `test_old_import_paths.py`. In `cellpy_connectors/`, the only one is the logger name `"cellpy_connectors.batbase_mcp"`, which is not an import.

## Remaining work

- None for #64. At 0.4.0, delete the old-path modules, `_deprecated.py` and `tests/test_old_import_paths.py`. ife-bat/batbase#1312 must land before BatBase pins 0.4.0.
