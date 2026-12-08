"""Old import path; the code moved to `cellpy_connectors.batbase.source` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0. New code
imports from the new modules.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.source import (
    JOURNAL_CACHE_SECONDS,
    JOURNAL_ENDPOINT,
    SOURCE_NAME,
    TAG_ENDPOINT,
    BatBaseMetadataSource,
    journal_row_files,
    journal_row_to_meta,
)

warn_moved("cellpy_connectors.batbase_source", "cellpy_connectors.batbase.source")

__all__ = [
    "JOURNAL_CACHE_SECONDS",
    "JOURNAL_ENDPOINT",
    "SOURCE_NAME",
    "TAG_ENDPOINT",
    "BatBaseMetadataSource",
    "journal_row_files",
    "journal_row_to_meta",
]
