"""`extract_checkup_readings` with a fake ``checkup_readings`` (#74). No cellpy data files.

The fake records each call's keywords and returns canned readings, so every
path is covered without the Test13311 fixture: no rules, cycle rules (cycles /
step), rated rules and names, dedupe and order. Written before #74's refactor,
so they pin today's behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from cellpy_connectors.processing import readings
from cellpy_connectors.processing.readings import (
    ReadingNamesError,
    ReadingOptions,
    ReadingRule,
    extract_checkup_readings,
)

pytest.importorskip("cellpy.utils.rate_token")


@dataclass(frozen=True)
class R:
    """A reading as ``checkup_readings`` returns it (cellpy's ``Reading`` fields)."""

    name: str
    value: float
    unit: str = "Ah"
    cycle: int | None = None
    note: str = ""


class FakeCheckup:
    """``checkup_readings``: answers by the call's ``cycle`` / ``rates``, records the keywords."""

    def __init__(self, by_cycle: dict[int | None, list[R]] | None = None, rated: list[R] | None = None) -> None:
        self.by_cycle = by_cycle or {}
        self.rated = rated or []
        self.calls: list[dict[str, Any]] = []

    def __call__(self, cell: object, **kwargs: Any) -> list[R]:
        self.calls.append(kwargs)
        if "rates" in kwargs:
            return list(self.rated)
        return list(self.by_cycle.get(kwargs.get("cycle"), []))


DEFAULT = [R("capacity", 50.0, cycle=9), R("dc_resistance", 2.0, "mOhm", 9), R("ocv", 3.6, "V", 9)]


@pytest.fixture
def checkup(monkeypatch: pytest.MonkeyPatch) -> FakeCheckup:
    fake = FakeCheckup({None: DEFAULT})
    monkeypatch.setattr(readings, "_import_checkup", lambda: fake)
    return fake


def _names(found: list[Any]) -> list[tuple[str, float, int | None]]:
    return [(r.name, r.value, r.cycle) for r in found]


# -- no rules -------------------------------------------------------------------


def test_no_rules_is_one_plain_call(checkup: FakeCheckup) -> None:
    assert extract_checkup_readings("cell") == DEFAULT
    assert checkup.calls == [{}]


def test_options_are_passed_through(checkup: FakeCheckup) -> None:
    options = ReadingOptions(cycle_policy="last_complete", rate_tolerance=0.2, balance_tolerance=0.1)
    extract_checkup_readings("cell", options=options)
    assert checkup.calls == [{"cycle_policy": "last_complete", "rate_tolerance": 0.2, "balance_tolerance": 0.1}]


# -- cycle rules ----------------------------------------------------------------


def test_cycles_rule_uses_the_last_cycle_and_drops_cycle_policy(checkup: FakeCheckup) -> None:
    checkup.by_cycle[10] = [R("capacity", 48.0, cycle=10), R("ocv", 3.5, "V", 10)]
    rule = ReadingRule(reading="capacity", name="capacity_rpt", cycles="2-4,10")

    found = extract_checkup_readings("cell", rules=[rule], options=ReadingOptions(cycle_policy="last", rate_tolerance=0.2))

    assert checkup.calls == [{"cycle": 10, "rate_tolerance": 0.2}, {"cycle_policy": "last", "rate_tolerance": 0.2}]
    # The named capacity replaces the default one; ocv / dc_resistance come from the default call.
    # A name without a rate token sorts after the known bases (`_one_per_name`).
    assert _names(found) == [("dc_resistance", 2.0, 9), ("ocv", 3.6, 9), ("capacity_rpt", 48.0, 10)]


def test_a_non_capacity_cycle_rule_keeps_the_default_capacity(checkup: FakeCheckup) -> None:
    checkup.by_cycle[3] = [R("ocv", 3.4, "V", 3)]
    found = extract_checkup_readings("cell", rules=[ReadingRule(reading="ocv", name="ocv_rest", cycles="3")])
    assert _names(found) == [("capacity", 50.0, 9), ("dc_resistance", 2.0, 9), ("ocv", 3.6, 9), ("ocv_rest", 3.4, 3)]


def _cell_with_steps(columns: dict[str, list[int]]) -> SimpleNamespace:
    pd = pytest.importorskip("pandas")
    return SimpleNamespace(data=SimpleNamespace(steps=pd.DataFrame(columns)))


@pytest.mark.parametrize("step_column", ["step", "step_num"])
def test_step_rule_takes_the_cycle_of_the_steps_last_row(checkup: FakeCheckup, step_column: str) -> None:
    cell = _cell_with_steps({step_column: [5, 7, 5], "cycle_num": [1, 2, 4]})
    checkup.by_cycle[4] = [R("capacity", 47.0, cycle=4)]

    found = extract_checkup_readings(cell, rules=[ReadingRule(reading="capacity", name="capacity_s5", step=5)])

    assert checkup.calls[0] == {"cycle": 4}
    assert ("capacity_s5", 47.0, 4) in _names(found)


@pytest.mark.parametrize(
    "steps",
    [
        {"step": [1], "cycle_num": [1]},  # no row for step 5
        {"other": [5], "cycle_num": [1]},  # no step column
        {"step": [5]},  # no cycle_num
        {},  # empty
    ],
)
def test_step_rule_without_a_matching_step_is_skipped(checkup: FakeCheckup, steps: dict[str, list[int]]) -> None:
    found = extract_checkup_readings(
        _cell_with_steps(steps), rules=[ReadingRule(reading="capacity", name="capacity_s5", step=5)]
    )
    assert checkup.calls == [{}]
    assert found == DEFAULT


def test_step_rule_on_a_cell_without_steps_is_skipped(checkup: FakeCheckup) -> None:
    found = extract_checkup_readings("cell", rules=[ReadingRule(reading="capacity", name="capacity_s5", step=5)])
    assert found == DEFAULT


# -- rated rules and names --------------------------------------------------------


def test_rated_rules_share_one_rates_call_and_are_renamed(checkup: FakeCheckup) -> None:
    checkup.rated = [
        R("capacity_c4", 60.0, cycle=3),
        R("charge_capacity_c4", 61.0, cycle=3),  # not asked for: dropped
        R("capacity_c20", 64.0, cycle=5),
        R("ocv", 3.6, "V", 9),
        R("dc_resistance", 2.0, "mOhm", 9),
    ]
    rules = [
        ReadingRule(reading="capacity", name="cap_quarter", rate="c4"),
        ReadingRule(reading="capacity", name="cap_quarter_again", rate="1c4", rate_tolerance=0.3),
    ]

    found = extract_checkup_readings("cell", rules=rules, names=["capacity_c20"], options=ReadingOptions(cycle_policy="x"))

    assert checkup.calls == [
        {"rates": [{"rate": "c4", "rate_tolerance": 0.3}, {"rate": "c20"}], "cycle_policy": "x"},
    ]
    # Both rules map to (capacity, c4): the last rule's name wins; it has no rate token, so it sorts last.
    assert _names(found) == [("capacity_c20", 64.0, 5), ("dc_resistance", 2.0, 9), ("ocv", 3.6, 9), ("cap_quarter_again", 60.0, 3)]


def test_a_tolerance_is_not_replaced_by_a_later_rule_without_one(checkup: FakeCheckup) -> None:
    rules = [
        ReadingRule(reading="capacity", name="a", rate="c4", rate_tolerance=0.3),
        ReadingRule(reading="capacity", name="b", rate="c4"),
    ]
    extract_checkup_readings("cell", rules=rules)
    assert checkup.calls == [{"rates": [{"rate": "c4", "rate_tolerance": 0.3}]}]


def test_rated_name_rule_uses_its_token(checkup: FakeCheckup) -> None:
    checkup.rated = [R("capacity_c4", 60.0, cycle=3)]
    found = extract_checkup_readings("cell", rules=[ReadingRule(reading="capacity", name="capacity_c4")])
    assert checkup.calls == [{"rates": [{"rate": "c4"}]}]
    assert _names(found) == [("capacity_c4", 60.0, 3)]


def test_plain_capacity_is_dropped_in_either_order_when_a_capacity_is_asked(checkup: FakeCheckup) -> None:
    """#79: the result does not depend on where cellpy puts an unrated capacity (it omits it with rates=)."""
    rule = [ReadingRule(reading="capacity", name="capacity_c4")]
    for rated in (
        [R("capacity", 50.0, cycle=9), R("capacity_c4", 60.0, cycle=3)],
        [R("capacity_c4", 60.0, cycle=3), R("capacity", 50.0, cycle=9)],
    ):
        checkup.rated = rated
        assert _names(extract_checkup_readings("cell", rules=rule)) == [("capacity_c4", 60.0, 3)]


def test_plain_capacity_is_kept_when_no_capacity_is_asked(checkup: FakeCheckup) -> None:
    # Only reachable with a rule built directly: from_mapping rejects rated non-capacity rules (#79).
    checkup.rated = [R("capacity", 50.0, cycle=9), R("ocv", 3.6, "V", 9)]
    found = extract_checkup_readings("cell", rules=[ReadingRule(reading="ocv", name="ocv_x", rate="c4")])
    assert _names(found) == [("capacity", 50.0, 9), ("ocv", 3.6, 9)]


def test_a_cycle_rule_capacity_drops_the_plain_one_from_the_rates_call(checkup: FakeCheckup) -> None:
    checkup.by_cycle[2] = [R("capacity", 49.0, cycle=2)]
    checkup.rated = [R("capacity", 50.0, cycle=9), R("ocv", 3.6, "V", 9)]
    rules = [ReadingRule(reading="capacity", name="capacity_rpt", cycles="2"), ReadingRule(reading="ocv", name="ocv_c4", rate="c4")]

    found = extract_checkup_readings("cell", rules=rules)

    assert _names(found) == [("ocv", 3.6, 9), ("capacity_rpt", 49.0, 2)]


def test_rates_need_a_checkup_that_takes_them(monkeypatch: pytest.MonkeyPatch) -> None:
    def old_checkup(cell: object, cycle: int | None = None) -> list[R]:
        return []

    monkeypatch.setattr(readings, "_import_checkup", lambda: old_checkup)
    with pytest.raises(ReadingNamesError, match=r"Rated reading names need checkup_readings\(rates=…\)"):
        extract_checkup_readings("cell", names=["capacity_c4"])


def test_cycle_policy_needs_a_checkup_that_takes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def old_checkup(cell: object, cycle: int | None = None) -> list[R]:
        return []

    monkeypatch.setattr(readings, "_import_checkup", lambda: old_checkup)
    with pytest.raises(ReadingNamesError, match=r"cycle_policy needs checkup_readings\(cycle_policy=…\)"):
        extract_checkup_readings("cell", options=ReadingOptions(cycle_policy="last"))


def test_a_rule_built_without_a_selector_is_reported(checkup: FakeCheckup) -> None:
    rule = ReadingRule(reading="capacity", name="capacity_x")  # from_mapping would refuse it
    with pytest.raises(ReadingNamesError, match="Rule has no cycles, step, or rate"):
        extract_checkup_readings("cell", rules=[rule])


# -- dedupe and order -------------------------------------------------------------


def test_one_reading_per_name_last_wins_in_a_fixed_order(checkup: FakeCheckup) -> None:
    checkup.by_cycle[1] = [R("ocv", 3.1, "V", 1)]
    checkup.by_cycle[2] = [R("ocv", 3.2, "V", 2)]
    checkup.by_cycle[None] = [R("other", 1.0, "x", 9), R("charge_capacity", 51.0, cycle=9), R("capacity", 50.0, cycle=9)]
    rules = [ReadingRule(reading="ocv", name="ocv_x", cycles="1"), ReadingRule(reading="ocv", name="ocv_x", cycles="2")]

    found = extract_checkup_readings("cell", rules=rules)

    assert _names(found) == [("capacity", 50.0, 9), ("charge_capacity", 51.0, 9), ("ocv_x", 3.2, 2)]
