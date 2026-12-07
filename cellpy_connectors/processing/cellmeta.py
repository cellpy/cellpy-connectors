"""Cell metadata in cellpy terms, and setting it on a loaded cell.

A connector maps its own records to a `CellMetadata`: ``get_kwargs`` for
``cellpy.get`` and the streaming builders, ``meta`` for the cell's meta
objects (`apply_cell_meta`) and the streamed file's ``meta.json``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


#: Keys that identify one BatBase experiment inside a multi-test ``.cellpy``.
#: When ``readings_tests`` maps owner raws to compact ids, these are stamped
#: only onto those compact tests (not every sibling in the file).
IDENTITY_META_KEYS = frozenset({"uuid", "source_uuid", "cell_name", "channel", "tester_id"})


@dataclass(frozen=True)
class CellMetadata:
    """BatBase's cell metadata in cellpy terms.

    ``get_kwargs`` go to ``cellpy.get`` and the streaming builders. ``meta``
    is set on the loaded cell's ``meta_common`` / ``meta_test_dependent`` and
    stamped into ``meta.json``. ``external_id`` is the BatBase experiment pk
    for ``external_links["batbase"]`` when present.
    """

    get_kwargs: dict[str, Any] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
    external_id: str | None = None


def apply_cell_meta(cell, meta: dict[str, Any], *, external_id: str | None = None) -> None:
    """Set ``meta`` on ``meta_common``, else ``meta_test_dependent``. Unknown keys are skipped.

    Core-only TestMeta fields (``uuid``, ``source_uuid``, …) go into
    ``data._provenance`` so ``data.tests`` surfaces them. ``external_id``
    becomes ``external_links["batbase"]`` when cellpy is present.
    """
    data = getattr(cell, "data", None)
    holders = [getattr(data, name, None) for name in ("meta_common", "meta_test_dependent")]
    for key, value in meta.items():
        placed = False
        for holder in holders:
            if holder is not None and hasattr(holder, key):
                setattr(holder, key, value)
                placed = True
                break
        if placed or data is None:
            continue
        # uuid / source_uuid live in Data._provenance (no legacy meta home).
        if key in {"uuid", "source_uuid"}:
            provenance = getattr(data, "_provenance", None)
            if isinstance(provenance, dict):
                provenance[key] = value
    if external_id is not None and data is not None:
        try:
            from cellpy.readers.metadata_sources.contract import ExternalLink

            links = dict(getattr(data, "external_links", None) or {})
            links["batbase"] = ExternalLink(source_name="batbase", external_id=str(external_id))
            data.external_links = links
        except Exception as exc:  # noqa: BLE001 - best-effort link; cellpy versions differ
            logger.debug("batbase: could not set external link on the cell: %s", exc)
