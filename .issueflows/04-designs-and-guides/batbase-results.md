# BatBase results push: check-up readings (M3, results half)

Builds on [batbase-client.md](batbase-client.md) and
[batbase-metadata-source.md](batbase-metadata-source.md). Epic M stage M3 in
jepegit/cellpy#783. BatBase side: `ife-bat/batbase` `runs.readings`,
`runs.processing`, `docs/checkup_readings_api.md`.

## Context

BatBase stores one value per reading per test (`ExperimentObservation` with a
`source`) and plots them per cell. Someone has to load the raw files and post
those values. The metadata adapter already reads the file pointers
(`files[]`, #11).

## Decisions

| Topic | Decision |
| --- | --- |
| Module | `cellpy_connectors/batbase/processing.py` (`process_test`) on top of `cellpy_connectors/processing/` (paths, memory, ingest, SoC, readings, read); BatBase formats in `batbase/formats.py` (worker input `--cellpy-targets` / `--files` parsed in `batbase/worker_input.py`, #84), row → metadata in `batbase/metadata.py` (#45; old path `batbase_results` removed in 0.4.0, #75). CLI `cellpy connectors batbase process <ids>` |
| What to post | `cellpy.utils.readings.checkup_readings(c)` (in cellpy, explicit units). This package does not pick summary columns itself. Optional `--reading-names` / `reading_names=` pass BatBase rules or rated names into `rates=` / `cycle=` via `cellpy_connectors.batbase.reading_names` (format) and `cellpy_connectors.processing.readings` (extraction); token grammar is cellpy's `rate_token`, not a copy here |
| Reading knobs | `--cycle-policy` / `--rate-tolerance` / `--balance-tolerance` and env `CELLPY_CONNECTORS_CYCLE_POLICY` / `_RATE_TOLERANCE` / `_BALANCE_TOLERANCE`. Unset = cellpy defaults (backward compatible). Rated names need cellpy with #1249; clear `ReadingNamesError` / `ProcessingError` when missing |
| Read (#62) | `processing/read.py` `read_cellpy(item: ReadInput, request: ReadRequest, *, layout, load)`. `ReadRequest` holds one command's options, `ReadInput` one file (path, URI, test id, `raw_uris`). A `TableLayout` builds the table: `ColumnsLayout` (default, `read --file` / test ids) in `processing/`, `FilesRowsLayout` + `files_row_json` (BatBase's `--files` rows) in `batbase/formats.py`. `meta_json` lives in `processing/cellpy_meta.py`. `tests/test_read_contract.py` pins the JSON of both layouts |
| Pipeline (#44) | `processing/pipeline.py` `process_test(source, backend, test_id, …)`: describe → plan → in memory or streamed (stamp, SoC, owner + companion readings) → write → post. BatBase is `BatBaseProcessingSource` (GET `test-experiment`, row mapping, bulk POST, `source` label) plus `reading_extract` for `--reading-names`; the CLI builds the cellpy backend with `_backend()`. Error contract unchanged: auth errors raised; a failed write or move posts nothing (and drops companions); a failed owner post still posts companions; one `except Exception` |
| Result types (#43) | `ProcessResult.ingest` / `.cellpy` / `.soc` are `IngestInfo` (`processing/ingest.py`), `CellpyWriteInfo` (`processing/files.py`) and `SocReport` + `ReanchorNote` (`processing/soc.py`); re-anchor settings are `ReanchorSettings`. Each `as_dict()` owns its JSON: key order and keys that appear only sometimes (`reason`, `anchors`, `rpt`, `options`). `tests/test_json_contract.py` pins the exact text BatBase parses. `readings`, `answer`, `raw_inputs` stay dicts (API payloads passed through) |
| Extract without post | `--dry-run` on `process` (still GETs the experiment). `batbase extract --file …` opens one `.cellpy`/raw, returns readings JSON, posts nothing (explorer / tests) |
| Where files are | `api/test-experiment/<id>/` `files[]`: `kind=raw`, sorted by `order`, one shared `instrument_loader` (mixed loaders = error) |
| URI → path | `CELLPY_BATBASE_PATH_MAP` / `--path-map`: `prefix=/local;…`, longest prefix first; `file://` and plain paths work without a map; other schemes without a map = error that names the variable |
| Post | `POST api/test-observation/bulk/` with `source` (default `cellpy-checkup`); BatBase upserts on (test, name, source) |
| Errors | per test: reported in `ProcessResult.error`, the batch goes on, exit code 1 if any failed. `BatBaseAuthError` is raised (every test would fail) |
| Token | `CELLPY_BATBASE_TOKEN` / `access_token=`: a pre-issued bearer token, used as is, never refreshed. For BatBase's worker, which runs `process` as the requesting user |
| Not `SupportsMetadataPush` | `register(MetaRecord)` pushes a description; readings are measured values with their own endpoint |
| cellpy dependency | still lazy: imported only when a test is actually loaded. Multi-file and cell-level processing need `cellpy.readers.streaming` (#1234); the dev group pins cellpy to that merge commit |
| Several raw files, no ingest mode | One test resumed across files: `build_cellpy_file(mode="continuation")`. One raw file is still a plain in-memory `cellpy.get` + `save` |
| Readings from a streamed file | Reopened with `cellpy.get(path, load_raw=False)` plus only the last raw row (last parquet row group), because `checkup_readings` takes the OCV from that row |
| Cell-level create / append / rebuild (#20, #23) | `plan_ingest(manifest, current)` → `create` / `append` / `rebuild` / `skip`. `process_test` streams these with cellpy's bounded-memory API (jepegit/cellpy#1234): create / rebuild → `build_cellpy_file(manifest, mode="campaign")`; append → `append_to_cellpy_file(existing, delta, mode="campaign")` (cellpy skips delta files already recorded by name, size and mtime; if none are new, the existing file is copied through). The merged raw frame is never held in memory, so peak memory follows the largest single raw file, not the cell. `load_merged_cell` (in-memory `merge` fold) was removed. BatBase stores the ingested stamp manifest (`ife-bat/batbase#1247`). `--cellpy-targets` may include ordered `manifest` (create/rebuild) and `delta` (append) URI lists that span sibling tests on the same cell; those URIs are resolved via `path_map`, not only the owner test's `files[]` (#23). Loader still comes from the owner test. Check-up readings are still posted under the owner `test_id` (multi-test attribution is a follow-up) |
| Empty raw files (#108) | Before a streamed build or append of two or more raw files, each file of at most `EMPTY_PROBE_MAX_BYTES` (1 MiB, `processing/pipeline.py`) is probed with `backend.has_rows(path, loader)`. The default (`processing/files.py` `default_has_rows`) runs `cellpy.get` and returns False only for cellpy's no-data error (`is_no_data_error`: builtin `OSError` "Could not read any data from …" or "… Loader returned None …", cellpy 2.2). Such a file is left out of the build, listed in `ProcessResult.skipped_raw` (`[{"uri", "reason": "no data rows"}]`, always present, `[]` when none) and logged as a warning; it stays in `raw_inputs`. Any other probe error is left to the build, which reports it as before. All files empty → `ProcessingError("… no raw file has data rows: <names>")`. A single raw file and files over the limit are not probed (cellpy's error stands). Rejected: probing via `backend.load` (fakes fail on any in-memory load), catching the build error and retrying without the file (cellpy names the file only in the message). Follow-up: a typed exception / `skip_empty` option in cellpy |
| Summary cycle column (#22) | `read` looks up `cycle_num`, then `cycle_index`, then `cycle` before the DataFrame index, so cellpy v9 0-based indexes do not leak as cycle numbers |

## Alternatives rejected

- Pick capacity columns here: the base summary column is in the tester's unit
  and `_absolute` in cellpy units; that knowledge belongs in cellpy.
- Use the cellpy journal endpoint: it lists tagged tests only; processing works
  on any test with raw files.
- Retry POST: the bulk endpoint is an upsert, but generic POST retries are off
  in `ApiClientBase` and stay off.

## Loader, `.cellpy` targets, and `read` (#15)

| Topic | Decision |
| --- | --- |
| Loader | `effective_instrument_loader`, else `instrument_loader`. Never sent back on PUT/PATCH. Mixed non-empty loaders are still an error |
| Who stores the `.cellpy` row | BatBase's worker, from the `cellpy` object in stdout. This CLI does not POST `TestDataFile` |
| `--cellpy-targets` | JSON object, test id → path, or `-` for stdin. Usage errors exit 2 before any load. Optional `--cellpy-root` refuses a resolved path outside that directory |
| `--counter-resets` | JSON object, raw file URI → rules `{step, visit, columns}` (or a file). Restarts the capacity counter at those steps (#127, `processing/counter_resets.py`). A cell-level build then makes one `.cellpy` per raw file, corrects the named ones and merges: cellpy's `reset_counters_at` on the merged file would run equivalent full cycles on across tests. A corrected file is loaded whole, in a child process when the ingest is chunked or isolated. Refused for `append`. Needs cellpy ≥ 2.3.0 |
| Write | In-memory: same-folder `.<stem>.<pid>.partial.cellpy`, then `os.replace`. Streamed: built in a same-folder `.<stem>.partial-*` temp directory (cellpy spools raw parquet parts there too), readings extracted, then `os.replace`; a dry run builds in the system temp folder and discards it. Failure removes the partial, keeps the old file, and does not post readings. A failed post after a good replace leaves `cellpy.written` true |
| `raw_inputs` | `size` and UTC `mtime` of each raw file actually opened. Present with or without a target. `cellpy` is null when there is no target. A raw file skipped for having no data rows (#108) is still listed here and also in `skipped_raw` |
| `read` | `summary`, `steps`, or `meta` as one JSON object per line. `--file` does not call the API and prints column-oriented JSON. `TEST_IDS` uses the primary `kind=cellpy` file. `--files` is the BatBase worker contract (row-oriented JSON, no API, no path map); see below. Series names and units live in this package (`cellpy_units`, not hard-coded). `read` writes nothing |
| Partial load | `read` uses `processing.read.load_for_read`: when `cellpy.read_frames` exists (jepegit/cellpy#1294), a v9 ``summary`` / ``steps`` request loads only that frame (plus `fid` when `raw_uris` slice a cell-level file), with optional column / finite-cycle pushdown. Feature-detect only — no unreleased cellpy pin. Otherwise `get(..., load_raw=False)` as before (#1234). HDF5 files are still loaded whole. `batbase peek` exposes `cellpy.peek` when present |

## Cell metadata into `cellpy.get` (#25)

Without metadata cellpy loads every cell as `cycle_mode="anode"` with mass
1.0 and a default gravimetric nominal capacity: commercial full cells got
inverted CE (100.25 % instead of 99.75 %) and C-rates around 1e7.

| Topic | Decision |
| --- | --- |
| Source | The `api/test-experiment/<id>/` row `process_test` already reads; no extra request. `cell_metadata(row)` → `CellMetadata(get_kwargs, meta)`, cellpy-free |
| Commercial / partner | `specific_basis: null` with a `device`: `cycle_mode="full_cell"`; `nominal_capacity="<v> Ah"` (or mAh) + `nom_cap_specifics="absolute"` only when the test's `nominal_capacity_unit` is absolute. No mass is passed (cellpy's own default stays in `meta_common.mass`) |
| In-house | `specific_basis` object: `mass` / `area` as unit strings (`"1.2 mg"`, `"1.54 cm**2"`); `cycle_mode` from `test_mode` (`i` → anode, `n` or blank → cathode, or full_cell when the row has `cell_type="fc"`); nominal capacity from the test (mAh/g, Ah/g, mAh/mg → gravimetric, mAh/cm2 → areal, Ah/mAh → absolute), else `specific_basis.nominal_gravimetric` / `nominal_areal`. Gravimetric needs a mass and areal an area, else it is dropped. Energy units are dropped |
| Unknown | No `specific_basis` key (older BatBase) or no `device`: nothing is passed; cellpy keeps its defaults |
| `cellpy_meta` | Optional object on the row. Keys in `GET_META_KEYS` override the `cellpy.get` keywords; other keys are set on `meta_common` / `meta_test_dependent` when the attribute exists. Lets BatBase send Ah capacity, cell name, type, chemistry, lot without a device endpoint |
| `data_id` / external ids | `cellpy_meta.data_id` → `TestMeta.uuid`; `external_test_id` → `source_uuid`; `id` (or the experiment row `id`) → `external_links["batbase"].external_id`. In-memory: uuid/source_uuid go to `data._provenance`. Streamed: stamped into `meta.json` |
| `cell_name` | The test's `label` (as in `batbase.source`), unless `cellpy_meta` says otherwise |
| Where | In-memory: `load(paths, loader, **get_kwargs)`, then `apply_cell_meta`. Streamed: `build` / `append` forward the keywords to each `cellpy.get`; `meta` is stamped on the built file by rewriting only its `meta.json` (`stamp_meta_document`: keys the document already has, in `cell`, each test's `cell`, and each test record); the parquet members are copied byte for byte. Identity keys (`uuid`, `source_uuid`, `cell_name`, `channel`, `tester_id`) are limited to the owner's compact `test_id`s when `readings_tests` is present, so siblings keep distinct identities. Shared keys (`cell_type`, …) still land on every test. `cellpy.get` has no `cell_name` keyword, so it cannot go through the build. Not reopen-and-save: a v9 load does not restore `cellpy_units`, so saving the reopened cell wrote the configured defaults (e.g. `nominal_capacity` `mAh/g` over `Ah`) and the scratch path as `loaded_from` |
| Append to an old file | Campaign merge keeps the existing file's steps and summary; a file built before #25 keeps its wrong CE until it is rebuilt |

## Big raw files: stream, isolate, estimate

Peak RSS of one whole-file `cellpy.get` is ~7.5× the raw file since jepegit/cellpy#1238 (~11–12× before; `pec_csv`, 362 MiB → ~2.7 GiB). Streaming already bounds a cell to its largest file; chunked ingest (jepegit/cellpy#1240) bounds a `pec_csv` file by `chunk_rows`. Lowering the peak is cellpy's job; connectors only route, pass the knobs and report.

| Topic | Decision |
| --- | --- |
| Knobs | `MemoryPolicy`, from env in the CLI (bad value → exit 2 before any load): `CELLPY_CONNECTORS_STREAM_MIN_MIB` (default 256), `CELLPY_CONNECTORS_ISOLATE_MIN_MIB` (default off), `CELLPY_CONNECTORS_RSS_FACTOR` (default 12). `off` disables a threshold. All keyed on the largest file in `raw_inputs` |
| Force stream | A single raw file at or above the stream threshold goes through `build_cellpy_file(mode="continuation")` (one file = same frames as `get`) and is reopened with `load_raw=False` + last raw row for readings. Same peak today; it is the path cellpy's chunked single-file ingest will plug into |
| Isolate | At or above the isolate threshold the streamed `build` / `append` runs in one spawned child process (`_run_in_child`, `ProcessPoolExecutor`). An OOM-killed child fails that test only (`BrokenProcessPool` → `ProcessingError`) and the batch goes on; the parent stays small across tests. Not per file: cellpy has no per-file load hook, and chaining `append` per file recopies the stored raw. Isolation implies streaming |
| Chunk (`pec_csv`) | `CELLPY_CONNECTORS_CHUNK_ROWS` (default 200 000) and `CELLPY_CONNECTORS_CHUNK_MIN_MIB` (default 256; `off` on either = never). When the owner's loader is `pec_csv` and the largest raw is at or above the threshold, `build` / `append` get `chunk_rows` (jepegit/cellpy#1240): cellpy reads each raw file that many rows at a time, cut at cycle ends, with the same frames as a whole-file read. Peak follows `chunk_rows` plus the longest cycle, not the file: a 1.4 GiB export peaks at ~1.3 GiB (all columns) / ~0.7 GiB (core-only). Chunking implies streaming, so a single file is built with `build_cellpy_file(mode="continuation")`. Other loaders never get it (cellpy raises). Below the threshold files are read whole, which is faster (chunked builds take ~1.4–2× as long) |
| Passthrough (`pec_csv`) | `CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS`: unset / `all` (default) keeps every export column in the raw frame; `none` keeps only cellpy's core columns (`passthrough_columns=[]`); a comma list keeps core plus those. Goes to `get`, `build` and `append`. Steps, summary and `checkup_readings` (core `potential` / `current`) do not change, and BatBase reads only summary, steps and meta, so `none` is safe for BatBase. It does drop vendor extras such as `temp_degc` from the stored `.cellpy` raw, so it stays opt-in. Change it together with a Re-process: an append with a different setting fills the missing columns of the new rows with nulls |
| JSON | `largest_raw_mib`, `total_raw_mib`, `estimated_peak_rss_mib` (factor × largest; when chunked, the smaller of that and `500 + 4 × chunk_rows/1000 + 0.12 × largest` MiB, `1 ×` per 1000 rows core-only, fitted a little high to jepegit/cellpy#1240), `ingest` `{path: get|stream, mode, forced_stream, isolated, chunk_rows, passthrough_columns}`. Set once raw stamps are known, also on failures after that. BatBase's own MiB preflight stays the gate |

## State of charge on process

BatBase plots SoC per cycle by default (the "Discharge capacity" chart on the
cell history page counts every Ah discharged in a cycle, so check-up cycles
with extra charges look like more than the nominal capacity). SoC is computed
once, when the file is written, so every reader of the `.cellpy` sees it.

| Topic | Decision |
| --- | --- |
| What | cellpy `add_soc` (jepegit/cellpy#1246): `soc_start`, `soc_end` (%, unclamped), `ah_balance_start` / `_end` / `_max` / `_min` (Ah). Default anchor `first_full_state` |
| Across tests | A cell-level (`campaign`) build passes `carry_across_tests=True` (cellpy 2.2.0, jepegit/cellpy#1269): one Ah balance over all the file's tests in summary row order, anchored once. Without it the balance reset at each `test_id`, so SoC fell to 0 % at every test start and tests without a deep discharge sat at about 40 %. On SK05A30027 (90 tests, 3,900 cycles) the range went from −41..116 % to −4..111 %; the slow rise left (full charge ~98 % → ~110 %) is coulomb-counting drift from one anchor. Single-test files (in-memory, `continuation`) are one `test_id` and keep the default. Re-anchoring (next row) removes that drift |
| Nominal | `soc_nominal(get_kwargs)`: the test's `nominal_capacity` with its unit (`"64.0 Ah"`) and `nom_cap_specifics`. Always passed explicitly: a stored file holds the bare number, and a reopened cell reads it as `mAh/g` |
| Where | In-memory: `add_soc_cell(cell, nominal)` before the save. Streamed: `add_soc_file(path, nominal)` on the built file after the meta stamp: reopened with `load_raw=False`, and only `summary.parquet` is rewritten (zstd 3, as cellpy writes it); the other members are copied byte for byte. Not reopen-and-save, for the `cellpy_units` reason above |
| Re-anchor | `add_soc(reanchor=...)` (cellpy 2.2.1, jepegit/cellpy#1276 / #1279) resets the count at chosen points. `CELLPY_CONNECTORS_SOC_REANCHOR`: `rpt` (default), `deep_discharge`, `full_charge`, `off`. `rpt` takes `CELLPY_CONNECTORS_SOC_RPT`: a cellpy recipe name or a JSON recipe; unset is `DEFAULT_SOC_RPT` = C/20 charge and discharge at any temperature (`c20_any_temp`). Not cellpy's builtin `c20_25c`: it filters on `temperature_mean`, PEC campaign summaries have none, and a missing predicate column is a `KeyError`. `CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS` passes cellpy's `reanchor_*` knobs as JSON (`reanchor_fraction`, `reanchor_reference`, `reanchor_window`, `reanchor_min_gap`, `reanchor_state`, `reanchor_rpt_role`); other keys are refused. Applied to every file, not only campaigns: a file without C/20 cycles gets no anchors and the same values |
| Re-anchor on SK05A30027 | 2026-12-06, cellpy master: `c20_any_temp` finds 26 checkups (one per checkup test); the empty level stays at ~4.5 % instead of 6 % → 31 %; each anchor corrects +0.8–1.1 Ah (~4 mAh/cycle). A full charge late in life reads ~82 %: SoC is % of nominal, so fade shows. `deep_discharge` does not fit this cell: its ageing cycles are deep (`nominal` / `rolling` anchor nearly every cycle) and one 85 Ah outlier discharge throws `previous` off |
| Failure | Never fails the test. `soc` in the per-test JSON: `{added: true, nominal, carry_across_tests, reanchor}` or `{added: false, reason}` (no nominal capacity, `CELLPY_CONNECTORS_SOC=off`, or cellpy's error). `reanchor` is `{mode, rpt?, options?, used, anchors?, reason?}`. A cellpy without `add_soc(reanchor=)`, unreadable settings, or a cellpy error with them falls back to plain SoC (`used: false`, `reason`). Without re-anchoring the writers drop a stale `ah_balance_reanchor_offset` column, which cellpy 2.2.0 would keep |
| Off switch | `CELLPY_CONNECTORS_SOC=off` (`0` / `false` / `no` too). Default on |
| Old files | Files written before this have no SoC columns; `read` answers them as null with a "missing" warning. A Re-process adds them |

## `read --files` for the BatBase worker (#18)

BatBase stage 6 writes `{test_id: local path}` (or an object with `path` +
`raw_uris`) and runs `read --what … --files … [--columns …] [--cycles …]
--json`. It parses every stdout line that starts with `{`.

| Topic | Decision |
| --- | --- |
| Which shape | Row-oriented JSON only when `--files` is set. `--file` and test ids keep the #15 objects (`columns` as `{name, unit, source}`, `data` as a map, `rows` as a count) |
| Value shape | Legacy: path string. Cell-level graphs: `{"path": "…", "raw_uris": ["uri", …]}` — same URI→compact-id match as checkup `readings_tests`, so summary/steps rows are only that experiment's cycles |
| `--columns` | Names in `SERIES_SOURCES` use that vocabulary (units from `cellpy_units`; `coulombic_efficiency` and `capacity_retention` are `%`). Any other name is a raw cellpy column. `--series` is rejected together with `--files` |
| `cycle` | Moved first when the name is in the selection |
| Defaults | No `--columns`: summary uses the five-name vocabulary; steps returns every step column, with `cycle` first if that column exists |
| Rows | List of lists. `NaN` and `inf` become null. No default row cap (`--max-rows` still caps when you pass it). `--file` / test ids still default to 10000 |
| Failures | One JSON line per key, including `ok: false`. Unreadable map, non-object, non-integer key, bad `--what` / `--cycles` / `--columns` exit 2 before any load |
| API | `--files` does not build a client and does not read the token. Paths are local paths, not URIs. Path map is ignored for legacy path-only maps; when any entry has `raw_uris`, optional `CELLPY_BATBASE_PATH_MAP` / `--path-map` improves matching (basename matching works without it) |
| Partial load | v9 files open without raw rows (see #15 table); no cycle-range selection |
