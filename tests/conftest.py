"""Shared pytest fixtures for cellpy-connectors."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _plain_cli_output(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prefer plain Typer/Rich output in CliRunner (see also rich_markup_mode=None)."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
