# Connector base

**Issues:** cellpy-connectors#3 (base), #49 (extension point)

## Context

Several API connectors will live in this package. Credential storage, HTTP
session policy, and `configure` should exist once. BatBase (#1) is the first
consumer and must not reimplement them.

## Decision

| Rule | Value |
| --- | --- |
| Secret precedence | explicit argument → environment variable → OS keyring |
| Secret type | pydantic `SecretStr` (not imported from cellpy) |
| Config files | never |
| CLI | `cellpy connectors configure <name>` on the existing Typer `app` |
| Console script | none (the cellpy plugin hook is already on master; #4) |
| `cellpy.metadata_sources` | not declared here; #2 registers the adapter |
| HTTP | `requests` session, timeout 10s |
| Retry | 3 attempts, backoff 0.5, statuses 429/500/502/503/504, methods GET/HEAD/OPTIONS |
| 401/403 | `ConnectorAuthError` (with `status_code`) |
| Missing secret | `ConnectorCredentialsError` |
| Other HTTP / network | `ConnectorError`; `status_code` set when the server answered |
| Registry | entry-point group `cellpy_connectors.connectors` → `ConnectorSpec`; shipped connectors use it too (`batbase = cellpy_connectors.batbase.client:SPEC`); loaded lazily, once (#49) |
| Bad plugin | failed import, not a spec, name ≠ `spec.name`, reserved name (`ping`, `configure`), duplicate, or failing CLI factory → skipped with `RuntimeWarning` |
| Connector CLI | optional `ConnectorSpec.cli` factory, mounted as `cellpy connectors <name>` by `cli.build_app()` |
| CLI layout (#71) | A connector's commands and their Typer options live in its `cli.py`; each command's work is a plan (option checks, usage errors exit 2) and a runner (loop, output, failures exit 1) in `cli_<command>.py`, with shared helpers in `cli_common.py` (BatBase: `cli_process`, `cli_extract`, `cli_read`). Patchable seams (`_client`, `_backend`) stay in `cli.py` and are passed to the runners; heavy imports stay inside functions so the CLI imports without cellpy. Output and errors are pinned in `tests/test_batbase_cli_output.py` |
| Auth hook | `ApiClientBase.auth_headers()`, `refresh_auth()` (one retry after 401), `raise_for_status()` (connector messages) |
| URL scope | requests outside `base_url` are refused, so auth headers never go to another host |
| Env vars | `CELLPY_<NAME>_…` per connector |
| Layers | core at the top level; `processing/` connector-neutral, never imports `batbase/` (or the old BatBase paths); one subpackage per connector, `batbase/` for BatBase. Dependencies point one way: connector → processing → core (#45) |
| Processing | `processing.pipeline.process_test(source, backend, test_id, *, target, extract, settings)`: a connector implements `ProcessingSource` (`describe_test` → `TestJob`, `readings_payload`, `post_readings`); cellpy calls go through `CellpyBackend` (`DefaultCellpyBackend`). One error boundary (`_attempt`): `ConnectorAuthError` raised, everything else is the test's `error` (#44) |
| Settings (#46) | One settings module per owner reads the environment: `processing/settings.py` (`CELLPY_CONNECTORS_*`, `ProcessingSettings`) and each connector's own (`batbase/settings.py`, `BatBaseSettings`). A new connector uses the prefix `CELLPY_<NAME>_` and its own settings class. Settings are built at the edge (CLI command, MCP start, public constructors) and passed down. "Off" is one rule (`off` / `none` / `never`; flags also `0` / `false` / `no`); what blank means stays per variable. Secrets stay with `credentials.resolve_secret` (argument → env → keyring) |
| Typing (#63) | mypy `disallow_untyped_defs` for the whole package; ruff `ANN001/201/202/401` on `cellpy_connectors/` (tests exempt). cellpy objects are typed through structural protocols in `processing/cellpy_types.py` (`FrameLike`, `CellLike`, `SupportsSave`, `SupportsAddSoc`, `ReadingLike`), so cellpy stays a lazy import. API JSON is `client.JsonValue` (a documented alias of `Any`); any other `Any` in a signature carries `noqa: ANN401` with its reason. `pandas-stubs` not used: the code never imports pandas |
| Payload types | frozen dataclasses (not pydantic) for structured results and inputs, each with `as_dict()` when it is printed; JSON contracts pinned as text, not as dicts (#43) |
| Private names | a name used by another module is public in the module that owns it; no `from … import _name` inside the package (#45) |
| Old paths | `batbase_results`, `batbase_source`, `batbase_cli`, `reading_names`, `batbase_mcp` re-export the public names (and `batbase_results._meta`, used by the BatBase repo's `cellpy_reference_check.py`). Deprecated in 0.3 (#64): importing one warns (`_deprecated.warn_moved`), and they are removed in 0.4.0. Only `tests/test_old_import_paths.py` imports them; `tests/test_layers.py` checks that no package module does |

Headless machines skip `configure` and set environment variables. A missing
keyring backend is "not stored", not a crash, when resolving. Storing still
fails with a message that names the env var.

## Alternatives

- Click group and a fallback console script — written in the original #3
  text, dropped after #4 shipped the Typer plugin on `cellpy.cli_plugins`.
- Declare `cellpy.metadata_sources` with no adapter — rejected; #2 owns that
  entry point.
- Retry POST — rejected; token fetches in #1 must opt in so a failed POST is
  not sent twice by the base.
- Hard-coded list of built-in connectors in `cli.py` (before #49) — replaced:
  external packages could not add one, and every connector edited `cli.py`.
- Register on import (`register(SPEC)` as a module side effect) — replaced by
  the entry point: discovery no longer depends on import order.
- A connector base class or plugin object with methods instead of a data
  spec — not chosen: today a connector contributes credentials and a CLI;
  a frozen dataclass keeps that explicit. Processing reuse comes through a
  protocol (#44), not through the spec.
- A `core/` package for errors, client, credentials, registry (sketched in
  #45) — not chosen: #49 documented these paths as the plugin API, and moving
  them would need four more re-export modules. The top-level modules are the
  core.
- Keep all reading-name code in `batbase/` — not chosen: turning rules into
  `checkup_readings` keywords is cellpy-side work. Only the BatBase JSON
  format and the per-test lookup are BatBase's; `extract_checkup_readings`
  lives in `processing/readings.py` and its rules are processing's input
  (typed in #43; `ReadingRule` and its checks in `processing/reading_rules.py`
  since #74).
- Re-export every old name, private ones included — not chosen: the old
  paths keep the public API plus the one private name used outside this repo.
- BatBase's `--files` row layout used to live in `processing/read.py`
  (`_batbase_table`); #62 moved it to `batbase/formats.py` (`FilesRowsLayout`,
  `files_row_json`) behind `processing.read.TableLayout`. The external-link key
  is `CellMetadata.external_source` (#44). No BatBase layout is left in
  `processing/`.
- `process_test` keeping a BatBase-shaped signature with injectable callables
  (before #44) — replaced: 22 parameters, BatBase calls inside the engine. A
  BatBase compatibility wrapper was not kept; its only callers were tests, the
  CLI, one tool and the README.
- Two-method source (`describe_test`, `post_readings`) — not chosen: the
  readings payload is the connector's format and a dry run needs it without
  posting, so the source also has `readings_payload`.
