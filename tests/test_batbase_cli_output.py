"""BatBase CLI output and exit codes that had no test before #71's split. No cellpy data needed.

Text (``--no-json``) output of ``process``, ``extract`` and ``read``, and the
usage / failure paths, pinned word for word on the code before the split.
BatBase's worker parses this output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import cli as batbase_cli
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from tests.test_batbase_read import Cell, _summary
from tests.test_batbase_results import FakeClient, FakeReading, _file, _row


def _invoke(*args: str, env: dict[str, str] | None = None) -> Any:
    return CliRunner().invoke(cli.app, ["batbase", *args], env={"NO_COLOR": "1", **(env or {})})


# -- process --------------------------------------------------------------------


@pytest.fixture
def process_fakes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeClient:
    (tmp_path / "a.csv").write_text("x")
    client = FakeClient({7: _row(_file(str(tmp_path / "a.csv"))), 8: _row()})
    monkeypatch.setattr(batbase_cli, "_client", lambda url, anonymous, scope: client)

    def save(cell: object, path: Path) -> None:
        path.write_bytes(b"cellpy")

    monkeypatch.setattr(batbase_cli, "_backend", lambda: DefaultCellpyBackend(load=lambda paths, loader: "cell", save=save))
    monkeypatch.setattr(
        "cellpy_connectors.batbase.processing.reading_extract",
        lambda names, test_id, options: lambda cell: [FakeReading("ocv", 3.5, "V"), FakeReading("capacity", 61.23456789, "Ah")],
    )
    return client


def test_process_text_output(process_fakes: FakeClient, tmp_path: Path) -> None:
    target = tmp_path / "out" / "seven.cellpy"
    targets = tmp_path / "targets.json"
    targets.write_text(json.dumps({"7": str(target)}))

    outcome = _invoke("process", "7", "8", "--path-map", "", "--cellpy-targets", str(targets))

    assert outcome.exit_code == 1
    assert outcome.stdout == f"test 7: posted ocv=3.5 V, capacity=61.2346 Ah wrote {target}\n"
    assert outcome.stderr == "test 8: ProcessingError: Test 8 has no raw files in BatBase (add them under Data files).\n"


def test_process_dry_run_text_says_would_post(process_fakes: FakeClient) -> None:
    outcome = _invoke("process", "7", "--path-map", "", "--dry-run")
    assert outcome.exit_code == 0, outcome.output
    assert outcome.stdout == "test 7: would post ocv=3.5 V, capacity=61.2346 Ah\n"
    assert process_fakes.posted == []


def test_process_text_without_readings(process_fakes: FakeClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "cellpy_connectors.batbase.processing.reading_extract", lambda names, test_id, options: lambda cell: []
    )
    outcome = _invoke("process", "7", "--path-map", "")
    assert outcome.exit_code == 0, outcome.output
    assert outcome.stdout == "test 7: posted no readings\n"


@pytest.mark.parametrize(
    ("args", "env", "message"),
    [
        (["--path-map", "no-equals-sign"], {}, "Invalid value for --path-map"),
        (["--path-map", "", "--reading-names", "{nope"], {}, "Invalid value for --reading-names"),
        (["--path-map", "", "--cellpy-targets", "{nope"], {}, "Invalid value for --cellpy-targets"),
    ],
)
def test_process_usage_errors_exit_2(process_fakes: FakeClient, args: list[str], env: dict[str, str], message: str) -> None:
    outcome = _invoke("process", "7", *args, env=env)
    assert outcome.exit_code == 2
    assert message in outcome.output
    assert process_fakes.posted == []


def test_process_bad_setting_exits_2_with_its_message(process_fakes: FakeClient) -> None:
    outcome = _invoke("process", "7", "--path-map", "", env={"CELLPY_CONNECTORS_STREAM_MIN_MIB": "lots"})
    assert outcome.exit_code == 2
    assert outcome.stdout == ""
    assert outcome.stderr == "CELLPY_CONNECTORS_STREAM_MIN_MIB must be a number of MiB or 'off', got 'lots'.\n"


def test_default_backend_is_the_cellpy_one() -> None:
    assert isinstance(batbase_cli._backend(), DefaultCellpyBackend)


# -- extract --------------------------------------------------------------------


@pytest.fixture
def extract_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def extract(cell: object, **kwargs: Any) -> list[FakeReading]:
        calls.append({"cell": cell, **kwargs})
        return [FakeReading("capacity_c4", 60.123456, "Ah", 3), FakeReading("ocv", 3.6, "V")]

    monkeypatch.setattr("cellpy_connectors.processing.files.default_open_built", lambda path: "built-cell")
    monkeypatch.setattr("cellpy_connectors.processing.readings.extract_checkup_readings", extract)
    return calls


def _built(tmp_path: Path) -> Path:
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"cellpy")
    return path


def test_extract_text_output(extract_calls: list[dict[str, Any]], tmp_path: Path) -> None:
    outcome = _invoke("extract", "--path-map", "", "--file", str(_built(tmp_path)), "--no-json")
    assert outcome.exit_code == 0, outcome.output
    assert outcome.stdout == "capacity_c4=60.1235 Ah cycle 3\nocv=3.6 V\n"


def test_extract_json_output(extract_calls: list[dict[str, Any]], tmp_path: Path) -> None:
    path = _built(tmp_path)
    outcome = _invoke("extract", "--path-map", "", "--file", str(path))
    assert outcome.exit_code == 0, outcome.output
    assert json.loads(outcome.stdout) == {
        "ok": True,
        "path": str(path),
        "readings": [
            {"name": "capacity_c4", "value": 60.123456, "unit": "Ah", "cycle": 3, "note": ""},
            {"name": "ocv", "value": 3.6, "unit": "V", "cycle": None, "note": ""},
        ],
    }


def test_extract_name_list_goes_to_names(extract_calls: list[dict[str, Any]], tmp_path: Path) -> None:
    outcome = _invoke("extract", "--path-map", "", "--file", str(_built(tmp_path)), "--reading-names", "capacity_c4")
    assert outcome.exit_code == 0, outcome.output
    assert extract_calls[0]["cell"] == "built-cell"
    assert extract_calls[0]["rules"] is None
    assert tuple(extract_calls[0]["names"]) == ("capacity_c4",)


def test_extract_one_test_map_gives_its_rules(extract_calls: list[dict[str, Any]], tmp_path: Path) -> None:
    rules = json.dumps({"5": [{"reading": "capacity", "name": "capacity_c4"}]})
    outcome = _invoke("extract", "--path-map", "", "--file", str(_built(tmp_path)), "--reading-names", rules)
    assert outcome.exit_code == 0, outcome.output
    assert [rule.name for rule in extract_calls[0]["rules"]] == ["capacity_c4"]
    assert extract_calls[0]["names"] is None


def test_extract_map_with_several_tests_exits_2(extract_calls: list[dict[str, Any]], tmp_path: Path) -> None:
    rules = json.dumps({"5": [{"reading": "capacity", "name": "capacity_c4"}], "6": []})
    outcome = _invoke("extract", "--path-map", "", "--file", str(_built(tmp_path)), "--reading-names", rules)
    assert outcome.exit_code == 2
    assert outcome.output == "reading-names JSON has several test ids; pass a one-test map or a name list\n"
    assert extract_calls == []


def test_extract_raw_file_loads_with_its_instrument(
    extract_calls: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    raw = tmp_path / "Test1.csv"
    raw.write_text("raw")
    loads: list[tuple[str, str]] = []
    monkeypatch.setattr(cellpy, "get", lambda path, instrument: loads.append((path, instrument)) or "raw-cell")

    outcome = _invoke("extract", "--path-map", "", "--file", str(raw), "--instrument", "pec_csv")

    assert outcome.exit_code == 0, outcome.output
    assert loads == [(str(raw), "pec_csv")]
    assert extract_calls[0]["cell"] == "raw-cell"


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--file", "smb://unmapped/cell.cellpy"], "Invalid value: No local path for 'smb://unmapped/cell.cellpy'. Add its prefix to CELLPY_BATBASE_PATH_MAP"),
        (["--file", "cell.cellpy", "--reading-names", "{nope"], "Invalid value: reading-names JSON is invalid"),
    ],
)
def test_extract_bad_options_exit_2(extract_calls: list[dict[str, Any]], args: list[str], message: str) -> None:
    outcome = _invoke("extract", "--path-map", "", *args)
    assert outcome.exit_code == 2
    assert message in " ".join(outcome.output.split())
    assert extract_calls == []


# -- read -----------------------------------------------------------------------


def _patch_load(monkeypatch: pytest.MonkeyPatch) -> None:
    import cellpy_connectors.processing.read as read

    original = read.read_cellpy

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        kwargs["load"] = lambda path: Cell(_summary())
        return original(*args, **kwargs)

    monkeypatch.setattr(read, "read_cellpy", wrapped)


def test_read_text_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_load(monkeypatch)
    good = _built(tmp_path)
    gone = tmp_path / "gone.cellpy"

    outcome = _invoke("read", "--file", str(good), "--file", str(gone), "--what", "summary", "--no-json")

    assert outcome.exit_code == 1
    assert outcome.stdout == f"summary: 4 {good}\n"
    assert outcome.stderr.startswith("FileNotFoundError: ")
    assert outcome.stderr.endswith("\n") and outcome.stderr.count("\n") == 1


def test_read_meta_text_output(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _patch_load(monkeypatch)
    good = _built(tmp_path)
    outcome = _invoke("read", "--file", str(good), "--what", "meta", "--no-json")
    assert outcome.exit_code == 0, outcome.output
    assert outcome.stdout == f"meta: meta {good}\n"


def test_read_unmapped_file_uri_is_its_own_failed_line(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_load(monkeypatch)
    outcome = _invoke("read", "--file", "smb://unmapped/cell.cellpy", "--what", "summary", "--path-map", "")
    line = json.loads(outcome.stdout)
    assert outcome.exit_code == 1
    assert line["ok"] is False and line["uri"] == "smb://unmapped/cell.cellpy"
    assert line["error"].startswith(f"ProcessingError: No local path for '{line['uri']}'. Add its prefix to CELLPY_BATBASE_PATH_MAP")


def test_read_test_with_unmapped_cellpy_uri_is_its_own_failed_line(monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient({7: {"files": [{"kind": "cellpy", "uri": "smb://unmapped/c.cellpy", "is_primary": True}]}})
    monkeypatch.setattr(batbase_cli, "_client", lambda url, anonymous, scope: client)
    outcome = _invoke("read", "7", "--what", "summary", "--path-map", "")
    line = json.loads(outcome.stdout)
    assert outcome.exit_code == 1
    assert (line["ok"], line["test_id"], line["uri"]) == (False, 7, "smb://unmapped/c.cellpy")
    assert line["error"].startswith(f"ProcessingError: No local path for '{line['uri']}'. Add its prefix to CELLPY_BATBASE_PATH_MAP")
