# Status — Issue #84: Simplify batbase/formats.py worker-input parsing

- [x] Done

Plan accepted with its recommendation: `--files` keys use the same ASCII-digit rule as `--cellpy-targets`. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #84`).

## What's done

- **Tests first** (commit `9b5eee5`, on the old code): `tests/test_batbase_formats.py` (52 tests, no cellpy). They cover:
  - every `--cellpy-targets` and `--files` message, word for word;
  - the path and object forms, each mode, `existing`, `delta` / `manifest`, and `readings_tests`;
  - `read_targets_text` (file, stdin, unreadable);
  - raw and primary file selection and loaders;
  - `files_row_json` for failed, meta and table results.

  `formats.py` went from 94% to 100%.
- **Shared checks** (each caller passes its own message, so every message is unchanged):
  - `_test_id` (ASCII digits);
  - `_uri_list`;
  - `_cellpy_target`;
  - `_files_of_kind` (for `raw_files` / `primary_cellpy_uri`).
- **Splits:**
  - `_parse_one_target` → `_target_object`;
  - `load_files_map` → `_read_files_json` + `_files_target`;
  - `files_row_json` → `_meta_payload` / `_table_payload`, with the key order kept for `read_contract.txt`;
  - `_files_table` → `_discharge_absolute` + `_files_column`.
- **Module split:** after the function splits, `formats.py` MI was 32.8, below the target of 40. The worker-input parsing (`parse_cellpy_targets`, `read_targets_text`, `FilesTarget`, `load_files_map` and their checks) moved to the new `batbase/worker_input.py`.
  - `formats.py` re-exports the four public names (`X as X`), so existing imports keep working;
  - `cli_process` / `cli_read` import from `worker_input`.

  This is the same approach as `reading_rules` in #74. It was not in the plan, so it is recorded here.
- **Q1:** `--files` keys now follow the ASCII-digit rule. A key like `"²"` gives `--files key '²' is not an integer test id` instead of Python's `int()` error. Keys such as `"١٢"` (Arabic-Indic digits), which `isdigit()` used to accept, are now refused too. BatBase sends ASCII digits.
- **Docs:** `batbase-results.md` (where the worker input is parsed), and test registry rows.

## Verification

| Measure | Before | After |
| --- | --- | --- |
| Functions at C in `formats.py` | 6 (11–18) | 0; highest B (10) |
| MI | `formats.py` 29.3 | `formats.py` 50.0, `worker_input.py` 49.2 |
| Coverage | 94% | 100% / 100% |

- `uv run pytest`: 751 passed, 0 warnings, the same with `-W error::DeprecationWarning`.
- ruff and mypy (49 files) are clean.
- `read_contract.txt` / `json_contract.txt` are unchanged. `--help` is identical for all 9 commands.

## Remaining work

- None for #84. All issues from the post-0.4.0 re-score (#84–#87) are done.
