"""``load_for_read``: feature-detect ``read_frames``, fall back without it."""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cellpy_connectors.processing import read as read_module
from cellpy_connectors.processing.read import ReadRequest, load_for_read
from cellpy_connectors.processing.read_options import parse_cycle_values, parse_cycles


def _v9(tmp_path: Path) -> Path:
    path = tmp_path / "cell.cellpy"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("meta.json", "{}")
    return path


def test_parse_cycle_values_finite_and_open_ended() -> None:
    assert parse_cycle_values(None) is None
    assert parse_cycle_values("1-3,5") == (1, 2, 3, 5)
    assert parse_cycle_values("50-") is None
    assert parse_cycles("1-2")(1) is True
    assert parse_cycles("1-2")(3) is False


def test_load_for_read_falls_back_when_read_frames_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(cellpy, "get", lambda path, **kwargs: calls.append((path, kwargs)) or "cell")
    if hasattr(cellpy, "read_frames"):
        monkeypatch.delattr(cellpy, "read_frames")
    path = _v9(tmp_path)
    assert load_for_read(path, ReadRequest(what="summary")) == "cell"
    assert calls == [(str(path), {"load_raw": False})]


def test_load_for_read_uses_read_frames_for_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    frames_calls: list[dict[str, Any]] = []
    get_calls: list[Any] = []

    def fake_read_frames(path: str, **kwargs: Any) -> str:
        frames_calls.append({"path": path, **kwargs})
        return "partial"

    monkeypatch.setattr(cellpy, "read_frames", fake_read_frames, raising=False)
    monkeypatch.setattr(cellpy, "get", lambda *a, **k: get_calls.append((a, k)) or "full")
    path = _v9(tmp_path)
    request = ReadRequest(
        what="summary",
        columns=("cycle", "discharge_capacity", "soc_start"),
        cycle_values=(1, 2),
    )
    assert load_for_read(path, request) == "partial"
    assert get_calls == []
    assert frames_calls == [
        {
            "path": str(path),
            "frames": ("summary",),
            "columns": ["cycle", "discharge_capacity_absolute", "soc_start"],
            "cycles": [1, 2],
        }
    ]


def test_load_for_read_includes_fid_when_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        cellpy,
        "read_frames",
        lambda path, **kwargs: seen.append(kwargs) or "partial",
        raising=False,
    )
    path = _v9(tmp_path)
    load_for_read(path, ReadRequest(what="steps", columns=("cycle", "step")), need_fid=True)
    assert seen == [{"frames": ("steps", "fid"), "columns": ["cycle", "step", "test_id"]}]


def test_load_for_read_falls_back_when_read_frames_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    get_calls: list[Any] = []

    def boom(path: str, **kwargs: Any) -> str:
        raise ValueError("unknown column")

    monkeypatch.setattr(cellpy, "read_frames", boom, raising=False)
    monkeypatch.setattr(cellpy, "get", lambda path, **kwargs: get_calls.append((path, kwargs)) or "full")
    path = _v9(tmp_path)
    assert load_for_read(path, ReadRequest(what="summary", columns=("nope",))) == "full"
    assert get_calls == [(str(path), {"load_raw": False})]


def test_load_for_read_skips_partial_for_meta_and_hdf5(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cellpy = pytest.importorskip("cellpy")
    frames_calls: list[Any] = []
    monkeypatch.setattr(
        cellpy,
        "read_frames",
        lambda *a, **k: frames_calls.append((a, k)) or "partial",
        raising=False,
    )
    monkeypatch.setattr(cellpy, "get", lambda path, **kwargs: SimpleNamespace(path=path, kwargs=kwargs))
    v9 = _v9(tmp_path)
    h5 = tmp_path / "old.h5"
    h5.write_bytes(b"\x89HDF")
    meta = load_for_read(v9, ReadRequest(what="meta"))
    assert meta.kwargs == {"load_raw": False}
    assert load_for_read(h5, ReadRequest(what="summary")).kwargs == {}
    assert frames_calls == []


def test_read_cellpy_default_load_uses_load_for_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "cell.cellpy"
    path.write_bytes(b"x")
    seen: list[Any] = []

    def fake_load_for_read(item_path: Path, request: ReadRequest, *, need_fid: bool = False) -> Any:
        seen.append((item_path, request.what, need_fid))
        raise RuntimeError("stop after load choice")

    monkeypatch.setattr(read_module, "load_for_read", fake_load_for_read)
    result = read_module.read_cellpy(
        read_module.ReadInput(path, str(path), 7, ("smb://raw/a.csv",)),
        ReadRequest(what="summary"),
    )
    assert result.ok is False
    assert "stop after load choice" in (result.error or "")
    assert seen == [(path, "summary", True)]
