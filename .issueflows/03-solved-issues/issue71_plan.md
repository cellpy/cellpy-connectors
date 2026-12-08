# Plan — Issue #71: Split the BatBase CLI commands into validation, setup and output

## Goal

`process`, `extract` and `read` in `batbase/cli.py` become thin Typer functions: options → a plan (validation and setup) → a runner (loop and output).

| Measure | Now | Target |
| --- | --- | --- |
| Complexity | `batbase_process` 18, `batbase_extract` 18, `batbase_read` 16 (radon C) | no function above B (≤ 10) in `cli.py` or the new modules |
| `cli.py` maintainability index | 30.8 | ≥ 40 |
| `cli.py` length | 536 lines | < 450 lines |

Messages, exit codes, the golden JSON and `--help` stay byte-identical.

## What reading the code found (main f473a6b)

- **Tests patch `batbase.cli._client` (9×) and `_backend` (1×).** Both stay in `cli.py`, and the commands hand a client (or a client factory) and the backend to the runners. Dependency injection, so no test changes.
- **Tests patch functions in their own modules:** `batbase.processing.reading_extract` and `processing.readings.extract_checkup_readings`. The new modules must keep importing them **inside** the function, as `cli.py` does now. This also keeps `import cellpy_connectors.cli` free of cellpy, which a test checks.
- **`tests/test_layers.py` forbids importing `_`-prefixed names across modules.** The shared helpers (`_fail_on`, `_path_map`, `_reading_options_from_cli`) therefore become public names in a small `batbase/cli_common.py`.
- **`cli.py` coverage is 88%.** Untested:
  - the text (`--no-json`) output of `process` (ok, failed, "would post", "wrote …"), `extract` (with and without cycle) and `read`;
  - `extract`: a JSON map with several test ids (exit 2), a failure while opening or extracting (exit 1), a reading-names error at extract time (exit 1);
  - `read --file` with an unmapped URI, and a test without a cellpy file in BatBase;
  - a bad `CELLPY_CONNECTORS_*` setting in `process` (exit 2).

## Approach

### 1. Tests first: `tests/test_batbase_cli_output.py` (new)

The new tests run on today's code and are committed on their own, as in #74. They pin each untested path above with the same fakes the existing CLI tests use: `FakeClient`, `_client` / `_backend` patches and fake `load` / `extract`. They assert the exact stdout and stderr text and the exit code.

### 2. New modules (helpers only; the commands and their options stay in `cli.py`)

- **`batbase/cli_common.py`:**
  - `fail_on(*errors)`, `path_map_option(option, *, hint)`, `reading_options_from_cli(env, …)`, moved from `cli.py` and renamed public;
  - `cli.py` keeps `_client`, `_backend` and `_parse_params`.
- **`batbase/cli_process.py`:**
  - `ProcessPlan` (frozen: test ids, targets, reading names, options, settings, source, dry run, JSON);
  - `plan_process(...)`: settings, `--reading-names`, `--cellpy-targets`, `--cellpy-root`, with the same usage errors and exit 2;
  - `run_process(plan, client, backend) -> int` (failures);
  - `echo_process_result(item, *, as_json, dry_run)`.
- **`batbase/cli_extract.py`:**
  - `ExtractPlan` (path, rules or names, options, instrument);
  - `plan_extract(...)`: path, options, reading names, single-test rules, `--instrument` check, with the same messages and exit 2;
  - `run_extract(plan) -> list[dict]`: open or load, extract, exit 1 on failure;
  - `echo_readings(path, payload, *, as_json)`.
- **`batbase/cli_read.py`:**
  - `check_read_mode(test_ids, files, files_json, what, series)` for the usage errors;
  - `read_request(...)`;
  - `run_read_inputs(inputs, request, emit) -> int`;
  - the existing `_emitter`, `_ReadInput`, `_file_inputs`, `_test_inputs` and `_read_files_map`, moved and made public: `emitter`, `ReadSource`, `file_inputs`, `test_inputs(ids, mapping, client_factory)`, `read_files_map`.

A command then reads like this:

```python
plan = plan_process(test_ids, source=source, path_map=path_map, ...)
failed = run_process(plan, _client(url, anonymous, plan.scope), _backend())
if failed:
    raise typer.Exit(code=1)
```

Order of side effects stays the same: the client is still built after validation, and the path map is still read first.

### 3. Docs

- `connector-base.md`: a row or note saying the BatBase CLI is split into `cli.py` (commands and options), `cli_common` and one module per command.
- `README.md`: unchanged. The CLI it documents is the same.

## Checks

- radon: no C in `batbase/cli*.py`. `cli.py` MI ≥ 40 and < 450 lines.
- `--help` of all 9 commands is byte-identical (`cli_help_snapshot.py`, before and after). `json_contract.txt` and `read_contract.txt` are unchanged.
- The new output tests pass before and after, unchanged. Coverage of `batbase/cli*.py` ≥ 95%.
- ruff, mypy and pytest pass, with 0 warnings. `test_layers` passes (no private cross-module imports; cellpy-free import).

## Open questions

1. **Three command modules plus `cli_common` (recommended)**, or a single `cli_helpers.py`? One module per command keeps each under ~200 lines and puts a command's plan next to its runner. A single helper module would be about 400 lines again.
2. **Public names for the moved helpers (recommended).** The layer test forbids `_` imports across modules. The new modules' docstrings say they are CLI internals, not API. The alternative is to relax the layer rule for `batbase/cli*`, which I would not do.
