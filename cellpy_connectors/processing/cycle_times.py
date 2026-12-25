"""When each cycle ended, from the raw rows (#122).

cellpy's summary has no clock time, only seconds since the test started. The
raw rows do: ``epoch_time_utc``, nanoseconds since 1970, which cellpy fills for
every tester. A tester that writes its time without a zone (PEC, Arbin) is read
as UTC by cellpy, and BatBase does the same with test start times, so the two
stay comparable.

A streamed ``.cellpy`` file is opened without its raw rows because they can be
gigabytes. `default_cycle_times` reads just three columns of them, a batch at a
time.
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TEST, CYCLE, TIME = "test_id", "cycle_num", "epoch_time_utc"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_BATCH_ROWS = 1 << 20


@dataclass(frozen=True)
class CycleTimes:
    """The first clock time of a file and the last one of each cycle, in ns since 1970."""

    start: int | None = None
    ends: dict[tuple[int, int], int] = field(default_factory=dict)  # {(cellpy test_id, cycle): ns}

    def end(self, test_id: int | None, cycle: int | None) -> tuple[str | None, float | None]:
        """``(ISO time in UTC, seconds since the file's first row)`` of a cycle's last row, or Nones."""
        ended = self.ends.get((test_id or 0, cycle)) if cycle is not None else None
        if ended is None or self.start is None:
            return None, None
        return (_EPOCH + timedelta(microseconds=ended // 1000)).isoformat(), (ended - self.start) / 1e9


def raw_cycle_times(raw: Any) -> CycleTimes:  # noqa: ANN401 - a pandas DataFrame
    """`CycleTimes` of raw rows in memory; empty when they have no clock time."""
    return _collect([raw])


def default_cycle_times(path: Path) -> CycleTimes:
    """`CycleTimes` of a ``.cellpy`` file, without loading its raw rows."""
    import pyarrow.parquet as pq
    from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

    with zipfile.ZipFile(path) as archive, archive.open(V9_RAW_PARQUET) as handle:
        parquet = pq.ParquetFile(handle)
        columns = [name for name in (TEST, CYCLE, TIME) if name in parquet.schema_arrow.names]
        batches = parquet.iter_batches(batch_size=_BATCH_ROWS, columns=columns)
        return _collect(batch.to_pandas() for batch in batches)


def _collect(frames: Iterable[Any]) -> CycleTimes:
    start: int | None = None
    ends: dict[tuple[int, int], int] = {}
    for frame in frames:
        if frame is None or not {CYCLE, TIME} <= set(frame.columns):
            continue
        rows = frame[[CYCLE, TIME]].copy()
        rows[TEST] = frame[TEST] if TEST in frame.columns else 0
        rows = rows.dropna()
        rows = rows[rows[TIME] > 0]  # a missing time can be stored as 0
        if rows.empty:
            continue
        first = int(rows[TIME].min())
        start = first if start is None else min(start, first)
        for (test_id, cycle), last in rows.groupby([TEST, CYCLE], sort=False)[TIME].max().items():
            key = (int(test_id), int(cycle))
            ends[key] = max(ends.get(key, 0), int(last))
    return CycleTimes(start, ends)
