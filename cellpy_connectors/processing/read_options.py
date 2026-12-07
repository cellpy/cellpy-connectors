"""Options for reading a ``.cellpy`` file: series, columns, cycles, row cap.

Parsers for the ``read`` command's arguments and the summary vocabulary
(`DEFAULT_SERIES`, `SERIES_SOURCES`) that `read_cellpy` translates.
"""

from __future__ import annotations

import re
from collections.abc import Callable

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


def parse_series(text: str | None, *, what: str) -> tuple[str, ...] | None:
    """Series names for a summary read. ``None`` when this ``what`` has no series."""
    if what != "summary":
        if text:
            raise ValueError(f"--series is only valid with --what summary, not {what}")
        return None
    names = [part.strip() for part in (text.split(",") if text else DEFAULT_SERIES) if part.strip()]
    if not names:
        raise ValueError(f"--series is empty; known names: {known_series()}")
    unknown = [name for name in names if name not in SERIES_SOURCES]
    if unknown:
        raise ValueError(f"unknown series {', '.join(unknown)}; known names: {known_series()}")
    ordered = ["cycle"] + [name for name in names if name != "cycle"]
    seen: list[str] = []
    for name in ordered:
        if name not in seen:
            seen.append(name)
    return tuple(seen)


def parse_columns(text: str | None) -> tuple[str, ...] | None:
    if not text:
        return None
    names = tuple(part.strip() for part in text.split(",") if part.strip())
    if not names:
        raise ValueError("--columns is empty")
    return names


_COLUMN_NAME = re.compile(r"^[A-Za-z0-9_.%()/-]{1,80}$")
_MAX_COLUMN_NAMES = 40


def parse_files_columns(text: str | None) -> tuple[str, ...] | None:
    """``--columns`` for ``--files``: vocabulary names and raw cellpy columns.

    ``None`` means the default for that ``--what``. At most 40 names, each
    matching BatBase's column pattern. ``cycle`` is placed first by the reader.
    """
    if text is None:
        return None
    names = [part.strip() for part in text.split(",")]
    if not names or any(not name for name in names):
        raise ValueError("--columns is empty")
    if len(names) > _MAX_COLUMN_NAMES:
        raise ValueError("--columns accepts at most 40 names")
    bad = [name for name in names if _COLUMN_NAME.fullmatch(name) is None]
    if bad:
        raise ValueError(f"bad --columns name {bad[0]!r}")
    seen: list[str] = []
    for name in names:
        if name not in seen:
            seen.append(name)
    return tuple(seen)


def parse_cycles(spec: str | None) -> Callable[[int], bool] | None:
    """``1-10,20,50-`` → a predicate. Inclusive, 1-based. ``None`` keeps every cycle."""
    if spec is None:
        return None
    pieces = [part.strip() for part in spec.split(",")]
    if not pieces or any(not part for part in pieces):
        raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-")
    ranges: list[tuple[int, int | None]] = []
    for part in pieces:
        try:
            if part.endswith("-") and part[:-1].isdigit():
                ranges.append((int(part[:-1]), None))
            elif "-" in part:
                start_text, end_text = part.split("-", 1)
                start, end = int(start_text), int(end_text)
                if end < start:
                    raise ValueError
                ranges.append((start, end))
            else:
                ranges.append((int(part), int(part)))
        except ValueError as exc:
            raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-") from exc

    def wanted(cycle: int) -> bool:
        return any(start <= cycle and (end is None or cycle <= end) for start, end in ranges)

    return wanted


def parse_max_rows(value: int) -> int:
    if value < 1:
        raise ValueError("--max-rows must be at least 1")
    return value
