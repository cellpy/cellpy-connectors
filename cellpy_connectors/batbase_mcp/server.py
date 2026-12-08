"""Old import path; the code moved to `cellpy_connectors.batbase.mcp.server` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.mcp.server import INSTRUCTIONS, build_server

warn_moved("cellpy_connectors.batbase_mcp.server", "cellpy_connectors.batbase.mcp.server")

__all__ = ["INSTRUCTIONS", "build_server"]
