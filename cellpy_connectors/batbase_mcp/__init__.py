"""BatBase User MCP v0 — Streamable HTTP thin client over ``/api/``.

Read-only tools call :class:`cellpy_connectors.batbase.BatBaseClient`. This
package never imports cellpy and never writes to BatBase. Install the
``mcp`` extra and run ``batbase-mcp`` (or ``python -m cellpy_connectors.batbase_mcp``).
"""

from __future__ import annotations

__all__ = ["__version__", "build_server"]

__version__ = "0.2.0"


def build_server(**kwargs):
    """Lazy import so installing without the ``mcp`` extra still imports the package."""
    from cellpy_connectors.batbase_mcp.server import build_server as _build

    return _build(**kwargs)
