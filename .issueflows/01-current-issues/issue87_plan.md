# Plan — Issue #87: slices.py real-file paths, the fixture in CI, test hygiene

## Findings (main 2e106e6)

- **`processing/slices.py` is at 80% coverage.** The streamed-companion tests (`test_streaming_ingest.py`, real PEC files) cover the main path. Untested:
  - `compact_ids_for_uris` (93–103);
  - `_read_last_raw_by_test_id`: a raw parquet without a `test_id` column (122–131), an empty row group (138), a row group skipped by its `test_id` statistics (143), and a row group read without the wanted ids (147);
  - `default_open_built_slices`: a test with no match (173–174), and a summary without `test_id`, cut by the steps' cycles (179–188);
  - `_norm_path_key`'s `OSError` fallback (41–42).
- **The functions to bring to B:** `_read_last_raw_by_test_id` C (17), `default_open_built_slices` C (13), `match_compact_test_ids` C (12).
- **Private import:** `test_streaming_ingest.py` imports `processing.read._default_load_cellpy` to check that a built cell opens without raw rows. It is also `read_cellpy`'s default `load=`.
- **`tests/test_batbase_results.py` is 1,412 lines.** It has shared fakes at the top and around line 530, then five topics:
  - paths and raw files, process basics, and the process CLI (60–200);
  - target writes and `--cellpy-targets` (200–530);
  - streaming and append (530–850);
  - companions / `readings_tests` (850–1118);
  - SoC and re-anchoring (1119–1412).

  `test_json_contract.py` and `test_batbase_cli_output.py` import its fakes.

## Approach

### 1. `slices.py`: tests first, then the split

`tests/test_slices.py` (new), committed on its own as in #71 / #74:
- **`_read_last_raw_by_test_id`** on small v9-shaped zips built in the test with pyarrow: a `raw.parquet` member (cellpy's `V9_RAW_PARQUET` name) with chosen row groups:
  - several tests across row groups, where the last row per wanted test is returned;
  - a row group skipped by its statistics;
  - an empty row group;
  - a group without the wanted ids;
  - no `test_id` column (only test 0, last row of the last non-empty group);
  - no wanted ids.
- **`default_open_built_slices` / `compact_ids_for_uris`** with `cellpy.get` patched to return a fake cell (raw-file ids, steps, summary). The raw rows still come from a real zip. Cases:
  - a summary with `test_id`;
  - a summary cut by the steps' cycles;
  - neither, giving the whole summary;
  - an unmatched test, giving `None`.
- **`match_compact_test_ids`:**
  - the path-map match wins;
  - basename fallback, including several files with one name;
  - unmappable URIs;
  - Windows-style names.

These use `pytest.importorskip` for pyarrow / cellpy (both in the dev group).

Then the refactor:
- `_read_last_raw_by_test_id` → `_last_row_without_test_id(parquet, needed, columns)` plus `_row_groups_with(parquet, tid_column, needed)` (statistics and empty-group skipping), and a short loop;
- `default_open_built_slices` → `_test_frames(steps, summary, tids)` returns `(steps, summary)` for one test;
- `match_compact_test_ids` → `_index_raw_files(...)` plus `_match_uri(...)`.

### 2. No private imports in tests

- `processing.read._default_load_cellpy` → `default_load_cellpy`, matching `files.default_open_built` / `default_save`. `read_cellpy`'s default and the test use the public name.
- `tests/test_layers.py` gets a check that no test file imports a `_`-prefixed name from `cellpy_connectors` (`__version__` excepted). Patching an attribute such as `batbase_cli._client` with `monkeypatch` is not an import, so it stays allowed.

### 3. Split `tests/test_batbase_results.py`

The tests and the fakes move unchanged, by a script over the AST, keeping decorators and section comments:

| New file | Holds |
| --- | --- |
| `tests/batbase_fakes.py` | `FakeReading`, `FakeClient`, `FakeStreaming`, `_row`, `_file`, `_save_bytes`, `_process`, `_no_in_memory_load`, `_streamed_create`, `_commercial_row` |
| `tests/test_batbase_process.py` | paths, raw files, payloads, process basics, target writes, `--cellpy-targets`, CLI |
| `tests/test_batbase_streaming.py` | streaming, append, rebuild, continuation |
| `tests/test_batbase_companions.py` | `readings_tests` and companion readings |
| `tests/test_batbase_soc.py` | SoC and re-anchoring |

`test_json_contract.py` and `test_batbase_cli_output.py` import from `tests.batbase_fakes`. The test-registry rows get the new node ids.

Check: the set of collected test names is identical before and after (`pytest --collect-only -q`, compared by test name). No test file is above ~800 lines.

### 4. The fixture in CI (see Q1)

Record the decision in `test-registry.md` (and add the CI step if chosen).

## Checks

- `slices.py` coverage ≥ 95%, and no function in it above radon B.
- The new `test_layers` check passes; the golden files and `--help` are unchanged.
- ruff, mypy and pytest pass, with 0 warnings. The test count is unchanged apart from the new `test_slices.py` tests and the one new layer check.

## Open questions

1. **Run the Test13311 tests in CI?**
   - **(a) Not now (recommended):** record in `test-registry.md` that they run locally only (`/tmp/pec-fixtures/Test13311.csv`), and how to get the fixture. CI needs no secret.
   - **(b) Yes:** a CI step downloads `LGV_JP3_SK05A30027/pec01/Test13311.csv.zip` (about 4 MB compressed) from `cellpy/cellpy-pec-fixtures` with a read-only token, stored by you as a repository secret (for example `PEC_FIXTURES_TOKEN`). The step is skipped when the secret is missing (forks), and the test helper also looks for the zip in the CI path.
2. **Helper module name `tests/batbase_fakes.py` (recommended), with the helpers moved under their current names** so the move is a pure move. Renaming `_row` / `_file` / `_process` to public names could be a later cleanup.
