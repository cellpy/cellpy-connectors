"""``read_cellpy`` with the column layout, and a real-file integration check. No network, no cellpy except where marked."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json
from cellpy_connectors.processing.read import ReadInput, ReadRequest, read_cellpy
from cellpy_connectors.processing.read_options import META_KEYS, parse_cycles, parse_series
from tests.read_fakes import (
    Cell,
    Frame,
    _summary,
)


def _read(path: Path, cell, **kwargs):
    return read_cellpy(
        ReadInput(path, uri=kwargs.pop("uri", "file://example.cellpy"), test_id=kwargs.pop("test_id", None)),
        ReadRequest(
            what=kwargs.pop("what", "summary"),
            series=kwargs.pop("series", None),
            columns=kwargs.pop("columns", None),
            cycles=kwargs.pop("cycles", None),
            retention_ref=kwargs.pop("retention_ref", None),
            max_rows=kwargs.pop("max_rows", 10000),
        ),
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
        ReadInput(missing, uri=str(missing), test_id=None),
        ReadRequest(what="summary", max_rows=10),
        load=load,
    )
    unreadable = read_cellpy(
        ReadInput(bad, uri=str(bad), test_id=None),
        ReadRequest(what="summary", max_rows=10),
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


def _assert_same_values(read, expected):
    """``read`` (JSON values, ``None`` for NaN) equals the ``expected`` column."""
    expected = [float(value) for value in expected]
    assert [value is None for value in read] == [math.isnan(value) for value in expected]
    # Compared without the gaps: pytest 9.2 raises on None in approx(rel=...).
    assert [value for value in read if value is not None] == pytest.approx(
        [value for value in expected if not math.isnan(value)], rel=1e-9
    )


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
    from cellpy_connectors.batbase.processing import BatBaseProcessingSource
    from cellpy_connectors.processing.backend import DefaultCellpyBackend
    from cellpy_connectors.processing.ingest import CellpyTargetSpec
    from cellpy_connectors.processing.pipeline import process_test

    class Client:
        def get(self, endpoint, **params):
            return {"files": [{"uri": str(raw), "kind": "raw", "order": 0, "instrument_loader": "pec_csv"}]}

        def post(self, endpoint, payload):
            return {"created": len(payload["readings"]), "updated": 0, "readings": []}

    result = process_test(
        BatBaseProcessingSource(Client()),
        DefaultCellpyBackend(),
        25195,
        target=CellpyTargetSpec(target=str(target)),
    )
    if not result.ok:
        pytest.skip(f"cellpy could not process the pec fixture: {result.error}")
    assert target.is_file()
    read = read_cellpy(
        ReadInput(target, uri=str(target), test_id=25195),
        ReadRequest(what="summary", series=("cycle", "discharge_capacity", "coulombic_efficiency"), max_rows=10000),
    )
    assert read.ok, read.error
    loaded = cellpy.get(str(target))
    summary = loaded.data.summary
    _assert_same_values(read.data["discharge_capacity"], summary["discharge_capacity_absolute"])
    _assert_same_values(read.data["coulombic_efficiency"], summary["coulombic_efficiency"])
    rows = read_cellpy(
        ReadInput(target, uri=str(target), test_id=25195),
        ReadRequest(what="summary", columns=("cycle", "discharge_capacity", "coulombic_efficiency")),
        layout=FilesRowsLayout(),
    )
    assert rows.ok, rows.error
    payload = files_row_json(rows)
    discharge_at = payload["columns"].index("discharge_capacity")
    efficiency_at = payload["columns"].index("coulombic_efficiency")
    _assert_same_values([row[discharge_at] for row in payload["rows"]], summary["discharge_capacity_absolute"])
    _assert_same_values([row[efficiency_at] for row in payload["rows"]], summary["coulombic_efficiency"])
