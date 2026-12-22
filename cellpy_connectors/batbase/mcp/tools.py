"""Read-only BatBase MCP tools (thin GET façade over ``/api/``).

`register` attaches every tool to a server, one area at a time:
`tools_projects`, `tools_tests`, `tools_materials`, `tools_data`,
`tools_summary`, `tools_search`, `tools_guides` (in this order, which is the order clients list them). Shared
helpers (annotations, paging, error handling) are in `common`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cellpy_connectors.batbase.mcp.common import BATBASE_API_PAGE_SIZE, READ_ONLY
from cellpy_connectors.batbase.mcp.tools_data import register_data_tools
from cellpy_connectors.batbase.mcp.tools_guides import register_guide_tools
from cellpy_connectors.batbase.mcp.tools_materials import register_material_tools
from cellpy_connectors.batbase.mcp.tools_projects import register_project_tools
from cellpy_connectors.batbase.mcp.tools_search import register_search_tool
from cellpy_connectors.batbase.mcp.tools_summary import register_summary_tools
from cellpy_connectors.batbase.mcp.tools_tests import register_test_tools

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

__all__ = ["BATBASE_API_PAGE_SIZE", "READ_ONLY", "register"]


def register(server: MCPServer) -> None:
    """Attach every v0 read-only tool to ``server``."""
    # Order matters: it is the order MCP clients list the tools in (tests/data/mcp_tools.json).
    register_project_tools(server)
    register_test_tools(server)
    register_material_tools(server)
    register_data_tools(server)
    register_summary_tools(server)
    register_search_tool(server)
    register_guide_tools(server)
