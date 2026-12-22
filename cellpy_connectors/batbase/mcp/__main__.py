"""CLI entry: ``batbase-mcp`` / ``python -m cellpy_connectors.batbase.mcp``.

Without a command it runs the MCP server; ``login``, ``logout`` and ``status``
are about the browser sign-in (`cellpy_connectors.batbase.mcp.sign_in_cli`).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    from cellpy_connectors.batbase.mcp import sign_in_cli

    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in sign_in_cli.COMMANDS:
        return sign_in_cli.main(argv)

    from cellpy_connectors.batbase.settings import MCP_ALLOW_DRAFTS_ENV_VAR, BatBaseSettings

    settings = BatBaseSettings.from_env()
    parser = argparse.ArgumentParser(
        prog="batbase-mcp",
        description=(
            "BatBase User MCP — thin read-only client over /api/. "
            "--stdio for Claude Desktop, Cursor and Claude Code; Streamable HTTP otherwise. "
            "Separate process; does not import cellpy."
        ),
        epilog=(
            "Sign-in with the browser: 'batbase-mcp login', 'batbase-mcp status', 'batbase-mcp logout'. "
            "With --stdio and no credentials set, the browser opens by itself."
        ),
    )
    parser.add_argument(
        "--host",
        default=settings.mcp_host,
        help="Bind address (default 127.0.0.1 or $BATBASE_MCP_HOST)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.mcp_port,
        help="Bind port (default 8100 or $BATBASE_MCP_PORT)",
    )
    parser.add_argument(
        "--path",
        default=settings.mcp_path,
        help="Streamable HTTP path (default /mcp)",
    )
    parser.add_argument(
        "--stdio",
        action="store_true",
        help="Talk MCP over stdin/stdout (how desktop and CLI clients start a local server)",
    )
    parser.add_argument(
        "--allow-drafts",
        action="store_true",
        default=settings.mcp_allow_drafts,
        help=(
            "Add tools that create NEW records awaiting review in BatBase (needs the 'draft' "
            "scope, BatBase #1440). Default: $BATBASE_MCP_ALLOW_DRAFTS"
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="DEBUG logging (audit lines always at INFO)",
    )
    args = parser.parse_args(argv)

    # stderr: on --stdio, stdout carries the protocol.
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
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

    if args.allow_drafts:
        # The session reads this to ask BatBase for a "read draft" token.
        os.environ[MCP_ALLOW_DRAFTS_ENV_VAR] = "1"
    server = build_server(allow_drafts=args.allow_drafts, local_files=args.stdio)
    import asyncio

    if args.stdio:
        # Credentials: CELLPY_BATBASE_TOKEN / BATBASE_MCP_TOKEN, else client
        # credentials from env or the keyring (`cellpy connectors configure batbase`),
        # else the user signs in with the browser.
        from cellpy_connectors.batbase.mcp.session import enable_browser_sign_in

        enable_browser_sign_in()
        asyncio.run(server.run_stdio_async())
        return 0
    # Design: stateless_http + json_response for production HTTP scale.
    # Memory stays low: no session store of cell frames; each tool is one REST GET.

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


if __name__ == "__main__":  # pragma: no cover - runs only under ``python -m``, outside coverage
    raise SystemExit(main())
