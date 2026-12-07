# Plan: #15 BatBase loader, `.cellpy` targets, and `read`

## Goal

Make `cellpy connectors batbase process` use BatBase's effective loader and write each `.cellpy` file to a path BatBase chooses, and add `cellpy connectors batbase read` so BatBase can print summary, steps, or metadata from those files. One PR, three parts in that order.

## Constraints

- cellpy stays a lazy import and is not a runtime dependency. Offline pytest never imports it. The one integration test skips when cellpy is missing.
- Existing `process` behaviour without `--cellpy-targets` stays: same exit codes (`0` / `1` / `2`), same per-test error handling, `BatBaseAuthError` still stops the batch. New JSON keys are additions (`raw_inputs`, `cellpy`).
- The CLI does not create or update `TestDataFile(kind=cellpy)`. BatBase's worker does that from the `cellpy` object in stdout. No new write scope.
- `effective_instrument_loader` is read-only. Never send it on PUT or PATCH.
- `read` never writes a file, never calls the API except `GET` in `TEST_IDS` mode, and never touches cellpy config.
- Live BatBase calls stay manual. Toolchain: `uv run pytest`.
- No version bump in this change. `0.2.0` is a close-time decision if the issue is labeled `publish`.
- One PR. Split and epic were offered at pick and declined.
- Partial `.cellpy` loads are not available: cellpy v9 `load` always reads raw, steps, and summary (`selector` is ignored). `read` uses a full load.

### Prior art

- `raw_files` / `process_test` / `ProcessResult.as_dict` in `cellpy_connectors/batbase_results.py` — extend. Keep `load` and `extract` injection; add a `save` injection the same way so write tests stay offline.
- `local_path` / `parse_path_map` — reuse for target URIs. Coexist; do not add a second mapper.
- `batbase_process` in `cellpy_connectors/cli.py` — add options here. New `read` command on the same `batbase_app`.
- `tests/test_batbase_results.py` — `FakeClient`, `CliRunner`, offline `load`/`extract`. Mirror that for writes and for `read`.
- Design note [batbase-results.md](../04-designs-and-guides/batbase-results.md) — extend. Do not add a second `batbase-read.md`.
- cellpy `CellpyCell.save` already defaults to v9 and is atomic inside cellpy. This CLI still writes `.<stem>.<pid>.partial.cellpy` in the target folder and `os.replace`s it, so a killed run leaves a predictable dotfile and the old target stays until replace.
- Toolbox (`.issueflows/00-tools/`): none. No `graphify-out/`.

## Approach

1. **Loader.** In `raw_files`, the loader string is `(effective_instrument_loader or instrument_loader or "").strip()`. Mixed non-empty loaders across raw files still raise `ProcessingError` naming both. Both empty still yields loader `None`, and `process_test` keeps today's "no instrument_loader" error. An absent `effective_instrument_loader` keeps today's behaviour.

2. **Targets.** A pure parser reads `--cellpy-targets` (file, or `-` for stdin) into `{test_id: uri}`. Usage errors (unreadable, not a JSON object, non-integer key, id not in `TEST_IDS`, path not ending in `.cellpy`, two ids sharing one target) raise before any `GET`, and the CLI exits 2. Optional `--cellpy-root`: after `local_path` and `Path.resolve()`, a target outside that directory is a per-test error, nothing written, exit 1.
   Per test, after a successful load and extract, when a target is set and this is not `--dry-run`: `mkdir(parents=True)`, `save` to the partial file, `os.replace` onto the target. On any exception, delete the partial and keep the old target. A failed write sets `error` and does **not** post readings. A failed post after a successful replace sets `error` but `cellpy.written` stays true.
   `raw_inputs` is `[{uri, size, mtime}]` from `stat()` when each raw file is opened (UTC, ISO 8601), with or without a target. `cellpy` is `null` when there is no target. With `--dry-run`, `written` is false and `size` / `mtime` are null. `producer` is `cellpy <version>; cellpy-connectors <version>` from `importlib.metadata` after a real save. `file_format` is `v9` because this command does not pass `cellpy_file_format`.

3. **`read`.** `cellpy connectors batbase read (--file PATH | TEST_IDS) --what summary|steps|meta`. `--file` does not touch the API. `TEST_IDS` uses the primary `files[]` item with `kind=cellpy` and `is_primary=true`; a test with none is `ok: false` on its own line. One JSON object per line. `NaN` and `inf` become `null`.
   - `summary`: columnar `data`. `--series` uses a small map in this module (default `cycle,discharge_capacity,charge_capacity,coulombic_efficiency,capacity_retention`). `cycle` is always included. Units come from `cell.cellpy_units`, not hard-coded strings. `capacity_retention` is `discharge_capacity / discharge_capacity[ref] * 100`. Default ref is the first cycle with `discharge_capacity > 0`; `--retention-ref` overrides it. A missing or zero ref yields nulls plus a warning.
   - `steps`: no `--series`. With no `--columns`, every step-table column. `--columns` passes cellpy names through; a missing name is a null column plus a warning.
   - `meta`: no `columns` / `data`. A fixed object (`cell_name`, mass, area, nominal capacity and their units, instrument, raw file names, cycle count, first and last test time, cellpy version, `file_format`). Missing values are `null`.
   - `--cycles` (`1-10,20,50-`, inclusive, 1-based) filters summary and steps. `--max-rows` defaults to 10000 and sets `truncated: true` when rows are dropped.
   - A missing specific series (no mass or area) is `ok: true`, a null column, and a warning. Usage errors (no input, both inputs, bad `--what` / `--cycles` / `--max-rows`, unknown series, `--series` with steps or meta) exit 2 before any load. Auth errors in `TEST_IDS` mode stop the run, exit 1.

4. **Docs.** README: `--cellpy-targets`, `--cellpy-root`, and `read`. Extend `batbase-results.md` with loader precedence, the atomic write, and the `read` contract. In `this-project.md`, replace the stale line that says nothing uses the write scope: `process` already posts observations, and this issue still does not write data-file rows.

## Files to touch

| Path | Change |
| --- | --- |
| `cellpy_connectors/batbase_results.py` | Loader precedence, target write, `raw_inputs` / `cellpy` on `ProcessResult`, `read` helpers and the series map. |
| `cellpy_connectors/cli.py` | `process` options `--cellpy-targets` and `--cellpy-root`. New `read` command. |
| `tests/test_batbase_results.py` | Loader and target-write cases, including the CLI exit codes. |
| `tests/test_batbase_read.py` | Offline `read` cases, plus one integration test skipped without cellpy. |
| `README.md` | CLI usage for targets and `read`. |
| `.issueflows/04-designs-and-guides/batbase-results.md` | Loader, write, and `read` contract. |
| `.issueflows/04-designs-and-guides/this-project.md` | Write-scope sentence matches `process`. |

## Test strategy

`uv run pytest`.

Offline, no cellpy import:

- Loader: effective only; fallback when the field is absent; both set and equal; mixed effective loaders; both empty; `process --json` reports `loader` from a fake client that sends only `effective_instrument_loader`.
- Write: file lands at the target and `size` / `mtime` match `stat()`; a failing `save` leaves the old bytes and no partial; success replaces and leaves no partial; missing parents are created; `--cellpy-root` refuses `..` and a symlink escape; `--dry-run` writes and posts nothing; a test without a target posts readings and `cellpy` is null; a URI target goes through `--path-map`; stdin `-`; usage errors exit 2 before any load; a failed write does not post; a failed post after a good write keeps `written: true`.
- `read`: default series and units from a stub, `cycle` first, `NaN` as null; retention math and the zero-ref warning; `--cycles` and `--max-rows`; a bad file fails its own line and the batch continues; usage errors exit 2; `meta` keys; `steps --columns`; `TEST_IDS` picks the primary cellpy file; no POST/PUT/PATCH and no new files.

Skipped without cellpy: process cellpy's `pec` example to a `.cellpy` file, then `read --what summary`, and compare `discharge_capacity` and `coulombic_efficiency` to the cell's summary within `1e-9`. Note wall time for 50 `read --file` calls in the PR body, not as a pytest assert.

## Open questions

- None. The issue's **Proposed** choices are the decisions above: JSON file for targets, optional `--cellpy-root`, `raw_inputs`, BatBase registers the cellpy row, series map lives in this package, columnar `data`, and a full cellpy load.
