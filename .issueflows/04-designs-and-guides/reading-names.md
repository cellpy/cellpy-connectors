# Reading names (`--reading-names`)

BatBase stage 9 + rate-based check-ups (store `rpt-rate-readings-scope.md`).

## Decision

| Topic | Choice |
| --- | --- |
| CLI | `--reading-names` accepts BatBase `{test_id: [rules]}` JSON file/object, or a comma-separated rated name list |
| Grammar | `cellpy.utils.rate_token` only (same `AcB` / `cN` / `Nc` as BatBase `runs.rate_token`) |
| Rate rules | `checkup_readings(rates=…)` — one reading per requested base×token |
| What rates apply to (#79) | Only `capacity` / `charge_capacity`: cellpy rates nothing else. A rule rated by `rate` or by a rated `name` for any other reading (`ocv`, `dc_resistance`) is refused by `ReadingRule.from_mapping` ("a rate only applies to capacity or charge_capacity …"), and so is a name like `ocv_c4` in the name list. Before #79 it was accepted and silently posted nothing |
| Posted with rates (#79) | Each requested rated capacity under its rule's name, plus `ocv` / `dc_resistance` from the default cycle. cellpy omits unrated capacities when given `rates=` (Test13311, cellpy 2.2.1), so no default `capacity` is posted. Whether a stray unrated capacity is kept is decided before reading cellpy's output (dropped when a capacity was asked for), so the result does not depend on order. On the cycle path a capacity rule likewise replaces the default capacity; a non-capacity cycle rule keeps it |
| Cycle/step rules | explicit `cycle=` then rename to `name` (cycle wins over rate when both appear in a rule set) |
| Knobs | `cycle_policy`, `rate_tolerance`, `balance_tolerance` via CLI and `CELLPY_CONNECTORS_*` env; unset = cellpy defaults |
| Default | no `--reading-names` / no knobs → unchanged last-complete-cycle posts |
| Types (#43) | A rule is a `ReadingRule` (`processing/reading_rules.py` since #74, also importable from `processing/readings.py`; connector-neutral); `ReadingRule.from_mapping` holds every check and error message (pinned in `tests/test_reading_rules.py`). Applying rules to a cell is `extract_checkup_readings` (`processing/readings.py`; every path pinned with a fake `checkup_readings` in `tests/test_reading_extract.py`). The CLI value is a `ReadingNames` (`batbase/reading_names.py`): `by_test` rules or a shared `names` list, read with `rules_for(test_id)` |
| Dry extract | `process --dry-run` (still GETs experiment) and `batbase extract --file` (no post, no token) |
| cellpy pin | `dev` group git rev at #1249 merge; clear error if installed cellpy lacks `rates=` |

## Alternatives rejected

- Copying the token regex into connectors
- Picking summary columns in connectors
- Bumping a PyPI cellpy version that does not exist yet
