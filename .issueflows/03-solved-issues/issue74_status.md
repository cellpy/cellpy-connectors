# Status — Issue #74: Simplify processing/readings.py and the read_options parsers

- [x] Done

Plan accepted with its recommendations: keep and pin the order dependence in `_rate_rule_readings`; split out `reading_rules.py` only if the maintainability index target was not met. It was not (29.5 after the function splits), so the rule model moved. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #74`).

## What's done

- **Tests first** (commit `1a575bb`, on the old code):
  - `tests/test_reading_extract.py` (20 tests) drives `extract_checkup_readings` with a fake `checkup_readings`. It covers no rules, options, cycle and step rules (every step-table shape), rated rules and names (one `rates=` call, canonical tokens, a tolerance wins, renaming, dropped siblings), the "needs cellpy with …" errors, the direct-construction error, dedupe and order.
  - `tests/test_read_options.py` (24 tests) pins every parser result and message.
- **`read_options.py`:**
  - shared `_split` (comma items, stripped) and `_unique` (dedupe, keep order);
  - `parse_cycles` uses `_cycle_range`;
  - each parser keeps its own rule for empty items and its exact message.
- **`readings.py`:**
  - `_check_selector`: two combination checks, then one check per given key through `_SELECTOR_CHECKS` (`_check_cycles` / `_check_step` / `_check_rate`);
  - `extract_checkup_readings` → `_split_rules` plus the cycle and rate steps;
  - `_rate_rule_readings` → `_rate_entries`;
  - `_cycle_rule_readings` → `_chosen_cycle`.
- **`processing/reading_rules.py` (new):** `ReadingNamesError`, `ReadingRule` with its checks, `RULE_KEYS`, `expand_cycles`, `split_rated_name` and `import_rate_token`. `readings.py` imports the ones it uses back, so `from cellpy_connectors.processing.readings import ReadingRule` (and the old path `cellpy_connectors.reading_names`) still work. `batbase/reading_names.py` imports from the new module.
- **Docs:** `reading-names.md` and `connector-base.md` say where the rules live. Test registry rows added.

## Verification

| Measure | Before | After |
| --- | --- | --- |
| Functions at C in these modules | 6 (11–15) | **0**; highest B (10) |
| MI `readings.py` | 28.6 | **43.1** (`reading_rules.py` 50.0, `read_options.py` 58.6) |
| Coverage `readings.py` | 80% | 95% (+ `reading_rules.py` 99%) |
| Coverage `read_options.py` | 90% | 100% |

- `uv run pytest`: 555 passed, 3 skipped, 0 warnings (511 + 44). `test_reading_rules.py` messages are unchanged.
- ruff and mypy are clean. `json_contract.txt` and `read_contract.txt` are unchanged. `--help` is identical for all 9 commands.

## Remaining work

- None for #74.
- **Follow-up candidate (not filed):** in `_rate_rule_readings`, a plain `capacity` from the `rates=` call is kept only if it comes *before* any rated capacity in cellpy's output, because `capacity_posted` is updated inside the loop. It is pinned in `test_plain_capacity_is_kept_only_before_a_rated_one`. Deciding it needs real cellpy output (the Test13311 fixture).
- Open from the re-score: #71 (CLI), #75 (0.4.0 removal).
