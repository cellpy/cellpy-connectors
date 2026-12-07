# History

## [Unreleased]

* **BatBase User MCP**: map BatBase `ProjectSerializer` `pk`/`project_name` into
  tool `id`/`name`; keep genuine null `project` on unassigned cells while
  surfacing assigned project ids; honour tool `page`/`page_size` by remapping
  onto BatBase's fixed API page size (the query param is ignored); raise MCP
  `ToolError` so HTTP/auth failures return `isError: true` without leaking
  long/sensitive payloads.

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
