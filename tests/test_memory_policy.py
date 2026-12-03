"""Big raw files: forced streaming, size estimates, child-process builds. No cellpy."""

from __future__ import annotations

import os

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase_results import (
    DEFAULT_RSS_FACTOR,
    DEFAULT_STREAM_MIN_MIB,
    MemoryPolicy,
    process_test,
)


class Client:
    def __init__(self, uris):
        self.uris = uris
        self.posted = []

    def get(self, endpoint, **params):
        files = [{"uri": u, "kind": "raw", "order": i, "instrument_loader": "pec_csv"} for i, u in enumerate(self.uris)]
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


def _process(tmp_path, raws, memory, **kwargs):
    calls = {"load": 0}

    def load(paths, loader, **kw):
        calls["load"] += 1
        return "cell"

    built = {}

    def open_built(path):
        built["text"] = path.read_text()
        return "cell"

    target = tmp_path / "out.cellpy"
    result = process_test(
        Client([str(p) for p in raws]),
        7,
        path_map=[],
        cellpy_target=str(target),
        load=load,
        extract=lambda cell: [],
        save=lambda cell, path: path.write_text("in-memory"),
        build=kwargs.pop("build", build_writes_pid),
        open_built=open_built,
        stamp=lambda p, m: None,
        memory=memory,
        **kwargs,
    )
    return result, calls, built, target


def test_policy_from_env_defaults_off_and_errors():
    assert MemoryPolicy.from_env({}) == MemoryPolicy(DEFAULT_STREAM_MIN_MIB, None, DEFAULT_RSS_FACTOR)
    policy = MemoryPolicy.from_env(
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
        MemoryPolicy.from_env({"CELLPY_CONNECTORS_STREAM_MIN_MIB": "big"})
    with pytest.raises(ValueError, match=">= 0"):
        MemoryPolicy.from_env({"CELLPY_CONNECTORS_ISOLATE_MIN_MIB": "-1"})


def test_small_single_file_stays_in_memory_and_reports_estimate(tmp_path):
    raw = _raw(tmp_path, size=3 * 1024 * 1024)
    result, calls, built, target = _process(tmp_path, [raw], MemoryPolicy(rss_factor=10))
    assert result.ok, result.error
    assert calls["load"] == 1 and not built
    assert target.read_text() == "in-memory"
    payload = result.as_dict()
    assert payload["largest_raw_mib"] == 3.0
    assert payload["total_raw_mib"] == 3.0
    assert payload["estimated_peak_rss_mib"] == 30.0
    assert payload["ingest"] == {"path": "get", "mode": None, "forced_stream": False, "isolated": False}


def test_big_single_file_is_streamed_in_process(tmp_path):
    raw = _raw(tmp_path, size=2 * 1024 * 1024)
    result, calls, built, target = _process(tmp_path, [raw], MemoryPolicy(stream_min_mib=2))
    assert result.ok, result.error
    assert calls["load"] == 0
    assert built["text"] == f"{os.getpid()} continuation 1"
    assert target.exists()
    assert result.ingest == {"path": "stream", "mode": "continuation", "forced_stream": True, "isolated": False}


def test_multi_file_stream_is_not_reported_as_forced(tmp_path):
    raws = [_raw(tmp_path, "a.csv", 1024 * 1024), _raw(tmp_path, "b.csv", 2 * 1024 * 1024)]
    result, *_ = _process(tmp_path, raws, MemoryPolicy(stream_min_mib=0))
    assert result.ok, result.error
    assert (result.largest_raw_mib, result.total_raw_mib) == (2.0, 3.0)
    assert result.ingest == {"path": "stream", "mode": "continuation", "forced_stream": False, "isolated": False}


def test_isolated_build_runs_in_child_process(tmp_path):
    raw = _raw(tmp_path)
    result, calls, built, target = _process(tmp_path, [raw], MemoryPolicy(stream_min_mib=None, isolate_min_mib=0))
    assert result.ok, result.error
    assert calls["load"] == 0
    pid, mode, count = built["text"].split()
    assert int(pid) != os.getpid()
    assert (mode, count) == ("continuation", "1")
    assert result.ingest == {"path": "stream", "mode": "continuation", "forced_stream": True, "isolated": True}


def test_killed_child_fails_only_that_test(tmp_path):
    raw = _raw(tmp_path)
    result, _, built, target = _process(tmp_path, [raw], MemoryPolicy(isolate_min_mib=0), build=build_dies)
    assert not result.ok
    assert "isolated cellpy build process died" in result.error
    assert not built and not target.exists()
    assert result.largest_raw_mib is not None and result.estimated_peak_rss_mib is not None


def test_cli_rejects_bad_memory_env(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_RSS_FACTOR", "lots")
    result = CliRunner().invoke(cli.app, ["batbase", "process", "7", "--anonymous"])
    assert result.exit_code == 2
    assert "CELLPY_CONNECTORS_RSS_FACTOR" in result.output
