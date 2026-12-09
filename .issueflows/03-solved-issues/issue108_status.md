# Status — Issue #108: Skip raw files with no data rows in multi-file / cell-level builds

- [x] Done

Built to the accepted plan: probe first, then build.

## What's done

- **Probe (`processing/files.py`):**
  - `is_no_data_error(exc)` matches cellpy 2.2's builtin `OSError` "Could not read any data from …" and "Could not read … Loader returned None …";
  - `default_has_rows(path, loader)` runs `cellpy.get` and returns False only for that error. Any other error returns True, and the build reports it as before.
- **Backend:** `CellpyBackend.has_rows` / `DefaultCellpyBackend.has_rows` (default `default_has_rows`).
- **Pipeline (`processing/pipeline.py`):** `_skip_empty_raws` runs before a streamed build or append of two or more raw files. It probes each file up to `EMPTY_PROBE_MAX_BYTES` (1 MiB):
  - an empty file is left out, listed in `skipped_raw` and logged as a warning;
  - all files empty → `ProcessingError("Test N: no raw file has data rows: <names>")`;
  - single files and larger files are not probed.
- **Result:** `ProcessResult.skipped_raw: [{"uri", "reason": "no data rows"}]`, always present. In `as_dict` it comes right after `raw_inputs`. The skipped file stays in `raw_inputs`.
- **Fixture:** `tests/data/pec_header_only/Test99999.csv` holds the 46 header lines of `Test25195.csv` with the test id set to 99999. cellpy raises the no-data error on it.
- **Tests:**
  - real cellpy (`test_streaming_ingest.py`, +8): create with the empty file first, middle and last; rebuild; append; all-empty; a single empty file (cellpy's error as before); `default_has_rows`. The old pipeline fails create ×3 and rebuild.
  - fake backend (`test_pipeline.py`, +5): skipped file and warning, all-empty, single file not probed, size threshold, other build errors not swallowed.
  - `test_files.py` (+7): `is_no_data_error` cases.
- **Fakes:** the fake-backend tests that build several raw files now pass `has_rows` explicitly (`every_file_has_rows` in `batbase_fakes.py`). Their "no cellpy" docstrings stay true: a run with a raising probe fails only the real-cellpy tests.
- **Golden file:** the deliberate change to `json_contract.txt` only inserts `"skipped_raw": [], ` (checked by removing it and diffing against the old file). The key-set test in `test_batbase_process.py` now lists `skipped_raw`.
- **Docs:** a row "Empty raw files (#108)" in `batbase-results.md` (with the rejected alternatives), a `raw_inputs` note, and a README paragraph.

## Verification

- 883 passed, 0 warnings. ruff and mypy are clean.
- Coverage: `pipeline.py`, `backend.py` and `results.py` are at 100%; `files.py` is at 97%, and its 4 missed lines are older code. The total is 99%.
- radon: no function rates C. `--help` is unchanged.

## Remaining work

- None for #108.
- Follow-up outside this repository: ask cellpy (jepegit/cellpy) for a typed no-data exception and a `skip_empty` option. Then `is_no_data_error` can match the type instead of the message.
