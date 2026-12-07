# Plan — Issue #44: Split `process_test` behind `ProcessingSource` and `CellpyBackend`

## Goal

Turn the 22-parameter, 260-line `process_test` into a short, connector-neutral pipeline in `processing/`. A connector supplies a small `ProcessingSource`; the cellpy calls come from a `CellpyBackend`. BatBase becomes one implementation of the source, and `process --json` prints exactly what it prints today.

## Constraints

- **Output unchanged:** `tests/test_json_contract.py` (from #43) must pass with `tests/data/json_contract.txt` untouched. That includes the error texts in it, e.g. `"Test 7 has no raw files in BatBase (add them under Data files)."`. CLI `--help` must stay identical.
- **Error contract unchanged:**
  - `ConnectorAuthError` propagates.
  - Any other failure of a test becomes `result.error`.
  - A failed write is reported, and nothing is posted.
  - A failed move of a streamed file onto its target also drops the companion results.
  - A failed owner post still posts the companions.
  - Each companion's extract or post failure goes on that companion only.

  All of this goes through **one** `except Exception`.
- **Layers:** `processing/` gets no BatBase endpoints, row fields or wording (`tests/test_layers.py` still passes). The BatBase hint text arrives as data from the source.
- **Isolated builds:** these run the backend's `build` / `append` in a spawned child process, so they must stay picklable. The default functions are module-level, as today.
- Out of scope: settings (#46); a real second connector; splitting `batbase/mcp/tools.py`.

### Prior art

- `processing/ingest.py` (`plan_ingest`, `stream_ingest`, `scratch_dir`, `ingest_raws`), `processing/files.py` (`default_*`, `CellpyWriteInfo.stamped`), `processing/soc.py` (`add_soc_columns`), `processing/slices.py`, `processing/readings.py` (`bound_extract`): reused as they are.
- #43's models (`IngestInfo`, `SocReport`, `ReadingNames`) and `tests/test_json_contract.py`: the shapes are fixed, and their text is pinned.
- `.issueflows/00-tools/cli_help_snapshot.py`.

## Approach

### New in `processing/`

**`processing/backend.py`** (about 90 lines)
- `CellpyBackend`: a `Protocol` with `load`, `save`, `build`, `append`, `open_built`, `open_built_slices`, `stamp`, `add_soc_cell`, `add_soc_file` and `run_isolated`.
- `stamp` gets one fixed signature: `stamp(path, meta, *, compact_test_ids, external_id)`.
- `DefaultCellpyBackend`: a frozen dataclass whose fields default to today's `default_*` functions and `run_in_child`. Tests replace one part with `DefaultCellpyBackend(load=fake)`; every field holds a plain function, so isolated builds can still pickle `build` / `append`.
- `call_stamp` and its `except TypeError` fallback are deleted.

**`processing/pipeline.py`** (about 380 lines)
- `TestJob(test_id, uris, loader, metadata: CellMetadata, raw_files_hint="")`: what a source says about one test. The hint is appended to the generic "has no raw files" message; BatBase passes `" in BatBase (add them under Data files)"`, so the text stays the same.
- `ProcessingSource` (`Protocol`):
  - `describe_test(test_id) -> TestJob`;
  - `readings_payload(test_id, readings) -> list[dict]`;
  - `post_readings(test_id, payload) -> Any`.
- `ProcessSettings(path_map, dry_run=False, cellpy_root=None, memory=MemoryPolicy())` and `ProcessSettings.from_env()`.
- `ProcessResult` and the `_record_*` helpers move here from `batbase/processing.py`.
- **`process_test(source, backend, test_id, *, target=None, extract=None, settings=None) -> ProcessResult`** has 6 parameters. It is the pipeline:
  1. `_describe`: job, raw paths, `raw_inputs`, sizes;
  2. `_plan`: ingest mode, forced / isolated / chunk rows, keywords, destination;
  3. `_in_memory` or `_streamed`: load / build, stamp, SoC, readings for the owner and its companions;
  4. `_write`;
  5. `_post`.

  Each step is a function of its own, below complexity 15.
- `_attempt(step) -> (value, error)` is the only `except Exception` (`noqa: BLE001`). It re-raises `ConnectorAuthError`. Every place listed in the error contract uses it, and the per-place behaviour (return early, drop companions, keep going) is explicit in the orchestrator.

### BatBase side (`batbase/processing.py`)

- `BatBaseProcessingSource(client, label=DEFAULT_SOURCE)`:
  - `describe_test` does today's GET + `cell_metadata` + `raw_files`;
  - `readings_payload` uses `formats.readings_payload`;
  - `post_readings` POSTs to `test-observation/bulk` with `{"source": label, …}`.
- `reading_extract(reading_names, test_id, options) -> Callable`: today's `rules_for_test` + `bound_extract` wiring.
- The CLI `process` command builds the source once and the backend through `_backend()`. Like `_client()`, that is one place tests can patch. It then calls the pipeline per test with `target` and `extract`.
- Re-export modules (`batbase_results`) point `process_test` / `ProcessResult` at the new module. This is a deliberate **API change**: `process_test(client, test_id, load=…)` becomes `process_test(BatBaseProcessingSource(client), DefaultCellpyBackend(), test_id, …)`. Update the README example and `chunk_rss_probe.py`.

### Tests

- `tests/_process.py`: `run_test(client, test_id, **old_keywords)` maps the old keywords (`load=`, `save=`, `stamp=`, `path_map=`, `cellpy_target=`, `dry_run=`, `memory=`, `source=`, `reading_names=`, …) onto `BatBaseProcessingSource`, `DefaultCellpyBackend`, `ProcessSettings`, `target` and `extract`. The ~30 scenario tests change their import, not their bodies, and still exercise the real pipeline.
- Fake `stamp`s get the fixed signature (`lambda p, m, **kw: None`, 9 places).
- The CLI tests patch `batbase_cli._backend` instead of wrapping `process_test`.
- New `tests/test_pipeline.py`:
  - an end-to-end dry run with a **non-BatBase fake source** (its own payload format, no client);
  - the error contract case by case: write failure skips the post; replace failure drops companions; owner post failure still posts companions; auth errors propagate from `describe_test` and from `post_readings`;
  - `stamp` gets its keywords and a `TypeError` inside it is reported, not retried.

## Order

1. Write `processing/backend.py`, then `processing/pipeline.py` (the code moves from `process_test`, split into steps), then `BatBaseProcessingSource`, then the CLI.
2. Add `tests/_process.py`; update the imports, the stamp fakes and the CLI patch point.
3. Add `tests/test_pipeline.py`.
4. Update the docs: the README (Python example, "Adding a connector": a processing source), `batbase-results.md` (pipeline steps, protocols), `connector-base.md` (decision row: the two protocols, one error boundary), `this-project.md`.

## Files to touch

- New: `cellpy_connectors/processing/backend.py`, `cellpy_connectors/processing/pipeline.py`, `tests/_process.py`, `tests/test_pipeline.py`.
- `cellpy_connectors/batbase/processing.py`: becomes `BatBaseProcessingSource` + `reading_extract` (~120 lines).
- `cellpy_connectors/processing/files.py`: `call_stamp` removed; `default_stamp` keeps its signature.
- `cellpy_connectors/batbase/cli.py`: `process` uses the pipeline; adds `_backend()`.
- `cellpy_connectors/batbase_results.py`: re-export the new names.
- Tests: `test_batbase_results.py`, `test_streaming_ingest.py`, `test_memory_policy.py`, `test_reading_names.py`, `test_cell_metadata.py`, `test_batbase_read.py`, `test_json_contract.py` (imports, stamp fakes, patch points).
- `.issueflows/00-tools/chunk_rss_probe.py`, README, design docs.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass; warning count unchanged.
- `test_json_contract.py` passes with `json_contract.txt` untouched.
- `tests/test_layers.py` passes.
- The `--help` snapshot is identical.
- After the change:
  - `grep "noqa: C901"` finds none in the pipeline, and `grep "except TypeError"` finds no fallback;
  - `grep -c "except Exception"` finds exactly 1 in `processing/pipeline.py`;
  - `grep "test-experiment\|bulk\|instrument_loader\|BatBase" cellpy_connectors/processing/` finds no endpoint or row field.
- The test `test_isolated_build_runs_in_child_process` (a real spawn) still passes, which checks that the backend stays picklable.

## Open questions

1. **Source protocol size (recommended: 3 methods).** The issue sketches `describe_test` + `post_readings(…, source=)`. I add `readings_payload`, because the payload format (`experiment`, `text`) is BatBase's, and a dry run needs it without posting. I move the post's `source` label into `BatBaseProcessingSource`, because the label is a field of BatBase's POST. Alternative: keep exactly the issue's two methods and put the payload format in `processing/` (BatBase's shape would then become everyone's).
2. **Python API (recommended: change it, no compatibility wrapper).** `process_test` gets the new signature everywhere, including the old `batbase_results.process_test` path. The only Python callers are the tests, the CLI, one toolbox script and the README; BatBase's worker uses the CLI. Alternative: keep a BatBase wrapper `process_test(client, test_id, **old)`. That would bring back the long parameter list this issue removes.
3. **Test adapter (recommended).** `tests/_process.py` keeps the old keyword style for the existing scenario tests, while the new `test_pipeline.py` uses the real API directly. Alternative: rewrite ~30 calls to build source / backend / settings inline. That's more noise in each test, and the tests would check nothing extra.
