# Plan — Issue #86: Simplify batbase/source.py query dispatch and journal mapping

## Goal

Four functions rated C become B or better (≤ 10), without changing what cellpy receives:

| Function | Now | Why it is C |
| --- | --- | --- |
| `BatBaseMetadataSource._rows_for` | C (17) | four query kinds handled inline (`external_id` with its 404 rule, `tag`, `cell_name` with a name / device-name fallback, `test_name`) |
| `BatBaseMetadataSource._rows_for_tag` | C (14) | three strategies inline: tag id, name + project (server filter), name across projects (resolve ids, dedupe) |
| `journal_row_to_meta` | C (12) | a sequence of field-by-field `if`s |
| `journal_row_files` | C (11) | one entry's mapping inline in the loop |

## Findings (main 4b1fb5c)

- `tests/test_batbase_source.py` (33 tests) covers it at 96%. cellpy's conformance kit (`check_metadata_source`) runs there when cellpy is installed, as in the dev group.
- **Untested:**
  - `_float` with text or `NaN` (111–114);
  - the lazily built default client (292–294);
  - `external_id` answered with 404, giving `[]` (361);
  - an unsupported query kind, giving `[]` and a debug log (375).
- Several branches run only through combined tests:
  - the `cell_name` fallback to `name` / `device_name`, used only when no `label` matches;
  - the tag-name dedupe across several tags;
  - each `journal_row_files` field.

## Approach

### 1. Tests first: `tests/test_batbase_source_mapping.py` (new)

Committed on its own, cellpy-free with a fake client, so it runs anywhere:
- **Query kinds through `_rows_for`:**
  - `external_id` (digits only; 404 → `[]`; another error raised);
  - `cell_name` (label first; the name / device-name fallback only without a label hit);
  - `test_name`;
  - an unknown kind (`[]`, debug log).
- **Tags:**
  - a numeric tag goes to `cellpy_tag=<id>`;
  - a name with a project goes to `cellpy_tag__name` + `cellpy_tag__project`;
  - a name without a project resolves tag ids by name, and rows are de-duplicated by id in tag order;
  - non-dict rows are dropped.

  The test asserts the exact `get_all` calls.
- **`journal_row_to_meta`:**
  - each number (`mass`, `total_mass`, `area`, `loading`) with text, `NaN`, `0`, negative and good values;
  - the nominal-capacity sources and units;
  - cell-type codes, known and unknown;
  - `comments`, `label`, `test_schedule`, and the cycle mode.
- **`journal_row_files`:**
  - a missing or non-list `files`, entries that are not mappings, and blank URIs;
  - `size` `""` / `0`;
  - `order` missing, giving 0;
  - each text field and the loader rename.
- **The default client** is built once, from the factory or from `BatBaseClient()` (patched).

### 2. Refactor

- **`_rows_for`:** a mapping of query kind → small method (`_rows_for_external_id`, `_rows_for_tag`, `_rows_for_cell_name`, `_rows_for_test_name`); unknown kinds are logged as now.
- **`_rows_for_tag`:** `_dict_rows(rows)` (dicts only), `_tag_ids_named(key)` and `_unique_by_id(row lists)`. The three strategies read as three short branches.
- **`journal_row_to_meta`:**
  - a table for the positive numbers;
  - a table for the plain text fields (`comments` → cell `comment`, `label` → test `cell_name`, `test_schedule` → test `schedule_file_name`);
  - the nominal capacity, cell type and cycle mode stay explicit.
- **`journal_row_files`:** `_file_ref(entry)` for one entry, with the text fields in a table.

## Checks

- No function in `batbase/source.py` above radon B. `source.py` coverage does not drop.
- `tests/test_batbase_source.py` (with the conformance kit) and the new tests pass unchanged.
- ruff, mypy and pytest pass, with 0 warnings. The golden files are unchanged (the source is not in them).

## Open questions

None. No behaviour change.
