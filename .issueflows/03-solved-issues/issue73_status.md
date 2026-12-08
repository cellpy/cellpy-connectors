# Status — Issue #73: Test processing/frames.py (json_scalar and friends)

- [x] Done

Plan accepted with its recommendations: fix the three bugs the probe found; leave timedeltas as they are, pinned by tests. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #73`).

## What's done

- **`tests/test_frames.py` (new, 54 tests):**
  - table-driven `json_scalar` rows for Python, numpy and pandas values, with type-exact checks;
  - `is_missing`, `has_column` / `column_values`, `cycle_numbers` / `cycle_source` (summary, steps, index fallback), `cell_unit` and `positive_attr`, using small fakes;
  - numpy and pandas rows use `importorskip`.
- **Fixes in `processing/frames.py`:**
  - `np.bool_` → `true` / `false` (was `1.0` / `0.0`);
  - unsigned numpy ints → `int` (was a float);
  - `pd.NA` → `null` (was a `TypeError` in `is_missing`, in `json_scalar` and in `positive_attr`);
  - `np.float64` / `np.str_` → plain `float` / `str`.
  - numpy scalars are now told apart by `dtype.kind`. ISO time text moved into `_iso_text`.
  - Complexity: `json_scalar` C (12) → B (10).
- **Pinned as is:** timedeltas (`pd.Timedelta` → ISO duration, `np.timedelta64` → `"90 seconds"`), `bytes`, `complex`.
- **Test registry:** rows for the new tests.

## Verification

- `processing/frames.py` coverage: 69% → **100%**.
- `uv run pytest`: 505 passed, 3 skipped, **0 warnings** (451 before, plus 54 new).
- ruff and mypy are clean. `json_contract.txt` and `read_contract.txt` are unchanged, and `--help` is identical.

## Remaining work

- None for #73. Open from the re-score: #71 (CLI), #72 (zip helper), #74 (readings / parsers), #75 (0.4.0 removal).
