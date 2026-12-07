"""Old import path; the code moved to `cellpy_connectors.processing.readings` and `cellpy_connectors.batbase.reading_names` (#45).

Kept so existing imports keep working. New code imports from the new
modules.
"""

from __future__ import annotations

from cellpy_connectors.batbase.reading_names import (
    RULE_KEYS,
    ReadingNames,
    load_reading_names_arg,
    parse_reading_name_list,
    parse_reading_names_json,
    rules_for_test,
)
from cellpy_connectors.processing.readings import (
    BALANCE_TOLERANCE_ENV_VAR,
    CYCLE_POLICY_ENV_VAR,
    RATE_TOLERANCE_ENV_VAR,
    ReadingNamesError,
    ReadingOptions,
    ReadingRule,
    checkup_supports,
    expand_cycles,
    extract_checkup_readings,
    split_rated_name,
)

__all__ = [
    "BALANCE_TOLERANCE_ENV_VAR",
    "CYCLE_POLICY_ENV_VAR",
    "RATE_TOLERANCE_ENV_VAR",
    "RULE_KEYS",
    "ReadingNames",
    "ReadingNamesError",
    "ReadingOptions",
    "ReadingRule",
    "checkup_supports",
    "expand_cycles",
    "extract_checkup_readings",
    "load_reading_names_arg",
    "parse_reading_name_list",
    "parse_reading_names_json",
    "rules_for_test",
    "split_rated_name",
]
