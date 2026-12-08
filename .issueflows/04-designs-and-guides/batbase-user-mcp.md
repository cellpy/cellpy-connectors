# BatBase User MCP v0

**Context:** Scientist-facing MCP over BatBase REST (design store doc
`batbase-mcp-servers-design.md` phase C). Staging/prod memory is tight; MCP
must not share the web process or import cellpy.

**Decision:** Ship as `cellpy_connectors.batbase.mcp` (old path `batbase_mcp` removed in 0.4.0, #75; audit logger `cellpy_connectors.batbase.mcp`) optional `[mcp]` extra +
`batbase-mcp` console script. Streamable HTTP (`stateless_http`,
`json_response`). Auth = request Bearer or env token / client-credentials via
`BatBaseClient`. Sibling process for gunicorn, mod_wsgi, and Docker (see
`docs/batbase-mcp.md`).

**Rate limit (#47):** `session.RateLimiter`, 60 calls per minute per token
(hashed; calls without a token share one budget), fixed windows. Thread-safe;
each check drops buckets whose window has ended, so memory is bounded by the
tokens seen in the last minute. Over budget → `McpAuthError` → MCP tool error.
Tools and the entry point are covered by `tests/test_batbase_mcp_tools.py`
(called as registered functions with `ctx=None`; `client_for` faked).

**Module layout (#55):** `tools.register()` calls one `register_*` per area, in
the order clients list the tools: `tools_projects`, `tools_tests`,
`tools_materials`, `tools_data`, `tools_search`. Each tool has its own
`_add_<tool>(server)` function (keeps every function small); shared helpers
(annotations, untrusted-text tag, paging, `run_tool` error handling) are in
`common`. `tests/test_mcp_tool_snapshot.py` pins names, schemas and order.

**Alternatives rejected:** mount inside WSGI; extend cellpy-mcp; combined
ops+user server; OAuth 2.1 discovery (deferred to v1).
