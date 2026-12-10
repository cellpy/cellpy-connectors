"""Options for reading a ``.cellpy`` file: series, columns, cycles, row cap.

Parsers for the ``read`` command's arguments and the summary vocabulary
(`DEFAULT_SERIES`, `SERIES_SOURCES`) that `read_cellpy` translates.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

# -- read -----------------------------------------------------------------

DEFAULT_SERIES = (
    "cycle",
    "discharge_capacity",
    "charge_capacity",
    "coulombic_efficiency",
    "capacity_retention",
)
SERIES_SOURCES = {
    "cycle": "cycle_index",
    "discharge_capacity": "discharge_capacity_absolute",
    "charge_capacity": "charge_capacity_absolute",
    "discharge_capacity_gravimetric": "discharge_capacity_gravimetric",
    "charge_capacity_gravimetric": "charge_capacity_gravimetric",
    "discharge_capacity_areal": "discharge_capacity_areal",
    "charge_capacity_areal": "charge_capacity_areal",
    "coulombic_efficiency": "coulombic_efficiency",
    "capacity_retention": "derived",
}
WHAT_CHOICES = ("summary", "steps", "meta")
META_KEYS = (
    "cell_name",
    "mass",
    "mass_unit",
    "area",
    "area_unit",
    "nominal_capacity",
    "nominal_capacity_unit",
    "instrument",
    "raw_file_names",
    "cycles",
    "first_test_time",
    "last_test_time",
    "cellpy_version",
    "file_format",
)


def known_series() -> str:
    return ", ".join(sorted(SERIES_SOURCES))


def _split(text: str) -> list[str]:
    """The comma-separated items of an option, stripped. Blank items are kept: each parser decides."""
    return [part.strip() for part in text.split(",")]


def _unique(names: Iterable[str]) -> tuple[str, ...]:
    """``names`` with each one once, where it first appears."""
    return tuple(dict.fromkeys(names))


def parse_series(text: str | None, *, what: str) -> tuple[str, ...] | None:
    """Series names for a summary read. ``None`` when this ``what`` has no series.

    Blank items are dropped, ``cycle`` is always first, and each name comes once.
    """
    if what != "summary":
        if text:
            raise ValueError(f"--series is only valid with --what summary, not {what}")
        return None
    names = [name for name in (_split(text) if text else DEFAULT_SERIES) if name]
    if not names:
        raise ValueError(f"--series is empty; known names: {known_series()}")
    unknown = [name for name in names if name not in SERIES_SOURCES]
    if unknown:
        raise ValueError(f"unknown series {', '.join(unknown)}; known names: {known_series()}")
    return _unique(["cycle", *names])


def parse_columns(text: str | None) -> tuple[str, ...] | None:
    """``--columns`` for a ``--file`` / test-id read: blank items dropped, order and duplicates kept."""
    if not text:
        return None
    names = tuple(name for name in _split(text) if name)
    if not names:
        raise ValueError("--columns is empty")
    return names


_COLUMN_NAME = re.compile(r"^[A-Za-z0-9_.%()/-]{1,80}$")
_MAX_COLUMN_NAMES = 40


def parse_files_columns(text: str | None) -> tuple[str, ...] | None:
    """``--columns`` for ``--files``: vocabulary names and raw cellpy columns.

    ``None`` means the default for that ``--what``. At most 40 names, each
    matching BatBase's column pattern; a blank item is an error. Each name
    comes once. ``cycle`` is placed first by the reader.
    """
    if text is None:
        return None
    names = _split(text)
    if not all(names):
        raise ValueError("--columns is empty")
    if len(names) > _MAX_COLUMN_NAMES:
        raise ValueError("--columns accepts at most 40 names")
    bad = [name for name in names if _COLUMN_NAME.fullmatch(name) is None]
    if bad:
        raise ValueError(f"bad --columns name {bad[0]!r}")
    return _unique(names)


def _cycle_range(part: str) -> tuple[int, int | None]:
    """One ``--cycles`` item, ``7``, ``1-3`` or ``10-``, as ``(start, end)``; ``end`` ``None`` is open.

    Raises `ValueError` for anything else, a blank item or a range that runs backwards included.
    """
    if part.endswith("-") and part[:-1].isdigit():
        return int(part[:-1]), None
    if "-" not in part:
        return int(part), int(part)
    start_text, end_text = part.split("-", 1)
    start, end = int(start_text), int(end_text)
    if end < start:
        raise ValueError(part)
    return start, end


def parse_cycles(spec: str | None) -> Callable[[int], bool] | None:
    """``1-10,20,50-`` → a predicate. Inclusive, 1-based. ``None`` keeps every cycle."""
    if spec is None:
        return None
    try:
        ranges = [_cycle_range(part) for part in _split(spec)]
    except ValueError as exc:
        raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-") from exc

    def wanted(cycle: int) -> bool:
        return any(start <= cycle and (end is None or cycle <= end) for start, end in ranges)

    return wanted


# Cap for expanding finite ``--cycles`` into a list for parquet pushdown.
_MAX_CYCLE_EXPAND = 100_000


def parse_cycle_values(spec: str | None) -> tuple[int, ...] | None:
    """Finite cycle numbers for ``cellpy.read_frames(..., cycles=)``.

    ``None`` when unset, open-ended (``50-``), or the expansion would exceed
    `_MAX_CYCLE_EXPAND`. The row filter in `read_cellpy` still applies the
    predicate from `parse_cycles` in those cases.
    """
    if spec is None:
        return None
    try:
        ranges = [_cycle_range(part) for part in _split(spec)]
    except ValueError as exc:
        raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-") from exc
    if any(end is None for _start, end in ranges):
        return None
    values: list[int] = []
    for start, end in ranges:
        assert end is not None
        values.extend(range(start, end + 1))
        if len(values) > _MAX_CYCLE_EXPAND:
            return None
    return tuple(dict.fromkeys(values))


def parse_max_rows(value: int) -> int:
    if value < 1:
        raise ValueError("--max-rows must be at least 1")
    return value
