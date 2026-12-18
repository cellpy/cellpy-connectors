# Issue #112 status

- [x] Done

Publish label: publish:0.5.0 (user said yes to a 0.5.0 PyPI release on merge, 2026-12-18). Version bumped 0.4.3 -> 0.5.0 (`uv version --bump minor`); HISTORY.md has the 0.5.0 section (and the old Unreleased block is now 0.4.3, which shipped it).

## Done

- `batbase-mcp --stdio` (logs to stderr); server instructions; Skills extension.
- New tools: `bb_lookup`, `bb_search_guides`, `bb_get_guide`; resources `batbase://llms.txt`, `batbase://guides/{slug}`, `skill://batbase-{slug}/SKILL.md`.
- Filters: `bb_find_cells` status / cell_type / campaign; `bb_list_tests` cell / project / batch / campaign. `bb_whoami` via `/api/me/` with fallback.
- `BatBaseClient.get_text`.
- Tests: `tests/test_batbase_mcp_guides.py` (14), `tests/test_batbase_mcp_stdio.py` (real subprocess over stdio against a stub BatBase), snapshot regenerated. Full suite 902 passed, 6 skipped; ruff and mypy clean.
- Docs: README, `docs/batbase-mcp.md` (client config blocks, guides/skills), design note `batbase-user-mcp.md`.

## After merge

- Create GitHub release `v0.5.0` on main (triggers `release.yml` -> PyPI).
- BatBase #1431: install guide + Docker end-to-end test against a real BatBase.
