# Status — Issue #46: Settings per owner; deduplicate BatBase CLI input handling

- [x] Done

Plan accepted with its three recommendations: frozen dataclasses with `from_env()` (no `pydantic-settings`); environment defaults only at public edges; `credentials.py` stays the secret resolver. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #46`).

## What's done

- **`processing/settings.py`:**
  - `ProcessingSettings(memory, reading, soc).from_env()` is the only reader of `CELLPY_CONNECTORS_*`; `reading_options_from_env()` covers `extract`, which reads only the reading knobs.
  - The parsers `memory_policy`, `reading_options`, `soc_enabled`, `soc_reanchor` and `soc_settings` are pure functions of a mapping. They moved here from `memory.py`, `readings.py` and `soc.py`, which keep only their dataclasses.
  - "Off" is one rule: `OFF_WORDS` (`off`, `none`, `never`), with flags also taking `FALSE_WORDS` (`0`, `false`, `no`). What blank means stays per variable: off for memory thresholds, on for SoC, cellpy's default for reading knobs.
  - The one widening is that reading knobs now also accept `never`.
- **`SocSettings(enabled, reanchor, reanchor_error)`** in `processing/soc.py`. `add_soc_columns(..., soc=)` no longer reads the environment, and an unreadable re-anchor setting is still reported as `mode: invalid`, never raised.
- **`ProcessSettings`** gains `reading` and `soc`. `ProcessSettings.from_env()` no longer reads `CELLPY_BATBASE_PATH_MAP` (BatBase's variable); the path map is passed in.
- **`batbase/settings.py`:** `BatBaseSettings(url, token, path_map_text, mcp_host, mcp_port, mcp_path, mcp_token).from_env()` and `.path_map(option)`.
  - The client's URL and static token, the MCP `__main__` defaults and the MCP fallback token (`session.resolve_bearer`) read through it.
  - `DEFAULT_URL`, `URL_ENV_VAR` and `TOKEN_ENV_VAR` live there; `cellpy_connectors.batbase` still re-exports them.
- **BatBase CLI:**
  - `_path_map(option, hint=)` replaces 4 copies of the fallback;
  - `_fail_on(...)` replaces the repeated "`ConnectorError` → stderr + exit 1" blocks (check, get, process, read);
  - `read` is one function plus `_emitter`, `_file_inputs` / `_test_inputs` (one shared loop over `_ReadInput`s) and `_read_files_map`;
  - the `noqa: C901` on `batbase_read` is gone, and `process`, `extract` and `read` are each at complexity 15 or less (ruff).
- **Re-export module** `batbase_results`: `soc_enabled` / `soc_reanchor` now come from `processing.settings` and take an `env` mapping.
- **Tests:**
  - new `tests/test_settings.py` (13): every variable → field, the defaults equal the dataclasses, the shared "off" rule, the per-variable blank meanings, the error messages word for word, unreadable re-anchor kept as data, `BatBaseSettings` (MCP token fallback, option over env, blank = unset), and no `CELLPY_BATBASE_` string in `processing/settings.py`;
  - the adapter (`tests/_process.py`) builds settings from the environment per call, as the old code did, and adds an `add_soc_columns` helper that reads SoC settings at call time;
  - `MemoryPolicy.from_env(...)` → `memory_policy(...)`, `ReadingOptions.from_env()` → `reading_options_from_env()`, `soc_enabled()` → `soc_enabled(os.environ)`.
- **Docs:**
  - README "Environment variables": one table grouped by owner (processing / BatBase / BatBase MCP), with defaults and "off" spellings;
  - `connector-base.md`: Settings row, including the `CELLPY_<NAME>_` prefix rule;
  - `this-project.md`.

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean (44 files).
- `uv run pytest`: 385 passed, 3 skipped (was 372; +13); warnings unchanged (75).
- `tests/data/json_contract.txt` unchanged vs `main`; `--help` of all 9 commands identical to `main`.
- A grep for `os.environ` / `getenv` finds only `processing/settings.py`, `batbase/settings.py` and `credentials.py`.
- The only `noqa: C901` left is `batbase/mcp/tools.py` `register()`, which is #55.

## Notes

- **Deviation from the plan:** the constant `PATH_MAP_ENV_VAR` stays defined in `processing/paths.py`, because `local_path`'s error text names it and that text is output. Only the *reading* moved: `batbase/settings.py` imports the name. `processing/` no longer reads any `CELLPY_BATBASE_*` value.
- **Pre-existing bug, kept as is (CLI output must not change):** `batbase extract --file <raw>` without `--instrument` prints `--instrument is required for raw files` and then `Exit: `, and exits 1 instead of 2. `typer.Exit` is a `RuntimeError`, so the command's generic `except Exception` catches its own `Exit(2)`. Worth a small fix of its own.

## Remaining work

- None for #46. The planned refactoring issues #42–#46 and #49 are done. #47 (`yolo`) and #55 (split `batbase/mcp/tools.py`) are still open.
