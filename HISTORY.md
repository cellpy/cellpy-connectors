# History

## [0.12.0] - unreleased

New answers from `batbase-mcp`. All but the cell mass need a BatBase with ife-bat/batbase#1603.

* **`bb_get_cell`** has the cell's `mass` with its unit (g).
* **`bb_list_tests`** filters with `processed=true` or `false`, and each test has `processed` and
  `cellpy_status`.
* **`bb_get_slurry`** returns the slurry's `composition` (materials, solvents, masses in mg, shares in
  wt%) and its `measured` solid content and density. Before, it returned only name and project.
* **`bb_find_place`** (new) says where in the lab a thing is, as a path and a link to the floor plan.

## [0.11.1] - 2026-12-26

* **RPT results have a date**: `measured_at` (when the block's last cycle ended, UTC) and
  `seconds_from_start` (since the file's first data point) are filled. They were always empty,
  because cellpy's summary has no clock time; they now come from the raw rows. Only three raw
  columns are read, in batches, so large files need little extra memory. A tester's time without
  a zone counts as UTC, as in cellpy and in BatBase's test start times. Process a test again to
  fill in the date (#122).

* **Check-up readings without an RPT**: `batbase process --rpt-recipes` posts the check-up readings
  as usual when it finds no RPT block. Before, those tests got neither RPT results nor readings
  (ife-bat/batbase#1549).

## [0.11.0] - 2026-12-25

* **Counter resets**: `batbase process --counter-resets FILE`
  (`{raw file uri: [{"step": 269, "visit": "each", "columns": ["discharge"]}]}`) restarts the
  capacity counter at named steps, for schedules that loop inside a cycle without resetting it.
  Done before the steps, summary, readings, state of charge and RPT results. In a cell-level file
  only the named raw files change. The result's `counter_resets` lists the cycles that changed,
  before and after. Refused for `append`: rebuild instead. Needs cellpy 2.3.0 or newer (#127).

* **`batbase serve-reads`**: a read service that stays running. It imports cellpy once and answers
  the same questions as `read --files` over a Unix socket or loopback port, one at a time, with
  loaded files cached by path and modification time. It refuses steps of large files and stops
  above a memory limit so systemd can restart it; the caller then reads the old way. BatBase uses
  it to skip the queue and the new process per read (#123, ife-bat/batbase#1516).

* **RPT results**: `batbase process --rpt-recipes FILE` (`{test_id: [cellpy RPT recipe]}`) runs
  cellpy's `rpt_values` on the cell's `.cellpy` file and posts one block per RPT to
  `rpt-result/bulk` with the cell's age: cumulative cycle, equivalent full cycles continued across
  tests, and time since the first data point. Tests in that file post no check-up readings. A
  cell-level file posts scope `cell` and maps blocks to tests by raw file; a per-test file posts
  scope `test`. Values cellpy 2.2/2.3 leave empty (summary with `cycle_num`) are read from the
  summary (cellpy/cellpy-connectors#122, needs BatBase with ife-bat/batbase#1514).
  RPT values carry the summary's raw unit (PEC: `Ah`), the same as cellpy's check-up readings.

* Works with newer cellpy, pytest and mcp: type and test fixes only (#121).

## [0.10.0] - 2026-12-22

* **One-click extension for Claude Desktop on Windows**: each release has a `batbase.mcpb` file.
  Double-click it, type the BatBase address and sign in with the browser. It needs neither uv nor
  Python; `uv.exe` is inside, and fetches the rest from PyPI at the first start. A switch adds the
  tools that create records for review, off by default (ife-bat/batbase#1486).

## [0.9.0] - 2026-12-22

* **Sign in with the browser**: `batbase-mcp --stdio` needs only `CELLPY_BATBASE_URL`. Without a
  token or a client id and secret it opens BatBase's Allow page at the first question, and keeps
  the sign-in in the system keyring, shared by the agents on the computer (#1485 in BatBase;
  needs BatBase with ife-bat/batbase#1484). Credentials that are set are used first, as before.
* `batbase-mcp login`, `batbase-mcp logout` and `batbase-mcp status`.
* **Changed, over HTTP**: a call without a Bearer token is refused. Before, it used the server's
  own credentials, so anyone who could reach the port acted as that user. Someone who runs the
  HTTP server only for themselves can set `BATBASE_MCP_SHARE_CREDENTIALS=1`. stdio is unaffected.
* Guides, skills and `llms.txt` are read without credentials; they are public pages in BatBase.
* The `mcp` extra needs `filelock`.

## [0.8.1] - 2026-12-22

* **`bb_cellpy_status` finds a cell's shared cellpy file** from any of its tests. BatBase can
  keep one cellpy file per cell, registered on just one of the cell's tests, so asking about
  another test, or only the cell, wrongly said there was none. Each entry in `cellpy_files`
  now names the `test` that holds it, and `cell` is the cell that was searched (#117).
* **Works with cellpy 2.4** (tested with 2.4.0b2; cellpy 2.2.1 and 2.3.0 still work). cellpy 2.4
  reports a raw file with no data rows with a new error, so such a file aborted a multi-file or
  cell-level build again; it is now skipped and listed in `skipped_raw` as before (#118).
* The check for empty raw files no longer triggers cellpy 2.4's warning about missing cell
  metadata; the build itself has the metadata (#118).
* Note: for a test without cell metadata in BatBase, cellpy 2.4 loads PEC files as `full_cell`
  (before: `anode`). Appending such a test to a file built with an older cellpy mixes the two
  in the coulombic efficiency; use `rebuild` for those files.

## [0.8.0] - 2026-12-22

* **`bb_export_dataset`**: writes one table along slurry, electrode sheet, electrode, cell and
  test to a CSV file, for correlations across the chain. `per` chooses what one row is;
  `bb_dataset_columns` lists the columns (BatBase's `/api/dataset/`, ife-bat/batbase#1443).
  Files go to `BATBASE_MCP_EXPORT_DIR` (default `~/batbase-exports`) and are never overwritten.
  Both tools exist only with `batbase-mcp --stdio`.

## [0.7.0] - 2026-12-22

* **`bb_get_cycle_summary`**: per-cycle summary of one test for agents, with default columns,
  units, a row limit and a `request` handle while the cellpy worker reads
  (ife-bat/batbase#1442).
* `bb_summary_preview` is a deprecated alias of it. It looked for a `data` field that BatBase
  never sends, so it returned the whole answer unshaped and without a row limit. Its
  `poll_attempts` argument is gone.
* `BatBaseClient.get_cycle_summary(test, ...)`.

## [0.6.0] - 2026-12-21

* **Draft tools for agents** (off by default): with `BATBASE_MCP_ALLOW_DRAFTS=1` or
  `batbase-mcp --allow-drafts`, `bb_draft_resources`, `bb_preview_drafts` and
  `bb_create_drafts` let an agent create NEW BatBase records that await a person's Confirm
  (BatBase's `/api/drafts/`, ife-bat/batbase#1440). The server then asks for a `read draft`
  token. Existing records cannot be changed (ife-bat/batbase#1441).
* `BatBaseClient.post_drafts(rows, preview=...)`.
* `bb_get_cell` and `bb_get_test` also return `awaiting_review` (and `bb_get_cell` the
  `serial_number`), so an agent can tell which records still wait for a Confirm.

## [0.5.0] - 2026-12-18

`batbase-mcp` becomes the way AI agents (Claude, Cursor, Claude Code) reach
BatBase. All additions; existing tools keep their names and answers.

* **stdio transport**: `batbase-mcp --stdio` for clients that start a local
  server; install-free with `uvx --from "cellpy-connectors[mcp]" batbase-mcp
  --stdio`. Config blocks for each client in `docs/batbase-mcp.md` (#112).
* **Agent instructions**: the server tells agents the BatBase record chain,
  which tools to start with and the read-only rules (#112).
* **BatBase guides**: new tools `bb_search_guides` and `bb_get_guide`, resources
  `batbase://llms.txt` and `batbase://guides/{slug}`, and one skill per guide
  through the MCP Skills extension. Needs a BatBase with `/llms.txt` (#112).
* **`bb_lookup`**: resolve a code, name, serial number or scanned URL to
  records (BatBase `/api/lookup/`) (#112).
* **More filters**: `bb_find_cells` takes status, cell type and campaign;
  `bb_list_tests` takes project and batch and sends `cell` (BatBase's filter
  name); `bb_whoami` reports scopes and projects from `/api/me/` (#112).
* `BatBaseClient.get_text(path)` reads non-API pages as text (#112).

## [0.4.3] - 2026-12-10

* **Faster summary/steps reads**: when cellpy exposes `read_frames`
  (jepegit/cellpy#1294, not required yet), `batbase read` for v9 zips loads
  only the requested frame instead of steps+summary via `get(load_raw=False)`.
  `--what`, `--columns`, and finite `--cycles` feed the partial load; open
  cycle ranges and older cellpy fall back to the previous path. JSON output
  and defaults are unchanged so current BatBase keeps working. New
  `batbase peek` prints a cheap v9 manifest when `cellpy.peek` exists.

## [0.4.2] - 2026-12-09

Bugfix for multi-file and cell-level builds. CLI commands, options and
messages are unchanged. Process JSON gains one additive key.

* **Empty raw files skipped**: a raw file that cellpy reads only a header from
  (a test set up but never run) no longer aborts a multi-file or cell-level
  create, rebuild or append. Before a streamed build of two or more files,
  each file up to 1 MiB is probed; empty ones are left out, logged as a
  warning, and listed in the new always-present `skipped_raw` field on the
  process result (`[]` when none). They stay in `raw_inputs`. All files empty
  still fails with a clear error; a single empty file fails as before (#108).

## [0.4.1] - 2026-12-08

A quality release: no function above radon complexity B, no module with a
maintainability index below 40, and every module with logic at 97% line
coverage or more (99% in total). CLI commands, options, messages and JSON
output are unchanged, apart from one clearer error below. Moved names stay
importable from their old modules.

* **`--files` keys**: a key that is not plain ASCII digits (e.g. `"²"`) now
  gets the usual "is not an integer test id" message instead of a Python error;
  `--files` and `--cellpy-targets` share one key rule (#84).
* **`processing.read.default_load_cellpy`** is public (was
  `_default_load_cellpy`), like `processing.files.default_open_built` (#87).
* **New modules, old imports kept**: BatBase worker input in
  `batbase.worker_input` (from `batbase.formats`, #84); `ProcessResult` in
  `processing.results` (from `processing.pipeline`, #96); the `read` column
  layout and its helpers in `processing.read_layout` (from `processing.read`,
  #97).
* **Simplified and tested branch by branch**: MCP paging (#93), the metadata
  mapping and `meta.json` stamping (#85), the BatBase metadata source (#86),
  SoC / re-anchoring decisions and the ingest plan (#95), describing a test
  before processing (#96), per-test slices of cell-level files (#87), and the
  last error paths of the client, CLI and reading names (#104).
* **Typing**: the pyarrow and cellpy objects the slices and cell links use are
  typed through protocols, not bare `Any` (#94).

## [0.4.0] - 2026-12-08

**Breaking:** the old import paths deprecated in 0.3.0 are removed. CLI
commands, options and JSON output are unchanged, apart from the fixes below.

* **Removed old import paths** (deprecated in 0.3.0, #64). Import from:

  | Removed | Use |
  | --- | --- |
  | `cellpy_connectors.batbase_results` | `cellpy_connectors.processing.*`, `batbase.processing`, `batbase.formats`, `batbase.metadata` |
  | `cellpy_connectors.batbase_source` | `cellpy_connectors.batbase.source` |
  | `cellpy_connectors.batbase_cli` | `cellpy_connectors.batbase.cli` |
  | `cellpy_connectors.reading_names` | `processing.readings`, `processing.reading_rules`, `batbase.reading_names` |
  | `cellpy_connectors.batbase_mcp` (and `-m`) | `cellpy_connectors.batbase.mcp`; run `batbase-mcp` or `python -m cellpy_connectors.batbase.mcp` |

  The MCP audit logger is now `cellpy_connectors.batbase.mcp` (was
  `cellpy_connectors.batbase_mcp`) (#75).
* **Rates only for capacities**: a reading-name rule that rates something
  other than `capacity` / `charge_capacity` (for example `ocv` at `c4`, or the
  name `ocv_c4`) is refused with a clear message; it used to be accepted and
  post nothing, since cellpy rates only capacities. Posted rated readings no
  longer depend on the order cellpy returns them in (#79).
* **`read` JSON fixes**: numpy bool columns give `true` / `false` (not `1.0` /
  `0.0`), unsigned integer columns give integers, and pandas `NA` gives `null`
  instead of an error (#73).
* **Broken `.cellpy` files are reported**: a file without `meta.json` or
  `summary.parquet` now fails the stamp with a clear error, or reports SoC as
  `added: false`, instead of passing silently (#72).
* **Internals**: reading-name rules live in `processing.reading_rules` (still
  importable from `processing.readings`), and rule extraction and `read`
  option parsing are simplified (#74); the BatBase CLI commands are split into
  a plan and a runner per command (#71). Both with every path and message
  tested; no behaviour change.

## [0.3.0] - 2026-12-08

A structural release: the package is split into a connector-neutral
`processing` layer and a `batbase` connector, behind a documented extension
point. CLI commands, options and JSON output are unchanged, apart from the
`extract` fix below.

* **Deprecated old import paths**: `cellpy_connectors.batbase_results`,
  `batbase_source`, `batbase_cli`, `reading_names` and `batbase_mcp` still
  work, but importing one raises a `DeprecationWarning` that names its new
  path. They are removed in 0.4.0. Use `cellpy_connectors.processing.*` and
  `cellpy_connectors.batbase.*`; run the MCP server as `batbase-mcp` or
  `python -m cellpy_connectors.batbase.mcp` (#45, #64).
* **New package layout**: `cellpy_connectors.processing` holds the
  connector-neutral cellpy side (pipeline, path mapping, memory policy,
  ingest, state of charge, checkup readings, reading `.cellpy` files) and
  never imports a connector. `cellpy_connectors.batbase` holds the BatBase
  client, metadata source, processing source, formats, CLI and MCP server
  (#45).
* **Connector extension point**: connectors register through entry points,
  each with its own CLI sub-app, and share authentication and error types
  (README "Adding a connector") (#49).
* **Processing pipeline API** (Python API change):
  `processing.pipeline.process_test(source, backend, test_id, *, target,
  extract, settings)` replaces the old `process_test(client, test_id,
  load=..., save=..., ...)` keywords. A connector supplies a
  `ProcessingSource`; the cellpy calls sit behind `CellpyBackend`
  (`DefaultCellpyBackend`); `ProcessSettings` holds the path map, dry run,
  cellpy root, memory, reading and SoC settings. BatBase plugs in as
  `BatBaseProcessingSource` (#44).
* **Read API** (Python API change): `read_cellpy(item, request, *, layout,
  load)` takes a `ReadInput` and a `ReadRequest`; table layouts decide the
  output shape, and BatBase's `--files` rows live in `batbase` (#62).
* **Typed models**: `IngestInfo`, `CellpyWriteInfo`, `SocReport`,
  `ReadingRule` and `ReadingNames` replace dict payloads; the JSON is
  unchanged (#43).
* **Settings in one place per owner**: `ProcessingSettings` and
  `BatBaseSettings` read every environment variable; the README lists them
  all. Names and meanings are unchanged (#46).
* **`batbase extract` without `--instrument`** exits 2 with one clear message
  (#59).
* **BatBase User MCP**: map BatBase `ProjectSerializer` `pk`/`project_name` into
  tool `id`/`name`; keep genuine null `project` on unassigned cells while
  surfacing assigned project ids; honour tool `page`/`page_size` by remapping
  onto BatBase's fixed API page size (the query param is ignored); raise MCP
  `ToolError` so HTTP/auth failures return `isError: true` without leaking
  long/sensitive payloads (#53). The rate limiter is bounded and thread-safe,
  every tool is tested, and the tools live in one module per area; tool
  names, schemas and order are unchanged (#47, #55).
* **Code quality**: ruff and mypy run in CI (#42); the package is fully
  type-annotated (mypy `disallow_untyped_defs`), with cellpy objects typed
  through structural protocols so cellpy stays optional (#63); the test run
  is warning-free, and deprecations from this package fail the tests (#65).

## [0.2.0] - 2026-12-06

* **State of charge on process**: `process` adds cellpy's `add_soc` summary
  columns (`soc_start`, `soc_end` in %, and the Ah-balance columns) to every
  `.cellpy` it writes, from the test's BatBase nominal capacity passed with its
  unit. Streamed files get them by rewriting only `summary.parquet`. A test
  without a nominal capacity, or one cellpy cannot add SoC to, is still
  processed; the per-test JSON says why under `soc`.
  `CELLPY_CONNECTORS_SOC=off` turns it off.
* **SoC carried across a cell's tests**: a cell-level (campaign) `.cellpy`
  counts one state of charge across all its tests
  (`add_soc(carry_across_tests=True)`) instead of starting again at each
  test; the per-test JSON says so under `soc`. Single-test files are
  unchanged. Needs cellpy 2.2.0: the `[cellpy]` extra and the dev group now
  ask for `cellpy>=2.2.0`, and the dev git pin of cellpy is gone.
* **SoC re-anchored at checkups**: `process` asks cellpy to reset the
  coulomb count at each reference performance test
  (`add_soc(reanchor=...)`, jepegit/cellpy#1276), so a long campaign does not
  drift (SK05A30027: empty level 6 % → 31 % before, ~4.5 % throughout after).
  Default recipe: C/20 charge and discharge at any temperature.
  `CELLPY_CONNECTORS_SOC_REANCHOR` (`rpt`, `deep_discharge`, `full_charge`,
  `off`), `CELLPY_CONNECTORS_SOC_RPT` (a cellpy recipe name or JSON recipe) and
  `CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS` (cellpy's `reanchor_*` knobs as JSON)
  set it. The per-test JSON says what was used under `soc.reanchor`. A cellpy
  without `reanchor` (2.2.0) gets plain SoC, as before.
* **cellpy 2.2.1**: the `[cellpy]` extra and the dev group ask for
  `cellpy>=2.2.1`, the first release with `add_soc(reanchor=...)` and
  reference performance tests, so a fresh install re-anchors SoC.
* **BatBase User MCP v0** (`cellpy-connectors[mcp]`, console script
  `batbase-mcp`): Streamable HTTP thin client over BatBase `/api/` with
  read-only tools, safety annotations, per-user Bearer tokens, and no cellpy
  in-process. Deploy as a sibling process beside gunicorn / mod_wsgi / Docker
  — see `docs/batbase-mcp.md`.

## [0.1.0] - 2026-12-04

First public packaging cut (not yet published to PyPI until Trusted Publishing
and the matching cellpy release are in place).

* Pluggable cellpy CLI group `cellpy connectors` (`cellpy.cli_plugins`) with
  `ping`, `configure`, and the BatBase subcommands (`check`, `get`, `process`,
  `extract`, `read`).
* BatBase metadata source adapter on `cellpy.metadata_sources` (`batbase`).
* `process` / `extract` support `--reading-names` (BatBase JSON rules or a
  comma-separated rated-name list such as `capacity_3c4,capacity_c4`), plus
  optional `--cycle-policy` / `--rate-tolerance` / `--balance-tolerance`.
  Rated names need a cellpy that includes jepegit/cellpy#1249
  (`checkup_readings(rates=…)` / `cellpy.utils.rate_token`).
* Streaming multi-file / cell-level `.cellpy` ingest via
  `cellpy.readers.streaming`, optional PEC chunked reads, and `read --files`
  for the BatBase worker contract.
* Packaging: hatchling wheel + filtered sdist, optional
  `cellpy-connectors[cellpy]` extra (`cellpy>=2.1.7` placeholder until that
  release is on PyPI), GitHub Actions CI and Trusted Publishing workflows.
