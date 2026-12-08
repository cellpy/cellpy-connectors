# Status — Issue #63: Type the cellpy-facing code

- [x] Done

Plan accepted with its three recommendations: protocols, not `pandas-stubs`; enforce with ruff's annotation rules; one documented `JsonValue` alias. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #63`).

## What's done

- **`processing/cellpy_types.py` (new):** structural protocols, with no cellpy or pandas import:
  - `FrameLike` (columns, index, empty, iloc, len, item access, drop, reset_index, to_parquet);
  - `CellDataLike` / `CellLike` (`.data.summary`, `.data.steps`);
  - `SupportsSave`, `SupportsAddSoc`;
  - `ReadingLike` (name, value, unit, cycle, note).
- **`client.JsonValue`:** a documented alias for API JSON. It is used for `get` / `post` returns, MCP rows and pages, parsed `--cellpy-targets` / `--reading-names` values, and BatBase row fields.
- **Every function in the package is annotated:**
  - cells are `CellLike` / `SupportsSave` / `SupportsAddSoc`, or `object` where they are only read through `getattr`;
  - frames are `FrameLike`; readings are `ReadingLike` (`Checkup = Callable[..., list[ReadingLike]]`);
  - in the MCP tools, `server: MCPServer` (under `TYPE_CHECKING`, since `mcp` is an optional extra) and `call(client: BatBaseClient) -> dict[str, Any]`;
  - `list_page` takes `SupportsGet`; `run_tool` / `run_in_child` are generic;
  - `BatBaseProcessingSource` takes a `BatBaseApi` protocol (`get` / `post`);
  - `frames.JsonScalar` for JSON scalars.
- **A real mismatch found and fixed:** the `CellpyBackend` protocol (#44) declared settable attributes, which the frozen `DefaultCellpyBackend` does not have. `Any` had hidden it until the CLI's `_backend()` was typed. Its members are now read-only properties.
- **Enforcement:**
  - `pyproject.toml` mypy `disallow_untyped_defs = true`, package-wide, since the core modules turned out cheap;
  - ruff selects `ANN001`, `ANN201`, `ANN202`, `ANN401`, with `allow-star-arg-any` for pass-through `*args` / `**kwargs`, and `tests/**` and `.issueflows/**` exempt.
- **Docs:** `connector-base.md` Typing row.

## Verification

- `uv run mypy`: clean with `disallow_untyped_defs` package-wide (52 files). `uv run ruff check .`: clean with the ANN rules.
- `ruff --isolated --select ANN001,ANN201,ANN202 cellpy_connectors`: **0** (was 112 on `main` before this issue; 121 when the issue was written).
- **7** bare `Any` in signatures remain, each with `noqa: ANN401` and a reason: 5 pandas values in `FrameLike` / `json_scalar`, and the loaded `CellpyCell` plus its `unit_scaler_from_raw` result in `slices._CellSlice`. (59 before.)
- `uv run pytest`: 450 passed, 3 skipped, 0 warnings. The golden files (`json_contract.txt`, `read_contract.txt`, `mcp_tools.json`) are unchanged; `--help` is identical.
- Importing `processing.cellpy_types`, `processing.read`, `batbase.processing` and `batbase.mcp.tools` does not import cellpy.

## Remaining work

- None for #63. Open: #64 (deprecate the old import paths and the test adapters).
