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

    return DefaultCellpyBackend(build=build, add_soc_file=lambda path, kwargs: None, **parts)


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
