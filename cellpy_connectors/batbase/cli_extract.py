"""``cellpy connectors batbase extract``: validation, then load, extract and print (#71).

CLI internals, not API. `plan_extract` checks the options (usage errors exit 2);
`run_extract` opens the file and extracts the readings (a failure exits 1);
`echo_readings` prints them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import typer

from cellpy_connectors.batbase.cli_common import path_map_option, reading_options_from_cli

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.reading_names import ReadingNames
    from cellpy_connectors.processing.reading_rules import ReadingRule
    from cellpy_connectors.processing.readings import ReadingOptions


@dataclass(frozen=True)
class ExtractPlan:
    """What ``extract`` does, once its options are checked."""

    path: Path
    rules: Sequence[ReadingRule] | None
    names: Sequence[str] | None
    options: ReadingOptions
    instrument: str | None

    @property
    def is_cellpy(self) -> bool:
        return self.path.suffix.lower() == ".cellpy" or self.path.name.endswith(".cellpy")


def plan_extract(
    file: str,
    *,
    instrument: str | None,
    reading_names: str | None,
    cycle_policy: str | None,
    rate_tolerance: float | None,
    balance_tolerance: float | None,
    path_map: str | None,
) -> ExtractPlan:
    """Check ``extract``'s options; usage errors exit 2."""
    from cellpy_connectors.batbase.reading_names import load_reading_names_arg
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.paths import local_path
    from cellpy_connectors.processing.readings import ReadingNamesError
    from cellpy_connectors.processing.settings import reading_options_from_env

    mapping = path_map_option(path_map)
    try:
        path = local_path(file, mapping)
        options = reading_options_from_cli(reading_options_from_env(), cycle_policy, rate_tolerance, balance_tolerance)
        names_arg = load_reading_names_arg(reading_names) if reading_names is not None else None
    except (ValueError, ReadingNamesError, ProcessingError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not path.exists():
        _usage_error(f"file not found: {path}")
    rules, names = _rules_or_names(names_arg)
    plan = ExtractPlan(path, rules, names, options, instrument)
    if not plan.is_cellpy and not instrument:
        _usage_error("--instrument is required for raw files")
    return plan


def _usage_error(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(code=2)


def _rules_or_names(names_arg: ReadingNames | None) -> tuple[Sequence[ReadingRule] | None, Sequence[str] | None]:
    """A name list goes to ``names``; a rule map to ``rules`` (a one-test map's, else test 0's)."""
    if names_arg is None:
        return None, None
    if names_arg.names is not None:
        return None, names_arg.names
    rules = names_arg.single_test_rules()
    if rules is None:
        _usage_error("reading-names JSON has several test ids; pass a one-test map or a name list")
    return rules, None


def run_extract(plan: ExtractPlan) -> list[dict[str, Any]]:
    """Open or load the file and extract its readings; any failure exits 1 with its message."""
    from cellpy_connectors.processing.files import default_open_built
    from cellpy_connectors.processing.readings import ReadingNamesError, extract_checkup_readings

    try:
        if plan.is_cellpy:
            cell = default_open_built(plan.path)
        else:
            import cellpy

            cell = cellpy.get(str(plan.path), instrument=plan.instrument)
        readings = extract_checkup_readings(cell, rules=plan.rules, names=plan.names, options=plan.options)
    except ReadingNamesError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # CLI surface: report any failure, exit 1
        typer.echo(f"{type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    return [
        {"name": r.name, "value": r.value, "unit": r.unit, "cycle": getattr(r, "cycle", None), "note": getattr(r, "note", "")}
        for r in readings
    ]


def echo_readings(path: Path, payload: list[dict[str, Any]], *, as_json: bool) -> None:
    """The readings as one JSON object, or one ``name=value unit[ cycle N]`` line each."""
    import json

    if as_json:
        typer.echo(json.dumps({"ok": True, "path": str(path), "readings": payload}, ensure_ascii=False))
        return
    for item in payload:
        cycle = f" cycle {item['cycle']}" if item.get("cycle") is not None else ""
        typer.echo(f"{item['name']}={item['value']:.6g} {item['unit']}{cycle}")
