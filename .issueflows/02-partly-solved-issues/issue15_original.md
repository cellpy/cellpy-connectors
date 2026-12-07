# Issue #15: BatBase: read effective_instrument_loader, write .cellpy files to chosen paths (--cellpy-targets), add a `read` command

Source: https://github.com/cellpy/cellpy-connectors/issues/15

## Original issue text

### Summary

BatBase is moving cellpy processing into production. BatBase's worker runs `cellpy connectors batbase process` in cellpy's own venv. BatBase never imports cellpy, and the `.cellpy` file is the only store of processed data: BatBase keeps no copy of summaries or steps. That needs three changes here:

1. `raw_files()` reads `effective_instrument_loader`, falling back to `instrument_loader`.
2. `process --cellpy-targets` writes each test's `.cellpy` file to a path BatBase picks, with an atomic overwrite.
3. A new `read` command prints summary, step or metadata JSON from `.cellpy` files, for BatBase's experiment page and its cellpy dashboard.

Each part can land as its own PR, in this order. Items marked **Proposed** are choices the BatBase plan leaves open; comment if you would pick differently.

Shared conventions (unchanged from today):

- `--json` prints **one JSON object per line**, one line per test or file. BatBase's worker parses every stdout line that starts with `{` and ignores the rest.
- Per-item problems go into that item's `error` and the batch goes on. `BatBaseAuthError` and other `ConnectorError`s that would fail every item still stop the run.
- Exit codes: `0` = every item ok; `1` = at least one item failed, or a run-level `ConnectorError`; `2` = usage error (Typer's `BadParameter`, before anything is loaded or written).
- URIs map to local paths with `parse_path_map` / `local_path` (`--path-map` / `CELLPY_BATBASE_PATH_MAP`).
- cellpy stays a lazy import.

---

### 1. `raw_files` reads `effective_instrument_loader`

**Motivation.** BatBase stores a loader on the tester, as the default, and optionally on each `TestDataFile`, as an override. Since ife-bat/batbase#1206, `GET /api/test-experiment/<id>/` returns both of these for every `files[]` item:

| Field | Meaning |
|---|---|
| `instrument_loader` | The file's own override. Often `""`. Writable. |
| `effective_instrument_loader` | Read-only. The override if set, otherwise the tester's loader. This is what cellpy should use. |

Today `raw_files()` reads only `instrument_loader`. A file that relies on its tester's loader therefore fails with "its raw files have no instrument_loader", even though BatBase knows the loader.

**Change.** In `cellpy_connectors/batbase_results.py::raw_files`, a file's loader is:

```python
(f.get("effective_instrument_loader") or f.get("instrument_loader") or "").strip()
```

Everything else stays the same: the raw-file filter, sorting by `order`, "mixed loaders = `ProcessingError`", and the error text for "no loader".

**Backward compatibility.** An older BatBase sends no `effective_instrument_loader`, and the fallback keeps today's behaviour. Nothing writes the field back: `effective_instrument_loader` must never be sent in a PUT or PATCH.

**Acceptance tests** (`tests/test_batbase_results.py`, offline):

- [ ] `instrument_loader=""` and `effective_instrument_loader="pec_csv"` gives loader `pec_csv`.
- [ ] The field is absent and `instrument_loader="arbin_res"` gives `arbin_res`.
- [ ] Both are set, to `neware_nda` and `neware_nda`, and give `neware_nda`.
- [ ] Two raw files whose effective loaders differ raise `ProcessingError` naming both.
- [ ] Both are empty or missing: `process_test` reports the existing "no instrument_loader" error.
- [ ] `process --json` with a fake client whose files carry only `effective_instrument_loader` reports `"loader": "<value>"`, `ok: true`.

---

### 2. `process --cellpy-targets`: write each `.cellpy` file to a path BatBase chooses

**Motivation.** BatBase decides where processed files live: `<processed root>/<project code or _unassigned>/<test start year>/<experiment>.cellpy`, flat, with no sidecars. The path is fixed when the file is first written and kept afterwards. When a cell moves to another project, its next write goes to the stored path, so the CLI must not compute paths itself. A re-process overwrites the file, and a failed run must leave the old file intact.

**CLI.**

```
cellpy connectors batbase process <TEST_IDS>... \
    [--cellpy-targets FILE|-] [--cellpy-root PATH] \
    [--source …] [--path-map …] [--dry-run] [--json] [--url …] [--anonymous]
```

- `--cellpy-targets FILE`. A JSON object that maps a test id, as a string, to a target. `-` reads it from stdin. **Proposed:** a file rather than repeated `ID=PATH` options, because paths can contain `=` and `;`, and 50 tests make a long argv.
  ```json
  {"25195": "smb://fileserver/processed/ACT/2026/LG839-ACT4-14-1.cellpy",
   "25205": "/srv/processed/_unassigned/2026/coin-0042.cellpy"}
  ```
  Each target goes through `local_path(target, path_map)`, like raw URIs, so BatBase can pass the URI it will store on `TestDataFile(kind=cellpy)`. The local path must end in `.cellpy`.
- `--cellpy-root PATH`. **Proposed**, optional guard. When given, every resolved target must be inside `PATH` after `Path.resolve()`, so `..` and symlinks cannot escape. BatBase always passes its processed root, so no file can appear outside it.
- Tests in `TEST_IDS` without a target are processed as today (readings only). Targets for ids that are not in `TEST_IDS` are a usage error.
- Without `--cellpy-targets`, behaviour and output are exactly as today, apart from the new `cellpy: null` and `raw_inputs` keys.

**Per test, in this order:**

1. Load the raw files (unchanged).
2. Extract the readings (unchanged).
3. If there is a target and the run is not `--dry-run`, write the file:
   - Create missing parent folders (`mkdir(parents=True, exist_ok=True)`). BatBase's year folders appear on demand.
   - Save to a temporary file in the **same folder**, `.<stem>.<pid>.partial.cellpy`, with `cell.save(tmp, overwrite=True)`.
   - `os.replace(tmp, target)`. This is atomic on one filesystem, and the old file stays until the replace.
   - On any exception, delete the temporary file and keep the old target.
   - cellpy's own `save()` is already atomic since cellpy #845. The CLI still does its own temp + rename, so the guarantee does not depend on the cellpy version and the temporary name is predictable. A run killed by BatBase's timeout can leave a `.…partial.cellpy` dotfile behind. It is harmless, and BatBase's storage check can list it.
4. Post the readings (unchanged).

A failed write sets `error`, and the readings are **not** posted. That way BatBase never shows readings from a run whose file is missing. If the post fails after a successful write, `error` is set but `cellpy.written` stays `true`, so BatBase can still register the new file.

**JSON output.** The existing keys are unchanged. Two keys are new:

```json
{
  "test_id": 25195, "ok": true,
  "files": ["smb://fileserver/raw/PEC/25195.csv"], "loader": "pec_csv",
  "readings": [ … ], "answer": { … }, "error": null,
  "raw_inputs": [
    {"uri": "smb://fileserver/raw/PEC/25195.csv", "size": 1834221, "mtime": "2026-11-20T14:02:11Z"}
  ],
  "cellpy": {
    "target": "smb://fileserver/processed/ACT/2026/LG839-ACT4-14-1.cellpy",
    "path": "/srv/processed/ACT/2026/LG839-ACT4-14-1.cellpy",
    "written": true,
    "size": 412993,
    "mtime": "2026-11-28T18:03:40Z",
    "producer": "cellpy 1.x.y; cellpy-connectors 0.2.0",
    "file_format": "v9"
  }
}
```

- `raw_inputs` (**Proposed**) holds the `size` and `mtime` (UTC, ISO 8601) the CLI saw when it opened each raw file. BatBase builds its stale-detection fingerprint (sorted `uri:size:mtime`, hashed) from what was actually read, not from what its database thinks. It is reported whether or not there is a target.
- `cellpy` is `null` when the test has no target. With `--dry-run`, `written` is `false` and `size`/`mtime` are `null`.
- **Proposed:** BatBase's worker, not the CLI, creates or updates the `TestDataFile(kind=cellpy)` row from this output. BatBase owns the new fields (`source_fingerprint`, `producer`), and the CLI's token then needs no write access to data-file rows. See the open questions.

**Error cases:**

| Case | Result |
|---|---|
| `--cellpy-targets` is unreadable, not a JSON object, or has a non-integer key | exit 2, nothing loaded |
| A target id is not in `TEST_IDS` | exit 2 |
| A target does not end in `.cellpy` | exit 2 |
| A target has no path-map prefix (for example `smb://` without a map) | that test: `ProcessingError` naming `CELLPY_BATBASE_PATH_MAP`, exit 1 |
| A target is outside `--cellpy-root` | that test: `error` "target … is outside …", nothing written, exit 1 |
| The folder cannot be created, the disk is full, or permission is denied | that test: `error`, old file kept, no temporary file left, readings not posted, exit 1 |
| Two test ids share one target | exit 2 ("duplicate target") |

**Backward compatibility.** Every new option is optional. Without it, the command and its exit codes behave as in 0.1.0. The new JSON keys are additions, so current BatBase parsing ignores them.

**Acceptance tests** (offline; fake `load` returning a stub whose `save()` writes bytes, or raises):

- [ ] With a target, a file appears at the target path, `cellpy.written` is true, and `size` and `mtime` match `stat()`.
- [ ] An existing target plus a failing `save()` leaves the old file byte-identical, no `*.partial.cellpy` in the folder, `ok: false`, readings not posted, exit 1.
- [ ] An existing target plus a successful save replaces the content, and no partial file remains.
- [ ] Missing parent folders are created.
- [ ] With `--cellpy-root`, a target that escapes through `..` or a symlink is refused and nothing is written.
- [ ] `--dry-run` with targets writes and posts nothing, and reports `written: false`.
- [ ] A test without a target in a mixed batch posts readings only, with `cellpy: null`.
- [ ] A URI target goes through `--path-map`.
- [ ] `--cellpy-targets -` reads from stdin.
- [ ] Each usage error in the table exits 2 before any load.
- [ ] `raw_inputs` matches the raw files' `stat()`.
- [ ] Without `--cellpy-targets`, the output equals 0.1.0's plus `cellpy: null` and `raw_inputs`.
- [ ] Optional integration test, skipped without cellpy: process cellpy's `testdata/data/pec_multiple_tests` to a temporary target, then `cellpy.get(target)` loads with the same number of cycles.

---

### 3. New `read` command: summary, steps and metadata from `.cellpy` files as JSON

**Motivation.** BatBase shows per-cycle plots on the experiment page, in its cell explorer and on a cellpy dashboard, where it compares up to about 50 tests per chart. The first charts are discharge capacity against cycle, coulombic efficiency against cycle, and capacity retention (% of the first cycle or a chosen cycle). BatBase has no cellpy installed outside the worker and stores no summaries, so it asks this command every time and caches the result briefly, keyed by `(uri, mtime, what, columns)`. The command must also hide cellpy's unit trap: bare `discharge_capacity` is in the tester's units, `_absolute` is in cellpy's units.

**CLI.**

```
cellpy connectors batbase read [<TEST_IDS>...] [--file URI_OR_PATH]... \
    --what summary|steps|meta \
    [--series NAME[,NAME…]] [--columns NAME[,NAME…]] \
    [--cycles SPEC] [--retention-ref CYCLE] [--max-rows N] \
    [--path-map …] [--json] [--url …] [--anonymous]
```

- Inputs: give either `--file` (repeatable) or `TEST_IDS`, not both.
  - `--file` takes a URI or path, mapped with the path map. **Proposed** as BatBase's mode: BatBase already has the URI, so no API call and no token are needed.
  - `TEST_IDS` gets `api/test-experiment/<id>/` and uses its `files[]` item with `kind=cellpy`, `is_primary=true`. This is handy from a laptop and matches the epic's sketch.
- `--what`, required:
  - `summary`: one row per cycle.
  - `steps`: cellpy's step table.
  - `meta`: a fixed object, no rows.
- `--series` (summary only, **Proposed**) uses a small stable vocabulary owned by this package. BatBase never needs cellpy column names or unit logic:

  | Series | From cellpy | Unit |
  |---|---|---|
  | `cycle` | the cycle index | — |
  | `discharge_capacity`, `charge_capacity` | `*_capacity_absolute` | `c.cellpy_units.charge`, e.g. `mAh` |
  | `discharge_capacity_gravimetric`, `charge_capacity_gravimetric` | `*_gravimetric` | e.g. `mAh/g` |
  | `discharge_capacity_areal`, `charge_capacity_areal` | `*_areal` | e.g. `mAh/cm**2` |
  | `coulombic_efficiency` | `coulombic_efficiency` | `%` |
  | `capacity_retention` | derived: `discharge_capacity / discharge_capacity[ref] * 100` | `%` |

  The default is `cycle,discharge_capacity,charge_capacity,coulombic_efficiency,capacity_retention`. `cycle` is always included. Units are read from the loaded cell (`cellpy_units`), never hard-coded.
- `--columns` passes cellpy column names through as-is, for summary or steps, for users who know cellpy. Units are given where cellpy knows them, otherwise `null`. For `steps` with no `--columns`, all step-table columns are returned.
- `--retention-ref CYCLE` (**Proposed**): the default is the first cycle with `discharge_capacity > 0`. The chosen cycle is echoed as `retention_ref_cycle`.
- `--cycles SPEC` (**Proposed**): `1-10,20,50-`, inclusive and 1-based, as in cellpy. Applies to summary and steps.
- `--max-rows N` (**Proposed**, default 10000): rows beyond this are dropped and the output sets `truncated: true`.
- `read` never writes anything: not the `.cellpy` file, not the API, not the cellpy config.

**JSON output.** One line per input. **Proposed:** columnar `data`, which plots directly and is smaller than a list of rows. `NaN` and `inf` become `null`.

```json
{
  "ok": true, "error": null, "warnings": [],
  "test_id": 25195,
  "uri": "smb://fileserver/processed/ACT/2026/LG839-ACT4-14-1.cellpy",
  "path": "/srv/processed/ACT/2026/LG839-ACT4-14-1.cellpy",
  "size": 412993, "mtime": "2026-11-28T18:03:40Z",
  "what": "summary",
  "columns": [
    {"name": "cycle", "unit": null, "source": "cycle_index"},
    {"name": "discharge_capacity", "unit": "mAh", "source": "discharge_capacity_absolute"},
    {"name": "coulombic_efficiency", "unit": "%", "source": "coulombic_efficiency"},
    {"name": "capacity_retention", "unit": "%", "source": "derived"}
  ],
  "data": {
    "cycle": [1, 2, 3],
    "discharge_capacity": [3012.4, 3001.9, 2998.0],
    "coulombic_efficiency": [97.1, 99.6, 99.8],
    "capacity_retention": [100.0, 99.65, 99.52]
  },
  "retention_ref_cycle": 1,
  "rows": 3, "truncated": false
}
```

- `test_id` is `null` in `--file` mode.
- `mtime` and `size` are taken with `stat()` **before** the load, so BatBase can key its cache on them.
- With `--what meta`, `columns` and `data` are absent and a `meta` object takes their place (**Proposed** fields; missing values are `null`):

```json
"meta": {
  "cell_name": "…", "mass": 0.0123, "mass_unit": "mg", "area": 1.54, "area_unit": "cm**2",
  "nominal_capacity": 3000.0, "nominal_capacity_unit": "mAh",
  "instrument": "pec_csv", "raw_file_names": ["…"],
  "cycles": 412, "first_test_time": "…", "last_test_time": "…",
  "cellpy_version": "1.x.y", "file_format": "v9"
}
```

**Error cases:**

| Case | Result |
|---|---|
| No input; both `--file` and `TEST_IDS`; bad `--what`, `--cycles` or `--max-rows` | exit 2 |
| An unknown `--series` name | exit 2, listing the known names |
| `--series` with `--what steps` or `meta` | exit 2 |
| The file is not found, or the path has no map prefix | that line: `ok: false`, `error`; exit 1 |
| The file is not a readable `.cellpy` file | that line: `ok: false`, `error` with the exception type and message; exit 1 |
| `TEST_IDS` mode, and the test has no primary `kind=cellpy` file | that line: `ok: false`, "test N has no cellpy file in BatBase"; exit 1 |
| A requested specific series cannot be computed (no mass or area) | `ok: true`, column of `null`s, `warnings: ["no active mass: *_gravimetric is null"]` |
| A `--columns` name is missing in this file | `ok: true`, column of `null`s, a warning naming it |
| The `--retention-ref` cycle is missing, or its capacity is 0 | `ok: true`, `capacity_retention` all `null`, a warning |
| Auth error in `TEST_IDS` mode | run stops, message on stderr, exit 1 (as `process`) |

**Backward compatibility.** This is a new command, and nothing existing changes. BatBase will pin the cellpy-connectors version that ships it.

**Acceptance tests:**

- [ ] Offline, with a fake `load` returning a stub with a summary DataFrame and `cellpy_units`: the default series, units from the stub, `cycle` always first, and `NaN` as `null`.
- [ ] `capacity_retention` equals `discharge_capacity / discharge_capacity[ref] * 100`, for the default reference and for `--retention-ref 5`. A zero or missing reference gives `null`s plus a warning.
- [ ] `--cycles 2-3,5` returns exactly those cycles. `--max-rows 2` sets `truncated: true`.
- [ ] A missing file and an unreadable file each give `ok: false` on their own line, the other inputs still print, and the exit code is 1.
- [ ] Each usage error exits 2 before any load.
- [ ] `--what meta` returns the documented keys.
- [ ] `--what steps --columns …` passes the columns through.
- [ ] `TEST_IDS` mode with a fake client picks the primary `kind=cellpy` file, and reports a test without one as an error.
- [ ] `read` makes no POST, PUT or PATCH and creates no files: assert on the fake client and on the folder listing.
- [ ] Integration test, skipped without cellpy: process cellpy's `pec_multiple_tests` to `.cellpy` with part 2, then `read --what summary`. `discharge_capacity` equals `c.data.summary["discharge_capacity_absolute"]`, and `coulombic_efficiency` equals cellpy's column, both within 1e-9.
- [ ] Timing note in the PR: wall time for `read --file` × 50 files on the test data. BatBase uses it to size the dashboard's "Compare cycling" view.

---

### Docs

- Update `README.md` with the CLI usage for `--cellpy-targets` and `read`.
- Update `.issueflows/04-designs-and-guides/batbase-results.md` (loader precedence, target write semantics, `read` contract). A short `batbase-read.md` would also do.
- Bump the version: **Proposed** 0.2.0, since this adds a new command and new options.

### Open questions

1. Who registers `TestDataFile(kind=cellpy)`? Proposed above: BatBase's worker, from the `cellpy` object in the output. The alternative is the CLI posting to `api/test-data-file/`, which needs write scope on data files and the new BatBase fields first.
2. Is the stable `--series` vocabulary the right place for "which column is in which unit"? `checkup_readings` puts the same kind of knowledge in cellpy, so the series map could move to `cellpy.utils` later, with `read` as a thin wrapper.
3. Can cellpy load only the summary, or only the steps, from a v9 `.cellpy` file, without the raw table? That would speed up 50-file reads a lot. If it can, `read` should use it.
