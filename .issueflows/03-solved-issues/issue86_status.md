# Status — Issue #86: Simplify batbase/source.py query dispatch and journal mapping

- [x] Done

Plan accepted (no open questions). Implemented and closed via `/iflow-close` (PR to `main`, `Closes #86`).

## What's done

- **Tests first** (commit `3cb043c`, on the old code): `tests/test_batbase_source_mapping.py` (44 tests, no cellpy, a fake client that records every API call):
  - `external_id`: digits only, 404 → `[]`, other errors raised, a non-row answer;
  - `cell_name`: label first, then the `name` / `device_name` fallback;
  - `test_name`; non-row listings dropped; an unknown kind (`[]` and a debug log);
  - the three tag strategies with their exact `get_all` calls;
  - the factory and default client;
  - every `journal_row_to_meta` and `journal_row_files` field.

  `source.py` went from 96% to 100%.
- **Refactor** (no behaviour change):
  - `_rows_for` dispatches through a kind → method table (`_rows_for_external_id`, `_rows_for_tag`, `_rows_for_cell_name`, `_rows_for_test_name`);
  - `_rows_for_tag` uses `_dict_rows`, `_tag_ids_named` and `_unique_by_id`;
  - `journal_row_to_meta` uses `_CELL_NUMBERS` / `_positive_numbers` and `_put_text`, keeping the original key order;
  - `journal_row_files` uses `_file_ref` with `_FILE_TEXT`.
- **Test registry:** rows added.

## Verification

| Function | Before | After |
| --- | --- | --- |
| `_rows_for` | C (17) | A |
| `_rows_for_tag` | C (14) | A |
| `journal_row_to_meta` | C (12) | B (6) |
| `journal_row_files` | C (11) | B (6) |

- The highest in `source.py` is now B (7). Its MI is 45.1. Coverage is 100%.
- `uv run pytest`: 694 passed, 0 warnings, the same with `-W error::DeprecationWarning`. `test_batbase_source.py`, including cellpy's conformance kit, ran with no skips. ruff and mypy are clean. The golden files are unchanged.

## Remaining work

- None for #86. Open from the re-score: #84 (`formats.py`).
