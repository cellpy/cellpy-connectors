"""Counter rules (#127): the capacity counter restarts at a named step, before anything is computed.

The data is a made-up 64 Ah cell. Cycle 2 of ``Test2.csv`` has a pulse loop
(steps 5 and 6, five times) before its full discharge (step 7), and the counter
is not reset, so its discharge capacity reads 80 Ah.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import typer

cellpy = pytest.importorskip("cellpy")
pytest.importorskip("cellpy.utils.counter_resets")
pytest.importorskip("cellpy.readers.streaming")

import pandas as pd  # noqa: E402

from cellpy_connectors.batbase.cli_process import load_counter_resets_arg  # noqa: E402
from cellpy_connectors.batbase.processing import BatBaseProcessingSource  # noqa: E402
from cellpy_connectors.processing.backend import DefaultCellpyBackend  # noqa: E402
from cellpy_connectors.processing.counter_resets import CounterRule, parse_counter_rules, reset_cell  # noqa: E402
from cellpy_connectors.processing.ingest import CellpyTargetSpec  # noqa: E402
from cellpy_connectors.processing.memory import MemoryPolicy  # noqa: E402
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test  # noqa: E402
from tests.batbase_fakes import FakeClient, _file, _row  # noqa: E402

SAMPLE = Path(__file__).parent / "data" / "pec_multiple_tests" / "Test25195.csv"
CAPACITY = 64.0  # Ah
DISCHARGE = 7
DATE = "%m/%d/%Y %H:%M:%S"


def _pec_csv(path: Path, test_no: int, looped: tuple[int, ...] = ()) -> Path:
    """Three cycles: charge 1, rest 2, (pulse 5 and rest 6, five times,) discharge 7, rest 8."""
    header = [f"Test:,{test_no}" if line.startswith("Test:,") else line for line in SAMPLE.read_text().splitlines()[:46]]
    start = datetime(2026, 1, 10, 9)
    rows, now = [], 0.0

    def clock(seconds: float) -> str:
        hours, rest = divmod(seconds, 3600)
        return f"{int(hours):02d}:{int(rest // 60):02d}:{rest % 60:06.3f}"

    for cycle in (1, 2, 3):
        steps = [(1, "Charge", 32.0, 2.0), (2, "Rest", 0.0, 0.5)]
        if cycle in looped:
            steps += [(5, "Discharge", -32.0, 0.1), (6, "Rest", 0.0, 0.1)] * 5
        steps += [(DISCHARGE, "Discharge", -32.0, 2.0), (8, "Rest", 0.0, 0.5)]
        charged = discharged = 0.0
        for step, name, current, hours in steps:
            for point in range(11):
                seconds = point * hours * 360
                added = abs(current) * hours * 100 if point else 0.0  # mAh
                charged += added if current > 0 else 0.0
                discharged += added if current < 0 else 0.0
                stamp = (start + timedelta(seconds=now + seconds)).strftime(DATE)
                row = [test_no, 1, "ACT4", "014", 1, "cell", step, name, cycle, clock(now + seconds), clock(0)]
                row += [seconds, clock(0), clock(0), stamp, start.strftime(DATE), 3.6, current]
                row += [round(charged, 4), round(discharged, 4), 0, 0, 30]
                rows.append(",".join(map(str, row)) + ",0,0,,,,,,,,,,25.0,,")
            now += hours * 3600 + 1
    path.write_text("\n".join(header + rows) + "\n")
    return path


@pytest.fixture
def raws(tmp_path) -> list[Path]:
    folder = tmp_path / "raw"
    folder.mkdir()
    return [_pec_csv(folder / "Test1.csv", 1), _pec_csv(folder / "Test2.csv", 2, looped=(2,))]


def _process(raws, target, rules, *, memory=None, **spec):
    test_ids = {1: raws[0], 2: raws[1]}
    return process_test(
        BatBaseProcessingSource(FakeClient({n: _row(_file(str(path))) for n, path in test_ids.items()})),
        DefaultCellpyBackend(),
        2,
        target=CellpyTargetSpec(target=str(target), **spec),
        settings=ProcessSettings(dry_run=False, memory=memory or MemoryPolicy()),
        counter_rules=rules,
    )


def _discharge(path: Path) -> list[float]:
    return cellpy.get(str(path)).data.summary["discharge_capacity"].round(6).tolist()


def _rules(path: Path, **rule) -> dict:
    return parse_counter_rules({str(path): [{"step": DISCHARGE, **rule}]})


def test_a_single_raw_file_is_corrected_before_its_readings(raws, tmp_path):
    target = tmp_path / "out.cellpy"
    plain = _process(raws, target, {})
    assert _discharge(target) == [64.0, 80.0, 64.0]
    assert "counter_resets" not in plain.as_dict()

    result = _process(raws, target, _rules(raws[1]))

    assert result.ok, result.error
    assert _discharge(target) == [64.0, 64.0, 64.0]
    assert result.as_dict()["counter_resets"] == [
        {
            "uris": [str(raws[1])],
            "changed": [
                {"cycle": 2, "column": "discharge_capacity", "before": pytest.approx(80), "after": pytest.approx(64)}
            ],
        }
    ]


@pytest.mark.parametrize("chunked", [False, True])
def test_a_cell_level_file_changes_only_the_named_test(raws, tmp_path, chunked):
    memory = MemoryPolicy(chunk_rows=50, chunk_min_mib=0.0) if chunked else None
    spec = {
        "mode": "rebuild",
        "manifest_uris": tuple(map(str, raws)),
        "readings_tests": {1: (str(raws[0]),), 2: (str(raws[1]),)},
    }
    plain, fixed = tmp_path / "plain.cellpy", tmp_path / "fixed.cellpy"
    assert _process(raws, plain, {}, memory=memory, **spec).ok
    result = _process(raws, fixed, _rules(raws[1]), memory=memory, **spec)
    assert result.ok, result.error

    assert _discharge(plain) == [64.0, 64.0, 64.0, 64.0, 80.0, 64.0]
    assert _discharge(fixed) == [64.0] * 6
    before, after = cellpy.get(str(plain)).data, cellpy.get(str(fixed)).data
    assert [f.name for f in after.raw_data_files] == [f.name for f in before.raw_data_files]
    assert len(after.raw) == len(before.raw)
    # The other test is the same in every column; so is the time axis of this one.
    pd.testing.assert_frame_equal(after.summary.iloc[:3], before.summary.iloc[:3])
    # Equivalent full cycles count per test, as in an uncorrected file.
    assert after.summary["equivalent_full_cycles"].tolist() == pytest.approx(
        [*before.summary["equivalent_full_cycles"].tolist()[:4], *before.summary["equivalent_full_cycles"].tolist()[:3][1:]]
    )
    assert list(tmp_path.glob("*corrected*")) == []


def test_two_files_of_one_test_are_corrected_as_one(raws, tmp_path):
    source = FakeClient({2: _row(_file(str(raws[0])), _file(str(raws[1]), order=1))})
    target = tmp_path / "out.cellpy"
    result = process_test(
        BatBaseProcessingSource(source),
        DefaultCellpyBackend(),
        2,
        target=CellpyTargetSpec(target=str(target)),
        settings=ProcessSettings(),
        counter_rules=_rules(raws[1]),
    )
    assert result.ok, result.error
    assert result.counter_resets[0]["uris"] == [str(raws[0]), str(raws[1])]
    assert max(_discharge(target)) == 64.0


def test_append_is_refused_when_the_cell_has_rules(raws, tmp_path):
    target = tmp_path / "out.cellpy"
    assert _process(raws, target, {}, mode="create", manifest_uris=(str(raws[0]),)).ok
    appended = {"mode": "append", "existing": str(target), "delta_uris": (str(raws[1]),)}
    for ruled in raws:  # the file already there, and the new one
        refused = _process(raws, target, _rules(ruled), **appended)
        assert refused.error == "ProcessingError: Test 2: counter resets need a rebuild, not an append."
    moved = _process(raws, target, {f"smb://moved/{raws[0].name}": (CounterRule(DISCHARGE),)}, **appended)
    assert not moved.ok  # not known to be another file
    other_cell = tmp_path / "other cell" / raws[0].name  # the same name, another file
    other_cell.parent.mkdir()
    other_cell.write_bytes(raws[0].read_bytes())
    assert _process(raws, target, _rules(other_cell), **appended).ok


def test_a_reset_that_leaves_the_totals_is_still_saved(tmp_path):
    from cellpy_connectors.processing.counter_resets import default_reset_file

    raw, path = _pec_csv(tmp_path / "Test3.csv", 3), tmp_path / "one.cellpy"
    DefaultCellpyBackend().build([raw], "pec_csv", path, "continuation")
    assert default_reset_file(path, [CounterRule(1)]) == []
    assert len(cellpy.get(str(path)).data.counter_resets) == 3


def test_a_file_without_the_step_is_left_alone(raws, tmp_path):
    result = _process(raws, tmp_path / "out.cellpy", _rules(raws[1], step=99))
    assert result.ok, result.error
    assert result.counter_resets == [{"uris": [str(raws[1])], "changed": []}]


@pytest.mark.parametrize(
    ("visit", "expected"),
    [("each", 64.0 + 3.2), ("last", 64.0 + 3.2), ("first", 80.0), (3, 64.0 + 3 * 3.2), (9, 80.0)],
)
def test_visit_picks_one_pass_of_a_repeated_step(raws, visit, expected):
    cell = cellpy.get(str(raws[1]), instrument="pec_csv")
    reset_cell(cell, [CounterRule(5, visit=visit)])
    assert cell.data.summary["discharge_capacity"].tolist()[1] == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[]", "raw file uri"),
        ('{"a": [{"visit": "each"}]}', "step is a whole number"),
        ('{"a": [{"step": true}]}', "step is a whole number"),
        ('{"a": [{"step": 1, "visit": 0}]}', "visit is"),
        ('{"a": [{"step": 1, "visit": true}]}', "visit is"),
        ('{"a": [{"step": 1, "columns": ["energy"]}]}', "columns is"),
        ('{"a": [{"step": 1, "cycle": 2}]}', "unknown rule keys: cycle"),
        ("{", "not readable"),
    ],
)
def test_a_bad_rule_is_a_usage_error(text, message):
    with pytest.raises(typer.BadParameter, match=message):
        load_counter_resets_arg(text)


def test_the_option_reads_a_file(tmp_path):
    path = tmp_path / "rules.json"
    path.write_text(json.dumps({"a": [{"step": 7}, {"step": 8, "visit": 2, "columns": ["charge"]}], "b": []}))
    assert load_counter_resets_arg(str(path)) == {"a": (CounterRule(7), CounterRule(8, 2, ("charge",)))}
    assert load_counter_resets_arg(None) == {}
