"""``cellpy connectors batbase peek``: cheap manifest CLI."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import cli_read


def test_peek_manifest_reports_missing_api(monkeypatch) -> None:
    import cellpy

    if hasattr(cellpy, "peek"):
        monkeypatch.delattr(cellpy, "peek")
    payload = cli_read.peek_manifest(Path("missing.cellpy"))
    assert payload["ok"] is False
    assert "peek is not available" in payload["error"]


def test_peek_cli_json(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"x")

    def fake_peek(p: Path) -> SimpleNamespace:
        return SimpleNamespace(
            path=str(p),
            cellpy_file_version=9,
            frames=("summary", "steps"),
            columns={"summary": ("cycle_num", "discharge_capacity")},
            num_rows={"summary": 12, "steps": 40},
            member_sizes={"summary.parquet": 100, "steps.parquet": 200},
            cycle_count=12,
            raw_data_files=1,
            cell={"cell_name": "LG"},
            tests={"0": {"cell_name": "LG"}},
        )

    import cellpy

    monkeypatch.setattr(cellpy, "peek", fake_peek, raising=False)
    outcome = CliRunner().invoke(cli.app, ["batbase", "peek", str(path)])
    assert outcome.exit_code == 0
    payload = json.loads(outcome.stdout)
    assert payload["ok"] is True
    assert payload["cycle_count"] == 12
    assert payload["frames"] == ["summary", "steps"]
    assert payload["columns"]["summary"] == ["cycle_num", "discharge_capacity"]


def test_peek_cli_missing_file_exits_1(monkeypatch, tmp_path: Path) -> None:
    import cellpy

    monkeypatch.setattr(cellpy, "peek", lambda path: None, raising=False)
    outcome = CliRunner().invoke(cli.app, ["batbase", "peek", str(tmp_path / "gone.cellpy")])
    assert outcome.exit_code == 1
    assert json.loads(outcome.stdout)["ok"] is False
