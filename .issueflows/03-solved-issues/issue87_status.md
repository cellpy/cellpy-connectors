# Status — Issue #87: slices.py real-file paths, the fixture in CI, test hygiene

- [x] Done

Plan accepted with its recommendations: the Test13311 tests stay local-only (no CI secret); the shared fakes go to `tests/batbase_fakes.py` under their current names. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #87`).

## What's done

- **Tests first** (commit `fcee508`, on the old code): `tests/test_slices.py` (15 tests). They use small v9-shaped zips built with pyarrow, plus a fake cell for `cellpy.get`, and cover:
  - the last raw row per test across row groups, and groups skipped by their statistics;
  - empty row groups, and a group without the wanted ids;
  - a raw table without `test_id`;
  - URI matching (path map wins, basename fallback, Windows names, nameless files);
  - slices by `test_id`, by the steps' cycles, or whole;
  - an unmatched test, a test without a raw row, and `compact_ids_for_uris`.

  `slices.py` went from 80% to 98%. Only `_norm_path_key`'s `OSError` fallback is untested.
- **`slices.py` refactor:**
  - `_read_last_raw_by_test_id` → `_last_row_without_test_id` + `_row_groups_with`;
  - `default_open_built_slices` → `_test_frames` / `_has`;
  - `match_compact_test_ids` → `_index_raw_files` + `_match_uri`.

  Complexity C (17 / 13 / 12) → highest B (7).
- **No private imports in tests:** `processing.read._default_load_cellpy` is now the public `default_load_cellpy`, matching `default_open_built`. The new `tests/test_layers.py::test_no_test_imports_private_names_from_the_package` enforces it.
- **`tests/test_batbase_results.py` (1,412 lines) split by a script, moving every block unchanged:**
  - `tests/batbase_fakes.py` (the shared fakes, under their current names);
  - `test_batbase_process.py` (479), `test_batbase_streaming.py`, `test_batbase_companions.py`, `test_batbase_soc.py`;
  - `test_json_contract.py` and `test_batbase_cli_output.py` import from `tests.batbase_fakes`.

  The collected test names are identical before and after (600).
- **Fixture in CI: decided not now.** Recorded in `test-registry.md` ("Real-fixture tests"): how to run them locally, and when to revisit with a read-only token.

## Verification

- `uv run pytest`: 600 passed, 0 warnings, the same with `-W error::DeprecationWarning`. Total coverage is 97% (96% before).
- ruff and mypy are clean. The golden files are unchanged. No source change outside `slices.py` and the `read.py` rename.

## Remaining work

- None for #87. `tests/test_batbase_read.py` (805 lines) is now the largest test file, just over the issue's "~800"; it was not part of this split.
- Open from the re-score: #84 (`formats.py`), #85 (metadata mapping), #86 (`source.py`).
