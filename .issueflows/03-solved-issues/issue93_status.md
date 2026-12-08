# Status — Issue #93: Test and simplify MCP list_page paging

- [x] Done

Run hands-off in epic #92, stage 1 (`/iflow-run auto 92`). Closed via `close yolo`.

## What's done

- **Spec correction:** the two 404 paths were already tested (`test_batbase_mcp.py`). The real gaps were:
  - a non-integer `count`;
  - an API page with no rows after the skip;
  - `_page` for plain-list and single-object payloads;
  - `_headers`, the `entity_id` / `project_ref` fallbacks, and `run_tool`'s `items` count.
- **Tests first** (commit `3b527df`): `tests/test_mcp_common.py`, 34 tests with fake DRF pages. They cover:
  - logical page → API page / skip for several sizes, end of data, an empty page, clamping, filters on every call;
  - a missing / non-integer / text `count`;
  - payload shapes and the row helpers, headers, and the `run_tool` audit row count.

  Two expectations were corrected to today's behaviour: a page whose API page has no `next` makes no further call; a page far beyond the data gets `count: None`, because the 404 comes before any page.
- **Refactor:** `list_page` → `_window` (pure), `_collect`, `_fetch` (the 404 rule, documented) and `_api_count`. The returned rows and meta are unchanged.

## Verification

- `list_page` C (16) → A; highest in `mcp/common.py` B (9). Coverage 88% → 100%.
- `tests/data/mcp_tools.json` is unchanged. 785 passed, 0 warnings, the same with `-W error::DeprecationWarning`. ruff and mypy are clean.

## Remaining work

- None for #93.
