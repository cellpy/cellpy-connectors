# Status — Issue #71: Split the BatBase CLI commands into validation, setup and output

- [x] Done

Plan accepted with its recommendations: three command modules plus `cli_common`, with public names for the moved helpers (the layer test forbids `_` imports across modules). Implemented and closed via `/iflow-close` (PR to `main`, `Closes #71`).

## What's done

- **Tests first** (commit `5bdab97`, on the old code): `tests/test_batbase_cli_output.py` (20 tests) pins the paths that had no test, with exact stdout and stderr and exit codes:
  - the `--no-json` output of `process`, `extract` and `read`;
  - the usage errors of `process` and a bad `CELLPY_CONNECTORS_*` setting (exit 2);
  - `extract`'s name list, one-test and several-test rule maps, raw loads with `--instrument`, and bad options;
  - `read`'s unmapped `--file` and test URIs.

  `batbase/cli.py` coverage went from 88% to 100% before the split.
- **The split.** `cli.py` keeps the commands, their Typer options and docstrings (so `--help` cannot change), and `_client` / `_backend` / `_parse_params`. The work moved out:
  - **`cli_common.py`:** `fail_on`, `path_map_option`, `reading_options_from_cli`;
  - **`cli_process.py`:** `ProcessPlan`, `plan_process`, `run_process(plan, client, backend)`, `echo_process_result`;
  - **`cli_extract.py`:** `ExtractPlan`, `plan_extract`, `run_extract`, `echo_readings`;
  - **`cli_read.py`:** `check_read_mode`, `read_request`, `ReadSource`, `file_inputs`, `test_id_inputs(ids, mapping, client)`, `read_inputs`, `emitter`, `read_files_map`.
- **Seams kept:**
  - the commands pass `_client(...)` and `_backend()` to the runners, so the tests' patches of `batbase.cli._client` / `_backend` still apply;
  - heavy imports stay inside functions, so the existing patches of `batbase.processing.reading_extract`, `processing.readings.extract_checkup_readings`, `processing.files.default_open_built` and `processing.read.read_cellpy` still apply, and the CLI imports without cellpy.
- **Docs:** a "CLI layout" row in `connector-base.md`, and test registry rows.

## Verification

| Measure | Before | After |
| --- | --- | --- |
| Highest complexity in `batbase/cli*.py` | C (18) | **B (8)** |
| MI `cli.py` | 30.8 | **62.8** (new modules 53.6–79.3) |
| `cli.py` lines | 536 | **268** |
| Coverage `batbase/cli*.py` | 88% | **100%** |

- `--help` of all 9 commands is byte-identical (snapshot taken before the split, compared after). `json_contract.txt` and `read_contract.txt` are unchanged.
- `uv run pytest`: 575 passed, 3 skipped, 0 warnings (555 + 20), the same with `-W error::DeprecationWarning`. ruff and mypy (58 files) are clean. `test_layers` passes.

## Remaining work

- None for #71. Open: #79 (order dependence of the plain capacity, needs the Test13311 fixture) and #75 (0.4.0 removal).
