"""``batbase-mcp login | logout | status``: the browser sign-in from a terminal."""

from __future__ import annotations

import argparse
import sys

from cellpy_connectors.batbase.browser_login import PAGE_SECONDS, BrowserBatBaseClient, BrowserSession
from cellpy_connectors.batbase.mcp.session import client_scope, has_client_credentials
from cellpy_connectors.batbase.settings import BatBaseSettings
from cellpy_connectors.errors import ConnectorError

COMMANDS = ("login", "logout", "status")
#: What each kind of sign-in may do. BatBase keeps them apart, and so does the keyring.
SCOPES = {"read": "read", "read draft": "read, and add records that wait for review"}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="batbase-mcp", description="Sign in to BatBase with the browser.")
    commands = parser.add_subparsers(dest="command", required=True)
    texts = {
        "login": "Sign in now, instead of at the agent's first question",
        "logout": "End the sign-in on this computer and in BatBase",
        "status": "Show who is signed in",
    }
    for name in COMMANDS:
        command = commands.add_parser(name, help=texts[name], description=texts[name])
        command.add_argument("--url", help="BatBase address (default: $CELLPY_BATBASE_URL)")
        if name == "login":
            command.add_argument(
                "--allow-drafts",
                action="store_true",
                help="Also ask to add new records that wait for review (default: $BATBASE_MCP_ALLOW_DRAFTS)",
            )
    args = parser.parse_args(argv)
    try:
        if args.command == "login":
            return _login(args.url, "read draft" if args.allow_drafts else client_scope())
        return _logout(args.url) if args.command == "logout" else _status(args.url)
    except ConnectorError as exc:
        print(exc, file=sys.stderr)
        return 1


def _who(session: BrowserSession) -> str:
    me = BrowserBatBaseClient(session).get("me")
    return str(me.get("username")) if isinstance(me, dict) else "unknown"


def _login(url: str | None, scope: str) -> int:
    session = BrowserSession(url, scope, wait=PAGE_SECONDS + 5)
    if session.stored_token() is None:
        print(f"Opening {session.base_url} in your browser. Press Allow there.")
        session.access_token()
    print(f"Signed in to {session.base_url} as {_who(session)}. May: {SCOPES[scope]}.")
    _warn_if_unused()
    return 0


def _logout(url: str | None) -> int:
    ended, problems = False, []
    for scope in SCOPES:
        try:
            ended |= BrowserSession(url, scope).logout()
        except ConnectorError as exc:  # still end the other one
            problems.append(str(exc))
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("Signed out." if ended else "Nobody was signed in.")
    return 1 if problems else 0


def _status(url: str | None) -> int:
    signed_in = False
    for scope, may in SCOPES.items():
        session = BrowserSession(url, scope)
        if session.stored_token() is not None:
            signed_in = True
            print(f"Signed in to {session.base_url} as {_who(session)}. May: {may}.")
    if not signed_in:
        print(f"Nobody is signed in to {BrowserSession(url).base_url} with the browser.")
    _warn_if_unused()
    return 0 if signed_in else 1


def _warn_if_unused() -> None:
    if BatBaseSettings.from_env().mcp_token or has_client_credentials():
        print("Note: a token or a client id and secret is also configured, and batbase-mcp uses that first.")
