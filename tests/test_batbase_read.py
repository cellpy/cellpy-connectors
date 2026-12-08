"""Offline tests for `cellpy connectors batbase read`. No network, no cellpy."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import BatBaseAuthError
from cellpy_connectors.batbase import cli as batbase_cli
from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json
from cellpy_connectors.batbase_results import (
    META_KEYS,
    load_files_map,
    parse_cycles,
    parse_series,
)
from cellpy_connectors.processing.read import ReadInput, ReadRequest
from cellpy_connectors.processing.read import read_cellpy as _pipeline_read


def read_cellpy(path, *, layout="columns", load=None, raw_uris=(), path_map=None, uri, test_id, **options):
    """The read API with one keyword per option, for these tests (#62 moved the options into
    `ReadInput` / `ReadRequest`). ``layout="rows"`` reads with BatBase's `FilesRowsLayout`, and the
    result's ``as_dict()`` is then the ``--files`` row JSON."""
    item = ReadInput(path, uri, test_id, tuple(raw_uris))
    request = ReadRequest(path_map=path_map or [], **options)
    loader = {} if load is None else {"load": load}  # None: the real cellpy loader
    if layout != "rows":
        return _pipeline_read(item, request, **loader)
    return _RowsView(_pipeline_read(item, request, layout=FilesRowsLayout(), **loader))


class _RowsView:
    """A `ReadResult` whose ``as_dict()`` is ``files_row_json``."""

    def __init__(self, result):
        self._result = result

    def __getattr__(self, name):
        return getattr(self._result, name)

    def as_dict(self):
        return files_row_json(self._result)


class Frame:
    def __init__(self, columns: dict[str, list]):
        self._columns = columns
        self.columns = list(columns)
        self._n = len(next(iter(columns.values()))) if columns else 0
        self.index = list(range(self._n))

    def __getitem__(self, key):
        return self._columns[key]

    def __len__(self):
        return self._n


class Units:
    charge = "mAh"
    specific_gravimetric = "g"
    specific_areal = "cm**2"
    mass = "mg"
    area = "cm**2"
    nominal_capacity = "mAh"


class FileId:
    def __init__(self, name):
        self.name = name


class Data:
    def __init__(self, summary=None, steps=None, mass=12.0, area=1.54):
        self.summary = summary
        self.steps = steps
        self.mass = mass
        self.active_electrode_area = area
        self.nom_cap = 3000.0
        self.raw_data_files = [FileId("Test1.csv")]


class Cell:
    def __init__(self, summary=None, steps=None, mass=12.0, area=1.54):
        self.data = Data(summary, steps, mass, area)
        self.cellpy_units = Units()
        self.cell_name = "LG839"
        self.tester = "pec_csv"


def _summary():
    return Frame(
        {
            "cycle_index": [1, 2, 3, 5],
            "discharge_capacity_absolute": [10.0, float("nan"), 8.0, 0.0],
            "charge_capacity_absolute": [11.0, 10.0, 9.0, 1.0],
            "coulombic_efficiency": [90.0, 99.0, 98.0, 50.0],
            "discharge_capacity_gravimetric": [100.0, 90.0, 80.0, 0.0],
            "date_time": ["2026-01-01T00:00:00", "2026-01-02T00:00:00", "2026-01-03T00:00:00", "2026-01-05T00:00:00"],
        }
    )


def _read(path: Path, cell, **kwargs):
    return read_cellpy(
        path,
        uri=kwargs.pop("uri", "file://example.cellpy"),
        test_id=kwargs.pop("test_id", None),
        what=kwargs.pop("what", "summary"),
        series=kwargs.pop("series", None),
        columns=kwargs.pop("columns", None),
        cycles=kwargs.pop("cycles", None),
        retention_ref=kwargs.pop("retention_ref", None),
        max_rows=kwargs.pop("max_rows", 10000),
        load=lambda _path: cell,
    )


def test_default_series_units_cycle_first_and_nan_is_null(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"not-a-zip")
    result = _read(path, Cell(_summary()))
    payload = result.as_dict()

    assert result.ok, result.error
    assert [column["name"] for column in payload["columns"]][:1] == ["cycle"]
    discharge = next(column for column in payload["columns"] if column["name"] == "discharge_capacity")
    assert discharge["unit"] == "mAh"
    assert discharge["source"] == "discharge_capacity_absolute"
    assert payload["data"]["discharge_capacity"][1] is None
    assert payload["data"]["capacity_retention"] == [100.0, None, 80.0, 0.0]
    assert payload["retention_ref_cycle"] == 1
    assert payload["rows"] == 4
    assert payload["truncated"] is False
    assert payload["size"] == path.stat().st_size


def test_retention_ref_and_a_zero_reference(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    chosen = _read(path, Cell(_summary()), series=("cycle", "discharge_capacity", "capacity_retention"), retention_ref=3)
    assert chosen.ok
    assert chosen.retention_ref_cycle == 3
    assert chosen.data["capacity_retention"][0] == pytest.approx(10 / 8 * 100)

    missing = _read(path, Cell(_summary()), series=("capacity_retention",), retention_ref=9)
    assert missing.ok
    assert missing.data["capacity_retention"] == [None, None, None, None]
    assert any("retention reference" in warning for warning in missing.warnings)

    zero = _read(path, Cell(_summary()), series=("capacity_retention",), retention_ref=5)
    assert zero.ok
    assert zero.data["capacity_retention"] == [None, None, None, None]
    assert any("retention reference" in warning for warning in zero.warnings)


def test_cycles_filter_and_max_rows(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    wanted = parse_cycles("2-3,5")
    filtered = _read(path, Cell(_summary()), cycles=wanted)
    assert filtered.data["cycle"] == [2, 3, 5]
    capped = _read(path, Cell(_summary()), max_rows=2)
    assert capped.rows == 2
    assert capped.truncated is True
    assert capped.data["cycle"] == [1, 2]


def test_summary_prefers_cycle_num_over_zero_based_index(tmp_path):
    """cellpy v9 summaries use cycle_num + a 0-based RangeIndex (#22)."""
    path = tmp_path / "v9.cellpy"
    path.write_bytes(b"x")
    summary = Frame(
        {
            "cycle_num": [1, 2, 3, 4, 5, 6],
            "discharge_capacity_absolute": [0.0, 10.0, 11.0, 12.0, 13.0, 0.002],
            "charge_capacity_absolute": [1.0, 10.0, 11.0, 12.0, 13.0, 0.0],
            "coulombic_efficiency": [0.0, 99.0, 98.0, 97.0, 96.0, 0.0],
        }
    )
    # Frame.index defaults to range(n) → [0, 1, …]; must not win over cycle_num.
    result = _read(path, Cell(summary), series=("cycle", "discharge_capacity"))
    assert result.ok, result.error
    assert result.data["cycle"] == [1, 2, 3, 4, 5, 6]
    cycle_col = next(column for column in result.as_dict()["columns"] if column["name"] == "cycle")
    assert cycle_col["source"] == "cycle_num"
    filtered = _read(path, Cell(summary), series=("cycle",), cycles=parse_cycles("2-3"))
    assert filtered.data["cycle"] == [2, 3]
    # retention_ref_cycle uses real cycle numbers, not the 0-based index
    full = _read(path, Cell(summary), series=("cycle", "discharge_capacity", "capacity_retention"))
    assert full.retention_ref_cycle == 2


def test_summary_falls_back_to_cycle_index_when_no_cycle_num(tmp_path):
    path = tmp_path / "older.cellpy"
    path.write_bytes(b"x")
    result = _read(path, Cell(_summary()), series=("cycle",))
    assert result.ok
    assert result.data["cycle"] == [1, 2, 3, 5]
    cycle_col = next(column for column in result.as_dict()["columns"] if column["name"] == "cycle")
    assert cycle_col["source"] == "cycle_index"


def test_missing_and_unreadable_files_fail_their_own_line(tmp_path):
    missing = tmp_path / "gone.cellpy"
    bad = tmp_path / "bad.cellpy"
    bad.write_bytes(b"nope")

    def load(path: Path):
        raise ValueError("not a cellpy file")

    gone = read_cellpy(
        missing,
        uri=str(missing),
        test_id=None,
        what="summary",
        series=None,
        columns=None,
        cycles=None,
        retention_ref=None,
        max_rows=10,
        load=load,
    )
    unreadable = read_cellpy(
        bad,
        uri=str(bad),
        test_id=None,
        what="summary",
        series=None,
        columns=None,
        cycles=None,
        retention_ref=None,
        max_rows=10,
        load=load,
    )
    assert gone.ok is False and "FileNotFoundError" in gone.error
    assert unreadable.ok is False and "ValueError" in unreadable.error and "not a cellpy file" in unreadable.error


def test_meta_has_the_documented_keys(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    result = _read(path, Cell(_summary()), what="meta")
    assert result.ok, result.error
    assert set(result.meta) == set(META_KEYS)
    assert result.meta["cell_name"] == "LG839"
    assert result.meta["mass"] == 12.0
    assert result.meta["mass_unit"] == "mg"
    assert result.meta["instrument"] == "pec_csv"
    assert result.meta["raw_file_names"] == ["Test1.csv"]
    assert result.meta["cycles"] == 4
    assert result.meta["first_test_time"] == "2026-01-01T00:00:00"
    assert result.as_dict().get("columns") is None
    assert "data" not in result.as_dict()


def test_steps_columns_pass_through_and_a_missing_name_warns(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    steps = Frame({"cycle": [1, 1, 2], "voltage": [3.0, 3.1, 3.2]})
    result = _read(path, Cell(steps=steps), what="steps", columns=("voltage", "missing"))
    assert result.ok
    assert result.data["voltage"] == [3.0, 3.1, 3.2]
    assert result.data["missing"] == [None, None, None]
    assert any("missing" in warning for warning in result.warnings)


def test_gravimetric_without_mass_is_null_and_warns(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    result = _read(
        path,
        Cell(_summary(), mass=0),
        series=("discharge_capacity_gravimetric",),
    )
    assert result.ok
    assert result.data["discharge_capacity_gravimetric"] == [None, None, None, None]
    assert "no active mass: *_gravimetric is null" in result.warnings


def test_parse_series_rejects_unknown_names_and_steps():
    with pytest.raises(ValueError, match="known names"):
        parse_series("nope", what="summary")
    with pytest.raises(ValueError, match="only valid with --what summary"):
        parse_series("cycle", what="steps")
    assert parse_series(None, what="summary")[0] == "cycle"


class FakeClient:
    def __init__(self, rows, fail=None):
        self.rows = rows
        self.fail = fail
        self.posted = []
        self.writes = []

    def get(self, endpoint, **params):
        if self.fail:
            raise self.fail
        test_id = int(endpoint.rstrip("/").rsplit("/", 1)[-1])
        return self.rows[test_id]

    def post(self, endpoint, payload):
        self.posted.append((endpoint, payload))
        return {}

    def put(self, endpoint, payload):
        self.writes.append(("put", endpoint))

    def patch(self, endpoint, payload):
        self.writes.append(("patch", endpoint))


def _patch_load(monkeypatch, cell):
    import cellpy_connectors.processing.read as results

    original = results.read_cellpy

    def wrapped(*args, **kwargs):
        kwargs["load"] = lambda path: cell
        return original(*args, **kwargs)

    monkeypatch.setattr(results, "read_cellpy", wrapped)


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


def _rows(path: Path, cell, **kwargs):
    return read_cellpy(
        path,
        uri=str(path),
        test_id=kwargs.pop("test_id", 25195),
        what=kwargs.pop("what", "summary"),
        series=None,
        columns=kwargs.pop("columns", None),
        cycles=kwargs.pop("cycles", None),
        retention_ref=kwargs.pop("retention_ref", None),
        max_rows=kwargs.pop("max_rows", None),
        layout="rows",
        load=lambda _path: cell,
    )


def test_files_layout_is_row_oriented_and_puts_cycle_first(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"not-a-zip")
    payload = _rows(path, Cell(_summary()), columns=("discharge_capacity", "cycle")).as_dict()

    assert payload["ok"] is True
    assert payload["error"] is None
    assert payload["test_id"] == 25195
    assert payload["columns"] == ["cycle", "discharge_capacity"]
    assert all(isinstance(name, str) for name in payload["columns"])
    assert payload["units"] == {"cycle": None, "discharge_capacity": "mAh"}
    assert payload["rows"] == [[1, 10.0], [2, None], [3, 8.0], [5, 0.0]]
    assert payload["mtime"].endswith("Z")
    assert "data" not in payload

    defaults = _rows(path, Cell(_summary())).as_dict()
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
    chosen = _rows(
        path,
        Cell(_summary()),
        columns=("capacity_retention",),
        retention_ref=3,
    ).as_dict()
    assert chosen["rows"][0] == [pytest.approx(10 / 8 * 100)]

    missing = _rows(path, Cell(_summary()), columns=("capacity_retention",), retention_ref=9)
    assert missing.ok
    assert missing.as_dict()["rows"] == [[None], [None], [None], [None]]
    assert any("retention reference" in warning for warning in missing.warnings)

    zero = _rows(path, Cell(_summary()), columns=("capacity_retention",), retention_ref=5)
    assert zero.as_dict()["rows"] == [[None], [None], [None], [None]]
    assert any("retention reference" in warning for warning in zero.warnings)

    filtered = _rows(path, Cell(_summary()), cycles=parse_cycles("2-3,5")).as_dict()
    assert [row[0] for row in filtered["rows"]] == [2, 3, 5]

    wide = Frame(
        {
            "cycle_index": list(range(1, 10002)),
            "discharge_capacity_absolute": [1.0] * 10001,
        }
    )
    uncapped = _rows(path, Cell(wide), columns=("cycle",))
    assert uncapped.rows == 10001
    assert "truncated" not in uncapped.as_dict()
    capped = _rows(path, Cell(_summary()), columns=("cycle",), max_rows=2).as_dict()
    assert capped["rows"] == [[1], [2]]
    assert capped["truncated"] is True


def test_files_layout_warnings_steps_meta_and_bad_files(tmp_path):
    path = tmp_path / "a.cellpy"
    path.write_bytes(b"x")
    missing_name = _rows(path, Cell(_summary()), columns=("date_time", "not_a_column")).as_dict()
    assert missing_name["ok"] is True
    assert missing_name["columns"] == ["date_time", "not_a_column"]
    assert missing_name["rows"][0][0] == "2026-01-01T00:00:00"
    assert missing_name["rows"][0][1] is None
    assert any("not_a_column" in warning for warning in missing_name["warnings"])

    light = _rows(path, Cell(_summary(), mass=0), columns=("discharge_capacity_gravimetric",)).as_dict()
    assert light["rows"] == [[None], [None], [None], [None]]
    assert "no active mass: *_gravimetric is null" in light["warnings"]

    steps = Frame({"voltage": [3.0, 3.1], "cycle": [1, 2]})
    step_payload = _rows(path, Cell(steps=steps), what="steps").as_dict()
    assert step_payload["columns"] == ["cycle", "voltage"]
    assert step_payload["rows"] == [[1, 3.0], [2, 3.1]]

    meta = _rows(path, Cell(_summary()), what="meta").as_dict()
    assert meta["columns"] == [] and meta["rows"] == []
    assert set(meta["meta"]) == set(META_KEYS)

    infinite = Frame({"cycle_index": [1], "discharge_capacity_absolute": [float("inf")]})
    assert _rows(path, Cell(infinite), columns=("discharge_capacity",)).as_dict()["rows"] == [[None]]

    def explode(cell_path: Path):
        raise ValueError("not a cellpy file")

    bad = read_cellpy(
        path,
        uri=str(path),
        test_id=4,
        what="summary",
        series=None,
        columns=None,
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
        load=explode,
    )
    assert bad.ok is False
    assert bad.as_dict()["error"] == "ValueError: not a cellpy file"
    assert bad.as_dict()["mtime"].endswith("Z")
    assert "columns" not in bad.as_dict()


def test_load_files_map_keeps_order_and_rejects_a_bad_document(tmp_path):
    from cellpy_connectors.batbase_results import FilesTarget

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


def test_read_integration_against_pec_multiple_tests(tmp_path):
    cellpy = pytest.importorskip("cellpy")
    pytest.importorskip("cellpy.utils.readings")
    folder = Path(__file__).parent / "data" / "pec_multiple_tests"
    sources = sorted(folder.glob("*.csv"))
    if not sources:
        pytest.skip("pec_multiple_tests is not available")
    # One file is enough to compare summary columns; the folder is the fixture the issue names.
    raw = sources[0]
    target = tmp_path / "out.cellpy"
    from tests._process import process_test

    class Client:
        def get(self, endpoint, **params):
            return {"files": [{"uri": str(raw), "kind": "raw", "order": 0, "instrument_loader": "pec_csv"}]}

        def post(self, endpoint, payload):
            return {"created": len(payload["readings"]), "updated": 0, "readings": []}

    result = process_test(Client(), 25195, path_map=[], cellpy_target=str(target))
    if not result.ok:
        pytest.skip(f"cellpy could not process the pec fixture: {result.error}")
    assert target.is_file()
    read = read_cellpy(
        target,
        uri=str(target),
        test_id=25195,
        what="summary",
        series=("cycle", "discharge_capacity", "coulombic_efficiency"),
        columns=None,
        cycles=None,
        retention_ref=None,
        max_rows=10000,
    )
    assert read.ok, read.error
    loaded = cellpy.get(str(target))
    summary = loaded.data.summary
    assert read.data["discharge_capacity"] == pytest.approx(
        [None if math.isnan(value) else float(value) for value in summary["discharge_capacity_absolute"]],
        rel=1e-9,
        nan_ok=True,
    )
    assert read.data["coulombic_efficiency"] == pytest.approx(
        [None if math.isnan(value) else float(value) for value in summary["coulombic_efficiency"]],
        rel=1e-9,
        nan_ok=True,
    )
    rows = read_cellpy(
        target,
        uri=str(target),
        test_id=25195,
        what="summary",
        series=None,
        columns=("cycle", "discharge_capacity", "coulombic_efficiency"),
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
    )
    assert rows.ok, rows.error
    payload = rows.as_dict()
    discharge_at = payload["columns"].index("discharge_capacity")
    efficiency_at = payload["columns"].index("coulombic_efficiency")
    assert [row[discharge_at] for row in payload["rows"]] == pytest.approx(
        [None if math.isnan(value) else float(value) for value in summary["discharge_capacity_absolute"]],
        rel=1e-9,
        nan_ok=True,
    )
    assert [row[efficiency_at] for row in payload["rows"]] == pytest.approx(
        [None if math.isnan(value) else float(value) for value in summary["coulombic_efficiency"]],
        rel=1e-9,
        nan_ok=True,
    )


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
        path,
        uri=str(path),
        test_id=10,
        what="summary",
        series=None,
        columns=("cycle", "discharge_capacity"),
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
        load=lambda _p: cell,
    )
    assert whole.ok and len(whole.as_dict()["rows"]) == 4
    sliced = read_cellpy(
        path,
        uri=str(path),
        test_id=10,
        what="summary",
        series=None,
        columns=("cycle", "discharge_capacity"),
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
        load=lambda _p: cell,
        raw_uris=("smb://raw/TestB.csv",),
    )
    assert sliced.ok, sliced.error
    payload = sliced.as_dict()
    assert payload["rows"] == [[1, 20.0], [2, 19.0]]
    missing = read_cellpy(
        path,
        uri=str(path),
        test_id=10,
        what="summary",
        series=None,
        columns=None,
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
        load=lambda _p: cell,
        raw_uris=("smb://raw/gone.csv",),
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
        path,
        uri=str(path),
        test_id=10,
        what="summary",
        series=None,
        columns=("cycle", "discharge_capacity"),
        cycles=None,
        retention_ref=None,
        max_rows=None,
        layout="rows",
        load=lambda _p: cell,
        raw_uris=("smb://raw/TestB.csv",),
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
        from cellpy_connectors.batbase_results import ReadResult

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
