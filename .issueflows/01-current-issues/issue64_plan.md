# Plan — Issue #64: Deprecate the old import paths and the test adapters

## Goal

The pre-#45 import paths warn when imported, naming their replacement and the removal version. The package's own tests use the current API directly, and the two adapters that kept the old call styles alive (`tests/_process.py`, and the local `read_cellpy` in `tests/test_batbase_read.py` from #62) are removed.

## Constraints

- **Removal version: 0.4.0.** The current version is 0.2.0, so 0.3.x ships the warnings. Nothing is removed in this issue.
- **No output change:** the golden files (`json_contract.txt`, `read_contract.txt`, `mcp_tools.json`) and `--help` stay identical. The test rewrite changes how a test calls the pipeline, not what it asserts.
- **0 warnings:** the test run stays warning-free. Since #65, `error::DeprecationWarning:cellpy_connectors(\..*)?$` turns a deprecation raised *from this package* into an error. So no package module may import an old path, and the compatibility tests catch the warnings with `pytest.warns`.
- **`python -m cellpy_connectors.batbase_mcp` keeps working** (with the warning) until removal.
- Out of scope: deleting the old paths (0.4.0); the `batbase-mcp` script, which already points at the new path.

### Prior art

- **Old-path modules (#45, #46, #47):** `cellpy_connectors/batbase_results.py`, `batbase_source.py`, `batbase_cli.py`, `reading_names.py`, `batbase_mcp/{__init__,__main__,server,session,tools}.py`.
- **Adapters:**
  - `tests/_process.py` (#44, #46): old keywords → pipeline; used by 7 test modules;
  - `tests/test_batbase_read.py` local `read_cellpy` / `_RowsView` (#62): 12 calls.
- **Test helpers built on the adapters:**
  - `_process(...)` in `test_batbase_results.py` (19 calls), `test_memory_policy.py` (14) and `test_streaming_ingest.py` (11);
  - plus 32 direct `process_test(...)` calls.
- `pyproject.toml` `filterwarnings` (#65).
- **External user:** the BatBase repo's `.issueflows/00-tools/cellpy_reference_check.py` imports `cellpy_connectors.batbase_results._meta`.

## Approach

### 1. Deprecation warnings

Each old-path module calls one helper, `cellpy_connectors._deprecated.warn_moved(__name__, "cellpy_connectors.batbase.processing / …")`, at the top. The helper does `warnings.warn(f"{old} is deprecated and will be removed in 0.4.0; import from {new} instead.", DeprecationWarning, stacklevel=3)`, which attributes the warning to the importing module (Python skips the import machinery's frames). The `batbase_mcp` submodules each name their own `batbase.mcp.*` replacement.

### 2. Tests on the current API

A one-off migration script (scratch, not committed) rewrites each call through the AST, using its source spans:
- the cellpy callables `load=`, `save=`, `build=`, `append=`, `open_built=`, `open_built_slices=`, `stamp=`, `add_soc_cell=` / `add_soc_file=`, `run_isolated=` → one `DefaultCellpyBackend(...)` argument;
- `path_map=`, `dry_run=`, `cellpy_root=` → `ProcessSettings.from_env(...)`, which reads the `CELLPY_CONNECTORS_*` settings from the monkeypatched environment, as the adapter did. `memory=` → `dataclasses.replace(..., memory=...)`;
- `cellpy_target="…"` → `target=CellpyTargetSpec(target="…")`; `source=` → `BatBaseProcessingSource(client, label=…)`; `reading_names=` / `reading_options=` → `extract=reading_extract(...)`.

The per-file `_process` helpers keep their test-specific defaults (e.g. a fake `load` returning `"cell"`) but take `backend=` / `target=` / `settings=` in the new terms. Their defaults are merged into the `DefaultCellpyBackend` the script builds, so every call keeps exactly the parts it had.

Where the adapter read `CELLPY_BATBASE_PATH_MAP` for a missing `path_map`, the script checks that the test passed one; if none did, it uses `BatBaseSettings.from_env().path_map()` explicitly.

The `read_cellpy` calls in `test_batbase_read.py` become `ReadInput` / `ReadRequest` / `FilesRowsLayout` calls, with `files_row_json` where the row JSON is asserted. `tests/_process.py` is deleted, along with its `add_soc_columns` helper: those calls pass `soc=ProcessingSettings.from_env().soc` directly.

Plain imports of old paths in tests move to the new modules.

### 3. Compatibility tests

`tests/test_old_import_paths.py`, one parametrized test per old path:
- drop the module (and the `batbase_mcp` parent) from `sys.modules`, then import it inside `pytest.warns(DeprecationWarning, match="<old> is deprecated … removed in 0.4.0 … import from <new>")`;
- check its `__all__` names still resolve, and that `batbase_results._meta is processing.read.meta_json`;
- run `python -m cellpy_connectors.batbase_mcp --help` in a subprocess: exit 0, and the warning on stderr.

`tests/test_layers.py::test_old_import_paths_still_resolve` moves into this file, since it would now warn.

A guard test checks that no `cellpy_connectors/` module (outside the old-path modules themselves) imports an old path.

### 4. Docs and changelog

- `connector-base.md` "Old paths" row: deprecated in 0.3, removed in 0.4.0.
- README package-layout paragraph: the same.
- The changelog trailer says what is deprecated and the removal version; `HISTORY.md` is filled from the trailer at release.

### 5. The BatBase repository (see Q1)

`cellpy_reference_check.py` keeps working, but with the warning. It needs `from cellpy_connectors.processing.read import meta_json` once BatBase's environment has cellpy-connectors ≥ 0.3.

## Files to touch

- New: `cellpy_connectors/_deprecated.py`, `tests/test_old_import_paths.py`.
- Old-path modules (warning line + docstring): `batbase_results.py`, `batbase_source.py`, `batbase_cli.py`, `reading_names.py`, `batbase_mcp/*.py`.
- Tests:
  - `test_batbase_results.py`, `test_memory_policy.py`, `test_streaming_ingest.py`, `test_cell_metadata.py`, `test_reading_names.py`, `test_json_contract.py`, `test_batbase_read.py` (call sites, helpers, imports);
  - `test_read_contract.py`, `test_ingest_plan.py`, `test_reading_rules.py`, `test_batbase_source.py`, `test_batbase_mcp.py`, `test_batbase_mcp_tools.py` (imports);
  - `test_layers.py` (the old-path test moves out);
  - delete `tests/_process.py`.
- `README.md`, `.issueflows/04-designs-and-guides/connector-base.md`.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass, **0 warnings**.
- The test count is unchanged, apart from the new compatibility tests (and the one that moves). The golden data files are unchanged, and `--help` is identical.
- `grep` finds:
  - no `tests._process` and no `cellpy_connectors.(batbase_results|batbase_source|batbase_cli|reading_names|batbase_mcp)` import in `tests/`, apart from `test_old_import_paths.py`;
  - none in `cellpy_connectors/` outside the old-path modules.

## Open questions

1. **The BatBase repository.** Its tool imports `batbase_results._meta`, which will warn from 0.3 and break in 0.4.0. I recommend filing a short issue in `ife-bat/batbase` (repo access is in this session's scope) that describes the change and the version condition, rather than a PR: BatBase pins its own cellpy-connectors version, and the import can only switch once that pin reaches 0.3. Alternatives: a PR now with a fallback import (`try: processing.read.meta_json / except ImportError: batbase_results._meta`), or nothing (you handle it).
2. **Removal version: 0.4.0 (recommended)**, i.e. one minor release with warnings. Alternative: 1.0.
3. **Keep per-file test helpers in the new terms (recommended)** rather than spelling out source / backend / settings at all 76 call sites. The helpers then only hold test defaults (fake `load`, empty path map), not old call styles. Alternative: fully explicit calls.
