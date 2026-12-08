"""Streamed builds: create, append, rebuild, continuation, and their failures. No network, no cellpy."""

from __future__ import annotations

from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.paths import parse_path_map
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from tests.batbase_fakes import (
    FakeClient,
    FakeReading,
    FakeStreaming,
    _file,
    _no_in_memory_load,
    _process,
    _row,
    _save_bytes,
    _streamed_create,
)


def test_append_resolves_sibling_delta_via_path_map(tmp_path):
    """Append must accept delta URIs that belong to a sibling test (#23)."""
    owner_raw = tmp_path / "Test13310.csv"
    sibling_raw = tmp_path / "Test13311.csv"
    existing = tmp_path / "SK05A30027.cellpy"
    target = tmp_path / ".SK05A30027.run1.tmp.cellpy"
    owner_raw.write_text("owner")
    sibling_raw.write_text("sibling")
    existing.write_bytes(b"old-cellpy")

    client = FakeClient({1: _row(_file(f"smb://raw/{owner_raw.name}"))})
    streaming = FakeStreaming()

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target),
            mode="append",
            existing=str(existing),
            delta_uris=(f"smb://raw/{sibling_raw.name}",),
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://raw={tmp_path}")),
    )

    assert result.ok, result.error
    assert [(e, p, loader) for e, p, loader, _out in streaming.appends] == [(existing, [sibling_raw], "pec_csv")]
    assert streaming.builds == []
    assert result.raw_inputs[0]["uri"] == f"smb://raw/{sibling_raw.name}"
    assert target.read_bytes() == b"old-cellpy+Test13311.csv"
    assert streaming.opened == [b"old-cellpy+Test13311.csv"]
    assert existing.read_bytes() == b"old-cellpy"
    assert client.posted


def test_create_loads_full_cell_manifest_including_siblings(tmp_path):
    """Create/rebuild must stream every manifest URI, not only the owner test (#23)."""
    owner_raw = tmp_path / "Test13310.csv"
    sibling_raw = tmp_path / "Test13311.csv"
    target = tmp_path / "SK05A30027.cellpy"
    owner_raw.write_text("owner")
    sibling_raw.write_text("sibling")
    owner_uri = f"smb://raw/{owner_raw.name}"
    sibling_uri = f"smb://raw/{sibling_raw.name}"

    client = FakeClient({1: _row(_file(owner_uri))})
    streaming = FakeStreaming()

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=(owner_uri, sibling_uri),
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://raw={tmp_path}")),
    )

    assert result.ok, result.error
    assert [(paths, loader, mode) for paths, loader, _out, mode in streaming.builds] == [
        ([owner_raw, sibling_raw], "pec_csv", "campaign")
    ]
    assert [item["uri"] for item in result.raw_inputs] == [owner_uri, sibling_uri]
    assert target.read_bytes() == b"campaign:Test13310.csv+Test13311.csv"
    assert result.cellpy.written is True
    assert result.cellpy.size == target.stat().st_size
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [owner_raw.name, sibling_raw.name, target.name]
    )


def test_rebuild_streams_the_manifest_and_replaces_the_target(tmp_path):
    raws = [tmp_path / f"Test{i}.csv" for i in (1, 2, 3)]
    for raw in raws:
        raw.write_text(raw.name)
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")
    streaming = FakeStreaming()
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raws[0])))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target), mode="rebuild", manifest_uris=tuple(str(raw) for raw in raws)
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
    )
    assert result.ok, result.error
    assert [mode for *_rest, mode in streaming.builds] == ["campaign"]
    assert streaming.builds[0][0] == raws
    assert target.read_bytes() == b"campaign:Test1.csv+Test2.csv+Test3.csv"


def test_append_with_every_delta_already_recorded_keeps_the_existing_file(tmp_path):
    raw = tmp_path / "Test2.csv"
    raw.write_text("raw")
    existing = tmp_path / "cell.cellpy"
    existing.write_bytes(b"already-has-Test2")
    target = tmp_path / "out.cellpy"
    streaming = FakeStreaming(appended=())
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raw)))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target), mode="append", existing=str(existing), delta_uris=(str(raw),)
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
    )
    assert result.ok, result.error
    assert len(streaming.appends) == 1
    assert target.read_bytes() == b"already-has-Test2"
    assert streaming.opened == [b"already-has-Test2"]


def test_append_without_existing_is_reported(tmp_path):
    raw = tmp_path / "Test2.csv"
    raw.write_text("raw")
    streaming = FakeStreaming()
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raw)))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy"), mode="append"),
        extract=lambda cell: [],
    )
    assert not result.ok
    assert "existing .cellpy" in result.error
    assert streaming.appends == []


def test_several_raw_files_of_one_test_stream_in_continuation_mode(tmp_path):
    first, second = tmp_path / "t_01.res", tmp_path / "t_02.res"
    first.write_text("1")
    second.write_text("2")
    target = tmp_path / "out.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({7: _row(_file(str(second), order=2), _file(str(first), order=1))})
    result = _process(
        tmp_path,
        client,
        load=_no_in_memory_load,
        **streaming.kwargs(),
        target=CellpyTargetSpec(target=str(target)),
    )
    assert result.ok, result.error
    assert [(paths, mode) for paths, _loader, _out, mode in streaming.builds] == [([first, second], "continuation")]
    assert target.read_bytes() == b"continuation:t_01.res+t_02.res"


def test_several_raw_files_without_a_target_leave_no_files(tmp_path):
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("1")
    second.write_text("2")
    streaming = FakeStreaming()
    client = FakeClient({7: _row(_file(str(first), order=1), _file(str(second), order=2))})
    result = _process(tmp_path, client, load=_no_in_memory_load, **streaming.kwargs())
    assert result.ok, result.error
    assert result.cellpy is None
    assert streaming.opened == [b"continuation:a.csv+b.csv"]
    assert not streaming.builds[0][2].exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.csv", "b.csv"]
    assert client.posted


def test_one_raw_file_without_a_mode_does_not_stream(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    streaming = FakeStreaming()
    result = _process(
        tmp_path,
        FakeClient({7: _row(_file(str(raw)))}),
        save=_save_bytes(b"in-memory"),
        **streaming.kwargs(),
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy")),
    )
    assert result.ok, result.error
    assert streaming.builds == [] and streaming.appends == []
    assert (tmp_path / "out.cellpy").read_bytes() == b"in-memory"


def test_streamed_dry_run_writes_and_posts_nothing(tmp_path):
    streaming = FakeStreaming()
    result, client, target = _streamed_create(tmp_path, streaming, settings=ProcessSettings.from_env(dry_run=True))
    assert result.ok, result.error
    assert result.readings
    assert result.cellpy.written is False
    assert not target.parent.exists()
    assert not streaming.builds[0][2].exists()
    assert not client.posted


def test_streamed_build_failure_keeps_the_old_file(tmp_path):
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")
    streaming = FakeStreaming(fail_build=OSError("disk full"))
    result, client, _ = _streamed_create(tmp_path, streaming, target=target)
    assert not result.ok
    assert "disk full" in result.error
    assert target.read_bytes() == b"old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Test1.csv", "Test2.csv", "cell.cellpy"]
    assert result.cellpy is None
    assert not client.posted


def test_streamed_extract_failure_keeps_the_old_file(tmp_path):
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")

    def boom(cell):
        raise ValueError("no summary")

    result, client, _ = _streamed_create(tmp_path, FakeStreaming(), target=target, extract=boom)
    assert not result.ok
    assert "no summary" in result.error
    assert target.read_bytes() == b"old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Test1.csv", "Test2.csv", "cell.cellpy"]
    assert not client.posted


def test_streamed_target_outside_root_is_refused_before_building(tmp_path):
    root = tmp_path / "processed"
    root.mkdir()
    streaming = FakeStreaming()
    result, _client, _ = _streamed_create(
        tmp_path, streaming, target=root / ".." / "escaped.cellpy", settings=ProcessSettings.from_env(cellpy_root=root)
    )
    assert not result.ok
    assert "outside" in result.error
    assert streaming.builds == []
    assert not (tmp_path / "escaped.cellpy").exists()


def test_streamed_post_failure_after_a_write_keeps_written_true(tmp_path):
    result, _client, target = _streamed_create(tmp_path, FakeStreaming(), fail_post=RuntimeError("post failed"))
    assert not result.ok
    assert result.cellpy.written is True
    assert target.read_bytes() == b"campaign:Test1.csv+Test2.csv"


def test_append_still_errors_when_delta_uri_cannot_be_resolved(tmp_path):
    owner_raw = tmp_path / "a.csv"
    owner_raw.write_text("a")
    existing = tmp_path / "old.cellpy"
    existing.write_bytes(b"old")
    client = FakeClient({1: _row(_file(str(owner_raw)))})
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=lambda paths, loader: "cell", save=_save_bytes(b"x")),
        1,
        target=CellpyTargetSpec(
            target=str(tmp_path / "out.cellpy"),
            mode="append",
            existing=str(existing),
            delta_uris=("smb://raw/missing.csv",),
        ),
        extract=lambda cell: [],
    )
    assert not result.ok
    assert "append delta uris not found locally" in result.error
    assert "smb://raw/missing.csv" in result.error
