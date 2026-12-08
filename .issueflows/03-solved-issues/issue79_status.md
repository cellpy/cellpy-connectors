# Status — Issue #79: Rated readings and the plain capacity

- [x] Done

Plan accepted with its recommendations: reject rated rules for readings cellpy does not rate; keep the real-fixture tests local-only (they skip in CI). Implemented and closed via `/iflow-close` (PR to `main`, `Closes #79`).

## Findings (real fixture)

- `cellpy/cellpy-pec-fixtures` (594270e) was attached read-only. `Test13311.csv` was extracted to `/tmp/pec-fixtures`, where `test_reading_names.py` looks.
- With cellpy 2.2.1, `checkup_readings(rates=…)` returns the rated capacities first, then `ocv` / `dc_resistance`, and **no unrated capacity**. cellpy's docstring says so. So the order dependence in #79 never happens with cellpy as specified.
- The real gap: cellpy rates only `capacity` / `charge_capacity`. A rule rated for `ocv` / `dc_resistance` was accepted, then posted nothing under its name, and lost the default capacity too.

## What's done

- **`processing/readings.py` `_rate_rule_readings`:** `capacity_posted` is decided before the loop (a cycle rule posted a capacity, or a rated rule asks for one), so the result does not depend on order. With real cellpy nothing changes.
- **`processing/reading_rules.py`:**
  - `RATED_READINGS = {"capacity", "charge_capacity"}`;
  - `ReadingRule.from_mapping` refuses a rated rule (by `rate`, or by a rated name without `cycles` / `step`) for any other reading: `"test N rule M: a rate only applies to capacity or charge_capacity (cellpy rates only capacities)"`;
  - `ReadingRule.rated` refuses `ocv_c4` and the like. The `batbase` name-list parser now goes through it;
  - `_check_text` keeps `from_mapping` at B (8).
- **Tests:**
  - the #74 pin became `test_plain_capacity_is_dropped_in_either_order_when_a_capacity_is_asked`, plus `…_is_kept_when_no_capacity_is_asked`;
  - new messages pinned in `test_reading_rules.py`, with cycle and step rules for any reading still accepted;
  - three real-fixture tests in `test_reading_names.py`: cellpy's `rates=` contract, `capacity_c4` = 64.34 Ah at cycle 3 plus `ocv`, and a cycle rule agreeing with a rate rule.
- **Docs:** `reading-names.md` rows "What rates apply to" and "Posted with rates". Test registry updated.

## Verification

- With the fixture: `uv run pytest` gives 587 passed, 0 skipped, 0 warnings, the same with `-W error::DeprecationWarning`. Without it (as in CI), the 6 Test13311 tests skip cleanly.
- ruff and mypy are clean. No function at C. `reading_rules.py` MI 49.3, `readings.py` 43.3. The golden files are unchanged.

## Remaining work

- None for #79.
- **For BatBase:** a stored rule that rates `ocv` / `dc_resistance` (or a name like `ocv_c4`) now fails with the message above where it used to post nothing. No such rule is known.
- CI does not run the Test13311 tests (the fixture repository is private, 500 MB). A follow-up could fetch just the zip with a read token.
