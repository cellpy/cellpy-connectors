# Plan — Issue #84: Simplify batbase/formats.py worker-input parsing

## Goal

No function in `batbase/formats.py` above radon B (≤ 10), and its MI ≥ 40 (now 29.3, the lowest in the package). Messages, accepted shapes and the golden JSON stay the same.

| Function | Now | Role |
| --- | --- | --- |
| `load_files_map` | C (18) | `read --files` JSON map → `FilesTarget`s |
| `_parse_one_target` | C (14) | one `--cellpy-targets` value → `CellpyTargetSpec` |
| `files_row_json` | C (13) | a `ReadResult` → BatBase's row JSON |
| `raw_files` | C (12) | a test row's raw files, sorted, and their common loader |
| `_files_table` | C (12) | the `--files` table: reference cycle, vocabulary / raw columns, retention |
| `_parse_readings_tests` | C (11) | `readings_tests` in a target |
| `primary_cellpy_uri` | B (10) | the primary `kind=cellpy` file |

## Findings (main 67f2ea4)

- **Coverage is 94%.** Untested messages:
  - `--cellpy-targets is not JSON`;
  - `delta` / `manifest` not a list, or an item without `uri`;
  - `readings_tests` not an object, a non-integer key, or not a list of URIs;
  - a blank target path, a value that is neither a path nor an object, an object without `target`, a target not ending in `.cellpy`;
  - an unknown `mode`; a non-string `existing`;
  - a blank `--files` path.

  The CLI tests cover a few of these through exit 2, with partial text.
- **The same checks are written several times:**
  - "a test-id key": in `--cellpy-targets`, `readings_tests` and `--files`;
  - "a list of non-blank URIs": in `readings_tests` and `raw_uris`;
  - "a path ending in `.cellpy`": the string and object forms of a target;
  - "files of one kind, sorted by `order`": in `raw_files` and `primary_cellpy_uri`.
- **One inconsistency (see Q1):** `--cellpy-targets` and `readings_tests` accept a key only if it matches the ASCII pattern `[0-9]+`, but `--files` uses `str.isdigit()`. That also accepts digits like `"²"`, for which `int()` then raises. The CLI shows that as `invalid literal for int() with base 10: '²'` instead of `--files key '²' is not an integer test id`.

## Approach

### 1. Tests first: `tests/test_batbase_formats.py` (new)

Committed on its own, on today's code. Every message is pinned word for word, and every accepted shape is checked:
- **`parse_cellpy_targets`:**
  - not JSON / not an object / a non-integer key / an id not in TEST_IDS / a duplicate target;
  - the legacy path string (blank, no `.cellpy`, `.CELLPY` accepted, whitespace stripped);
  - the object form: no `target`, a bad `mode` (each valid mode accepted), `existing` (string / blank → `None` / non-string);
  - `delta` / `manifest` as URI strings or stamp objects (not a list, an item without `uri`);
  - `readings_tests` (not an object, a bad key, not a list, a blank URI, whitespace stripped).
- **`read_targets_text`:** a file, stdin (`-`), and an unreadable path.
- **`load_files_map`:** unreadable / not JSON / not an object / a bad key / the legacy path (blank) / the object form (no `path`, `raw_uris` missing / bad / stripped) / file order kept.
- **`raw_files` / `primary_cellpy_uri`:**
  - kind filter, blank URIs, non-dict entries;
  - sort by `order` (missing → 0);
  - the effective loader before the stored one; mixed loaders → error; no loader;
  - primary and non-primary cellpy files.
- **`files_row_json`:** failed / meta / table results, `truncated`, `warnings`.

`_files_table` is covered by `read_contract.txt` and `test_batbase_read.py`. A focused test is added only if a branch is left uncovered.

### 2. Refactor

- **Shared validators:**
  - `_test_id(key, message)`: ASCII digits, else `ValueError(message)`;
  - `_uri_list(value, message)`: a list of non-blank strings, stripped;
  - `_cellpy_target(path, test_id)`: non-blank and ending in `.cellpy`.

  Each caller passes its own message, so every message is unchanged.
- **`_parse_one_target`:** the string form → `_cellpy_target`; the object form → `_target_object(test_id, value)`.
- **`load_files_map`:** `_read_json_object(spec)` for reading, decoding and the object check, then `_files_target(key, value)` per entry.
- **`raw_files` / `primary_cellpy_uri`:** a shared `_files_of_kind(test_row, kind, *, primary=False)`.
- **`files_row_json`:** `_table_payload(result)` for the column / units / rows part.
- **`_files_table`:** `_retention_inputs(frame, what, width, retention_ref)` and `_column(cell, frame, what, name, cycles, width)`.

## Checks

- No function in `formats.py` above radon B, and MI ≥ 40.
- The new tests pass before and after (except the Q1 row, if accepted). `read_contract.txt` / `json_contract.txt` are unchanged, and `--help` is unchanged.
- ruff, mypy and pytest pass, with 0 warnings.

## Open questions

1. **`--files` keys: use the same ASCII-digit rule as `--cellpy-targets` (recommended)?** A key like `"²"` would then get the normal message (`--files key '²' is not an integer test id`) instead of Python's `int()` error. Keys of ASCII digits, which BatBase sends, behave exactly as before. The alternative is to keep `isdigit()` and pin the current behaviour.
