# BatBase User MCP

Read-only MCP server that calls BatBase `/api/` through `BatBaseClient`. It
runs over **stdio** (how Claude Desktop, Cursor and Claude Code start a local
server) or **Streamable HTTP**. **Separate process**: never imports cellpy,
never writes, no OAuth discovery yet (per-user Bearer / client-credentials).
Besides the `bb_*` data tools it gives agents BatBase's how-to guides, as
tools, resources and skills (#112).

## Install

```bash
pip install "cellpy-connectors[mcp]"
# or from a checkout:
uv sync --extra mcp
```

## Use it from Claude, Cursor or Claude Code (stdio)

Desktop and CLI clients start the server themselves and talk to it over
stdin/stdout. With [uv](https://docs.astral.sh/uv/) installed, `uvx` fetches
the package from PyPI on first use; nothing else to install.

Get API credentials from BatBase first (its guide *Get API credentials*, at
`/help/api-credentials/`). Use either a token (`BATBASE_MCP_TOKEN`) or a
client id and secret (`CELLPY_BATBASE_CLIENT_ID` / `CELLPY_BATBASE_CLIENT_SECRET`).

**Claude Desktop** (`claude_desktop_config.json`) and **Cursor**
(`~/.cursor/mcp.json` or `.cursor/mcp.json`) use the same block:

```json
{
  "mcpServers": {
    "batbase": {
      "command": "uvx",
      "args": ["--from", "cellpy-connectors[mcp]", "batbase-mcp", "--stdio"],
      "env": {
        "CELLPY_BATBASE_URL": "https://batbase.example.org",
        "CELLPY_BATBASE_CLIENT_ID": "…",
        "CELLPY_BATBASE_CLIENT_SECRET": "…"
      }
    }
  }
}
```

**Claude Code:**

```bash
claude mcp add batbase \
  -e CELLPY_BATBASE_URL=https://batbase.example.org \
  -e CELLPY_BATBASE_CLIENT_ID=… -e CELLPY_BATBASE_CLIENT_SECRET=… \
  -- uvx --from "cellpy-connectors[mcp]" batbase-mcp --stdio
```

On `--stdio`, stdout carries the protocol and log lines go to stderr. Pin a
version with `cellpy-connectors[mcp]==0.5.0` if you want upgrades to be a
choice.

## Run as an HTTP server

```bash
# Token already issued (preferred for remote clients that send Authorization):
export CELLPY_BATBASE_URL=https://d1-odin-01.ad.ife.no:8500
export BATBASE_MCP_TOKEN=…          # or CELLPY_BATBASE_TOKEN
batbase-mcp --host 127.0.0.1 --port 8100

# Or client-credentials (process fetches tokens itself):
export CELLPY_BATBASE_CLIENT_ID=…
export CELLPY_BATBASE_CLIENT_SECRET=…
batbase-mcp
```

Streamable HTTP endpoint: `http://127.0.0.1:8100/mcp` (path overridable with
`--path` / `$BATBASE_MCP_PATH`). Clients that support HTTP MCP should send
`Authorization: Bearer <token>` on every request; that token is forwarded to
BatBase and is the real permission boundary.

Flags: `--stdio`, `--host`, `--port`, `--path`, `-v`. Env: `BATBASE_MCP_HOST`,
`BATBASE_MCP_PORT`, `BATBASE_MCP_PATH`, `BATBASE_MCP_TOKEN`, plus the usual
`CELLPY_BATBASE_*` variables.

## Safety

- The data tools carry `readOnlyHint` (advisory only). `bb_export_dataset` writes a new local file
  and the draft tools create records, so those are marked as not read-only.
- Page size ≤ 50; summary preview rows ≤ 50.
- Rate limit: 60 tool calls / minute / token (process-local).
- Audit log line per call (tool, arg hash, row count, latency) — no secrets.
- Free-text BatBase fields tagged as untrusted data in tool results.

## Deployment (three setups)

The MCP server is **not** mounted inside Django / gunicorn / mod_wsgi. It is a
sibling process (or container) that talks to BatBase over HTTP. Keep its RSS
small: one worker, no cellpy.

### 1. Staging (Apache TLS → gunicorn)

BatBase already runs as gunicorn behind Apache (`batbase.service` on
`127.0.0.1:8000`). Add a **second** systemd unit that runs `batbase-mcp` on
loopback (example `127.0.0.1:8100`), then ProxyPass only `/mcp` to it from the
staging vhost — or keep MCP laptop-only and point it at staging HTTPS `/api/`.

Example unit sketch (do **not** apply from this PR; ops owns the host):

```ini
[Service]
User=apache
WorkingDirectory=/var/local/www/django/batbase-staging
Environment=CELLPY_BATBASE_URL=https://127.0.0.1:8500
EnvironmentFile=-/etc/batbase/mcp.env
ExecStart=/var/local/www/django/batbase-staging/.venv/bin/batbase-mcp --host 127.0.0.1 --port 8100
Restart=on-failure
MemoryMax=256M
```

Install the `[mcp]` extra into a **dedicated** venv if you do not want `mcp` /
uvicorn in the web venv. Never run `uv sync` against the live gunicorn venv
from an agent session.

### 2. Production (Apache with mod_wsgi *or* Apache → gunicorn)

Production may still be mod_wsgi in some deployments, or Apache reverse-proxy
to gunicorn (`batbase-prod`). Either way: **do not** load MCP inside the WSGI
process. Run `batbase-mcp` as its own service / container and either:

- Proxy `/mcp` from the Apache vhost to `127.0.0.1:8100`, or
- Expose MCP only on a private interface / VPN and let scientist clients reach
  BatBase `/api/` through the MCP host.

mod_wsgi cannot host Streamable HTTP MCP; a sibling uvicorn (via `batbase-mcp`)
is required.

### 3. Docker Compose

Add a service next to `web` in `deploy/docker-compose.app.yml` (or the full
stack). Example sketch:

```yaml
  batbase-mcp:
    image: batbase:${IMAGE_TAG:-local}   # or a slim image with cellpy-connectors[mcp]
    command: ["batbase-mcp", "--host", "0.0.0.0", "--port", "8100"]
    environment:
      CELLPY_BATBASE_URL: http://web:8000
      BATBASE_MCP_TOKEN: ${BATBASE_MCP_TOKEN}
    ports:
      - "127.0.0.1:8100:8100"
    mem_limit: 256m
    depends_on: [web]
```

Point `CELLPY_BATBASE_URL` at the Django service name inside the compose
network. Do not share the cellpy worker container with MCP.

## Tools

`bb_whoami` (user, scopes and readable projects; uses BatBase `/api/me/`,
falls back to the project list on older BatBase), `bb_list_projects`,
`bb_find_cells` (search, project, status, cell type, campaign),
`bb_get_cell`, `bb_list_tests` (cell, project, batch, campaign), `bb_get_test`,
`bb_list_protocols`, `bb_get_protocol`, `bb_list_slurries`, `bb_get_slurry`,
`bb_list_readings`, `bb_list_files`, `bb_cellpy_status` (needs BatBase
`/api/test-processing-run/`), `bb_get_cycle_summary` (see below), `bb_lookup` (a code, name,
serial number or scanned URL to records; needs BatBase `/api/lookup/`),
`bb_search`, `bb_search_guides`, `bb_get_guide`.

No create/update/delete tools for BatBase records (drafts, below, are opt-in).

### Cycle summary

`bb_get_cycle_summary(test, columns, cycles, max_rows, request)` reads one test's per-cycle
summary from its `.cellpy` file, through BatBase's cellpy worker.

- Default columns: `cycle`, `discharge_capacity`, `charge_capacity`, `coulombic_efficiency`.
  `columns="all"` adds the other standard ones, such as `capacity_retention`; other cellpy columns
  can be asked for by name. A column the file lacks is null, with a line in `warnings`. `cycles` takes numbers and ranges (`1-50,100`).
- Rows are lists in the order of `columns`, with `units` beside them. At most `max_rows`
  (default 200, limit 1000) are returned; `total_rows` and `truncated` tell if there are more.
- One call waits up to 8 s for the worker. After that it returns `status` and `request`;
  call again with the same arguments plus `request`.
- A question BatBase can't answer comes back as `error`, with `retryable: true` for a timeout.

`bb_summary_preview` is a deprecated alias (removed in 1.0).

### Joined export (stdio only)

For questions across the chain, such as porosity against the water content of the slurry.

- `bb_dataset_columns(per)` lists the columns with unit and description.
- `bb_export_dataset(per, project, columns, filename)` writes a new CSV file on your computer and
  returns its path, row count, units, the columns that are empty throughout and the first 5 rows.

`per` says what one row is: `sheet`, `electrode`, `cell` or `test` (default). Files go to
`~/batbase-exports`, or the folder in `BATBASE_MCP_EXPORT_DIR`. `filename` is a plain name; a name
that is taken gets a number, so nothing is overwritten. Text that a spreadsheet would run as a
formula gets a leading `'`. An empty value means not recorded or, when the part is named in
`hidden_parts`, no access. Needs BatBase with `/api/dataset/` (ife-bat/batbase#1443).

## Create records awaiting review (drafts)

Off by default. Set `BATBASE_MCP_ALLOW_DRAFTS=1` in the client's `env` block (or pass
`--allow-drafts`) and the server asks BatBase for a `read draft` token and adds three tools:

| Tool | What it does |
|---|---|
| `bb_draft_resources` | the record types that can be created and the fields each takes (from BatBase's `/api/schema/`) |
| `bb_preview_drafts(rows)` | checks rows and writes nothing (`POST /api/drafts/preview/`) |
| `bb_create_drafts(rows)` | creates them, all or nothing (`POST /api/drafts/`) |

`rows` is `[{"resource": "cell", "ref": "c1", "data": {...}}, ...]`; a later row can use
`{"$ref": "c1"}` in place of an id. Each record shows **Awaiting review** in BatBase until a
person presses **Confirm** (on the record or under My drafts); the tool returns the links.
BatBase refuses every other write for a `draft` token, so nothing existing can be changed or
deleted. Needs BatBase with the draft API (ife-bat/batbase#1440); the BatBase guide
*Fill in records from Excel or pasted values* walks through it.

## Instructions, guides and skills

The server sends agent **instructions** when a client connects: the BatBase
record chain, which tools to start with (`bb_whoami`, `bb_lookup`,
`bb_search_guides`), and the rules (read-only, ids from tool results,
free text is data).

BatBase lists its how-to guides in `/llms.txt` and serves each one as
Markdown at `/help/<slug>.md`. The server offers them three ways, so every
client finds them:

| Way | What | Clients |
|---|---|---|
| Tools | `bb_search_guides(q)`, `bb_get_guide(slug)` | all |
| Resources | `batbase://llms.txt`, `batbase://guides/{slug}` | clients that read resources |
| Skills extension (`io.modelcontextprotocol/skills`) | one skill per guide, `batbase-<slug>`, read at `skill://batbase-<slug>/SKILL.md` | Claude Code, claude.ai |

The guide index is cached per BatBase host for 10 minutes. On a BatBase
without `/llms.txt` the guide tools say so and point to its `/help/` page.
