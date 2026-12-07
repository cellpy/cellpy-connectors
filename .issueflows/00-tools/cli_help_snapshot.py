"""Snapshot ``--help`` of every ``cellpy connectors`` command into a folder.

BatBase's worker parses this CLI, so refactors must keep it byte-identical.
Take a snapshot before and after the change and compare:

    uv run .issueflows/00-tools/cli_help_snapshot.py /tmp/help-before
    # ... change code ...
    uv run .issueflows/00-tools/cli_help_snapshot.py /tmp/help-after
    diff -r /tmp/help-before /tmp/help-after && echo identical

Commands are discovered from the built app (every registered connector's
sub-app included), so new commands are covered without editing this script.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import typer
from typer.testing import CliRunner

from cellpy_connectors.cli import app


def command_paths(group: Any, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    """Every command path under ``group``, the group itself first.

    Duck-typed on ``.commands`` (Typer >= 0.20 ships its own click copy, so
    its groups are not ``click.Group`` instances).
    """
    paths = [prefix]
    for name in sorted(group.commands):
        command = group.commands[name]
        if hasattr(command, "commands"):
            paths.extend(command_paths(command, (*prefix, name)))
        else:
            paths.append((*prefix, name))
    return paths


def main(out_dir: str) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = typer.main.get_command(app)
    runner = CliRunner()
    paths = command_paths(root)
    for path in paths:
        result = runner.invoke(app, [*path, "--help"], env={"NO_COLOR": "1", "COLUMNS": "120"})
        name = "_".join(path) or "root"
        (out / f"{name}.txt").write_text(f"exit={result.exit_code}\n{result.output}")
    print(f"wrote {len(paths)} help texts to {out}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: cli_help_snapshot.py OUT_DIR")
    main(sys.argv[1])
