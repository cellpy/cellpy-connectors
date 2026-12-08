# Plan — Issue #75: Remove the deprecated old import paths

## Context

- **The precondition is met:** ife-bat/batbase#1312 is closed by BatBase PR #1313.
  - `cellpy_reference_check.py` imports `cellpy_connectors.processing.read.meta_json`, and BatBase pins `cellpy-connectors==0.3.0`.
  - BatBase has a test guarding that import (`src/tests/test_cellpy_reference_check_imports.py`).
  - `git grep` on BatBase's `origin/main` finds no code import of an old path. Only design-doc text mentions them: `cellpy-journal-api.md:48` names `cellpy_connectors.batbase_source.journal_row_to_meta`.
- **The user chose to remove them now (option 1).** The next release must therefore be **0.4.0**. It would also carry #72, #73 and #79.
- **Nothing else in this repository imports an old path:** `tests/test_layers.py::test_no_module_imports_an_old_path`. The `batbase-mcp` script points at `cellpy_connectors.batbase.mcp.__main__:main`.

## Approach

1. **Delete:**
   - `cellpy_connectors/batbase_results.py`, `batbase_source.py`, `batbase_cli.py`, `reading_names.py`;
   - `cellpy_connectors/batbase_mcp/` (`__init__`, `__main__`, `server`, `session`, `tools`);
   - `cellpy_connectors/_deprecated.py`;
   - `tests/test_old_import_paths.py`.
2. **`tests/test_layers.py`:**
   - drop `OLD_PATH_FILES` and the "no module imports an old path" guard, since there is nothing left to import;
   - keep the old names in `BATBASE_MODULES`, so `processing/` stays guarded;
   - add `test_old_import_paths_are_gone`: each of the 8 old paths raises `ModuleNotFoundError`, and so does `python -m cellpy_connectors.batbase_mcp`. The issue asked for this check.
3. **The MCP audit logger name (see Q1):** `batbase/mcp/session.py` logs under `"cellpy_connectors.batbase_mcp"`, the old module's name. I propose renaming it to `"cellpy_connectors.batbase.mcp"`, and updating the two `caplog` uses in `test_batbase_mcp_tools.py`. BatBase does not refer to it.
4. **Docs:**
   - **README:** the package-layout paragraph says the old paths were removed in 0.4.0, with the replacements: `cellpy_connectors.processing.*` / `cellpy_connectors.batbase.*`, and `batbase-mcp` or `python -m cellpy_connectors.batbase.mcp`.
   - **`connector-base.md`:** the "Old paths" row says they were removed in 0.4.0 (#75).
   - **`this-project.md`:** the same.
   - **`batbase-metadata-source.md`, `batbase-user-mcp.md`, `batbase-results.md`:** drop "old path … re-exports".
   - **`.issueflows/00-tools/moved_defs_check.py`:** its usage example names `batbase_results.py`; replace it with a neutral file name.
   - Historical files in `02-partly-solved-issues` / `03-solved-issues` stay as written.
5. **Changelog trailer:** removed old paths, with replacements (`batbase_results` → `processing.*` / `batbase.*`, `batbase_source` → `batbase.source`, `batbase_cli` → `batbase.cli`, `reading_names` → `processing.readings` / `processing.reading_rules` / `batbase.reading_names`, `batbase_mcp` → `batbase.mcp`). The logger rename goes in it too, if Q1 is accepted. HISTORY is filled at the 0.4.0 release.

The version is not bumped here. That is the release step, when you decide to release.

## Checks

- `python -c "import cellpy_connectors.batbase_results"` → `ModuleNotFoundError`. `batbase-mcp --help` and `python -m cellpy_connectors.batbase.mcp --help` still work.
- `--help` of all 9 `cellpy connectors` commands is identical. The golden files are unchanged.
- ruff, mypy and pytest pass, with 0 warnings. The test count is 587 − 12 (old-path tests) − 1 (guard) + the new removal test.

## Open questions

1. **Rename the MCP audit logger to `cellpy_connectors.batbase.mcp` (recommended)**, so it matches the package now that the old module is gone, in the same breaking release. The alternative is to keep `cellpy_connectors.batbase_mcp`: no log configuration anywhere has to change, but the name refers to a module that no longer exists. Does any deployment (odin) filter logs by that name?
2. **BatBase's stale design-doc mention** (`cellpy-journal-api.md:48`, `batbase_source.journal_row_to_meta`). Leave it to you (recommended), or open a one-line PR in ife-bat/batbase?
