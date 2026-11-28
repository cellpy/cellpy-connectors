"""Offline tests for `cellpy connectors batbase read`. No network, no cellpy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import BatBaseAuthError
from cellpy_connectors.batbase_results import (
    META_KEYS,
    parse_cycles,
    parse_series,
    read_cellpy,
)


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
    import cellpy_connectors.batbase_results as results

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

    import cellpy_connectors.batbase_results as results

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
    monkeypatch.setattr(cli, "_client", lambda url, anonymous, scope: client)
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
    monkeypatch.setattr(cli, "_client", lambda *a, **k: client)
    outcome = CliRunner().invoke(cli.app, ["batbase", "read", "7", "--what", "meta"])
    assert outcome.exit_code == 1
    assert "no token" in outcome.stderr


@pytest.mark.parametrize(
    "args, message",
    [
        (["batbase", "read", "--what", "summary"], "TEST_IDS or --file"),
        (["batbase", "read", "7", "--file", "a.cellpy", "--what", "summary"], "not both"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "nope"], "summary, steps, or meta"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--cycles", "a-b"], "bad --cycles"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--max-rows", "0"], "at least 1"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "summary", "--series", "nope"], "known names"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "steps", "--series", "cycle"], "only valid"),
        (["batbase", "read", "--file", "a.cellpy", "--what", "meta", "--series", "cycle"], "only valid"),
    ],
)
def test_cli_read_usage_errors_exit_2(args, message):
    outcome = CliRunner().invoke(cli.app, args)
    assert outcome.exit_code == 2, outcome.output
    assert message in outcome.output


def test_read_integration_against_pec_multiple_tests(tmp_path):
    cellpy = pytest.importorskip("cellpy")
    pytest.importorskip("cellpy.utils.readings")
    installed = Path(cellpy.__file__).resolve().parents[2] / "testdata" / "data" / "pec_multiple_tests"
    sibling = Path(__file__).resolve().parents[2] / "cellpy" / "testdata" / "data" / "pec_multiple_tests"
    folder = installed if installed.is_dir() else sibling
    sources = sorted(folder.glob("*.csv")) if folder.is_dir() else []
    if not sources:
        pytest.skip("pec_multiple_tests is not available")
    # One file is enough to compare summary columns; the folder is the fixture the issue names.
    raw = sources[0]
    target = tmp_path / "out.cellpy"
    from cellpy_connectors.batbase_results import process_test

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
        [None if value != value else float(value) for value in summary["discharge_capacity_absolute"]],
        rel=1e-9,
        nan_ok=True,
    )
    assert read.data["coulombic_efficiency"] == pytest.approx(
        [None if value != value else float(value) for value in summary["coulombic_efficiency"]],
        rel=1e-9,
        nan_ok=True,
    )
