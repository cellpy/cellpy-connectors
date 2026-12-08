"""Reading-name rules: which checkup reading to post under which name (#74).

A rule (``{"reading", "cycles"|"step"|"rate", "name"}``) picks a cycle with a
``cycles`` selector or a ``step``, or a rate with a reduced token (``c4``,
``1c``, ``3c4``) from ``cellpy.utils.rate_token``, whose grammar this package
does not copy. `ReadingRule.from_mapping` checks untrusted rules (BatBase's
``--reading-names``) and names the problem in each error. Applying the rules to
a cell is `cellpy_connectors.processing.readings.extract_checkup_readings`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import ModuleType

from cellpy_connectors.client import JsonValue
from cellpy_connectors.errors import ConnectorError

_CYCLES = re.compile(r"\d{1,6}(-\d{1,6})?(,\d{1,6}(-\d{1,6})?){0,19}")
class ReadingNamesError(ConnectorError):
    """Reading-name rules or cellpy knobs could not be applied."""


def import_rate_token() -> ModuleType:
    try:
        from cellpy.utils import rate_token
    except ImportError as exc:  # pragma: no cover - depends on installed cellpy
        raise ReadingNamesError(
            "This cellpy has no cellpy.utils.rate_token; install cellpy with "
            "jepegit/cellpy#1249 (rate tokens) or later."
        ) from exc
    return rate_token


def split_rated_name(name: object) -> tuple[str, str] | None:
    """``(base, rate_token)`` when ``name`` is ``<base>_<token>`` with a valid token."""
    if not isinstance(name, str) or "_" not in name:
        return None
    rate_token = import_rate_token()
    base, sep, token = name.rpartition("_")
    if not sep or not base or rate_token.parse_rate_token(token) is None:
        return None
    return base, token


def expand_cycles(spec: str) -> list[int]:
    """Expand a BatBase cycles string (``3`` / ``2-4,10``) to cycle numbers."""
    if not isinstance(spec, str) or not _CYCLES.fullmatch(spec):
        raise ReadingNamesError(f"Invalid cycles selector: {spec!r}")
    cycles: list[int] = []
    for part in spec.split(","):
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            start, end = int(start_s), int(end_s)
            if end < start:
                raise ReadingNamesError(f"Invalid cycles range: {part!r}")
            cycles.extend(range(start, end + 1))
        else:
            cycles.append(int(part))
    return cycles


#: The readings cellpy rates (``capacity_<token>``, ``charge_capacity_<token>``). Every
#: other reading (``ocv``, ``dc_resistance``) comes from the default cycle choice (#79).
RATED_READINGS = frozenset({"capacity", "charge_capacity"})
_RATE_ONLY_FOR = "a rate only applies to capacity or charge_capacity (cellpy rates only capacities)"

#: Keys a reading rule may have (the `ReadingRule` fields).
RULE_KEYS = frozenset({"reading", "name", "cycles", "step", "rate", "rate_tolerance"})

@dataclass(frozen=True)
class ReadingRule:
    """Which reading to post under which name.

    ``reading`` is a ``checkup_readings`` name (``capacity``, ``ocv``, …);
    ``name`` the name to post it as. The cycle comes from ``cycles`` (a
    selector such as ``"2-4,10"``; the last cycle is used) or ``step``, which
    win over a rate; otherwise from ``rate`` (a reduced token such as ``c4``),
    or from the token in a rated ``name`` (``capacity_c4``). Build one from
    untrusted input with `from_mapping`, which checks all of this.
    """

    reading: str
    name: str
    cycles: str | None = None
    step: int | None = None
    rate: str | None = None
    rate_tolerance: float | None = None

    @classmethod
    def from_mapping(cls, rule: JsonValue, *, where: str) -> ReadingRule:
        """Check one rule object; ``where`` (e.g. ``"test 5 rule 1"``) starts each error."""
        if not isinstance(rule, Mapping):
            raise ReadingNamesError(f"{where}: must be an object")
        unknown = sorted(set(rule) - RULE_KEYS)
        if unknown:
            raise ReadingNamesError(f"{where}: unknown keys {', '.join(unknown)}")
        reading = _check_text(rule.get("reading"), "reading", where)
        name = _check_text(rule.get("name"), "name", where)
        cycles, step, rate = rule.get("cycles"), rule.get("step"), rule.get("rate")
        _check_selector(cycles, step, rate, name, where)
        if cycles is None and step is None and reading not in RATED_READINGS:
            raise ReadingNamesError(f"{where}: {_RATE_ONLY_FOR}")
        tolerance = rule.get("rate_tolerance")
        if tolerance is not None:
            _check_tolerance(tolerance, rate, name, where)
        return cls(
            reading=reading,
            name=name,
            cycles=cycles,
            step=step,
            rate=rate,
            rate_tolerance=None if tolerance is None else float(tolerance),
        )

    @classmethod
    def rated(cls, name: str) -> ReadingRule:
        """The rule for a rated name such as ``capacity_c4``; raises when it is not one."""
        parsed = split_rated_name(name)
        if parsed is None:
            raise ReadingNamesError(f"Not a rated reading name: {name!r}")
        base, token = parsed
        if base not in RATED_READINGS:
            raise ReadingNamesError(f"Not a rated reading name: {name!r}; {_RATE_ONLY_FOR}")
        return cls(reading=base, name=name, rate=token)

    @property
    def picks_cycle(self) -> bool:
        """True when ``cycles`` or ``step`` chooses the cycle (not a rate)."""
        return self.cycles is not None or self.step is not None

    @property
    def effective_rate(self) -> str | None:
        """``rate``, else the token of a rated ``name``."""
        if self.rate is not None:
            return self.rate
        parsed = split_rated_name(self.name)
        return parsed[1] if parsed else None


def _check_text(value: JsonValue, key: str, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReadingNamesError(f"{where}: '{key}' must be a non-empty string")
    return value


def _check_selector(cycles: JsonValue, step: JsonValue, rate: JsonValue, name: str, where: str) -> None:
    """How a rule picks its cycle: ``cycles`` or ``step`` (not both), or a rate; then each given key."""
    if cycles is not None and step is not None:
        raise ReadingNamesError(f"{where}: give either 'cycles' or 'step', not both")
    # Allow name-only when the name itself carries a rate token.
    if cycles is None and step is None and rate is None and split_rated_name(name) is None:
        raise ReadingNamesError(f"{where}: give 'cycles', 'step', or 'rate'")
    for key, value in (("cycles", cycles), ("step", step), ("rate", rate)):
        if value is not None:
            _SELECTOR_CHECKS[key](value, where)


def _check_cycles(cycles: JsonValue, where: str) -> None:
    expand_cycles(cycles)  # raises with its own message (no ``where``), as BatBase users know it


def _check_step(step: JsonValue, where: str) -> None:
    if not isinstance(step, int) or isinstance(step, bool) or step < 1:
        raise ReadingNamesError(f"{where}: 'step' must be a step number from 1")


def _check_rate(rate: JsonValue, where: str) -> None:
    if import_rate_token().parse_rate_token(rate) is None:
        raise ReadingNamesError(f"{where}: 'rate' must be a reduced token such as c4, 1c or 3c4")


#: The check for each selector key of a rule, in the order they run.
_SELECTOR_CHECKS: dict[str, Callable[[JsonValue, str], None]] = {
    "cycles": _check_cycles,
    "step": _check_step,
    "rate": _check_rate,
}


def _check_tolerance(tolerance: JsonValue, rate: JsonValue, name: str, where: str) -> None:
    if rate is None and split_rated_name(name) is None:
        raise ReadingNamesError(f"{where}: 'rate_tolerance' needs a 'rate'")
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool):
        raise ReadingNamesError(f"{where}: 'rate_tolerance' must be a number")
    if float(tolerance) <= 0:
        raise ReadingNamesError(f"{where}: 'rate_tolerance' must be greater than 0")
