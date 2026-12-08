"""Old import path; the code moved to `cellpy_connectors.batbase.mcp.tools` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.mcp.tools import BATBASE_API_PAGE_SIZE, READ_ONLY, register

warn_moved("cellpy_connectors.batbase_mcp.tools", "cellpy_connectors.batbase.mcp.tools")

__all__ = ["BATBASE_API_PAGE_SIZE", "READ_ONLY", "register"]
