"""What ``process_test`` finds out about a test before loading it, and how it fails (#96).

A fake source and backend; no network, no cellpy. Written before #96's refactor
of ``_describe``, on the code as it was: the error texts are pinned word for word.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.memory import MemoryPolicy
from cellpy_connectors.processing.pipeline import ProcessResult, ProcessSettings, TestJob, process_test

NO_STREAMING = MemoryPolicy(stream_min_mib=None, chunk_rows=None, chunk_min_mib=None)


class Source:
    def __init__(self, uris: list[str], loader: str | None = "pec_csv", **job: Any) -> None:
        self.job = dict(uris=tuple(uris), loader=loader, **job)
        self.posted: list[Any] = []

    def describe_test(self, test_id: int) -> TestJob:
        return TestJob(test_id=test_id, **self.job)

    def readings_payload(self, test_id: int, readings: Any) -> list[dict[str, Any]]:
        return [{"name": r} for r in readings]

    def post_readings(self, test_id: int, payload: Any) -> Any:
        self.posted.append(payload)
        return {}


def _backend(built: list[Any]) -> DefaultCellpyBackend:
    def build(paths: Any, loader: str, out: Path, mode: str, **kwargs: Any) -> None:
        built.append((list(paths), loader, mode))
        out.write_bytes(b"built")

    return DefaultCellpyBackend(
        load=lambda paths, loader, **kwargs: "cell",
        build=build,
        open_built=lambda path: "cell",
        stamp=lambda path, meta, **kwargs: None,
        has_rows=lambda path, loader: True,
    )


def _run(source: Source, tmp_path: Path, spec: CellpyTargetSpec | None = None, built: list[Any] | None = None) -> ProcessResult:
    settings = replace(ProcessSettings.from_env(dry_run=True), memory=NO_STREAMING)
    return process_test(source, _backend(built if built is not None else []), 7, target=spec, extract=lambda cell: [],
                        settings=settings)


def _raw(tmp_path: Path, name: str, size: int = 3) -> str:
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return str(path)


def test_no_raw_files_names_the_test_and_the_hint(tmp_path: Path) -> None:
    result = _run(Source([], raw_files_hint=" in the LIMS (add them under Data)"), tmp_path)
    assert result.ok is False
    assert result.error == "ProcessingError: Test 7 has no raw files in the LIMS (add them under Data)."
    assert (result.files, result.loader) == ([], "pec_csv")


@pytest.mark.parametrize("loader", [None, ""])
def test_no_loader_names_the_connectors_field(tmp_path: Path, loader: str | None) -> None:
    result = _run(Source([_raw(tmp_path, "a.csv")], loader=loader, loader_field="instrument_loader"), tmp_path)
    assert result.error == (
        "ProcessingError: Test 7: its raw files have no instrument_loader (e.g. pec_csv, arbin_res, neware_nda)."
    )


def test_missing_files_are_listed_in_order(tmp_path: Path) -> None:
    here = _raw(tmp_path, "a.csv")
    gone = [str(tmp_path / "b.csv"), str(tmp_path / "c.csv")]
    result = _run(Source([gone[0], here, gone[1]]), tmp_path)
    assert result.error == f"ProcessingError: Test 7: file(s) not found here: {gone[0]}, {gone[1]}"
    assert result.files == [gone[0], here, gone[1]]


def test_raw_inputs_and_sizes_are_recorded(tmp_path: Path) -> None:
    a, b = _raw(tmp_path, "a.csv", 3), _raw(tmp_path, "b.csv", 2 * 2**20)
    result = _run(Source([a, b]), tmp_path)
    assert result.ok, result.error
    assert [(item["uri"], item["size"]) for item in result.raw_inputs] == [(a, 3), (b, 2 * 2**20)]
    assert all(item["mtime"].endswith("Z") for item in result.raw_inputs)
    assert result.largest_raw_mib == 2.0


@pytest.mark.parametrize(
    ("spec_kwargs", "uris_field"),
    [({"mode": "create"}, "manifest_uris"), ({"mode": "rebuild"}, "manifest_uris"), ({"mode": "append"}, "delta_uris")],
)
def test_external_raws_need_no_owner_files(tmp_path: Path, spec_kwargs: dict[str, Any], uris_field: str) -> None:
    sibling = _raw(tmp_path, "sibling.csv")
    existing = tmp_path / "old.cellpy"
    existing.write_bytes(b"old")
    extra = {"existing": str(existing)} if spec_kwargs["mode"] == "append" else {}
    spec = CellpyTargetSpec(target=str(tmp_path / "cell.cellpy"), **spec_kwargs, **extra, **{uris_field: (sibling,)})
    # The owner test lists a file that is not here, and none at all: neither is checked when raws come from the spec.
    for owner in ([str(tmp_path / "owner-missing.csv")], []):
        result = _run(Source(owner), tmp_path, spec)
        assert "no raw files" not in (result.error or "") and "not found here" not in (result.error or "")
        assert [item["uri"] for item in result.raw_inputs] == [sibling]


def test_a_manifest_without_uris_still_needs_owner_files(tmp_path: Path) -> None:
    spec = CellpyTargetSpec(target=str(tmp_path / "cell.cellpy"), mode="create")
    assert _run(Source([]), tmp_path, spec).error == "ProcessingError: Test 7 has no raw files."


def test_skip_mode_has_nothing_to_write(tmp_path: Path) -> None:
    spec = CellpyTargetSpec(target=str(tmp_path / "cell.cellpy"), mode="skip")
    result = _run(Source([_raw(tmp_path, "a.csv")]), tmp_path, spec)
    assert result.error == "ProcessingError: Test 7: ingest mode skip with nothing to write."


def test_process_result_is_still_exported_by_the_pipeline() -> None:
    from cellpy_connectors.processing import pipeline, results

    assert pipeline.ProcessResult is results.ProcessResult
