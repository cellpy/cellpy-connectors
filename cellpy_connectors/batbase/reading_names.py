"""BatBase reading-name rules: the ``--reading-names`` format.

BatBase writes ``{test_id: [rules]}`` for ``--reading-names`` when
``CELLPY_READING_NAMES=1``. Each rule is one of:

- ``{"reading", "cycles"|"step", "name"}`` — explicit cycle/step (wins over rate)
- ``{"reading", "rate", "name", optional "rate_tolerance"}`` — measured C-rate

A comma-separated list of rated names (``capacity_3c4,capacity_c4,capacity_c20``)
is also accepted for ad-hoc / explorer extract. The rules are applied by
`cellpy_connectors.processing.readings.extract_checkup_readings`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cellpy_connectors.processing.readings import ReadingNamesError, expand_cycles, import_rate_token, split_rated_name

RULE_KEYS = frozenset({"reading", "name", "cycles", "step", "rate", "rate_tolerance"})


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


def _validate_rules(rules: Any, *, where: str) -> list[dict[str, Any]]:  # noqa: C901 - typed ReadingRule in #43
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
        # Allow name-only when the name itself carries a rate token.
        if cycles is None and step is None and rate is None and split_rated_name(name) is None:
            raise ReadingNamesError(f"{where} rule {n}: give 'cycles', 'step', or 'rate'")
        if cycles is not None:
            expand_cycles(cycles)  # validate
        if step is not None and (
            not isinstance(step, int) or isinstance(step, bool) or step < 1
        ):
            raise ReadingNamesError(f"{where} rule {n}: 'step' must be a step number from 1")
        if rate is not None:
            rate_token = import_rate_token()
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
