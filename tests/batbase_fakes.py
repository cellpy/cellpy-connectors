"""Fakes shared by the BatBase processing tests (moved from test_batbase_results.py, #87)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.pipeline import process_test


@dataclass(frozen=True)
class FakeReading:
    name: str
    value: float
    unit: str
    cycle: int | None = None
    note: str = ""


class FakeClient:
    def __init__(self, rows, fail_post=None):
        self.rows = rows
        self.posted = []
        self.fail_post = fail_post

    def get(self, endpoint, **params):
        test_id = int(endpoint.rstrip("/").rsplit("/", 1)[-1])
        return self.rows[test_id]

    def post(self, endpoint, payload):
        if self.fail_post:
            raise self.fail_post
        self.posted.append((endpoint, payload))
        return {"created": len(payload["readings"]), "updated": 0, "readings": []}


def _row(*files):
    return {"id": 7, "files": list(files)}


def _file(uri, kind="raw", order=0, loader="pec_csv"):
    return {"uri": uri, "kind": kind, "order": order, "instrument_loader": loader}


def _save_bytes(payload: bytes):
    def save(cell, path: Path) -> None:
        path.write_bytes(payload)

    return save


def _process(tmp_path, client, test_id=7, *, target=None, extract=None, settings=None, **backend_parts):
    """One test through the pipeline with a fake cell and one reading; ``backend_parts`` override the backend."""
    return process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(**({"load": lambda paths, loader: "cell"} | backend_parts)),
        test_id,
        target=target,
        extract=extract or (lambda cell: [FakeReading("ocv", 1.0, "V")]),
        settings=settings,
    )


class FakeStreaming:
    """Stands in for ``build_cellpy_file`` / ``append_to_cellpy_file`` and the reopen."""

    def __init__(self, appended=("new",), fail_build=None):
        self.builds: list[tuple[list[Path], str, Path, str]] = []
        self.appends: list[tuple[Path, list[Path], str, Path]] = []
        self.opened: list[bytes] = []
        self.appended = list(appended)
        self.fail_build = fail_build

    def build(self, paths, loader, out, mode):
        self.builds.append((list(paths), loader, out, mode))
        if self.fail_build:
            out.write_bytes(b"half")
            raise self.fail_build
        out.write_bytes(f"{mode}:".encode() + b"+".join(p.name.encode() for p in paths))

    def append(self, existing, paths, loader, out):
        self.appends.append((existing, list(paths), loader, out))
        if self.appended:
            out.write_bytes(existing.read_bytes() + b"+" + b"+".join(p.name.encode() for p in paths))
        return self.appended

    def open_built(self, path):
        self.opened.append(path.read_bytes())
        return "built-cell"

    def kwargs(self):
        # Every fake raw file has data rows: no cellpy probe (#108).
        return {"build": self.build, "append": self.append, "open_built": self.open_built, "has_rows": every_file_has_rows}


def every_file_has_rows(path, loader):
    """No raw file is empty: skip the cellpy probe (#108)."""
    return True


def _no_in_memory_load(paths, loader):
    raise AssertionError(f"in-memory load of {paths}")


def _streamed_create(tmp_path, streaming, *, target=None, extract=None, fail_post=None, settings=None):
    raws = [tmp_path / "Test1.csv", tmp_path / "Test2.csv"]
    for raw in raws:
        raw.write_text(raw.name)
    target = target or tmp_path / "out" / "cell.cellpy"
    client = FakeClient({1: _row(_file(str(raws[0])))}, fail_post=fail_post)
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(target=str(target), mode="create", manifest_uris=tuple(str(raw) for raw in raws)),
        extract=extract or (lambda cell: [FakeReading("ocv", 1.0, "V")]),
        settings=settings,
    )
    return result, client, target




def _commercial_row(raw, **extra):
    return {
        "id": 7,
        "device": 3,
        "specific_basis": None,
        "nominal_capacity_value": 64,
        "nominal_capacity_unit": "Ah",
        "files": [_file(str(raw))],
        **extra,
    }
