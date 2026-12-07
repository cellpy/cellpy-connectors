"""Memory policy for cellpy ingest: when to stream, chunk, or isolate a build.

`MemoryPolicy` reads its thresholds from ``CELLPY_CONNECTORS_*`` environment
variables. A raw file at or above ``CELLPY_CONNECTORS_STREAM_MIN_MIB`` is
streamed (``cellpy.readers.streaming``); a ``pec_csv`` file at or above
``CELLPY_CONNECTORS_CHUNK_MIN_MIB`` is also read in row chunks; above
``CELLPY_CONNECTORS_ISOLATE_MIN_MIB`` the build runs in a spawned child
process (`run_in_child`) so the OS reclaims its memory.
"""

from __future__ import annotations

import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cellpy_connectors.errors import ProcessingError

STREAM_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_STREAM_MIN_MIB"
ISOLATE_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_ISOLATE_MIN_MIB"
RSS_FACTOR_ENV_VAR = "CELLPY_CONNECTORS_RSS_FACTOR"
CHUNK_ROWS_ENV_VAR = "CELLPY_CONNECTORS_CHUNK_ROWS"
CHUNK_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_CHUNK_MIN_MIB"
PASSTHROUGH_ENV_VAR = "CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS"


DEFAULT_STREAM_MIN_MIB = 256.0
#: Peak RSS of one ``pec_csv`` ``cellpy.get`` is ~11.6x the file size (362 MiB -> ~4.2 GiB).
DEFAULT_RSS_FACTOR = 12.0
#: Rows per chunk when cellpy reads one big ``pec_csv`` export in chunks (jepegit/cellpy#1240).
DEFAULT_CHUNK_ROWS = 200_000
DEFAULT_CHUNK_MIN_MIB = DEFAULT_STREAM_MIN_MIB
#: The only loader ``chunk_rows`` and ``passthrough_columns`` apply to; cellpy refuses
#: ``chunk_rows`` for any other.
PEC_CSV = "pec_csv"
#: Chunked peak RSS ≈ base + per 1000 chunk rows + per MiB of file. Fitted (slightly high)
#: to jepegit/cellpy#1240: a 1.4 GiB export at 200 000 rows peaks at ~1.3 GiB with every
#: column and ~0.7 GiB core-only (``passthrough_columns=[]``).
_CHUNKED_RSS_BASE_MIB = 500.0
_CHUNKED_RSS_MIB_PER_K_ROWS = 4.0
_CHUNKED_RSS_MIB_PER_K_ROWS_CORE = 1.0
_CHUNKED_RSS_PER_FILE_MIB = 0.12
MIB = 1024 * 1024
_OFF = ("", "off", "none", "never")


def _threshold(text: str | None, default: float | None, name: str) -> float | None:
    if text is None:
        return default
    if text.strip().lower() in _OFF:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number of MiB or 'off', got {text!r}.") from None
    if value < 0 or math.isnan(value):
        raise ValueError(f"{name} must be >= 0, got {text!r}.")
    return value


def _rows(text: str | None, default: int | None, name: str) -> int | None:
    if text is None:
        return default
    if text.strip().lower() in _OFF:
        return None
    try:
        value = int(text.strip().replace("_", ""))
    except ValueError:
        raise ValueError(f"{name} must be a whole number of rows or 'off', got {text!r}.") from None
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {text!r}.")
    return value


def _passthrough(text: str | None) -> tuple[str, ...] | None:
    """``None`` / blank / ``all`` keeps every column, ``none`` keeps only core ones, else a name list."""
    if text is None or text.strip().lower() in ("", "all"):
        return None
    if text.strip().lower() == "none":
        return ()
    return tuple(name.strip() for name in text.split(",") if name.strip())


@dataclass(frozen=True)
class MemoryPolicy:
    """When ``process_test`` streams, chunks or isolates a build, keyed on the largest raw file.

    ``stream_min_mib``: a test whose largest raw file is at least this big goes
    through ``build_cellpy_file`` even when it is a single file without an
    ingest mode (``None`` = only multi-file / cell-level ingests stream).
    ``isolate_min_mib``: at least this big, the streamed build runs in a
    spawned child process (``None`` = never). The child returns its memory
    when it exits and an out-of-memory kill fails only that test; it does not
    lower the peak of loading one big file. ``rss_factor``: peak RSS estimate
    as a multiple of the largest raw file.

    ``chunk_rows`` / ``chunk_min_mib`` (``pec_csv`` only): at or above
    ``chunk_min_mib`` the streamed build or append reads each raw file
    ``chunk_rows`` rows at a time (jepegit/cellpy#1240), so peak memory follows
    ``chunk_rows`` instead of the file; this implies streaming. ``None`` for
    either = never chunk. ``passthrough_columns`` (``pec_csv`` only): ``None``
    keeps every column of the export in the raw frame, ``()`` only cellpy's
    core columns, else core plus these. Steps, summary and check-up readings
    use only core columns. Keep it the same between a build and its appends.
    """

    stream_min_mib: float | None = DEFAULT_STREAM_MIN_MIB
    isolate_min_mib: float | None = None
    rss_factor: float = DEFAULT_RSS_FACTOR
    chunk_rows: int | None = DEFAULT_CHUNK_ROWS
    chunk_min_mib: float | None = DEFAULT_CHUNK_MIN_MIB
    passthrough_columns: tuple[str, ...] | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> MemoryPolicy:
        """Read the ``CELLPY_CONNECTORS_*`` variables; unset keeps the default, ``off`` disables."""
        env = os.environ if environ is None else environ
        factor = _threshold(env.get(RSS_FACTOR_ENV_VAR), DEFAULT_RSS_FACTOR, RSS_FACTOR_ENV_VAR)
        return cls(
            stream_min_mib=_threshold(env.get(STREAM_MIN_MIB_ENV_VAR), DEFAULT_STREAM_MIN_MIB, STREAM_MIN_MIB_ENV_VAR),
            isolate_min_mib=_threshold(env.get(ISOLATE_MIN_MIB_ENV_VAR), None, ISOLATE_MIN_MIB_ENV_VAR),
            rss_factor=DEFAULT_RSS_FACTOR if factor is None else factor,
            chunk_rows=_rows(env.get(CHUNK_ROWS_ENV_VAR), DEFAULT_CHUNK_ROWS, CHUNK_ROWS_ENV_VAR),
            chunk_min_mib=_threshold(env.get(CHUNK_MIN_MIB_ENV_VAR), DEFAULT_CHUNK_MIN_MIB, CHUNK_MIN_MIB_ENV_VAR),
            passthrough_columns=_passthrough(env.get(PASSTHROUGH_ENV_VAR)),
        )

    def streams(self, largest_mib: float) -> bool:
        return self.stream_min_mib is not None and largest_mib >= self.stream_min_mib

    def isolates(self, largest_mib: float) -> bool:
        return self.isolate_min_mib is not None and largest_mib >= self.isolate_min_mib

    def chunks(self, loader: str | None, largest_mib: float) -> int | None:
        """``chunk_rows`` for this ingest, or ``None`` to read each raw file whole."""
        if loader != PEC_CSV or self.chunk_rows is None or self.chunk_min_mib is None:
            return None
        return self.chunk_rows if largest_mib >= self.chunk_min_mib else None

    def loader_kwargs(self, loader: str | None) -> dict[str, Any]:
        """Extra ``cellpy.get`` keywords for ``loader`` (``passthrough_columns`` for ``pec_csv``)."""
        if loader != PEC_CSV or self.passthrough_columns is None:
            return {}
        return {"passthrough_columns": list(self.passthrough_columns)}

    def peak_mib(self, largest_mib: float, chunk_rows: int | None = None, core_only: bool = False) -> float:
        whole = largest_mib * self.rss_factor
        if chunk_rows is None:
            return whole
        per_k_rows = _CHUNKED_RSS_MIB_PER_K_ROWS_CORE if core_only else _CHUNKED_RSS_MIB_PER_K_ROWS
        chunked = _CHUNKED_RSS_BASE_MIB + per_k_rows * chunk_rows / 1000 + _CHUNKED_RSS_PER_FILE_MIB * largest_mib
        return min(whole, chunked)


def run_in_child(fn: Callable[..., Any], *args, **kwargs) -> Any:
    """Run ``fn`` in a fresh spawned process; a child killed by the OS raises ``ProcessingError``."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool

    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        try:
            return pool.submit(fn, *args, **kwargs).result()
        except BrokenProcessPool as exc:
            raise ProcessingError(
                "the isolated cellpy build process died without a result (killed, often out of memory)."
            ) from exc
