"""BatBase User MCP v0 — Streamable HTTP thin client over ``/api/``.

Read-only tools call :class:`cellpy_connectors.batbase.client.BatBaseClient`. This
package never imports cellpy and never writes to BatBase. Install the
``mcp`` extra and run ``batbase-mcp`` (or ``python -m cellpy_connectors.batbase.mcp``).
"""

from __future__ import annotations

from cellpy_connectors import __version__

__all__ = ["__version__", "build_server"]


def build_server(**kwargs):
    """Lazy import so installing without the ``mcp`` extra still imports the package."""
    from cellpy_connectors.batbase.mcp.server import build_server as _build

    return _build(**kwargs)
