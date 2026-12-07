# Plan — Issue #65: Clean up the test warnings

## Goal

`uv run pytest` prints 0 warnings. Warnings this package causes in its tests are fixed; warnings cellpy raises on our fixtures are filtered precisely (message + category + module), each with a reason; nothing is ignored by category alone.

## Constraints

- No blanket `ignore::UserWarning`; a new warning from `cellpy_connectors` code must still show.
- No change to package code or to what any test asserts (except the warning itself becoming an explicit expectation).

### Prior art

- `pyproject.toml` `[tool.pytest.ini_options]` has no `filterwarnings` yet.
- `cellpy_connectors.processing.soc.reanchor_supported()` tells whether the installed cellpy re-anchors (used by the SoC tests).

## What the 76 warnings are (`pytest -W always -rw`, `main` 83f878e)

| Count | Source | Warning | Tests |
| --- | --- | --- | --- |
| 71 | `cellpy/readers/instruments/pec_csv.py:504` | `UserWarning: raw limits have not been subject for testing yet` | every PEC load (streaming 63, cell metadata 7, read 1) |
| 1 | `cellpy/readers/instruments/arbin_res.py:148` | `ImportWarning: COULD NOT LOAD DBLOADER!` | first import of cellpy's Arbin loader |
| 2 | `cellpy/utils/rpt.py` | `RPT 'c20_any_temp' matched no blocks on …` | `test_cell_metadata.py::test_commercial_metadata_fixes_ce_and_c_rate_single_file` / `…_cell_level` |
| 2 | `cellpy/utils/rpt.py` | `RPT rate match … has no finite step c_rate …`, `RPT 'c20_any_temp' matched no blocks on Test25195` | `test_streaming_ingest.py::test_create_adds_soc_columns_and_leaves_the_rest` |

## Approach

1. **Filter what cellpy says about every load**, in `pyproject.toml`, each with a comment:
   - `ignore:raw limits have not been subject for testing yet:UserWarning:cellpy.readers.instruments.pec_csv`. cellpy's PEC loader says this on every file; it is about cellpy's own test status, not our data.
   - `ignore:COULD NOT LOAD DBLOADER!:ImportWarning:cellpy.readers.instruments.arbin_res`. The optional Arbin database driver is not installed and not needed; our fixtures are PEC.
2. **Fix what our tests cause:**
   - The two commercial-metadata tests check CE / C-rate / metadata, not state of charge. They set `CELLPY_CONNECTORS_SOC_REANCHOR=off`, so cellpy no longer searches the fixtures for a C/20 reference test they do not contain.
   - `test_create_adds_soc_columns_and_leaves_the_rest` *does* test the default `rpt` re-anchoring on raws without a C/20 checkup. There the warning is the expected outcome, so it becomes explicit: `pytest.warns(UserWarning, match="matched no blocks")` when `reanchor_supported()`, otherwise no expectation, since a cellpy without re-anchoring does not warn.
3. **Guard:** `error::DeprecationWarning:cellpy_connectors(\..*)?`. A deprecation raised by this package's own modules fails the tests (it matters for #64, whose compat tests use `pytest.warns`). I'll check that the filter matches submodules and nothing else.

## Files to touch

- `pyproject.toml`: `filterwarnings` with comments.
- `tests/test_cell_metadata.py`: 2 tests, re-anchoring off.
- `tests/test_streaming_ingest.py`: 1 test, explicit `pytest.warns`.

## Test strategy

- `uv run pytest` → 424 passed, 3 skipped, **0 warnings**.
- `uv run pytest -W always` → only filtered ones disappear: the 4 RPT warnings are fixed, not filtered. Check that a `warnings.warn("x", UserWarning)` from package code still shows, and that a `DeprecationWarning` from `cellpy_connectors.processing.settings` errors (both checked in a throwaway run, not committed).
- ruff clean.

## Open questions

- None.
