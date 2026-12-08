"""``processing/read.py`` paths no other test reaches (#97). No cellpy data files.

Written before #97 split the column layout out of ``read.py``, on the code as it was.
"""

from __future__ import annotations

import math
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cellpy_connectors.processing import read as read_module
from cellpy_connectors.processing.read import (
    ReadInput,
    ReadRequest,
    aligned,
    raw_values,
    read_cellpy,
    retention_reference,
    series_unit,
    vocabulary_values,
)
from tests.read_fakes import Cell, Frame, _summary


def _file(tmp_path: Path) -> Path:
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"x")
    return path


def _read(tmp_path: Path, cell: object, **request: Any) -> Any:
    item = ReadInput(_file(tmp_path), "file://cell.cellpy", request.pop("test_id", None), request.pop("raw_uris", ()))
    return read_cellpy(item, ReadRequest(what=request.pop("what", "summary"), **request), load=lambda path: cell)


# -- loading -------------------------------------------------------------------------------


def test_default_load_opens_v9_without_raw_and_other_files_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cellpy = pytest.importorskip("cellpy")
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cellpy, "get", lambda path, **kwargs: calls.append((path, kwargs)) or "cell")
    v9 = tmp_path / "v9.cellpy"
    with zipfile.ZipFile(v9, "w") as archive:
        archive.writestr("meta.json", "{}")
    h5 = tmp_path / "old.h5"
    h5.write_bytes(b"\x89HDF")
    assert read_module.default_load_cellpy(v9) == "cell"
    assert read_module.default_load_cellpy(h5) == "cell"
    assert calls == [(str(v9), {"load_raw": False}), (str(h5), {})]


@pytest.mark.parametrize(
    ("cell", "what", "message"),
    [
        (SimpleNamespace(), "summary", "ProcessingError: loaded cell has no summary table"),
        (SimpleNamespace(data=SimpleNamespace(steps=None)), "steps", "ProcessingError: loaded cell has no steps table"),
    ],
)
def test_a_cell_without_the_table_is_its_error(tmp_path: Path, cell: object, what: str, message: str) -> None:
    result = _read(tmp_path, cell, what=what)
    assert (result.ok, result.error) == (False, message)


def test_raw_uris_need_a_test_id(tmp_path: Path) -> None:
    result = _read(tmp_path, Cell(_summary()), raw_uris=("smb://raw/Test1.csv",))
    assert result.error == "ProcessingError: raw_uris requires a test_id"


# -- rows --------------------------------------------------------------------------------


def test_a_cycle_filter_skips_missing_and_non_numeric_cycles(tmp_path: Path) -> None:
    frame = Frame({"cycle_index": [1, None, "x", 2], "discharge_capacity_absolute": [1.0, 2.0, 3.0, 4.0]})
    result = _read(tmp_path, Cell(frame), cycles=lambda cycle: True)
    assert result.data["cycle"] == [1, 2]
    assert result.data["discharge_capacity"] == [1.0, 4.0]


# -- retention ---------------------------------------------------------------------------


def test_retention_reference_skips_values_that_are_not_numbers() -> None:
    # "bad" is no number, 0 is not positive, cycle "x" is no number: the reference is cycle 4.
    assert retention_reference([1, 2, "x", 4], ["bad", 0, 7.0, 8.0], None) == (4, 8.0, None)
    assert retention_reference([1, None], [None, 5.0], None) == (
        None, None, "retention reference cycle is missing or has no discharge capacity"
    )


def test_retention_reference_with_a_reference_cycle_skips_bad_values() -> None:
    cycles = [1, "x", 3, None]
    capacities = [10.0, 9.0, "bad", 8.0]
    assert retention_reference(cycles, capacities, 1) == (1, 10.0, None)
    assert retention_reference(cycles, capacities, 3) == (
        3, None, "retention reference cycle 3 is missing or has no discharge capacity"
    )


# -- helpers -------------------------------------------------------------------------------


def test_series_unit_of_an_unknown_name_is_none() -> None:
    assert series_unit(Cell(), "not_a_series") is None
    assert series_unit(Cell(), "discharge_capacity") == "mAh"


def test_aligned_pads_and_cuts() -> None:
    assert aligned([1, 2], 4) == [1, 2, None, None]
    assert aligned([1, 2, 3], 2) == [1, 2]
    values = [1]
    assert aligned(values, 1) is values


def test_areal_without_an_area_and_a_missing_column(tmp_path: Path) -> None:
    cell = Cell(_summary(), area=0)
    assert vocabulary_values(cell, _summary(), "discharge_capacity_areal", [1, 2, 3, 5], 4) == (
        "mAh/cm**2", [None] * 4, ["no electrode area: *_areal is null"]
    )
    assert vocabulary_values(Cell(), Frame({"cycle_index": [1]}), "charge_capacity", [1], 1) == (
        "mAh", [None], ["column charge_capacity is missing in this file"]
    )
    assert raw_values(Frame({"a": [1]}), "b", 1) == (None, [None], ["column b is missing in this file"])
    assert math.isclose(vocabulary_values(Cell(), _summary(), "coulombic_efficiency", [1, 2, 3, 5], 4)[1][0], 90.0)


def test_layout_names_are_still_exported_by_read() -> None:
    from cellpy_connectors.processing import read_layout

    for name in ("ColumnsLayout", "Table", "TableLayout", "aligned", "cycle_first", "raw_values", "retention_reference",
                 "retention_values", "series_unit", "step_columns", "vocabulary_values"):
        assert getattr(read_module, name) is getattr(read_layout, name)
