# Status — Issue #75: Remove the deprecated old import paths

- [x] Done

Plan accepted with its recommendations: rename the MCP audit logger to `cellpy_connectors.batbase.mcp`; leave BatBase's stale design-doc mention to the user. Done now rather than at a later 0.4.0 (the user's choice), so **the next release must be 0.4.0**. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #75`).

## Precondition

ife-bat/batbase#1312 was closed by BatBase PR #1313: `cellpy_reference_check.py` imports `processing.read.meta_json`, the pin is `cellpy-connectors==0.3.0`, and a BatBase test guards it. `git grep` on BatBase's `origin/main` found no code import of an old path, only design-doc text (`cellpy-journal-api.md:48` names `batbase_source.journal_row_to_meta`; left to the user).

## What's done

- **Deleted:**
  - `batbase_results.py`, `batbase_source.py`, `batbase_cli.py`, `reading_names.py`;
  - `batbase_mcp/` (`__init__`, `__main__`, `server`, `session`, `tools`);
  - `_deprecated.py`;
  - `tests/test_old_import_paths.py`.
- **`tests/test_layers.py`:**
  - `test_old_import_paths_are_gone` checks that the 8 old paths raise `ModuleNotFoundError`;
  - `test_old_mcp_module_no_longer_runs` checks that `python -m cellpy_connectors.batbase_mcp` fails;
  - the "no module imports an old path" guard and `OLD_PATH_FILES` are gone, since there is nothing left to import. `processing/` is still guarded against the old names.
- **MCP audit logger:** `cellpy_connectors.batbase_mcp` → `cellpy_connectors.batbase.mcp` (`batbase/mcp/session.py`; the two `caplog` uses in `test_batbase_mcp_tools.py`). BatBase does not refer to it.
- **Docs:**
  - the README has a removed → use table, and the logger note;
  - the "Old paths" row in `connector-base.md`, and `this-project.md`;
  - `batbase-metadata-source.md`, `batbase-results.md`, `batbase-user-mcp.md`;
  - the usage example in `moved_defs_check.py`;
  - test registry rows.

## Verification

- `uv run pytest`: 584 passed, 0 warnings (587 − 11 old-path tests − 1 guard + 9 removal checks). ruff and mypy (48 files) are clean.
- `batbase-mcp --help` and `python -m cellpy_connectors.batbase.mcp --help` work. `import cellpy_connectors.batbase_results` raises `ModuleNotFoundError`.
- `--help` of all 9 commands is identical to `main`. The golden files are unchanged. A built wheel has no old-path module.

## Remaining work

- None for #75. **Next release: 0.4.0** (also carries #72, #73, #79). Its HISTORY section gets the removal table from the changelog trailer.
- BatBase: `cellpy-journal-api.md:48` (and `docs/designs/` copy) still names `cellpy_connectors.batbase_source.journal_row_to_meta`; the new path is `cellpy_connectors.batbase.source.journal_row_to_meta`.
