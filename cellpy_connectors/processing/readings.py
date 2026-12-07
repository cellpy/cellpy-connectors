"""Checkup readings from a cell with ``cellpy.utils.readings.checkup_readings``.

Readings are capacity (Ah), dc_resistance (mOhm) and ocv (V). Optional
reading rules (``{"reading", "cycles"|"step"|"rate", "name"}``) and
`ReadingOptions` pass rated names into ``rates=`` and pick cycles;
`extract_checkup_readings` applies them. Rated names use the cellpy token
grammar (``c4``, ``1c``, ``3c4``) via ``cellpy.utils.rate_token``; this
package does not copy the grammar. cellpy is imported lazily.
"""

from __future__ import annotations

import inspect
import math
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cellpy_connectors.errors import ConnectorError, ProcessingError


def _default_extract(cell):
    """Default extract: ``checkup_readings`` with no reading-name rules."""
    try:
        return extract_checkup_readings(cell)
    except ReadingNamesError as exc:
        raise ProcessingError(str(exc)) from exc


def bound_extract(
    *,
    rules: Sequence[ReadingRule] | None,
    names: Sequence[str] | None,
    options: ReadingOptions | None,
) -> Callable[[Any], Any]:
    """Build the extract callable for one test's reading-name rules / options."""
    def extract(cell):
        try:
            return extract_checkup_readings(cell, rules=rules, names=names, options=options)
        except ReadingNamesError as exc:
            raise ProcessingError(str(exc)) from exc

    return extract


CYCLE_POLICY_ENV_VAR = "CELLPY_CONNECTORS_CYCLE_POLICY"
RATE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_RATE_TOLERANCE"
BALANCE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_BALANCE_TOLERANCE"


_CYCLES = re.compile(r"\d{1,6}(-\d{1,6})?(,\d{1,6}(-\d{1,6})?){0,19}")


class ReadingNamesError(ConnectorError):
    """Reading-name rules or cellpy knobs could not be applied."""


@dataclass(frozen=True)
class ReadingOptions:
    """Optional knobs passed through to ``checkup_readings``.

    ``None`` means "leave cellpy's default" (unchanged behaviour when unset).
    """

    cycle_policy: str | None = None
    rate_tolerance: float | None = None
    balance_tolerance: float | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> ReadingOptions:
        env = os.environ if environ is None else environ
        policy = env.get(CYCLE_POLICY_ENV_VAR)
        if policy is not None:
            policy = policy.strip() or None
        return cls(
            cycle_policy=policy,
            rate_tolerance=_optional_float(env.get(RATE_TOLERANCE_ENV_VAR), RATE_TOLERANCE_ENV_VAR),
            balance_tolerance=_optional_float(
                env.get(BALANCE_TOLERANCE_ENV_VAR), BALANCE_TOLERANCE_ENV_VAR
            ),
        )


def _optional_float(text: str | None, name: str) -> float | None:
    if text is None or text.strip() == "" or text.strip().lower() in ("off", "none", "default"):
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {text!r}.") from None
    if math.isnan(value) or value < 0:
        raise ValueError(f"{name} must be >= 0, got {text!r}.")
    return value


def import_rate_token():
    try:
        from cellpy.utils import rate_token
    except ImportError as exc:  # pragma: no cover - depends on installed cellpy
        raise ReadingNamesError(
            "This cellpy has no cellpy.utils.rate_token; install cellpy with "
            "jepegit/cellpy#1249 (rate tokens) or later."
        ) from exc
    return rate_token


def _import_checkup():
    try:
        from cellpy.utils.readings import checkup_readings
    except ImportError as exc:  # pragma: no cover
        raise ReadingNamesError(
            "This cellpy has no cellpy.utils.readings; install a cellpy that includes it."
        ) from exc
    return checkup_readings


def checkup_supports(*, rates: bool = False, cycle_policy: bool = False) -> bool:
    """True when the installed ``checkup_readings`` accepts the named knobs."""
    try:
        checkup = _import_checkup()
    except ReadingNamesError:
        return False
    params = inspect.signature(checkup).parameters
    # A ``**kwargs`` catch-all counts as supporting optional knobs (tests).
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    if rates and "rates" not in params and not has_var_kw:
        return False
    return not (cycle_policy and "cycle_policy" not in params and not has_var_kw)


def _require_rates() -> None:
    if not checkup_supports(rates=True):
        raise ReadingNamesError(
            "Rated reading names need checkup_readings(rates=…); install cellpy "
            "with jepegit/cellpy#1249 or later."
        )


def _require_cycle_policy() -> None:
    if not checkup_supports(cycle_policy=True):
        raise ReadingNamesError(
            "cycle_policy needs checkup_readings(cycle_policy=…); install cellpy "
            "with jepegit/cellpy#1245 or later."
        )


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


#: Keys a reading rule may have (the `ReadingRule` fields).
RULE_KEYS = frozenset({"reading", "name", "cycles", "step", "rate", "rate_tolerance"})

_CAPACITIES = frozenset({"capacity", "charge_capacity"})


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
    def from_mapping(cls, rule: Any, *, where: str) -> ReadingRule:
        """Check one rule object; ``where`` (e.g. ``"test 5 rule 1"``) starts each error."""
        if not isinstance(rule, Mapping):
            raise ReadingNamesError(f"{where}: must be an object")
        unknown = sorted(set(rule) - RULE_KEYS)
        if unknown:
            raise ReadingNamesError(f"{where}: unknown keys {', '.join(unknown)}")
        reading, name = rule.get("reading"), rule.get("name")
        if not isinstance(reading, str) or not reading:
            raise ReadingNamesError(f"{where}: 'reading' must be a non-empty string")
        if not isinstance(name, str) or not name:
            raise ReadingNamesError(f"{where}: 'name' must be a non-empty string")
        cycles, step, rate = rule.get("cycles"), rule.get("step"), rule.get("rate")
        _check_selector(cycles, step, rate, name, where)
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


def _check_selector(cycles: Any, step: Any, rate: Any, name: str, where: str) -> None:
    if cycles is not None and step is not None:
        raise ReadingNamesError(f"{where}: give either 'cycles' or 'step', not both")
    # Allow name-only when the name itself carries a rate token.
    if cycles is None and step is None and rate is None and split_rated_name(name) is None:
        raise ReadingNamesError(f"{where}: give 'cycles', 'step', or 'rate'")
    if cycles is not None:
        expand_cycles(cycles)  # validate
    if step is not None and (not isinstance(step, int) or isinstance(step, bool) or step < 1):
        raise ReadingNamesError(f"{where}: 'step' must be a step number from 1")
    if rate is not None and import_rate_token().parse_rate_token(rate) is None:
        raise ReadingNamesError(f"{where}: 'rate' must be a reduced token such as c4, 1c or 3c4")


def _check_tolerance(tolerance: Any, rate: Any, name: str, where: str) -> None:
    if rate is None and split_rated_name(name) is None:
        raise ReadingNamesError(f"{where}: 'rate_tolerance' needs a 'rate'")
    if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool):
        raise ReadingNamesError(f"{where}: 'rate_tolerance' must be a number")
    if float(tolerance) <= 0:
        raise ReadingNamesError(f"{where}: 'rate_tolerance' must be greater than 0")


def _cycle_from_step(steps, step: int) -> int | None:
    if steps is None or getattr(steps, "empty", True):
        return None
    column = "step" if "step" in steps.columns else "step_num" if "step_num" in steps.columns else None
    if column is None or "cycle_num" not in steps.columns:
        return None
    rows = steps[steps[column] == step]
    if rows.empty:
        return None
    return int(rows.iloc[-1]["cycle_num"])


def _checkup_kwargs(options: ReadingOptions | None) -> dict[str, Any]:
    if options is None:
        return {}
    kwargs: dict[str, Any] = {}
    if options.cycle_policy is not None:
        _require_cycle_policy()
        kwargs["cycle_policy"] = options.cycle_policy
    if options.balance_tolerance is not None:
        kwargs["balance_tolerance"] = options.balance_tolerance
    if options.rate_tolerance is not None:
        kwargs["rate_tolerance"] = options.rate_tolerance
    return kwargs


def _rename_reading(reading, name: str):
    """Return a Reading-like object with ``name`` replaced."""
    return type(reading)(
        name=name,
        value=reading.value,
        unit=reading.unit,
        cycle=getattr(reading, "cycle", None),
        note=getattr(reading, "note", "") or "",
    )


def _filter_base(readings, base: str) -> list:
    return [r for r in readings if r.name == base]


def extract_checkup_readings(
    cell,
    *,
    rules: Sequence[ReadingRule] | None = None,
    names: Sequence[str] | None = None,
    options: ReadingOptions | None = None,
) -> list:
    """Run ``checkup_readings`` with reading rules or a list of rated names.

    With neither ``rules`` nor ``names``, behaviour matches today's default
    (only ``ReadingOptions`` knobs such as ``cycle_policy`` are passed when set).
    Rules that pick a cycle (``cycles`` / ``step``) run one ``checkup_readings``
    call each; rated rules and ``names`` share one ``rates=`` call. One reading
    per posted name is returned, capacities first, then dc_resistance, then ocv.
    """
    checkup = _import_checkup()
    kwargs = _checkup_kwargs(options)
    rule_list = list(rules or [])
    if not rule_list and not names:
        return checkup(cell, **kwargs)

    cycle_rules = [rule for rule in rule_list if rule.picks_cycle]
    rate_rules = [rule for rule in rule_list if not rule.picks_cycle]
    for rule in rate_rules:
        if rule.effective_rate is None:
            raise ReadingNamesError(f"Rule has no cycles, step, or rate: {rule!r}")
    rate_rules += [ReadingRule.rated(name) for name in names or []]

    collected, capacity_posted = _cycle_rule_readings(cell, checkup, kwargs, cycle_rules)
    if rate_rules:
        collected += _rate_rule_readings(cell, checkup, kwargs, rate_rules, capacity_posted)
    else:
        # Still want ocv / dc_resistance from the default cycle choice once.
        collected += [r for r in checkup(cell, **kwargs) if _is_default_extra(r, capacity_posted)]
    return _one_per_name(collected)


def _is_default_extra(reading, capacity_posted: bool) -> bool:
    """ocv / dc_resistance, and an unrated capacity unless a named one was posted."""
    return reading.name in {"ocv", "dc_resistance"} or (reading.name in _CAPACITIES and not capacity_posted)


def _cycle_rule_readings(cell, checkup, kwargs: dict[str, Any], rules: list[ReadingRule]) -> tuple[list, bool]:
    """Readings for rules that pick a cycle; also whether a capacity was posted."""
    collected: list = []
    capacity_posted = False
    # Explicit cycle: do not pass cycle_policy (cycle wins in cellpy anyway).
    cycle_kwargs = {k: v for k, v in kwargs.items() if k != "cycle_policy"}
    for rule in rules:
        chosen: int | None
        if rule.cycles is not None:
            cycles = expand_cycles(str(rule.cycles))
            if not cycles:
                continue
            chosen = cycles[-1]
        else:
            assert rule.step is not None, "picks_cycle"
            chosen = _cycle_from_step(getattr(getattr(cell, "data", None), "steps", None), int(rule.step))
            if chosen is None:
                continue
        for reading in _filter_base(checkup(cell, cycle=chosen, **cycle_kwargs), rule.reading):
            collected.append(_rename_reading(reading, rule.name))
            if rule.reading in _CAPACITIES:
                capacity_posted = True
    return collected, capacity_posted


def _rate_rule_readings(cell, checkup, kwargs: dict[str, Any], rules: list[ReadingRule], capacity_posted: bool) -> list:
    """Readings for rated rules: one ``rates=`` call, renamed to the requested names."""
    _require_rates()
    rate_token = import_rate_token()
    want: dict[tuple[str, str], str] = {}
    # One rates= entry per token; a tolerance wins over none.
    entries: dict[str, dict[str, Any]] = {}
    for rule in rules:
        canonical = rate_token.format_rate_token(rate_token.parse_rate_token(str(rule.effective_rate)))
        entry: dict[str, Any] = {"rate": canonical}
        if rule.rate_tolerance is not None:
            entry["rate_tolerance"] = float(rule.rate_tolerance)
        prior = entries.get(canonical)
        if prior is None or ("rate_tolerance" in entry and "rate_tolerance" not in prior):
            entries[canonical] = entry
        want[(rule.reading, canonical)] = rule.name

    collected: list = []
    for reading in checkup(cell, rates=list(entries.values()), **kwargs):
        parsed = split_rated_name(reading.name)
        if parsed is None:
            # ocv / dc_resistance / anonymous leftovers
            if _is_default_extra(reading, capacity_posted):
                collected.append(reading)
            continue
        if parsed in want:
            collected.append(_rename_reading(reading, want[parsed]))
            if parsed[0] in _CAPACITIES:
                capacity_posted = True
        # Unrequested rated sibling (e.g. charge_capacity_c4 when only capacity asked) dropped.
    return collected


def _one_per_name(collected: list) -> list:
    """Deduplicate by name (last wins), then capacities, dc_resistance, ocv."""
    order = {"capacity": 0, "charge_capacity": 1, "dc_resistance": 2, "ocv": 3}

    def sort_key(reading) -> tuple[int, str]:
        parsed = split_rated_name(reading.name)
        base = parsed[0] if parsed else reading.name
        return (order.get(base, 9), reading.name)

    by_name: dict[str, Any] = {}
    for reading in collected:
        by_name[reading.name] = reading
    return sorted(by_name.values(), key=sort_key)
