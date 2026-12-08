# Plan — Issue #104: Raise the last modules below 97% coverage (epic #92 review finding; non-yolo lane, merge)

## Goal

`cli.py` (87%), `batbase/client.py` (94%), `batbase/reading_names.py` (94%), `processing/readings.py` (95%), `batbase/mcp/__main__.py` (96%) and `batbase/mcp/__init__.py` (71%) each at ≥ 97%. No behaviour change.

## Approach

- **`tests/test_connector_plugins.py`** (CLI):
  - a CLI factory that returns something other than a Typer app (a warning, and the rest of the CLI still works);
  - `configure` when storing the secret fails (exit 1, the message);
  - `configure` of an unknown connector when none is registered.
- **`tests/test_edge_paths.py`** (new):
  - client: the token request failing in transit, a token response that is not JSON or lacks `access_token`, a POST answered with non-JSON, and `iter_rows` following an absolute `next` link;
  - reading names: `single_test_rules` for a name list / several tests with and without test 0, a missing rules file path, `rules_for_test(None, …)`;
  - readings: `bound_extract` turning a reading-name error into `ProcessingError`, and `checkup_supports` when `checkup_readings` will not import;
  - MCP: the package-level lazy `build_server`.
- **Unreachable code:**
  - `processing/readings.py` `_default_extract` has no caller since the pipeline took `bound_extract` (#44), so it is removed;
  - `batbase/mcp/__main__.py`'s `if __name__ == "__main__":` line runs only under `python -m`, in a process that coverage does not track. It gets the standard `# pragma: no cover`.

## Test strategy

Coverage measured per module; every message asserted; golden files and `--help` unchanged; ruff, mypy and pytest pass, with 0 warnings.
