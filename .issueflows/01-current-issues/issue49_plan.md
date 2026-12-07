# Plan — Issue #49: Connector extension point

Branch: `claude/upbeat-pascal-3zjl8e` (restarted from `main` after #48 merged).

## Goal

A connector other than BatBase can be added — in this package or in a separate one — by declaring one entry point, without editing shared files. The shared base also covers token auth and HTTP status, so the next connector does not copy BatBase code. No change to BatBase behaviour or CLI output.

## Constraints

- `cellpy connectors batbase …` help text, output and exit codes stay byte-identical (BatBase's worker parses them).
- `cellpy_connectors.cli:app` stays the `cellpy.cli_plugins` entry point; cellpy imports it, so sub-apps must be mounted when `cli` is imported.
- `cellpy` remains optional; importing `registry` must not import Typer or a connector.
- Modules stay where they are; the package layout is #45. Processing protocol is #44.
- Tests may change patch targets that move (e.g. `cli._client` → the BatBase CLI module).

### Prior art

- `registry.py` (`ConnectorSpec`, `register`, `unregister`, `get`, `names`) — **extend**, keep `register`/`unregister` for tests.
- `cli._load_builtin_connectors()` + `register(SPEC)` at import in `batbase.py` — **replace** by entry-point discovery.
- Entry points already used for `cellpy.cli_plugins` and `cellpy.metadata_sources` (`pyproject.toml`); tests read them with `importlib.metadata.entry_points` (`test_cli.py`, `test_batbase_source.py`) — **mirror** that style.
- `ApiClientBase.request` + `_raise_for_status` (`client.py`) vs `BatBaseClient._request` (`batbase.py:224`) — **merge** into one request path with hooks.
- `batbase_source._is_not_found` (message match) — **migrate** to `status_code`.
- `00-tools/`: nothing relevant. No graph.

## Approach

1. **Errors** (`errors.py`): `ConnectorError(message, *, status_code: int | None = None)` stores `status_code`; subclasses inherit it.

2. **Client base** (`client.py`): one request path with three overridable hooks.
   - `auth_headers() -> dict[str, str]` (default `{}`), merged into each request's headers.
   - `refresh_auth() -> bool` (default `False`): on a 401, if it returns `True`, the request is sent once more.
   - `raise_for_status(response, method, url)` (public method replacing the module function `_raise_for_status`): sets `status_code`, 401/403 → `ConnectorAuthError`, others → `ConnectorError`. Subclasses override it for their own messages.
   - URL join: keep `urljoin`, but refuse a resulting URL outside `base_url` with `ConnectorError`, so auth headers are never sent to another host (today BatBase concatenates, which never leaves the host; the base used plain `urljoin`).

3. **BatBase client** (`batbase.py`): drop `_request`; implement `auth_headers()` (bearer unless anonymous), `refresh_auth()` (invalidate token, return `True` unless anonymous or static token), and override `raise_for_status` to raise `BatBaseAuthError` with today's exact messages (incl. the anonymous hint). `fetch_token` uses `self.raise_for_status`. Remove the import-time `register(SPEC)`.

4. **Registry** (`registry.py`):
   - `ConnectorSpec` gains `cli: Callable[[], typer.Typer] | None = None` (Typer imported only under `TYPE_CHECKING`).
   - Entry-point group `cellpy_connectors.connectors`; each entry point resolves to a `ConnectorSpec`. Loaded once, lazily, on first `get` / `names` / `specs`.
   - Skipped with a `RuntimeWarning` (not a crash): an entry point that fails to import, does not give a `ConnectorSpec`, has a name different from `spec.name`, uses a reserved name (`ping`, `configure`), or repeats a name already loaded.
   - `register` / `unregister` unchanged for tests; a `reload()` (or `_reset()`) helper for tests that fake entry points.

5. **CLI** (`cli.py` → new `batbase_cli.py`):
   - Move `batbase_app` and its commands (`check`, `get`, `process`, `extract`, `read`) plus helpers (`_client`, `_parse_params`, `_reading_options_from_cli`, options) to `cellpy_connectors/batbase_cli.py` unchanged; it exposes `build_app() -> typer.Typer`.
   - `cli.py` keeps `ping` and `configure`, and gets `build_app()`, which mounts every registered spec with a `cli` as `cellpy connectors <name>`; `app = build_app()` at import.
   - `configure` drops `_load_builtin_connectors()` and uses the registry.
   - The BatBase CLI catches `ConnectorError` once where it now catches `BatBaseAuthError` and `ConnectorError` separately with the same handling.

6. **Wiring** (`pyproject.toml`): `[project.entry-points."cellpy_connectors.connectors"] batbase = "cellpy_connectors.batbase:SPEC"`, with `SPEC` gaining `cli=batbase_cli.build_app` (imported lazily inside a small factory so `batbase` does not import Typer).

7. **Processing / source**: `batbase_results.process_test` catches `ConnectorAuthError` instead of `BatBaseAuthError` (same behaviour: BatBase raises the subclass). `batbase_source._is_not_found` → `exc.status_code == 404`.

8. **Docs**: README "Adding a connector" (spec, entry point, credentials, CLI factory, `cellpy.metadata_sources` for metadata, `CELLPY_<NAME>_` env prefix); `connector-base.md` decision rows for discovery, spec CLI, hooks and `status_code` (alternatives: hard-coded list; import-time register; plugin classes instead of a spec); `this-project.md` "Add new connectors there" line updated.

## Files to touch

- `cellpy_connectors/errors.py` — `status_code`.
- `cellpy_connectors/client.py` — hooks, `raise_for_status` method, same-origin check.
- `cellpy_connectors/batbase.py` — hooks instead of `_request`; no import-time register; `SPEC.cli`.
- `cellpy_connectors/registry.py` — entry-point discovery, `cli` field, warnings.
- `cellpy_connectors/cli.py` — `build_app()`, mount from registry; BatBase commands removed.
- `cellpy_connectors/batbase_cli.py` — new; BatBase commands moved verbatim.
- `cellpy_connectors/batbase_results.py`, `batbase_source.py` — catch / 404 by status.
- `pyproject.toml` — new entry-point group.
- Tests: `test_cli.py` (dummy connector, broken entry point, reserved/duplicate names), `test_client.py` (hooks, `status_code`, same-origin), `test_batbase.py` / `test_batbase_read.py` / `test_batbase_results.py` / `test_reading_names.py` (patch targets), `test_batbase_source.py` (fake 404 with `status_code`).
- `README.md`, `.issueflows/04-designs-and-guides/connector-base.md`, `this-project.md`.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest` (baseline 282 passed, 3 skipped).
- New tests:
  - **Dummy connector** defined in the test module, registered through a faked `entry_points`; `build_app()` gives working `configure <dummy>` and `<dummy> hello` — no file in `cellpy_connectors/` edited.
  - Broken / wrong-type / reserved / duplicate entry point → `RuntimeWarning`, the rest of the CLI works.
  - `ApiClientBase` with hooks: header sent, 401 → refresh → one retry, then `ConnectorAuthError`; `status_code` on 404/500; URL outside `base_url` refused.
  - Installed metadata declares `batbase` in `cellpy_connectors.connectors`.
- CLI output unchanged: compare `--help` of `cellpy connectors` and each `batbase` command, plus the existing CLI tests' output, before and after.

## Open questions

1. **Same-origin check (step 2)** is a small new behaviour: a path or pagination `next` URL that leaves `base_url` raises `ConnectorError` instead of being requested. Recommended for token safety. OK?
2. **BatBase CLI module name**: `batbase_cli.py` now; #45 moves it into `batbase/`. OK?
