# Status — Issue #49: Connector extension point

- [x] Done

Plan accepted (same-origin check: yes; BatBase CLI in `batbase_cli.py`: yes). Implemented and closed via `/iflow-close` (PR to `main`, `Closes #49`).

## What's done

- **Errors:** `ConnectorError(..., status_code=)`; set for every HTTP answer, `None` for network failures.
- **Client base:** hooks `auth_headers()`, `refresh_auth()` (one retry after 401), public `raise_for_status(response, method, url)`; `url_for()` refuses URLs outside `base_url` (no auth headers to other hosts).
- **BatBase client:** uses the hooks; its own `_request` removed; same error messages (now with `status_code`); no import-time `register(SPEC)`; `SPEC.cli` is a lazy factory.
- **Registry:** entry-point group `cellpy_connectors.connectors`, loaded lazily once; `specs()`, `reload()`; bad plugins (import error, not a spec, name mismatch, reserved `ping`/`configure`, duplicate) skipped with `RuntimeWarning`.
- **CLI:** BatBase commands moved verbatim to `batbase_cli.py` (only planned edits: `build_app()`, merged duplicate `except`); `cli.build_app()` mounts every spec's CLI, a failing factory is skipped with a warning; `_load_builtin_connectors()` removed.
- **Processing / source:** `process_test` catches `ConnectorAuthError`; 404 detected by `status_code`.
- **pyproject:** `[project.entry-points."cellpy_connectors.connectors"] batbase = "cellpy_connectors.batbase:SPEC"`.
- **Tests:** `tests/test_connector_plugins.py` (dummy connector from the test module only → `configure dummy` + `dummy hello`; bad entry points; failing CLI factory; batbase declared), 9 new hook/URL tests in `test_client.py`; patch targets `cli._client` → `batbase_cli._client`; 404 fake carries `status_code`.
- **Docs:** README "Adding a connector"; `connector-base.md` (decision rows + alternatives); `this-project.md`, `batbase-client.md` registry lines.
- **Toolbox:** `.issueflows/00-tools/cli_help_snapshot.py` (+ index row) for before/after CLI comparisons.

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean (16 files).
- `uv run pytest`: 302 passed, 3 skipped (was 282; +20 new); warning count unchanged (75).
- `--help` of all 9 commands byte-identical to the baseline taken before the change.
- Moved CLI block diffed against the old `cli.py`: only the planned edits.

## Remaining work

- None for #49. Next in the connector order: #45 → #43 → #44 → #46 (#47 independent).
