"""BatBase reading-name rules → ``checkup_readings`` knobs.

BatBase writes ``{test_id: [rules]}`` for ``--reading-names`` when
``CELLPY_READING_NAMES=1``. Each rule is one of:

- ``{"reading", "cycles"|"step", "name"}`` — explicit cycle/step (wins over rate)
- ``{"reading", "rate", "name", optional "rate_tolerance"}`` — measured C-rate

Rated names use the BatBase / cellpy token grammar (``c4``, ``1c``, ``3c4``)
via ``cellpy.utils.rate_token`` — this package does not copy the grammar.
A comma-separated list of rated names (``capacity_3c4,capacity_c4,capacity_c20``)
is also accepted for ad-hoc / explorer extract.
"""

from __future__ import annotations

import inspect
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cellpy_connectors.errors import ConnectorError

CYCLE_POLICY_ENV_VAR = "CELLPY_CONNECTORS_CYCLE_POLICY"
RATE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_RATE_TOLERANCE"
BALANCE_TOLERANCE_ENV_VAR = "CELLPY_CONNECTORS_BALANCE_TOLERANCE"

RULE_KEYS = frozenset({"reading", "name", "cycles", "step", "rate", "rate_tolerance"})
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
    def from_env(cls, environ: dict[str, str] | None = None) -> "ReadingOptions":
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


def _import_rate_token():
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
    if cycle_policy and "cycle_policy" not in params and not has_var_kw:
        return False
    return True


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
    rate_token = _import_rate_token()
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


def parse_reading_name_list(text: str) -> list[str]:
    """Comma-separated rated names → list. Raises on an empty or unrated name."""
    names = [part.strip() for part in text.split(",") if part.strip()]
    if not names:
        raise ReadingNamesError("reading-names list is empty")
    for name in names:
        if split_rated_name(name) is None:
            raise ReadingNamesError(
                f"Not a rated reading name (expected base_token such as capacity_c4): {name!r}"
            )
    return names


def parse_reading_names_json(text: str) -> dict[int, list[dict[str, Any]]]:
    """Parse BatBase ``{test_id: [rules]}`` JSON."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReadingNamesError(f"reading-names JSON is invalid: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReadingNamesError("reading-names JSON must be an object of test id → rules")
    out: dict[int, list[dict[str, Any]]] = {}
    for key, rules in payload.items():
        try:
            test_id = int(key)
        except (TypeError, ValueError) as exc:
            raise ReadingNamesError(f"reading-names key {key!r} is not an integer test id") from exc
        out[test_id] = _validate_rules(rules, where=f"test {test_id}")
    return out


def _validate_rules(rules: Any, *, where: str) -> list[dict[str, Any]]:
    if not isinstance(rules, list):
        raise ReadingNamesError(f"{where}: rules must be a list")
    cleaned: list[dict[str, Any]] = []
    for n, rule in enumerate(rules, start=1):
        if not isinstance(rule, Mapping):
            raise ReadingNamesError(f"{where} rule {n}: must be an object")
        unknown = sorted(set(rule) - RULE_KEYS)
        if unknown:
            raise ReadingNamesError(f"{where} rule {n}: unknown keys {', '.join(unknown)}")
        reading, name = rule.get("reading"), rule.get("name")
        if not isinstance(reading, str) or not reading:
            raise ReadingNamesError(f"{where} rule {n}: 'reading' must be a non-empty string")
        if not isinstance(name, str) or not name:
            raise ReadingNamesError(f"{where} rule {n}: 'name' must be a non-empty string")
        cycles, step, rate = rule.get("cycles"), rule.get("step"), rule.get("rate")
        if cycles is not None and step is not None:
            raise ReadingNamesError(f"{where} rule {n}: give either 'cycles' or 'step', not both")
        if cycles is None and step is None and rate is None:
            # Allow name-only when the name itself carries a rate token.
            if split_rated_name(name) is None:
                raise ReadingNamesError(f"{where} rule {n}: give 'cycles', 'step', or 'rate'")
        if cycles is not None:
            expand_cycles(cycles)  # validate
        if step is not None and (
            not isinstance(step, int) or isinstance(step, bool) or step < 1
        ):
            raise ReadingNamesError(f"{where} rule {n}: 'step' must be a step number from 1")
        if rate is not None:
            rate_token = _import_rate_token()
            if rate_token.parse_rate_token(rate) is None:
                raise ReadingNamesError(
                    f"{where} rule {n}: 'rate' must be a reduced token such as c4, 1c or 3c4"
                )
        tolerance = rule.get("rate_tolerance")
        if tolerance is not None:
            if rate is None and split_rated_name(name) is None:
                raise ReadingNamesError(f"{where} rule {n}: 'rate_tolerance' needs a 'rate'")
            if not isinstance(tolerance, (int, float)) or isinstance(tolerance, bool):
                raise ReadingNamesError(f"{where} rule {n}: 'rate_tolerance' must be a number")
            if float(tolerance) <= 0:
                raise ReadingNamesError(f"{where} rule {n}: 'rate_tolerance' must be greater than 0")
        cleaned.append(dict(rule))
    return cleaned


def load_reading_names_arg(text: str) -> dict[int, list[dict[str, Any]]] | list[str]:
    """CLI ``--reading-names`` value: JSON file, JSON object, or comma-separated names."""
    path = Path(text)
    if path.is_file():
        return parse_reading_names_json(path.read_text(encoding="utf-8"))
    stripped = text.strip()
    if stripped.startswith("{"):
        return parse_reading_names_json(stripped)
    # Missing path that looks like a file → clear error.
    if "/" in text or text.endswith(".json") or "\\" in text:
        raise ReadingNamesError(f"reading-names file not found: {text}")
    return parse_reading_name_list(text)


def rules_for_test(
    reading_names: dict[int, list[dict[str, Any]]] | list[str] | None,
    test_id: int,
) -> tuple[list[dict[str, Any]] | None, list[str] | None]:
    """Pick this test's rules or the shared name list from a ``--reading-names`` value."""
    if reading_names is None:
        return None, None
    if isinstance(reading_names, list):
        return None, list(reading_names)
    return reading_names.get(test_id), None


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
    rules: Sequence[Mapping[str, Any]] | None = None,
    names: Sequence[str] | None = None,
    options: ReadingOptions | None = None,
) -> list:
    """Run ``checkup_readings`` with BatBase reading-name rules or a name list.

    With neither ``rules`` nor ``names``, behaviour matches today's default
    (only ``ReadingOptions`` knobs such as ``cycle_policy`` are passed when set).
    """
    checkup = _import_checkup()
    kwargs = _checkup_kwargs(options)
    rule_list = list(rules or [])
    name_list = list(names or [])

    if not rule_list and not name_list:
        return checkup(cell, **kwargs)

    cycle_rules: list[dict[str, Any]] = []
    rate_rules: list[dict[str, Any]] = []

    for rule in rule_list:
        item = dict(rule)
        if item.get("cycles") is not None or item.get("step") is not None:
            cycle_rules.append(item)
        else:
            rate = item.get("rate")
            if rate is None:
                parsed = split_rated_name(item.get("name"))
                if parsed is None:
                    raise ReadingNamesError(f"Rule has no cycles, step, or rate: {item!r}")
                item["rate"] = parsed[1]
            rate_rules.append(item)

    for name in name_list:
        parsed = split_rated_name(name)
        if parsed is None:
            raise ReadingNamesError(f"Not a rated reading name: {name!r}")
        base, token = parsed
        rate_rules.append({"reading": base, "rate": token, "name": name})

    collected: list = []
    rated_capacity_posted = False

    for rule in cycle_rules:
        if rule.get("cycles") is not None:
            cycles = expand_cycles(str(rule["cycles"]))
            if not cycles:
                continue
            chosen = cycles[-1]
        else:
            chosen = _cycle_from_step(getattr(getattr(cell, "data", None), "steps", None), int(rule["step"]))
            if chosen is None:
                continue
        # Explicit cycle: do not pass cycle_policy (cycle wins in cellpy anyway).
        cycle_kwargs = {k: v for k, v in kwargs.items() if k != "cycle_policy"}
        one = checkup(cell, cycle=chosen, **cycle_kwargs)
        matches = _filter_base(one, rule["reading"])
        for reading in matches:
            collected.append(_rename_reading(reading, rule["name"]))
            if rule["reading"] in {"capacity", "charge_capacity"}:
                rated_capacity_posted = True

    if rate_rules:
        _require_rates()
        rates_arg: list[Any] = []
        want: dict[tuple[str, str], str] = {}
        for rule in rate_rules:
            token = str(rule["rate"])
            rate_token = _import_rate_token()
            canonical = rate_token.format_rate_token(rate_token.parse_rate_token(token))
            entry: dict[str, Any] = {"rate": canonical}
            if rule.get("rate_tolerance") is not None:
                entry["rate_tolerance"] = float(rule["rate_tolerance"])
            rates_arg.append(entry)
            want[(str(rule["reading"]), canonical)] = str(rule["name"])

        # Deduplicate identical rate entries while keeping per-rate tolerances.
        seen_tokens: dict[str, dict[str, Any]] = {}
        for entry in rates_arg:
            token = entry["rate"]
            prior = seen_tokens.get(token)
            if prior is None:
                seen_tokens[token] = entry
            elif "rate_tolerance" in entry and "rate_tolerance" not in prior:
                seen_tokens[token] = entry
        rated = checkup(cell, rates=list(seen_tokens.values()), **kwargs)
        for reading in rated:
            parsed = split_rated_name(reading.name)
            if parsed is None:
                # ocv / dc_resistance / anonymous leftovers
                if reading.name in {"ocv", "dc_resistance"}:
                    collected.append(reading)
                elif reading.name in {"capacity", "charge_capacity"} and not rated_capacity_posted:
                    collected.append(reading)
                continue
            base, token = parsed
            key = (base, token)
            if key in want:
                collected.append(_rename_reading(reading, want[key]))
                if base in {"capacity", "charge_capacity"}:
                    rated_capacity_posted = True
            # Unrequested rated sibling (e.g. charge_capacity_c4 when only capacity asked) dropped.

    if cycle_rules and not rate_rules:
        # Still want ocv / dc_resistance from the default cycle choice once.
        extras = checkup(cell, **kwargs)
        for reading in extras:
            if reading.name in {"ocv", "dc_resistance"}:
                collected.append(reading)
            elif (
                reading.name in {"capacity", "charge_capacity"}
                and not rated_capacity_posted
            ):
                collected.append(reading)

    # Stable-ish order: capacities first (as collected), then resistance, then ocv.
    order = {"capacity": 0, "charge_capacity": 1, "dc_resistance": 2, "ocv": 3}

    def sort_key(reading) -> tuple[int, str]:
        parsed = split_rated_name(reading.name)
        base = parsed[0] if parsed else reading.name
        return (order.get(base, 9), reading.name)

    # Deduplicate by name (last wins) then sort.
    by_name: dict[str, Any] = {}
    for reading in collected:
        by_name[reading.name] = reading
    return sorted(by_name.values(), key=sort_key)
