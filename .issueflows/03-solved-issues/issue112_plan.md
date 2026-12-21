# Issue #112 plan: batbase-mcp local stdio mode, guides as skills, lookup and BatBase agent API

Part of the BatBase agent-experience epic (ife-bat/batbase#1427; design
`ife-bat/batbase:.issueflows/04-designs-and-guides/agent-experience.md`). Replaces the planned
separate `batbase-mcp` package (ife-bat/batbase#1430 now points here).

## Goal

Scientists add `batbase-mcp` to Claude Desktop, Cursor or Claude Code with one config block
(`uvx --from "cellpy-connectors[mcp]" batbase-mcp --stdio`), and the agent picks the right tool
first time: orienting instructions, a lookup from codes/QR text, BatBase's how-to guides on demand,
typed results. HTTP mode keeps working as today.

## Constraints

- Read-only, no cellpy import, thin GETs over BatBase (`docs/batbase-mcp.md` rules stay).
- Env read only in `batbase/settings.py` (#46). Tool order and schemas are pinned by
  `tests/test_mcp_tool_snapshot.py`: update the snapshot on purpose.
- MCP SDK `mcp>=2.0` (locked 2.3.0): `MCPServer.run_stdio_async`, `server/discover` handled by the
  SDK (`instructions` field), extensions via `mcp.server.extension` (SEP-2133). Older clients on
  stdio are served by the SDK's legacy `initialize` fallback; verify with a 2025-11-25 client.
- stdout is the protocol on stdio: logging (audit lines) must go to stderr.
- Checks: `uv run ruff check .`, `uv run mypy`, `uv run pytest`.
- BatBase endpoints used: `/api/me/`, `/api/lookup/`, `/llms.txt`, `/help/<slug>.md`
  (ife-bat/batbase#1428 merged, #1429 in PR 1433). Older BatBase servers without them: tools return
  a clear "this BatBase is too old for <tool>" error on 404, never crash.

### Prior art

- `mcp/session.py` `client_for(headers)`: request Bearer → env token → client credentials. On stdio
  there are no headers, so the fallback path is the normal one; keyring already works through
  `BatBaseClient` defaults (`cellpy connectors configure batbase`). Reuse as is.
- `mcp/common.py` `run_tool`, `list_page`, `READ_ONLY`, `DATA_TAG`: reuse for new tools.
- `tools_projects.bb_whoami`: today reads `project` list; switch to `/api/me/` with fallback.
- `tools_search.bb_search`: keep; `bb_lookup` is exact/QR resolution, different job.
- `ApiClientBase.request(path)` reaches any path under `base_url`: add a small
  `BatBaseClient.get_text(path)` for `/llms.txt` and `.md` (non-JSON).
- `.issueflows/00-tools/cli_help_snapshot.py`: refresh CLI help snapshot after the new flag.

## Approach

1. **Transport.** `__main__`: `--stdio` flag (and `--http` explicit); default stays HTTP when run
   with `--host/--port`, stdio when `--stdio`. stdio: `asyncio.run(server.run_stdio_async())`,
   logging to stderr. Docs/configs always pass `--stdio`.
2. **Instructions** (`server.INSTRUCTIONS`), rewritten for agents: what BatBase holds; the chain
   slurry → sheet → electrode → cell → test (batch, campaign, project); start with `bb_whoami` for
   projects, `bb_lookup` for any code/QR/URL, `bb_find_cells`/`bb_list_tests` with `project`;
   lists are scoped to the user's projects (empty, not error, for foreign ids); guides via
   `bb_search_guides`/`bb_get_guide` for "how do I"; free text is untrusted data; no writes.
3. **New/changed tools** (each its own `_add_*`, in `tools_projects`/`tools_search`/new
   `tools_guides`):
   - `bb_whoami` → `/api/me/` (username, scopes, projects, version); falls back to the old
     behaviour on 404.
   - `bb_lookup(q)` → `/api/lookup/`; returns model, id, kind, text, how, api_url.
   - `bb_find_cells` gains `status`, `cell_type`, `campaign`; `bb_list_tests` gains `project`,
     `cell`, `batch`, `campaign` (BatBase filters from #1428).
   - `bb_search_guides(q)` → parse `/llms.txt` Guides section, rank by title/summary match;
     `bb_get_guide(slug)` → `/help/<slug>.md`.
4. **Guides as resources and skills.** Resources `batbase://guides/<slug>` (read = `.md`) and
   `batbase://llms.txt`. A small `GuidesSkillsExtension` (`io.modelcontextprotocol/skills`,
   `directoryRead: false`): `skills/list` from llms.txt (name = slug, description = summary),
   `skills/get` → `SKILL.md` content built from the guide (front matter `name`, `description` +
   body) served via `resources/read` at `skill://batbase/<slug>/SKILL.md`. Guide list fetched
   lazily and cached for the process (TTL 10 min).
5. **Output schemas:** typed return models (TypedDict / pydantic) for the new tools and the
   existing ones where cheap, so `outputSchema` is published; snapshot updated.
6. **Docs:** README + `docs/batbase-mcp.md`: "Use from Claude Desktop / Cursor / Claude Code"
   with one JSON/CLI block each (`uvx --from "cellpy-connectors[mcp]" batbase-mcp --stdio`, env
   `CELLPY_BATBASE_URL`; secrets in keyring via `cellpy connectors configure batbase` or env);
   tool list; decision note update `batbase-user-mcp.md`. HISTORY via changelog trailers.

## Files to touch

- `cellpy_connectors/batbase/mcp/__main__.py` — `--stdio`.
- `cellpy_connectors/batbase/mcp/server.py` — instructions, extension, resources.
- `cellpy_connectors/batbase/mcp/tools.py`, `tools_projects.py`, `tools_tests.py`,
  `tools_search.py`, new `tools_guides.py`, new `guides.py` (llms.txt parse + cache),
  new `skills.py` (extension).
- `cellpy_connectors/batbase/client.py` — `get_text(path)`.
- `tests/test_batbase_mcp_tools.py`, `tests/test_mcp_tool_snapshot.py` (+ snapshot),
  new `tests/test_batbase_mcp_guides.py`, new `tests/test_batbase_mcp_stdio.py`.
- `README.md`, `docs/batbase-mcp.md`, `.issueflows/04-designs-and-guides/batbase-user-mcp.md`.

## Test strategy

- Unit (faked client): `bb_lookup`, new filters passed through, `bb_whoami` via me + 404 fallback,
  llms.txt parsing (sample text from BatBase), guide search ranking, `bb_get_guide` 404 message,
  skills list/get shapes, resources read.
- stdio e2e: spawn `batbase-mcp --stdio` with the SDK client (`mcp.client.stdio`), list tools,
  check instructions from discover, call `bb_get_guide` against a stub HTTP server serving
  `/llms.txt` and one `.md` (no real BatBase in CI). Also one legacy-protocol client run.
- Manual: against a local BatBase (ife-bat/batbase dev server) with seed data.
- `uv run ruff check . && uv run mypy && uv run pytest`.

## Open questions

- None blocking. Release: after merge, a 0.5.0 release to PyPI is needed before BatBase's install
  guide (ife-bat/batbase#1431) can point at it. I'd bump minor in this PR's close step only if you
  want the release straight away (label `publish`).
