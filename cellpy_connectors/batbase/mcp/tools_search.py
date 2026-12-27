"""BatBase MCP tools: lookup by code / QR / URL, and server-side search across one entity type."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypedDict

from mcp.server.mcpserver import Context

from cellpy_connectors.batbase.mcp.common import DATA_TAG, READ_ONLY, entity_id, list_page, run_tool
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient


class LookupMatch(TypedDict):
    model: str
    id: int
    kind: str
    text: str
    how: str
    url: str | None
    api_url: str | None


class LookupResult(TypedDict):
    q: str
    results: list[LookupMatch]
    data_tag: str


class PlaceHit(TypedDict):
    kind: str
    name: str
    detail: str
    path: str | None
    location: int | None
    gone: str
    exact: bool
    url: str | None
    place_url: str | None


class PlaceResult(TypedDict):
    q: str
    results: list[PlaceHit]
    more: bool
    too_short: bool
    data_tag: str


def register_search_tool(server: MCPServer) -> None:
    """Register ``bb_lookup``, ``bb_find_place``, ``bb_search``, in this order."""
    _add_bb_lookup(server)
    _add_bb_find_place(server)
    _add_bb_search(server)


def _add_bb_lookup(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_lookup(ctx: Context, q: str) -> LookupResult:
        """Resolve a code, name, serial number or scanned QR / record URL to BatBase records.

        Exact matches (any case) first; 3+ characters also match part of a code
        or name. Each result has ``model`` and ``id`` for the bb_get_* tools.
        """

        def call(client: BatBaseClient) -> LookupResult:
            try:
                payload = client.get("lookup", q=q)
            except ConnectorError as exc:
                if exc.status_code == 404:
                    raise ConnectorError(
                        "This BatBase has no /api/lookup/ yet (BatBase #1428); use bb_search instead.",
                        status_code=404,
                    ) from None
                raise
            rows = payload.get("results", []) if isinstance(payload, dict) else []
            return {
                "q": q,
                "results": [
                    {
                        "model": str(r.get("model") or ""),
                        "id": int(r.get("id") or 0),
                        "kind": str(r.get("kind") or ""),
                        "text": str(r.get("text") or ""),
                        "how": str(r.get("how") or ""),
                        "url": r.get("url"),
                        "api_url": r.get("api_url"),
                    }
                    for r in rows
                    if isinstance(r, dict)
                ],
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_lookup", ctx, {"q": q}, call)


def _add_bb_find_place(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_find_place(ctx: Context, q: str) -> PlaceResult:
        """Where in the lab a thing is: a chemical, container, room, shelf or instrument.

        ``q`` is part of a name, lot or label code (2+ characters). ``path`` says where it
        is, such as "Building 1 / Floor 2 / BatCave / Shelf 3"; null means it has no place
        yet. ``place_url`` shows the place on the floor plan. ``gone`` is "Retired" or
        "Disposed" for things no longer in use. ``more``: some matches were left out.
        """

        def call(client: BatBaseClient) -> PlaceResult:
            try:
                payload = client.get("inventory-find", q=q)
            except ConnectorError as exc:
                if exc.status_code == 404:
                    raise ConnectorError("This BatBase cannot search for places yet.", status_code=404) from None
                raise
            found = payload if isinstance(payload, dict) else {}
            return {
                "q": q,
                "results": [
                    {
                        "kind": str(r.get("kind") or ""),
                        "name": str(r.get("name") or ""),
                        "detail": str(r.get("detail") or ""),
                        "path": r.get("path"),
                        "location": r.get("location"),
                        "gone": str(r.get("gone") or ""),
                        "exact": bool(r.get("exact")),
                        "url": r.get("url"),
                        "place_url": r.get("place_url"),
                    }
                    for r in found.get("results", [])
                    if isinstance(r, dict)
                ],
                "more": bool(found.get("more")),
                "too_short": bool(found.get("too_short")),
                "data_tag": DATA_TAG,
            }

        return run_tool("bb_find_place", ctx, {"q": q}, call)


def _add_bb_search(server: MCPServer) -> None:
    @server.tool(annotations=READ_ONLY)
    def bb_search(
        ctx: Context,
        q: str,
        entity: str = "cell",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """Server-side search across one allowed entity."""

        routes = {
            "cell": "cell",
            "project": "project",
            "test": "test-experiment",
            "protocol": "test-protocol",
            "slurry": "slurry",
        }

        def call(client: BatBaseClient) -> dict[str, Any]:
            route = routes.get(entity)
            if route is None:
                return {"error": f"entity must be one of {sorted(routes)}", "q": q}
            items, meta = list_page(client, route, page=page, page_size=page_size, search=q)
            return {
                "entity": entity,
                "q": q,
                "items": [
                    {
                        "id": entity_id(i),
                        "label": (i.get("name") or i.get("project_name") or i.get("label") or i.get("code")),
                    }
                    for i in items
                ],
                **meta,
            }

        return run_tool("bb_search", ctx, {"q": q, "entity": entity, "page": page}, call)
