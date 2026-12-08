"""Reading-name rule validation: every error message, word for word (#43).

BatBase shows these messages to the user who set up the rules, so they are
pinned here before validation moved from dict checks into `ReadingRule`.
"""

from __future__ import annotations

import json

import pytest

from cellpy_connectors.batbase.reading_names import parse_reading_names_json
from cellpy_connectors.processing.readings import ReadingNamesError

pytest.importorskip("cellpy.utils.rate_token")


def _rule(**fields):
    return {"reading": "capacity", "name": "capacity_x", **fields}


@pytest.mark.parametrize(
    ("rules", "message"),
    [
        ("x", "test 5: rules must be a list"),
        ([1], "test 5 rule 1: must be an object"),
        ([_rule(cycles="1", colour="red", size=2)], "test 5 rule 1: unknown keys colour, size"),
        ([_rule(cycles="1", reading="")], "test 5 rule 1: 'reading' must be a non-empty string"),
        ([{"reading": "capacity", "cycles": "1"}], "test 5 rule 1: 'name' must be a non-empty string"),
        ([_rule(cycles="1", step=2)], "test 5 rule 1: give either 'cycles' or 'step', not both"),
        ([_rule()], "test 5 rule 1: give 'cycles', 'step', or 'rate'"),
        ([_rule(cycles="x")], "Invalid cycles selector: 'x'"),
        ([_rule(cycles=3)], "Invalid cycles selector: 3"),
        ([_rule(cycles="4-2")], "Invalid cycles range: '4-2'"),
        ([_rule(step=0)], "test 5 rule 1: 'step' must be a step number from 1"),
        ([_rule(step=True)], "test 5 rule 1: 'step' must be a step number from 1"),
        ([_rule(rate="fast")], "test 5 rule 1: 'rate' must be a reduced token such as c4, 1c or 3c4"),
        ([_rule(cycles="1", rate_tolerance=0.1)], "test 5 rule 1: 'rate_tolerance' needs a 'rate'"),
        ([_rule(rate="c4", rate_tolerance="x")], "test 5 rule 1: 'rate_tolerance' must be a number"),
        ([_rule(rate="c4", rate_tolerance=True)], "test 5 rule 1: 'rate_tolerance' must be a number"),
        ([_rule(rate="c4", rate_tolerance=0)], "test 5 rule 1: 'rate_tolerance' must be greater than 0"),
        ([_rule(cycles="1"), _rule()], "test 5 rule 2: give 'cycles', 'step', or 'rate'"),
        (
            [{"reading": "ocv", "name": "ocv_x", "rate": "c4"}],
            "test 5 rule 1: a rate only applies to capacity or charge_capacity (cellpy rates only capacities)",
        ),
        (
            [{"reading": "dc_resistance", "name": "dc_resistance_c4"}],
            "test 5 rule 1: a rate only applies to capacity or charge_capacity (cellpy rates only capacities)",
        ),
    ],
)
def test_bad_rules_name_the_problem(rules, message):
    with pytest.raises(ReadingNamesError) as caught:
        parse_reading_names_json(json.dumps({"5": rules}))
    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{nope", "reading-names JSON is invalid: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        ("[]", "reading-names JSON must be an object of test id → rules"),
        ('{"seven": []}', "reading-names key 'seven' is not an integer test id"),
    ],
)
def test_bad_json_names_the_problem(text, message):
    with pytest.raises(ReadingNamesError) as caught:
        parse_reading_names_json(text)
    assert str(caught.value) == message


def test_rated_name_alone_and_tolerance_with_a_rated_name_are_accepted():
    parsed = parse_reading_names_json(
        json.dumps({"5": [_rule(name="capacity_c4"), _rule(name="capacity_c20", rate_tolerance=0.1), _rule(step=3)]})
    )
    assert parsed.rules_for(5) is not None and len(parsed.rules_for(5)) == 3


def test_rated_rules_for_capacities_and_cycle_rules_for_anything_are_accepted():
    rules = parse_reading_names_json(
        json.dumps(
            {
                "5": [
                    {"reading": "charge_capacity", "name": "charge_capacity_c4"},
                    {"reading": "ocv", "name": "ocv_c4", "cycles": "3"},
                    {"reading": "dc_resistance", "name": "ir_rpt", "step": 2, "rate": "c4"},
                ]
            }
        )
    )
    assert [rule.name for rule in rules.by_test[5]] == ["charge_capacity_c4", "ocv_c4", "ir_rpt"]


@pytest.mark.parametrize("text", ["capacity_c4,ocv_c4", "dc_resistance_1c"])
def test_name_list_refuses_rated_names_cellpy_never_rates(text):
    from cellpy_connectors.batbase.reading_names import parse_reading_name_list

    bad = next(name for name in text.split(",") if not name.startswith("capacity"))
    with pytest.raises(ReadingNamesError) as caught:
        parse_reading_name_list(text)
    assert str(caught.value) == (
        f"Not a rated reading name: {bad!r}; a rate only applies to capacity or charge_capacity "
        "(cellpy rates only capacities)"
    )
