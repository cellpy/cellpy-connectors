"""``cellpy connectors batbase serve-reads``: BatBase's reads from a process that stays running (#123).

``read --files`` takes about a second for the read itself, but BatBase starts a
new Python process for every read behind a polled queue, so a page waits 3-5 s
(ife-bat/batbase#1516). This service imports cellpy once and answers the same
question over a local socket, so the web can wait for the answer directly.

Protocol: one JSON object per connection, one line each way (UTF-8, ending in
``\\n``). The request is the ``read --files`` command as JSON::

    {"what": "summary", "files": {"12": "/data/a.cellpy"}, "columns": "cycle,charge_capacity",
     "cycles": "1-50", "retention_ref": null, "max_rows": null, "path_map": null}

``files`` is the ``--files`` map (paths, or ``{path, raw_uris, data_id}``);
``path_map`` is ``--path-map`` (default ``$CELLPY_BATBASE_PATH_MAP``). The answer
is ``{"ok": true, "results": [...]}`` with one ``read --files`` JSON line per
test, or ``{"ok": false, "error": "...", "fallback": true}`` when the caller
should use its own path instead (bad request, steps of a large file, the
service shutting down). ``{"ping": true}`` answers versions and cache state.

One read at a time: the listen backlog is the queue, and a caller that cannot
wait gives up on its own timeout. Loaded cells are kept in a small cache keyed
by path, size and mtime (and the frame and columns asked for), so a re-processed
file is read again; every cycle is loaded, so another cycle range is a cache hit. When the process grows above ``max_rss_mib`` the cache is dropped,
and if that is not enough the service exits so systemd starts a fresh one.
"""

from __future__ import annotations

import gc
import json
import logging
import os
import socket
import stat
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.processing.cellpy_types import CellLike
    from cellpy_connectors.processing.read import ReadRequest

logger = logging.getLogger(__name__)

MAX_REQUEST_BYTES = 1_000_000
REQUEST_SECONDS = 10.0
WHATS = ("summary", "steps", "meta")


@dataclass(frozen=True)
class Address:
    """Where the service listens: a Unix socket path, or a loopback host and port."""

    path: str | None = None
    host: str | None = None
    port: int | None = None

    def __str__(self) -> str:
        return f"unix:{self.path}" if self.path else f"{self.host}:{self.port}"


def parse_address(text: str) -> Address:
    """``unix:/run/x.sock`` or ``127.0.0.1:8765``; other hosts than loopback are refused."""
    text = (text or "").strip()
    if text.startswith("unix:"):
        path = text[len("unix:") :]
        if not path.startswith("/"):
            raise ValueError("a unix socket needs an absolute path, e.g. unix:/run/batbase/read.sock")
        return Address(path=path)
    host, sep, port = text.rpartition(":")
    if not sep or not port.isdigit():
        raise ValueError(f"expected unix:/path or 127.0.0.1:PORT, got {text!r}")
    if host not in ("127.0.0.1", "localhost", "::1", "[::1]"):
        raise ValueError(f"the read service listens on loopback only, not {host!r}")
    return Address(host=host.strip("[]"), port=int(port))


@dataclass
class ServiceLimits:
    """What the service refuses or gives back. 0 turns a limit off."""

    max_steps_mib: int = 256
    max_rss_mib: int = 2048
    cache_entries: int = 16


@dataclass
class CellCache:
    """Loaded cells by (path, size, mtime, frames asked for); least recently used goes first."""

    max_entries: int
    entries: OrderedDict[tuple, CellLike] = field(default_factory=OrderedDict)
    hits: int = 0
    misses: int = 0

    def get(self, key: tuple, load: Callable[[], CellLike]) -> CellLike:
        if self.max_entries <= 0:
            return load()
        if key in self.entries:
            self.hits += 1
            self.entries.move_to_end(key)
            return self.entries[key]
        self.misses += 1
        cell = load()
        self.entries[key] = cell
        while len(self.entries) > self.max_entries:
            self.entries.popitem(last=False)
        return cell

    def clear(self) -> None:
        self.entries.clear()


def rss_mib() -> float | None:
    """This process's resident memory now (Linux), else None."""
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
    except (OSError, IndexError, ValueError):
        return None
    return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)


class ReadService:
    """Answers one request at a time; `answer` takes the parsed request and never raises."""

    def __init__(self, limits: ServiceLimits | None = None, memory: Callable[[], float | None] = rss_mib) -> None:
        self.limits = limits or ServiceLimits()
        self.cache = CellCache(self.limits.cache_entries)
        self.memory = memory
        self.stopping = False

    # -- one request ----------------------------------------------------------------------------

    def answer(self, request: object) -> dict[str, Any]:
        if not isinstance(request, dict):
            return _refuse("the request must be a JSON object")
        if request.get("ping"):
            return self.ping()
        try:
            return self._read(request)
        except ValueError as exc:
            return _refuse(str(exc))
        except Exception as exc:  # the caller falls back to its queue; logged with the traceback
            logger.exception("read service failed")
            return _refuse(f"{type(exc).__name__}: {exc}")

    def ping(self) -> dict[str, Any]:
        from cellpy_connectors.processing.files import distribution_version

        rss = self.memory()
        return {
            "ok": True,
            "service": "cellpy-read",
            "cellpy": distribution_version("cellpy"),
            "cellpy_connectors": distribution_version("cellpy-connectors"),
            "pid": os.getpid(),
            "cached": len(self.cache.entries),
            "hits": self.cache.hits,
            "misses": self.cache.misses,
            "rss_mib": None if rss is None else round(rss),
        }

    def _read(self, request: dict[str, Any]) -> dict[str, Any]:
        from cellpy_connectors.batbase.cli_read import files_read_request
        from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json
        from cellpy_connectors.batbase.settings import BatBaseSettings
        from cellpy_connectors.batbase.worker_input import parse_files_map
        from cellpy_connectors.processing.read import ReadInput, read_cellpy

        what = request.get("what")
        if what not in WHATS:
            raise ValueError(f"what must be one of {', '.join(WHATS)}")
        targets = parse_files_map(request.get("files"))
        if not targets:
            raise ValueError("files is empty")
        if what == "steps":
            self._check_steps_size([target.path for target in targets])
        mapping: list[tuple[str, str]] = []
        if any(target.raw_uris for target in targets):
            mapping = BatBaseSettings.from_env().path_map(_optional_text(request, "path_map"))
        read_request = files_read_request(
            what,
            _optional_text(request, "columns"),
            _optional_text(request, "cycles"),
            _optional_int(request, "retention_ref"),
            _optional_int(request, "max_rows"),
            mapping,
        )
        layout = FilesRowsLayout()
        results = []
        for target in targets:
            item = ReadInput(target.path, str(target.path), target.test_id, target.raw_uris)
            load = self._loader(read_request, need_fid=bool(target.raw_uris))
            results.append(files_row_json(read_cellpy(item, read_request, layout=layout, load=load)))
        logger.info("read %s for %d test(s)", what, len(results))
        return {"ok": True, "results": results}

    def _check_steps_size(self, paths: list[Path]) -> None:
        limit = self.limits.max_steps_mib
        if limit <= 0:
            return
        for path in paths:
            try:
                size = path.stat().st_size / (1024 * 1024)
            except OSError:
                continue  # read_cellpy reports the missing file for that test
            if size > limit:
                raise ValueError(f"steps of {path.name} ({size:.0f} MiB) are above the service's {limit} MiB limit")

    def _loader(self, read_request: ReadRequest, *, need_fid: bool) -> Callable[[Path], CellLike]:
        """``read_cellpy``'s ``load``: `load_for_read` through the cache.

        Loads every cycle (no ``cycle_values`` pushdown) so other cycle ranges of the
        same file come from the cache; ``read_cellpy`` filters the rows after the load.
        """
        from dataclasses import replace

        from cellpy_connectors.processing.read import load_for_read

        all_cycles = replace(read_request, cycle_values=None)

        def load(path: Path) -> CellLike:
            info = path.stat()
            key = (str(path), info.st_size, info.st_mtime_ns, read_request.what, read_request.columns, need_fid)
            return self.cache.get(key, lambda: load_for_read(path, all_cycles, need_fid=need_fid))

        return load

    # -- after each request ---------------------------------------------------------------------

    def check_memory(self) -> None:
        """Drop the cache above ``max_rss_mib``; still above it, stop so systemd starts a fresh process."""
        limit = self.limits.max_rss_mib
        if limit <= 0:
            return
        rss = self.memory()
        if rss is None or rss <= limit:
            return
        self.cache.clear()
        gc.collect()
        rss = self.memory()
        if rss is not None and rss > limit:
            logger.warning("read service uses %.0f MiB (limit %d MiB); stopping", rss, limit)
            self.stopping = True


def _refuse(error: str) -> dict[str, Any]:
    return {"ok": False, "error": error, "fallback": True}


def _optional_text(request: dict[str, Any], name: str) -> str | None:
    value = request.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    return value


def _optional_int(request: dict[str, Any], name: str) -> int | None:
    value = request.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


# -- the socket ---------------------------------------------------------------------------------


def listen(address: Address, *, backlog: int = 8, socket_mode: int = 0o660) -> socket.socket:
    """A listening socket. A stale Unix socket file is replaced; any other file there is an error."""
    if address.path:
        path = Path(address.path)
        if path.exists() or path.is_symlink():
            if not stat.S_ISSOCK(path.lstat().st_mode):
                raise ValueError(f"{path} exists and is not a socket")
            path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(path))
        os.chmod(path, socket_mode)
    else:
        family = socket.AF_INET6 if ":" in (address.host or "") else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((address.host, address.port))
    sock.listen(backlog)
    return sock


def read_line(conn: socket.socket, limit: int) -> bytes:
    """Bytes up to the first newline; ValueError past ``limit`` or when the peer stops early."""
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            raise ValueError("the request ended before a newline")
        newline = chunk.find(b"\n")
        if newline >= 0:
            chunks.append(chunk[:newline])
            return b"".join(chunks)
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise ValueError(f"the request is larger than {limit} bytes")


def handle(conn: socket.socket, service: ReadService) -> None:
    """One connection: read the request line, write the answer line."""
    conn.settimeout(REQUEST_SECONDS)
    try:
        raw = read_line(conn, MAX_REQUEST_BYTES)
        request = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, OSError) as exc:
        answer = _refuse(f"bad request: {exc}")
    else:
        answer = service.answer(request)
    conn.settimeout(None)
    try:
        conn.sendall(json.dumps(answer, ensure_ascii=False).encode("utf-8") + b"\n")
    except OSError:
        logger.info("the caller left before the answer")  # it timed out and used its queue


def serve(sock: socket.socket, service: ReadService) -> None:
    """Answer connections one at a time until the service stops itself."""
    while not service.stopping:
        conn, _peer = sock.accept()
        with conn:
            handle(conn, service)
        service.check_memory()


def ask(address: Address, request: dict[str, Any], *, timeout: float = 10.0) -> dict[str, Any]:
    """Send one request and return the answer (for ``serve-reads --ping`` and tests)."""
    if address.path:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        target: Any = address.path
    else:
        family = socket.AF_INET6 if ":" in (address.host or "") else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        target = (address.host, address.port)
    with sock:
        sock.settimeout(timeout)
        sock.connect(target)
        sock.sendall(json.dumps(request).encode("utf-8") + b"\n")
        return json.loads(read_line(sock, 100 * MAX_REQUEST_BYTES).decode("utf-8"))
