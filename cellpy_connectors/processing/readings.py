"""Checkup readings from a cell with ``cellpy.utils.readings.checkup_readings``.

Readings are capacity (Ah), dc_resistance (mOhm) and ocv (V). Optional
reading rules (`ReadingRule`, in `cellpy_connectors.processing.reading_rules`)
and `ReadingOptions` pass rated names into ``rates=`` and pick cycles;
`extract_checkup_readings` applies them. cellpy is imported lazily.

`ReadingNamesError`, `ReadingRule`, `expand_cycles`, `split_rated_name` and
`import_rate_token` are importable from here too (they moved in #74).
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_types import FrameLike, ReadingLike
from cellpy_connectors.processing.reading_rules import (
    ReadingNamesError,
    ReadingRule,
    expand_cycles,
    import_rate_token,
    split_rated_name,
)

#: ``cellpy.utils.readings.checkup_readings``: a cell plus keywords -> readings.
Checkup = Callable[..., list[ReadingLike]]


def _default_extract(cell: object) -> list[ReadingLike]:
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
    def extract(cell: object) -> list[ReadingLike]:
        try:
            return extract_checkup_readings(cell, rules=rules, names=names, options=options)
        except ReadingNamesError as exc:
            raise ProcessingError(str(exc)) from exc

    return extract


CYCLE_POLICY_ENV_VAR = "CELLPY_CONNECTORS_CYCLE_POLICY"
RATE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_RATE_TOLERANCE"
BALANCE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_BALANCE_TOLERANCE"




@dataclass(frozen=True)
class ReadingOptions:
    """Optional knobs passed through to ``checkup_readings``.

    ``None`` means "leave cellpy's default" (unchanged behaviour when unset).
    Read from the environment by `cellpy_connectors.processing.settings`.
    """

    cycle_policy: str | None = None
    rate_tolerance: float | None = None
    balance_tolerance: float | None = None


def _import_checkup() -> Callable[..., list[ReadingLike]]:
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


_CAPACITIES = frozenset({"capacity", "charge_capacity"})


def _cycle_from_step(steps: FrameLike | None, step: int) -> int | None:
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


def _rename_reading(reading: ReadingLike, name: str) -> ReadingLike:
    """Return a Reading-like object with ``name`` replaced."""
    same_kind: Callable[..., ReadingLike] = type(reading)  # cellpy's Reading, or a test's fake
    return same_kind(
        name=name,
        value=reading.value,
        unit=reading.unit,
        cycle=getattr(reading, "cycle", None),
        note=getattr(reading, "note", "") or "",
    )


def _filter_base(readings: Sequence[ReadingLike], base: str) -> list[ReadingLike]:
    return [r for r in readings if r.name == base]


def extract_checkup_readings(
    cell: object,
    *,
    rules: Sequence[ReadingRule] | None = None,
    names: Sequence[str] | None = None,
    options: ReadingOptions | None = None,
) -> list[ReadingLike]:
    """Run ``checkup_readings`` with reading rules or a list of rated names.

    With neither ``rules`` nor ``names``, behaviour matches today's default
    (only ``ReadingOptions`` knobs such as ``cycle_policy`` are passed when set).
    Rules that pick a cycle (``cycles`` / ``step``) run one ``checkup_readings``
    call each; rated rules and ``names`` share one ``rates=`` call. One reading
    per posted name is returned, capacities first, then dc_resistance, then ocv.
    """
    checkup = _import_checkup()
    kwargs = _checkup_kwargs(options)
    if not rules and not names:
        return checkup(cell, **kwargs)

    cycle_rules, rate_rules = _split_rules(rules or [], names or [])
    collected, capacity_posted = _cycle_rule_readings(cell, checkup, kwargs, cycle_rules)
    if rate_rules:
        collected += _rate_rule_readings(cell, checkup, kwargs, rate_rules, capacity_posted)
    else:
        # Still want ocv / dc_resistance from the default cycle choice once.
        collected += [r for r in checkup(cell, **kwargs) if _is_default_extra(r, capacity_posted)]
    return _one_per_name(collected)


def _split_rules(
    rules: Sequence[ReadingRule], names: Sequence[str]
) -> tuple[list[ReadingRule], list[ReadingRule]]:
    """The rules that pick a cycle, and the rated ones (each of ``names`` as a rated rule)."""
    cycle_rules = [rule for rule in rules if rule.picks_cycle]
    rate_rules = [rule for rule in rules if not rule.picks_cycle]
    for rule in rate_rules:
        if rule.effective_rate is None:  # only a rule built directly; from_mapping refuses it
            raise ReadingNamesError(f"Rule has no cycles, step, or rate: {rule!r}")
    return cycle_rules, rate_rules + [ReadingRule.rated(name) for name in names]


def _is_default_extra(reading: ReadingLike, capacity_posted: bool) -> bool:
    """ocv / dc_resistance, and an unrated capacity unless a named one was posted."""
    return reading.name in {"ocv", "dc_resistance"} or (reading.name in _CAPACITIES and not capacity_posted)


def _cycle_rule_readings(
    cell: object, checkup: Checkup, kwargs: dict[str, Any], rules: list[ReadingRule]
) -> tuple[list[ReadingLike], bool]:
    """Readings for rules that pick a cycle; also whether a capacity was posted."""
    collected: list = []
    capacity_posted = False
    # Explicit cycle: do not pass cycle_policy (cycle wins in cellpy anyway).
    cycle_kwargs = {k: v for k, v in kwargs.items() if k != "cycle_policy"}
    for rule in rules:
        chosen = _chosen_cycle(cell, rule)
        if chosen is None:
            continue
        for reading in _filter_base(checkup(cell, cycle=chosen, **cycle_kwargs), rule.reading):
            collected.append(_rename_reading(reading, rule.name))
            if rule.reading in _CAPACITIES:
                capacity_posted = True
    return collected, capacity_posted


def _chosen_cycle(cell: object, rule: ReadingRule) -> int | None:
    """The cycle a ``cycles`` / ``step`` rule picks: the selector's last cycle, or the step's in ``cell``."""
    if rule.cycles is not None:
        return expand_cycles(str(rule.cycles))[-1]  # a valid selector has at least one cycle
    assert rule.step is not None, "picks_cycle"
    return _cycle_from_step(getattr(getattr(cell, "data", None), "steps", None), int(rule.step))


def _rate_rule_readings(
    cell: object, checkup: Checkup, kwargs: dict[str, Any], rules: list[ReadingRule], capacity_posted: bool
) -> list[ReadingLike]:
    """Readings for rated rules: one ``rates=`` call, renamed to the requested names."""
    _require_rates()
    entries, want = _rate_entries(rules, import_rate_token())
    # Decided before the loop, so the result does not depend on cellpy's order (#79). cellpy
    # omits unrated capacities when given rates=; one that does come is dropped when a capacity
    # was asked for, like the default capacity on the cycle path.
    capacity_posted = capacity_posted or any(rule.reading in _CAPACITIES for rule in rules)
    collected: list = []
    for reading in checkup(cell, rates=entries, **kwargs):
        parsed = split_rated_name(reading.name)
        if parsed is None:
            # ocv / dc_resistance / anonymous leftovers
            if _is_default_extra(reading, capacity_posted):
                collected.append(reading)
            continue
        if parsed in want:
            collected.append(_rename_reading(reading, want[parsed]))
        # Unrequested rated sibling (e.g. charge_capacity_c4 when only capacity asked) dropped.
    return collected


def _rate_entries(
    rules: list[ReadingRule], rate_token: ModuleType
) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
    """The ``rates=`` entries (one per canonical token; a tolerance wins over none), and
    ``(reading, token)`` → the name to post it as (the last rule wins)."""
    want: dict[tuple[str, str], str] = {}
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
    return list(entries.values()), want


def _one_per_name(collected: list[ReadingLike]) -> list[ReadingLike]:
    """Deduplicate by name (last wins), then capacities, dc_resistance, ocv."""
    order = {"capacity": 0, "charge_capacity": 1, "dc_resistance": 2, "ocv": 3}

    def sort_key(reading: ReadingLike) -> tuple[int, str]:
        parsed = split_rated_name(reading.name)
        base = parsed[0] if parsed else reading.name
        return (order.get(base, 9), reading.name)

    by_name: dict[str, Any] = {}
    for reading in collected:
        by_name[reading.name] = reading
    return sorted(by_name.values(), key=sort_key)
