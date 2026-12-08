# Plan — Issue #63: Type the cellpy-facing code

## Goal

Let mypy check `processing/` and `batbase/`. Every function there is annotated: cellpy objects through small structural protocols, so cellpy is still not imported at runtime. `disallow_untyped_defs` is on for both packages, and ruff keeps it from regressing.

## Constraints

- **cellpy stays a lazy import:** the protocols are pure `typing.Protocol`s with no cellpy import at runtime (`tests/test_layers.py::test_batbase_and_processing_import_without_cellpy` must pass).
- **No behaviour change:** annotations and protocol definitions only, plus small `cast`s where a value comes from `getattr`. The golden tests (`test_json_contract.py`, `test_read_contract.py`, `test_mcp_tool_snapshot.py`) and `--help` stay identical.
- **No new dependency:** no `pandas-stubs`. `processing/` never imports pandas; it uses frames by duck typing.
- Out of scope: stubs for cellpy itself; typing `tests/`.

### Measured now (`main` bd1d0ff)

- `ruff --select ANN cellpy_connectors`:
  - **76** untyped arguments (ANN001);
  - **36** missing return types (ANN201 / ANN202);
  - **59** `Any` in signatures (ANN401). Many are new from #62's explicit `Any` for cell and frame.
  - 10 untyped `*args` / `**kwargs` (ANN002 / ANN003).
- mypy with `disallow_untyped_defs` for `processing.*` and `batbase.*`: **91 errors in 22 files**. The biggest groups:
  - the MCP tool modules (31: `server` and the nested `call(client)` functions);
  - `processing/readings.py` (13), `files.py` (8), `frames.py` (7), `read.py` (6).

### Prior art

- `client.SupportsRequest` (#3) and `processing.pipeline.ProcessingSource` / `backend.CellpyBackend` (#44): structural protocols are already the pattern.
- `processing.read.TableLayout` (#62).

## Approach

1. **`processing/cellpy_types.py` (new):** protocols for exactly what the code uses, no more:
   - `FrameLike`: `columns`, `__len__`, `__getitem__`, `index`;
   - `CellDataLike`: `summary`, `steps`, `raw`, `raw_data_files`, `meta_common`, `meta_test_dependent`, `external_links`, `_provenance` (read through `getattr`, so only the safe ones are declared);
   - `CellLike`: `data`, `cellpy_units`, `cell_name`, `add_soc(...)`, `save(...)`;
   - `ReadingLike`: `name`, `value`, `unit`, `cycle`, `note`.

   Attributes that may be missing are not declared; the code keeps its `getattr(..., None)`.
2. **Annotate `processing/`:** `cell` → `CellLike`, frames → `FrameLike`, readings → `ReadingLike`, and the injected callables get `Callable[...]` signatures. That replaces most of #62's `Any`.
3. **Annotate `batbase/`:**
   - the MCP `register_*` / `_add_*` functions take `server: MCPServer` (imported under `TYPE_CHECKING`, since `mcp` is an optional extra);
   - the nested `call(client: BatBaseClient)` functions get types;
   - `common.list_page` takes a `SupportsGet` protocol, so tests can keep passing fakes;
   - the CLI's private helpers get return types.
4. **JSON values:** a documented alias `JsonValue = Any`, in one place (`cellpy_connectors/client.py`), with a comment that API JSON is not modelled. It is used where a value is BatBase API JSON (`get` / `post` returns, MCP rows). Every other `Any` that stays gets `# noqa: ANN401 - <why>`.
5. **Enforce:**
   - `pyproject.toml` `[[tool.mypy.overrides]]` sets `disallow_untyped_defs = true` for `cellpy_connectors.processing.*` and `cellpy_connectors.batbase.*`. If the few core modules are cheap to add (`registry` 1, `client` 2 today), it goes on package-wide instead.
   - ruff `select` adds `ANN001`, `ANN201`, `ANN202` and `ANN401` for `cellpy_connectors/`, with `tests/` and `.issueflows/` exempted through `per-file-ignores`.

## Files to touch

- New: `cellpy_connectors/processing/cellpy_types.py`.
- Annotations in `cellpy_connectors/processing/*.py`, `cellpy_connectors/batbase/**/*.py`, `cellpy_connectors/client.py` (`JsonValue`), `registry.py`.
- `pyproject.toml`: mypy override(s), ruff ANN rules + per-file-ignores.
- `.issueflows/04-designs-and-guides/connector-base.md`: a "Typing" decision row.

## Test strategy

- `uv run mypy` clean with the new overrides; `uv run ruff check .` clean with the ANN rules.
- `ruff --select ANN001,ANN201,ANN202 cellpy_connectors`: from 112 to **0**. Each remaining ANN401 has a `noqa` with its reason, or uses `JsonValue`.
- `uv run pytest`: all pass, 0 warnings, golden files untouched.
- `test_batbase_and_processing_import_without_cellpy` passes; `--help` snapshot identical.

## Open questions

1. **Protocols, not `pandas-stubs` (recommended).** The code uses a handful of frame operations, cellpy objects are more than pandas, and stubs would add a dependency and push pandas types into code that never imports pandas. Alternative: `pandas-stubs` in the dev group and `pd.DataFrame` under `TYPE_CHECKING`.
2. **Enforce with ruff's ANN rules on the package (recommended).** Otherwise new untyped functions would only fail mypy in the two strict packages. Alternative: rely on the mypy overrides alone.
3. **One documented `JsonValue` alias for API JSON (recommended)** instead of a `noqa` on every JSON-returning function. Alternative: per-line `noqa: ANN401 - API JSON` everywhere, which is noisier but keeps `Any` visible.
