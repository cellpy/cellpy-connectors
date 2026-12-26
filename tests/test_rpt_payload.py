"""RPT blocks with the cell's age (ife-bat/batbase#1514). cellpy's rpt code on a small fake cell."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cellpy_connectors.batbase.cli_process import echo_process_result, load_rpt_recipes_arg
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.cycle_times import CycleTimes
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from cellpy_connectors.processing.results import ProcessResult
from cellpy_connectors.processing.rpt import rpt_payload
from tests.batbase_fakes import FakeStreaming, _file, _row, every_file_has_rows

pd = pytest.importorskip("pandas")

C20 = {
    "name": "c20",
    "version": 1,
    "schema": 1,
    "rate_tolerance": 0.01,
    "temperature": None,
    "roles": [
        {
            "name": "capacity",
            "charge_rate": 0.05,
            "discharge_rate": 0.05,
            "variables": ["discharge_capacity", "charge_capacity"],
        }
    ],
}
DAY = 86400 * 10**9
FIRST = 20454 * DAY  # 2026-01-01


def _times():
    """The file starts on 1 January; one cycle of `_cell` ends each day after it."""
    ends = {(compact, cycle): FIRST + (5 * compact + cycle) * DAY for compact in (0, 1) for cycle in range(1, 6)}
    return CycleTimes(FIRST, ends)


TESTS = {10: ("smb://raw/T1.csv",), 11: ("smb://raw/T2.csv",)}


def _cell():
    """Two tests of five cycles each; cycles 1 and 5 are C/20, the rest 0.5C. EFC restarts per test."""
    rows, steps = [], []
    for compact in (0, 1):
        for cycle in range(1, 6):
            rate = 0.05 if cycle in (1, 5) else 0.5
            for number, kind in ((1, "charge"), (2, "discharge")):
                steps.append(
                    {"cycle_num": cycle, "step_num": number, "step_type": kind, "c_rate": rate, "test_id": compact}
                )
            rows.append(
                {
                    "cycle_num": cycle,
                    "test_id": compact,
                    "discharge_capacity": 5.0 - 0.1 * len(rows),
                    "charge_capacity": 5.1,
                    "equivalent_full_cycles": float(cycle),
                }
            )
    data = SimpleNamespace(
        summary=pd.DataFrame(rows),
        steps=pd.DataFrame(steps),
        raw_data_files=[
            SimpleNamespace(full_name="/raw/T1.csv", name="T1.csv"),
            SimpleNamespace(full_name="/raw/T2.csv", name="T2.csv"),
        ],
    )
    return SimpleNamespace(data=data, cellpy_units=SimpleNamespace(charge="mAh", resistance="ohm", voltage="V"))


def test_blocks_carry_the_cells_age_across_tests():
    pytest.importorskip("cellpy.utils.rpt")
    payload = rpt_payload(_cell(), [C20], readings_tests=TESTS, times=_times())
    assert payload["scope"] == "cell"
    assert payload["recipes"] == [{"name": "c20", "version": 1}]
    blocks = payload["blocks"]
    assert [(b["test"], b["cycle_end"], b["cell_cycle"], b["cell_efc"]) for b in blocks] == [
        (10, 1, 1, 1.0),
        (10, 5, 5, 5.0),
        (11, 1, 6, 6.0),  # EFC continues after the second test restarts at 1
        (11, 5, 10, 10.0),
    ]
    last = blocks[-1]
    assert last["seconds_from_start"] == 10 * 86400
    assert last["measured_at"] == "2026-01-11T00:00:00+00:00"
    assert blocks[0]["measured_at"] == "2026-01-02T00:00:00+00:00"
    # cellpy 2.2/2.3 leave values empty for a cycle_num summary; they come from the summary.
    assert last["values"] == [
        {"name": "capacity__discharge_capacity", "value": pytest.approx(4.1), "unit": "mAh"},
        {"name": "capacity__charge_capacity", "value": 5.1, "unit": "mAh"},
    ]


def test_capacity_units_are_the_summarys_raw_units():
    """Plain summary columns are in the file's raw units (PEC: Ah), not cellpy's output units (mAh)."""
    pytest.importorskip("cellpy.utils.rpt")
    cell = _cell()
    cell.data.raw_units = SimpleNamespace(charge="Ah", resistance="ohm", voltage="V")
    values = rpt_payload(cell, [C20], readings_tests=TESTS)["blocks"][-1]["values"]
    assert {v["unit"] for v in values} == {"Ah"}


def test_without_readings_tests_the_scope_is_one_test():
    pytest.importorskip("cellpy.utils.rpt")
    payload = rpt_payload(_cell(), [C20])
    assert payload["scope"] == "test"
    assert {b["test"] for b in payload["blocks"]} == {None}
    assert {(b["measured_at"], b["seconds_from_start"]) for b in payload["blocks"]} == {(None, None)}  # no times


def test_a_recipe_cellpy_refuses_is_a_processing_error():
    def refuse(cell, recipe):
        raise KeyError("temperature_mean")

    with pytest.raises(ProcessingError, match="RPT recipe c20 v1: KeyError"):
        rpt_payload(_cell(), [C20], values_fn=refuse, recipe_fn=dict)


def test_rpt_recipes_option_reads_a_file_or_inline_json(tmp_path):
    path = tmp_path / "recipes.json"
    path.write_text('{"10": [{"name": "c20"}]}')
    assert load_rpt_recipes_arg(str(path)) == {10: [{"name": "c20"}]}
    assert load_rpt_recipes_arg('{"7": []}') == {7: []}
    assert load_rpt_recipes_arg(None) == {}
    import typer

    with pytest.raises(typer.BadParameter):
        load_rpt_recipes_arg('["not", "a", "map"]')


class _RptClient:
    def __init__(self):
        self.posted = []

    def get(self, endpoint, **params):
        return _row(_file("smb://raw/T1.csv"))

    def post(self, endpoint, payload):
        self.posted.append((endpoint, payload))
        return {"created": len(payload.get("blocks") or payload.get("readings") or [])}


def test_process_posts_rpt_blocks_instead_of_readings(tmp_path):
    for name in ("T1.csv", "T2.csv"):
        (tmp_path / name).write_text("x")
    streaming = FakeStreaming()
    client = _RptClient()
    seen = []

    def hook(cell, readings_tests, path_map, times):
        seen.append((readings_tests, times))
        return {"scope": "cell", "recipes": [{"name": "c20", "version": 1}], "blocks": [{"block": 1}]}

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built=lambda path: "whole-cell",
            cycle_times=lambda path: _times(),
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(tmp_path / "cell.cellpy"),
            mode="create",
            manifest_uris=TESTS[10] + TESTS[11],
            readings_tests=TESTS,
        ),
        extract=lambda cell: pytest.fail("no check-up readings with RPT"),
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
        rpt=hook,
    )
    assert result.ok, result.error
    assert seen == [(TESTS, _times())]
    assert client.posted == [
        (
            "rpt-result/bulk",
            {"test": 10, "scope": "cell", "recipes": [{"name": "c20", "version": 1}], "blocks": [{"block": 1}]},
        )
    ]
    assert result.as_dict()["rpt"]["blocks"] == [{"block": 1}]
    assert [(c.test_id, c.ok, c.readings) for c in result.companion_results] == [(11, True, [])]


def _process_without_rpt(tmp_path, client, *, cell_level):
    """Run test 10 with an ``rpt`` hook that finds no block."""
    for name in ("T1.csv", "T2.csv"):
        (tmp_path / name).write_text("x")
    streaming = FakeStreaming()
    target = CellpyTargetSpec(
        target=str(tmp_path / "cell.cellpy"),
        mode="create",
        manifest_uris=TESTS[10] + TESTS[11],
        readings_tests=TESTS,
    )
    return process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            load=lambda paths, loader, **kw: SimpleNamespace(test=10, data=SimpleNamespace(raw=None)),
            build=streaming.build,
            append=streaming.append,
            open_built=lambda path: "whole-cell",
            open_built_slices=lambda path, tests, path_map: {t: SimpleNamespace(test=t) for t in tests},
            cycle_times=lambda path: _times(),
            stamp=lambda p, m, **kw: None,
            has_rows=every_file_has_rows,
        ),
        10,
        target=target if cell_level else None,
        extract=lambda piece: [
            SimpleNamespace(name="capacity", value=float(piece.test), unit="Ah", cycle=1, note="")
        ],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
        rpt=lambda cell, readings_tests, path_map, times: {
            "scope": "cell" if readings_tests else "test",
            "recipes": [{"name": "c20", "version": 1}],
            "blocks": [],
        },
    )


@pytest.mark.parametrize(("cell_level", "tests"), [(True, [10, 11]), (False, [10])])
def test_checkup_readings_are_posted_when_no_rpt_is_found(tmp_path, cell_level, tests):
    client = _RptClient()
    result = _process_without_rpt(tmp_path, client, cell_level=cell_level)
    items = [result, *result.companion_results]
    assert all(item.ok for item in items), [item.error for item in items]
    assert [item.test_id for item in items] == tests
    # The empty RPT post comes first: it removes old RPT rows, and an older BatBase
    # deletes the check-up readings on it.
    assert [endpoint for endpoint, _ in client.posted] == ["rpt-result/bulk"] + ["test-observation/bulk"] * len(tests)
    assert client.posted[0][1]["blocks"] == []
    posted = [reading for _, payload in client.posted[1:] for reading in payload["readings"]]
    assert [(r["experiment"], r["value"]) for r in posted] == [(t, float(t)) for t in tests]


def test_no_readings_are_posted_when_the_rpt_post_fails(tmp_path):
    class Refusing(_RptClient):
        def post(self, endpoint, payload):
            super().post(endpoint, payload)
            raise RuntimeError("refused")

    client = Refusing()
    result = _process_without_rpt(tmp_path, client, cell_level=True)
    assert result.error == "RuntimeError: refused"
    assert [c.error for c in result.companion_results] == ["Not posted: the RPT post of test 10 failed."]
    assert [endpoint for endpoint, _ in client.posted] == ["rpt-result/bulk"]


def test_the_output_line_says_when_no_rpt_was_found(capsys):
    recipes = {"scope": "test", "recipes": [], "blocks": []}
    reading = {"name": "capacity", "value": 4.8, "unit": "Ah"}
    echo_process_result(ProcessResult(test_id=10, readings=[reading], rpt=recipes), as_json=False, dry_run=False)
    assert capsys.readouterr().out == "test 10: no RPT found, posted capacity=4.8 Ah\n"
