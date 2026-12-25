"""``cellpy connectors batbase process``: validation and setup, then the loop and its output (#71).

CLI internals, not API. `plan_process` checks the options (usage errors exit 2)
and builds the settings; `run_process` processes each test and prints one line
(or one JSON object) per result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from cellpy_connectors.batbase.cli_common import fail_on, path_map_option, reading_options_from_cli

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.processing import BatBaseApi
    from cellpy_connectors.batbase.reading_names import ReadingNames
    from cellpy_connectors.processing.backend import CellpyBackend
    from cellpy_connectors.processing.counter_resets import CounterRules
    from cellpy_connectors.processing.ingest import CellpyTargetSpec
    from cellpy_connectors.processing.pipeline import ProcessResult, ProcessSettings


@dataclass(frozen=True)
class ProcessPlan:
    """What ``process`` does, once its options are checked."""

    test_ids: tuple[int, ...]
    source: str
    targets: dict[int, CellpyTargetSpec]
    names: ReadingNames | None
    settings: ProcessSettings
    as_json: bool
    rpt_recipes: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    counter_rules: CounterRules = field(default_factory=dict)

    @property
    def dry_run(self) -> bool:
        return self.settings.dry_run

    @property
    def scope(self) -> str:
        """The OAuth2 scope to ask for: a dry run only reads."""
        return "read" if self.dry_run else "read write"


def plan_process(
    test_ids: list[int],
    *,
    source: str,
    path_map: str | None,
    dry_run: bool,
    reading_names: str | None,
    cycle_policy: str | None,
    rate_tolerance: float | None,
    balance_tolerance: float | None,
    cellpy_targets: str | None,
    cellpy_root: str | None,
    as_json: bool,
    rpt_recipes: str | None = None,
    counter_resets: str | None = None,
) -> ProcessPlan:
    """Check ``process``'s options and build its settings; usage errors exit 2."""
    from cellpy_connectors.processing.pipeline import ProcessSettings
    from cellpy_connectors.processing.settings import ProcessingSettings

    mapping = path_map_option(path_map, hint="--path-map")
    try:
        processing = ProcessingSettings.from_env()
        options = reading_options_from_cli(processing.reading, cycle_policy, rate_tolerance, balance_tolerance)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    names = _reading_names(reading_names)
    targets = _targets(cellpy_targets, test_ids)
    settings = ProcessSettings(
        path_map=mapping,
        dry_run=dry_run,
        cellpy_root=Path(cellpy_root) if cellpy_root else None,
        memory=processing.memory,
        reading=options,
        soc=processing.soc,
    )
    return ProcessPlan(
        tuple(test_ids),
        source,
        targets,
        names,
        settings,
        as_json,
        load_rpt_recipes_arg(rpt_recipes),
        load_counter_resets_arg(counter_resets),
    )


def load_counter_resets_arg(option: str | None) -> CounterRules:
    """``--counter-resets``: a JSON file (or object) {raw file uri: [counter rule]}."""
    import json

    from cellpy_connectors.processing.counter_resets import parse_counter_rules

    if option is None:
        return {}
    path = Path(option)
    try:
        return parse_counter_rules(json.loads(path.read_text(encoding="utf-8") if path.is_file() else option))
    except (OSError, ValueError) as exc:
        raise typer.BadParameter(f"not readable counter resets: {exc}", param_hint="--counter-resets") from exc


def load_rpt_recipes_arg(option: str | None) -> dict[int, list[dict[str, Any]]]:
    """``--rpt-recipes``: a JSON file (or object) {test id: [cellpy recipe dict]}."""
    import json

    if option is None:
        return {}
    path = Path(option)
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else option
        data = json.loads(text)
        if not isinstance(data, dict) or not all(isinstance(v, list) for v in data.values()):
            raise ValueError("expected {test id: [recipe, ...]}")
        return {int(key): [dict(item) for item in value] for key, value in data.items()}
    except (OSError, ValueError, TypeError) as exc:
        raise typer.BadParameter(f"not readable RPT recipes: {exc}", param_hint="--rpt-recipes") from exc


def _reading_names(option: str | None) -> ReadingNames | None:
    from cellpy_connectors.batbase.reading_names import load_reading_names_arg
    from cellpy_connectors.processing.readings import ReadingNamesError

    if option is None:
        return None
    try:
        return load_reading_names_arg(option)
    except ReadingNamesError as exc:
        raise typer.BadParameter(str(exc), param_hint="--reading-names") from exc


def _targets(option: str | None, test_ids: list[int]) -> dict[int, CellpyTargetSpec]:
    from cellpy_connectors.batbase.worker_input import parse_cellpy_targets, read_targets_text

    if option is None:
        return {}
    try:
        return parse_cellpy_targets(read_targets_text(option), test_ids)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--cellpy-targets") from exc


def run_process(plan: ProcessPlan, client: BatBaseApi, backend: CellpyBackend) -> int:
    """Process each test and print its results; returns how many failed. An auth error exits 1."""
    from cellpy_connectors.batbase.processing import BatBaseProcessingSource, reading_extract, rpt_hook
    from cellpy_connectors.processing.pipeline import process_test

    source = BatBaseProcessingSource(client, label=plan.source)
    failed = 0
    for test_id in plan.test_ids:
        with fail_on():
            result = process_test(
                source,
                backend,
                test_id,
                target=plan.targets.get(test_id),
                extract=reading_extract(plan.names, test_id, plan.settings.reading),
                settings=plan.settings,
                rpt=rpt_hook(plan.rpt_recipes.get(test_id)),
                counter_rules=plan.counter_rules,
            )
        for item in (result, *result.companion_results):
            failed += not item.ok
            echo_process_result(item, as_json=plan.as_json, dry_run=plan.dry_run)
    return failed


def echo_process_result(item: ProcessResult, *, as_json: bool, dry_run: bool) -> None:
    """One result: its JSON, ``test N: posted …`` on stdout, or ``test N: <error>`` on stderr."""
    import json

    if as_json:
        typer.echo(json.dumps(item.as_dict(), ensure_ascii=False))
        return
    if not item.ok:
        typer.echo(f"test {item.test_id}: {item.error}", err=True)
        return
    if item.rpt is not None and item.has_rpt_blocks:
        action = "would post" if dry_run else "posted"
        typer.echo(f"test {item.test_id}: {action} {len(item.rpt['blocks'])} RPT block(s)")
        return
    readings: list[dict[str, Any]] = item.readings
    values = ", ".join(f"{r['name']}={r['value']:.6g} {r['unit']}" for r in readings) or "no readings"
    action = "would post" if dry_run else "posted"
    wrote = f" wrote {item.cellpy.path}" if item.cellpy and item.cellpy.written else ""
    no_rpt = "no RPT found, " if item.rpt is not None else ""
    typer.echo(f"test {item.test_id}: {no_rpt}{action} {values}{wrote}")
