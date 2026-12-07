# Status — Issue #44: Split `process_test` behind `ProcessingSource` and `CellpyBackend`

- [x] Done

Plan accepted with its three recommendations: a source protocol with 3 methods (`describe_test`, `readings_payload`, `post_readings`; the post label lives in the BatBase source); the new `process_test` API with no compatibility wrapper; a test adapter (`tests/_process.py`) for the existing scenario tests. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #44`).

## What's done

- **`processing/backend.py`:**
  - `CellpyBackend` (`Protocol`): `load`, `save`, `build`, `append`, `open_built`, `open_built_slices`, `stamp`, `add_soc_cell`, `add_soc_file`, `run_isolated`.
  - `DefaultCellpyBackend`: a frozen dataclass of plain functions, so isolated builds can still pickle them.
  - `stamp` has one fixed signature; `call_stamp` and its `except TypeError` fallback are deleted.
- **`processing/pipeline.py`:**
  - `TestJob`, which carries the connector's wording as data: `raw_files_hint`, `loader_field`. It sets `__test__ = False`, so pytest doesn't collect it.
  - `ProcessingSource` (`Protocol`), `ProcessSettings` (+ `from_env`), and `ProcessResult` (moved here).
  - `process_test(source, backend, test_id, *, target, extract, settings)`: 6 parameters. Its steps are `_describe` → `_plan` → `_in_memory` / `_streamed` (`_stamp`, `_streamed_readings`, `_companion`) → `_post_all`.
  - `_attempt` is the only `except Exception`, and it re-raises `ConnectorAuthError`. A failed write or move raises to the boundary, which reports it, drops companions and skips the post, as before.
- **`batbase/processing.py`:**
  - `BatBaseProcessingSource(client, label=…)`: GET `test-experiment`, `cell_metadata` + `raw_files`, `readings_payload`, and the bulk POST.
  - `reading_extract(reading_names, test_id, options)`.
  - `RAW_FILES_HINT` keeps the old error text.
- **CLI:** `process` builds the source, the settings and `_backend()` once (`_backend()` is a patch point, like `_client`), then calls the pipeline per test.
- **External link key:** `CellMetadata.external_source`. BatBase's `cell_metadata` sets `"batbase"`; `apply_cell_meta`, `stamp_meta_document` and `default_stamp` write `external_links[external_source]`, and no link is written without a source. This resolves the #45 leftover; BatBase's files are unchanged.
- **Re-export module** `batbase_results` adds `BatBaseProcessingSource`, `DefaultCellpyBackend`, `ProcessSettings`, `reading_extract`. `process_test` / `ProcessResult` point at the pipeline: an **API change**, as decided.
- **Tests:**
  - `tests/_process.py` adapter (old keywords → source / backend / settings; unknown keywords rejected);
  - stamp fakes accept the keywords;
  - the CLI tests patch `batbase_cli._backend` and `batbase.processing.reading_extract`;
  - `streaming_chunks` is patched in `processing.pipeline`;
  - 3 `test_cell_metadata` expectations name `external_source="batbase"`;
  - new `tests/test_pipeline.py` (9 tests) with a non-BatBase `FakeLims` source: a dry run end to end, posting to the source, the connector's wording, auth errors from describe and from post, a failed post, a failed write posting nothing, a failed move dropping companions, and `stamp` getting its keywords with its own `TypeError` reported once.
- **Tool and docs:**
  - `chunk_rss_probe.py` uses the new API. It also now prints `ingest.as_dict()`; it had been broken since #43.
  - README: Python example, layout table, "Processing tests from another connector".
  - `connector-base.md`: the Processing row; alternatives; the leftover now covers only `_batbase_table`.
  - `batbase-results.md`: the Pipeline row. `this-project.md`.

## Verification

- `uv run ruff check .` clean (no `noqa: C901` in the pipeline; every step is below complexity 15); `uv run mypy` clean (42 files).
- `uv run pytest`: 372 passed, 3 skipped (was 363; +9 pipeline tests); warnings unchanged (75).
- `tests/data/json_contract.txt` unchanged vs `main`; `--help` of all 9 commands identical.
- `grep` on `processing/`: no `test-experiment`, `test-observation`, `bulk`, `instrument_loader`, `specific_basis` or `"batbase"`. There is 1 `except Exception` in `pipeline.py` and no `except TypeError`.
- The real child-process build (`test_isolated_build_runs_in_child_process`) passes with `DefaultCellpyBackend`.
- Sizes: `pipeline.py` 447 lines, `backend.py` 73, `batbase/processing.py` 90.

## Notes

- With an external-raws target (manifest / delta) and an owner test that has no raw files, the error is still the "no loader" message, as before. The order of the checks is unchanged.

## Remaining work

- None for #44. Next in the connector order: #46 (settings); #47 is independent; #55 (split `batbase/mcp/tools.py`) was filed as a follow-up.
