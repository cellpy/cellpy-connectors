"""Old import path; the code moved to `cellpy_connectors.batbase.cli` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0. New code
imports from the new modules.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.cli import (
    batbase_app,
    batbase_check,
    batbase_extract,
    batbase_get,
    batbase_process,
    batbase_read,
    build_app,
)

warn_moved("cellpy_connectors.batbase_cli", "cellpy_connectors.batbase.cli")

__all__ = [
    "batbase_app",
    "batbase_check",
    "batbase_extract",
    "batbase_get",
    "batbase_process",
    "batbase_read",
    "build_app",
]
