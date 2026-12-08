"""Old import path; the code moved to `cellpy_connectors.processing` and `cellpy_connectors.batbase` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0. New code
imports from the new modules.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.formats import (
    BULK_ENDPOINT,
    DEFAULT_SOURCE,
    FilesTarget,
    load_files_map,
    parse_cellpy_targets,
    primary_cellpy_uri,
    raw_files,
    read_targets_text,
    readings_payload,
)
from cellpy_connectors.batbase.metadata import GET_META_KEYS, cell_metadata
from cellpy_connectors.batbase.processing import BatBaseProcessingSource, ProcessResult, process_test, reading_extract
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.cellmeta import IDENTITY_META_KEYS, CellMetadata, apply_cell_meta
from cellpy_connectors.processing.files import V9_META_JSON, CellpyWriteInfo, stamp_meta_document, write_cellpy
from cellpy_connectors.processing.ingest import CellpyTargetSpec, IngestInfo, IngestMode, plan_ingest, stamps_match
from cellpy_connectors.processing.memory import (
    CHUNK_MIN_MIB_ENV_VAR,
    CHUNK_ROWS_ENV_VAR,
    DEFAULT_CHUNK_MIN_MIB,
    DEFAULT_CHUNK_ROWS,
    DEFAULT_RSS_FACTOR,
    DEFAULT_STREAM_MIN_MIB,
    ISOLATE_MIN_MIB_ENV_VAR,
    PASSTHROUGH_ENV_VAR,
    PEC_CSV,
    RSS_FACTOR_ENV_VAR,
    STREAM_MIN_MIB_ENV_VAR,
    MemoryPolicy,
)
from cellpy_connectors.processing.paths import PATH_MAP_ENV_VAR, local_path, parse_path_map
from cellpy_connectors.processing.pipeline import ProcessSettings
from cellpy_connectors.processing.read import ColumnsLayout, ReadInput, ReadRequest, ReadResult, read_cellpy
from cellpy_connectors.processing.read import meta_json as _meta  # BatBase repo tool: cellpy_reference_check.py
from cellpy_connectors.processing.read_options import (
    DEFAULT_SERIES,
    META_KEYS,
    SERIES_SOURCES,
    WHAT_CHOICES,
    known_series,
    parse_columns,
    parse_cycles,
    parse_files_columns,
    parse_max_rows,
    parse_series,
)
from cellpy_connectors.processing.settings import soc_enabled, soc_reanchor
from cellpy_connectors.processing.soc import (
    DEFAULT_SOC_RPT,
    REANCHOR_OFFSET_COLUMN,
    SOC_ENV_VAR,
    SOC_REANCHOR_ENV_VAR,
    SOC_REANCHOR_MODES,
    SOC_REANCHOR_OPTIONS,
    SOC_REANCHOR_OPTIONS_ENV_VAR,
    SOC_RPT_ENV_VAR,
    ReanchorNote,
    ReanchorSettings,
    SocReport,
    add_soc_columns,
    reanchor_kwargs,
    reanchor_label,
    reanchor_supported,
    soc_nominal,
)

warn_moved("cellpy_connectors.batbase_results", "cellpy_connectors.processing.* or cellpy_connectors.batbase.*")

__all__ = [
    "BULK_ENDPOINT",
    "CHUNK_MIN_MIB_ENV_VAR",
    "CHUNK_ROWS_ENV_VAR",
    "DEFAULT_CHUNK_MIN_MIB",
    "DEFAULT_CHUNK_ROWS",
    "DEFAULT_RSS_FACTOR",
    "DEFAULT_SERIES",
    "DEFAULT_SOC_RPT",
    "DEFAULT_SOURCE",
    "DEFAULT_STREAM_MIN_MIB",
    "GET_META_KEYS",
    "IDENTITY_META_KEYS",
    "ISOLATE_MIN_MIB_ENV_VAR",
    "META_KEYS",
    "PASSTHROUGH_ENV_VAR",
    "PATH_MAP_ENV_VAR",
    "PEC_CSV",
    "REANCHOR_OFFSET_COLUMN",
    "RSS_FACTOR_ENV_VAR",
    "SERIES_SOURCES",
    "SOC_ENV_VAR",
    "SOC_REANCHOR_ENV_VAR",
    "SOC_REANCHOR_MODES",
    "SOC_REANCHOR_OPTIONS",
    "SOC_REANCHOR_OPTIONS_ENV_VAR",
    "SOC_RPT_ENV_VAR",
    "STREAM_MIN_MIB_ENV_VAR",
    "V9_META_JSON",
    "WHAT_CHOICES",
    "BatBaseProcessingSource",
    "CellMetadata",
    "CellpyTargetSpec",
    "CellpyWriteInfo",
    "ColumnsLayout",
    "DefaultCellpyBackend",
    "FilesTarget",
    "IngestInfo",
    "IngestMode",
    "MemoryPolicy",
    "ProcessResult",
    "ProcessSettings",
    "ProcessingError",
    "ReadInput",
    "ReadRequest",
    "ReadResult",
    "ReanchorNote",
    "ReanchorSettings",
    "SocReport",
    "_meta",
    "add_soc_columns",
    "apply_cell_meta",
    "cell_metadata",
    "known_series",
    "load_files_map",
    "local_path",
    "parse_cellpy_targets",
    "parse_columns",
    "parse_cycles",
    "parse_files_columns",
    "parse_max_rows",
    "parse_path_map",
    "parse_series",
    "plan_ingest",
    "primary_cellpy_uri",
    "process_test",
    "raw_files",
    "read_cellpy",
    "read_targets_text",
    "reading_extract",
    "readings_payload",
    "reanchor_kwargs",
    "reanchor_label",
    "reanchor_supported",
    "soc_enabled",
    "soc_nominal",
    "soc_reanchor",
    "stamp_meta_document",
    "stamps_match",
    "write_cellpy",
]
