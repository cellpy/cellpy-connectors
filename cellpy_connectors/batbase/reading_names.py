"""BatBase reading-name rules: the ``--reading-names`` format.

BatBase writes ``{test_id: [rules]}`` for ``--reading-names`` when
``CELLPY_READING_NAMES=1``. Each rule is one of:

- ``{"reading", "cycles"|"step", "name"}`` — explicit cycle/step (wins over rate)
- ``{"reading", "rate", "name", optional "rate_tolerance"}`` — measured C-rate

A comma-separated list of rated names (``capacity_3c4,capacity_c4,capacity_c20``)
is also accepted for ad-hoc / explorer extract. Parsing gives a
`ReadingNames`; its rules are `ReadingRule`s, applied by
`cellpy_connectors.processing.readings.extract_checkup_readings`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from cellpy_connectors.client import JsonValue
from cellpy_connectors.processing.reading_rules import RULE_KEYS, ReadingNamesError, ReadingRule, split_rated_name

__all__ = [
    "RULE_KEYS",
    "ReadingNames",
    "load_reading_names_arg",
    "parse_reading_name_list",
    "parse_reading_names_json",
    "rules_for_test",
]


@dataclass(frozen=True)
class ReadingNames:
    """A ``--reading-names`` value: rules per test id, or rated names for every test.

    Exactly one of ``by_test`` (``{test_id: rules}``) and ``names`` is set.
    """

    by_test: Mapping[int, tuple[ReadingRule, ...]] | None = None
    names: tuple[str, ...] | None = None

    def rules_for(self, test_id: int) -> tuple[ReadingRule, ...] | None:
        """This test's rules, or ``None`` (no rules for it, or a name list)."""
        return None if self.by_test is None else self.by_test.get(test_id)

    def single_test_rules(self) -> tuple[ReadingRule, ...] | None:
        """Rules for an extract without a test id: the only test's, else test ``0``'s, else ``None``."""
        if self.by_test is None:
            return None
        if len(self.by_test) == 1:
            return next(iter(self.by_test.values()))
        return self.by_test.get(0)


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
        ReadingRule.rated(name)  # only capacities are rated (#79)
    return names


def parse_reading_names_json(text: str) -> ReadingNames:
    """Parse BatBase ``{test_id: [rules]}`` JSON."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReadingNamesError(f"reading-names JSON is invalid: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReadingNamesError("reading-names JSON must be an object of test id → rules")
    by_test: dict[int, tuple[ReadingRule, ...]] = {}
    for key, rules in payload.items():
        try:
            test_id = int(key)
        except (TypeError, ValueError) as exc:
            raise ReadingNamesError(f"reading-names key {key!r} is not an integer test id") from exc
        by_test[test_id] = _rules(rules, where=f"test {test_id}")
    return ReadingNames(by_test=by_test)


def _rules(rules: JsonValue, *, where: str) -> tuple[ReadingRule, ...]:
    if not isinstance(rules, list):
        raise ReadingNamesError(f"{where}: rules must be a list")
    return tuple(ReadingRule.from_mapping(rule, where=f"{where} rule {n}") for n, rule in enumerate(rules, start=1))


def load_reading_names_arg(text: str) -> ReadingNames:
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
    return ReadingNames(names=tuple(parse_reading_name_list(text)))


def rules_for_test(
    reading_names: ReadingNames | None,
    test_id: int,
) -> tuple[tuple[ReadingRule, ...] | None, tuple[str, ...] | None]:
    """This test's rules, or the shared name list, from a ``--reading-names`` value."""
    if reading_names is None:
        return None, None
    return reading_names.rules_for(test_id), reading_names.names
