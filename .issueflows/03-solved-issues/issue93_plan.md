# Plan — Issue #93: Test and simplify MCP list_page paging (yolo, epic #92 stage 1)

## Goal

`list_page` (C 16) and everything in `batbase/mcp/common.py` at radon B or better, coverage 88% → ≥ 97%, `tests/data/mcp_tools.json` unchanged.

## Correction to the spec

The two 404 paths are already tested in `tests/test_batbase_mcp.py` (`test_list_page_past_end_returns_empty_not_error`, `test_list_page_api_page_one_404_still_raises`). The untested lines on `main` bad44e6 are:
- the non-integer `count` (137–138);
- an API page with no rows after the skip (143–144);
- `_page` for a plain list and for a single object (87–88, 94);
- `_headers` with a context (51–52);
- the `entity_id` / `project_ref` fallbacks (58, 62, 68);
- `run_tool`'s `items` count (179).

## Approach

1. **Tests first,** in their own commit: `tests/test_mcp_common.py`, with `importorskip("mcp")`. They use a recording fake client, and cover:
   - the window (logical page / size → first API page and skip) for sizes below, equal to and above the API size;
   - rows across API pages; the end of the data (no `next`); an empty page;
   - `count` missing / non-integer, where `next` comes from the rows;
   - `_page` for list, DRF and single payloads;
   - `entity_id`, `project_ref` and `project_summary` for each row shape;
   - `_headers` with and without a context;
   - `run_tool`'s audit row count from `count` or `items`.
2. **Refactor:** `list_page` → `_window(page, size, api_size)` (pure), `_api_count(meta)`, and a short collection loop (`_collect`). Every returned value is unchanged.

## Test strategy

The new tests and `test_batbase_mcp*.py` pass before and after. `mcp_tools.json` is unchanged. ruff, mypy and pytest pass, with 0 warnings.
