"""CLI entry: ``batbase-mcp`` / ``python -m cellpy_connectors.batbase.mcp``."""

from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="batbase-mcp",
        description=(
            "BatBase User MCP v0 — Streamable HTTP thin client over /api/. "
            "Separate process; does not import cellpy; read-only tools only."
        ),
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("BATBASE_MCP_HOST", "127.0.0.1"),
        help="Bind address (default 127.0.0.1 or $BATBASE_MCP_HOST)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("BATBASE_MCP_PORT", "8100")),
        help="Bind port (default 8100 or $BATBASE_MCP_PORT)",
    )
    parser.add_argument(
        "--path",
        default=os.environ.get("BATBASE_MCP_PATH", "/mcp"),
        help="Streamable HTTP path (default /mcp)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="DEBUG logging (audit lines always at INFO)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        from cellpy_connectors.batbase.mcp.server import build_server
    except ImportError as exc:
        print(
            "batbase-mcp needs the mcp extra: "
            'pip install "cellpy-connectors[mcp]" '
            f"(import failed: {exc})",
            file=sys.stderr,
        )
        return 1

    server = build_server()
    # Design: stateless_http + json_response for production HTTP scale.
    # Memory stays low: no session store of cell frames; each tool is one REST GET.
    import asyncio

    asyncio.run(
        server.run_streamable_http_async(
            host=args.host,
            port=args.port,
            streamable_http_path=args.path,
            json_response=True,
            stateless_http=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
