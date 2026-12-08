"""``read --files``: BatBase's row layout, the files map, and raw_uris slicing. No network, no cellpy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import cli as batbase_cli
from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json, load_files_map
from cellpy_connectors.processing.read import ReadInput, ReadRequest, read_cellpy
from cellpy_connectors.processing.read_options import META_KEYS, parse_cycles
from tests.read_fakes import (
    Cell,
    FileId,
    Frame,
    _patch_load,
    _summary,
)


def _rows(path: Path, cell, **kwargs):
    return read_cellpy(
        ReadInput(path, uri=str(path), test_id=kwargs.pop("test_id", 25195)),
        ReadRequest(
            what=kwargs.pop("what", "summary"),
            columns=kwargs.pop("columns", None),
            cycles=kwargs.pop("cycles", None),
            retention_ref=kwargs.pop("retention_ref", None),
            max_rows=kwargs.pop("max_rows", None),
        ),
        layout=FilesRowsLayout(),
        load=lambda _path: cell,
    )


def test_files_layout_is_row_oriented_and_puts_cycle_first(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"not-a-zip")
    payload = files_row_json(_rows(path, Cell(_summary()), columns=("discharge_capacity", "cycle")))

    assert payload["ok"] is True
    assert payload["error"] is None
    assert payload["test_id"] == 25195
    assert payload["columns"] == ["cycle", "discharge_capacity"]
    assert all(isinstance(name, str) for name in payload["columns"])
    assert payload["units"] == {"cycle": None, "discharge_capacity": "mAh"}
    assert payload["rows"] == [[1, 10.0], [2, None], [3, 8.0], [5, 0.0]]
    assert payload["mtime"].endswith("Z")
    assert "data" not in payload

    defaults = files_row_json(_rows(path, Cell(_summary())))
    assert defaults["columns"] == [
        "cycle",
        "discharge_capacity",
        "charge_capacity",
        "coulombic_efficiency",
        "capacity_retention",
    ]
    assert defaults["rows"][0] == [1, 10.0, 11.0, 90.0, 100.0]
    assert defaults["rows"][2][4] == 80.0
    assert defaults["units"]["capacity_retention"] == "%"


def test_files_layout_retention_cycles_and_no_default_row_cap(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    chosen = files_row_json(_rows(
        path,
        Cell(_summary()),
        columns=("capacity_retention",),
        retention_ref=3,
    ))
    assert chosen["rows"][0] == [pytest.approx(10 / 8 * 100)]

    missing = _rows(path, Cell(_summary()), columns=("capacity_retention",), retention_ref=9)
    assert missing.ok
    assert files_row_json(missing)["rows"] == [[None], [None], [None], [None]]
    assert any("retention reference" in warning for warning in missing.warnings)

    zero = _rows(path, Cell(_summary()), columns=("capacity_retention",), retention_ref=5)
    assert files_row_json(zero)["rows"] == [[None], [None], [None], [None]]
    assert any("retention reference" in warning for warning in zero.warnings)

    filtered = files_row_json(_rows(path, Cell(_summary()), cycles=parse_cycles("2-3,5")))
    assert [row[0] for row in filtered["rows"]] == [2, 3, 5]

    wide = Frame(
        {
            "cycle_index": list(range(1, 10002)),
            "discharge_capacity_absolute": [1.0] * 10001,
        }
    )
    uncapped = _rows(path, Cell(wide), columns=("cycle",))
    assert uncapped.rows == 10001
    assert "truncated" not in files_row_json(uncapped)
    capped = files_row_json(_rows(path, Cell(_summary()), columns=("cycle",), max_rows=2))
    assert capped["rows"] == [[1], [2]]
    assert capped["truncated"] is True


def test_files_layout_warnings_steps_meta_and_bad_files(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    missing_name = files_row_json(_rows(path, Cell(_summary()), columns=("date_time", "not_a_column")))
    assert missing_name["ok"] is True
    assert missing_name["columns"] == ["date_time", "not_a_column"]
    assert missing_name["rows"][0][0] == "2026-01-01T00:00:00"
    assert missing_name["rows"][0][1] is None
    assert any("not_a_column" in warning for warning in missing_name["warnings"])

    light = files_row_json(_rows(path, Cell(_summary(), mass=0), columns=("discharge_capacity_gravimetric",)))
    assert light["rows"] == [[None], [None], [None], [None]]
    assert "no active mass: *_gravimetric is null" in light["warnings"]

    steps = Frame({"voltage": [3.0, 3.1], "cycle": [1, 2]})
    step_payload = files_row_json(_rows(path, Cell(steps=steps), what="steps"))
    assert step_payload["columns"] == ["cycle", "voltage"]
    assert step_payload["rows"] == [[1, 3.0], [2, 3.1]]

    meta = files_row_json(_rows(path, Cell(_summary()), what="meta"))
    assert meta["columns"] == [] and meta["rows"] == []
    assert set(meta["meta"]) == set(META_KEYS)

    infinite = Frame({"cycle_index": [1], "discharge_capacity_absolute": [float("inf")]})
    assert files_row_json(_rows(path, Cell(infinite), columns=("discharge_capacity",)))["rows"] == [[None]]

    def explode(cell_path: Path):
        raise ValueError("not a cellpy file")

    bad = read_cellpy(
        ReadInput(path, uri=str(path), test_id=4),
        ReadRequest(what="summary"),
        layout=FilesRowsLayout(),
        load=explode,
    )
    assert bad.ok is False
    assert files_row_json(bad)["error"] == "ValueError: not a cellpy file"
    assert files_row_json(bad)["mtime"].endswith("Z")
    assert "columns" not in files_row_json(bad)


def test_load_files_map_keeps_order_and_rejects_a_bad_document(tmp_path):
    from cellpy_connectors.batbase.formats import FilesTarget

    spec = tmp_path / "files.json"
    spec.write_text('{"20": "b.cellpy", "3": "a.cellpy"}', encoding="utf-8")
    assert load_files_map(str(spec)) == (
        FilesTarget(20, Path("b.cellpy")),
        FilesTarget(3, Path("a.cellpy")),
    )
    spec.write_text(
        json.dumps(
            {
                "20": {"path": "b.cellpy", "raw_uris": ["smb://raw/a.csv"]},
                "3": {"path": "a.cellpy"},
            }
        ),
        encoding="utf-8",
    )
    assert load_files_map(str(spec)) == (
        FilesTarget(20, Path("b.cellpy"), ("smb://raw/a.csv",)),
        FilesTarget(3, Path("a.cellpy")),
    )
    spec.write_text("[1]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        load_files_map(str(spec))
    spec.write_text('{"x": "a.cellpy"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not an integer"):
        load_files_map(str(spec))
    spec.write_text('{"1": {"path": "a.cellpy", "raw_uris": [1]}}', encoding="utf-8")
    with pytest.raises(ValueError, match="raw_uris"):
        load_files_map(str(spec))


def test_cli_files_map_matches_the_batbase_worker_contract(monkeypatch, tmp_path):
    # Same argv order as BatBase runs.cycling._command.
    good = tmp_path / "good.cellpy"
    good.write_bytes(b"x")
    spec = tmp_path / "files.json"
    spec.write_text(json.dumps({"25195": str(good)}), encoding="utf-8")
    before = {path.name for path in tmp_path.iterdir()}
    monkeypatch.setattr(batbase_cli, "_client", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no API")))
    monkeypatch.setenv("CELLPY_BATBASE_PATH_MAP", "not-a-map")
    monkeypatch.delenv("CELLPY_BATBASE_URL", raising=False)
    monkeypatch.delenv("CELLPY_BATBASE_TOKEN", raising=False)
    _patch_load(monkeypatch, Cell(_summary()))
    outcome = CliRunner().invoke(
        cli.app,
        [
            "batbase",
            "read",
            "--what",
            "summary",
            "--files",
            str(spec),
            "--columns",
            "discharge_capacity,cycle",
            "--cycles",
            "2-3,5",
            "--json",
        ],
    )
    lines = [json.loads(line) for line in outcome.stdout.splitlines() if line.startswith("{")]
    assert outcome.exit_code == 0, outcome.output
    assert lines[0]["test_id"] == 25195
    assert lines[0]["ok"] is True and lines[0]["error"] is None
    assert lines[0]["columns"] == ["cycle", "discharge_capacity"]
    assert lines[0]["units"]["discharge_capacity"] == "mAh"
    assert lines[0]["rows"] == [[2, None], [3, 8.0], [5, 0.0]]
    assert {path.name for path in tmp_path.iterdir()} == before


def test_cli_files_one_bad_file_still_prints_every_key(monkeypatch, tmp_path):
    good = tmp_path / "good.cellpy"
    good.write_bytes(b"x")
    missing = tmp_path / "gone.cellpy"
    spec = tmp_path / "files.json"
    spec.write_text(json.dumps({"25195": str(good), "25205": str(missing)}), encoding="utf-8")
    monkeypatch.setattr(batbase_cli, "_client", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no API")))
    _patch_load(monkeypatch, Cell(_summary()))
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "--what", "summary", "--files", str(spec), "--json"],
    )
    lines = [json.loads(line) for line in outcome.stdout.splitlines() if line.startswith("{")]
    assert outcome.exit_code == 1, outcome.output
    assert [line["test_id"] for line in lines] == [25195, 25205]
    assert [line["ok"] for line in lines] == [True, False]
    assert "FileNotFoundError" in lines[1]["error"]


@pytest.mark.parametrize(
    "extra, body, message",
    [
        ([], None, "unreadable"),
        ([], "[]", "JSON object"),
        ([], "{", "not a JSON object"),
        ([], '{"nope": "x.cellpy"}', "not an integer"),
        ([], '{"1": 2}', "must be a path or object"),
        ([], '{"1": {"raw_uris": []}}', "path string"),
        (["--columns", "bad name"], '{"1": "a.cellpy"}', "bad --columns"),
        (["--columns", ",".join(f"c{i}" for i in range(41))], '{"1": "a.cellpy"}', "at most 40"),
        (["--series", "cycle"], '{"1": "a.cellpy"}', "use --columns"),
        (["--cycles", "nope"], '{"1": "a.cellpy"}', "bad --cycles"),
        (["--what", "nope"], '{"1": "a.cellpy"}', "summary, steps, or meta"),
    ],
)
def test_cli_files_usage_errors_exit_2_before_load(tmp_path, monkeypatch, extra, body, message):
    spec = tmp_path / "files.json"
    if body is not None:
        spec.write_text(body, encoding="utf-8")
    monkeypatch.setattr(
        "cellpy_connectors.processing.read.read_cellpy",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not load")),
    )
    args = ["batbase", "read", "--what", "summary", "--files", str(spec), *extra]
    if "--what" in extra:
        args = ["batbase", "read", "--files", str(spec), *extra]
    from tests._text import plain

    outcome = CliRunner().invoke(cli.app, args)
    assert outcome.exit_code == 2, outcome.output
    assert message in plain(outcome.output)


def test_cli_files_combined_with_file_or_test_id_exits_2():
    from tests._text import plain

    both_file = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "--file", "a.cellpy", "--files", "f.json", "--what", "summary"],
    )
    both_ids = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "7", "--files", "f.json", "--what", "summary"],
    )
    assert both_file.exit_code == 2 and "only one of" in plain(both_file.output)
    assert both_ids.exit_code == 2 and "only one of" in plain(both_ids.output)


def test_files_raw_uris_slices_summary_to_one_test(tmp_path):
    pd = pytest.importorskip("pandas")
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"x")
    summary = pd.DataFrame(
        {
            "test_id": [0, 0, 1, 1],
            "cycle_num": [1, 2, 1, 2],
            "discharge_capacity_absolute": [10.0, 9.0, 20.0, 19.0],
            "charge_capacity_absolute": [11.0, 10.0, 21.0, 20.0],
            "coulombic_efficiency": [90.0, 91.0, 95.0, 96.0],
        }
    )
    cell = Cell(summary)
    cell.data.raw_data_files = [FileId("TestA.csv"), FileId("TestB.csv")]
    whole = read_cellpy(
        ReadInput(path, uri=str(path), test_id=10),
        ReadRequest(what="summary", columns=("cycle", "discharge_capacity")),
        layout=FilesRowsLayout(),
        load=lambda _p: cell,
    )
    assert whole.ok and len(files_row_json(whole)["rows"]) == 4
    sliced = read_cellpy(
        ReadInput(path, uri=str(path), test_id=10, raw_uris=("smb://raw/TestB.csv",)),
        ReadRequest(what="summary", columns=("cycle", "discharge_capacity")),
        layout=FilesRowsLayout(),
        load=lambda _p: cell,
    )
    assert sliced.ok, sliced.error
    payload = files_row_json(sliced)
    assert payload["rows"] == [[1, 20.0], [2, 19.0]]
    missing = read_cellpy(
        ReadInput(path, uri=str(path), test_id=10, raw_uris=("smb://raw/gone.csv",)),
        ReadRequest(what="summary"),
        layout=FilesRowsLayout(),
        load=lambda _p: cell,
    )
    assert missing.ok is False
    assert "none of its raw files matched" in missing.error


def test_files_raw_uris_requires_test_id_column(tmp_path):
    pd = pytest.importorskip("pandas")
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"x")
    summary = pd.DataFrame(
        {
            "cycle_num": [1, 2, 1, 2],
            "discharge_capacity_absolute": [10.0, 9.0, 20.0, 19.0],
            "charge_capacity_absolute": [11.0, 10.0, 21.0, 20.0],
            "coulombic_efficiency": [90.0, 91.0, 95.0, 96.0],
        }
    )
    cell = Cell(summary)
    cell.data.raw_data_files = [FileId("TestA.csv"), FileId("TestB.csv")]
    result = read_cellpy(
        ReadInput(path, uri=str(path), test_id=10, raw_uris=("smb://raw/TestB.csv",)),
        ReadRequest(what="summary", columns=("cycle", "discharge_capacity")),
        layout=FilesRowsLayout(),
        load=lambda _p: cell,
    )
    assert result.ok is False
    assert "no test_id column" in result.error


def test_cli_files_passes_raw_uris(monkeypatch, tmp_path):
    good = tmp_path / "good.cellpy"
    good.write_bytes(b"x")
    spec = tmp_path / "files.json"
    spec.write_text(
        json.dumps({"25195": {"path": str(good), "raw_uris": ["smb://raw/Test1.csv"]}}),
        encoding="utf-8",
    )
    seen = {}

    def fake_read(item, request, **kwargs):
        seen.update(raw_uris=item.raw_uris, test_id=item.test_id, path=item.path)
        from cellpy_connectors.processing.read import ReadResult

        return ReadResult(
            ok=True,
            test_id=item.test_id,
            what="summary",
            rows=0,
            columns=[{"name": "cycle", "unit": None, "source": "cycle_num"}],
            data={"cycle": []},
            mtime="2026-01-01T00:00:00Z",
        )

    monkeypatch.setattr(batbase_cli, "_client", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no API")))
    monkeypatch.setattr("cellpy_connectors.processing.read.read_cellpy", fake_read)
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "--what", "summary", "--files", str(spec), "--json"],
    )
    assert outcome.exit_code == 0, outcome.output
    assert seen["raw_uris"] == ("smb://raw/Test1.csv",)
    assert seen["test_id"] == 25195
