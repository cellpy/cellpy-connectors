"""Typer group mounted on ``cellpy connectors`` via ``cellpy.cli_plugins``.

`build_app` creates the group: the built-in ``ping`` and ``configure``
commands, plus one sub-app per registered connector that has a CLI
(``ConnectorSpec.cli``; see `cellpy_connectors.registry`). cellpy imports
``app``, so the connectors' sub-apps are mounted at import time.
"""

from __future__ import annotations

import warnings

import typer

from cellpy_connectors import registry

PING_MESSAGE = "cellpy-connectors: ok"



def _connectors() -> None:
    """Connector commands."""


def ping() -> None:
    """Prove the cellpy CLI plugin hook is alive."""
    typer.echo(PING_MESSAGE)


def configure(name: str) -> None:
    """Store a connector's credentials in the OS keyring.

    Headless runs should set the connector's environment variables instead
    of calling this command. Values typed here are not printed.
    """
    from cellpy_connectors.credentials import store_secret
    from cellpy_connectors.errors import ConnectorError
    spec = registry.get(name)
    if spec is None:
        known = registry.names()
        if known:
            typer.echo(
                f"Unknown connector {name!r}. Known: {', '.join(known)}",
                err=True,
            )
        else:
            typer.echo(
                f"Unknown connector {name!r}. No connectors are registered.",
                err=True,
            )
        raise typer.Exit(code=1)

    for field in spec.fields:
        value = typer.prompt(field.prompt, hide_input=True)
        try:
            store_secret(field, value)
        except ConnectorError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"Stored credentials for {name} in the OS keyring.")


def build_app() -> typer.Typer:
    """The ``cellpy connectors`` group with every registered connector mounted.

    A connector whose CLI factory fails, or returns something other than a
    Typer app, is skipped with a `RuntimeWarning`; the rest still works.
    """
    root = typer.Typer(
        name="connectors",
        help="Connector commands.",
        no_args_is_help=True,
        add_completion=False,
        # Plain text: BatBase parses CLI stdout/stderr; Rich markup splits
        # ``--flags`` across ANSI codes under GitHub Actions and breaks logs/tests.
        rich_markup_mode=None,
    )
    root.callback()(_connectors)
    root.command()(ping)
    root.command()(configure)
    for spec in registry.specs():
        if spec.cli is None:
            continue
        try:
            sub_app = spec.cli()
        except Exception as exc:  # noqa: BLE001 - one broken connector must not take the CLI down
            warnings.warn(
                f"cellpy-connectors: no CLI for connector {spec.name!r}: {type(exc).__name__}: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        if not isinstance(sub_app, typer.Typer):
            warnings.warn(
                f"cellpy-connectors: no CLI for connector {spec.name!r}: "
                f"its factory returned {type(sub_app).__name__}, not a typer.Typer",
                RuntimeWarning,
                stacklevel=2,
            )
            continue
        root.add_typer(sub_app, name=spec.name)
    return root


app = build_app()
