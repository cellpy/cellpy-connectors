# Plan — Issue #45: Split into processing / batbase layers

## Goal

Make the line between connector-neutral cellpy processing and BatBase code visible in the package layout: all BatBase code in one subpackage `cellpy_connectors/batbase/`, connector-neutral processing in `cellpy_connectors/processing/`. Pure moves; old import paths keep working.

## Constraints

- Pure moves: no logic changes. The only edits inside moved code are import lines and `_x` → `x` renames for names that cross a module boundary. Reviewable with `git diff -M`.
- `processing/` must not import `cellpy_connectors.batbase` (or the old shim modules). Enforced by a test.
- No cross-module import of a `_`-prefixed name inside `cellpy_connectors/`.
- No module above ~600 lines. `batbase_mcp/tools.py` is 612 lines today and moves unchanged, which counts as "~600".
- CLI `--help` byte-identical (BatBase's worker parses it). cellpy stays a lazy import: nothing at module top level imports cellpy.
- Old paths kept as thin re-export modules: `cellpy_connectors.batbase`, `batbase_source`, `batbase_results`, `reading_names`, `batbase_mcp` (plus `batbase_mcp.__main__`, so `python -m cellpy_connectors.batbase_mcp` still works).
- External user found: the BatBase repo's `.issueflows/00-tools/cellpy_reference_check.py` imports the private `_meta` from `cellpy_connectors.batbase_results`. The shim keeps `_meta`.
- CRLF files keep CRLF (git mv keeps them; check `git diff --numstat` after edits).
- Out of scope: behaviour changes, typed models (#43), processing protocol (#44), settings (#46).

### Prior art

- `.issueflows/00-tools/cli_help_snapshot.py`: before/after `--help` comparison (reuse).
- #49 decision records in `04-designs-and-guides/connector-base.md`: registry and entry points; the README "Adding a connector" section documents `cellpy_connectors.registry` / `client` / `credentials` / `errors` as the plugin API.
- No existing import-boundary check (grep + toolbox checked). A new AST test is added.

## Approach

### Layout (new module ← where the code comes from)

```
cellpy_connectors/
  errors.py, client.py, credentials.py, registry.py, cli.py   core, unchanged place (see Q1)
  errors.py      + ProcessingError (from batbase_results; used by both layers)

  processing/                       connector-neutral, cellpy side
    paths.py       PATH_MAP_ENV_VAR, parse_path_map, local_path                 ~45
    memory.py      MemoryPolicy, its env vars/defaults, PEC_CSV, record_sizes,
                   run_in_child                                                 ~210
    cellmeta.py    CellMetadata, apply_cell_meta, GET_META_KEYS,
                   IDENTITY_META_KEYS, cellpy meta aliases                      ~90
    soc.py         soc_enabled/nominal/reanchor, reanchor_*, add_soc_columns,
                   default_add_soc_cell/file                                    ~250
    files.py       stamps, producer, write_cellpy, default save/load/build/
                   append, streaming switches, stamp_meta_document,
                   default_stamp, default_open_built                            ~260
    slices.py      cell slices of a cell-level file, compact-id matching,
                   default_open_built_slices                                    ~190
    ingest.py      CellpyTargetSpec (dataclass), plan_ingest, stamps_match,
                   stream_ingest + helpers, resolve_uri_paths, ingest_raws      ~260
    readings.py    ReadingOptions, ReadingNamesError, checkup support checks,
                   extract_checkup_readings, default/bound extract (see Q2)     ~260
    read_options.py  series/columns/cycles/max-rows parsing, SERIES constants   ~190
    read.py        read_cellpy, ReadResult and the frame helpers                ~560

  batbase/                          everything BatBase
    __init__.py    re-exports the old `cellpy_connectors.batbase` API
    client.py      ← batbase.py (BatBaseClient, SPEC, …)
    source.py      ← batbase_source.py; `_text` → `clean_text`, `_cycle_mode` → `batbase_cycle_mode`
    metadata.py    cell_metadata(row) + its BatBase-unit helpers               ~120
    formats.py     worker/API formats: raw_files, primary_cellpy_uri,
                   readings_payload, BULK_ENDPOINT, DEFAULT_SOURCE,
                   parse_cellpy_targets, read_targets_text, FilesTarget,
                   load_files_map                                               ~260
    processing.py  ProcessResult, process_test (the BatBase pipeline)           ~330
    reading_names.py  rule format: parse/validate JSON, load_reading_names_arg,
                   rules_for_test, rated-name helpers                           ~200
    cli.py         ← batbase_cli.py
    mcp/           ← batbase_mcp/ (server, session, tools, __main__)

  batbase_source.py, batbase_results.py, reading_names.py, batbase_cli.py,
  batbase_mcp/{__init__,__main__,server,session,tools}.py   thin re-exports
```

`cellpy_connectors/batbase.py` becomes the package `cellpy_connectors/batbase/`, so the path `cellpy_connectors.batbase` keeps working through `batbase/__init__.py`. That file re-exports only the client names (as today) and imports neither cellpy nor processing.

### Rules for the move

- Dependencies point one way: `batbase/` → `processing/` → core. `processing/` never imports `batbase/`.
- A name used across modules after the split becomes public: drop the underscore (e.g. `_default_open_built` → `default_open_built`, `_file_stamp` → `file_stamp`, `_match_compact_test_ids` → `match_compact_test_ids`). Names used inside one module stay private.
- Shims list explicit names with `__all__` (no star imports): the module's public names as before, plus `_meta` in `batbase_results`.
- `pyproject.toml` entry points move to the new paths: `cellpy.metadata_sources` → `cellpy_connectors.batbase.source:BatBaseMetadataSource`, `cellpy_connectors.connectors` → `cellpy_connectors.batbase.client:SPEC`, `batbase-mcp` → `cellpy_connectors.batbase.mcp.__main__:main`.
- Module docstrings: the long `batbase_results` docstring is split along with the code: pipeline steps go to `batbase/processing.py`, and each processing module gets the paragraph about itself.

### Order

1. Snapshot `--help` (cli_help_snapshot) and record the top-level definitions of the old modules (for the move check).
2. `git mv` the whole files first so git tracks the renames: `batbase.py` → `batbase/client.py`, `batbase_source.py` → `batbase/source.py`, `batbase_cli.py` → `batbase/cli.py`, `batbase_mcp/*` → `batbase/mcp/*`, `reading_names.py` → `batbase/reading_names.py`, `batbase_results.py` → `batbase/processing.py`.
3. Cut the processing modules out of `batbase/processing.py` and `batbase/reading_names.py`; move the format and metadata parts to `formats.py` / `metadata.py`.
4. Fix imports, apply the `_x` → `x` renames, and add the shims and `__init__`s.
5. Point tests at the new paths where they monkeypatch (patching a shim does not reach the defining module): `reanchor_supported`, `_streaming_chunks`, `read_cellpy`, `process_test`, `batbase_cli._client`, `batbase_mcp.session`. Plain imports may stay on the old paths, which also tests the shims.
6. Update docs: `this-project.md` (layout), `connector-base.md` (decision record: layers, shims, alternatives), the `batbase-*.md` / `reading-names.md` path lines, and a README layout paragraph.

## Files to touch

- `cellpy_connectors/batbase_results.py`: split into `processing/*` and `batbase/{processing,formats,metadata}.py`, then becomes a shim.
- `cellpy_connectors/reading_names.py`: split into `processing/readings.py` + `batbase/reading_names.py`; becomes a shim.
- `cellpy_connectors/batbase.py`, `batbase_source.py`, `batbase_cli.py`, `batbase_mcp/*`: moved into `batbase/`; the old paths become shims.
- `cellpy_connectors/errors.py`: + `ProcessingError`.
- New: `processing/__init__.py` (docstring only), `batbase/__init__.py`.
- `pyproject.toml`: entry-point and script paths.
- `tests/*`: monkeypatch targets only (see Order, step 5). New: `tests/test_layers.py`.
- Docs listed in Order, step 6. Toolbox: `.issueflows/00-tools/moved_defs_check.py` + index row.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: same pass count plus the new tests; warning count unchanged.
- New `tests/test_layers.py` (AST, no imports executed):
  - no module under `processing/` imports `cellpy_connectors.batbase*`, `cellpy_connectors.reading_names` or `cellpy_connectors.batbase_results`/`batbase_source`/`batbase_cli`/`batbase_mcp`;
  - no `from cellpy_connectors… import _name` anywhere in the package;
  - no package module over 620 lines;
  - every old path still imports, its `__all__` names resolve, and `batbase_results._meta` exists;
  - importing `cellpy_connectors.batbase` or `cellpy_connectors.processing.*` does not import cellpy (checked in a subprocess with `sys.modules`).
- Move check (new toolbox script `moved_defs_check.py`): every top-level def/class of the old modules exists exactly once in the new tree with an identical AST, modulo the listed renames and import lines. Run before commit and record the result in the status file.
- `cli_help_snapshot.py` before/after: byte-identical `--help`.
- Entry points: after `uv sync`, `importlib.metadata` resolves the three entry points and `batbase-mcp --help` (or the module's `main` import) works.

## Open questions

1. **Core stays at top level (recommended).** The issue sketches a `core/` package. I recommend keeping `errors`, `client`, `credentials`, `registry`, `cli` where they are. #49 documented them in the README as the plugin API (`from cellpy_connectors.registry import ConnectorSpec`), and moving them would mean four more shims plus churn for plugin authors. The layers stay just as clear: core = top-level modules, plus `processing/` and `batbase/`. Alternative: `core/` with shims.
2. **`extract_checkup_readings` goes to `processing/readings.py` (recommended).** It turns rule dicts into `checkup_readings` keywords, so it is the cellpy side. The BatBase part is the JSON format and how it is keyed per test (`batbase/reading_names.py`). The rule dict shape then becomes processing's input contract; #43 makes it a typed `ReadingRule`. Alternative: keep all reading-name code in `batbase/`; processing would then only do rule-free extraction.
3. **Shim contents.** Public names plus `_meta` (the only private name used outside this repo, found in the BatBase repo). Other private names are dropped from the old paths. Alternative: re-export every old top-level name, private ones included.
