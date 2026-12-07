# Plan — Issue #46: Settings per owner; deduplicate BatBase CLI input handling

## Goal

Read the environment in one place per owner: processing (`CELLPY_CONNECTORS_*`) and BatBase (`CELLPY_BATBASE_*`, `BATBASE_MCP_*`). Build the settings once at the edge (CLI command, MCP server start, public constructors) and pass them down. Also remove the repeated input handling in the BatBase CLI. Variable names, meanings and CLI output stay the same.

## Constraints

- **No visible change:**
  - `tests/test_json_contract.py` keeps `json_contract.txt` untouched; `--help` stays identical (`cli_help_snapshot.py`).
  - Error messages for bad values stay word for word, with the same exit codes: 2 for usage, 1 for failures.
  - An unreadable SoC re-anchor setting still does **not** fail a run; it shows up as `soc.reanchor.mode = "invalid"` with a reason.
- **"Off" spellings:** today they differ per helper:
  - memory thresholds: blank / `off` / `none` / `never`;
  - reading knobs: blank / `off` / `none` / `default`;
  - the SoC flag and re-anchor: `off` / `0` / `false` / `no` / `none` / `never`.

  One shared rule: `OFF_WORDS = {"off", "none", "never"}`, blank means "unset". Flags also take `0` / `false` / `no`, and reading knobs keep `default`. No value that is valid today changes meaning: `STREAM_MIN_MIB=0` is still 0 MiB. Only some spellings that are rejected today become accepted, e.g. `never` for a tolerance.
- **Layers:** `processing/settings.py` names no `CELLPY_BATBASE_*` variable. `CELLPY_BATBASE_PATH_MAP` moves out of `processing/paths.py` and `ProcessSettings.from_env` into `batbase/settings.py`. `tests/test_layers.py` still passes.
- **No new dependency:** frozen dataclasses with `from_env()`, not `pydantic-settings` (see Q1).

### Prior art

- `MemoryPolicy.from_env`, `ReadingOptions.from_env`, `soc_enabled(env)` and `soc_reanchor(env)` already take an optional mapping. Their parsing moves unchanged into pure `parse(env)` functions.
- `credentials.resolve_secret`: argument → env → keyring for secrets (#3). It stays the secret resolver (Q3).
- `ProcessSettings` (#44), `cli_help_snapshot.py`, and the golden JSON test (#43).

## Approach

### Processing settings — `processing/settings.py`

- `OFF_WORDS`, `is_off(text)`, `flag(text, default)`: the one rule for "off".
- `ProcessingSettings(memory: MemoryPolicy, reading: ReadingOptions, soc: SocSettings)` and `ProcessingSettings.from_env(environ=None)`. This is the **only** `os.environ` read for `CELLPY_CONNECTORS_*`.
- The parsers become pure and take a `Mapping`: `MemoryPolicy.parse(env)`, `ReadingOptions.parse(env)`, `SocSettings.parse(env)`. `SocSettings(enabled, reanchor: ReanchorSettings | None, reanchor_error: str | None)` keeps today's "invalid" path as data.
- `add_soc_columns(..., soc: SocSettings)` takes the settings instead of reading the environment.
- `ProcessSettings` gains `soc`. `ProcessSettings.from_env()` uses `ProcessingSettings.from_env()`; its `path_map` default becomes `[]`, because the path map is BatBase's.
- `process_test(settings=None)` is still the public edge default. Its default `extract` uses the settings' reading options.

### BatBase settings — `batbase/settings.py`

- `BatBaseSettings(url, token, path_map, mcp_host, mcp_port, mcp_path, mcp_token)` and `from_env(environ=None)`. These are today's defaults: `http://localhost:8000`, `127.0.0.1`, `8100`, `/mcp`; the MCP token falls back to `CELLPY_BATBASE_TOKEN`.
- `BatBaseSettings.path_map(option)` is the single `--path-map` fallback: the option, else the env var, parsed.
- `BatBaseClient(base_url=None, access_token=None, …)` and `BatBaseMetadataSource()` take `None` from `BatBaseSettings.from_env()`. These are public constructors, and cellpy builds the metadata source with no arguments.
- The MCP `__main__` defaults and `session.resolve_bearer` use `BatBaseSettings`.
- `client_id` / `client_secret` stay with `credentials.resolve_secret`, which adds the keyring.

### BatBase CLI — `batbase/cli.py`

- **One path-map helper:** `_path_map(option)` wraps `BatBaseSettings.path_map`, with `BadParameter` on bad input. It replaces 4 copies.
- **One error context manager:** `_fail_on(ConnectorError)` echoes to stderr and exits 1. It replaces the repeated `except ConnectorError … Exit(1)` blocks. Other exit codes stay where they are.
- **`batbase_read`:**
  - the `--files` mode goes into `_read_files_map(...)`;
  - `--file` and test ids share one loop over `_read_inputs(...)`, which yields `(uri, test_id, path | error)`;
  - result: no `noqa: C901`, and `process`, `extract` and `read` are each at complexity 15 or less.
- **Settings built once per command:** `process` builds `ProcessingSettings.from_env()` once and passes memory / reading / SoC down, with the same exit code 2 on a bad value.

### Docs

- README: one table of all variables, grouped by owner (processing / BatBase / BatBase MCP / credentials), with defaults and "off" spellings.
- `connector-base.md`: a decision row: a new connector uses `CELLPY_<NAME>_*` and its own settings class, built at its edge.
- `this-project.md`: one line.

## Order

1. Add `processing/settings.py` with the pure parsers; switch `add_soc_columns` and the pipeline; update the tests that call `MemoryPolicy.from_env()` (13) / `soc_*` (4) to build settings.
2. Add `batbase/settings.py`; switch the client, the metadata source, MCP `__main__` / session, and the CLI path-map uses.
3. CLI: the `_path_map` / `_fail_on` helpers and the `batbase_read` split.
4. New tests, then docs.

## Files to touch

- New: `cellpy_connectors/processing/settings.py`, `cellpy_connectors/batbase/settings.py`, `tests/test_settings.py`.
- `processing/memory.py`, `readings.py`, `soc.py`, `pipeline.py`, `paths.py` (drops `PATH_MAP_ENV_VAR`, which moves to `batbase/settings.py`; the old name stays importable from the re-export modules).
- `batbase/client.py`, `source.py`, `cli.py`, `mcp/__main__.py`, `mcp/session.py`.
- The re-export modules (`batbase_results`, `reading_names`) get any moved names.
- Tests: `test_memory_policy.py`, `test_batbase_results.py`, `test_streaming_ingest.py`, `test_json_contract.py` (scenario code only), `tests/_process.py`; others as `os.environ`-dependent fixtures need.
- README, `connector-base.md`, `this-project.md`.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass; warning count unchanged.
- `json_contract.txt` unchanged; `--help` identical; the existing CLI tests pass with unchanged expectations: exit codes, stderr text, JSON lines.
- A grep for `os.environ` / `getenv` finds them only in `processing/settings.py`, `batbase/settings.py` and `credentials.py`.
- `ruff` reports no `noqa: C901` in `batbase/cli.py`; the remaining ones are only in `batbase/mcp/tools.py`, which belongs to #55.
- New `tests/test_settings.py`:
  - every variable → its field, with defaults;
  - the shared "off" rule, including that `STREAM_MIN_MIB=0` stays 0 and `CELLPY_CONNECTORS_SOC=` (blank) stays on;
  - an invalid re-anchor setting gives `reanchor_error`, not an exception;
  - a bad threshold gives the same `ValueError` text as today;
  - `BatBaseSettings`: defaults, MCP token fallback, path-map option-over-env;
  - `processing/settings.py` has no `CELLPY_BATBASE_` string.

## Open questions

1. **Frozen dataclasses with `from_env()` (recommended)**, not `pydantic-settings`. That avoids a new runtime dependency and keeps our exact error messages; the codebase already uses this pattern (`MemoryPolicy`, `ReadingOptions`). Alternative: `pydantic-settings` `BaseSettings`, which brings validation for free but adds a dependency and pydantic's own error texts.
2. **Defaults from the environment only at public edges (recommended).** These are the CLI commands, the MCP start, `process_test(settings=None)`, `BatBaseClient()` and `BatBaseMetadataSource()`. Everything below them takes explicit values: `add_soc_columns`, the parsers, the pipeline steps. Alternative: require settings everywhere. That would break `BatBaseClient()` and cellpy's no-argument construction of the metadata source.
3. **`credentials.py` stays the secret resolver (recommended).** It reads the environment for secrets (argument → env → keyring) and counts as a settings module for the "only settings modules read `os.environ`" rule. Alternative: move secret env reads into each connector's settings. That would split the documented precedence across modules and bypass the keyring step.
