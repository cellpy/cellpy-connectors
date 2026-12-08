"""Connector specs: what ``configure`` collects and which CLI a connector adds.

Connectors are discovered through the ``cellpy_connectors.connectors``
entry-point group; each entry point resolves to a `ConnectorSpec`. This
package declares BatBase the same way, so a connector in another package is
added exactly like a shipped one:

```toml
[project.entry-points."cellpy_connectors.connectors"]
mylims = "mylims_connector:SPEC"
```

Entry points are loaded once, on first use. One that fails to load, is not
a `ConnectorSpec`, has a name other than ``spec.name``, takes a reserved
name, or repeats a loaded name is skipped with a `RuntimeWarning`, so one
broken connector does not take the CLI down. `register` / `unregister` add
specs directly (tests).
"""

from __future__ import annotations

import warnings
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points
from typing import TYPE_CHECKING

from cellpy_connectors.credentials import CredentialField

if TYPE_CHECKING:  # pragma: no cover
    import typer

ENTRY_POINT_GROUP = "cellpy_connectors.connectors"

#: Top-level ``cellpy connectors`` commands a connector name must not shadow.
RESERVED_NAMES = frozenset({"ping", "configure"})

_REGISTRY: dict[str, ConnectorSpec] = {}
_loaded = False


@dataclass(frozen=True, slots=True)
class ConnectorSpec:
    """What one connector contributes.

    Args:
        name: connector name; ``cellpy connectors configure <name>`` and
            ``cellpy connectors <name> …``.
        fields: credentials ``configure`` asks for (may be empty).
        cli: optional factory for the connector's Typer sub-app. Called once
            when the CLI is built, so the connector's CLI code is imported only
            then.
    """

    name: str
    fields: tuple[CredentialField, ...]
    cli: Callable[[], typer.Typer] | None = None


def register(spec: ConnectorSpec) -> None:
    """Add or replace ``spec`` under ``spec.name``."""
    _REGISTRY[spec.name] = spec


def unregister(name: str) -> None:
    """Drop ``name`` if present. Tests use this to leave the registry empty."""
    _REGISTRY.pop(name, None)


def get(name: str) -> ConnectorSpec | None:
    """Return the spec for ``name``, or ``None`` when it is not registered."""
    _ensure_loaded()
    return _REGISTRY.get(name)


def names() -> tuple[str, ...]:
    """Registered connector names, sorted."""
    _ensure_loaded()
    return tuple(sorted(_REGISTRY))


def specs() -> tuple[ConnectorSpec, ...]:
    """Registered specs, sorted by name."""
    _ensure_loaded()
    return tuple(_REGISTRY[name] for name in sorted(_REGISTRY))


def reload() -> None:
    """Forget every spec and read the entry points again (tests)."""
    global _loaded
    _REGISTRY.clear()
    _loaded = False
    _ensure_loaded()


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    for entry_point in entry_points(group=ENTRY_POINT_GROUP):
        problem = _add_from_entry_point(entry_point)
        if problem:
            warnings.warn(
                f"cellpy-connectors: skipped connector {entry_point.name!r} ({entry_point.value}): {problem}",
                RuntimeWarning,
                stacklevel=2,
            )


def _add_from_entry_point(entry_point: EntryPoint) -> str | None:
    """Register one entry point's spec. Returns why it was skipped, else ``None``."""
    try:
        spec = entry_point.load()
    except Exception as exc:  # noqa: BLE001 - any import failure in a plugin is reported, not raised
        return f"failed to load: {type(exc).__name__}: {exc}"
    if not isinstance(spec, ConnectorSpec):
        return f"expected a ConnectorSpec, got {type(spec).__name__}"
    if spec.name != entry_point.name:
        return f"entry point name differs from spec name {spec.name!r}"
    if spec.name in RESERVED_NAMES:
        return "the name is reserved for a built-in command"
    if spec.name in _REGISTRY:
        return "a connector with this name is already registered"
    _REGISTRY[spec.name] = spec
    return None
