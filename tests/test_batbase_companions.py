"""Cell-level files: readings_tests and companion readings. No network, no cellpy."""

from __future__ import annotations

import json

import pytest

from cellpy_connectors.batbase.formats import parse_cellpy_targets
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from tests.batbase_fakes import (
    FakeClient,
    FakeReading,
    FakeStreaming,
    _file,
    _row,
    every_file_has_rows,
)


def test_parse_cellpy_targets_accepts_and_validates_readings_tests():
    parsed = parse_cellpy_targets(
        json.dumps(
            {
                "10": {
                    "target": "/data/processed/lion/SK05.cellpy",
                    "mode": "create",
                    "manifest": ["smb://raw/a.csv", "smb://raw/b.csv"],
                    "readings_tests": {
                        "10": ["smb://raw/a.csv"],
                        "11": ["smb://raw/b.csv"],
                    },
                }
            }
        ),
        [10],
    )
    assert parsed[10].readings_tests == {
        10: ("smb://raw/a.csv",),
        11: ("smb://raw/b.csv",),
    }

    with pytest.raises(ValueError, match="readings_tests must be an object"):
        parse_cellpy_targets(
            json.dumps({"10": {"target": "/x.cellpy", "readings_tests": ["a"]}}),
            [10],
        )
    with pytest.raises(ValueError, match="not an integer"):
        parse_cellpy_targets(
            json.dumps({"10": {"target": "/x.cellpy", "readings_tests": {"bad": ["a"]}}}),
            [10],
        )


def test_streamed_readings_tests_posts_owner_and_companions(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})
    seen_slices = []

    def fake_slices(path, readings_tests, path_map):
        seen_slices.append((path.name, readings_tests))
        return {10: "slice-10", 11: "slice-11"}

    def fake_extract(cell):
        if cell == "slice-10":
            return [FakeReading("capacity", 42.0, "Ah", 1, "owner")]
        if cell == "slice-11":
            return [FakeReading("capacity", 38.5, "Ah", 10, "companion")]
        raise AssertionError(f"unexpected slice {cell!r}")

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=fake_slices,
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=fake_extract,
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert result.cellpy.written is True
    assert result.readings == [
        {
            "experiment": 10,
            "name": "capacity",
            "value": 42.0,
            "unit": "Ah",
            "text": "cycle 1: owner",
        }
    ]
    assert len(result.companion_results) == 1
    comp = result.companion_results[0]
    assert comp.ok
    assert comp.test_id == 11
    assert comp.files == ["smb://raw/Test2.csv"]
    assert comp.readings == [
        {
            "experiment": 11,
            "name": "capacity",
            "value": 38.5,
            "unit": "Ah",
            "text": "cycle 10: companion",
        }
    ]
    assert len(client.posted) == 2
    assert client.posted[0][1]["readings"][0]["experiment"] == 10
    assert client.posted[1][1]["readings"][0]["experiment"] == 11
    assert seen_slices[0][1] == {
        10: ("smb://raw/Test1.csv",),
        11: ("smb://raw/Test2.csv",),
    }


def test_owner_post_failure_still_posts_companion_readings(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()

    class OwnerFailsPostClient(FakeClient):
        def post(self, endpoint, payload):
            if payload["readings"][0]["experiment"] == 10:
                raise RuntimeError("owner post rejected")
            return super().post(endpoint, payload)

    client = OwnerFailsPostClient({10: _row(_file("smb://raw/Test1.csv"))})
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: "s11"},
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert not result.ok
    assert "owner post rejected" in result.error
    assert result.cellpy.written is True
    assert len(result.companion_results) == 1
    assert result.companion_results[0].ok
    assert result.companion_results[0].answer is not None
    assert [p[1]["readings"][0]["experiment"] for p in client.posted] == [11]


def test_companion_extract_failure_does_not_fail_owner_or_other_companions(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_c = tmp_path / "Test3.csv"
    for p in (raw_a, raw_b, raw_c):
        p.write_text("x")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})

    def flaky_extract(cell):
        if cell == "s11":
            raise ValueError("corrupt step table")
        return [FakeReading("capacity", 40.0, "Ah", 1, cell)]

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: "s11", 12: "s12"},
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv", "smb://raw/Test3.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
                12: ("smb://raw/Test3.csv",),
            },
        ),
        extract=flaky_extract,
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert result.cellpy.written is True
    assert target.is_file()
    by_id = {c.test_id: c for c in result.companion_results}
    assert not by_id[11].ok and "corrupt step table" in by_id[11].error
    assert by_id[12].ok and by_id[12].answer is not None
    assert [p[1]["readings"][0]["experiment"] for p in client.posted] == [10, 12]


def test_unmatched_readings_tests_report_errors(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})

    # Companion unmatched: owner + file still succeed, companion reports error.
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: None},
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert target.is_file()
    assert not result.companion_results[0].ok
    assert "none of its raw files matched" in result.companion_results[0].error

    # Owner unmatched: fails before overwriting target, emits no bogus ok companions.
    target2 = tmp_path / "cell2.cellpy"
    target2.write_bytes(b"old")
    result2 = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: None, 11: "s11"},
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target2),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert not result2.ok
    assert "none of its raw files matched" in result2.error
    assert result2.companion_results == []
    assert target2.read_bytes() == b"old"
