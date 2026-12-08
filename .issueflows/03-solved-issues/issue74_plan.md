# Plan — Issue #74: Simplify processing/readings.py and the read_options parsers

## Goal

Six functions rated C become B or better (complexity ≤ 10), without changing behaviour:

| Function | Now |
| --- | --- |
| `readings.extract_checkup_readings` | 15 |
| `readings._check_selector` | 14 |
| `readings._rate_rule_readings` | 11 |
| `read_options.parse_series` | 14 |
| `read_options.parse_files_columns` | 12 |
| `read_options.parse_cycles` | 12 |

The maintainability index of `readings.py` goes from 28.6 to ≥ 35. Error messages, the golden files and `--help` stay the same.

## What reading the code found (main 4a6ce70)

- **The validation messages are already pinned**, word for word, in `tests/test_reading_rules.py` (#43). That covers every `ReadingRule.from_mapping` / `_check_selector` / `_check_tolerance` message.
- **Extraction is barely tested here:**
  - `readings.py` coverage is 80%;
  - the cycle-rule path (`_cycle_rule_readings`, lines 348–361) and `_cycle_from_step` (255–263) never run in the suite;
  - the only tests that reach them need `Test13311.csv` from cellpy-pec-fixtures, which is not available, so they are skipped.

  Refactoring that code safely needs tests first.
- **`read_options.py` coverage is 90%.** Lines 63, 78–81, 98, 117 and 127 are error and empty-input branches.
- **An order dependence in `_rate_rule_readings`:**
  - a plain `capacity` reading is kept only if no rated capacity came *before* it in `checkup_readings`' output, because `capacity_posted` is updated inside the loop;
  - so the same readings in a different order can give a different result (see Q1).
- **Unreachable through BatBase input:** the `effective_rate is None` check in `extract_checkup_readings`. `from_mapping` already rejects such rules; it can only be hit by building a `ReadingRule` directly.

## Approach

### 1. Tests first (on today's code)

New `tests/test_reading_extract.py`, with a fake `checkup_readings` monkeypatched into `readings._import_checkup`. The fake records its keyword calls and returns canned readings. `rate_token` comes from cellpy (dev group); the module uses `importorskip` like `test_reading_rules.py`.

- **No rules:** one call, with only the `ReadingOptions` knobs.
- **Cycle rules:**
  - the last cycle of `"2-4,10"`;
  - `step` → `cycle_num` from `cell.data.steps` (`step` / `step_num` column, no match, missing columns, no steps);
  - `cycle_policy` dropped for explicit cycles;
  - renaming;
  - the default ocv / dc_resistance added once, and the default capacity dropped when a named one was posted.
- **Rated rules and names:**
  - one `rates=` call with one entry per canonical token, where a tolerance wins over none;
  - renaming to the requested name;
  - unrequested rated siblings dropped;
  - the ordering behaviour from Q1, pinned as it is today;
  - the "rates not supported" error message.
- **Ordering and dedupe:** one reading per name (last wins); capacities, then dc_resistance, then ocv.
- **The direct-construction error:** `ReadingRule(reading="capacity", name="capacity_x")`.

`tests/test_read_options.py` (new) pins every parser message and edge case:
- empty and blank input;
- `cycle` moved first;
- duplicates;
- more than 40 names;
- a bad name;
- `--series` with `--what steps`;
- cycle ranges `1-10,20,50-`, `4-2`, `x`, `1,,2`.

### 2. Refactor

- **`_check_selector`:** keep the two combination checks ("either cycles or step", "give cycles, step, or rate"). Then check each given key through a small table: `cycles` → `expand_cycles` (its own messages), `step` → `_valid_step`, `rate` → `_valid_rate`, one entry per key.
- **`extract_checkup_readings`:** named steps:
  - `_split_rules(rules, names)` → `(cycle_rules, rate_rules)`, including the direct-construction check;
  - the cycle and rate readings;
  - `_default_extras(...)` for the no-rates case.
- **`_rate_rule_readings`:** move building `rates=` entries and the name map into `_rate_entries(rules, rate_token)`.
- **`_cycle_rule_readings`:** move choosing the cycle into `_chosen_cycle(cell, rule)`. The function is already B; this makes it easier to read.
- **`read_options`:**
  - shared helpers: `_split(text)` (split on commas, strip) and `_unique(names)` (dedupe, keep order);
  - `parse_cycles` gets `_cycle_range(part)`;
  - each parser keeps its own rule for empty items (series and columns drop them; `--files` columns reject them) and its exact message.
- **If `readings.py` is still below MI 35 after this:** move the rule model (`ReadingRule`, `RULE_KEYS`, the `_check_*` helpers, `expand_cycles`, `split_rated_name`) into `processing/reading_rules.py`. `readings.py` would import it back, so every existing import keeps working. I'll measure first and do this only if needed.

## Checks

- radon: no C in either module; `readings.py` MI ≥ 35.
- Coverage of both modules does not drop. `readings.py` should rise from 80%, since the cycle-rule path will now be tested.
- The messages in `test_reading_rules.py` are unchanged. `json_contract.txt` and `read_contract.txt` are unchanged. `--help` is identical (`cli_help_snapshot.py`).
- ruff, mypy and pytest pass, with 0 warnings.

## Files

- `cellpy_connectors/processing/readings.py`, `cellpy_connectors/processing/read_options.py`; possibly a new `processing/reading_rules.py`.
- New: `tests/test_reading_extract.py`, `tests/test_read_options.py`.
- `test-registry.md` rows.

## Open questions

1. **The order dependence in `_rate_rule_readings`: keep it and pin it (recommended).**
   - Changing it changes which readings are posted, and that needs a check against real cellpy output (the Test13311 fixture). That is outside a no-behaviour-change refactor.
   - I'll note it in the status file, so a follow-up issue can decide.
   - The alternative is to decide `capacity_posted` before the loop (order-independent) now, which is a behaviour change.
2. **Splitting out `reading_rules.py` only if the MI target is not met (recommended).** The alternative is to always split it, which gives a smaller `readings.py` but churns more imports.
