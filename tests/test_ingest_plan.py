"""Offline tests for cell-level create / append / rebuild planning (#20)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy_connectors.batbase_results import (
    ProcessingError,
    load_merged_cell,
    plan_ingest,
    stamps_match,
)


def _s(uri: str, size: int = 10, mtime: float = 1.0) -> dict:
    return {"uri": uri, "size": size, "mtime": mtime}


def test_stamps_match_requires_uri_size_mtime():
    assert stamps_match(_s("a"), _s("a"))
    assert not stamps_match(_s("a"), _s("b"))
    assert not stamps_match(_s("a", size=1), _s("a", size=2))
    assert not stamps_match(_s("a", mtime=1.0), _s("a", mtime=2.0))


def test_plan_ingest_empty_current_raises():
    with pytest.raises(ProcessingError, match="at least one"):
        plan_ingest(manifest=None, current=[])


def test_plan_ingest_create_when_no_manifest():
    current = [_s("a"), _s("b")]
    assert plan_ingest(manifest=None, current=current) == ("create", current)
    assert plan_ingest(manifest=[], current=current) == ("create", current)


def test_plan_ingest_force_rebuilds():
    current = [_s("a"), _s("b")]
    assert plan_ingest(manifest=current, current=current, force=True) == (
        "rebuild",
        current,
    )


def test_plan_ingest_skip_when_unchanged():
    current = [_s("a"), _s("b")]
    assert plan_ingest(manifest=list(current), current=current) == ("skip", [])


def test_plan_ingest_append_only_new_suffix():
    manifest = [_s("a"), _s("b")]
    current = [_s("a"), _s("b"), _s("c"), _s("d")]
    assert plan_ingest(manifest=manifest, current=current) == (
        "append",
        [_s("c"), _s("d")],
    )


def test_plan_ingest_rebuild_when_earlier_stamp_drifts():
    manifest = [_s("a", size=10), _s("b")]
    current = [_s("a", size=99), _s("b"), _s("c")]
    assert plan_ingest(manifest=manifest, current=current) == ("rebuild", current)


def test_plan_ingest_rebuild_when_ingested_uri_missing():
    manifest = [_s("a"), _s("b")]
    current = [_s("a"), _s("c")]
    assert plan_ingest(manifest=manifest, current=current) == ("rebuild", current)


def test_load_merged_cell_skip_returns_none():
    assert load_merged_cell([], "pec_csv", mode="skip") is None


def test_load_merged_cell_create_loads_one_at_a_time(tmp_path):
    calls: list[list[Path]] = []

    def load_raw(paths, loader):
        calls.append(list(paths))
        assert loader == "pec_csv"
        assert len(paths) == 1
        return {"id": paths[0].name}

    def merge(base, others):
        return {"id": base["id"] + "+" + others[0]["id"]}

    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("a")
    b.write_text("b")
    cell = load_merged_cell(
        [a, b],
        "pec_csv",
        mode="create",
        load_raw=load_raw,
        merge=merge,
    )
    assert calls == [[a], [b]]
    assert cell == {"id": "a.csv+b.csv"}


def test_load_merged_cell_append_uses_existing_then_new_raws(tmp_path):
    existing = tmp_path / "cell.cellpy"
    existing.write_text("old")
    new = tmp_path / "new.csv"
    new.write_text("n")
    raw_calls: list[list[Path]] = []
    cellpy_calls: list[Path] = []

    def load_cellpy(path):
        cellpy_calls.append(path)
        return {"id": "base"}

    def load_raw(paths, loader):
        raw_calls.append(list(paths))
        return {"id": paths[0].name}

    def merge(base, others):
        return {"id": f"{base['id']}+{others[0]['id']}"}

    cell = load_merged_cell(
        [new],
        "pec_csv",
        mode="append",
        existing=existing,
        load_raw=load_raw,
        load_cellpy=load_cellpy,
        merge=merge,
    )
    assert cellpy_calls == [existing]
    assert raw_calls == [[new]]
    assert cell == {"id": "base+new.csv"}


def test_load_merged_cell_append_requires_existing_and_paths(tmp_path):
    with pytest.raises(ProcessingError, match="existing"):
        load_merged_cell(
            [tmp_path / "a.csv"],
            "pec_csv",
            mode="append",
            existing=None,
            load_raw=lambda p, l: None,
        )
    with pytest.raises(ProcessingError, match="at least one new raw"):
        load_merged_cell(
            [],
            "pec_csv",
            mode="append",
            existing=tmp_path / "x.cellpy",
            load_raw=lambda p, l: None,
            load_cellpy=lambda p: "base",
        )


def test_load_merged_cell_rebuild_ignores_existing(tmp_path):
    existing = tmp_path / "cell.cellpy"
    existing.write_text("old")
    a = tmp_path / "a.csv"
    a.write_text("a")
    cellpy_calls: list[Path] = []

    cell = load_merged_cell(
        [a],
        "pec_csv",
        mode="rebuild",
        existing=existing,
        load_raw=lambda paths, loader: {"id": paths[0].name},
        load_cellpy=lambda path: cellpy_calls.append(path) or {"id": "nope"},
        merge=lambda base, others: base,
    )
    assert cellpy_calls == []
    assert cell == {"id": "a.csv"}
