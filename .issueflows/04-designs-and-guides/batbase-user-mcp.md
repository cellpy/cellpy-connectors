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

**Agent experience (#112, 0.5.0):** BatBase epic #1427 chose to extend this
server instead of a new package; scientists install it from PyPI with `uvx`.
Added: `--stdio` transport (desktop/CLI clients; logs to stderr); server
`instructions` (record chain, start tools, rules); `bb_lookup` over BatBase
`/api/lookup/`; filters matching BatBase's (`bb_find_cells` status / cell type /
campaign, `bb_list_tests` cell / project / batch); `bb_whoami` via `/api/me/`
with a fallback for older BatBase. Guides come from BatBase's `/llms.txt` and
`/help/<slug>.md` (module `guides`, no MCP imports, index cached per host for
10 min) and are offered three ways because client support differs: tools
`bb_search_guides` / `bb_get_guide` (all clients), resources
`batbase://llms.txt` / `batbase://guides/{slug}`, and the Skills extension
(`io.modelcontextprotocol/skills`, `skills/list` + `skills/get`, one
`batbase-<slug>` skill per guide, `resources: "dynamic"` because content is
per host). Rejected: bundling guide text in the package (would drift from the
BatBase version the user talks to). `tests/test_batbase_mcp_stdio.py` starts
the real server over stdio against a stub BatBase.

**Draft tools (0.6.0, BatBase #1441):** `tools_drafts` adds `bb_draft_resources` (writable
fields per allowed resource, parsed from BatBase's OpenAPI schema and cached per host),
`bb_preview_drafts` and `bb_create_drafts` over BatBase's `/api/drafts/` (#1440). Off by
default: `BATBASE_MCP_ALLOW_DRAFTS` / `--allow-drafts` registers them, adds a drafts paragraph
to the instructions and makes `client_for` ask for scope `read draft` (else `read`). A 400 row
error is returned as data (`ok: false`, index, field errors) so the agent can fix the row; a
403 explains the scope. Rejected: on whenever the token has `draft` (an existing install would
gain write tools silently).

**Joined export (0.8.0, BatBase #1443):** `tools_dataset` adds `bb_dataset_columns` and
`bb_export_dataset` over BatBase's `/api/dataset/`. The table goes to a new CSV file in
`BATBASE_MCP_EXPORT_DIR`, because hundreds of rows with dozens of columns do not fit an agent's
context, and the agent analyses the file with code. Registered with `--stdio` only
(`build_server(local_files=True)`): on a shared HTTP server the file would land on the server.
Never overwrites; a plain file name only. Rejected: returning the rows (too large), an MCP
resource link (few clients can read one from code).

**Alternatives rejected:** mount inside WSGI; extend cellpy-mcp; combined
ops+user server; OAuth 2.1 discovery (deferred to v1).

**Wish list (0.12.0):** `bb_get_cell` mass, `bb_list_tests(processed=)`,
`bb_get_slurry` composition and `bb_find_place`. A tool that asks an older
BatBase must not give a wrong answer: an unknown filter is ignored by BatBase,
so `bb_list_tests` raises when the rows lack `has_cellpy`; a missing
`composition` gets a `note`, since null alone would read as an empty slurry.
