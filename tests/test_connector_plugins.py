"""A connector other than BatBase plugs in through an entry point only (#49).

Everything a new connector needs is defined in this test module; no file in
``cellpy_connectors/`` knows about it.
"""

from __future__ import annotations

from collections.abc import Iterator
from importlib.metadata import EntryPoint, entry_points

import pytest
import typer
from typer.testing import CliRunner

from cellpy_connectors import cli, registry
from cellpy_connectors.credentials import CredentialField
from cellpy_connectors.registry import ENTRY_POINT_GROUP, ConnectorSpec

# -- a complete dummy connector -------------------------------------------------

dummy_app = typer.Typer(help="Dummy connector.", no_args_is_help=True, rich_markup_mode=None)


@dummy_app.callback()
def _dummy() -> None:
    """Dummy connector."""


@dummy_app.command()
def hello() -> None:
    """Say hello."""
    typer.echo("hello from dummy")


DUMMY_TOKEN = CredentialField(
    name="Dummy token",
    env_var="CELLPY_DUMMY_TOKEN",
    keyring_service="cellpy-connectors/dummy",
    keyring_username="token",
    prompt="Dummy token",
)
DUMMY_SPEC = ConnectorSpec(name="dummy", fields=(DUMMY_TOKEN,), cli=lambda: dummy_app)

# Objects for the "bad entry point" cases.
NOT_A_SPEC = object()
PING_SPEC = ConnectorSpec(name="ping", fields=())
OTHER_NAME_SPEC = ConnectorSpec(name="other", fields=())


def _broken_cli() -> typer.Typer:
    raise RuntimeError("boom")


BROKEN_CLI_SPEC = ConnectorSpec(name="brokencli", fields=(), cli=_broken_cli)
NOT_TYPER_SPEC = ConnectorSpec(name="nottyper", fields=(), cli=lambda: "not an app")


def _entry_point(name: str, attr: str) -> EntryPoint:
    return EntryPoint(name=name, value=f"{__name__}:{attr}", group=ENTRY_POINT_GROUP)


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[EntryPoint]]:
    """Fake the installed entry points; tests append to the returned list."""
    fake: list[EntryPoint] = []
    monkeypatch.setattr(registry, "entry_points", lambda group: list(fake) if group == ENTRY_POINT_GROUP else [])
    yield fake
    monkeypatch.undo()
    registry.reload()  # back to the real installed connectors


def test_batbase_is_declared_in_the_connector_group() -> None:
    values = {ep.name: ep.value for ep in entry_points(group=ENTRY_POINT_GROUP)}
    assert values.get("batbase") == "cellpy_connectors.batbase.client:SPEC"


def test_dummy_connector_gets_configure_and_its_cli(installed: list[EntryPoint], monkeypatch) -> None:
    installed.append(_entry_point("dummy", "DUMMY_SPEC"))
    registry.reload()
    app = cli.build_app()
    runner = CliRunner()

    help_text = runner.invoke(app, ["--help"]).output
    assert "dummy" in help_text and "batbase" not in help_text

    result = runner.invoke(app, ["dummy", "hello"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "hello from dummy"

    stored: dict[str, str] = {}
    monkeypatch.setattr("cellpy_connectors.credentials.store_secret", lambda field, value: stored.update({field.env_var: value}))
    result = runner.invoke(app, ["configure", "dummy"], input="s3cret\n")
    assert result.exit_code == 0, result.output
    assert stored == {"CELLPY_DUMMY_TOKEN": "s3cret"}
    assert "s3cret" not in result.output


def test_connector_without_cli_is_configurable_only(installed: list[EntryPoint]) -> None:
    installed.append(_entry_point("other", "OTHER_NAME_SPEC"))
    registry.reload()
    assert registry.names() == ("other",)
    result = CliRunner().invoke(cli.build_app(), ["other", "--help"])
    assert result.exit_code != 0  # no sub-app mounted


@pytest.mark.parametrize(
    ("name", "attr", "reason"),
    [
        ("missing", "DOES_NOT_EXIST", "failed to load"),
        ("notspec", "NOT_A_SPEC", "expected a ConnectorSpec"),
        ("renamed", "DUMMY_SPEC", "differs from spec name"),
        ("ping", "PING_SPEC", "reserved"),
    ],
)
def test_bad_entry_point_is_skipped_with_a_warning(
    installed: list[EntryPoint], name: str, attr: str, reason: str
) -> None:
    installed.extend([_entry_point(name, attr), _entry_point("dummy", "DUMMY_SPEC")])
    with pytest.warns(RuntimeWarning, match=reason):
        registry.reload()
    assert registry.names() == ("dummy",)
    result = CliRunner().invoke(cli.build_app(), ["dummy", "hello"])
    assert result.exit_code == 0, result.output


def test_duplicate_name_keeps_the_first(installed: list[EntryPoint]) -> None:
    installed.extend([_entry_point("dummy", "DUMMY_SPEC"), _entry_point("dummy", "DUMMY_SPEC")])
    with pytest.warns(RuntimeWarning, match="already registered"):
        registry.reload()
    assert registry.names() == ("dummy",)


def test_failing_cli_factory_does_not_break_the_cli(installed: list[EntryPoint]) -> None:
    installed.extend([_entry_point("brokencli", "BROKEN_CLI_SPEC"), _entry_point("dummy", "DUMMY_SPEC")])
    registry.reload()
    with pytest.warns(RuntimeWarning, match="boom"):
        app = cli.build_app()
    runner = CliRunner()
    assert runner.invoke(app, ["ping"]).exit_code == 0
    assert runner.invoke(app, ["dummy", "hello"]).exit_code == 0
    assert "brokencli" in registry.names()  # still configurable, only the CLI is missing


def test_a_cli_factory_that_returns_no_typer_app_is_skipped(installed: list[EntryPoint]) -> None:
    installed.extend([_entry_point("nottyper", "NOT_TYPER_SPEC"), _entry_point("dummy", "DUMMY_SPEC")])
    registry.reload()
    with pytest.warns(RuntimeWarning, match="no CLI for connector 'nottyper': its factory returned str, not a typer.Typer"):
        app = cli.build_app()
    assert CliRunner().invoke(app, ["dummy", "hello"]).exit_code == 0


def test_configure_reports_a_secret_that_cannot_be_stored(installed: list[EntryPoint], monkeypatch) -> None:
    from cellpy_connectors.errors import ConnectorError

    installed.append(_entry_point("dummy", "DUMMY_SPEC"))
    registry.reload()

    def locked(field, value):
        raise ConnectorError("keyring is locked")

    monkeypatch.setattr("cellpy_connectors.credentials.store_secret", locked)
    result = CliRunner().invoke(cli.build_app(), ["configure", "dummy"], input="s3cret\n")
    assert result.exit_code == 1
    assert result.stderr == "keyring is locked\n"
    assert "s3cret" not in result.output


def test_configure_with_no_connectors_registered(installed: list[EntryPoint]) -> None:
    registry.reload()
    result = CliRunner().invoke(cli.build_app(), ["configure", "dummy"])
    assert result.exit_code == 1
    assert result.stderr == "Unknown connector 'dummy'. No connectors are registered.\n"
