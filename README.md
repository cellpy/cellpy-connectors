# <img src="cellpy-icon-bw.svg" height="40" alt="cellpy-icon"> cellpy-connectors

Pluggable connectors for [cellpy](https://github.com/jepegit/cellpy).

This repo mounts a Typer group on the cellpy CLI (`cellpy connectors`).
It includes a no-I/O `ping` command, a shared base connectors subclass
(credential resolution: argument, then environment, then OS keyring;
`ApiClientBase`; `cellpy connectors configure <name>`), and the first real
connector: **BatBase** (`BatBaseClient` + `cellpy connectors batbase …`) and
its cellpy `MetadataSource` adapter (`BatBaseMetadataSource`, entry point
`cellpy.metadata_sources`).

## Install next to cellpy

From a checkout next to `cellpy`:

```bash
cd cellpy-connectors
uv sync
# optional: live mount tests need a cellpy that includes #1058 / #1059
uv pip install -e ../cellpy
```

Or install this package into cellpy's environment:

```bash
cd cellpy
uv pip install -e ../cellpy-connectors
```

Do not commit a `[tool.uv.sources]` path override. The `dev` group pins
cellpy to a git commit (currently the jepegit/cellpy#1249 merge, which adds
rated ``checkup_readings(rates=…)`` and ``cellpy.utils.rate_token``), so
`uv sync` runs the integration tests against a known cellpy; bump that `rev`
on purpose. Rated reading names need that cellpy (or newer); older installs
get a clear error when ``--reading-names`` asks for rates.

## Ping

With both packages installed:

```bash
uv run cellpy connectors ping
```

Prints `cellpy-connectors: ok` and exits 0. `cellpy --help` lists `connectors`
without importing this package.

## Configure

`configure` writes secrets to the OS keyring. It only accepts connector names
that have registered a spec (currently `batbase`):

```bash
uv run cellpy connectors configure batbase
```

Prompts are hidden and the values are not printed. On a machine with no
keyring (CI, HPC), set the connector's environment variables instead. Resolution
order for every secret is: explicit argument, environment variable, OS keyring.
Secrets are never read from a config file.

## BatBase

BatBase (IFE's cell-testing metadata database) exposes a DRF API under `/api/`
and issues OAuth2 client-credentials tokens at `/o/token/`. Create an API
client in BatBase (user menu → API credentials), then either

```bash
uv run cellpy connectors configure batbase          # id + secret -> OS keyring
# or, headless:
export CELLPY_BATBASE_CLIENT_ID=... CELLPY_BATBASE_CLIENT_SECRET=...
export CELLPY_BATBASE_URL=https://d1-odin-01.ad.ife.no   # default: http://localhost:8000
```

Then:

```bash
uv run cellpy connectors batbase check                       # token + GET /api/
uv run cellpy connectors batbase get test-cellpy-tag -p search=SAL_010
uv run cellpy connectors batbase get project --all           # follow pagination
uv run cellpy connectors batbase get '' --anonymous          # API index on a local dev server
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

Mapping (`cellpy_connectors.batbase_source.journal_row_to_meta`): journal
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
`api-write` group. See
[`.issueflows/04-designs-and-guides/batbase-client.md`](.issueflows/04-designs-and-guides/batbase-client.md).

### Process tests and post check-up readings

`process` loads BatBase tests' raw files with cellpy and posts one value per
reading back to BatBase (`/api/test-observation/bulk/`): `capacity` and
`charge_capacity` (Ah), `dc_resistance` (mOhm), `ocv` (V). It needs a cellpy
with `cellpy.utils.readings` and a BatBase with that endpoint.

```bash
export CELLPY_BATBASE_PATH_MAP="smb://lab-share/pec=/data/raw/pec"   # stored URI prefix -> local folder
uv run cellpy connectors batbase process 321 322 323 --dry-run       # load and show, post nothing
uv run cellpy connectors batbase process 321 322 323                 # needs the write scope
uv run cellpy connectors batbase process 321 --json                  # one JSON object per test
uv run cellpy connectors batbase process 321 --reading-names names.json --dry-run --json
uv run cellpy connectors batbase extract --file cell.cellpy --reading-names capacity_3c4,capacity_c4 --json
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

`--reading-names` takes BatBase's JSON file `{test_id: [rules]}` (what the
worker writes when `CELLPY_READING_NAMES=1`), an inline JSON object, or a
comma-separated list of rated names (`capacity_3c4,capacity_c4,capacity_c20`).
Rate rules call cellpy's `checkup_readings(rates=…)` (token grammar from
`cellpy.utils.rate_token`, not a second copy here). Cycle/step rules pick an
explicit cycle and rename. Optional `--cycle-policy`, `--rate-tolerance`, and
`--balance-tolerance` (also `CELLPY_CONNECTORS_CYCLE_POLICY` /
`CELLPY_CONNECTORS_RATE_TOLERANCE` / `CELLPY_CONNECTORS_BALANCE_TOLERANCE`)
pass through; defaults leave cellpy's behaviour unchanged. `extract` returns
the same readings as JSON without posting or needing a BatBase token.

`--cellpy-targets` writes each loaded cell to a path BatBase chooses. The
file is a JSON object of test id to path (`-` reads it from stdin). A path
can be a URI; it goes through the same `--path-map` as raw files and must end
in `.cellpy`. `--cellpy-root` refuses a target that resolves outside that
directory. The write is a partial file in the same folder, then a replace, so
a failed run leaves the previous file in place and does not post readings.
BatBase registers the new `TestDataFile` from the JSON; this command does not.

```bash
uv run cellpy connectors batbase process 321 --cellpy-targets targets.json --cellpy-root /data/processed --json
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

### Read summary, steps, or metadata

`read` prints one JSON object per `.cellpy` file and writes nothing. It opens
v9 files without their raw rows (`load_raw=False`), so a large cell reads in
bounded memory. `--file`
needs no token. Test ids look up the primary `kind=cellpy` file on the test.

```bash
uv run cellpy connectors batbase read --file /data/processed/cell.cellpy --what summary
uv run cellpy connectors batbase read 321 --what steps --columns cycle,voltage
uv run cellpy connectors batbase read --file cell.cellpy --what meta
```

`--series` (summary only) is a small vocabulary in this package:
`cycle`, `discharge_capacity`, `charge_capacity`, and the `_gravimetric` /
`_areal` forms, plus `coulombic_efficiency` and `capacity_retention`. Units
come from the cell. `capacity_retention` is a percent of the first cycle with
discharge capacity, or of `--retention-ref`.

BatBase's worker does not use `--file`. It writes a JSON object of test id to
a local `.cellpy` path (or `{path, raw_uris}` for cell-level files) and calls
`read` with no token:

```bash
uv run cellpy connectors batbase read --what summary --files files.json --columns cycle,discharge_capacity --json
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

`CELLPY_BATBASE_TOKEN` takes a bearer token issued elsewhere instead of client
credentials. BatBase's own worker uses it to run `process` as the user who
pressed "Process with cellpy".

From Python:

```python
from cellpy_connectors.batbase import BatBaseClient
from cellpy_connectors.batbase_results import parse_path_map, process_test

client = BatBaseClient(scope="read write")
result = process_test(client, 321, path_map=parse_path_map("smb://lab-share/pec=/data/raw/pec"))
print(result.ok, result.readings, result.error)
```

## Tests

```bash
uv sync
uv run pytest
```

Tests that invoke the live `cellpy` CLI, or the cellpy `MetadataSource`
contract, skip if cellpy is missing or predates the plugin mount / #784.
File-pointer checks need cellpy >= 2.1.5.post7.

## Python

3.13+. Day-to-day toolchain is **uv** (`uv sync`, `uv run pytest`).
