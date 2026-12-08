"""Offline tests for cell-level create / append / rebuild planning (#20)."""

from __future__ import annotations

import pytest

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.ingest import plan_ingest, stamps_match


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
