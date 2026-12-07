"""``cellpy connectors batbase extract`` exit codes and messages (#59). No cellpy needed."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli


def _extract(*args: str):
    return CliRunner().invoke(cli.app, ["batbase", "extract", "--path-map", "", *args], env={"NO_COLOR": "1"})


def test_raw_file_without_instrument_is_a_usage_error(tmp_path):
    raw = tmp_path / "Test1.csv"
    raw.write_text("raw")
    outcome = _extract("--file", str(raw))
    assert outcome.exit_code == 2
    assert outcome.output == "--instrument is required for raw files\n"


def test_missing_file_is_a_usage_error(tmp_path):
    outcome = _extract("--file", str(tmp_path / "nope.cellpy"))
    assert outcome.exit_code == 2
    assert outcome.output == f"file not found: {tmp_path / 'nope.cellpy'}\n"


def test_a_load_failure_exits_1_with_its_type(tmp_path, monkeypatch):
    built = tmp_path / "cell.cellpy"
    built.write_bytes(b"not a zip")

    def broken(path):
        raise OSError("cannot read cell.cellpy")

    monkeypatch.setattr("cellpy_connectors.processing.files.default_open_built", broken)
    outcome = _extract("--file", str(built))
    assert outcome.exit_code == 1
    assert outcome.output == "OSError: cannot read cell.cellpy\n"


def test_a_reading_names_error_exits_1_with_its_message(tmp_path, monkeypatch):
    from cellpy_connectors.processing.readings import ReadingNamesError

    built = tmp_path / "cell.cellpy"
    built.write_bytes(b"cellpy")

    def no_rates(cell, **kwargs):
        raise ReadingNamesError("this cellpy has no rates=")

    monkeypatch.setattr("cellpy_connectors.processing.files.default_open_built", lambda path: "cell")
    monkeypatch.setattr("cellpy_connectors.processing.readings.extract_checkup_readings", no_rates)
    outcome = _extract("--file", str(built))
    assert outcome.exit_code == 1
    assert outcome.output == "this cellpy has no rates=\n"


@pytest.mark.parametrize("name", ["cell.cellpy", "CELL.CELLPY"])
def test_a_cellpy_file_needs_no_instrument(tmp_path, monkeypatch, name):
    built = tmp_path / name
    built.write_bytes(b"cellpy")
    monkeypatch.setattr("cellpy_connectors.processing.files.default_open_built", lambda path: "cell")
    monkeypatch.setattr("cellpy_connectors.processing.readings.extract_checkup_readings", lambda cell, **kw: [])
    outcome = _extract("--file", str(built))
    assert outcome.exit_code == 0, outcome.output
    assert outcome.output == f'{{"ok": true, "path": "{built}", "readings": []}}\n'
