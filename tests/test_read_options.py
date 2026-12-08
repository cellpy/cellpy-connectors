"""`processing/read_options.py` parsers: every result and message, word for word (#74).

The ``read`` command shows these messages as usage errors (exit 2); they are
pinned before #74 simplified the parsers.
"""

from __future__ import annotations

import pytest

from cellpy_connectors.processing.read_options import (
    DEFAULT_SERIES,
    known_series,
    parse_columns,
    parse_cycles,
    parse_files_columns,
    parse_series,
)

# -- --series -------------------------------------------------------------------


def test_series_default_and_order() -> None:
    assert parse_series(None, what="summary") == DEFAULT_SERIES
    assert parse_series("", what="summary") == DEFAULT_SERIES
    assert parse_series(" coulombic_efficiency , cycle,coulombic_efficiency,", what="summary") == (
        "cycle",
        "coulombic_efficiency",
    ), "cycle first, blanks dropped, duplicates once"


def test_series_without_summary() -> None:
    assert parse_series(None, what="steps") is None
    assert parse_series("", what="meta") is None
    with pytest.raises(ValueError) as caught:
        parse_series("cycle", what="steps")
    assert str(caught.value) == "--series is only valid with --what summary, not steps"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (" , ,", f"--series is empty; known names: {known_series()}"),
        ("cycle,volts,amps", f"unknown series volts, amps; known names: {known_series()}"),
    ],
)
def test_series_errors(text: str, message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_series(text, what="summary")
    assert str(caught.value) == message


# -- --columns ------------------------------------------------------------------


def test_columns() -> None:
    assert parse_columns(None) is None
    assert parse_columns("") is None
    assert parse_columns(" a, b ,,a") == ("a", "b", "a"), "blanks dropped, duplicates kept"
    with pytest.raises(ValueError) as caught:
        parse_columns(" , ")
    assert str(caught.value) == "--columns is empty"


def test_files_columns() -> None:
    assert parse_files_columns(None) is None
    assert parse_files_columns(" cycle, discharge_capacity ,cycle,Voltage(V)") == (
        "cycle",
        "discharge_capacity",
        "Voltage(V)",
    ), "duplicates once"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "--columns is empty"),
        ("a,,b", "--columns is empty"),
        ("a, ", "--columns is empty"),
        (",".join(f"c{i}" for i in range(41)), "--columns accepts at most 40 names"),
        ("ok,bad name,worse;name", "bad --columns name 'bad name'"),
        ("x" * 81, f"bad --columns name {'x' * 81!r}"),
    ],
)
def test_files_columns_errors(text: str, message: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_files_columns(text)
    assert str(caught.value) == message


def test_files_columns_accepts_forty() -> None:
    names = tuple(f"c{i}" for i in range(40))
    assert parse_files_columns(",".join(names)) == names


# -- --cycles -------------------------------------------------------------------


def test_cycles_none_keeps_every_cycle() -> None:
    assert parse_cycles(None) is None


def test_cycles_ranges() -> None:
    wanted = parse_cycles(" 1-3, 7 ,10-")
    assert wanted is not None
    assert [cycle for cycle in range(0, 13) if wanted(cycle)] == [1, 2, 3, 7, 10, 11, 12]
    single = parse_cycles("0")
    assert single is not None and single(0) and not single(1)


@pytest.mark.parametrize("spec", ["", "1,,2", "1, ", "x", "4-2", "-5", "1-x", "1-2-3", "5--"])
def test_cycles_errors(spec: str) -> None:
    with pytest.raises(ValueError) as caught:
        parse_cycles(spec)
    assert str(caught.value) == f"bad --cycles {spec!r}; expected 1-10,20,50-"
