"""Helpers shared by the BatBase CLI commands (#71). CLI internals, not API.

`cellpy_connectors.batbase.cli` declares the commands and their options; the
work of ``process``, ``extract`` and ``read`` is in ``cli_process``,
``cli_extract`` and ``cli_read``. Heavy imports stay inside functions, so
importing the CLI does not import cellpy.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

import typer

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.processing.readings import ReadingOptions


@contextmanager
def fail_on(*errors: type[Exception]) -> Iterator[None]:
    """Report one of ``errors`` (default `ConnectorError`) on stderr and exit 1."""
    from cellpy_connectors.errors import ConnectorError

    caught = errors or (ConnectorError,)
    try:
        yield
    except caught as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc


def path_map_option(option: str | None, *, hint: str | None = None) -> list[tuple[str, str]]:
    """``--path-map``, else ``$CELLPY_BATBASE_PATH_MAP``, parsed; a bad map is a usage error."""
    from cellpy_connectors.batbase.settings import BatBaseSettings

    try:
        return BatBaseSettings.from_env().path_map(option)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint=hint) from exc


def reading_options_from_cli(
    env: ReadingOptions,
    cycle_policy: str | None,
    rate_tolerance: float | None,
    balance_tolerance: float | None,
) -> ReadingOptions:
    """Merge CLI reading knobs over the environment's (``env``, `ReadingOptions`); CLI wins when set."""
    from cellpy_connectors.processing.readings import ReadingOptions

    return ReadingOptions(
        cycle_policy=cycle_policy if cycle_policy is not None else env.cycle_policy,
        rate_tolerance=rate_tolerance if rate_tolerance is not None else env.rate_tolerance,
        balance_tolerance=(
            balance_tolerance if balance_tolerance is not None else env.balance_tolerance
        ),
    )
