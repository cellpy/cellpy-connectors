# Plan — Issue #55: Split `batbase/mcp/tools.py` per tool area

## Goal

Split the 686-line `tools.py` so that no module is over 620 lines, `register()` loses its `noqa: C901`, and the `LONG_MODULES` exception leaves `tests/test_layers.py`. MCP clients see exactly the same tools.

## Constraints

- **Pure move:** tool names, arguments, docstrings, annotations, input schemas and JSON output are unchanged. Edits inside moved code are limited to imports and the helper renames below.
- **Layer rule (#45):** no cross-module import of `_`-prefixed names, so helpers used by several modules become public in the module that owns them.
- `from cellpy_connectors.batbase_mcp.tools import BATBASE_API_PAGE_SIZE, READ_ONLY, register` keeps working. So do `cellpy_connectors.batbase.mcp.tools.register` / `READ_ONLY` / `BATBASE_API_PAGE_SIZE`.
- No new `noqa: C901`.

### Prior art

- `tests/test_batbase_mcp_tools.py` (#47) calls every tool with a fake client: it shows each tool still behaves the same after the move.
- `.issueflows/00-tools/moved_defs_check.py` (#45) compares top-level definitions before and after a move. Here the moved code is mostly *nested* functions inside `register()`, so the tool snapshot below is the stronger check. The move check still covers the module-level helpers.
- `tests/test_layers.py`: the size limit and the private-import rule.

## Approach

1. **Snapshot first** (committed and passing before the split): `tests/test_mcp_tool_snapshot.py` + `tests/data/mcp_tools.json`. The file holds, for each tool of `build_server()`, its name, description, input schema and annotations. The JSON is written once by a `--regen` path, as `test_json_contract.py` does.
2. **Helpers** → `batbase/mcp/common.py` (about 190 lines): `READ_ONLY`, `DATA_TAG`, `ERROR_MESSAGE_MAX`, `BATBASE_API_PAGE_SIZE`, `headers`, `entity_id`, `project_ref`, `project_summary`, `page`, `list_page`, `public_error_message` and `run_tool`. The leading underscore is dropped where the name is now imported by another module. `_run` becomes `run_tool`, so it doesn't shadow other names; `_MISSING` stays private in `common`.
3. **Tool modules**, each with `register_*(server)`:
   - `tools_projects.py`: `bb_whoami`, `bb_list_projects`, `bb_find_cells`, `bb_get_cell`, `bb_search`;
   - `tools_tests.py`: `bb_list_tests`, `bb_get_test`, `bb_list_files`, `bb_list_readings`;
   - `tools_materials.py`: `bb_list_protocols`, `bb_get_protocol`, `bb_list_slurries`, `bb_get_slurry`;
   - `tools_data.py`: `bb_cellpy_status`, `bb_summary_preview`.
4. **`tools.py`** becomes a short module: `register(server)` calls the four `register_*` functions in today's tool order, and it re-exports `READ_ONLY` and `BATBASE_API_PAGE_SIZE`. The registration order is part of the snapshot.
5. **Tests:**
   - helper tests import from `common` (`page`, `entity_id`, `project_summary`, `list_page`, `DATA_TAG`);
   - patches of `client_for` move to `common`, where `run_tool` calls it;
   - `time.sleep` is patched on `tools_data`'s `time`;
   - `LONG_MODULES` and its comment are removed from `test_layers.py`.
6. **Docs:** one line in `batbase-user-mcp.md` on the module layout.

## Files to touch

- New: `cellpy_connectors/batbase/mcp/common.py`, `tools_projects.py`, `tools_tests.py`, `tools_materials.py`, `tools_data.py`; `tests/test_mcp_tool_snapshot.py`, `tests/data/mcp_tools.json`.
- `cellpy_connectors/batbase/mcp/tools.py` (short), `cellpy_connectors/batbase_mcp/tools.py` (unchanged exports).
- `tests/test_batbase_mcp.py`, `tests/test_batbase_mcp_tools.py` (helper imports, patch targets), `tests/test_layers.py`.
- `.issueflows/04-designs-and-guides/batbase-user-mcp.md`.

## Test strategy

- `uv run ruff check .`, `uv run mypy`, `uv run pytest`: all pass.
- The tool snapshot passes before and after, with `tests/data/mcp_tools.json` untouched by the split commit.
- All 32 tool tests from #47 pass. Only their patch targets and helper imports change, not their expectations.
- MCP coverage stays at or above #47's (95 %), measured with `uv run --with coverage`.
- `test_layers.py`, without `LONG_MODULES`, passes: every module is at or below 620 lines and there are no private cross-imports.
- `grep "noqa: C901"` finds none in the package.

## Open questions

- None. The issue leaves names and grouping to the implementer; I use the issue's grouping, with `bb_whoami` and `bb_search` under projects / cells. `tools.py` stays the public entry point, so `server.py` and the old import path need no change.
