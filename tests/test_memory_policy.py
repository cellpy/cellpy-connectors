"""Big raw files: forced streaming, size estimates, child-process builds. No cellpy."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing import pipeline
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.memory import (
    DEFAULT_CHUNK_MIN_MIB,
    DEFAULT_CHUNK_ROWS,
    DEFAULT_RSS_FACTOR,
    DEFAULT_STREAM_MIN_MIB,
    MemoryPolicy,
)
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from cellpy_connectors.processing.settings import memory_policy


class Client:
    def __init__(self, uris, loader="pec_csv"):
        self.uris = uris
        self.loader = loader
        self.posted = []

    def get(self, endpoint, **params):
        files = [
            {"uri": u, "kind": "raw", "order": i, "instrument_loader": self.loader} for i, u in enumerate(self.uris)
        ]
        return {"id": 7, "files": files}

    def post(self, endpoint, payload):
        self.posted.append(payload)
        return {"created": len(payload["readings"]), "updated": 0, "readings": []}


def build_writes_pid(paths, loader, out, mode, **get_kwargs):
    out.write_text(f"{os.getpid()} {mode} {len(paths)}")


def build_dies(paths, loader, out, mode, **get_kwargs):
    os._exit(9)


def _raw(tmp_path, name="a.csv", size=3):
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return path


def _process(tmp_path, raws, memory, loader="pec_csv", *, target=None, **backend_parts):
    calls = {"load": 0}

    def load(paths, loader, **kw):
        calls["load"] += 1
        calls["load_kwargs"] = kw
        return "cell"

    built = {}

    def open_built(path):
        built["text"] = path.read_text()
        return "cell"

    out = tmp_path / "out.cellpy"
    parts = {
        "load": load,
        "save": lambda cell, path: path.write_text("in-memory"),
        "build": build_writes_pid,
        "open_built": open_built,
        "stamp": lambda p, m, **kw: None,
    }
    result = process_test(
        BatBaseProcessingSource(Client([str(p) for p in raws], loader)),
        DefaultCellpyBackend(**(parts | backend_parts)),
        7,
        target=target or CellpyTargetSpec(target=str(out)),
        extract=lambda cell: [],
        settings=replace(ProcessSettings.from_env(), memory=memory),
    )
    return result, calls, built, out


def test_policy_from_env_defaults_off_and_errors():
    assert memory_policy({}) == MemoryPolicy(DEFAULT_STREAM_MIN_MIB, None, DEFAULT_RSS_FACTOR)
    policy = memory_policy(
        {
            "CELLPY_CONNECTORS_STREAM_MIN_MIB": "off",
            "CELLPY_CONNECTORS_ISOLATE_MIN_MIB": "512",
            "CELLPY_CONNECTORS_RSS_FACTOR": "6.5",
        }
    )
    assert policy == MemoryPolicy(None, 512.0, 6.5)
    assert not policy.streams(10_000)
    assert policy.isolates(512) and not policy.isolates(511.9)
    with pytest.raises(ValueError, match="CELLPY_CONNECTORS_STREAM_MIN_MIB"):
        memory_policy({"CELLPY_CONNECTORS_STREAM_MIN_MIB": "big"})
    with pytest.raises(ValueError, match=">= 0"):
        memory_policy({"CELLPY_CONNECTORS_ISOLATE_MIN_MIB": "-1"})


def test_policy_from_env_reads_chunk_and_passthrough_knobs():
    default = memory_policy({})
    assert (default.chunk_rows, default.chunk_min_mib, default.passthrough_columns) == (
        DEFAULT_CHUNK_ROWS,
        DEFAULT_CHUNK_MIN_MIB,
        None,
    )
    policy = memory_policy(
        {
            "CELLPY_CONNECTORS_CHUNK_ROWS": "50_000",
            "CELLPY_CONNECTORS_CHUNK_MIN_MIB": "100",
            "CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS": "None",
        }
    )
    assert (policy.chunk_rows, policy.chunk_min_mib, policy.passthrough_columns) == (50_000, 100.0, ())
    assert memory_policy({"CELLPY_CONNECTORS_CHUNK_ROWS": "off"}).chunk_rows is None
    assert memory_policy({"CELLPY_CONNECTORS_CHUNK_MIN_MIB": "off"}).chunk_min_mib is None
    for text in ("", "all", " ALL "):
        assert memory_policy({"CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS": text}).passthrough_columns is None
    names = memory_policy({"CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS": "temp_degc, Station Temperature (degC),"})
    assert names.passthrough_columns == ("temp_degc", "Station Temperature (degC)")
    with pytest.raises(ValueError, match="CELLPY_CONNECTORS_CHUNK_ROWS must be a whole number"):
        memory_policy({"CELLPY_CONNECTORS_CHUNK_ROWS": "2e5"})
    with pytest.raises(ValueError, match=">= 1"):
        memory_policy({"CELLPY_CONNECTORS_CHUNK_ROWS": "0"})


def test_chunks_only_pec_csv_at_or_above_the_threshold():
    policy = MemoryPolicy(chunk_rows=1000, chunk_min_mib=300)
    assert policy.chunks("pec_csv", 300) == 1000
    assert policy.chunks("pec_csv", 299.9) is None
    assert policy.chunks("arbin_res", 5000) is None
    assert MemoryPolicy(chunk_rows=None, chunk_min_mib=0).chunks("pec_csv", 5000) is None
    assert MemoryPolicy(chunk_min_mib=None).chunks("pec_csv", 5000) is None


def test_chunked_estimate_follows_chunk_rows_not_the_file():
    policy = MemoryPolicy()
    assert policy.peak_mib(1403) == pytest.approx(1403 * DEFAULT_RSS_FACTOR)
    assert policy.peak_mib(1403, 200_000) == pytest.approx(500 + 800 + 0.12 * 1403)
    assert policy.peak_mib(1403, 200_000, core_only=True) == pytest.approx(500 + 200 + 0.12 * 1403)
    assert policy.peak_mib(10, 200_000) == pytest.approx(10 * DEFAULT_RSS_FACTOR)


def _ingest(path, mode, forced, isolated, chunk_rows=None, passthrough=None):
    return {
        "path": path,
        "mode": mode,
        "forced_stream": forced,
        "isolated": isolated,
        "chunk_rows": chunk_rows,
        "passthrough_columns": passthrough,
    }


def test_small_single_file_stays_in_memory_and_reports_estimate(tmp_path):
    raw = _raw(tmp_path, size=3 * 1024 * 1024)
    result, calls, built, target = _process(tmp_path, [raw], MemoryPolicy(rss_factor=10))
    assert result.ok, result.error
    assert calls["load"] == 1 and not built
    assert calls["load_kwargs"] == {}
    assert target.read_text() == "in-memory"
    payload = result.as_dict()
    assert payload["largest_raw_mib"] == 3.0
    assert payload["total_raw_mib"] == 3.0
    assert payload["estimated_peak_rss_mib"] == 30.0
    assert payload["ingest"] == _ingest("get", None, False, False)


def test_big_single_file_is_streamed_in_process(tmp_path):
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    result, calls, built, target = _process(tmp_path, [raw], MemoryPolicy(stream_min_mib=2))
    assert result.ok, result.error
    assert calls["load"] == 0
    assert built["text"] == f"{os.getpid()} continuation 1"
    assert target.exists()
    assert result.ingest.as_dict() == _ingest("stream", "continuation", True, False)


def test_multi_file_stream_is_not_reported_as_forced(tmp_path):
    raws = [_raw(tmp_path, "a.csv", 1024 * 1024), _raw(tmp_path, "b.csv", 2 * 1024 * 1024)]
    result, *_ = _process(tmp_path, raws, MemoryPolicy(stream_min_mib=0))
    assert result.ok, result.error
    assert (result.largest_raw_mib, result.total_raw_mib) == (2.0, 3.0)
    assert result.ingest.as_dict() == _ingest("stream", "continuation", False, False)


def test_isolated_build_runs_in_child_process(tmp_path):
    raw = _raw(tmp_path)
    result, calls, built, _ = _process(tmp_path, [raw], MemoryPolicy(stream_min_mib=None, isolate_min_mib=0))
    assert result.ok, result.error
    assert calls["load"] == 0
    pid, mode, count = built["text"].split()
    assert int(pid) != os.getpid()
    assert (mode, count) == ("continuation", "1")
    assert result.ingest.as_dict() == _ingest("stream", "continuation", True, True)


def _recording_build(seen):
    def build(paths, loader, out, mode, **get_kwargs):
        seen.update(get_kwargs)
        out.write_text(f"{os.getpid()} {mode} {len(paths)}")

    return build


def test_big_pec_file_is_streamed_in_chunks(tmp_path):
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    seen = {}
    memory = MemoryPolicy(stream_min_mib=None, chunk_rows=1000, chunk_min_mib=2, rss_factor=1000)
    result, calls, built, _ = _process(tmp_path, [raw], memory, build=_recording_build(seen))
    assert result.ok, result.error
    assert calls["load"] == 0
    assert seen == {"chunk_rows": 1000}
    assert built["text"] == f"{os.getpid()} continuation 1"
    assert result.ingest.as_dict() == _ingest("stream", "continuation", True, False, chunk_rows=1000)
    assert result.estimated_peak_rss_mib == round(500 + 4 + 0.12 * 2, 1)


def test_cellpy_without_chunk_rows_reads_the_file_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "streaming_chunks", lambda: False)
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    seen = {}
    memory = MemoryPolicy(stream_min_mib=None, chunk_rows=1000, chunk_min_mib=2)
    result, calls, *_ = _process(tmp_path, [raw], memory, build=_recording_build(seen))
    assert result.ok, result.error
    assert seen == {}
    assert calls["load"] == 1
    assert result.ingest.chunk_rows is None


def test_small_pec_file_below_chunk_threshold_is_read_whole(tmp_path):
    raws = [_raw(tmp_path, "a.csv", 1024 * 1024), _raw(tmp_path, "b.csv", 1024 * 1024)]
    seen = {}
    memory = MemoryPolicy(chunk_rows=1000, chunk_min_mib=2)
    result, *_ = _process(tmp_path, raws, memory, build=_recording_build(seen))
    assert result.ok, result.error
    assert seen == {}
    assert result.ingest.chunk_rows is None


def test_other_loaders_never_get_chunk_rows_or_passthrough(tmp_path):
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    seen = {}
    memory = MemoryPolicy(stream_min_mib=0, chunk_rows=1000, chunk_min_mib=0, passthrough_columns=())
    result, *_ = _process(tmp_path, [raw], memory, loader="arbin_res", build=_recording_build(seen))
    assert result.ok, result.error
    assert seen == {}
    assert result.ingest.as_dict() == _ingest("stream", "continuation", True, False)


def test_passthrough_columns_go_to_in_memory_load(tmp_path):
    raw = _raw(tmp_path)
    result, calls, _, _ = _process(tmp_path, [raw], MemoryPolicy(passthrough_columns=()))
    assert result.ok, result.error
    assert calls["load_kwargs"] == {"passthrough_columns": []}
    assert result.ingest.as_dict() == _ingest("get", None, False, False, passthrough=[])


def test_chunked_cell_level_append_gets_chunk_rows_and_passthrough(tmp_path):
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    existing = tmp_path / "old.cellpy"
    existing.write_text("old")
    seen = {}

    def append(existing_path, paths, loader, out, **get_kwargs):
        seen.update(get_kwargs)
        out.write_text("appended")
        return [p.name for p in paths]

    memory = MemoryPolicy(chunk_rows=1000, chunk_min_mib=2, passthrough_columns=("temp_degc",))
    spec = CellpyTargetSpec(
        target=str(tmp_path / "cell.cellpy"), mode="append", existing=str(existing), delta_uris=(str(raw),)
    )
    result, *_ = _process(tmp_path, [raw], memory, append=append, target=spec)
    assert result.ok, result.error
    assert seen == {"chunk_rows": 1000, "passthrough_columns": ["temp_degc"]}
    assert result.ingest.as_dict() == _ingest("stream", "campaign", False, False, chunk_rows=1000, passthrough=["temp_degc"])


def test_killed_child_fails_only_that_test(tmp_path):
    raw = _raw(tmp_path)
    result, _, built, target = _process(tmp_path, [raw], MemoryPolicy(isolate_min_mib=0), build=build_dies)
    assert not result.ok
    assert "isolated cellpy build process died" in result.error
    assert not built and not target.exists()
    assert result.largest_raw_mib is not None and result.estimated_peak_rss_mib is not None


@pytest.mark.parametrize(
    ("name", "value"), [("CELLPY_CONNECTORS_RSS_FACTOR", "lots"), ("CELLPY_CONNECTORS_CHUNK_ROWS", "many")]
)
def test_cli_rejects_bad_memory_env(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    result = CliRunner().invoke(cli.app, ["batbase", "process", "7", "--anonymous"])
    assert result.exit_code == 2
    assert name in result.output
