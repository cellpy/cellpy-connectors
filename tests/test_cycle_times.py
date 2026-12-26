"""When each cycle ended, from raw rows in memory and from a ``.cellpy`` file."""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy_connectors.processing import cycle_times
from cellpy_connectors.processing.cycle_times import CycleTimes, default_cycle_times, raw_cycle_times

pd = pytest.importorskip("pandas")

PEC_DIR = Path(__file__).parent / "data" / "pec_multiple_tests"
SECOND = 10**9


def _raw(**changes):
    rows = {
        "test_id": [0, 0, 0, 1, 1],
        "cycle_num": [1, 1, 2, 1, 1],
        "epoch_time_utc": [100 * SECOND, 110 * SECOND, 130 * SECOND, 90 * SECOND, 95 * SECOND],
    }
    return pd.DataFrame({**rows, **changes})


def test_a_cycle_ends_at_its_last_row_and_the_file_starts_at_the_earliest():
    times = raw_cycle_times(_raw())
    # The second test was measured first (files are merged in name order).
    assert times == CycleTimes(90 * SECOND, {(0, 1): 110 * SECOND, (0, 2): 130 * SECOND, (1, 1): 95 * SECOND})
    assert times.end(0, 2) == ("1970-01-01T00:02:10+00:00", 40.0)
    assert times.end(0, 3) == (None, None)
    assert times.end(0, None) == (None, None)


def test_missing_times_are_left_out():
    times = raw_cycle_times(_raw(epoch_time_utc=[0, None, 130 * SECOND, None, None]))
    assert times == CycleTimes(130 * SECOND, {(0, 2): 130 * SECOND})


def test_raw_rows_without_clock_time_or_test_id():
    assert raw_cycle_times(_raw().drop(columns="epoch_time_utc")) == CycleTimes()
    assert raw_cycle_times(None) == CycleTimes()
    one_test = raw_cycle_times(_raw().drop(columns="test_id"))
    assert one_test.end(None, 2) == ("1970-01-01T00:02:10+00:00", 40.0)


def test_a_file_gives_the_same_times_as_its_raw_rows(tmp_path, monkeypatch):
    cellpy = pytest.importorskip("cellpy")
    streaming = pytest.importorskip("cellpy.readers.streaming")
    raws = [PEC_DIR / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
    path = streaming.build_cellpy_file(raws, tmp_path / "cell.cellpy", mode="campaign", instrument="pec_csv")

    monkeypatch.setattr(cycle_times, "_BATCH_ROWS", 100)  # cycles are split over batches
    times = default_cycle_times(path)

    raw = cellpy.get(str(path)).data.raw
    assert times == raw_cycle_times(raw)
    assert {test_id for test_id, _cycle in times.ends} == {0, 1, 2}
    last = raw.iloc[-1]
    assert times.end(2, int(last["cycle_num"]))[0] == last["date_time"].isoformat() + "+00:00"
