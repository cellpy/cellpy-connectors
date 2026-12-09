"""The connector-neutral pipeline with a non-BatBase source (#44). No network, no cellpy."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from cellpy_connectors.errors import ConnectorAuthError
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.cellmeta import CellMetadata
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.memory import MemoryPolicy
from cellpy_connectors.processing.pipeline import ProcessSettings, TestJob, process_test

#: Keep every file in memory, whatever its size: the tests pick the path.
NO_STREAMING = MemoryPolicy(stream_min_mib=None, chunk_rows=None, chunk_min_mib=None)


@dataclass(frozen=True)
class Reading:
    name: str
    value: float
    unit: str
    cycle: int | None = None
    note: str = ""


class FakeLims:
    """A made-up LIMS: its own ids, its own payload, a list as its store."""

    def __init__(
        self,
        files: dict[int, list[str]],
        *,
        loader: str = "pec_csv",
        fail_post: Exception | None = None,
        metadata: bool = True,
    ):
        self.files = files
        self.loader = loader
        self.fail_post = fail_post
        self.metadata = metadata
        self.stored: list[tuple[int, list[dict[str, Any]]]] = []

    def describe_test(self, test_id: int) -> TestJob:
        return TestJob(
            test_id=test_id,
            uris=tuple(self.files.get(test_id, [])),
            loader=self.loader,
            metadata=(
                CellMetadata(meta={"cell_name": f"lims-{test_id}"}, external_id=f"L{test_id}", external_source="lims")
                if self.metadata
                else CellMetadata()
            ),
        )

    def readings_payload(self, test_id: int, readings) -> list[dict[str, Any]]:
        return [{"sample": f"L{test_id}", "quantity": r.name, "amount": r.value} for r in readings]

    def post_readings(self, test_id: int, payload: list[dict[str, Any]]) -> Any:
        if self.fail_post:
            raise self.fail_post
        self.stored.append((test_id, payload))
        return {"stored": len(payload)}


def _raw(tmp_path: Path, name: str = "a.csv") -> str:
    path = tmp_path / name
    path.write_text("raw")
    return str(path)


def _extract(cell) -> list[Reading]:
    return [Reading("ocv", 3.6, "V")]


def test_dry_run_end_to_end_with_another_connector(tmp_path):
    lims = FakeLims({5: [_raw(tmp_path)]})
    loaded = []

    def load(paths, loader, **kwargs):
        loaded.append((paths, loader))
        return "cell"

    result = process_test(
        lims,
        DefaultCellpyBackend(load=load, add_soc_cell=lambda cell, kwargs: None),
        5,
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )

    assert result.ok, result.error
    assert loaded == [([tmp_path / "a.csv"], "pec_csv")]
    assert result.readings == [{"sample": "L5", "quantity": "ocv", "amount": 3.6}]
    assert result.ingest is not None and result.ingest.path == "get"
    assert result.answer is None and lims.stored == []


def test_readings_go_to_the_source(tmp_path):
    lims = FakeLims({5: [_raw(tmp_path)]})
    result = process_test(
        lims,
        DefaultCellpyBackend(load=lambda paths, loader, **kw: "cell"),
        5,
        extract=_extract,
        settings=ProcessSettings(memory=NO_STREAMING),
    )
    assert result.ok, result.error
    assert lims.stored == [(5, [{"sample": "L5", "quantity": "ocv", "amount": 3.6}])]
    assert result.answer == {"stored": 1}


def test_messages_use_the_connector_wording(tmp_path):
    no_files = process_test(FakeLims({}), DefaultCellpyBackend(), 5, settings=ProcessSettings())
    assert no_files.error == "ProcessingError: Test 5 has no raw files."
    no_loader = process_test(FakeLims({5: [_raw(tmp_path)]}, loader=""), DefaultCellpyBackend(), 5, settings=ProcessSettings())
    assert no_loader.error == (
        "ProcessingError: Test 5: its raw files have no loader (e.g. pec_csv, arbin_res, neware_nda)."
    )


@pytest.mark.parametrize("where", ["describe", "post"])
def test_auth_errors_are_raised(tmp_path, where):
    lims = FakeLims({5: [_raw(tmp_path)]}, fail_post=ConnectorAuthError("token expired"))
    if where == "describe":
        lims.describe_test = lambda test_id: (_ for _ in ()).throw(ConnectorAuthError("token expired"))  # type: ignore[method-assign]
    with pytest.raises(ConnectorAuthError):
        process_test(
            lims,
            DefaultCellpyBackend(load=lambda paths, loader, **kw: "cell"),
            5,
            extract=_extract,
            settings=ProcessSettings(memory=NO_STREAMING),
        )


def test_a_failed_post_is_the_result_error(tmp_path):
    lims = FakeLims({5: [_raw(tmp_path)]}, fail_post=OSError("store offline"))
    result = process_test(
        lims,
        DefaultCellpyBackend(load=lambda paths, loader, **kw: "cell"),
        5,
        extract=_extract,
        settings=ProcessSettings(memory=NO_STREAMING),
    )
    assert result.error == "OSError: store offline"
    assert result.answer is None
    assert result.readings  # extracted before the post failed


def test_a_failed_write_posts_nothing(tmp_path):
    lims = FakeLims({5: [_raw(tmp_path)]})

    def save(cell, path):
        raise OSError("disk full")

    result = process_test(
        lims,
        DefaultCellpyBackend(load=lambda paths, loader, **kw: "cell", save=save),
        5,
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy")),
        extract=_extract,
        settings=ProcessSettings(memory=NO_STREAMING),
    )
    assert result.error == "OSError: disk full"
    assert result.cellpy is not None and result.cellpy.written is False
    assert lims.stored == []


def _streaming_backend(**parts):
    def build(paths, loader, out, mode, **kwargs):
        out.write_bytes(b"built")

    defaults = {"build": build, "add_soc_file": lambda path, kwargs: None, "has_rows": lambda path, loader: True}
    return DefaultCellpyBackend(**(defaults | parts))


def test_a_failed_move_onto_the_target_drops_the_companions(tmp_path):
    first, second = _raw(tmp_path, "t1.csv"), _raw(tmp_path, "t2.csv")
    target = tmp_path / "taken"
    target.mkdir()  # os.replace of a file onto a directory fails
    lims = FakeLims({5: [first]}, metadata=False)  # nothing to stamp
    result = process_test(
        lims,
        _streaming_backend(
            open_built_slices=lambda path, readings_tests, path_map: {5: "s5", 6: "s6"},
        ),
        5,
        target=CellpyTargetSpec(
            target=str(target), mode="create", manifest_uris=(first, second), readings_tests={5: (first,), 6: (second,)}
        ),
        extract=_extract,
        settings=ProcessSettings(memory=NO_STREAMING),
    )
    assert result.error is not None and result.error.startswith("IsADirectoryError")
    assert result.companion_results == []
    assert lims.stored == []


def test_stamp_gets_its_keywords_and_its_own_type_error_is_reported(tmp_path):
    calls = []

    def stamp(path, meta, *, compact_test_ids, external_id, external_source):
        calls.append((meta, compact_test_ids, external_id, external_source))
        raise TypeError("bug inside stamp")

    first, second = _raw(tmp_path, "t1.csv"), _raw(tmp_path, "t2.csv")
    result = process_test(
        FakeLims({5: [first, second]}),
        _streaming_backend(stamp=stamp, open_built=lambda path: "built-cell"),
        5,
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )
    assert calls == [({"cell_name": "lims-5"}, None, "L5", "lims")]  # called once, not retried
    assert result.error == "TypeError: bug inside stamp"


# --- #108: raw files with no data rows -------------------------------------------------


def _recording_build(built: list[list[Path]]):
    def build(paths, loader, out, mode, **kwargs):
        built.append(list(paths))
        out.write_bytes(b"built")

    return build


def _probe(empty: set[str], probed: list[str]):
    def has_rows(path, loader):
        probed.append(path.name)
        return path.name not in empty

    return has_rows


def _three_raws(tmp_path: Path) -> list[str]:
    return [_raw(tmp_path, name) for name in ("t1.csv", "t2.csv", "t3.csv")]


def test_a_multi_file_build_skips_a_raw_file_with_no_data_rows(tmp_path, caplog):
    raws = _three_raws(tmp_path)
    built: list[list[Path]] = []
    with caplog.at_level("WARNING", logger="cellpy_connectors.processing.pipeline"):
        result = process_test(
            FakeLims({5: raws}, metadata=False),
            _streaming_backend(build=_recording_build(built), open_built=lambda path: "cell",
                               has_rows=_probe({"t2.csv"}, [])),
            5,
            extract=_extract,
            settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
        )
    assert result.ok, result.error
    assert [[path.name for path in paths] for paths in built] == [["t1.csv", "t3.csv"]]
    assert result.skipped_raw == [{"uri": raws[1], "reason": "no data rows"}]
    assert [item["uri"] for item in result.raw_inputs] == raws  # still listed as an input
    assert result.as_dict()["skipped_raw"] == result.skipped_raw
    assert [record.getMessage() for record in caplog.records] == [f"Test 5: skipping {raws[1]} (no data rows)"]


def test_a_build_where_no_raw_file_has_data_rows_fails(tmp_path):
    raws = _three_raws(tmp_path)
    built: list[list[Path]] = []
    result = process_test(
        FakeLims({5: raws}, metadata=False),
        _streaming_backend(build=_recording_build(built), has_rows=_probe({"t1.csv", "t2.csv", "t3.csv"}, [])),
        5,
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )
    assert result.error == "ProcessingError: Test 5: no raw file has data rows: t1.csv, t2.csv, t3.csv"
    assert built == []


def test_a_single_raw_file_is_not_probed(tmp_path):
    probed: list[str] = []
    built: list[list[Path]] = []
    result = process_test(
        FakeLims({5: [_raw(tmp_path)]}, metadata=False),
        _streaming_backend(build=_recording_build(built), open_built=lambda path: "cell",
                           has_rows=_probe({"a.csv"}, probed)),
        5,
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy"), mode="create"),
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )
    assert result.ok, result.error
    assert probed == []
    assert [[path.name for path in paths] for paths in built] == [["a.csv"]]
    assert result.skipped_raw == []


def test_raw_files_above_the_probe_size_are_not_probed(tmp_path, monkeypatch):
    from cellpy_connectors.processing import pipeline

    raws = _three_raws(tmp_path)
    Path(raws[2]).write_text("bigger")  # 6 bytes, over a 3-byte limit
    monkeypatch.setattr(pipeline, "EMPTY_PROBE_MAX_BYTES", 3)
    probed: list[str] = []
    built: list[list[Path]] = []
    result = process_test(
        FakeLims({5: raws}, metadata=False),
        _streaming_backend(build=_recording_build(built), open_built=lambda path: "cell",
                           has_rows=_probe({"t3.csv"}, probed)),
        5,
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )
    assert result.ok, result.error
    assert probed == ["t1.csv", "t2.csv"]
    assert [[path.name for path in paths] for paths in built] == [["t1.csv", "t2.csv", "t3.csv"]]
    assert result.skipped_raw == []


def test_other_build_errors_are_not_swallowed(tmp_path):
    def build(paths, loader, out, mode, **kwargs):
        raise OSError("Could not detect PEC header row in t2.csv")

    result = process_test(
        FakeLims({5: _three_raws(tmp_path)}, metadata=False),
        _streaming_backend(build=build, has_rows=_probe(set(), [])),
        5,
        extract=_extract,
        settings=ProcessSettings(dry_run=True, memory=NO_STREAMING),
    )
    assert result.error == "OSError: Could not detect PEC header row in t2.csv"
    assert result.skipped_raw == []
