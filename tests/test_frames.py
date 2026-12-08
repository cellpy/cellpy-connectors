"""`processing/frames.py`: the values that go into `read` JSON, and the frame / cell helpers (#73).

Each row says, for one kind of value, exactly what JSON comes out. The checks
are type-exact: ``True`` must not pass as ``1.0``.
"""

from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal
from types import SimpleNamespace

import pytest

from cellpy_connectors.processing.frames import (
    cell_unit,
    column_values,
    cycle_numbers,
    cycle_source,
    has_column,
    is_missing,
    json_scalar,
    positive_attr,
)


def _same(got: object, expected: object) -> bool:
    return type(got) is type(expected) and got == expected


class _Unequal:
    """An object whose comparison raises, like some exotic cellpy values."""

    def __ne__(self, other: object) -> bool:
        raise TypeError("cannot compare")

    def __repr__(self) -> str:
        return "Unequal"


# -- json_scalar: Python values -------------------------------------------------

PYTHON = [
    (None, None),
    (True, True),
    (False, False),
    (3, 3),
    (1.5, 1.5),
    (float("nan"), None),
    (float("inf"), None),
    (float("-inf"), None),
    ("text", "text"),
    (dt.date(2026, 1, 2), "2026-01-02"),
    (dt.datetime(2026, 1, 2, 3, 4, 5), "2026-01-02T03:04:05"),
    (dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC), "2026-01-02T03:04:05Z"),
    (dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone(dt.timedelta(hours=1))), "2026-01-02T03:04:05+01:00"),
    (Decimal("1.5"), 1.5),
    (Decimal("3"), 3.0),  # a Decimal is a number, not an int type: stays a float
    (Decimal("NaN"), None),
    (1 + 2j, "(1+2j)"),  # not a JSON number: its text
    (b"ab", "b'ab'"),  # pinned as is; no output carries bytes today
]


@pytest.mark.parametrize(("value", "expected"), PYTHON, ids=[repr(v) for v, _ in PYTHON])
def test_json_scalar_python_values(value: object, expected: object) -> None:
    assert _same(json_scalar(value), expected)


def test_json_scalar_falls_back_to_text() -> None:
    class Thing:
        def __str__(self) -> str:
            return "thing"

    assert _same(json_scalar(Thing()), "thing")


# -- json_scalar: numpy and pandas values ---------------------------------------


def _numpy_rows() -> list[tuple[str, object, object]]:
    np = pytest.importorskip("numpy")
    return [
        ("int64", np.int64(3), 3),
        ("int32", np.int32(-3), -3),
        ("uint8", np.uint8(3), 3),
        ("uint64", np.uint64(2**40), 2**40),
        ("float64", np.float64(1.5), 1.5),
        ("float32", np.float32(1.5), 1.5),
        ("float32 nan", np.float32("nan"), None),
        ("float64 inf", np.float64("inf"), None),
        ("float32 -inf", np.float32("-inf"), None),
        ("bool true", np.bool_(True), True),
        ("bool false", np.bool_(False), False),
        ("str", np.str_("x"), "x"),
        ("datetime64", np.datetime64("2026-01-02T03:04:05"), "2026-01-02T03:04:05"),
        ("datetime64 NaT", np.datetime64("NaT", "s"), None),
        ("timedelta64", np.timedelta64(90, "s"), "90 seconds"),  # pinned: inconsistent with pandas, see #73
    ]


def _pandas_rows() -> list[tuple[str, object, object]]:
    pd = pytest.importorskip("pandas")
    return [
        ("Timestamp naive", pd.Timestamp("2026-01-02 03:04:05"), "2026-01-02T03:04:05"),
        ("Timestamp UTC", pd.Timestamp("2026-01-02 03:04:05", tz="UTC"), "2026-01-02T03:04:05Z"),
        ("Timestamp Oslo", pd.Timestamp("2026-01-02 03:04:05", tz="Europe/Oslo"), "2026-01-02T03:04:05+01:00"),
        ("NaT", pd.NaT, None),
        ("NA", pd.NA, None),
        ("Timedelta", pd.Timedelta(seconds=90), "P0DT0H1M30S"),  # pinned, see #73
    ]


@pytest.mark.parametrize("row", range(15))
def test_json_scalar_numpy_values(row: int) -> None:
    name, value, expected = _numpy_rows()[row]
    got = json_scalar(value)
    assert _same(got, expected), f"{name}: {got!r} ({type(got).__name__})"


@pytest.mark.parametrize("row", range(6))
def test_json_scalar_pandas_values(row: int) -> None:
    name, value, expected = _pandas_rows()[row]
    got = json_scalar(value)
    assert _same(got, expected), f"{name}: {got!r} ({type(got).__name__})"


def test_json_scalar_reads_values_from_a_frame() -> None:
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame(
        {
            "flag": [True, False],
            "count": pd.array([1, None], dtype="UInt8"),
            "ok": pd.array([True, None], dtype="boolean"),
        }
    )
    assert column_values(frame, "flag") == [True, False]
    assert [type(v) for v in column_values(frame, "flag")] == [bool, bool]
    assert column_values(frame, "count") == [1, None]
    assert column_values(frame, "ok") == [True, None]


# -- is_missing -----------------------------------------------------------------


def test_is_missing() -> None:
    assert is_missing(None)
    assert is_missing(float("nan"))
    assert not is_missing(0)
    assert not is_missing("")
    assert not is_missing(_Unequal())  # a comparison that raises: not missing


def test_is_missing_pandas() -> None:
    pd = pytest.importorskip("pandas")
    assert is_missing(pd.NaT)
    assert is_missing(pd.NA)
    assert not is_missing(pd.Timestamp("2026-01-02"))


# -- columns and cycles ---------------------------------------------------------


class _Frame:
    """The `FrameLike` parts the helpers use: columns, index, item access."""

    def __init__(self, columns: dict[str, list[object]], index: list[object] | None = None) -> None:
        self._columns = columns
        self.columns = list(columns)
        self.index = index

    def __getitem__(self, name: str) -> list[object]:
        return self._columns[name]


def test_has_column() -> None:
    assert has_column(_Frame({"a": [1]}), "a")
    assert not has_column(_Frame({"a": [1]}), "b")
    assert not has_column(None, "a")


def test_summary_cycles_prefer_cycle_num_then_index_column_then_cycle() -> None:
    frame = _Frame({"cycle": [9], "cycle_index": [8], "cycle_num": [1]}, index=[0])
    assert cycle_numbers(frame, "summary") == [1]
    assert cycle_source(frame, "summary") == "cycle_num"
    older = _Frame({"cycle": [9], "cycle_index": [8]}, index=[0])
    assert cycle_source(older, "summary") == "cycle_index"


def test_step_cycles_prefer_cycle() -> None:
    frame = _Frame({"cycle_num": [1], "cycle": [2]}, index=[0])
    assert cycle_numbers(frame, "steps") == [2]
    assert cycle_source(frame, "steps") == "cycle"


def test_cycles_fall_back_to_the_index() -> None:
    frame = _Frame({"other": [5.0, 6.0]}, index=[1, 2])
    assert cycle_numbers(frame, "summary") == [1, 2]
    assert cycle_source(frame, "summary") == "index"
    assert cycle_numbers(_Frame({"other": [5.0]}), "summary") == []


# -- units and attributes of a cell ---------------------------------------------


def _cell(**units: str | None) -> SimpleNamespace:
    return SimpleNamespace(cellpy_units=SimpleNamespace(**units))


@pytest.mark.parametrize(
    ("kind", "expected"),
    [("charge", "mAh"), ("gravimetric", "mAh/g"), ("areal", "mAh/cm**2"), ("volumetric", None)],
)
def test_cell_unit(kind: str, expected: str | None) -> None:
    cell = _cell(charge="mAh", specific_gravimetric="g", specific_areal="cm**2")
    assert cell_unit(cell, kind) == expected


def test_cell_unit_without_units_or_specific() -> None:
    assert cell_unit(SimpleNamespace(), "charge") is None
    assert cell_unit(_cell(charge="mAh"), "gravimetric") is None
    assert cell_unit(_cell(charge=None, specific_areal="cm**2"), "areal") is None


def test_positive_attr() -> None:
    assert positive_attr(SimpleNamespace(mass=1.5), "mass")
    assert not positive_attr(SimpleNamespace(mass=0), "mass")
    assert positive_attr(SimpleNamespace(data=SimpleNamespace(mass=2.0)), "mass"), "found on cell.data"
    assert positive_attr(SimpleNamespace(mass=None, nom_cap=3.0), "mass", "nom_cap"), "the next name is tried"
    assert positive_attr(SimpleNamespace(mass=math.nan, data=SimpleNamespace(mass=1.0)), "mass"), "NaN is skipped"
    assert not positive_attr(SimpleNamespace(mass="heavy"), "mass"), "not a number"
    assert not positive_attr(SimpleNamespace(), "mass")


def test_positive_attr_skips_pandas_na() -> None:
    pd = pytest.importorskip("pandas")
    assert positive_attr(SimpleNamespace(mass=pd.NA, data=SimpleNamespace(mass=1.0)), "mass")
