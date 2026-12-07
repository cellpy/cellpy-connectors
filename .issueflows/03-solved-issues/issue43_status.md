# Status — Issue #43: Typed models instead of dict payloads

- [x] Done

Plan accepted with its three recommendations: models in their owning modules; public function names kept with new types; `readings` / `answer` / `raw_inputs` stay dicts. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #43`).

## What's done

- **Golden JSON test first** (d3cfaec): `tests/test_json_contract.py` + `tests/data/json_contract.txt`. Pins the exact `json.dumps` text of 5 `process_test` paths (companions included) and every `add_soc_columns` branch (18 scenarios). It passed on the pre-#43 code, and `json_contract.txt` is unchanged after the refactor. Only the scenario code changed, so that `add_soc_columns(...).as_dict()` is dumped.
- **Rule messages pinned:** `tests/test_reading_rules.py` (22 tests), passing on the pre-#43 code (run with the package stashed). It pins every validation and JSON error message word for word.
- **Models** (frozen dataclasses, each `as_dict()` owning its JSON):
  - `IngestInfo` in `processing/ingest.py`;
  - `CellpyWriteInfo` in `processing/files.py`, with `stamped()` for the record after a write;
  - `ReanchorSettings`, `ReanchorNote` and `SocReport` in `processing/soc.py`;
  - `ReadingRule` in `processing/readings.py`, with `from_mapping`, `rated`, `picks_cycle` and `effective_rate`, plus `RULE_KEYS`;
  - `ReadingNames` in `batbase/reading_names.py`, with `rules_for` and `single_test_rules`.
- **Typed:**
  - `ProcessResult.ingest` / `.cellpy` / `.soc`;
  - `process_test(reading_names: ReadingNames | None, reading_options: ReadingOptions | None)`;
  - `soc_reanchor` / `reanchor_label` / `reanchor_kwargs`;
  - `add_soc_columns` now returns `SocReport`;
  - `bound_extract` / `extract_checkup_readings` take `ReadingRule`s;
  - `parse_reading_names_json` / `load_reading_names_arg` return `ReadingNames`;
  - `rules_for_test` delegates to `ReadingNames`.

  The CLI `extract` no longer branches on `isinstance`.
- **`noqa: C901` removed (3):**
  - `_validate_rules`: removed; its checks moved into `ReadingRule.from_mapping` and two helpers.
  - `extract_checkup_readings`: split into cycle rules, rated rules and one-per-name helpers.
  - `cell_metadata`: its noqa pointed at #43; split into `_lab_cell_kwargs` and `_apply_cellpy_meta`.

  Behaviour is the same in all three.
- **Re-export modules:** `reading_names` adds `ReadingNames`, `ReadingRule`; `batbase_results` adds `CellpyWriteInfo`, `IngestInfo`, `ReanchorNote`, `ReanchorSettings`, `SocReport`.
- **Tests:** expectations moved from dict subscripts to attributes or `.as_dict()`, and inputs to `ReanchorSettings` / `ReadingRule` / `ReadingNames`. The expected values themselves are unchanged.
- **Docs:** `reading-names.md` (Types row), `batbase-results.md` (Result types row), `connector-base.md` (Payload types row).

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean (40 files).
- `uv run pytest`: 363 passed, 3 skipped (was 323; +18 JSON contract, +22 rule messages); warnings unchanged (75).
- `json_contract.txt` unchanged by the refactor (`git diff` empty after d3cfaec).
- `--help` of all 9 commands identical to `main` (`cli_help_snapshot.py`).
- `tests/test_layers.py`: processing still imports nothing from batbase.

## Notes

- The message for a hand-built rule with no cycle, step, rate or rated name (`Rule has no cycles, step, or rate: …`) now shows the `ReadingRule` repr, not a dict. Validated input never reaches it.
- An `add` callable that reports `{"anchors": None}` would now omit `anchors` instead of printing `null`. The shipped writers always report an integer.

## Remaining work

- None for #43. Next in the connector order: #44 → #46 (#47 independent). Follow-up to file: split `batbase/mcp/tools.py` `register()` (686 lines, size-test exception).
