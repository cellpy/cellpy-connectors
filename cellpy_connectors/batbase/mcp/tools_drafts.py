"""BatBase MCP tools that create records awaiting review (BatBase #1440, #1441).

Off by default. With ``BATBASE_MCP_ALLOW_DRAFTS=1`` (or ``batbase-mcp
--allow-drafts``) the server asks BatBase for a ``read draft`` token and
registers:

* ``bb_draft_resources``: which record types can be created and the fields each
  takes, read from BatBase's OpenAPI schema;
* ``bb_preview_drafts``: validate rows, write nothing;
* ``bb_create_drafts``: create the rows, all or nothing.

Every created record shows "Awaiting review" in BatBase until a person presses
Confirm. Nothing here can change or delete an existing record: BatBase refuses
that for a ``draft`` token.
"""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations

from cellpy_connectors.batbase.mcp.common import READ_ONLY, run_tool
from cellpy_connectors.errors import ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

    from cellpy_connectors.batbase.client import BatBaseClient

CREATES = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
SCHEMA_TTL_SECONDS = 600
_DESCRIPTION_MAX = 160

INSTRUCTIONS = """\
Drafts (on in this server): you may create NEW BatBase records that a person
then confirms. Call bb_draft_resources for the record types and fields, map
the user's table or pasted values to rows, run bb_preview_drafts, show the user
what will be created, and only then call bb_create_drafts. Each created record
shows "Awaiting review" in BatBase until the user presses Confirm (on the record
or under My drafts); give them the links. Existing records cannot be edited or
deleted this way.
"""

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_lock = threading.Lock()


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def _deref(schema: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """Follow ``$ref`` and single-item ``allOf`` to the schema they name."""
    while True:
        if "$ref" in node:
            node = schema["components"]["schemas"][node["$ref"].rsplit("/", 1)[-1]]
        elif "allOf" in node and len(node["allOf"]) == 1:
            node = node["allOf"][0]
        else:
            return node


def _field(schema: dict[str, Any], prop: dict[str, Any], required: bool) -> dict[str, Any]:
    target = _deref(schema, prop)
    out: dict[str, Any] = {"type": target.get("type") or prop.get("type") or "object", "required": required}
    if prop.get("nullable") or target.get("nullable"):
        out["nullable"] = True
    if target.get("enum"):
        out["choices"] = [c for c in target["enum"] if c not in ("", None)]
    if target.get("format"):
        out["format"] = target["format"]
    text = (prop.get("description") or target.get("description") or "").strip().split("\n")[0]
    if text and not text.startswith("* `"):
        out["description"] = text[:_DESCRIPTION_MAX]
    return out


def resources_from_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """``{resource: {"fields": {...}}}`` for every resource the draft API allows.

    Relations show as ``integer`` ids; a later row can use ``{"$ref": name}``.
    """
    components = schema.get("components", {}).get("schemas", {})
    row = components.get("DraftRowRequest") or components.get("DraftRow") or {}
    allowed = _deref(schema, row.get("properties", {}).get("resource", {})).get("enum") or []
    resources: dict[str, Any] = {}
    for resource in allowed:
        post = schema.get("paths", {}).get(f"/api/{resource}/", {}).get("post", {})
        body = post.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
        target = _deref(schema, body) if body else {}
        required = set(target.get("required", []))
        resources[resource] = {
            "fields": {
                name: _field(schema, prop, name in required)
                for name, prop in target.get("properties", {}).items()
                if not prop.get("readOnly")
            }
        }
    return resources


def draft_resources(client: BatBaseClient) -> dict[str, Any]:
    """The draft resources of ``client``'s BatBase, cached for ``SCHEMA_TTL_SECONDS``."""
    key = client.base_url
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < SCHEMA_TTL_SECONDS:
            return cached[1]
    try:
        schema = json.loads(client.get_text("api/schema/?format=json"))
    except ValueError as exc:
        raise ConnectorError("BatBase's /api/schema/ did not return JSON.") from exc
    resources = resources_from_schema(schema)
    if not resources:
        raise ConnectorError(
            "This BatBase has no draft API yet (BatBase #1440); upgrade BatBase to create records.",
            status_code=404,
        )
    with _lock:
        _cache[key] = (now, resources)
    return resources


def _send(client: BatBaseClient, rows: list[dict[str, Any]], *, preview: bool) -> dict[str, Any]:
    if not isinstance(rows, list) or not rows:
        raise ConnectorError("Pass rows: a non-empty list of {resource, ref?, data}.")
    try:
        answer = client.post_drafts(rows, preview=preview)
    except ConnectorError as exc:
        if exc.status_code == 403:
            raise ConnectorError(
                "BatBase refused the draft API (403). The credentials need the 'draft' scope: "
                "BatBase with drafts (#1440) and BATBASE_MCP_ALLOW_DRAFTS=1 here.",
                status_code=403,
            ) from None
        if exc.status_code == 404:
            raise ConnectorError(
                "This BatBase has no draft API yet (BatBase #1440).", status_code=404
            ) from None
        raise
    if not isinstance(answer, dict):
        raise ConnectorError("Unexpected answer from BatBase's draft API.")
    if "error" in answer:
        return {"ok": False, "created": False, "error": answer["error"]}
    if "detail" in answer and "rows" not in answer:
        return {"ok": False, "created": False, "error": {"index": None, "detail": answer["detail"]}}
    return {"ok": True, "created": bool(answer.get("created")), "rows": answer.get("rows", [])}


def register_draft_tools(server: MCPServer) -> None:
    """Register ``bb_draft_resources``, ``bb_preview_drafts``, ``bb_create_drafts``."""

    @server.tool(annotations=READ_ONLY)
    def bb_draft_resources(ctx: Context) -> dict[str, Any]:
        """Record types you can create as drafts, with the fields each takes (type, required, choices).

        Relations are integer ids (find them with bb_lookup / bb_find_cells) or
        {"$ref": name} for a row earlier in the same request.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return {"resources": draft_resources(client)}

        return run_tool("bb_draft_resources", ctx, {}, call)

    @server.tool(annotations=READ_ONLY)
    def bb_preview_drafts(ctx: Context, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Check draft rows without saving: [{"resource": "cell", "ref": "c1", "data": {...}}, ...].

        Returns ok + the cleaned rows, or the first bad row's index and field errors.
        Show the user the result before bb_create_drafts.
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return _send(client, rows, preview=True)

        return run_tool("bb_preview_drafts", ctx, {"rows": len(rows or [])}, call)

    @server.tool(annotations=CREATES)
    def bb_create_drafts(ctx: Context, rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Create NEW records, all or nothing, each "Awaiting review" until the user confirms it.

        Same rows as bb_preview_drafts; preview first and let the user agree.
        Returns each record's id and url (where the user presses Confirm).
        """

        def call(client: BatBaseClient) -> dict[str, Any]:
            return _send(client, rows, preview=False)

        return run_tool("bb_create_drafts", ctx, {"rows": len(rows or [])}, call)
