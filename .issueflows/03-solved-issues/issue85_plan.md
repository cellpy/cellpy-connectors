# Plan — Issue #85: Simplify the metadata-mapping functions

## Goal

Four functions rated C become B or better (≤ 10), without changing behaviour:

| Function | Now | Why it is C |
| --- | --- | --- |
| `processing/cellpy_meta.py` `meta_json` | C (18) | two nested helpers (`number`, `unit`) plus the times, raw names and cycle count, all inline |
| `processing/files.py` `stamp_meta_document` | C (17) | choosing the identity tests, a nested `_apply`, and the `external_links` repair, inline |
| `processing/cellmeta.py` `apply_cell_meta` | C (15) | placing each key (meta holders → `_provenance`) and the external link, in one loop |
| `batbase/metadata.py` `_lab_cell_kwargs` | C (13) | cycle mode, mass and area with default units, and three nominal-capacity sources |

## Findings (main 18dae9f)

- Coverage is already high: `cellpy_meta` 95%, `files` 96%, `cellmeta` 94%, `metadata` 96%. The tests mostly go through `read --what meta`, the stamp and `cell_metadata`, not through each branch.
- **Untested:**
  - `meta_json` with no `data`, and a missing value on both the cell and `data`;
  - `apply_cell_meta` when setting the external link fails (lines 76–77, the `debug` log);
  - `_lab_cell_kwargs` with no cycle mode (line 109).
- The golden files fix the `meta` JSON (`read_contract.txt`) and the stamped JSON (`json_contract.txt`). The real-file stamp tests (`test_cell_metadata.py`, `test_files.py`) cover the bytes.

## Approach

### 1. Tests first: `tests/test_metadata_mapping.py` (new)

Committed on its own, on today's code. Table-driven, with `SimpleNamespace` fakes:
- **`meta_json`:**
  - each value found on the cell, else on `cell.data`, by first and second name (`mass` / `active_mass`, `active_electrode_area` / `area`, `nominal_capacity` / `nom_cap`);
  - a missing value or `NaN` gives `None`;
  - no units, no `data`, no summary;
  - `tester` before `instrument`;
  - raw names from `.name`, or `str()` of the item;
  - the cycle count (distinct, `None` when there are none);
  - first and last time with missing times dropped;
  - `file_format` from a zip with or without `cellpy_file_version`, a non-zip, and a zip without `meta.json`.
- **`stamp_meta_document`:**
  - shared keys go to the common block, each test's cell block and each test record, only where the key exists;
  - identity keys with and without `compact_test_ids`, matched by `test_id` or by the test's key;
  - non-dict tests are skipped; there may be no `tests`;
  - `external_links` is created, kept, or replaced when it is not a dict, and needs both id and source.
- **`apply_cell_meta`:**
  - `meta_common` before `meta_test_dependent`; unknown keys skipped;
  - `uuid` / `source_uuid` into `data._provenance` only when no holder has them; nothing when `data` is missing;
  - the external link set with cellpy's `ExternalLink`, kept beside existing links;
  - a failing link only logged, with the contract import made to fail.
- **`_lab_cell_kwargs`, through `cell_metadata`:**
  - `test_mode` blank / set and `cell_type`, and no cycle mode;
  - mass and area with and without units (defaults `mg` / `cm**2`, and `cm2` → `cm**2`);
  - the nominal capacity from the row, else `nominal_gravimetric`, else `nominal_areal`, used only when its basis (mass / area) is known.

### 2. Refactor (module-level helpers; names are the module's own, so no cross-module `_` imports)

- **`meta_json`:** `_first_value(objects, names)`, `_unit(units, name)`, `_test_times(summary)`, `_raw_file_names(data)`, `_cycle_count(summary)`. The function becomes the mapping.
- **`stamp_meta_document`:** `_identity_tests(tests_doc, compact_test_ids)`, `_set_where_present(blocks, payload)`, `_set_external_link(document, source, external_id)`.
- **`apply_cell_meta`:** `_place(data, holders, key, value)` and `_link_cell(data, source, external_id)`.
- **`_lab_cell_kwargs`:** `_quantity(value, unit, default)` for mass and area, and `_basis_nominal(nominal, basis)` for the fallbacks. A small `known` check stays.

## Checks

- None of the four functions above radon B, and no new function at C. Coverage of the four modules does not drop.
- The new tests pass before and after, unchanged. `json_contract.txt` and `read_contract.txt` are unchanged, and the real-file stamp tests pass.
- ruff, mypy and pytest pass, with 0 warnings. `--help` is unchanged (no CLI change).

## Open questions

None. The issue's spec is complete, and nothing here changes behaviour.
