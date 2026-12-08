# cellpy-connectors

## What this project is

Plugin package that adds connector commands under the `cellpy` CLI (entry-point
group `cellpy.cli_plugins`). Ships `ping`, a credential resolver, `ApiClientBase`,
`cellpy connectors configure <name>`, the BatBase connector
(`cellpy_connectors.batbase.BatBaseClient`, `cellpy connectors batbase check|get`)
and its cellpy `MetadataSource` adapter (`cellpy_connectors.batbase.source`).

Layout (#45): core modules at the top level (`errors`, `client`,
`credentials`, `registry`, `cli`); connector-neutral cellpy processing in
`cellpy_connectors/processing/` (never imports a connector; `tests/test_layers.py`);
all BatBase code in `cellpy_connectors/batbase/`. Processing is a
connector-neutral pipeline (`processing/pipeline.py`, #44); BatBase plugs in
as `BatBaseProcessingSource`. Environment variables are read only in
`processing/settings.py`, `batbase/settings.py` and `credentials.py` (#46;
README "Environment variables"). The old paths
(`batbase_results`, `batbase_source`, `batbase_cli`, `reading_names`,
`batbase_mcp`) are thin re-export modules, deprecated (they warn on import)
and removed in 0.4.0 (#64).

## Stack / runtime

- Python >= 3.13
- Package manager: **uv** (`uv sync`, `uv run`, `uv lock`)
- Build: hatchling; static version in `pyproject.toml`
- CLI: Typer (`cellpy_connectors.cli:app`)
- No conda for day-to-day work

## How to run / test

```bash
uv sync
uv run ruff check .   # lint (rules listed in pyproject.toml)
uv run mypy           # type check (cellpy_connectors/)
uv run pytest
```

ruff and mypy are pinned in the `dev` group and run in CI (#42). Functions
above complexity 15 carry `# noqa: C901` naming the issue that splits them;
intentional broad `except Exception` carries `# noqa: BLE001` with a reason.

Live `cellpy connectors …` tests skip unless a cellpy with `CellpyCLIGroup`
(#1058 / #1059) is importable in the same env. Install sibling cellpy with
`uv pip install -e ../cellpy` after `uv sync`. Do not commit
`[tool.uv.sources]` path overrides.

## Conventions

- Issue branches: `<N>-<short-slug>`
- Conventional Commits; squash-merge on GitHub
- `cellpy` is not a runtime dependency of this package
- One top-level CLI slot: entry-point name `connectors`. `ping`,
  `configure` and each connector's sub-app (BatBase: `batbase/cli.py`)
  share the Typer `app` built by `cellpy_connectors.cli.build_app()`
- Connectors register a `ConnectorSpec` through the
  `cellpy_connectors.connectors` entry-point group (BatBase included);
  `cli.build_app()` mounts each spec's optional CLI. Add a connector with an
  entry point, not by editing `cli.py` (#49; README "Adding a connector").
- Live smoke tests against BatBase are manual (local dev server on
  `http://localhost:8000` with `--anonymous`); the pytest suite is offline.

## Release & version bump

- **Static version (uv):** `[project] version` lives in `pyproject.toml`
  (currently `0.2.0`). Bump with `uv version --bump <level>` before the
  release commit. `cellpy_connectors.__version__` (and the MCP package's)
  read it from the installed metadata, so there is nothing else to edit (#42).
- **HISTORY.md** records user-facing changes; GitHub Release notes copy from it.
- **CI:** `.github/workflows/ci.yml` (ruff + mypy + pytest + `uv build` + `twine check`).
- **Publish:** Trusted Publishing via `.github/workflows/release.yml` on
  `release: published` (`pypi` environment) and optional TestPyPI dry run
  (`publish-testpypi.yml`, `workflow_dispatch`, `testpypi` environment).
  No PyPI API tokens in GitHub secrets.
- **Sdist:** hatch `[tool.hatch.build.targets.sdist] only-include` keeps
  `.cursor/`, `.issueflows/`, and `uv.lock` out of the published sdist.
- **cellpy peer:** optional extra `cellpy-connectors[cellpy]` →
  `cellpy>=2.2.1` (first release with `add_soc(reanchor=)`); the dev group
  asks for the same.

## Entry points

- Package: `cellpy_connectors`
- CLI: `cellpy_connectors.cli:app`
- Plugin declaration: `[project.entry-points."cellpy.cli_plugins"]`
  `connectors = "cellpy_connectors.cli:app"`

## Non-goals / known limitations

- `BatBaseClient` exposes `get`/`get_all` (#1). `process` posts check-up
  readings and needs the `write` scope for that; it does not create
  `TestDataFile` rows. `process --reading-names` accepts BatBase's
  `{test_id: rules}` JSON (or a rated-name list) and needs cellpy #1249 for
  `rates=`. `extract --file` returns readings JSON with no post. `read` only
  reads `.cellpy` files. `read --files` is the BatBase worker contract
  (test id → local path, row-oriented JSON, no token). `--file` and test ids
  keep the column-oriented JSON.
- `cellpy.metadata_sources` entry point `batbase` → `BatBaseMetadataSource`
  (#2). Read only; no `SupportsMetadataPush`. Journal annotations (mass, area,
  …) await ife-bat/batbase#473 on the API; the mapping already reads them.
- `cellpy` is still not a runtime dependency: `batbase.source` imports cellpy
  lazily inside `fetch`/`_record`; `journal_row_to_meta` and `journal_row_files`
  are cellpy-free. File pointers (`MetaRecord.files`) need cellpy >= 2.1.5.post7
  (jepegit/cellpy#1119). Older releases that predate `metadata_sources` are
  unchanged; that registry and `FileRef` shipped in the same post.
- Credential precedence and the HTTP base: [connector-base.md](connector-base.md);
  BatBase specifics: [batbase-client.md](batbase-client.md)
- GitHub Actions: CI on push/PR; Trusted Publishing on GitHub Release
  (see Release & version bump above)
