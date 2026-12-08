"""`processing/slices.py`: per-test slices of a cell-level ``.cellpy`` file (#87).

The raw rows are read from small v9-shaped zips built here with pyarrow, with
chosen row groups; ``cellpy.get`` is replaced by a fake cell for the steps,
summary and raw-file list. Written before #87's refactor, on the code as it was.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")
cellpy = pytest.importorskip("cellpy")

from cellpy_connectors.processing import slices  # noqa: E402
from cellpy_connectors.processing.slices import (  # noqa: E402
    compact_ids_for_uris,
    default_open_built_slices,
    match_compact_test_ids,
)

COLUMNS = ["test_id", "cycle_num", "potential", "current"]


def _cellpy_zip(path: Path, groups: list[dict[str, list[Any]]]) -> Path:
    """A zip with ``raw.parquet`` written one row group per entry of ``groups``."""
    parquet = path.with_suffix(".parquet")
    schema = pa.table(groups[0]).schema
    with pq.ParquetWriter(parquet, schema) as writer:
        for group in groups:
            writer.write_table(pa.table(group, schema=schema))
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(parquet, "raw.parquet")
    return path


def _group(tids: list[int], cycles: list[int], potentials: list[float]) -> dict[str, list[Any]]:
    return {"test_id": tids, "cycle_num": cycles, "potential": potentials, "current": [0.0] * len(tids)}


def _last(frame: Any) -> dict[str, Any]:
    assert len(frame) == 1
    return {key: value for key, value in frame.iloc[0].items() if not pd.isna(value)}


# -- the last raw row per test ----------------------------------------------------


def test_last_raw_row_per_wanted_test_across_row_groups(tmp_path: Path) -> None:
    path = _cellpy_zip(
        tmp_path / "cell.cellpy",
        [_group([0, 0], [1, 2], [3.0, 3.1]), _group([1, 1], [1, 2], [3.5, 3.6]), _group([2], [1], [3.9])],
    )
    out = slices._read_last_raw_by_test_id(path, {0, 2}, [*COLUMNS, "extra"])
    assert sorted(out) == [0, 2]
    assert _last(out[0]) == {"test_id": 0, "cycle_num": 2, "potential": 3.1, "current": 0.0}
    assert _last(out[2])["potential"] == 3.9
    assert list(out[0].columns) == [*COLUMNS, "extra"], "reindexed to the cell's raw columns"


def test_row_groups_outside_the_wanted_ids_are_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _cellpy_zip(tmp_path / "cell.cellpy", [_group([0], [1], [3.0]), _group([1], [1], [3.5]), _group([2], [1], [3.9])])
    read: list[int] = []
    original = pq.ParquetFile.read_row_group

    def spy(self: Any, i: int, *args: Any, **kwargs: Any) -> Any:
        read.append(i)
        return original(self, i, *args, **kwargs)

    monkeypatch.setattr(pq.ParquetFile, "read_row_group", spy)
    out = slices._read_last_raw_by_test_id(path, {2}, COLUMNS)
    assert read == [2], "groups 0 and 1 are skipped by their test_id statistics"
    assert sorted(out) == [2]


def test_a_row_group_spanning_a_wanted_id_without_rows_for_it(tmp_path: Path) -> None:
    path = _cellpy_zip(tmp_path / "cell.cellpy", [_group([0, 2], [1, 1], [3.0, 3.2])])
    assert slices._read_last_raw_by_test_id(path, {1}, COLUMNS) == {}


def test_empty_row_groups_are_skipped(tmp_path: Path) -> None:
    path = _cellpy_zip(tmp_path / "cell.cellpy", [_group([0], [1], [3.0]), _group([], [], [])])
    out = slices._read_last_raw_by_test_id(path, {0}, COLUMNS)
    assert _last(out[0])["potential"] == 3.0


def test_without_a_test_id_column_only_test_0_gets_the_last_row(tmp_path: Path) -> None:
    groups = [
        {"cycle_num": [1, 2], "potential": [3.0, 3.1]},
        {"cycle_num": [3], "potential": [3.3]},
        {"cycle_num": [], "potential": []},
    ]
    path = _cellpy_zip(tmp_path / "cell.cellpy", groups)
    out = slices._read_last_raw_by_test_id(path, {0}, COLUMNS)
    assert _last(out[0]) == {"cycle_num": 3, "potential": 3.3}, "last row of the last non-empty group"
    assert slices._read_last_raw_by_test_id(path, {1}, COLUMNS) == {}


def test_no_wanted_tests_reads_nothing(tmp_path: Path) -> None:
    assert slices._read_last_raw_by_test_id(tmp_path / "not-even-there.cellpy", set(), COLUMNS) == {}


# -- matching raw-file URIs to compact test ids --------------------------------------


def _file_id(full_name: str, name: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(full_name=full_name, name=name or Path(full_name.replace("\\", "/")).name)


def test_the_path_map_match_wins_over_the_basename(tmp_path: Path) -> None:
    files = [_file_id(str(tmp_path / "a" / "TestA.csv")), _file_id(str(tmp_path / "b" / "TestA.csv"))]
    matched = match_compact_test_ids(files, {7: ("smb://raw/b/TestA.csv",)}, [("smb://raw", str(tmp_path))])
    assert matched == {7: [1]}


def test_an_unmappable_uri_falls_back_to_every_file_with_its_name() -> None:
    files = [_file_id("/x/TestB.csv"), _file_id("/y/TestC.csv"), _file_id("/z/TestB.csv")]
    matched = match_compact_test_ids(files, {7: ("smb://nowhere/TestB.csv",), 8: ("smb://nowhere/Gone.csv",)}, [])
    assert matched == {7: [0, 2], 8: []}


def test_windows_names_and_file_uris_match_by_basename() -> None:
    files = [_file_id("C:\\data\\TestC.csv", name="C:\\data\\TestC.csv")]
    assert match_compact_test_ids(files, {1: ("file:///elsewhere/TestC.csv",)}, []) == {1: [0]}


def test_raw_files_without_names_are_ignored() -> None:
    assert match_compact_test_ids([SimpleNamespace(full_name=None, name=None)], {1: ("TestD.csv",)}, []) == {1: []}


# -- opening the slices ---------------------------------------------------------------


def _fake_cell(steps: Any, summary: Any) -> SimpleNamespace:
    return SimpleNamespace(
        data=SimpleNamespace(
            raw_data_files=[_file_id("/raw/TestA.csv"), _file_id("/raw/TestB.csv")],
            raw=pd.DataFrame(columns=COLUMNS),
            steps=steps,
            summary=summary,
            raw_units={"potential": "V"},
        ),
        unit_scaler_from_raw=lambda *args, **kwargs: ("scaled", args, kwargs),
    )


@pytest.fixture
def two_tests(tmp_path: Path) -> Path:
    return _cellpy_zip(tmp_path / "cell.cellpy", [_group([0, 0, 1, 1], [1, 2, 3, 4], [3.0, 3.1, 3.5, 3.6])])


def _open(monkeypatch: pytest.MonkeyPatch, path: Path, cell: SimpleNamespace, tests: dict[int, tuple[str, ...]]) -> dict[int, Any]:
    monkeypatch.setattr(cellpy, "get", lambda *args, **kwargs: cell)
    return default_open_built_slices(path, tests, [])


TESTS = {10: ("smb://raw/TestA.csv",), 11: ("smb://raw/TestB.csv",), 12: ("smb://raw/Gone.csv",)}


def test_slices_by_test_id(monkeypatch: pytest.MonkeyPatch, two_tests: Path) -> None:
    steps = pd.DataFrame({"test_id": [0, 0, 1], "cycle_num": [1, 2, 3]})
    summary = pd.DataFrame({"test_id": [0, 0, 1, 1], "cycle_num": [1, 2, 3, 4]})
    out = _open(monkeypatch, two_tests, _fake_cell(steps, summary), TESTS)

    assert out[12] is None, "no raw file matched"
    assert list(out[10].data.steps["cycle_num"]) == [1, 2]
    assert list(out[11].data.summary["cycle_num"]) == [3, 4]
    assert _last(out[11].data.raw)["potential"] == 3.6
    assert out[10].data.raw_units == {"potential": "V"}
    assert out[10].unit_scaler_from_raw("x")[0] == "scaled"


def test_a_summary_without_test_id_is_cut_by_the_steps_cycles(monkeypatch: pytest.MonkeyPatch, two_tests: Path) -> None:
    steps = pd.DataFrame({"test_id": [0, 0, 1], "cycle_num": [1, 2, 3]})
    summary = pd.DataFrame({"cycle_num": [1, 2, 3, 4]})
    out = _open(monkeypatch, two_tests, _fake_cell(steps, summary), TESTS)
    assert list(out[10].data.summary["cycle_num"]) == [1, 2]
    assert list(out[11].data.summary["cycle_num"]) == [3]


def test_without_ids_or_cycles_each_test_gets_the_whole_frames(monkeypatch: pytest.MonkeyPatch, two_tests: Path) -> None:
    steps = pd.DataFrame({"step": [1, 2]})
    summary = pd.DataFrame({"discharge_capacity": [1.0, 2.0]})
    out = _open(monkeypatch, two_tests, _fake_cell(steps, summary), TESTS)
    assert out[10].data.steps is steps and out[10].data.summary is summary
    assert out[11].data.summary is summary


def test_a_test_without_a_raw_row_gets_an_empty_raw_frame(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = _cellpy_zip(tmp_path / "cell.cellpy", [_group([0], [1], [3.0])])
    steps = pd.DataFrame({"test_id": [0, 1], "cycle_num": [1, 2]})
    out = _open(monkeypatch, path, _fake_cell(steps, steps), {11: ("smb://raw/TestB.csv",)})
    assert len(out[11].data.raw) == 0 and list(out[11].data.raw.columns) == COLUMNS


def test_compact_ids_for_uris(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert compact_ids_for_uris(tmp_path / "cell.cellpy", (), []) == set()
    monkeypatch.setattr(cellpy, "get", lambda *args, **kwargs: _fake_cell(None, None))
    assert compact_ids_for_uris(tmp_path / "cell.cellpy", ("smb://raw/TestB.csv",), []) == {1}
