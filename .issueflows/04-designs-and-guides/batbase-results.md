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
| Module | `cellpy_connectors/batbase_results.py`; CLI `cellpy connectors batbase process <ids>` |
| What to post | `cellpy.utils.readings.checkup_readings(c)` (in cellpy, explicit units). This package does not pick summary columns itself |
| Where files are | `api/test-experiment/<id>/` `files[]`: `kind=raw`, sorted by `order`, one shared `instrument_loader` (mixed loaders = error) |
| URI → path | `CELLPY_BATBASE_PATH_MAP` / `--path-map`: `prefix=/local;…`, longest prefix first; `file://` and plain paths work without a map; other schemes without a map = error that names the variable |
| Post | `POST api/test-observation/bulk/` with `source` (default `cellpy-checkup`); BatBase upserts on (test, name, source) |
| Errors | per test: reported in `ProcessResult.error`, the batch goes on, exit code 1 if any failed. `BatBaseAuthError` is raised (every test would fail) |
| Token | `CELLPY_BATBASE_TOKEN` / `access_token=`: a pre-issued bearer token, used as is, never refreshed. For BatBase's worker, which runs `process` as the requesting user |
| Not `SupportsMetadataPush` | `register(MetaRecord)` pushes a description; readings are measured values with their own endpoint |
| cellpy dependency | still lazy: imported only when a test is actually loaded |
| Cell-level create / append / rebuild (#20, #23) | `plan_ingest(manifest, current)` → `create` / `append` / `rebuild` / `skip`; `load_merged_cell` loads **one raw at a time** (or existing `.cellpy` + new raws) and campaign-`merge`s. Never `cellpy.get([all historical raws])` on the append path. BatBase stores the ingested stamp manifest (`ife-bat/batbase#1247`). `--cellpy-targets` may include ordered `manifest` (create/rebuild) and `delta` (append) URI lists that span sibling tests on the same cell; those URIs are resolved via `path_map`, not only the owner test's `files[]` (#23). Loader still comes from the owner test. Check-up readings are still posted under the owner `test_id` (multi-test attribution is a follow-up). Does not wait on jepegit/cellpy#1226 |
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
| Write | Same-folder `.<stem>.<pid>.partial.cellpy`, then `os.replace`. Failure deletes the partial, keeps the old file, and does not post readings. A failed post after a good replace leaves `cellpy.written` true |
| `raw_inputs` | `size` and UTC `mtime` of each raw file actually opened. Present with or without a target. `cellpy` is null when there is no target |
| `read` | `summary`, `steps`, or `meta` as one JSON object per line. `--file` does not call the API and prints column-oriented JSON. `TEST_IDS` uses the primary `kind=cellpy` file. `--files` is the BatBase worker contract (row-oriented JSON, no API, no path map); see below. Series names and units live in this package (`cellpy_units`, not hard-coded). `read` writes nothing |
| Partial load | Not available. cellpy v9 `load` always reads raw, steps, and summary (`selector` is ignored), so `read` loads the whole file |

## `read --files` for the BatBase worker (#18)

BatBase stage 6 writes `{test_id: local path}` and runs
`read --what … --files … [--columns …] [--cycles …] --json`. It parses every
stdout line that starts with `{`.

| Topic | Decision |
| --- | --- |
| Which shape | Row-oriented JSON only when `--files` is set. `--file` and test ids keep the #15 objects (`columns` as `{name, unit, source}`, `data` as a map, `rows` as a count) |
| `--columns` | Names in `SERIES_SOURCES` use that vocabulary (units from `cellpy_units`; `coulombic_efficiency` and `capacity_retention` are `%`). Any other name is a raw cellpy column. `--series` is rejected together with `--files` |
| `cycle` | Moved first when the name is in the selection |
| Defaults | No `--columns`: summary uses the five-name vocabulary; steps returns every step column, with `cycle` first if that column exists |
| Rows | List of lists. `NaN` and `inf` become null. No default row cap (`--max-rows` still caps when you pass it). `--file` / test ids still default to 10000 |
| Failures | One JSON line per key, including `ok: false`. Unreadable map, non-object, non-integer key, bad `--what` / `--cycles` / `--columns` exit 2 before any load |
| API | `--files` does not build a client, does not read the token, and does not apply the path map. Paths are local paths, not URIs |
| Partial load | Still out of scope. cellpy v9 reads the whole file |
