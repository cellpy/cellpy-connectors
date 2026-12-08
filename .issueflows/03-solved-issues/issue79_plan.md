# Plan — Issue #79: Rated readings and the plain capacity

## What the real fixture shows

cellpy 2.2.1, `LGV_JP3_SK05A30027/pec01/Test13311.csv` from `cellpy/cellpy-pec-fixtures` (594270e), extracted to `/tmp/pec-fixtures`. The three `test_reading_names.py` tests that were always skipped here now pass (11/11).

| Call | Returns, in order |
| --- | --- |
| `checkup_readings(cell)` | `capacity` 85.02 Ah (cycle 5), `charge_capacity` 19.35 (5), `ocv` 3.687 V (6) |
| `rates=["c4"]` | `capacity_c4` 64.34 (3), `charge_capacity_c4` 64.50 (3), `ocv` (6) |
| `rates=["3c4","c4","c20"]` | `capacity_3c4` (2), `charge_capacity_3c4`, `capacity_c4` (3), `charge_capacity_c4`, `capacity_c20` (4), `charge_capacity_c20`, `ocv` (6) |

cellpy's own docstring says the same. With `rates=`, the unrated `capacity` / `charge_capacity` are omitted, the rated capacities come first, then `dc_resistance` / `ocv`. **Only capacities are rated.**

What we post today:

| Request | Posted |
| --- | --- |
| `names=["capacity_c4"]` | `capacity_c4` 64.34, `ocv` |
| rule `capacity` rate `c4` → `capacity_quarter` | `ocv`, `capacity_quarter` 64.34 |
| cycle rule `capacity` cycles `3` → `capacity_rpt` | `ocv`, `capacity_rpt` 64.34 |
| rule `ocv` rate `c4` → `ocv_c4` | **only `ocv`**: no `ocv_c4`, and no capacity |

### Conclusions

1. **The order dependence in #79 cannot happen with cellpy as specified**, because a plain capacity never comes back from a `rates=` call. It only shows with a fake or a future cellpy. It is still worth fixing, so the code does not rely on an accident of order. The fix changes no output with real cellpy.
2. **A real, user-visible gap:** a rated rule for a reading cellpy never rates (`ocv`, `dc_resistance`, or a rated name such as `ocv_c4`) is accepted by `ReadingRule.from_mapping`, then silently posts nothing under its name. Because the `rates=` call has no unrated capacity, the default capacity is also not posted. A non-capacity *cycle* rule, by contrast, keeps the default capacity. BatBase users get no hint why their reading is missing.

## Approach

### 1. Order-independent rate path (the fix for #79)

In `_rate_rule_readings`, decide `capacity_posted` **before** the loop: true if a cycle rule posted a capacity, or if any rated rule asks for a capacity. This is the same rule the cycle path uses.
- A plain capacity in the `rates=` output (not expected from cellpy) is then dropped when a capacity was asked for, and kept otherwise, in any order.
- The comment that explains the order dependence goes.
- `tests/test_reading_extract.py::test_plain_capacity_is_kept_only_before_a_rated_one` becomes `…_is_dropped_in_either_order`, asserting the same result for both orders.

### 2. Rated rules only for rated readings (see Q1)

`ReadingRule.from_mapping` rejects a `rate`, or a rated name used as the selector, unless `reading` is `capacity` or `charge_capacity`. The error follows the existing style, for example:

> `test 5 rule 1: 'rate' only applies to capacity or charge_capacity (cellpy rates only capacities)`

- `ReadingRule.rated` (the comma-separated name list) gets the same check: `ocv_c4` → `Not a rated reading name: 'ocv_c4'`.
- The new messages are pinned in `test_reading_rules.py`, and the existing ones are unchanged.

### 3. Real-fixture tests

Additions to `tests/test_reading_names.py`, which already finds the fixture (`/tmp/pec-fixtures`, `/agent/repos/…`, `~/cellpy-pec-fixtures`) and skips without it. They assert the contract the code relies on:
- a `rates=` call returns no unrated `capacity` / `charge_capacity`, and only `*_<token>` capacities besides `ocv` / `dc_resistance`;
- `names=["capacity_c4"]` posts `capacity_c4` (64.34 Ah, cycle 3) and `ocv`;
- a cycle rule and a rated rule for the same capacity post the same value.

CI has no fixture, so these skip there, as the existing three do (see Q2).

### 4. Docs

`.issueflows/04-designs-and-guides/reading-names.md` records:
- what is posted with rates (rated capacities under their names, `ocv` / `dc_resistance` from the default cycle, never an unrated capacity);
- that rates apply only to capacities;
- the cycle-rule rule (a capacity rule replaces the default capacity).

`Changelog:` trailer: rated rules for non-capacity readings are now an error (if Q1 is accepted).

## Checks

- The fake-checkup tests (`test_reading_extract.py`) are updated for the order rule, and all others pass unchanged.
- The real-fixture tests pass locally. The golden files and `--help` are unchanged.
- ruff, mypy and pytest pass, with 0 warnings.

## Open questions

1. **Rated rules for `ocv` / `dc_resistance`: reject them with a clear error (recommended)**, or keep accepting them silently? Alternatives:
   - (b) accept them, but post the plain reading under the rule's name, so `ocv_c4` would be the ocv from the default cycle. This is misleading: the ocv is not taken at C/4;
   - (c) leave the rules as they are, and only document it.

   Rejecting turns a silent no-op into a message BatBase shows the user who set up the rules. If any stored BatBase rule uses this today, that rule's test would start failing in `process` (the error is raised while parsing `--reading-names`). Do you know whether BatBase stores such rules?
2. **CI and the fixture:** keep the real-fixture tests local-only, skipping in CI (recommended for now; the fixture repository is private and 500 MB), or file a follow-up to fetch just `Test13311.csv.zip` in CI with a read token?
