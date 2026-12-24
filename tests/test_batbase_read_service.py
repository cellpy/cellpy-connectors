"""``serve-reads``: the read service answers like ``read --files``, caches by mtime, refuses and stops (#123). No cellpy."""

from __future__ import annotations

import contextlib
import json
import os
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import read_service
from cellpy_connectors.batbase.read_service import Address, ReadService, ServiceLimits, parse_address
from tests.read_fakes import Cell, _summary


@pytest.fixture
def loads(monkeypatch):
    """Replace `load_for_read` with a fake cell and count the loads."""
    import cellpy_connectors.processing.read as read

    calls: list[Path] = []

    def fake(path, request, *, need_fid=False):
        calls.append(path)
        return Cell(_summary())

    monkeypatch.setattr(read, "load_for_read", fake)
    return calls


def _file(tmp_path: Path, name="a.cellpy", size=10) -> Path:
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return path


def _summary_request(path: Path, **extra) -> dict:
    return {"what": "summary", "files": {"12": str(path)}, "columns": "cycle,discharge_capacity", **extra}


def test_answers_the_read_files_rows(tmp_path, loads):
    path = _file(tmp_path)
    answer = ReadService().answer(_summary_request(path, cycles="1-3"))

    assert answer["ok"] is True
    [row] = answer["results"]
    assert row["test_id"] == 12
    assert row["ok"] is True
    assert row["columns"] == ["cycle", "discharge_capacity"]
    assert row["rows"] == [[1, 10.0], [2, None], [3, 8.0]]
    assert row["units"]["discharge_capacity"] == "mAh"


def test_same_rows_as_the_cli(tmp_path, loads, monkeypatch):
    path = _file(tmp_path)
    files = tmp_path / "files.json"
    files.write_text(json.dumps({"12": str(path)}))
    out = CliRunner().invoke(
        cli.app,
        ["batbase", "read", "--files", str(files), "--what", "summary", "--columns", "cycle,discharge_capacity"],
    )
    assert out.exit_code == 0, out.output
    from_cli = json.loads(out.stdout.strip().splitlines()[-1])

    assert ReadService().answer(_summary_request(path))["results"] == [from_cli]


def test_cache_reuses_a_load_until_the_file_changes(tmp_path, loads):
    path = _file(tmp_path)
    service = ReadService()
    service.answer(_summary_request(path))
    service.answer(_summary_request(path, cycles="2"))  # same frames, other rows: from the cache
    assert len(loads) == 1
    assert service.ping()["hits"] == 1

    service.answer(_summary_request(path, columns="cycle,charge_capacity"))  # other columns: a new load
    assert len(loads) == 2

    stamp = path.stat()
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000_000))  # re-processed
    service.answer(_summary_request(path))
    assert len(loads) == 3


def test_no_cache_when_turned_off(tmp_path, loads):
    path = _file(tmp_path)
    service = ReadService(ServiceLimits(cache_entries=0))
    service.answer(_summary_request(path))
    service.answer(_summary_request(path))
    assert len(loads) == 2


def test_missing_file_is_a_per_test_error(tmp_path, loads):
    answer = ReadService().answer(_summary_request(tmp_path / "gone.cellpy"))
    assert answer["ok"] is True
    assert answer["results"][0]["ok"] is False
    assert "not found" in answer["results"][0]["error"]


def test_steps_of_a_large_file_are_refused(tmp_path, loads):
    path = _file(tmp_path, size=2 * 1024 * 1024)
    answer = ReadService(ServiceLimits(max_steps_mib=1)).answer({"what": "steps", "files": {"12": str(path)}})
    assert answer == {"ok": False, "error": answer["error"], "fallback": True}
    assert "1 MiB limit" in answer["error"]
    assert loads == []


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        ([], "JSON object"),
        ({"what": "raw", "files": {"1": "/a.cellpy"}}, "what must be"),
        ({"what": "summary", "files": {}}, "files is empty"),
        ({"what": "summary", "files": {"x": "/a.cellpy"}}, "not an integer"),
        ({"what": "summary", "files": {"1": "/a.cellpy"}, "max_rows": "5"}, "max_rows must be"),
        ({"what": "summary", "files": {"1": "/a.cellpy"}, "cycles": "a-b"}, "cycle"),
    ],
)
def test_bad_requests_are_refused_with_fallback(request_, message):
    answer = ReadService().answer(request_)
    assert answer["ok"] is False
    assert answer["fallback"] is True
    assert message in answer["error"]


def test_memory_cap_drops_the_cache_then_stops(tmp_path, loads):
    path = _file(tmp_path)
    levels = iter([3000.0, 100.0])
    service = ReadService(ServiceLimits(max_rss_mib=2048), memory=lambda: next(levels))
    service.answer(_summary_request(path))
    service.check_memory()  # above, then below after dropping the cache
    assert service.cache.entries == {}
    assert service.stopping is False

    service.memory = lambda: 3000.0
    service.check_memory()
    assert service.stopping is True


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("unix:/run/b/read.sock", Address(path="/run/b/read.sock")),
        ("127.0.0.1:8765", Address(host="127.0.0.1", port=8765)),
        ("[::1]:8765", Address(host="::1", port=8765)),
    ],
)
def test_addresses(text, expected):
    assert parse_address(text) == expected


@pytest.mark.parametrize("text", ["0.0.0.0:8765", "10.0.0.2:80", "unix:relative.sock", "localhost"])
def test_non_local_or_bad_addresses_are_refused(text):
    with pytest.raises(ValueError):
        parse_address(text)


def test_over_a_unix_socket(tmp_path, loads):
    path = _file(tmp_path)
    address = Address(path=str(tmp_path / "read.sock"))
    sock = read_service.listen(address)
    service = ReadService()
    thread = threading.Thread(target=read_service.serve, args=(sock, service), daemon=True)
    thread.start()
    try:
        assert read_service.ask(address, {"ping": True})["service"] == "cellpy-read"
        answer = read_service.ask(address, _summary_request(path))
        assert answer["results"][0]["rows"][0] == [1, 10.0]

        out = CliRunner().invoke(cli.app, ["batbase", "serve-reads", "--listen", f"unix:{address.path}", "--ping"])
        assert out.exit_code == 0, out.output
        assert json.loads(out.stdout)["misses"] == 1

        import socket

        with socket.socket(socket.AF_UNIX) as raw:  # not JSON: refused, and the service keeps going
            raw.connect(address.path)
            raw.sendall(b"hello\n")
            assert json.loads(raw.makefile().readline())["fallback"] is True
        assert read_service.ask(address, {"ping": True})["ok"] is True
    finally:
        service.stopping = True
        with contextlib.suppress(OSError):
            read_service.ask(address, {"ping": True}, timeout=1)  # wake accept() so serve() returns
        thread.join(timeout=5)
        sock.close()
    assert oct(Path(address.path).stat().st_mode & 0o777) == "0o660"


def test_listen_refuses_to_replace_a_regular_file(tmp_path):
    other = tmp_path / "data.txt"
    other.write_text("keep me")
    with pytest.raises(ValueError, match="not a socket"):
        read_service.listen(Address(path=str(other)))
    assert other.read_text() == "keep me"


def test_ping_when_nothing_listens(tmp_path):
    out = CliRunner().invoke(cli.app, ["batbase", "serve-reads", "--listen", f"unix:{tmp_path}/none.sock", "--ping"])
    assert out.exit_code == 1
    assert "no read service" in out.output
