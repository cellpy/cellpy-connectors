# BatBase User MCP v0

**Context:** Scientist-facing MCP over BatBase REST (design store doc
`batbase-mcp-servers-design.md` phase C). Staging/prod memory is tight; MCP
must not share the web process or import cellpy.

**Decision:** Ship as `cellpy_connectors.batbase.mcp` (old path `batbase_mcp` re-exports; #45) optional `[mcp]` extra +
`batbase-mcp` console script. Streamable HTTP (`stateless_http`,
`json_response`). Auth = request Bearer or env token / client-credentials via
`BatBaseClient`. Sibling process for gunicorn, mod_wsgi, and Docker (see
`docs/batbase-mcp.md`).

**Alternatives rejected:** mount inside WSGI; extend cellpy-mcp; combined
ops+user server; OAuth 2.1 discovery (deferred to v1).
