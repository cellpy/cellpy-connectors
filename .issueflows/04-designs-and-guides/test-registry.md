# Test registry

Living index of notable tests for the optional **essential tests** paradigm
(see [essential-tests.md](./essential-tests.md)). Seeded once by issue-flow;
**never overwritten** on `issue-flow update` — agents and humans grow the table.

When `[issueflow].essential_tests` is true, `/iflow-close` / `/iflow-build`
(per `essential_review`) should add or update rows for tests **touched by the
current issue**. `/iflow-doctor` may audit the whole suite against this table.

| Test (node id or path::name) | Essential? | Always? | Code under test | Issue | Notes / demote? |
| --- | --- | --- | --- | --- | --- |
| tests/test_cli.py::test_package_imports | no | | cellpy_connectors | #4 | First suite; no essential marker configured |
| tests/test_cli.py::test_entry_point_is_declared | no | | pyproject entry point | #4 | |
| tests/test_cli.py::test_ping_via_app | no | | cellpy_connectors.cli | #4 | |
| tests/test_cli.py::test_cellpy_help_lists_connectors_without_import | no | | cellpy mount | #4 | skips without CellpyCLIGroup |
| tests/test_cli.py::test_cellpy_connectors_ping | no | | cellpy mount | #4 | skips without CellpyCLIGroup |
| tests/test_cli.py::test_import_cellpy_does_not_import_connectors | no | | cellpy import | #4 | skips without cellpy |
| tests/test_cli.py::test_entry_point_loads_typer_app | no | | cellpy_connectors.cli | #4 | |
| tests/test_cli.py::test_configure_unknown_name | no | | cellpy_connectors.cli | #1 | lists shipped connectors (batbase) |
| tests/test_cli.py::test_configure_stores_without_echoing_the_secret | no | | cellpy_connectors.cli | #3 | fake keyring |
| tests/test_credentials.py::test_explicit_beats_environment | no | | cellpy_connectors.credentials | #3 | |
| tests/test_credentials.py::test_explicit_secretstr_is_kept | no | | cellpy_connectors.credentials | #3 | repr hides the value |
| tests/test_credentials.py::test_empty_explicit_falls_through_to_env | no | | cellpy_connectors.credentials | #3 | |
| tests/test_credentials.py::test_environment_beats_keyring | no | | cellpy_connectors.credentials | #3 | |
| tests/test_credentials.py::test_keyring_when_env_unset | no | | cellpy_connectors.credentials | #3 | |
| tests/test_credentials.py::test_missing_keyring_is_not_configured | no | | cellpy_connectors.credentials | #3 | NoKeyringError |
| tests/test_credentials.py::test_store_secret_writes_keyring | no | | cellpy_connectors.credentials | #3 | |
| tests/test_credentials.py::test_store_secret_without_backend | no | | cellpy_connectors.credentials | #3 | |
| tests/test_client.py::test_session_retries_idempotent_methods_only | no | | cellpy_connectors.client | #3 | no live HTTP |
| tests/test_client.py::test_401_is_auth_error | no | | cellpy_connectors.client | #3 | |
| tests/test_client.py::test_500_is_connector_error | no | | cellpy_connectors.client | #3 | |
| tests/test_client.py::test_network_error_is_connector_error | no | | cellpy_connectors.client | #3 | |
| tests/test_client.py::test_check_connection_returns_ok | no | | cellpy_connectors.client | #3 | |
| tests/test_batbase.py::test_batbase_spec_is_registered | no | | cellpy_connectors.batbase / registry | #1 | |
| tests/test_batbase.py::test_resolve_base_url_precedence | no | | cellpy_connectors.batbase.resolve_base_url | #1 | |
| tests/test_batbase.py::test_api_path_normalisation | no | | cellpy_connectors.batbase.api_path | #1 | parametrised |
| tests/test_batbase.py::test_fetch_token_uses_basic_auth_and_client_credentials_grant | no | | BatBaseClient.fetch_token | #1 | wire shape of POST o/token/ |
| tests/test_batbase.py::test_token_is_cached_until_close_to_expiry | no | | BatBaseClient.token | #1 | injected clock |
| tests/test_batbase.py::test_requests_carry_bearer_and_reuse_token | no | | BatBaseClient.request | #1 | |
| tests/test_batbase.py::test_401_triggers_one_reauth_then_raises | no | | BatBaseClient._request | #1 | no infinite loop |
| tests/test_batbase.py::test_rejected_client_credentials_raise_auth_error | no | | BatBaseClient.fetch_token | #1 | |
| tests/test_batbase.py::test_missing_credentials_error_names_env_vars_and_configure | no | | BatBaseClient.credentials | #1 | no network without creds |
| tests/test_batbase.py::test_anonymous_mode_sends_no_authorization | no | | BatBaseClient | #1 | |
| tests/test_batbase.py::test_anonymous_403_gives_hint | no | | BatBaseClient | #1 | |
| tests/test_batbase.py::test_secret_never_appears_in_error_text | no | | BatBaseClient | #1 | secret hygiene |
| tests/test_batbase.py::test_get_all_follows_drf_pagination | no | | BatBaseClient.get_all | #1 | |
| tests/test_batbase.py::test_get_all_handles_unpaginated_list_and_single_object | no | | BatBaseClient.iter_rows | #1 | |
| tests/test_batbase.py::test_non_json_response_is_connector_error | no | | BatBaseClient.get | #1 | |
| tests/test_batbase.py::test_http_500_is_connector_error_not_auth_error | no | | BatBaseClient | #1 | |
| tests/test_batbase.py::test_cli_get_prints_json | no | | cli.batbase_get | #1 | stub client |
| tests/test_batbase.py::test_cli_get_all_and_anonymous | no | | cli.batbase_get | #1 | |
| tests/test_batbase.py::test_cli_get_rejects_malformed_param | no | | cli._parse_params | #1 | |
| tests/test_batbase.py::test_cli_check_reports_connection | no | | cli.batbase_check | #1 | |
| tests/test_batbase.py::test_cli_auth_error_exits_1_without_traceback | no | | cli.batbase_check | #1 | |
| tests/test_batbase.py::test_cli_configure_batbase_uses_registered_fields | no | | cli.configure + batbase spec | #1 | fake keyring |
| tests/test_batbase.py::test_basic_auth_header_shape_matches_batbase_scripts | no | | requests Basic auth | #1 | parity with BatBase scripts |
| tests/test_batbase_source.py::test_journal_row_maps_cell_and_test_fields | no | | batbase_source.journal_row_to_meta | #2 | full field map, no cellpy needed |
| tests/test_batbase_source.py::test_journal_row_without_annotations_still_yields_what_is_there | no | | journal_row_to_meta | #2 | API shape today (ife-bat/batbase#473) |
| tests/test_batbase_source.py::test_mapping_never_emits_none_or_blank | no | | journal_row_to_meta | #2 | cellpy contract: no None |
| tests/test_batbase_source.py::test_nominal_capacity_units_convert_to_cellpy | no | | _nominal_capacity | #2 | parametrised units |
| tests/test_batbase_source.py::test_cycle_mode_vocabulary | no | | _cycle_mode | #2 | parametrised |
| tests/test_batbase_source.py::test_source_is_lazy_about_the_client | no | | BatBaseMetadataSource.client | #2 | no network on instantiation |
| tests/test_batbase_source.py::test_journal_row_files_maps_batbase_shape | no | | journal_row_files | #11 | order, loader, skip empty uri; no cellpy |
| tests/test_batbase_source.py::test_journal_row_files_absent_is_empty | no | | journal_row_files | #11 | missing / null / non-list |
| tests/test_batbase_source.py::test_journal_listing_is_cached_per_instance | no | | BatBaseMetadataSource._journal_rows | #2 | injected clock |
| tests/test_batbase_source.py::test_files_become_filerefs_in_batbase_order | no | | BatBaseMetadataSource._record | #11 | raw_files order, cellpy_file, loader; skips without cellpy >= 2.1.5.post7 |
| tests/test_batbase_source.py::test_row_without_files_yields_empty_files | no | | BatBaseMetadataSource._record | #11 | files == () |
| tests/test_batbase_source.py::test_satisfies_the_cellpy_protocol | no | | MetadataSource Protocol | #2 | skips without cellpy #784 |
| tests/test_batbase_source.py::test_entry_point_is_declared | no | | pyproject entry point | #2 | skips without cellpy |
| tests/test_batbase_source.py::test_conformance_kit_passes | no | | check_metadata_source | #2 | skips without cellpy |
| tests/test_batbase_source.py::test_tag_queries_use_server_filters_when_possible | no | | _rows_for_tag | #2 | skips without cellpy |
| tests/test_batbase_source.py::test_auth_errors_become_cellpy_auth_errors | no | | fetch error mapping | #2 | never swallowed |
| tests/test_batbase_source.py::test_unreachable_batbase_is_an_empty_layer_via_cellpy | no | | fetch + cellpy null object | #2 | |
| tests/test_batbase_source.py::test_end_to_end_cell_fetch_meta_applies_batbase_mass | no | | CellpyCell.fetch_meta + adapter | #2 | M2 acceptance, offline |
| tests/test_batbase_source.py (other 6) | no | | cell_name/external_id/test_name kinds, validation | #2 | skips without cellpy |
| tests/test_batbase_read_files.py::test_files_layout_is_row_oriented_and_puts_cycle_first | no | | read_cellpy layout=rows | #18 | string columns, units, list rows, NaN is null |
| tests/test_batbase_read_files.py::test_files_layout_retention_cycles_and_no_default_row_cap | no | | read_cellpy layout=rows | #18 | retention, `--cycles`, no 10000 cap |
| tests/test_batbase_read_files.py::test_files_layout_warnings_steps_meta_and_bad_files | no | | read_cellpy layout=rows | #18 | missing column, mass, steps, meta, inf, unreadable |
| tests/test_batbase_read_files.py::test_load_files_map_keeps_order_and_rejects_a_bad_document | no | | load_files_map | #18 | order and usage errors |
| tests/test_batbase_read_files.py::test_cli_files_map_matches_the_batbase_worker_contract | no | | cli batbase read --files | #18 | BatBase argv order; no API; bad path map ignored |
| tests/test_batbase_read_files.py::test_cli_files_one_bad_file_still_prints_every_key | no | | cli batbase read --files | #18 | exit 1; every key has a line |
| tests/test_batbase_read_files.py::test_cli_files_usage_errors_exit_2_before_load | no | | cli batbase read --files | #18 | exit 2 before load |
| tests/test_batbase_read.py::test_read_integration_against_pec_multiple_tests | no | | read_cellpy vs cellpy summary | #15 #18 | skips without cellpy; fixture vendored in tests/data |
| tests/test_streaming_ingest.py::test_create_streams_the_whole_manifest | no | | process_test create → build_cellpy_file | #20 | real cellpy (#1234); summary, steps and readings (incl. OCV) equal the in-memory campaign merge |
| tests/test_streaming_ingest.py::test_create_then_append_matches_a_full_create | no | | process_test append → append_to_cellpy_file | #20 | real cellpy; create(2) + append(1) equals create(3) |
| tests/test_streaming_ingest.py::test_append_of_recorded_files_rewrites_nothing_new | no | | append no-op path | #20 | cellpy returns [] → existing copied through |
| tests/test_streaming_ingest.py::test_open_built_reads_only_the_last_raw_row | no | | _default_open_built | #20 | one raw row, same readings as a full load |
| tests/test_streaming_ingest.py::test_read_opens_a_built_cell_without_raw_rows | no | | read _default_load_cellpy | #20 | load_raw=False for v9 |
| tests/test_batbase_streaming.py::test_streamed_build_failure_keeps_the_old_file | no | | process_test streamed write | #20 | fake build; no partial left, no post |

**Columns**

- **Essential?** — currently marked with the configured pytest marker.
- **Always?** — should stay essential even after the originating issue closes.
- **Code under test** — modules/symbols (graphify can help).
- **Issue** — GitHub number that introduced or last reviewed the test.
- **Notes / demote?** — why essential, or candidate for demotion.
| tests/test_frames.py::test_json_scalar_python_values | yes | | processing.frames.json_scalar | #73 | type-exact JSON per Python value (None for NaN/inf, ISO with Z) |
| tests/test_frames.py::test_json_scalar_numpy_values | yes | | processing.frames.json_scalar | #73 | np.bool_ → bool, uint → int, float32/64 → float; importorskip numpy |
| tests/test_frames.py::test_json_scalar_pandas_values | yes | | processing.frames.json_scalar | #73 | Timestamp tz, NaT, NA → null; importorskip pandas |
| tests/test_frames.py::test_is_missing_pandas | no | | processing.frames.is_missing | #73 | pd.NA is missing (was TypeError) |
| tests/test_files.py::test_other_members_keep_bytes_date_compression_and_order | yes | | processing.files.replace_zip_member | #72 | stamp and SoC rewrite keep every other .cellpy member byte for byte |
| tests/test_files.py::test_a_failure_leaves_the_file_and_no_temporary | yes | | processing.files.replace_zip_member | #72 | atomic: original untouched, no .<stem>.<tag> file |
| tests/test_files.py::test_a_missing_member_is_reported | no | | processing.files.replace_zip_member | #72 | ProcessingError (was silent) |
| tests/test_reading_extract.py::test_cycles_rule_uses_the_last_cycle_and_drops_cycle_policy | yes | | processing.readings.extract_checkup_readings | #74 | fake checkup_readings; cycle path ran nowhere else without the Test13311 fixture |
| tests/test_reading_extract.py::test_rated_rules_share_one_rates_call_and_are_renamed | yes | | processing.readings.extract_checkup_readings | #74 | one rates= call, canonical tokens, tolerance wins, renaming |
| tests/test_read_options.py::test_cycles_errors | yes | | processing.read_options.parse_cycles | #74 | every bad --cycles shape, message word for word |
| tests/test_read_options.py::test_files_columns_errors | yes | | processing.read_options.parse_files_columns | #74 | --files --columns messages word for word |
| tests/test_batbase_cli_output.py::test_process_text_output | yes | | batbase.cli_process | #71 | --no-json lines BatBase's worker parses: posted / wrote / error on stderr |
| tests/test_batbase_cli_output.py::test_extract_map_with_several_tests_exits_2 | no | | batbase.cli_extract | #71 | exit 2 and its message |
| tests/test_batbase_cli_output.py::test_read_text_output | no | | batbase.cli_read | #71 | --no-json lines, failure on stderr, exit 1 |
| tests/test_reading_names.py::test_cellpy_rates_return_only_rated_capacities_then_ocv | yes | | cellpy checkup_readings(rates=) contract | #79 | real Test13311; skips without the fixture (CI) |
| tests/test_reading_extract.py::test_plain_capacity_is_dropped_in_either_order_when_a_capacity_is_asked | yes | | processing.readings._rate_rule_readings | #79 | order-independent (replaces the #74 pin) |
| tests/test_reading_rules.py::test_name_list_refuses_rated_names_cellpy_never_rates | no | | batbase.reading_names.parse_reading_name_list | #79 | ocv_c4 / dc_resistance_1c refused |
| tests/test_layers.py::test_old_import_paths_are_gone | yes | | package layout | #75 | the 8 old import paths raise ModuleNotFoundError |
| tests/test_layers.py::test_old_mcp_module_no_longer_runs | no | | package layout | #75 | python -m cellpy_connectors.batbase_mcp fails |
| tests/test_slices.py::test_last_raw_row_per_wanted_test_across_row_groups | yes | | processing.slices._read_last_raw_by_test_id | #87 | v9-shaped zip built with pyarrow; companions' OCV comes from this row |
| tests/test_slices.py::test_slices_by_test_id | yes | | processing.slices.default_open_built_slices | #87 | fake cell + real raw.parquet |
| tests/test_layers.py::test_no_test_imports_private_names_from_the_package | no | | test hygiene | #87 | tests use the public API |

## Real-fixture tests (#79, #87)

The six `Test13311` tests in `tests/test_reading_names.py` need
`LGV_JP3_SK05A30027/pec01/Test13311.csv(.zip)` from the private
`cellpy/cellpy-pec-fixtures` repository. **Decision (#87): they run locally
only and skip in CI**, so CI needs no secret. To run them, extract the zip to
`/tmp/pec-fixtures/Test13311.csv` (or place it at
`~/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test13311.csv`). Revisit with
a read-only token as a repository secret if the rated-readings path changes
often.
| tests/test_metadata_mapping.py::test_stamp_identity_keys_only_go_to_the_compact_tests | yes | | processing.files.stamp_meta_document | #85 | a cell-level create must not overwrite siblings' identity |
| tests/test_metadata_mapping.py::test_meta_numbers_come_from_the_cell_then_its_data | no | | processing.cellpy_meta.meta_json | #85 | read --what meta field lookup |
| tests/test_metadata_mapping.py::test_lab_nominal_capacity | yes | | batbase.metadata._lab_cell_kwargs | #85 | which nominal capacity cellpy gets (CE / C-rate basis) |
| tests/test_batbase_source_mapping.py::test_tag_name_without_a_project_resolves_ids_and_dedupes_rows | yes | | BatBaseMetadataSource._rows_for_tag | #86 | exact BatBase API calls per tag strategy |
| tests/test_batbase_source_mapping.py::test_cell_name_falls_back_to_test_name_or_device_name | no | | BatBaseMetadataSource._rows_for_cell_name | #86 | label first, fallback only without a label hit |
| tests/test_batbase_source_mapping.py::test_each_file_entry | yes | | journal_row_files | #86 | FileRef keywords cellpy receives |
| tests/test_batbase_formats.py::test_targets_errors | yes | | batbase.worker_input.parse_cellpy_targets | #84 | every --cellpy-targets message the worker can get, word for word |
| tests/test_batbase_formats.py::test_files_map_errors | yes | | batbase.worker_input.load_files_map | #84 | every --files message, word for word |
| tests/test_batbase_formats.py::test_test_id_keys_are_ascii_digits_in_both_maps | no | | batbase.worker_input._test_id | #84 | one key rule for both maps |
