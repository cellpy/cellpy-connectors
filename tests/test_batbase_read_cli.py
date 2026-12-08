"""``cellpy connectors batbase read``: --file and test-id modes, usage errors. No network, no cellpy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import BatBaseAuthError
from cellpy_connectors.batbase import cli as batbase_cli
from tests.read_fakes import (
    Cell,
    FakeClient,
    _patch_load,
    _summary,
)


def test_cli_file_mode_prints_each_line_and_creates_nothing(monkeypatch, tmp_path):
    good = tmp_path / "good.cellpy"
    bad = tmp_path / "bad.cellpy"
    good.write_bytes(b"x")
    bad.write_bytes(b"y")
    before = {path.name for path in tmp_path.iterdir()}
    cell = Cell(_summary())

    def load(path: Path):
        if path == bad:
            raise ValueError("not a cellpy file")
        return cell

    import cellpy_connectors.processing.read as results

    original = results.read_cellpy

    def wrapped(*args, **kwargs):
        kwargs["load"] = load
        return original(*args, **kwargs)

    monkeypatch.setattr(results, "read_cellpy", wrapped)
    missing = tmp_path / "gone.cellpy"
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "--file", str(missing), "--file", str(bad), "--file", str(good), "--what", "summary"],
    )
    lines = [json.loads(line) for line in outcome.stdout.splitlines() if line.startswith("{")]
    assert outcome.exit_code == 1
    assert [line["ok"] for line in lines] == [False, False, True]
    assert {path.name for path in tmp_path.iterdir()} == before


def test_cli_test_ids_pick_the_primary_cellpy_file_and_do_not_write(monkeypatch, tmp_path):
    cellpy_file = tmp_path / "cell.cellpy"
    cellpy_file.write_bytes(b"x")
    before = {path.name for path in tmp_path.iterdir()}
    client = FakeClient(
        {
            7: {
                "files": [
                    {"kind": "raw", "uri": "raw.csv", "is_primary": True, "order": 0},
                    {"kind": "cellpy", "uri": str(cellpy_file), "is_primary": False, "order": 1},
                    {"kind": "cellpy", "uri": str(cellpy_file), "is_primary": True, "order": 2},
                ]
            },
            8: {"files": [{"kind": "raw", "uri": "raw.csv", "is_primary": True}]},
        }
    )
    monkeypatch.setattr(batbase_cli, "_client", lambda url, anonymous, scope: client)
    _patch_load(monkeypatch, Cell(_summary()))
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "7", "8", "--what", "summary", "--path-map", ""],
    )
    lines = [json.loads(line) for line in outcome.stdout.splitlines() if line.startswith("{")]
    assert outcome.exit_code == 1
    assert lines[0]["ok"] is True and lines[0]["test_id"] == 7
    assert lines[1]["ok"] is False
    assert "no cellpy file" in lines[1]["error"]
    assert client.posted == [] and client.writes == []
    assert {path.name for path in tmp_path.iterdir()} == before


def test_cli_read_auth_error_stops_the_run(monkeypatch):
    client = FakeClient({}, fail=BatBaseAuthError("no token"))
    monkeypatch.setattr(batbase_cli, "_client", lambda *a, **k: client)
    outcome = CliRunner().invoke(cli.app, ["batbase", "read", "7", "--what", "meta"])
    assert outcome.exit_code == 1
    assert "no token" in outcome.stderr


@pytest.mark.parametrize(
    "args, message",
    [
        (["batbase", "read", "--what", "summary"], "TEST_IDS, --file, or --files"),
        (["batbase", "read", "7", "--file", "a.cellpy", "--what", "summary"], "only one of"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "nope"], "summary, steps, or meta"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--cycles", "a-b"], "bad --cycles"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--max-rows", "0"], "at least 1"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--series", "nope"], "known names"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "steps", "--series", "cycle"], "only valid"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "meta", "--series", "cycle"], "only valid"),
    ],
)
def test_cli_read_usage_errors_exit_2(args, message):
    from tests._text import plain

    outcome = CliRunner().invoke(cli.app, args)
    assert outcome.exit_code == 2, outcome.output
    assert message in plain(outcome.output)
