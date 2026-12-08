"""BatBase as a cellpy ``MetadataSource`` (cellpy/cellpy-connectors#2, Epic M / M2).

Turns rows of BatBase's ``/api/test-cellpy-journal/`` into cellpy
``MetaRecord`` drafts, so ``c.fetch_meta("batbase", ...)`` can pull mass,
area, nominal capacity and friends onto a cell. Transport and auth live in
`cellpy_connectors.batbase.BatBaseClient`; this module holds no credentials.

Registered under the ``cellpy.metadata_sources`` entry-point group as
``batbase``. cellpy discovers it lazily; importing this module does not import
cellpy, and instantiating the source does not touch the network.

Query kinds (``MetaQuery.kind``):

- ``"cell_name"`` (cellpy's default): the journal row whose ``label`` — or,
  failing that, ``name`` (test name) or the cell's ``device_name`` — equals
  ``key``. Matched client-side over the journal listing (cached per source
  for `JOURNAL_CACHE_SECONDS`), because the API has no filter for it yet.
- ``"tag"``: all rows carrying the cellpy tag ``key``. With
  ``MetaQuery.project`` (BatBase project id) the API filters server-side
  (``cellpy_tag__name`` + ``cellpy_tag__project``); without it the tag is
  looked up by name across the projects you can see. A numeric ``key`` is a
  tag id.
- ``"external_id"``: one journal row by id (``/api/test-cellpy-journal/<id>/``).
- ``"test_name"``: rows whose ``name`` equals ``key``.

Anything else → ``()``.

Field map (declarative, tolerant of missing keys — the API currently returns
the experiment's own columns; the mass / area / loading / nom_cap / cell_type
annotations shown in BatBase's journal table are requested on the API in
ife-bat/batbase#473; until they land, records carry what is there):

    BatBase journal row            -> CellMeta / TestMeta
    mass [mg]                      -> mass [mg]
    total_mass [mg]                -> tot_mass [mg]
    area [cm2]                     -> active_electrode_area [cm2]
    loading [mg/cm2]               -> active_electrode_loading
    nom_cap / nominal_capacity_value (+ nominal_capacity_unit)
                                   -> nom_cap [mAh/g | mAh/cm2 | mAh], nom_cap_specifics
    cell_type (hc/fc/3e/sym)       -> cell_type (half_cell/full_cell/…)
    test_mode (n/i) + cell_type    -> cycle_mode (cathode/full/anode)
    label                          -> cell_name
    comments                       -> comment
    test_schedule                  -> schedule_file_name
    instrument                     -> (kept in MetaRecord.raw only; source_type is provenance)

File pointers (cellpy >= 2.1.5.post7, jepegit/cellpy#1119). ``journal_row_files``
maps ``files[]`` to ``FileRef`` kwargs: ``instrument_loader`` → ``loader``,
empty ``uri`` dropped, BatBase order kept. ``is_primary=False`` raw files stay
in the set (``is_primary`` is not a ``FileRef`` field). A row with no ``files``
yields ``()``.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cellpy_connectors.client import JsonValue
from cellpy_connectors.errors import ConnectorAuthError, ConnectorError

if TYPE_CHECKING:  # pragma: no cover
    from cellpy.readers.metadata_sources import MetaQuery, MetaRecord

    from cellpy_connectors.batbase.client import BatBaseClient

logger = logging.getLogger(__name__)

SOURCE_NAME = "batbase"
JOURNAL_ENDPOINT = "test-cellpy-journal"
TAG_ENDPOINT = "test-cellpy-tag"

#: How long one source instance reuses a fetched journal listing for
#: client-side matching (``cell_name`` / ``test_name`` / unscoped ``tag``).
JOURNAL_CACHE_SECONDS = 300.0

# -- vocabulary --------------------------------------------------------------

_CELL_TYPES = {
    "hc": "half_cell",
    "fc": "full_cell",
    "3e": "three_electrode",
    "sym": "symmetrical",
}

#: BatBase ``nominal_capacity_unit`` -> (factor to cellpy unit, nom_cap_specifics).
#: cellpy's nominal capacity is mAh/g (gravimetric), mAh/cm2 (areal) or mAh (absolute).
_NOM_CAP_UNITS: dict[str, tuple[float, str]] = {
    "mAh/g": (1.0, "gravimetric"),
    "Ah/g": (1000.0, "gravimetric"),
    "mAh/mg": (1000.0, "gravimetric"),
    "Ah/kg": (1.0, "gravimetric"),
    "mAh/cm2": (1.0, "areal"),
    "Ah/cm2": (1000.0, "areal"),
    "mAh/cm3": (1.0, "volumetric"),
    "Ah/cm3": (1000.0, "volumetric"),
    "mAh": (1.0, "absolute"),
    "Ah": (1000.0, "absolute"),
}


def _float(value: JsonValue) -> float | None:
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out):
        return None
    return out


def clean_text(value: JsonValue) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def journal_row_to_meta(row: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Map one BatBase journal row to ``(cell_fields, test_fields)``.

    Pure and cellpy-free so it can be tested without cellpy installed. Only
    keys with a usable value are emitted (the cellpy contract forbids
    ``None`` placeholders).
    """
    cell: dict[str, Any] = _positive_numbers(row)
    test: dict[str, Any] = {}

    nom_cap, specifics = _nominal_capacity(row)
    if nom_cap is not None:
        cell["nom_cap"] = nom_cap
        if specifics:
            cell["nom_cap_specifics"] = specifics

    cell_type_code = clean_text(row.get("cell_type"))
    cell_type = _CELL_TYPES.get(cell_type_code or "", cell_type_code)
    if cell_type:
        cell["cell_type"] = cell_type

    _put_text(cell, "comment", row.get("comments"))
    _put_text(test, "cell_name", row.get("label"))
    cycle_mode = batbase_cycle_mode(clean_text(row.get("test_mode")), cell_type_code)
    if cycle_mode:
        test["cycle_mode"] = cycle_mode
    _put_text(test, "schedule_file_name", row.get("test_schedule"))

    # ``instrument`` (the channel's loader) stays in ``raw``: cellpy's
    # ``source_type`` is load provenance the framework stamps, and the
    # contract forbids a source pre-filling it.
    return cell, test


#: Journal-row numbers → cell fields. 0 or less is "not known": older BatBase
#: reports mass 0 for cells without electrodes, and cellpy divides by it.
_CELL_NUMBERS = (
    ("mass", "mass"),
    ("total_mass", "tot_mass"),
    ("area", "active_electrode_area"),
    ("loading", "active_electrode_loading"),
)

#: File-entry text fields → ``FileRef`` keywords.
_FILE_TEXT = (("mtime", "mtime"), ("checksum", "checksum"), ("instrument_loader", "loader"), ("location", "location"))


def _positive_numbers(row: Mapping[str, Any]) -> dict[str, float]:
    numbers = {target: _float(row.get(source_key)) for source_key, target in _CELL_NUMBERS}
    return {target: value for target, value in numbers.items() if value is not None and value > 0}


def _put_text(out: dict[str, Any], key: str, value: JsonValue) -> None:
    """``out[key]`` = the stripped text of ``value``, unless it is blank."""
    text = clean_text(value)
    if text:
        out[key] = text


def journal_row_files(row: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """Map one journal row's ``files[]`` to ``FileRef`` keyword dicts.

    Pure and cellpy-free. Missing ``files``, ``None``, or a non-list yields
    ``()``. Entries that are not mappings, or whose ``uri`` is empty, are
    skipped. Order is BatBase's list order. ``is_primary`` is not copied:
    a raw file with ``is_primary=False`` is still included.
    """
    payload = row.get("files")
    if not isinstance(payload, list):
        return ()
    refs = (_file_ref(entry) for entry in payload if isinstance(entry, Mapping))
    return tuple(ref for ref in refs if ref is not None)


def _file_ref(entry: Mapping[str, Any]) -> dict[str, Any] | None:
    """One ``files[]`` entry as ``FileRef`` keywords; ``None`` without a ``uri``."""
    uri = clean_text(entry.get("uri"))
    if not uri:
        return None
    ref: dict[str, Any] = {"kind": clean_text(entry.get("kind")) or "", "uri": uri, "order": int(entry.get("order") or 0)}
    size = entry.get("size")
    if size is not None and size != "":
        ref["size"] = size
    for source_key, target in _FILE_TEXT:
        _put_text(ref, target, entry.get(source_key))
    return ref


def _nominal_capacity(row: Mapping[str, Any]) -> tuple[float | None, str | None]:
    unit = clean_text(row.get("nominal_capacity_unit"))
    value = _float(row.get("nominal_capacity_value"))
    if value is None:
        # ``nom_cap`` is the journal-table annotation (experiment value, else
        # the electrode's areal capacity). Trust it only with a known unit.
        value = _float(row.get("nom_cap"))
    if value is None:
        return None, None
    if unit is None:
        return value, None
    conversion = _NOM_CAP_UNITS.get(unit)
    if conversion is None:
        logger.debug("batbase: nominal capacity unit %r not mapped; passing value through", unit)
        return value, None
    factor, specifics = conversion
    return value * factor, specifics


def batbase_cycle_mode(test_mode: str | None, cell_type_code: str | None) -> str | None:
    if test_mode is None:
        return None
    mode = test_mode.lower()
    if mode.startswith("i"):  # "i" / "inverted (anode mode)"
        return "anode"
    if mode.startswith("n"):  # "n" / "normal"
        return "full_cell" if cell_type_code == "fc" else "cathode"
    return None


# -- the source ----------------------------------------------------------------


@dataclass
class _Cached:
    rows: list[dict[str, Any]]
    at: float


class BatBaseMetadataSource:
    """cellpy ``MetadataSource`` over `BatBaseClient`.

    Args:
        client: a configured `BatBaseClient`. Built lazily from the
            environment / keyring on first use when omitted, so the registry
            can instantiate the source without credentials being present.
        client_factory: alternative to ``client``; called once on first use.
        cache_seconds: journal-listing cache lifetime for client-side matches.
    """

    name = SOURCE_NAME

    def __init__(
        self,
        client: BatBaseClient | None = None,
        *,
        client_factory: Callable[[], BatBaseClient] | None = None,
        cache_seconds: float = JOURNAL_CACHE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._client_factory = client_factory
        self.cache_seconds = cache_seconds
        self._clock = clock
        self._journal: _Cached | None = None

    # -- plumbing ---------------------------------------------------------
    @property
    def client(self) -> BatBaseClient:
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                from cellpy_connectors.batbase.client import BatBaseClient

                self._client = BatBaseClient()
        return self._client

    def invalidate(self) -> None:
        """Drop the cached journal listing."""
        self._journal = None

    def _journal_rows(self) -> list[dict[str, Any]]:
        now = self._clock()
        if self._journal is not None and now - self._journal.at < self.cache_seconds:
            return self._journal.rows
        rows = _dict_rows(self.client.get_all(JOURNAL_ENDPOINT))
        self._journal = _Cached(rows, now)
        return rows

    def _record(self, row: Mapping[str, Any]) -> MetaRecord:
        from cellpy.readers.metadata_sources import FileRef, MetaRecord

        cell, test = journal_row_to_meta(row)
        row_id = row.get("id")
        return MetaRecord(
            source_name=self.name,
            external_id=str(row_id) if row_id is not None else None,
            source_uri=(
                f"{self.client.base_url}api/{JOURNAL_ENDPOINT}/{row_id}/" if row_id is not None else None
            ),
            cell=cell,
            test=test,
            raw=dict(row),
            files=tuple(FileRef(**kwargs) for kwargs in journal_row_files(row)),
        )

    # -- contract ---------------------------------------------------------
    def fetch(self, query: MetaQuery) -> tuple[MetaRecord, ...]:
        """Look up journal rows for ``query``; ``()`` when nothing matches.

        Raises:
            MetadataSourceAuthError: BatBase refused the credentials (never
                swallowed by cellpy's null object).
            MetadataSourceError: BatBase unreachable or answered nonsense
                (cellpy degrades this to an empty layer unless ``strict``).
        """
        from cellpy.readers.metadata_sources import (
            MetadataSourceAuthError,
            MetadataSourceError,
        )

        key = (query.key or "").strip() if query.key is not None else ""
        if not key:
            return ()
        try:
            rows = self._rows_for(query.kind, key, query.project)
        except ConnectorAuthError as exc:
            raise MetadataSourceAuthError(f"batbase: {exc}") from exc
        except ConnectorError as exc:
            raise MetadataSourceError(f"batbase: {exc}") from exc
        return tuple(self._record(row) for row in rows)

    def _rows_for(self, kind: str, key: str, project: str | None) -> list[dict[str, Any]]:
        lookups: dict[str, Callable[[str], list[dict[str, Any]]]] = {
            "external_id": self._rows_for_external_id,
            "tag": lambda tag: self._rows_for_tag(tag, project),
            "cell_name": self._rows_for_cell_name,
            "test_name": self._rows_for_test_name,
        }
        lookup = lookups.get(kind)
        if lookup is None:
            logger.debug("batbase: query kind %r not supported", kind)
            return []
        return lookup(key)

    def _rows_for_external_id(self, key: str) -> list[dict[str, Any]]:
        if not key.isdigit():
            return []
        try:
            row = self.client.get(f"{JOURNAL_ENDPOINT}/{key}")
        except ConnectorError as exc:
            if _is_not_found(exc):
                return []
            raise
        return [row] if isinstance(row, dict) else []

    def _rows_for_cell_name(self, key: str) -> list[dict[str, Any]]:
        """Rows whose ``label`` is ``key``; failing that, whose ``name`` or ``device_name`` is."""
        rows = self._journal_rows()
        hits = [r for r in rows if clean_text(r.get("label")) == key]
        return hits or [r for r in rows if key in (clean_text(r.get("name")), clean_text(r.get("device_name")))]

    def _rows_for_test_name(self, key: str) -> list[dict[str, Any]]:
        return [r for r in self._journal_rows() if clean_text(r.get("name")) == key]

    def _rows_for_tag(self, key: str, project: str | None) -> list[dict[str, Any]]:
        if key.isdigit():
            return _dict_rows(self.client.get_all(JOURNAL_ENDPOINT, cellpy_tag=int(key)))
        if project:
            return _dict_rows(self.client.get_all(JOURNAL_ENDPOINT, cellpy_tag__name=key, cellpy_tag__project=project))
        # No project scope: resolve the tag name across visible projects.
        return _unique_by_id(self.client.get_all(JOURNAL_ENDPOINT, cellpy_tag=tag_id) for tag_id in self._tag_ids_named(key))

    def _tag_ids_named(self, name: str) -> list[Any]:
        return [tag["id"] for tag in _dict_rows(self.client.get_all(TAG_ENDPOINT)) if clean_text(tag.get("name")) == name]


def _dict_rows(rows: Iterable[Any]) -> list[dict[str, Any]]:
    """The rows of an API listing that are objects."""
    return [row for row in rows if isinstance(row, dict)]


def _unique_by_id(listings: Iterable[Iterable[Any]]) -> list[dict[str, Any]]:
    """The rows of several listings, in order, each ``id`` once."""
    rows: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for listing in listings:
        for row in _dict_rows(listing):
            if row.get("id") not in seen:
                seen.add(row.get("id"))
                rows.append(row)
    return rows


def _is_not_found(exc: ConnectorError) -> bool:
    return exc.status_code == 404
