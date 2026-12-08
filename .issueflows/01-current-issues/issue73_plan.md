# Plan — Issue #73: Test processing/frames.py (json_scalar and friends)

## Goal

`processing/frames.py` turns cellpy, pandas and numpy values into the JSON users get from `read` (and the `meta_json` / `--files` rows). Its coverage goes from 69% to ≥ 95%, with table-driven tests that state, per value type, what JSON comes out.

## What a probe found (main 2bde288, numpy / pandas from the dev group)

| Value | `json_scalar` today | Problem |
| --- | --- | --- |
| `np.bool_(True)` | `1.0` | a bool becomes a float |
| `np.uint8(3)` (any unsigned) | `3.0` | `type(value).__name__.startswith("int")` misses `uint*` |
| `pd.NA` | raises `TypeError: boolean value of NA is ambiguous` | `is_missing` returns `NA != NA` (= `NA`), and `if` on it raises. `positive_attr` has the same path |
| `np.str_("x")` | `np.str_('x')` | harmless (a `str` subclass), but not a plain `str` |
| `pd.Timedelta(90 s)` / `np.timedelta64(90, "s")` | `'P0DT0H1M30S'` / `'90 seconds'` | inconsistent, but no current output has timedeltas |
| `int`, `float` NaN / inf, `np.int64`, `np.float32` NaN / inf, `pd.Timestamp` naive / UTC (`…Z`) / `+01:00`, `pd.NaT`, `np.datetime64`, `date`, `Decimal`, `complex`, `object()` | as expected (`None` for missing and non-finite, ISO text, `str()` fallback) | — |

`is_missing` on an object whose `!=` raises returns `False`, as intended.

## Approach

### 1. Tests first: `tests/test_frames.py` (new)

- **`json_scalar`:** one parametrized table, `(value, expected)` with type-exact checks (`True` is not `1.0`). It covers the rows above. numpy / pandas rows use `pytest.importorskip`; both are in the dev group, so CI runs them.
- **`is_missing`:** `None`, NaN, `NaT`, `pd.NA`, a normal value, and an object whose comparison raises.
- **The frame helpers** (`has_column`, `column_values`, `cycle_numbers` / `cycle_source` for summary and steps, the index fallback, no index), **`cell_unit`** (each kind, missing units, missing specific) and **`positive_attr`** (on the cell or on `cell.data`, `None` / NaN skipped, a non-number, zero), using `SimpleNamespace` fakes.

The tests first pin today's behaviour. The three bug rows are then written with the fixed result (step 2).

### 2. Fix the three bugs (see Q1)

- **`is_missing`:** a comparison that raises still means "not missing". A comparison result that is not a plain bool (`pd.NA`) means missing.
- **`json_scalar`:** numpy scalars are mapped by `dtype.kind`: `b` → `bool`, `i` / `u` → `int`, `f` → `float` (finite or `None`), `U` → `str`. This replaces the type-name test, and the function stays at radon B or better (now C, 12).
- **Timedeltas, `bytes` and `complex`** keep their current `str()` output (see Q2). The tests pin them, so a later change is deliberate.

### 3. Checks

- `frames.py` coverage ≥ 95%.
- The golden files `json_contract.txt` and `read_contract.txt` are unchanged. I'll check that no golden value is a numpy bool or unsigned int; the probe suggests none is.
- `--help` is unchanged. ruff, mypy and pytest pass, with 0 warnings.
- The changelog trailer names the JSON fix: numpy bools, unsigned integers, and `pd.NA` in `read` output.

## Files

- New: `tests/test_frames.py`.
- `cellpy_connectors/processing/frames.py` (`is_missing`, `json_scalar`).
- `.issueflows/04-designs-and-guides/test-registry.md`: rows for the new tests.

## Open questions

1. **Fix the three bugs (recommended)**, or only pin today's behaviour in tests and file them separately? Fixing changes `read` JSON only for numpy bool / unsigned columns (`1.0` → `true`, `3.0` → `3`) and for `pd.NA` (a crash → `null`). These are corrections, not format changes.
2. **Timedeltas: leave as is (recommended).** No current output contains them. Alternative: make both ISO-8601 durations now.
