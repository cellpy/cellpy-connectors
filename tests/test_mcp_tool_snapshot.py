"""Snapshot of the BatBase MCP tools as clients see them (#55).

For every tool of `build_server(local_files=True)` (what ``--stdio`` offers), in registration order: name, title,
description, input and output schemas, and annotations. The snapshot was
taken before ``tools.py`` was split into modules per tool area; a difference
here is a change MCP clients would see. To add a tool on purpose, regenerate with
``uv run python -m tests.test_mcp_tool_snapshot --regen`` and review the diff.

Schema titles are left out: mcp up to 2.3 generates them from the names
(``"title": "Page Size"``) and mcp 2.4 does not, so they say nothing about our tools.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SNAPSHOT = Path(__file__).parent / "data" / "mcp_tools.json"


def _without_titles(schema: Any) -> Any:
    """``schema`` without its ``title`` keywords; a property called ``title`` (a dict) stays."""
    if isinstance(schema, dict):
        return {
            key: _without_titles(value)
            for key, value in schema.items()
            if not (key == "title" and isinstance(value, str))
        }
    if isinstance(schema, list):
        return [_without_titles(item) for item in schema]
    return schema


def _tools() -> list[dict[str, Any]]:
    from cellpy_connectors.batbase.mcp.server import build_server

    out = []
    for tool in asyncio.run(build_server(local_files=True).list_tools()):
        out.append(
            {
                "name": tool.name,
                "title": tool.title,
                "description": tool.description,
                "input_schema": _without_titles(tool.input_schema),
                "output_schema": _without_titles(tool.output_schema),
                "annotations": tool.annotations.model_dump(mode="json") if tool.annotations else None,
            }
        )
    return out


def _text(tools: list[dict[str, Any]]) -> str:
    return json.dumps(tools, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_tools_match_the_snapshot():
    pytest.importorskip("mcp")
    assert _text(_tools()) == SNAPSHOT.read_text(encoding="utf-8")


if __name__ == "__main__" and sys.argv[1:] == ["--regen"]:
    SNAPSHOT.write_text(_text(_tools()), encoding="utf-8")
    print(f"wrote {SNAPSHOT}")
