# Issue #25: Pass BatBase cell metadata (cycle_mode, nominal_capacity, mass, area) into cellpy.get() during process

Source: https://github.com/cellpy/cellpy-connectors/issues/25

## Original issue text

### Problem / context

`process_test` / `_default_load` in `cellpy_connectors/batbase_results.py` currently calls `cellpy.get(paths, instrument=loader)` without passing cell metadata (`cycle_mode`, `nominal_capacity`, `nom_cap_specifics`, `mass`, `area`, or `cell_name`).

When running the full local BatBase cell-level pipeline (`CELLPY_CELL_LEVEL=1`) on real PEC files for commercial full cell `LGV JP3_SK05A30027` (`64.0 Ah`, `Li-ion NMC`, `Test13310.csv` + `Test13311.csv` + `Test13387.csv`), the generated `.cellpy` file (`SK05A30027.cellpy`) ends up with wrong derived summary metrics compared to loading with BatBase's cell metadata:

| Field | `cellpy-connectors` today (no metadata) | Expected (with BatBase cell metadata) |
|---|---|---|
| `meta_common.cycle_mode` | `None` (defaults to `"anode"`) | `"full_cell"` |
| `meta_common.nominal_capacity` | `None` | `64.0 Ah` (`nom_cap_specifics="absolute"`) |
| `meta_common.mass` | `1.0` (cellpy fallback) | `None` / unknown for commercial cells (active mass for in-house lab cells) |
| `meta_common.cell_name` | `'Test13310'` | `'LGV JP3_SK05A30027'` (or cell serial/name) |
| `coulombic_efficiency` (cycles 3, 4, 9) | `100.12%`, `100.25%`, `100.15%` (inverted!) | `99.88%`, `99.75%`, `99.85%` |
| `charge_c_rate` / `discharge_c_rate` (cycle 4, C/4) | `1.52e7` / `1.52e7` | `0.24` / `0.24` |

### What BatBase exposes (and what to align)

- `GET api/test-experiment/<id>/` already returns:
  - `device` (cell PK), `device_uuid`, `nominal_capacity_value`, `nominal_capacity_unit`, `nominal_capacity_from`, `test_mode`
  - `specific_basis` for in-house lab cells (`mass_mg`, `area_cm2`, `nominal_gravimetric`, `nominal_areal`, `side`)
- For commercial/partner cells (`specific_basis: null`), BatBase stores `Cell.origin`, `Cell.serial_number`, `Cell.lot_id`, and `CellType.nominal_capacity` (Ah) / `CellType.name` / `CellType.chemistry` on the cell record (we can also expose a compact `cellpy_meta` block directly on `api/test-experiment/<id>/` if preferred to avoid an extra HTTP request).

### Expected behavior

1. Pass `cycle_mode`, `nominal_capacity`, `nom_cap_specifics`, `mass`, and `area` into `cellpy.get(...)` for both single-file (`_default_load`) and cell-level (`load_merged_cell`) loads:
   - Commercial / partner full cells: `cycle_mode="full_cell"`, `nominal_capacity=f"{cap_ah} Ah"`, `nom_cap_specifics="absolute"` (do not fake `mass=1.0`).
   - In-house lab cells: derive `cycle_mode`, `mass` (mg), `area` (cm²), `nominal_capacity`, and `nom_cap_specifics` from BatBase's `specific_basis` / cell metadata.
2. Populate `meta_common` (`cell_name`, `cell_type`, `chemistry`, `lot_id`, etc.) on the resulting cell before saving `.cellpy`.
3. Unit tests verifying kwargs passed to `load_raw` for commercial full cells, in-house half/full cells, and cells with missing metadata (graceful fallback).

### Related

- Reference runner implementing this mapping in BatBase: `.issueflows/00-tools/cellpy_reference_check.py`
- ife-bat/batbase#1244, ife-bat/batbase#1247, ife-bat/batbase#1249
