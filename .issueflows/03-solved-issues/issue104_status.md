# Status — Issue #104: Raise the last modules below 97% coverage

- [x] Done

A stage 2 review finding of epic #92 (the epic goal "coverage ≥ 97% in every module with logic"). Run hands-off on the non-yolo lane (`nonyolo: merge`), review loop 1 of 2.

## What's done

- **Tests:**
  - `tests/test_edge_paths.py` (16):
    - client: the token request failing in transit, three unexpected token responses, a non-JSON POST answer, `iter_rows` following an absolute `next`, `whoami` with and without auth;
    - reading names: `single_test_rules` for every shape, a missing rules file (3 path forms), an empty name list, `rules_for_test(None, …)`;
    - readings: `bound_extract` turning a reading-name error into `ProcessingError`; `checkup_supports` without `checkup_readings`;
    - MCP: the package's lazy `build_server`.
  - `tests/test_connector_plugins.py` (+3): a CLI factory returning no Typer app (warning, CLI still works), `configure` when the secret cannot be stored (exit 1, the message, the secret not echoed), and `configure` with no connectors registered.
- **Dead code removed:** `processing/readings.py` `_default_extract` had no caller since the pipeline took `bound_extract` (#44).
- **`# pragma: no cover`** on `batbase/mcp/__main__.py`'s `if __name__ == "__main__":` line: it runs only under `python -m`, which still works (checked).
- **Spec correction:** `client.py`'s last two untested lines were `whoami`, not paging.

## Verification

| Module | Before | After |
| --- | --- | --- |
| `cli.py` | 87% | 100% |
| `batbase/client.py` | 94% | 100% |
| `batbase/reading_names.py` | 94% | 100% |
| `processing/readings.py` | 95% | 100% |
| `batbase/mcp/__main__.py` | 96% | 100% |
| `batbase/mcp/__init__.py` | 71% | 100% |

- No module with logic is below 97%; the total is 99%.
- 863 passed, 0 warnings. ruff and mypy are clean. The golden files are unchanged.

## Remaining work

- None for #104.
