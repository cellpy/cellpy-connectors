# Plan — Issue #42: Add ruff and mypy to CI and fix current findings

Run mode: `/iflow-run yolo` (confirmed by the user at pick; branch `claude/upbeat-pascal-3zjl8e`, full chain including squash-merge).

## Goal

CI fails on new lint or type errors, the current code passes both checks, and the version string lives in one place. No behaviour change.

## Constraints

- No behaviour change; all 282 tests must keep passing.
- `cellpy` stays an optional dependency; ruff/mypy go in the `dev` group only.
- Release workflow (`release.yml`) asserts `cellpy_connectors.__version__ == version("cellpy-connectors")`; keep that true.
- Complex-function refactors belong to #43–#46; here they only get a marked `noqa`.

### Prior art

- No `[tool.ruff]` / `[tool.mypy]` in `pyproject.toml`; no ruff/mypy in CI. `00-tools/` has nothing relevant (only `chunk_rss_probe.py`).
- Recent ruff (0.16) ships a wider default rule set than older releases, so "default rules" is version-dependent → pin the version and list rules explicitly.

## Approach

1. `uv add --dev ruff==0.16.9 mypy==2.4.1`.
2. `[tool.ruff]`: `target-version = "py313"`, `line-length = 120` (formatting not enforced in this issue: `ruff format` would rewrite most files and bury the review). `[tool.ruff.lint] select = E4, E7, E9, F, B, BLE, C90, I, RUF, S110, SIM, TRY004, UP, PLR0124, PLR1730`; `mccabe.max-complexity = 15`.
3. `ruff check --fix` for the safe fixes, then fix the rest by hand:
   - BLE001: keep intended broad catches (batch safety, CLI surface, optional-feature fallbacks) with `# noqa: BLE001 - <reason>`; narrow the others.
   - C901 (6 functions over 15): `# noqa: C901` + the follow-up issue number.
   - B008, TRY004, E741, PLR0124, RUF059, SIM*: fix in place without behaviour change.
4. `[tool.mypy]`: `python_version = "3.13"`, `files = ["cellpy_connectors"]`, `check_untyped_defs = true`, `warn_unused_ignores = true`; `ignore_missing_imports` only for untyped third-party modules that need it. Fix the reported errors (mostly `str | None` narrowing).
5. Single version source: `__version__ = importlib.metadata.version("cellpy-connectors")` in `cellpy_connectors/__init__.py`; `batbase_mcp/__init__.py` re-exports it. `pyproject.toml` keeps the static version (`uv version --bump` keeps working). Update the release note in `this-project.md`.
6. CI: add `uv run ruff check .` and `uv run mypy` steps before pytest.

## Files to touch

- `pyproject.toml`, `uv.lock` — dev deps, ruff and mypy config.
- `.github/workflows/ci.yml` — lint and type-check steps.
- `cellpy_connectors/**/*.py`, `tests/*.py` — lint and type fixes, `noqa` markers.
- `cellpy_connectors/__init__.py`, `cellpy_connectors/batbase_mcp/__init__.py` — version from metadata.
- `.issueflows/04-designs-and-guides/this-project.md` — lint/type commands and version note.

## Test strategy

- `uv run ruff check .` and `uv run mypy` exit 0.
- `uv run pytest` — all tests pass (282 passed, 3 skipped before the change).
- `uv build` + check that the built wheel's `__version__` matches `pyproject.toml`.

## Open questions

- None blocking. Line length 120 and "no `ruff format` yet" are choices made here; can be tightened in a later issue.
