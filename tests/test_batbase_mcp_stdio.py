"""``batbase-mcp --stdio`` end to end (#112).

Starts the real server as a subprocess, the way Claude Desktop, Cursor and
Claude Code do, and talks MCP over its stdin/stdout. BatBase is a stub HTTP
server on 127.0.0.1 that answers ``/api/me/``, ``/llms.txt`` and one guide.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters

LLMS_TXT = (
    "# BatBase\n\n> Stub.\n\n## Guides\n\n"
    "- [Set up cellpy](http://stub/help/cellpy-setup.md): Point cellpy at BatBase.\n"
)
GUIDE_MD = "# Set up cellpy\n\nRun `cellpy setup`.\n"
ME = {"username": "kari", "scopes": ["read"], "projects": [{"id": 7, "code": "SAL", "name": "Salt"}]}


class _StubBatBase(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/api/":
            self._send(200, json.dumps({"me": "/api/me/"}), "application/json")
        elif path == "/api/me/":
            self._send(200, json.dumps(ME), "application/json")
        elif path == "/llms.txt":
            self._send(200, LLMS_TXT, "text/markdown")
        elif path == "/help/cellpy-setup.md":
            self._send(200, GUIDE_MD, "text/markdown")
        else:
            self._send(404, json.dumps({"detail": "Not found."}), "application/json")

    def _send(self, status: int, body: str, content_type: str) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def stub_url() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _StubBatBase)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()


def test_stdio_server_answers_tools_and_resources(stub_url: str) -> None:
    env = {
        **os.environ,
        "CELLPY_BATBASE_URL": stub_url,
        "BATBASE_MCP_TOKEN": "test-token",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "cellpy_connectors.batbase.mcp", "--stdio"],
        env=env,
    )

    async def session() -> None:
        async with Client(params, read_timeout_seconds=30) as client:
            assert "bb_lookup" in (client.instructions or "")
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"bb_whoami", "bb_lookup", "bb_search_guides", "bb_get_guide"} <= names

            who = await client.call_tool("bb_whoami", {})
            assert not who.is_error
            assert who.structured_content is not None
            assert who.structured_content["username"] == "kari"

            found = await client.call_tool("bb_search_guides", {"q": "cellpy"})
            assert found.structured_content is not None
            assert found.structured_content["guides"][0]["slug"] == "cellpy-setup"

            guide = await client.read_resource("batbase://guides/cellpy-setup")
            assert guide.contents[0].text == GUIDE_MD  # type: ignore[union-attr]

    asyncio.run(session())
