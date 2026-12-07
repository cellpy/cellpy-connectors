"""Old import path; the code moved to `cellpy_connectors.batbase.mcp.__main__` (#45)."""

from __future__ import annotations

from cellpy_connectors.batbase.mcp.__main__ import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
