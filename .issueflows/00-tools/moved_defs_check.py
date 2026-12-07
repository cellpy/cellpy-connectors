"""Check that a refactor only moved code: every old top-level definition is unchanged.

Copy the package before the change, then compare:

    cp -r cellpy_connectors /tmp/old/
    # ... move code ...
    uv run .issueflows/00-tools/moved_defs_check.py /tmp/old/cellpy_connectors cellpy_connectors \
        --renames "_x->x,_y->y" --skip batbase_results.py

For each top-level function, class, or assignment in the old tree, the tool
looks for a definition with the same name (after ``--renames``) in the new
tree and compares the two ASTs. Import statements are ignored everywhere
(moves change them). Renamed identifiers are also renamed inside the old
code's strings, so docstrings that mention them still match.

Output: one line per definition that is missing or differs, then a count.
Exit 1 when anything is missing or differs; review the listed ones by hand.
``--skip`` names new files to leave out (thin re-export modules).
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path


def _strip_imports(node: ast.AST) -> ast.AST:
    class Strip(ast.NodeTransformer):
        def visit_Import(self, n):
            return None

        def visit_ImportFrom(self, n):
            return None

    return Strip().visit(node)


def _defs(root: Path, skip: set[str]) -> dict[str, list[tuple[str, str]]]:
    """name -> [(file, normalized AST dump)] for every top-level definition."""
    out: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in skip or "__pycache__" in rel:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            else:
                continue
            dump = ast.dump(_strip_imports(node))
            for name in names:
                out.setdefault(name, []).append((rel, dump))
    return out


def _renamed_source(root: Path, renames: dict[str, str], skip: set[str]) -> Path:
    """Write a renamed copy of ``root`` next to it and return its path."""
    if not renames:
        return root
    pattern = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, sorted(renames, key=len, reverse=True))) + r")\b")
    target = root.parent / (root.name + "__renamed")
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if "__pycache__" in rel.parts:
            continue
        out = target / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        out.write_text(pattern.sub(lambda m: renames[m.group(1)], text), encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--renames", default="", help="comma-separated old->new identifier renames")
    parser.add_argument("--skip", action="append", default=[], help="new-tree file to ignore (repeatable)")
    args = parser.parse_args()
    renames = dict(item.strip().split("->") for item in args.renames.split(",") if item.strip())
    old = _defs(_renamed_source(args.old, renames, set()), set())
    new = _defs(args.new, set(args.skip))
    problems = 0
    checked = 0
    for name, entries in sorted(old.items()):
        for rel, dump in entries:
            checked += 1
            candidates = new.get(name, [])
            if not candidates:
                print(f"MISSING  {rel}: {name}")
                problems += 1
            elif not any(d == dump for _, d in candidates):
                where = ", ".join(r for r, _ in candidates)
                print(f"DIFFERS  {rel}: {name} (new: {where})")
                problems += 1
    print(f"{checked} definitions checked, {problems} missing or different")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
