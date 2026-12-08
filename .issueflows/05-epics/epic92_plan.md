# Epic #92: Clear the last complexity and coverage hotspots (after the 9.3 re-score)

Anchor: https://github.com/cellpy/cellpy-connectors/issues/92
Status: complete

## Goal

No function at radon C, no module with MI below 40, coverage ≥ 97% in every module with logic, and bare `Any` (`noqa: ANN401`) back to ≤ 7. Measured on `main` 37f6bbd: 4 functions at C (`mcp/common.list_page` 16, `pipeline._describe` 16, `soc.add_soc_columns` 16, `ingest.plan_ingest` 13), 2 modules below MI 40 (`read.py` 30.4, `pipeline.py` 37.8), `mcp/common.py` at 88% and `read.py` at 94%, 11 `ANN401`. Done when the re-score shows all four.

## Constraints

- No behaviour change: the golden files (`tests/data/json_contract.txt`, `read_contract.txt`, `mcp_tools.json`), every error message, and `--help` (`.issueflows/00-tools/cli_help_snapshot.py`) stay byte-identical.
- Each issue goes tests first, in their own commit, on the old code, then the refactor with the same tests passing unchanged (the pattern of #71–#74 and #84–#87).
- A public name that moves keeps being importable from its old module (re-export, as `reading_rules` in #74 and `worker_input` in #84).
- ruff, mypy and pytest pass with 0 warnings (`-W error::DeprecationWarning` as well).
- The Test13311 real-fixture tests stay local-only (#87); nothing here may depend on them.

## Stage 1 — Close the untested gaps

Untested code that users depend on goes first: the MCP paging fix of #53 has no tests on its edge paths. The small typing cleanup and the last test-file split ride along.
- Goal: `mcp/common.py` ≥ 97% with `list_page` at B; `ANN401` ≤ 7; no test file over ~800 lines.

### Issue: Test and simplify MCP list_page paging (C 16, mcp/common.py at 88%)

- Published: #93

- Spec: `batbase/mcp/common.py` `list_page` remaps the MCP tools' `page` / `page_size` onto BatBase's fixed API page size (#53). It is C (16), and its edge paths are untested: a 404 past the last API page (stop, no error, once rows were collected or `api_page > 1`); a 404 on API page 1 (raised); a non-integer `count`; and the helpers around it (lines 51–94, 179 on 37f6bbd). First add tests with a fake client that records each `get`: logical page → API page + skip for several sizes, `page_size` clamping, rows spanning two API pages, the two 404 cases, `count` missing / non-integer, and the returned meta (`count`, `has_more` / next page as the code reports it). Then split `list_page` into a pure "window" step (page, size, API size → first API page, skip) and the collection loop.
- Goal: `list_page` and every function in `mcp/common.py` at radon B or better; `mcp/common.py` coverage ≥ 97%; `tests/data/mcp_tools.json` unchanged; all tests pass with 0 warnings.
- Model: default
- Depends on: none
- yolo: yes — a bounded refactor of one function, tests first, MCP snapshot as guard.

### Issue: Type the bare-Any helpers with small protocols; split test_batbase_read.py

- Published: #94

- Spec: `noqa: ANN401` rose from 7 to 11 with helpers added in #85 / #87: `processing/slices.py` `_last_row_without_test_id`, `_row_groups_with` (a pyarrow `ParquetFile`), `_test_frames` (cellpy frames, maybe `None`), and `processing/cellmeta.py` `_link_cell` (cellpy's `Data`). Type them with structural protocols in `processing/cellpy_types.py` (for example a `ParquetFileLike` with `metadata`, `schema_arrow`, `read_row_group`, and `FrameLike | None` for the frames), without importing pyarrow or cellpy at module level. Also split `tests/test_batbase_read.py` (805 lines) by topic, moving tests unchanged with a script, so the same test names are collected before and after.
- Goal: `noqa: ANN401` count ≤ 7 in `cellpy_connectors/`; mypy clean with no new `type: ignore`; importing `processing` still does not import cellpy (`test_layers`); no test file above ~800 lines; the collected test names identical before and after the split.
- Model: fast
- Depends on: none
- yolo: yes — mechanical typing plus a name-preserving test move, guarded by mypy and the collection check.

## Stage 2 — The processing core

The remaining C functions and low-MI modules sit in the code every `process` and `read` runs through; stage 1's review decides whether the approach holds before these.
- Goal: no function at C in `processing/`; `read.py` and `pipeline.py` MI ≥ 40; `read.py` coverage ≥ 97%.

### Issue: Simplify add_soc_columns and plan_ingest (C 16 and C 13)

- Published: #95

- Spec: `processing/soc.py` `add_soc_columns` (C 16) decides SoC and re-anchoring: SoC off, no nominal capacity, invalid / unsupported re-anchor settings, `reanchor_kwargs` failing, `add` failing with re-anchoring then retried plain, plain failing, anchors reported. `processing/ingest.py` `plan_ingest` (C 13) decides the ingest mode (get / stream; create / append / rebuild / continuation / skip) from the target spec, existing file and raw sizes. First pin every `SocReport` outcome and every `plan_ingest` outcome in table-driven tests (extend `tests/test_batbase_soc.py` / `tests/test_ingest_plan.py` or add focused files), then split each function into named decision steps.
- Goal: both functions at radon B or better; `soc.py` and `ingest.py` coverage ≥ 98%; `json_contract.txt` unchanged; all tests pass with 0 warnings.
- Model: deep
- Depends on: none
- yolo: yes — decision logic fully pinned by tests and the process golden file before it moves.

### Issue: Simplify pipeline._describe and lift pipeline.py MI above 40

- Published: #96

- Spec: `processing/pipeline.py` `_describe` (C 16) turns a `TestJob` into the run's inputs: no raw files, an unmapped URI, a missing file, the loader, raw-input stats, the largest raw file. `pipeline.py` MI is 37.8. First pin each `_describe` outcome (error text in the result, `raw_inputs`, `largest_raw_mib`) through `process_test` with a fake source and backend, then split `_describe` into named steps (resolve paths, check files, collect stats). If MI is still below 40, move a cohesive group (for example the result types or the companion-readings step) into its own `processing/` module with re-exports, as #74 / #84 did.
- Goal: no function in `pipeline.py` at C; `pipeline.py` MI ≥ 40; `json_contract.txt` unchanged; error texts unchanged and asserted; all tests pass with 0 warnings.
- Model: deep
- Depends on: none
- yolo: yes — the process golden file and the new outcome tests guard it.

### Issue: Lift processing/read.py maintainability (MI 30.4) and coverage (94%)

- Published: #97

- Spec: `processing/read.py` is the lowest-MI module (30.4, ~470 lines) and at 94% coverage. First test the uncovered lines (15 on 37f6bbd) through `read_cellpy` with fake cells. Then split `read.py` by responsibility, for example the column layout and vocabulary values (`ColumnsLayout`, `vocabulary_values`, `raw_values`, retention) into their own `processing/` module, keeping `read_cellpy`, `ReadInput`, `ReadRequest`, `ReadResult` and every currently imported name importable from `processing.read` (re-exports), so `batbase/formats.py`, the CLI and the tests keep working.
- Goal: every module that comes out of `read.py` has MI ≥ 40 and no function at C; `read.py` coverage ≥ 97%; `read_contract.txt` and `--help` unchanged; no import in the package or tests needs to change except where a test imported a moved private helper; all tests pass with 0 warnings.
- Model: deep
- Depends on: none
- yolo: yes — `read_contract.txt` pins the full `read` JSON; the move keeps every public name.

### Issue: Raise the last modules below 97% coverage (cli, client, reading_names, readings, MCP entry)

- Published: #104
- Spec: Stage 2 review finding: six modules with logic were below the epic's 97% coverage goal (the seeding re-score listed only modules below 95%). Tests for their error and edge paths; the unused `_default_extract` removed; the `python -m` guard marked `pragma: no cover`.
- Goal: each of the six modules at ≥ 97%.
- Model: deep
- Depends on: none
- yolo: no — created by the review (no label), run on the non-yolo lane with merge.

## Outcome

Complete on `main` 5d9b49a: no function at radon C (4 at the start), no module with MI below 40, coverage ≥ 97% in every module with logic (total 99%), `noqa: ANN401` 7. PRs #99–#103 and #105. Run record: `.issueflows/03-solved-issues/auto_status_2026-12-08_epic92.md`.

