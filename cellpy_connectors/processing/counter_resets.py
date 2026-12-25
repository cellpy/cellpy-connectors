"""Restart the tester's capacity counter at named steps (#127).

Some schedules loop many steps inside one cycle and never reset the counter,
so the cycle's capacity reads as the throughput of the whole loop. A
`CounterRule` names the step where the count should start again. The rules are
given per raw file URI (``{uri: [rule, ...]}``): a cell-level ``.cellpy`` file
holds several tests, and each may follow another schedule.

`reset_cell` turns the rules into cellpy cuts for the cycles that have the
step and runs ``CellpyCell.reset_counters_at`` (cellpy >= 2.3.0), which also
remakes the steps and the summary. It is only right for a cell that holds one
test: on a merged file the remade summary would run the equivalent full cycles
on across tests. So the pipeline corrects each raw file of a cell-level file
on its own and then merges the ``.cellpy`` files, which keep their raw file's
name. A test in several raw files is several tests to a cell-level file, so a
step that runs on into the next file is only corrected in the file where it
starts. The merged file does not keep cellpy's own ``counter_resets`` record; the
result's JSON has what changed.

cellpy is imported lazily.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeGuard

from cellpy_connectors.errors import ProcessingError

DIRECTIONS = ("charge", "discharge")
VISITS = ("each", "first", "last")
RULE_KEYS = {"step", "visit", "columns"}

#: ``{raw file uri: its rules}``.
CounterRules = Mapping[str, Sequence["CounterRule"]]


@dataclass(frozen=True)
class CounterRule:
    """Restart the counter at ``step``, in every cycle that has it.

    ``visit`` picks one visit when the step repeats inside a cycle: ``"each"``
    (the total is then what comes after the last one), ``"first"``, ``"last"``
    or a number counted from 1. ``columns``: ``"discharge"`` and/or ``"charge"``.
    """

    step: int
    visit: str | int = "each"
    columns: tuple[str, ...] = ("discharge",)

    @classmethod
    def from_dict(cls, data: object) -> CounterRule:
        """Check one rule; ``ValueError`` says what is wrong."""
        if not isinstance(data, Mapping):
            raise ValueError(f"a rule is an object with a step (got {data!r})")
        unknown = set(data) - RULE_KEYS
        if unknown:
            raise ValueError(f"unknown rule keys: {', '.join(sorted(map(str, unknown)))}")
        step, visit = data.get("step"), data.get("visit", "each")
        if not _is_int(step):
            raise ValueError(f"step is a whole number (got {step!r})")
        if not (visit in VISITS or (_is_int(visit) and visit >= 1)):
            raise ValueError(f"visit is each, first, last or a number from 1 (got {visit!r})")
        columns = data.get("columns", ["discharge"])
        if not isinstance(columns, (list, tuple)) or not columns or any(c not in DIRECTIONS for c in columns):
            raise ValueError(f"columns is a list of discharge and/or charge (got {columns!r})")
        return cls(step=step, visit=visit, columns=tuple(columns))


def _is_int(value: Any) -> TypeGuard[int]:  # noqa: ANN401 - JSON
    return isinstance(value, int) and not isinstance(value, bool)


def parse_counter_rules(data: object) -> dict[str, tuple[CounterRule, ...]]:
    """``{uri: [rule dict, ...]}`` as rules; URIs with no rules are left out."""
    if not isinstance(data, Mapping) or not all(isinstance(v, list) for v in data.values()):
        raise ValueError("expected {raw file uri: [rule, ...]}")
    return {str(uri): tuple(CounterRule.from_dict(rule) for rule in rules) for uri, rules in data.items() if rules}


def reset_cell(cell: Any, rules: Sequence[CounterRule]) -> list[dict[str, Any]]:  # noqa: ANN401 - a CellpyCell
    """Apply ``rules`` to a one-test cell; the changed cycles with their totals before and after.

    ``[{"cycle", "column", "before", "after"}]``, in the unit of the cell's
    summary. A cell without the steps is left as it is.
    """
    cuts = _cuts(cell.data.raw, rules)
    if not cuts:
        return []
    try:
        from cellpy.utils.counter_resets import CounterResetWarning
    except ImportError as exc:
        raise ProcessingError("Counter resets need cellpy >= 2.3.0.") from exc
    before = _totals(cell)
    has_ir = "ir_discharge" in cell.data.summary.columns
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CounterResetWarning)  # the answer says what changed
        cell.reset_counters_at(cuts, summary_kwargs={"find_ir": has_ir})
    after = _totals(cell)
    return [
        {"cycle": cycle, "column": column, "before": total, "after": after[(cycle, column)]}
        for (cycle, column), total in before.items()
        if abs(total - after[(cycle, column)]) > 1e-9 * max(1.0, abs(total))
    ]


def _cuts(raw: Any, rules: Sequence[CounterRule]) -> list[Any]:  # noqa: ANN401 - a pandas DataFrame
    """cellpy `CounterCut`s for each cycle that has a rule's step (once per step, visit and direction)."""
    visits = _visits(raw)
    out: dict[tuple[int, int, int, int | None, str], Any] = {}
    for rule in rules:
        for (test_id, cycle, step), count in visits.items():
            if step != rule.step:
                continue
            named: dict[str | int, int | None] = {"each": None, "first": 1, "last": count}
            visit = named[rule.visit] if rule.visit in named else int(rule.visit)
            if visit is not None and visit > count:
                continue  # this cycle has fewer visits
            for column in rule.columns:
                out[(test_id, cycle, step, visit, column)] = None
    if not out:
        return []
    try:
        from cellpy.utils.counter_resets import CounterCut
    except ImportError as exc:
        raise ProcessingError("Counter resets need cellpy >= 2.3.0.") from exc
    return [CounterCut(test_id, cycle, step, visit, (column,)) for test_id, cycle, step, visit, column in out]


def _visits(raw: Any) -> dict[tuple[int, int, int], int]:  # noqa: ANN401 - a pandas DataFrame
    """``{(test_id, cycle, step): visits}``; a visit is an unbroken run of rows with one step number."""
    keys = raw[["cycle_num", "step_num"]].copy()
    keys.insert(0, "test_id", raw["test_id"] if "test_id" in raw.columns else 0)
    starts = keys[(keys != keys.shift()).any(axis=1)]
    counts = starts.groupby(["test_id", "cycle_num", "step_num"], sort=False).size()
    return {(int(t), int(c), int(s)): int(n) for (t, c, s), n in counts.items()}


def _totals(cell: Any) -> dict[tuple[int, str], float]:  # noqa: ANN401 - a CellpyCell
    summary = cell.data.summary
    return {
        (int(cycle), column): float(total)
        for column in ("discharge_capacity", "charge_capacity")
        for cycle, total in zip(summary["cycle_num"], summary[column], strict=True)
        if not math.isnan(total)
    }


def rules_for(rules: CounterRules, uris: Iterable[str]) -> tuple[CounterRule, ...]:
    """The rules of ``uris`` together, each once."""
    return tuple(dict.fromkeys(rule for uri in uris for rule in rules.get(uri, ())))


def default_reset_file(path: Path, rules: Sequence[CounterRule]) -> list[dict[str, Any]]:
    """`reset_cell` on a one-test ``.cellpy`` file, in place. The whole raw frame is held in memory."""
    import cellpy

    cell = cellpy.get(str(path))
    changed = reset_cell(cell, rules)
    if getattr(cell.data, "counter_resets", None):  # also when no cycle total moved: the steps did
        cell.save(str(path))
    return changed
