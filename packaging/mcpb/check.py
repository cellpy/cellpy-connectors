"""Install ``batbase.mcpb`` the way Claude Desktop does and check that it starts.

    uv run packaging/mcpb/check.py dist/batbase.mcpb

Unpacks it into a folder with a space in its name, hides uv and Python, fills in
the settings and asks the server for its tools. Uses an empty cache, so it also
times the first start. Before a release, point ``UV_FIND_LINKS`` at the folder
with the new wheel, which is not on PyPI yet.

``--uv`` runs another uv than the ``uv.exe`` in the file, to try this on Linux or macOS.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

# Claude Desktop's own limit is not documented; 60 s is the MCP SDK's default for one request.
START_LIMIT_S = 60
READ_TOOL = "bb_whoami"
DRAFT_TOOL = "bb_create_drafts"

MESSAGES = [
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "mcpb-check", "version": "1"},
        },
    },
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
]


def bare_environment() -> dict[str, str]:
    """This process's variables without the ones that would help uv, and a PATH with no uv or Python."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("UV_", "PYTHON", "VIRTUAL_ENV"))}
    system_root = os.environ.get("SYSTEMROOT")
    path = f"{system_root}\\System32;{system_root}" if system_root else "/usr/bin:/bin"
    env = {k: v for k, v in env.items() if k.upper() != "PATH"} | {"PATH": path}
    if "UV_FIND_LINKS" in os.environ:
        env["UV_FIND_LINKS"] = str(Path(os.environ["UV_FIND_LINKS"]).resolve())
    return env


def server_command(folder: Path, home: Path, *, allow_drafts: bool, uv: str | None) -> tuple[list[str], dict[str, str]]:
    """The command and variables from the manifest, with its placeholders filled in as Claude Desktop does."""
    config = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["server"]["mcp_config"]
    values = {
        "${__dirname}": str(folder),
        "${HOME}": str(home),
        "${user_config.batbase_url}": "http://127.0.0.1:9",
        "${user_config.allow_drafts}": "true" if allow_drafts else "false",
    }

    def fill(text: str) -> str:
        for placeholder, value in values.items():
            text = text.replace(placeholder, value)
        if "${" in text:
            raise ValueError(f"Unknown placeholder in {text}")
        return text

    command = [uv or fill(config["command"]), *(fill(arg) for arg in config["args"])]
    return command, bare_environment() | {name: fill(value) for name, value in config["env"].items()}


def list_tools(command: list[str], env: dict[str, str]) -> tuple[set[str], float]:
    """Start the server, return its tool names and the seconds until it answered ``initialize``."""
    started = time.monotonic()
    server = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    watchdog = threading.Timer(300, server.kill)
    watchdog.start()
    try:
        assert server.stdin and server.stdout
        for message in MESSAGES:
            server.stdin.write(json.dumps(message) + "\n")
        server.stdin.flush()
        first_answer = None
        for line in server.stdout:
            answer = json.loads(line)
            if answer.get("id") == 1:
                first_answer = time.monotonic() - started
            elif answer.get("id") == 2 and first_answer is not None:
                return {tool["name"] for tool in answer["result"]["tools"]}, first_answer
        raise RuntimeError(f"The server stopped with exit code {server.wait()} before it listed its tools")
    finally:
        watchdog.cancel()
        if server.stdin:
            server.stdin.close()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()


def check(mcpb: Path, uv: str | None) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as scratch:
        folder = Path(scratch) / "Claude Extensions" / "batbase"
        zipfile.ZipFile(mcpb).extractall(folder)
        home = Path(scratch) / "Kari Nordmann"

        command, env = server_command(folder, home, allow_drafts=False, uv=uv)
        tools, seconds = list_tools(command, env)
        print(f"First start: {seconds:.1f} s, {len(tools)} tools")
        if READ_TOOL not in tools or DRAFT_TOOL in tools:
            raise RuntimeError(f"Wrong tools with the switch off: {sorted(tools)}")
        if seconds > START_LIMIT_S:
            raise RuntimeError(f"The first start took more than {START_LIMIT_S} s")

        command, env = server_command(folder, home, allow_drafts=True, uv=uv)
        tools, seconds = list_tools(command, env)
        print(f"Second start: {seconds:.1f} s, {len(tools)} tools with adding records on")
        if DRAFT_TOOL not in tools:
            raise RuntimeError(f"No {DRAFT_TOOL} with the switch on: {sorted(tools)}")

        # Claude Desktop may stop and restart a server that is slow to answer. An
        # unfinished download must not be left in a state that blocks the next start.
        home = Path(scratch) / "Interrupted"
        command, env = server_command(folder, home, allow_drafts=False, uv=uv)
        interrupted = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        time.sleep(2)
        interrupted.kill()
        tools, seconds = list_tools(command, env)
        print(f"Start after an interrupted first start: {seconds:.1f} s, {len(tools)} tools")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check that the BatBase extension starts.")
    parser.add_argument("mcpb", type=Path)
    parser.add_argument("--uv", help="run this uv instead of the uv.exe in the file")
    args = parser.parse_args()
    check(args.mcpb, args.uv)


if __name__ == "__main__":
    main()
