"""Package layout rules (#45): processing is connector-neutral, nothing uses the old paths.

- ``cellpy_connectors.processing`` never imports ``cellpy_connectors.batbase``
  (or the old BatBase module paths);
- no module imports a ``_``-prefixed name from another package module;
- no module grows past the size limit;
- no module imports an old import path (they are deprecated, #64; see
  ``tests/test_old_import_paths.py``);
- importing the BatBase connector or the processing layer does not import cellpy.

The import checks read the source (AST), so lazy imports inside functions count too.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "cellpy_connectors"
MAX_LINES = 620

#: Modules that ``processing/`` must not import (BatBase, under old and new paths).
BATBASE_MODULES = (
    "cellpy_connectors.batbase",
    "cellpy_connectors.batbase_results",
    "cellpy_connectors.batbase_source",
    "cellpy_connectors.batbase_cli",
    "cellpy_connectors.batbase_mcp",
    "cellpy_connectors.reading_names",
)

#: The deprecated old import paths (#45, #64), and the files that hold them.
OLD_PATHS = BATBASE_MODULES[1:]
OLD_PATH_FILES = (
    PACKAGE / "batbase_results.py",
    PACKAGE / "batbase_source.py",
    PACKAGE / "batbase_cli.py",
    PACKAGE / "reading_names.py",
    *sorted((PACKAGE / "batbase_mcp").glob("*.py")),
)


def _modules() -> list[Path]:
    return sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)


def _imports(path: Path) -> list[ast.ImportFrom | ast.Import]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]


def _imported_modules(node: ast.Import | ast.ImportFrom) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    base = node.module or ""
    # ``from cellpy_connectors import batbase`` imports a module too.
    return [base, *(f"{base}.{alias.name}" for alias in node.names)]


def _is_batbase(module: str) -> bool:
    return any(module == m or module.startswith(m + ".") for m in BATBASE_MODULES)


def test_processing_does_not_import_batbase() -> None:
    offenders = [
        f"{path.relative_to(PACKAGE)}:{node.lineno} imports {module}"
        for path in (PACKAGE / "processing").rglob("*.py")
        for node in _imports(path)
        for module in _imported_modules(node)
        if _is_batbase(module)
    ]
    assert offenders == []


def test_no_private_names_imported_across_modules() -> None:
    offenders = [
        f"{path.relative_to(PACKAGE)}:{node.lineno} imports {alias.name} from {node.module}"
        for path in _modules()
        for node in _imports(path)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("cellpy_connectors")
        for alias in node.names
        if alias.name.startswith("_") and alias.name != "__version__"
    ]
    assert offenders == []


def test_no_module_is_too_long() -> None:
    sizes = {str(p.relative_to(PACKAGE)): len(p.read_text(encoding="utf-8").splitlines()) for p in _modules()}
    assert {name: n for name, n in sizes.items() if n > MAX_LINES} == {}


def test_no_module_imports_an_old_path() -> None:
    offenders = [
        f"{path.relative_to(PACKAGE)}:{node.lineno} imports {module}"
        for path in _modules()
        if path not in OLD_PATH_FILES
        for node in _imports(path)
        for module in _imported_modules(node)
        if any(module == m or module.startswith(m + ".") for m in OLD_PATHS)
    ]
    assert offenders == []


def test_batbase_and_processing_import_without_cellpy() -> None:
    modules = ["cellpy_connectors.batbase", "cellpy_connectors.batbase.source", "cellpy_connectors.batbase.cli"]
    modules += [
        f"cellpy_connectors.processing.{p.stem}" for p in (PACKAGE / "processing").glob("*.py") if p.stem != "__init__"
    ]
    modules += ["cellpy_connectors.batbase.processing"]
    code = (
        "import importlib, sys\n"
        f"for name in {modules!r}:\n"
        "    importlib.import_module(name)\n"
        "print(sorted(m for m in sys.modules if m == 'cellpy' or m.startswith('cellpy.')))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"
