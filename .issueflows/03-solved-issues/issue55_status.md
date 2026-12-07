# Status — Issue #55: Split `batbase/mcp/tools.py` per tool area

- [x] Done

Plan accepted. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #55`).

## What's done

- **Snapshot first** (ec613ab): `tests/test_mcp_tool_snapshot.py` + `tests/data/mcp_tools.json`. For each of the 15 tools, in registration order, it records the name, title, description, input / output schemas and annotations. It passed before the split, and its file is unchanged since.
- **`batbase/mcp/common.py`:** `READ_ONLY`, `DATA_TAG`, `BATBASE_API_PAGE_SIZE`, `entity_id`, `project_ref`, `project_summary`, `list_page`, `run_tool` (public, because other modules import them). `_headers`, `_page`, `_public_error_message`, `_ERROR_MESSAGE_MAX` and `_MISSING` stay private.
- **Tool modules,** in the order clients list the tools:
  - `tools_projects` (whoami, projects, cells);
  - `tools_tests` (list / get test);
  - `tools_materials` (protocols, slurries);
  - `tools_data` (readings, files, cellpy status, summary preview);
  - `tools_search` (`bb_search`).

  Each module has a public `register_*` that calls one `_add_<tool>(server)` per tool.
- **`tools.py`** is now 25 lines: `register()` calls the five `register_*`, and it re-exports `READ_ONLY` and `BATBASE_API_PAGE_SIZE`. The old `batbase_mcp.tools` path works unchanged.
- **Tests:** helper imports and patch targets point at `common` (`client_for`, `audit`) and at `tools_data.time`; the expectations are unchanged. `LONG_MODULES` and its comment are removed from `tests/test_layers.py`.
- **Docs:** `batbase-user-mcp.md` module-layout paragraph.

## Verification

- `uv run ruff check .` clean, with no `noqa: C901` left anywhere in the package (the largest function is complexity 11); `uv run mypy` clean (50 files).
- `uv run pytest`: 424 passed, 3 skipped (was 423; +1 snapshot test).
- The snapshot (`tests/data/mcp_tools.json`) is unchanged by the split.
- **AST check:** all 15 tool functions and 8 helpers are identical to the pre-split code after the renames (`_DATA_TAG`→`DATA_TAG`, `_entity_id`→`entity_id`, `_project_ref`→`project_ref`, `_project_summary`→`project_summary`, `_list_page`→`list_page`, `_run`→`run_tool`).
- Largest MCP module: `tools_data.py` 235 lines; no module in the package is over 620.
- MCP coverage 96 % (was 95 %).

## Notes

- **Grouping differs from the issue's example**, on purpose. Today's registration order interleaves the areas, so readings and files sit in `tools_data` and `bb_search` gets its own module. That keeps every group contiguous, and the tool order clients see stays unchanged (pinned by the snapshot).
- **Per-tool `_add_<tool>` functions:** the nested tool definitions count toward their enclosing function's complexity, and `bb_cellpy_status` + `bb_summary_preview` together reached 20. One small function per tool keeps every function at 11 or less without restructuring any tool body.

## Remaining work

- None for #55. All open issues of the refactoring series are done.
