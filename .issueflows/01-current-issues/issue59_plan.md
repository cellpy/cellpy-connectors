# Plan — Issue #59: `batbase extract` without `--instrument` should exit 2

## Goal

A raw file without `--instrument` is a usage error: exit 2, and only `--instrument is required for raw files` on stderr. Today it exits 1 and prints a stray `Exit: ` line.

## Constraints

- No other change to `extract`'s output.
- `ReadingNamesError` still exits 1 with its message; any other load / extract failure still exits 1 with `Type: message`.

### Prior art

- The same command's `file not found` and several-test-ids checks already run before the `try` and exit 2 (`cellpy_connectors/batbase/cli.py`, `batbase_extract`). The fix moves the instrument check to join them.
- A grep for `Exit(` inside a broad `except` (`batbase/cli.py`, `cli.py`) finds only this case. `cli.py:86` is the connector-factory guard and raises no `Exit`.

## Approach

- In `batbase_extract`, compute `is_cellpy = path.suffix.lower() == ".cellpy" or path.name.endswith(".cellpy")` once. Check `if not is_cellpy and not instrument:` → message + `typer.Exit(code=2)` **before** the `try`, after the `file not found` check.
- The `try` keeps only the load and extract. Its `except Exception` comment loses the `(also catches the Exit(2) above; #46 notes)` part.
- Side effect, intended: without cellpy installed *and* without `--instrument`, the user now gets the usage error first, not `ModuleNotFoundError`, because the check runs before `import cellpy`.

## Files to touch

- `cellpy_connectors/batbase/cli.py` (`batbase_extract`).
- New `tests/test_batbase_extract_cli.py`:
  - **the bug:** a raw file without `--instrument` → exit 2, and the output is exactly the one message line. It needs no cellpy;
  - **the other error paths are unchanged:** a missing file → exit 2 `file not found: …`; a load failure → exit 1 `Type: message`, with `default_open_built` patched to raise; a `ReadingNamesError` from extraction → exit 1 with its message, with `extract_checkup_readings` patched.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass. The new tests fail on today's code for the first case, and pass for the rest.
- `cli_help_snapshot.py`: `--help` unchanged.

## Open questions

- None. Moving the check before the `try`, rather than adding `except typer.Exit: raise`, matches how the command's other usage errors work, and keeps the `try` limited to the load and extract.
