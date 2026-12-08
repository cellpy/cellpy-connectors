"""Cell metadata in cellpy terms, and setting it on a loaded cell.

A connector maps its own records to a `CellMetadata`: ``get_kwargs`` for
``cellpy.get`` and the streaming builders, ``meta`` for the cell's meta
objects (`apply_cell_meta`) and the streamed file's ``meta.json``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from cellpy_connectors.processing.cellpy_types import HasExternalLinks

logger = logging.getLogger(__name__)


#: Keys that identify one test (experiment) inside a multi-test ``.cellpy``.
#: When ``readings_tests`` maps owner raws to compact ids, these are stamped
#: only onto those compact tests (not every sibling in the file).
IDENTITY_META_KEYS = frozenset({"uuid", "source_uuid", "cell_name", "channel", "tester_id"})


@dataclass(frozen=True)
class CellMetadata:
    """A connector's cell metadata in cellpy terms.

    ``get_kwargs`` go to ``cellpy.get`` and the streaming builders. ``meta``
    is set on the loaded cell's ``meta_common`` / ``meta_test_dependent`` and
    stamped into ``meta.json``. ``external_id`` (the test's id in the
    connector) becomes ``external_links[external_source]`` when both are set.
    """

    get_kwargs: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    external_id: str | None = None
    external_source: str | None = None


def apply_cell_meta(
    cell: object,
    meta: dict[str, Any],
    *,
    external_id: str | None = None,
    external_source: str | None = None,
) -> None:
    """Set ``meta`` on ``meta_common``, else ``meta_test_dependent``. Unknown keys are skipped.

    Core-only TestMeta fields (``uuid``, ``source_uuid``, …) go into
    ``data._provenance`` so ``data.tests`` surfaces them. ``external_id``
    becomes ``external_links[external_source]`` when both are set and cellpy
    is present.
    """
    data = getattr(cell, "data", None)
    if data is None:
        return
    holders = [getattr(data, name, None) for name in ("meta_common", "meta_test_dependent")]
    for key, value in meta.items():
        _place(data, holders, key, value)
    if external_id is not None and external_source is not None:
        _link_cell(data, external_source, str(external_id))


def _place(data: object, holders: list[Any], key: str, value: object) -> None:
    """Set ``key`` on the first holder that has it; ``uuid`` / ``source_uuid`` otherwise go to ``_provenance``."""
    for holder in holders:
        if holder is not None and hasattr(holder, key):
            setattr(holder, key, value)
            return
    # uuid / source_uuid live in Data._provenance (no legacy meta home).
    provenance = getattr(data, "_provenance", None)
    if key in {"uuid", "source_uuid"} and isinstance(provenance, dict):
        provenance[key] = value


def _link_cell(data: HasExternalLinks, source: str, external_id: str) -> None:
    """``data.external_links[source]`` as cellpy's ``ExternalLink``; best effort, logged when it fails."""
    try:
        from cellpy.readers.metadata_sources.contract import ExternalLink

        links = dict(getattr(data, "external_links", None) or {})
        links[source] = ExternalLink(source_name=source, external_id=external_id)
        data.external_links = links
    except Exception as exc:  # noqa: BLE001 - best-effort link; cellpy versions differ
        logger.debug("%s: could not set external link on the cell: %s", source, exc)
