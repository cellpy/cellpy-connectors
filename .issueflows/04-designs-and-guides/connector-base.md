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
| Registry | entry-point group `cellpy_connectors.connectors` → `ConnectorSpec`; shipped connectors use it too (`batbase = cellpy_connectors.batbase:SPEC`); loaded lazily, once (#49) |
| Bad plugin | failed import, not a spec, name ≠ `spec.name`, reserved name (`ping`, `configure`), duplicate, or failing CLI factory → skipped with `RuntimeWarning` |
| Connector CLI | optional `ConnectorSpec.cli` factory, mounted as `cellpy connectors <name>` by `cli.build_app()` |
| Auth hook | `ApiClientBase.auth_headers()`, `refresh_auth()` (one retry after 401), `raise_for_status()` (connector messages) |
| URL scope | requests outside `base_url` are refused, so auth headers never go to another host |
| Env vars | `CELLPY_<NAME>_…` per connector |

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
