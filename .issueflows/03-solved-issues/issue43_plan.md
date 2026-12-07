# Plan — Issue #43: Typed models instead of dict payloads

## Goal

Replace the free-form dicts for ingest info, the `.cellpy` write record, the SoC report, re-anchor settings and reading-name rules with small frozen dataclasses that mypy can check. The JSON that BatBase parses stays byte-for-byte the same.

## Constraints

- **JSON contract:** `process --json`, `extract` and `read` print exactly the same text: the same keys, the same key order, and the same keys left out (e.g. SoC `reason` / `anchors` / `rpt` appear only in some cases). Every existing test compares dicts, which ignores order, so a new test pins the text. It is written and committed **before** the refactor and must pass on both sides.
- **Layers (#45):** models used by processing live in `processing/` and import nothing from `batbase/` (`tests/test_layers.py`). BatBase's `--reading-names` format lives in `batbase/`.
- **Frozen dataclasses**, like `CellMetadata` and `ReadingOptions`, not pydantic models: there is no input to validate except the reading rules, and their checks give the specific error messages the tests and BatBase rely on. Each model has `as_dict()`, which owns the exact JSON shape.
- No behaviour change. Error messages for bad rules stay word for word.
- Out of scope: splitting `process_test` (#44); `ProcessResult.readings` / `answer` / `raw_inputs` (BatBase API payloads, passed through as received); `ReadResult` (not a dict payload; its JSON is covered by the existing read tests and unchanged here).

### Prior art

- `processing/cellmeta.py` `CellMetadata` and `processing/readings.py` `ReadingOptions`: frozen dataclasses in the owning module (mirror).
- `.issueflows/00-tools/cli_help_snapshot.py`: `--help` before/after (reuse; the option types don't change, so it must stay identical).
- No JSON golden test exists (grep `json.dumps` / `== {` in tests: dict comparisons only).

## Approach

### Models (each in the module that owns it)

| Model | Module | Replaces | `as_dict()` |
| --- | --- | --- | --- |
| `IngestInfo(path, mode, forced_stream, isolated, chunk_rows, passthrough_columns)` | `processing/ingest.py` | `result.ingest = {...}` in `process_test` | all 6 keys, same order |
| `CellpyWriteInfo(target, path, written=False, size=None, mtime=None, producer=None, file_format=None)` | `processing/files.py` | `_record_target` / `_record_written` dicts | all 7 keys; `written()` returns a copy with the file stamp (`dataclasses.replace`) |
| `ReanchorSettings(mode, rpt=None, options={})` | `processing/soc.py` | `soc_reanchor()` dict | — (`reanchor_label(settings)` gives the label dict as today) |
| `ReanchorNote(mode, settings, used, reason=None, anchors=None)` | `processing/soc.py` | `note` dict in `add_soc_columns` | label keys (`mode`, `rpt`?, `options`?), then `used`, `reason`?, `anchors`? |
| `SocReport(added, reason=None, nominal=None, carry_across_tests=False, reanchor=None)` | `processing/soc.py` | `add_soc_columns` return | `{"added": False, "reason"}` or `{"added": True, "nominal", "carry_across_tests", "reanchor"}` |
| `ReadingRule(reading, name, cycles=None, step=None, rate=None, rate_tolerance=None)` | `processing/readings.py` | rule dicts | — (not serialized) |
| `ReadingNames(by_test=None, names=None)` | `batbase/reading_names.py` | `dict[int, list[dict]] \| list[str]` | — |

- `ReadingRule.from_mapping(rule, where=...)` holds today's checks from `_validate_rules`, split into small helpers, with the same messages. The rated-name grammar is cellpy's, so the rule type is in `processing/` and any connector can use it. `ReadingRule.rated(name)` builds a rule from a rated name; `effective_rate` gives `rate`, or else the token taken from `name`.
- `ReadingNames.rules_for(test_id)` replaces the `isinstance` branches. `ReadingNames.single_test_rules()` keeps `extract`'s "one-test map or key 0" choice out of the CLI.
- `extract_checkup_readings(cell, rules: Sequence[ReadingRule], names, options)`: same steps, split into helpers (cycle rules, rated rules, ordering) so `noqa: C901` goes. `_validate_rules` is gone (replaced by `from_mapping`).
- `add_soc_columns` keeps its flow; it builds a `ReanchorNote` and returns a `SocReport`. It drops none of its `noqa: BLE001` lines (they mark "SoC is skipped, never failed").
- `ProcessResult.cellpy / ingest / soc` get the model types; `as_dict()` calls their `as_dict()`. `cli.py` reads `item.cellpy.path`. `process_test(reading_names: ReadingNames | None, reading_options: ReadingOptions | None)`.
- Public function names stay, with the new types, so the `batbase_results` / `reading_names` re-export modules keep their lists: `soc_reanchor` returns `ReanchorSettings | None`; `reanchor_label`, `reanchor_kwargs` take it; `parse_reading_names_json` / `load_reading_names_arg` return `ReadingNames`; `rules_for_test` delegates to `ReadingNames.rules_for`; `bound_extract` takes `Sequence[ReadingRule]`. The new models are added to the re-export lists.

### Order

1. **Golden test first** (`tests/test_json_contract.py`), committed and passing on the current code. It compares `json.dumps(item.as_dict(), ensure_ascii=False)` text with stored strings for:
   - `process_test` with a fake client:
     - loaded cell, no target;
     - target written;
     - dry run with target;
     - streamed build (fake `build`), with a companion result;
     - error result;
   - `add_soc_columns` (through `ProcessResult.soc`) for each branch:
     - off;
     - no nominal;
     - `add` fails;
     - re-anchor off;
     - `rpt` name;
     - `rpt` document (label = its `name`);
     - options set;
     - no cellpy support (`reason`);
     - invalid env (`mode: invalid`);
     - used with `anchors`;
     - extra kwargs fail, then fall back.
   - the CLI line for `process --json`.
2. Models and the `add_soc_columns` / `process_test` changes; then reading rules and `ReadingNames`; then the CLI.
3. Update tests that compared dicts: `result.soc == {...}` becomes `result.soc.as_dict() == {...}` or a model comparison; parsed rules become `ReadingRule`s. Expectations stay the same.
4. Docs: `batbase-results.md` and `reading-names.md` name the models; `connector-base.md` decision row (dataclasses + `as_dict()` own the JSON; golden test).

## Files to touch

- `cellpy_connectors/processing/ingest.py`: + `IngestInfo`.
- `cellpy_connectors/processing/files.py`: + `CellpyWriteInfo`.
- `cellpy_connectors/processing/soc.py`: + `ReanchorSettings`, `ReanchorNote`, `SocReport`; `soc_reanchor`, `reanchor_label`, `reanchor_kwargs`, `add_soc_columns` typed.
- `cellpy_connectors/processing/readings.py`: + `ReadingRule`; `extract_checkup_readings` / `bound_extract` typed and split (no `noqa: C901`).
- `cellpy_connectors/batbase/reading_names.py`: + `ReadingNames`; parsing builds `ReadingRule`s; `_validate_rules` removed (no `noqa: C901`).
- `cellpy_connectors/batbase/processing.py`: `ProcessResult` field types, `_record_target` / `_record_written`, `process_test` signature.
- `cellpy_connectors/batbase/cli.py`: `item.cellpy.path`; `extract` uses `ReadingNames`.
- `cellpy_connectors/batbase_results.py`, `reading_names.py` (re-exports): add the new model names.
- Tests: new `tests/test_json_contract.py`; `test_batbase_results.py`, `test_streaming_ingest.py`, `test_reading_names.py` (model types in expectations).
- Docs listed in Order, step 4.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass; warning count unchanged (75). There are fewer `noqa: C901` (–2: `_validate_rules`, `extract_checkup_readings`).
- `tests/test_json_contract.py` passes on the current code (step 1) and after the change, with its strings unedited.
- The existing CLI JSON tests (`process --json`, `extract`, `read --files`) pass unchanged.
- `cli_help_snapshot.py`: `--help` identical.
- `tests/test_layers.py`: processing still has no `batbase` import.

## Open questions

1. **Models in their owning modules (recommended)** rather than one `processing/models.py`. Each model sits next to the code that builds it, like `CellMetadata`, and imports stay one-way. Alternative: one `models.py` per layer.
2. **Keep the public function names with the new types (recommended)** (`soc_reanchor`, `reanchor_label`, `reanchor_kwargs`, `rules_for_test`, `parse_reading_names_json`, `load_reading_names_arg`). The #45 re-export lists then stay valid, and callers change types, not names. Alternative: replace them with methods (`ReanchorSettings.kwargs()`, `ReadingNames.rules_for()`) and drop the functions.
3. **`readings`, `answer`, `raw_inputs` stay dicts (recommended).** They are BatBase API payloads passed through as received; typing them belongs with #44's processing protocol if at all.
