# cellpy-connectors

Pluggable connectors for [cellpy](https://github.com/jepegit/cellpy).

This package mounts a Typer group on the cellpy CLI (`cellpy connectors`).
It includes a no-I/O `ping` command, shared credential helpers
(argument → environment → OS keyring; `ApiClientBase`;
`cellpy connectors configure <name>`), and the first real connector:
**BatBase** (`BatBaseClient` + `cellpy connectors batbase …`) with a cellpy
`MetadataSource` adapter (`BatBaseMetadataSource`, entry point
`cellpy.metadata_sources`).

Requires **Python 3.13+**. The connector CLI mounts under `cellpy connectors …`.
Optional **User MCP** (`pip install "cellpy-connectors[mcp]"`) adds the
`batbase-mcp` server — a separate, read-only process over BatBase `/api/` for
AI agents. Run it over stdio from Claude Desktop, Cursor or Claude Code
(`uvx --from "cellpy-connectors[mcp]" batbase-mcp --stdio`) or as a Streamable
HTTP server. It also serves BatBase's how-to guides as tools, resources and
skills (see `docs/batbase-mcp.md`). For Claude Desktop on Windows, each release has a
one-click extension, `batbase.mcpb`, that needs neither uv nor Python.

## Install

From PyPI (once published):

```bash
pip install cellpy-connectors
# or with uv:
uv add cellpy-connectors
```

Install cellpy as well for CLI plugins, metadata sources, and processing.
The optional extra declares the cellpy that processing needs:

```bash
pip install "cellpy-connectors[cellpy]"
# equivalent:
pip install cellpy-connectors "cellpy>=2.2.1"
```

> **Note:** cellpy 2.1.7 brought rated reading names
> ([jepegit/cellpy#1249](https://github.com/jepegit/cellpy/pull/1249),
> `checkup_readings(rates=…)` / `cellpy.utils.rate_token`). cellpy 2.2.0
> lets a cell-level file count one state of charge across its tests
> (`add_soc(carry_across_tests=True)`). cellpy 2.2.1 resets that count at
> each C/20 checkup (`add_soc(reanchor=...)`, `CELLPY_CONNECTORS_SOC_REANCHOR`);
> with an older cellpy, SoC is added without it.
> `cellpy-connectors` alone still installs and imports without cellpy.

### Development checkout

```bash
cd cellpy-connectors
uv sync
# optional: editable sibling cellpy instead of the locked git pin
uv pip install -e ../cellpy
```

Or install this package into cellpy's environment:

```bash
cd cellpy
uv pip install -e ../cellpy-connectors
```

Do not commit a `[tool.uv.sources]` **path** override. The `dev` group may
pin cellpy to a git commit under `[tool.uv.sources]` so `uv sync` tests
against a known revision; bump that `rev` on purpose. That pin never enters
the published wheel metadata.

## Quick check

```bash
cellpy connectors ping
```

Prints `cellpy-connectors: ok` and exits 0. `cellpy --help` lists `connectors`
without importing this package.

## Configure

`configure` writes secrets to the OS keyring. It only accepts connector names
that have registered a spec (currently `batbase`; see
[Adding a connector](#adding-a-connector)):

```bash
cellpy connectors configure batbase
```

Prompts are hidden and the values are not printed. On a machine with no
keyring (CI, HPC), set the connector's environment variables instead.
Resolution order for every secret is: explicit argument, environment
variable, OS keyring. Secrets are never read from a config file.

### Environment variables

Each owner reads its own variables in one place:
`cellpy_connectors.processing.settings` (`ProcessingSettings`) and
`cellpy_connectors.batbase.settings` (`BatBaseSettings`). Commands read them
once at start. "Off" is `off`, `none` or `never` (any case); on/off flags
also take `0`, `false` and `no`.

| Variable | Default | Meaning |
| --- | --- | --- |
| **Processing** (any connector) | | |
| `CELLPY_CONNECTORS_STREAM_MIN_MIB` | 256 | Stream a single raw file at or above this many MiB; blank / off = only multi-file and cell-level ingests stream |
| `CELLPY_CONNECTORS_ISOLATE_MIN_MIB` | off | Build in a child process at or above this many MiB |
| `CELLPY_CONNECTORS_RSS_FACTOR` | 12 | Peak RSS estimate as a multiple of the largest raw file |
| `CELLPY_CONNECTORS_CHUNK_ROWS` | 200000 | `pec_csv`: rows per chunk when chunking; blank / off = never |
| `CELLPY_CONNECTORS_CHUNK_MIN_MIB` | 256 | `pec_csv`: chunk files at or above this many MiB; blank / off = never |
| `CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS` | all | `pec_csv`: extra raw columns to keep; `none` = core columns only, or a comma list |
| `CELLPY_CONNECTORS_CYCLE_POLICY` | cellpy's | Check-up cycle choice (`complete` / `balanced`) |
| `CELLPY_CONNECTORS_RATE_TOLERANCE` | cellpy's | Absolute C-rate slack for rated readings; blank / off / `default` = cellpy's |
| `CELLPY_CONNECTORS_BALANCE_TOLERANCE` | cellpy's | Tolerance for the balanced policy; blank / off / `default` = cellpy's |
| `CELLPY_CONNECTORS_SOC` | on | Add state-of-charge columns; off / 0 / false / no turns it off |
| `CELLPY_CONNECTORS_SOC_REANCHOR` | `rpt` | Reset the SoC count at each `rpt` / `deep_discharge` / `full_charge`; off turns it off |
| `CELLPY_CONNECTORS_SOC_RPT` | C/20 recipe | `rpt` recipe name, or a JSON recipe document |
| `CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS` | none | JSON object of extra `add_soc` re-anchor keywords |
| **BatBase** | | |
| `CELLPY_BATBASE_URL` | `http://localhost:8000` | BatBase host |
| `CELLPY_BATBASE_CLIENT_ID` / `CELLPY_BATBASE_CLIENT_SECRET` | keyring | OAuth2 client credentials (secrets: argument, then environment, then keyring) |
| `CELLPY_BATBASE_TOKEN` | none | Bearer token issued elsewhere; used as is, no client credentials |
| `CELLPY_BATBASE_PATH_MAP` | none | Stored URI prefix to local folder, `prefix=/path;…` (`--path-map` wins) |
| **BatBase MCP server** | | |
| `BATBASE_MCP_HOST` / `BATBASE_MCP_PORT` / `BATBASE_MCP_PATH` | `127.0.0.1` / `8100` / `/mcp` | Where `batbase-mcp` listens |
| `BATBASE_MCP_TOKEN` | `CELLPY_BATBASE_TOKEN` | Bearer token for `--stdio`. Without it: client id and secret, else sign-in with the browser |
| `BATBASE_MCP_SHARE_CREDENTIALS` | off | `1` lets HTTP callers without a token act as the server's user; only for a server nobody else can reach |
| `BATBASE_MCP_ALLOW_DRAFTS` | off | `1` adds the tools that create new records awaiting review (asks BatBase for a `read draft` token) |
| `BATBASE_MCP_EXPORT_DIR` | `~/batbase-exports` | where `bb_export_dataset` writes its CSV files (`--stdio` only) |

## BatBase

BatBase (IFE's cell-testing metadata database) exposes a DRF API under `/api/`
and issues OAuth2 client-credentials tokens at `/o/token/`. Create an API
client in BatBase (user menu → API credentials), then either

```bash
cellpy connectors configure batbase          # id + secret -> OS keyring
# or, headless:
export CELLPY_BATBASE_CLIENT_ID=... CELLPY_BATBASE_CLIENT_SECRET=...
export CELLPY_BATBASE_URL=https://batbase.example.org   # default: http://localhost:8000
```

Then:

```bash
cellpy connectors batbase check                       # token + GET /api/
cellpy connectors batbase get test-cellpy-tag -p search=SAL_010
cellpy connectors batbase get project --all           # follow pagination
cellpy connectors batbase get '' --anonymous          # API index on a local dev server
```

From Python:

```python
from cellpy_connectors.batbase import BatBaseClient

bb = BatBaseClient()                       # host from $CELLPY_BATBASE_URL
page = bb.get("test-cellpy-journal", search="SAL_010")   # one DRF page (dict)
rows = bb.get_all("test-batch")                          # every row (list)
```

### As a cellpy metadata source

With a cellpy that has `cellpy.readers.metadata_sources` (jepegit/cellpy#784),
this package registers BatBase under the `cellpy.metadata_sources` entry point,
so a cell can pull its lab metadata directly:

```python
import cellpy

c = cellpy.get("20240101_SAL_010_cc_01.res")
c.fetch_meta("batbase")                              # key defaults to c.cell_name (journal label)
c.fetch_meta("batbase", "SAL_010", kind="tag", project="3")   # every test under a cellpy tag
c.fetch_meta("batbase", "42", kind="external_id")    # one journal row by id
c.external_links["batbase"]                          # ExternalLink(external_id="42", source_uri=…)
```

BatBase tells cellpy where the files are. On cellpy >= 2.1.5.post7
(jepegit/cellpy#1119) each journal `files[]` entry becomes a `FileRef`, and
`cellpy.get` opens those URIs instead of searching with `filefinder`:

```python
cellpy.get(source="batbase", key="SAL_010", kind="tag")
```

`instrument_loader` is the file's `loader`. Entries with an empty `uri` are
dropped. A raw file with `is_primary=False` is still included. A journal row
from an older server (no `files` key) yields `files=()` and cellpy falls back
to `filefinder`.

Mapping (`cellpy_connectors.batbase.source.journal_row_to_meta`): journal
`mass`/`total_mass`/`area`/`loading` → `CellMeta.mass`/`tot_mass`/
`active_electrode_area`/`active_electrode_loading`; `nominal_capacity_value` +
unit → `nom_cap` in mAh/g (or mAh/cm², mAh) + `nom_cap_specifics`; `cell_type`
`hc/fc/3e/sym` → `half_cell/full_cell/…`; `test_mode` → `cycle_mode`
(`anode` / `cathode` / `full_cell`); `label` → `cell_name`; `comments`,
`test_schedule`. BatBase unreachable ⇒ cellpy logs a warning and the cell
loads without the layer; rejected credentials raise
`MetadataSourceAuthError`. The mass/area/loading/cell_type columns are not on
the API yet (ife-bat/batbase#473); until then records carry the experiment's
own fields (label, nominal capacity, test mode, schedule, comments).

Tokens are fetched with the `read` scope, cached in memory until shortly before
they expire, and refreshed once automatically if BatBase answers 401. Missing
or rejected credentials raise `BatBaseAuthError` with the fix in the message.
`--anonymous` / `anonymous=True` skips authentication; only a local dev server
(`DJANGO_ENV` not production) allows that. Pass `scope="read write"` (or
`--scope`) to request write access; BatBase grants it only to members of its
`api-write` group. Design notes:
[batbase-client.md](https://github.com/cellpy/cellpy-connectors/blob/main/.issueflows/04-designs-and-guides/batbase-client.md).

### Process tests and post check-up readings

`process` loads BatBase tests' raw files with cellpy and posts one value per
reading back to BatBase (`/api/test-observation/bulk/`): `capacity` and
`charge_capacity` (Ah), `dc_resistance` (mOhm), `ocv` (V). It needs a cellpy
with `cellpy.utils.readings` and a BatBase with that endpoint.

```bash
export CELLPY_BATBASE_PATH_MAP="smb://lab-share/pec=/data/raw/pec"   # stored URI prefix -> local folder
cellpy connectors batbase process 321 322 323 --dry-run       # load and show, post nothing
cellpy connectors batbase process 321 322 323                 # needs the write scope
cellpy connectors batbase process 321 --json                  # one JSON object per test
```

For each test id it reads `api/test-experiment/<id>/`, takes the raw files
(`kind=raw`, in `order`) and their loader (`effective_instrument_loader`,
otherwise `instrument_loader`), loads them with cellpy, and posts the
readings with `--source` (default `cellpy-checkup`). One raw file is loaded
with `cellpy.get(..., instrument=loader)`. Several raw files are folded into a
`.cellpy` file by `cellpy.readers.streaming` (jepegit/cellpy#1234) without
holding the merged raw data in memory, so they need a cellpy that includes it.
Both paths pass the test's cell metadata to cellpy (#25): a commercial or
partner cell (`specific_basis: null`) loads as `cycle_mode="full_cell"` with
an absolute nominal capacity when the test has one in Ah or mAh; an in-house
cell gets mass and area from `specific_basis`, `cycle_mode` from `test_mode`,
and its nominal capacity. The test's `label` becomes `cell_name`.
Posting again updates the same readings. A test
with no raw file, no loader or a missing file is reported and the others go
on; the exit code is 1 if any test failed.

#### `--reading-names` (rated / protocol check-ups)

```bash
cellpy connectors batbase process 321 --reading-names names.json --dry-run --json
cellpy connectors batbase extract --file cell.cellpy --reading-names capacity_3c4,capacity_c4 --json
```

`--reading-names` accepts:

- BatBase's JSON file `{test_id: [rules]}` (what the worker writes when
  `CELLPY_READING_NAMES=1`),
- an inline JSON object, or
- a comma-separated list of rated names (`capacity_3c4,capacity_c4,capacity_c20`).

Rate rules call cellpy's `checkup_readings(rates=…)` (token grammar from
`cellpy.utils.rate_token`, not a second copy here). Cycle/step rules pick an
explicit cycle and rename. Optional `--cycle-policy`, `--rate-tolerance`, and
`--balance-tolerance` (also `CELLPY_CONNECTORS_CYCLE_POLICY` /
`CELLPY_CONNECTORS_RATE_TOLERANCE` / `CELLPY_CONNECTORS_BALANCE_TOLERANCE`)
pass through; defaults leave cellpy's behaviour unchanged. `extract` returns
the same readings as JSON without posting or needing a BatBase token.

Rated names need cellpy 2.1.7 or newer (the `[cellpy]` extra asks for
2.2.1). Older cellpy installs get a clear error when
`--reading-names` asks for rates.

`--counter-resets FILE` (`{raw file uri: [{"step": 269}]}`) restarts the
capacity counter at a step where the tester did not, in every cycle that has it.
Optional: `visit` (`each`, `first`, `last` or a number) for a step that repeats
inside a cycle, and `columns` (`discharge`, `charge`). Needs cellpy 2.3.0.

`--cellpy-targets` writes each loaded cell to a path BatBase chooses. The
file is a JSON object of test id to path (`-` reads it from stdin). A path
can be a URI; it goes through the same `--path-map` as raw files and must end
in `.cellpy`. `--cellpy-root` refuses a target that resolves outside that
directory. The write is a partial file in the same folder, then a replace, so
a failed run leaves the previous file in place and does not post readings.
BatBase registers the new `TestDataFile` from the JSON; this command does not.

```bash
cellpy connectors batbase process 321 --cellpy-targets targets.json --cellpy-root /data/processed --json
```

`targets.json`:

```json
{"321": "smb://lab-share/processed/2026/cell.cellpy"}
```

For a cell tested in several tests, BatBase sends an object instead of a path:
`{"target", "mode", "existing", "manifest", "delta"}`, with `mode` one of
`create`, `rebuild`, `append` or `skip` (see `plan_ingest`). `create` and
`rebuild` build the file from every raw file in `manifest` with
`build_cellpy_file(mode="campaign")`; `append` adds the `delta` raw files to
`existing` with `append_to_cellpy_file(mode="campaign")`. Peak memory follows
the largest single raw file, not the whole cell. The readings are taken from
the written file (steps, summary and its last raw row).

A raw file with no data rows (a test that was set up but never ran, so cellpy
reads only its header) does not stop a build of several raw files: it is left
out, logged as a warning, and listed in the result's `skipped_raw` as
`{"uri": …, "reason": "no data rows"}`. `skipped_raw` is always present (`[]`
when nothing was skipped). If no file has data rows, the test fails. A single
raw file with no data rows still fails, as before.

### Read summary, steps, or metadata

`read` prints one JSON object per `.cellpy` file and writes nothing. On a
cellpy that has `read_frames` (jepegit/cellpy#1294), a v9 ``--what summary``
or ``steps`` request loads only that frame (optional column and finite cycle
pushdown from `--columns` / `--cycles`); older cellpy keeps
`get(..., load_raw=False)`. HDF5 is still loaded whole. `--file` needs no
token. Test ids look up the primary `kind=cellpy` file on the test.

```bash
cellpy connectors batbase read --file /data/processed/cell.cellpy --what summary
cellpy connectors batbase read 321 --what steps --columns cycle,voltage
cellpy connectors batbase read --file cell.cellpy --what meta
cellpy connectors batbase peek /data/processed/cell.cellpy
```

`peek` prints a cheap v9 manifest (frame schemas, row counts, zip member
sizes, `cycle_count`) via `cellpy.peek` when available; it writes nothing and
needs no token.

`--series` (summary only) is a small vocabulary in this package:
`cycle`, `discharge_capacity`, `charge_capacity`, and the `_gravimetric` /
`_areal` forms, plus `coulombic_efficiency` and `capacity_retention`. Units
come from the cell. `capacity_retention` is a percent of the first cycle with
discharge capacity, or of `--retention-ref`.

BatBase's worker does not use `--file`. It writes a JSON object of test id to
a local `.cellpy` path (or `{path, raw_uris}` for cell-level files) and calls
`read` with no token:

```bash
cellpy connectors batbase read --what summary --files files.json --columns cycle,discharge_capacity --json
```

```json
{"25195": "/data/processed/cell.cellpy"}
```

```json
{"25195": {"path": "/data/processed/cell.cellpy", "raw_uris": ["smb://raw/Test25195.csv"]}}
```

With `raw_uris`, summary/steps are sliced to the compact `test_id`s that match
those raw files (same URI→compact-id rules as checkup `readings_tests`), so
one BatBase experiment can be selected from a shared cell-level `.cellpy`.
Each stdout line is one test. `columns` is a list of names, `units` maps each
name to a unit or `null`, and `rows` is a list of lists. `cycle` comes first
when it was requested. `--columns` accepts the vocabulary above and any other
cellpy column name. Without `--columns`, summary uses
`cycle,discharge_capacity,charge_capacity,coulombic_efficiency,capacity_retention`,
and steps returns every step column. A bad `--files` document exits 2 before
any load. One unreadable file is `ok: false` on that line; the command still
prints the other lines and exits 1. `--file` and test ids keep the
column-oriented JSON (`columns` as objects, `data` as a map, `rows` as a count).

### Answer reads from a service that stays running

`read --files` itself takes about a second, but starting a new process for
every read adds more. `serve-reads` imports cellpy once and answers the same
question over a local socket (ife-bat/batbase#1516):

```bash
cellpy connectors batbase serve-reads --listen unix:/run/batbase-cellpy-read/read.sock
cellpy connectors batbase serve-reads --listen unix:/run/batbase-cellpy-read/read.sock --ping
```

It listens on a Unix socket or on loopback (`127.0.0.1:PORT`) only, and answers
one connection at a time. A request is one JSON line with the options of
`read --files`: `{"what": "summary", "files": {...}, "columns": "cycle,charge_capacity",
"cycles": "1-50", "retention_ref": null, "max_rows": null, "path_map": null}`.
`files` is the `--files` map. The answer is one JSON line:
`{"ok": true, "results": [...]}`, where each result is the line `read --files`
prints for that test. When the caller should read another way, the answer is
`{"ok": false, "error": "...", "fallback": true}`: a bad request, or steps of a
file above `--max-steps-mib` (default 256). `{"ping": true}` answers the
versions, the process's memory and the cache counts.

Loaded files stay in memory (`--cache-entries`, default 16), keyed by path,
size and modification time, so a re-processed file is read again. All cycles
are loaded, so another cycle range of the same file is answered from memory.
Above `--max-rss-mib` (default 2048) the service empties the cache. If that is
not enough, it exits with code 75, so run it under systemd with `Restart=always`.
Measured on cellpy's 7.5 MB example file (304 cycles): `read --files` 1.3-2.0 s,
the service's first read of the file 0.86 s, and then 1-2 ms.

`CELLPY_BATBASE_TOKEN` takes a bearer token issued elsewhere instead of client
credentials. BatBase's own worker uses it to run `process` as the user who
pressed "Process with cellpy".

From Python:

```python
from cellpy_connectors.batbase import BatBaseClient
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.memory import MemoryPolicy
from cellpy_connectors.processing.paths import parse_path_map
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test

source = BatBaseProcessingSource(BatBaseClient(scope="read write"))
settings = ProcessSettings(path_map=parse_path_map("smb://lab-share/pec=/data/raw/pec"), memory=MemoryPolicy.from_env())
result = process_test(source, DefaultCellpyBackend(), 321, settings=settings)
print(result.ok, result.readings, result.error)
```

## Adding a connector

A connector is found through the `cellpy_connectors.connectors` entry-point
group, the same way BatBase is registered. It can live in this package or in
a separate one; no file here needs to change.

```python
# mylims_connector/__init__.py
import typer

from cellpy_connectors.client import ApiClientBase
from cellpy_connectors.credentials import CredentialField, resolve_secret
from cellpy_connectors.registry import ConnectorSpec

TOKEN = CredentialField(
    name="MyLIMS token",
    env_var="CELLPY_MYLIMS_TOKEN",        # prefix CELLPY_<NAME>_
    keyring_service="cellpy-connectors/mylims",
    keyring_username="token",
    prompt="MyLIMS token",
)


class MyLimsClient(ApiClientBase):
    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Token {resolve_secret(None, TOKEN).get_secret_value()}"}


def _cli() -> typer.Typer:             # optional: cellpy connectors mylims …
    from mylims_connector.cli import app

    return app


SPEC = ConnectorSpec(name="mylims", fields=(TOKEN,), cli=_cli)
```

```toml
# the connector package's pyproject.toml
[project.entry-points."cellpy_connectors.connectors"]
mylims = "mylims_connector:SPEC"
```

That gives `cellpy connectors configure mylims` and `cellpy connectors mylims …`.

- `ApiClientBase` provides the session, timeouts, retries on GET, and the
  error mapping (`ConnectorAuthError` for 401/403, `ConnectorError` with
  `status_code` otherwise). Override `auth_headers()` to authenticate,
  `refresh_auth()` to renew a token after a 401 (one retry), and
  `raise_for_status()` for your own error messages. Requests never leave the
  client's `base_url`.
- A cellpy metadata source is registered with cellpy's own entry point,
  `cellpy.metadata_sources` (see BatBase above).
- An entry point that fails to load, or whose name is not `spec.name`, is
  skipped with a warning; the other connectors keep working.

### Package layout

| Where | What |
| --- | --- |
| `cellpy_connectors.{errors,client,credentials,registry,cli}` | core, for every connector |
| `cellpy_connectors.processing` | connector-neutral cellpy side: the processing pipeline (`process_test`), path mapping, memory policy, ingest, state of charge, checkup readings, reading `.cellpy` files |
| `cellpy_connectors.batbase` | everything BatBase: client, metadata source, processing source, worker formats, reading-name rules, CLI, MCP server |

`processing` never imports a connector (a test checks this), so another
connector can build its pipeline from it.

The old module paths were deprecated in 0.3 and removed in 0.4.0 (#45, #64,
#75). Import from their replacements:

| Removed | Use |
| --- | --- |
| `cellpy_connectors.batbase_results` | `cellpy_connectors.processing.*` (pipeline, read, ingest, memory, SoC, …) and `cellpy_connectors.batbase.processing` / `.formats` / `.metadata` |
| `cellpy_connectors.batbase_source` | `cellpy_connectors.batbase.source` |
| `cellpy_connectors.batbase_cli` | `cellpy_connectors.batbase.cli` |
| `cellpy_connectors.reading_names` | `cellpy_connectors.processing.readings`, `processing.reading_rules`, `batbase.reading_names` |
| `cellpy_connectors.batbase_mcp` (and `.server`, `.session`, `.tools`) | `cellpy_connectors.batbase.mcp` (and its submodules); run the server with `batbase-mcp` or `python -m cellpy_connectors.batbase.mcp` |

The MCP audit logger is `cellpy_connectors.batbase.mcp` (it was
`cellpy_connectors.batbase_mcp` before 0.4.0).

### Processing tests from another connector

`cellpy_connectors.processing.pipeline.process_test(source, backend, test_id,
...)` loads or streams a test's raw files with cellpy, adds state of charge,
writes the `.cellpy` file and extracts check-up readings. A connector
provides the `ProcessingSource` (three methods); `DefaultCellpyBackend` makes
the cellpy calls:

```python
from cellpy_connectors.processing.cellmeta import CellMetadata
from cellpy_connectors.processing.pipeline import TestJob


class MyLimsSource:
    def describe_test(self, test_id):           # raw files, loader, metadata
        row = lims.get_test(test_id)
        return TestJob(test_id, uris=tuple(row["files"]), loader="arbin_res",
                       metadata=CellMetadata(external_id=str(test_id), external_source="mylims"))

    def readings_payload(self, test_id, readings):   # your format for cellpy readings
        return [{"test": test_id, "name": r.name, "value": r.value, "unit": r.unit} for r in readings]

    def post_readings(self, test_id, payload):        # not called for a dry run
        return lims.store_readings(payload)
```

Errors for one test end up in `result.error`; only `ConnectorAuthError` is
raised. BatBase's implementation is `BatBaseProcessingSource` (#44).

## Tests

```bash
uv sync
uv run pytest
```

Tests that invoke the live `cellpy` CLI, or the cellpy `MetadataSource`
contract, skip if cellpy is missing or predates the plugin mount / #784.
File-pointer checks need cellpy >= 2.1.5.post7.

## Changelog

See [HISTORY.md](https://github.com/cellpy/cellpy-connectors/blob/main/HISTORY.md).
