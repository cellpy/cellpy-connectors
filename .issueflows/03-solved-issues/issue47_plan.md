# Plan — Issue #47: Test the BatBase MCP tools; bound the rate limiter (yolo)

## Goal

Cover the 15 BatBase MCP tools, `__main__.py` and the rate limiter with offline tests, and replace the unbounded module-level `_RATE` dict with a small thread-safe `RateLimiter` that forgets idle tokens. MCP clients see no change.

## Approach

- **Rate limiter** (`batbase/mcp/session.py`):
  - `RateLimiter(limit=60, window=60.0, clock=time.monotonic)` keeps one fixed window per token (hashed key, `"anon"` without a token).
  - A `threading.Lock` guards it, and each `check` first drops buckets whose window has ended. Memory is therefore bounded by the tokens seen in the last window.
  - Same behaviour and message as today: `Rate limit exceeded (60/min). Wait and retry.`
  - `check_rate_limit(token)` delegates to a module `_LIMITER`. `_RATE` goes; the two tests that cleared it get a fresh limiter instead.
- **Tool tests** (`tests/test_batbase_mcp_tools.py`):
  - `build_server()`, then each registered tool's function (`get_tool(name).fn`) called with `ctx=None`. `ctx.headers` raises outside a real request; `_headers(None)` is the supported path.
  - `client_for` is patched to return a fake client that answers by endpoint (DRF pages, single rows, `ConnectorError` with a `status_code`).
  - Cases:
    - every tool: a list page or a single object;
    - `page_size` clamping (> 50 and < 1);
    - the untrusted-data tag on the get tools;
    - a `ConnectorError` / `McpAuthError` becomes a `ToolError` with the capped message (the issue says `{"error": …}`; since #53 / #51 it is an MCP error, `isError: true`);
    - `bb_cellpy_status` (no args, runs API error, detail fallback);
    - `bb_summary_preview` (data slice, poll then data, still pending, non-list payload; `time.sleep` patched);
    - `bb_search` (unknown entity).
- **`__main__` tests:** env defaults (`BATBASE_MCP_HOST/PORT/PATH`), options win, `-v` logging, and the missing-`mcp` path returning 1. `build_server` is patched to a fake whose `run_streamable_http_async` records its keywords.
- **Coverage:** measured with a temporary `uv run --with coverage`; no new dependency. Targets: `tools.py` ≥ 80 %, `batbase/mcp/` ≥ 85 %.

## Files to touch

- `cellpy_connectors/batbase/mcp/session.py` (`RateLimiter`); `cellpy_connectors/batbase_mcp/session.py` re-export adds `RateLimiter`.
- `tests/test_batbase_mcp.py` (two rate-limiter tests use the limiter); new `tests/test_batbase_mcp_tools.py`.
- `.issueflows/04-designs-and-guides/batbase-user-mcp.md` (rate-limiter line).

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass.
- Coverage targets as above, recorded in the status file.
