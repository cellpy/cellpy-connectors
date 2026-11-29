# Plan: #18 `read --files` for the BatBase worker

## Goal

Accept the argv and JSON shape BatBase stage 6 already calls, without
changing `--file` or test-id output.

## Decisions

- Row-oriented JSON only when `--files` is set.
- `--columns` accepts the existing summary vocabulary and any other cellpy
  column name. `--series` stays on `--file` / test ids and is rejected with
  `--files`.
- `cycle` is placed first when it is requested. No `--columns`: summary uses
  the five default series; steps returns every step column.
- No default row cap on `--files`. `--max-rows` still caps when passed.
  `--file` and test ids still default to 10000.
- Usage errors exit 2 before any load. A bad file is one `ok: false` line;
  the other keys still print; exit 1.
- `--files` does not build a client and does not apply the path map.
- cellpy v9 still loads the whole file. Partial loads stay out of scope.
- No version bump: the package is still 0.1.0 and the issue has no `publish`
  label. #16 landed the same way.

## Files

- `cellpy_connectors/batbase_results.py` — `load_files_map`, `parse_files_columns`, row layout.
- `cellpy_connectors/cli.py` — `--files`.
- `tests/test_batbase_read.py` — offline contract, plus the existing pec integration when cellpy is installed.
- `README.md`, `batbase-results.md`, `this-project.md`, `test-registry.md`.
