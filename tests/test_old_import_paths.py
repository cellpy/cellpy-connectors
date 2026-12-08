"""The old import paths (#45) still work, and warn that they go away in 0.4.0 (#64).

This is the only test module that imports them.
"""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from cellpy_connectors._deprecated import REMOVED_IN

#: Old path -> the module(s) its warning points to.
OLD_PATHS = {
    "cellpy_connectors.batbase_results": "cellpy_connectors.processing.* or cellpy_connectors.batbase.*",
    "cellpy_connectors.batbase_source": "cellpy_connectors.batbase.source",
    "cellpy_connectors.batbase_cli": "cellpy_connectors.batbase.cli",
    "cellpy_connectors.reading_names": (
        "cellpy_connectors.processing.readings and cellpy_connectors.batbase.reading_names"
    ),
    "cellpy_connectors.batbase_mcp": "cellpy_connectors.batbase.mcp",
    "cellpy_connectors.batbase_mcp.server": "cellpy_connectors.batbase.mcp.server",
    "cellpy_connectors.batbase_mcp.session": "cellpy_connectors.batbase.mcp.session",
    "cellpy_connectors.batbase_mcp.tools": "cellpy_connectors.batbase.mcp.tools",
}


def _fresh_import(name: str, old: str, monkeypatch: pytest.MonkeyPatch):
    """Import ``name`` as if for the first time and return the module; ``old`` is the path that must warn."""
    for loaded in [m for m in sys.modules if m == name or m.startswith("cellpy_connectors.batbase_mcp")]:
        monkeypatch.delitem(sys.modules, loaded)
    if name != "cellpy_connectors.batbase_mcp" and name.startswith("cellpy_connectors.batbase_mcp"):
        with pytest.warns(DeprecationWarning):  # the parent package warns first
            __import__("cellpy_connectors.batbase_mcp")
    message = f"{old} is deprecated and will be removed in cellpy-connectors {REMOVED_IN}"
    with pytest.warns(DeprecationWarning, match=re.escape(message)) as caught:
        __import__(name)  # like an ``import`` statement, so the warning points here
    module = sys.modules[name]
    assert any(OLD_PATHS[old] in str(w.message) for w in caught)
    assert all(w.filename == __file__ for w in caught), "the warning should point at the importing code"
    return module


@pytest.mark.parametrize("name", sorted(OLD_PATHS))
def test_old_path_warns_and_still_resolves_its_names(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _fresh_import(name, name, monkeypatch)
    for attr in getattr(module, "__all__", ()):
        assert hasattr(module, attr), f"{name}.{attr}"


def test_old_main_module_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _fresh_import("cellpy_connectors.batbase_mcp.__main__", "cellpy_connectors.batbase_mcp", monkeypatch)
    from cellpy_connectors.batbase.mcp.__main__ import main

    assert module.main is main


def test_python_m_old_mcp_path_still_runs_and_warns() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "cellpy_connectors.batbase_mcp", "--help"], capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    assert "usage: batbase-mcp" in out.stdout
    assert f"cellpy_connectors.batbase_mcp is deprecated and will be removed in cellpy-connectors {REMOVED_IN}" in (
        out.stderr
    )


def test_old_results_path_keeps_meta_for_the_batbase_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    # The BatBase repo's .issueflows/00-tools/cellpy_reference_check.py imports it.
    results = _fresh_import("cellpy_connectors.batbase_results", "cellpy_connectors.batbase_results", monkeypatch)
    from cellpy_connectors.processing.read import meta_json

    assert results._meta is meta_json
