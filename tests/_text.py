"""Tiny text helpers for CLI tests."""

from __future__ import annotations

import re

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Strip ANSI escape codes from CLI output for stable assertions."""
    return _ANSI_ESCAPE.sub("", text)
