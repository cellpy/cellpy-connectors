# Issue #18 status

- [x] Done

## What's done

- `read --files` takes a JSON object of test id → local `.cellpy` path, in file order, and does not call BatBase or apply the path map.
- That mode prints BatBase's row-oriented JSON: integer `test_id`, string `columns`, `units`, list-of-lists `rows`, UTC `mtime`. `NaN` and `inf` are null. `cycle` is first when requested.
- `--columns` accepts the summary vocabulary and raw cellpy names. Missing names, missing mass/area, and a missing retention reference stay `ok: true` with nulls and a warning.
- Usage errors exit 2 before any load. One bad file exits 1 after a line for every key.
- `--file` and test ids keep the column-oriented JSON.
- Docs: README, `batbase-results.md`, `this-project.md`, test registry.
- Offline `uv run pytest`: 134 passed, 18 skipped. The pec integration test skips here (cellpy is not installed in this worktree). The optional ~50-file timing note was not run.

## Remaining work

- None.
