# Status — Issue #45: Split into processing / batbase layers

- [x] Done

Plan accepted with its three recommendations: core stays at top level; `extract_checkup_readings` in `processing/readings.py`; shims carry public names plus `_meta`. Implemented and closed via `/iflow-close` (PR to `main`, `Closes #45`).

## What's done

- **`cellpy_connectors/batbase/`** (all BatBase code): `client.py` (← `batbase.py`), `source.py` (← `batbase_source.py`), `cli.py` (← `batbase_cli.py`), `mcp/` (← `batbase_mcp/`), and from `batbase_results.py` / `reading_names.py`: `processing.py` (`ProcessResult`, `process_test`), `formats.py` (test rows, `--cellpy-targets`, `--files`, readings POST), `metadata.py` (`cell_metadata`), `reading_names.py` (rule format). `batbase/__init__.py` re-exports the old `cellpy_connectors.batbase` client API.
- **`cellpy_connectors/processing/`** (connector-neutral): `paths`, `memory`, `cellmeta`, `soc`, `files`, `slices`, `ingest`, `readings`, `read_options`, `frames`, `read`.
- **Core:** unchanged place; `ProcessingError` moved into `errors.py`.
- **Renames** (names now imported across modules become public): `_MIB→MIB`, `_bound_extract→bound_extract`, `_call_stamp→call_stamp`, `_column_values→column_values`, `_compact_ids_for_uris→compact_ids_for_uris`, `_cycle_mode→batbase_cycle_mode`, `_cycle_numbers→cycle_numbers`, `_cycle_source→cycle_source`, `_default_{add_soc_cell,add_soc_file,append,build,load,open_built,open_built_slices,save,stamp}→default_*`, `_distribution_version→distribution_version`, `_ensure_inside→ensure_inside`, `_file_stamp→file_stamp`, `_has_column→has_column`, `_import_rate_token→import_rate_token`, `_ingest_raws→ingest_raws`, `_json_scalar→json_scalar`, `_match_compact_test_ids→match_compact_test_ids`, `_meta→meta_json`, `_missing→is_missing`, `_positive_attr→positive_attr`, `_producer→producer`, `_run_in_child→run_in_child`, `_scratch_dir→scratch_dir`, `_stream_ingest→stream_ingest`, `_streamed_mode→streamed_mode`, `_streaming_chunks→streaming_chunks`, `_text→clean_text`, `_unit→cell_unit` (`unit` would shadow a local in `_summary_columns`).
- **Old paths** (`batbase_results`, `batbase_source`, `batbase_cli`, `reading_names`, `batbase_mcp` + submodules incl. `__main__`): explicit re-exports with `__all__`; `batbase_results._meta` kept for the BatBase repo's `.issueflows/00-tools/cellpy_reference_check.py`.
- **pyproject:** entry points → `batbase.source:BatBaseMetadataSource`, `batbase.client:SPEC`, script `batbase.mcp.__main__:main`.
- **Tests:** new `tests/test_layers.py` (processing never imports batbase; no cross-module `_name` imports; module size ≤ 620; old paths resolve; `_meta` kept; batbase + processing import without cellpy). Other tests: monkeypatch targets / private imports moved to the defining modules, entry-point strings updated. Plain imports stay on old paths (shim coverage).
- **Docs:** README "Package layout" + updated paths; `this-project.md`, `connector-base.md` (decision rows + alternatives + leftovers for #44), `batbase-client.md`, `batbase-results.md`, `batbase-metadata-source.md`, `batbase-user-mcp.md`.
- **Toolbox:** `.issueflows/00-tools/moved_defs_check.py` (+ index row); `chunk_rss_probe.py` imports the new path.
- **Hygiene:** `.gitignore` ignores rotated logs (`*.log.[0-9]*`); `cellpy_debug.log.1` (120k lines, written by test runs) was almost committed.

## Verification

- `uv run ruff check .` clean; `uv run mypy` clean (40 files).
- `uv run pytest`: 317 passed, 3 skipped (was 302; +15 in `test_layers.py`); warnings unchanged (75).
- `moved_defs_check.py`: 283 old definitions checked, 0 missing or different (imports ignored, renames applied). Sanity: an edited constant is reported.
- `cli_help_snapshot.py`: `--help` of all 9 commands byte-identical.
- Entry points load from the installed package; `batbase-mcp --help`, `python -m cellpy_connectors.batbase_mcp` and `python -m cellpy_connectors.batbase.mcp` work.
- Largest modules: `batbase/mcp/tools.py` 612 (unchanged), `processing/read.py` 531, `batbase/cli.py` 522.

## Known leftovers (for #44)

- `apply_cell_meta` / `stamp_meta_document` write the external link under the fixed key `"batbase"`; `processing/read.py` builds BatBase's `--files` row layout (`_batbase_table`). Moved unchanged; parameterising them is a behaviour change.
- Logger name of the processing code changed with the module (`cellpy_connectors.processing.cellmeta`, one debug message); the MCP logger keeps its explicit name. BatBase does not configure loggers by module name.

## Remaining work

- None for #45. Next in the connector order: #43 → #44 → #46 (#47 independent).
