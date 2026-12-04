"""Shared pytest fixtures for cellpy-connectors."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _plain_cli_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep Typer/Rich from injecting ANSI into CliRunner output.

    GitHub Actions sets ``GITHUB_ACTIONS=true``, which makes Rich colorize
    help and ``BadParameter`` text (splitting ``--flag`` across escape
    codes). Assertions that look for ``--reading-names`` / ``bad --columns``
    then fail even though the message is present. Force plain output.
    """
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
