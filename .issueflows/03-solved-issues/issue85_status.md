# Status — Issue #85: Simplify the metadata-mapping functions

- [x] Done

Plan accepted (no open questions). Implemented and closed via `/iflow-close` (PR to `main`, `Closes #85`).

## What's done

- **Tests first** (commit `2ac0c04`, on the old code): `tests/test_metadata_mapping.py` (50 tests, table-driven, `SimpleNamespace` fakes):
  - `meta_json`: the cell before its data, second names, `NaN`, units, `tester` before `instrument`, raw names, distinct cycles, times, and `file_format` for 5 file shapes;
  - `stamp_meta_document`: shared and identity keys, compact ids by `test_id` or key, non-dict tests, and `external_links` created / kept / repaired;
  - `apply_cell_meta`: holder order, `_provenance`, no `data`, and the link set or (when the contract import fails) only logged;
  - the BatBase lab-cell keywords: cycle mode, mass / area units, and nominal capacity sources.
- **Refactor** (module-level helpers, no behaviour change):
  - `meta_json` → `_first_number`, `_test_times`, `_raw_file_names`, `_cycle_count`;
  - `stamp_meta_document` → `_identity_tests`, `_split_identity`, `_test_blocks`, `_set_where_present`, `_set_external_link`;
  - `apply_cell_meta` → `_place`, `_link_cell` (an early return without `data`);
  - `_lab_cell_kwargs` → `_quantity`, `_basis_nominal`.
- **Test registry:** rows added.

## Verification

| Function | Before | After |
| --- | --- | --- |
| `meta_json` | C (18) | A (5) |
| `stamp_meta_document` | C (17) | A (4) |
| `apply_cell_meta` | C (15) | B (6) |
| `_lab_cell_kwargs` | C (13) | B (8) |

- No new function at C. Coverage: `cellpy_meta`, `cellmeta` and `batbase/metadata` 100% (were 94–96%); `files` 97%.
- `uv run pytest`: 650 passed, 0 warnings, the same with `-W error::DeprecationWarning`. ruff and mypy are clean. `json_contract.txt` and `read_contract.txt` are unchanged, and the real-file stamp tests pass.

## Remaining work

- None for #85. Open from the re-score: #84 (`formats.py`), #86 (`source.py`).
