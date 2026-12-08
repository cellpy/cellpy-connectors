# Reading names (`--reading-names`)

BatBase stage 9 + rate-based check-ups (store `rpt-rate-readings-scope.md`).

## Decision

| Topic | Choice |
| --- | --- |
| CLI | `--reading-names` accepts BatBase `{test_id: [rules]}` JSON file/object, or a comma-separated rated name list |
| Grammar | `cellpy.utils.rate_token` only (same `AcB` / `cN` / `Nc` as BatBase `runs.rate_token`) |
| Rate rules | `checkup_readings(rates=…)` — one reading per requested base×token |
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
