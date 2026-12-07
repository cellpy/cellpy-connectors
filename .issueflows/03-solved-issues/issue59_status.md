# Status — Issue #59: `batbase extract` without `--instrument` should exit 2

- [x] Done

Plan accepted. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #59`).

## What's done

- `batbase_extract` (`cellpy_connectors/batbase/cli.py`):
  - the raw-file `--instrument` check now runs before the load `try`, next to the `file not found` check, and exits 2 with only its message;
  - the `try` keeps just the load and the extraction;
  - the #46 comment that pointed at the bug is removed.
- New `tests/test_batbase_extract_cli.py` (6 tests):
  - raw without `--instrument` → exit 2, exactly one line (it failed on the old code);
  - missing file → exit 2;
  - load failure → exit 1 `OSError: …`;
  - `ReadingNamesError` → exit 1 with its message;
  - a `.cellpy` file (any case) needs no instrument and prints its JSON.

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean.
- `uv run pytest`: 423 passed, 3 skipped (was 417; +6).
- `--help` of all 9 commands identical.
- No other `typer.Exit` inside a broad `except` in `batbase/cli.py` or `cli.py`.

## Remaining work

- None for #59.
