"""Old import path; the code moved to `cellpy_connectors.batbase.mcp.__main__` (#45).

Deprecated (#64): importing it warns, and it is removed in 0.4.0.
"""

from __future__ import annotations

from cellpy_connectors._deprecated import warn_moved
from cellpy_connectors.batbase.mcp.__main__ import main

# Run with ``python -m``, this module is ``__main__``: point the warning here so Python shows it.
warn_moved("cellpy_connectors.batbase_mcp", "cellpy_connectors.batbase.mcp", stacklevel=2 if __name__ == "__main__" else 3)

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
