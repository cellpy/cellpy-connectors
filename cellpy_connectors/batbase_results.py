"""Process BatBase tests with cellpy, and read ``.cellpy`` files back.

The results half of Epic M stage M3 (jepegit/cellpy#783). The metadata half,
``SupportsMetadataPush.register``, is a different thing: it would push a
cell's description, while this posts numbers measured in one test.

For each BatBase test id:

1. GET ``api/test-experiment/<id>/``. Its ``files`` list (``TestDataFile``)
   says where the raw files are and which cellpy loader reads them
   (``effective_instrument_loader``, else ``instrument_loader``).
2. Map each ``uri`` to a local path (``path_map``; see `parse_path_map`).
   One raw file is loaded with ``cellpy.get``. Several raw files, one raw
   file at or above ``CELLPY_CONNECTORS_STREAM_MIN_MIB`` (`MemoryPolicy`), and
   every cell-level create / rebuild / append (``plan_ingest``, #20), go
   through ``cellpy.readers.streaming`` instead, which writes the ``.cellpy``
   file without holding the merged raw data in memory (jepegit/cellpy#1234).
   A ``pec_csv`` raw file at or above ``CELLPY_CONNECTORS_CHUNK_MIN_MIB`` is
   also read in row chunks (``chunk_rows``, jepegit/cellpy#1240), so one big
   export never sits in memory whole.
   Both get the test's cell metadata (cycle mode, mass, area, nominal
   capacity; `cell_metadata`), so CE and C-rates use the right basis.
3. Pick the readings with ``cellpy.utils.readings.checkup_readings``
   (capacity Ah, dc_resistance mOhm, ocv V). Optional ``reading_names`` /
   ``ReadingOptions`` pass BatBase rated names into ``rates=`` / cycle pick
   (``cellpy_connectors.reading_names``).
4. Add state-of-charge columns to the summary (`add_soc_columns`, cellpy
   ``add_soc``): ``soc_start`` / ``soc_end`` (%) and the Ah-balance columns,
   from the test's nominal capacity. A cell-level (``campaign``) file counts
   one state of charge across all its tests (``carry_across_tests``). Skipped,
   never failed, when the test has
   no nominal capacity or cellpy cannot add them (``soc`` in the result);
   ``CELLPY_CONNECTORS_SOC=off`` turns it off. The count is reset at each
   reference performance test (``CELLPY_CONNECTORS_SOC_REANCHOR``, default
   ``rpt`` with a C/20 recipe, `soc_reanchor`) so it does not drift over a
   long campaign. Without cellpy support, or when re-anchoring fails, the
   columns are added without it and ``soc["reanchor"]`` says why.
5. When a ``.cellpy`` target is set, write that file atomically (callers
   register it).
6. POST the readings to ``api/test-observation/bulk/`` with a ``source``.
   BatBase keeps one reading per (test, name, source), so processing again
   updates. A failed write skips the post. ``dry_run`` skips the post (and
   the write); ``batbase extract`` returns readings JSON without an API post.

``read`` prints summary, steps, or metadata from an existing ``.cellpy`` file.
``--file`` and test ids print column-oriented JSON. ``--files`` is the shape
BatBase's worker calls: one row-oriented JSON line per test id, and no API
call. ``read`` does not write and does not post.

cellpy is imported lazily: this package still does not depend on it at
runtime. Processing needs cellpy with ``cellpy.utils.readings``, and
multi-file or cell-level processing needs ``cellpy.readers.streaming``.
"""

from __future__ import annotations

import inspect
import json
import logging
import math
import os
import re
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

from cellpy_connectors.batbase_source import _cycle_mode, _text
from cellpy_connectors.errors import ConnectorError

logger = logging.getLogger(__name__)

DEFAULT_SOURCE = "cellpy-checkup"
PATH_MAP_ENV_VAR = "CELLPY_BATBASE_PATH_MAP"
BULK_ENDPOINT = "test-observation/bulk"


class ProcessingError(ConnectorError):
    """A test could not be processed (no raw files, no loader, file missing, ...)."""


@dataclass
class ProcessResult:
    """What happened to one test."""

    test_id: int
    files: list[str] = field(default_factory=list)
    loader: str | None = None
    readings: list[dict[str, Any]] = field(default_factory=list)
    answer: dict[str, Any] | None = None
    error: str | None = None
    raw_inputs: list[dict[str, Any]] = field(default_factory=list)
    cellpy: dict[str, Any] | None = None
    companion_results: list[ProcessResult] = field(default_factory=list)
    largest_raw_mib: float | None = None
    total_raw_mib: float | None = None
    estimated_peak_rss_mib: float | None = None
    ingest: dict[str, Any] | None = None
    soc: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "ok": self.ok,
            "files": self.files,
            "loader": self.loader,
            "readings": self.readings,
            "answer": self.answer,
            "error": self.error,
            "raw_inputs": self.raw_inputs,
            "cellpy": self.cellpy,
            "largest_raw_mib": self.largest_raw_mib,
            "total_raw_mib": self.total_raw_mib,
            "estimated_peak_rss_mib": self.estimated_peak_rss_mib,
            "ingest": self.ingest,
            "soc": self.soc,
        }


STREAM_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_STREAM_MIN_MIB"
ISOLATE_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_ISOLATE_MIN_MIB"
RSS_FACTOR_ENV_VAR = "CELLPY_CONNECTORS_RSS_FACTOR"
CHUNK_ROWS_ENV_VAR = "CELLPY_CONNECTORS_CHUNK_ROWS"
CHUNK_MIN_MIB_ENV_VAR = "CELLPY_CONNECTORS_CHUNK_MIN_MIB"
PASSTHROUGH_ENV_VAR = "CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS"
SOC_ENV_VAR = "CELLPY_CONNECTORS_SOC"
#: ``rpt`` (default), ``deep_discharge``, ``full_charge`` or ``off``: where cellpy resets the
#: coulomb count (``add_soc(reanchor=...)``, jepegit/cellpy#1276).
SOC_REANCHOR_ENV_VAR = "CELLPY_CONNECTORS_SOC_REANCHOR"
#: The RPT recipe for ``rpt``: a cellpy recipe name (``c20_25c``, or one from ``[rpt].definitions``)
#: or a JSON recipe document. Unset: `DEFAULT_SOC_RPT`.
SOC_RPT_ENV_VAR = "CELLPY_CONNECTORS_SOC_RPT"
#: JSON object of extra ``add_soc`` re-anchor keywords (`SOC_REANCHOR_OPTIONS`).
SOC_REANCHOR_OPTIONS_ENV_VAR = "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS"
SOC_REANCHOR_MODES = ("rpt", "deep_discharge", "full_charge")
SOC_REANCHOR_OPTIONS = frozenset(
    {
        "reanchor_state",
        "reanchor_fraction",
        "reanchor_reference",
        "reanchor_window",
        "reanchor_min_gap",
        "reanchor_rpt_role",
    }
)
#: Slow C/20 charge and discharge, any temperature. cellpy's builtin ``c20_25c`` also filters on
#: ``temperature_mean`` and raises when the summary has none (PEC campaign files do not).
DEFAULT_SOC_RPT: dict[str, Any] = {
    "schema": 1,
    "name": "c20_any_temp",
    "version": 1,
    "rate_tolerance": 0.01,
    "temperature": None,
    "temperature_delta": 1.0,
    "max_gap": 0,
    "isolate_cycles": False,
    "roles": [
        {
            "name": "capacity",
            "charge_rate": "c20",
            "discharge_rate": "c20",
            "curves": True,
            "required": True,
            "variables": ["discharge_capacity", "charge_capacity", "ir_discharge", "ir_charge"],
        }
    ],
}
DEFAULT_STREAM_MIN_MIB = 256.0
#: Peak RSS of one ``pec_csv`` ``cellpy.get`` is ~11.6x the file size (362 MiB -> ~4.2 GiB).
DEFAULT_RSS_FACTOR = 12.0
#: Rows per chunk when cellpy reads one big ``pec_csv`` export in chunks (jepegit/cellpy#1240).
DEFAULT_CHUNK_ROWS = 200_000
DEFAULT_CHUNK_MIN_MIB = DEFAULT_STREAM_MIN_MIB
#: The only loader ``chunk_rows`` and ``passthrough_columns`` apply to; cellpy refuses
#: ``chunk_rows`` for any other.
PEC_CSV = "pec_csv"
#: Chunked peak RSS ≈ base + per 1000 chunk rows + per MiB of file. Fitted (slightly high)
#: to jepegit/cellpy#1240: a 1.4 GiB export at 200 000 rows peaks at ~1.3 GiB with every
#: column and ~0.7 GiB core-only (``passthrough_columns=[]``).
_CHUNKED_RSS_BASE_MIB = 500.0
_CHUNKED_RSS_MIB_PER_K_ROWS = 4.0
_CHUNKED_RSS_MIB_PER_K_ROWS_CORE = 1.0
_CHUNKED_RSS_PER_FILE_MIB = 0.12
_MIB = 1024 * 1024
_OFF = ("", "off", "none", "never")


def _threshold(text: str | None, default: float | None, name: str) -> float | None:
    if text is None:
        return default
    if text.strip().lower() in _OFF:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number of MiB or 'off', got {text!r}.") from None
    if value < 0 or math.isnan(value):
        raise ValueError(f"{name} must be >= 0, got {text!r}.")
    return value


def _rows(text: str | None, default: int | None, name: str) -> int | None:
    if text is None:
        return default
    if text.strip().lower() in _OFF:
        return None
    try:
        value = int(text.strip().replace("_", ""))
    except ValueError:
        raise ValueError(f"{name} must be a whole number of rows or 'off', got {text!r}.") from None
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {text!r}.")
    return value


def _passthrough(text: str | None) -> tuple[str, ...] | None:
    """``None`` / blank / ``all`` keeps every column, ``none`` keeps only core ones, else a name list."""
    if text is None or text.strip().lower() in ("", "all"):
        return None
    if text.strip().lower() == "none":
        return ()
    return tuple(name.strip() for name in text.split(",") if name.strip())


@dataclass(frozen=True)
class MemoryPolicy:
    """When ``process_test`` streams, chunks or isolates a build, keyed on the largest raw file.

    ``stream_min_mib``: a test whose largest raw file is at least this big goes
    through ``build_cellpy_file`` even when it is a single file without an
    ingest mode (``None`` = only multi-file / cell-level ingests stream).
    ``isolate_min_mib``: at least this big, the streamed build runs in a
    spawned child process (``None`` = never). The child returns its memory
    when it exits and an out-of-memory kill fails only that test; it does not
    lower the peak of loading one big file. ``rss_factor``: peak RSS estimate
    as a multiple of the largest raw file.

    ``chunk_rows`` / ``chunk_min_mib`` (``pec_csv`` only): at or above
    ``chunk_min_mib`` the streamed build or append reads each raw file
    ``chunk_rows`` rows at a time (jepegit/cellpy#1240), so peak memory follows
    ``chunk_rows`` instead of the file; this implies streaming. ``None`` for
    either = never chunk. ``passthrough_columns`` (``pec_csv`` only): ``None``
    keeps every column of the export in the raw frame, ``()`` only cellpy's
    core columns, else core plus these. Steps, summary and check-up readings
    use only core columns. Keep it the same between a build and its appends.
    """

    stream_min_mib: float | None = DEFAULT_STREAM_MIN_MIB
    isolate_min_mib: float | None = None
    rss_factor: float = DEFAULT_RSS_FACTOR
    chunk_rows: int | None = DEFAULT_CHUNK_ROWS
    chunk_min_mib: float | None = DEFAULT_CHUNK_MIN_MIB
    passthrough_columns: tuple[str, ...] | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str] | None = None) -> MemoryPolicy:
        """Read the ``CELLPY_CONNECTORS_*`` variables; unset keeps the default, ``off`` disables."""
        env = os.environ if environ is None else environ
        factor = _threshold(env.get(RSS_FACTOR_ENV_VAR), DEFAULT_RSS_FACTOR, RSS_FACTOR_ENV_VAR)
        return cls(
            stream_min_mib=_threshold(env.get(STREAM_MIN_MIB_ENV_VAR), DEFAULT_STREAM_MIN_MIB, STREAM_MIN_MIB_ENV_VAR),
            isolate_min_mib=_threshold(env.get(ISOLATE_MIN_MIB_ENV_VAR), None, ISOLATE_MIN_MIB_ENV_VAR),
            rss_factor=DEFAULT_RSS_FACTOR if factor is None else factor,
            chunk_rows=_rows(env.get(CHUNK_ROWS_ENV_VAR), DEFAULT_CHUNK_ROWS, CHUNK_ROWS_ENV_VAR),
            chunk_min_mib=_threshold(env.get(CHUNK_MIN_MIB_ENV_VAR), DEFAULT_CHUNK_MIN_MIB, CHUNK_MIN_MIB_ENV_VAR),
            passthrough_columns=_passthrough(env.get(PASSTHROUGH_ENV_VAR)),
        )

    def streams(self, largest_mib: float) -> bool:
        return self.stream_min_mib is not None and largest_mib >= self.stream_min_mib

    def isolates(self, largest_mib: float) -> bool:
        return self.isolate_min_mib is not None and largest_mib >= self.isolate_min_mib

    def chunks(self, loader: str | None, largest_mib: float) -> int | None:
        """``chunk_rows`` for this ingest, or ``None`` to read each raw file whole."""
        if loader != PEC_CSV or self.chunk_rows is None or self.chunk_min_mib is None:
            return None
        return self.chunk_rows if largest_mib >= self.chunk_min_mib else None

    def loader_kwargs(self, loader: str | None) -> dict[str, Any]:
        """Extra ``cellpy.get`` keywords for ``loader`` (``passthrough_columns`` for ``pec_csv``)."""
        if loader != PEC_CSV or self.passthrough_columns is None:
            return {}
        return {"passthrough_columns": list(self.passthrough_columns)}

    def peak_mib(self, largest_mib: float, chunk_rows: int | None = None, core_only: bool = False) -> float:
        whole = largest_mib * self.rss_factor
        if chunk_rows is None:
            return whole
        per_k_rows = _CHUNKED_RSS_MIB_PER_K_ROWS_CORE if core_only else _CHUNKED_RSS_MIB_PER_K_ROWS
        chunked = _CHUNKED_RSS_BASE_MIB + per_k_rows * chunk_rows / 1000 + _CHUNKED_RSS_PER_FILE_MIB * largest_mib
        return min(whole, chunked)


def _record_sizes(result: ProcessResult, policy: MemoryPolicy, loader: str | None) -> tuple[float, int | None]:
    """Set the size fields of ``result``; return the largest raw MiB and this ingest's ``chunk_rows``."""
    sizes = [int(item["size"]) for item in result.raw_inputs]
    largest = max(sizes, default=0) / _MIB
    chunk_rows = policy.chunks(loader, largest) if _streaming_chunks() else None
    core_only = policy.loader_kwargs(loader).get("passthrough_columns") == []
    result.largest_raw_mib = round(largest, 1)
    result.total_raw_mib = round(sum(sizes) / _MIB, 1)
    result.estimated_peak_rss_mib = round(policy.peak_mib(largest, chunk_rows, core_only), 1)
    return largest, chunk_rows


def _run_in_child(fn: Callable[..., Any], *args, **kwargs) -> Any:
    """Run ``fn`` in a fresh spawned process; a child killed by the OS raises ``ProcessingError``."""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool

    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
        try:
            return pool.submit(fn, *args, **kwargs).result()
        except BrokenProcessPool as exc:
            raise ProcessingError(
                "the isolated cellpy build process died without a result (killed, often out of memory)."
            ) from exc


def parse_path_map(text: str | None) -> list[tuple[str, str]]:
    """``"smb://share/raw=/data/raw;file:///mnt/x=/data/x"`` → prefix pairs.

    Pairs are separated by ``;``, prefix and local path by the first ``=``.
    Longer prefixes are tried first. Empty text → no mapping.
    """
    pairs = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        prefix, sep, local = part.partition("=")
        if not sep or not prefix.strip() or not local.strip():
            raise ValueError(f"Bad path map entry {part!r}; expected prefix=/local/path")
        pairs.append((prefix.strip(), local.strip()))
    return sorted(pairs, key=lambda pair: -len(pair[0]))


def local_path(uri: str, path_map: list[tuple[str, str]]) -> Path:
    """The local path for a BatBase ``uri``.

    The first matching prefix in ``path_map`` is replaced. Otherwise a
    ``file://`` URI becomes its path, and anything else is taken as a path.
    """
    for prefix, local in path_map:
        if uri.startswith(prefix):
            rest = uri[len(prefix) :].lstrip("/\\")
            return Path(local) / unquote(rest).replace("\\", "/")
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path))
    if parsed.scheme and len(parsed.scheme) > 1:
        raise ProcessingError(
            f"No local path for {uri!r}. Add its prefix to {PATH_MAP_ENV_VAR} "
            "(e.g. 'smb://share/raw=/data/raw')."
        )
    return Path(uri)


def _file_loader(row: dict[str, Any]) -> str:
    """The loader cellpy should use. The effective value wins; never written back."""
    return (row.get("effective_instrument_loader") or row.get("instrument_loader") or "").strip()


def raw_files(test_row: dict[str, Any]) -> tuple[list[str], str | None]:
    """URIs of the test's raw files in BatBase order, and their common loader."""
    files = [
        f
        for f in (test_row.get("files") or [])
        if isinstance(f, dict) and f.get("kind") == "raw" and (f.get("uri") or "").strip()
    ]
    files.sort(key=lambda f: int(f.get("order") or 0))
    loaders = {_file_loader(f) for f in files} - {""}
    if len(loaders) > 1:
        raise ProcessingError(f"Raw files use different loaders: {sorted(loaders)}")
    return [f["uri"].strip() for f in files], (loaders.pop() if loaders else None)


def primary_cellpy_uri(test_row: dict[str, Any]) -> str | None:
    """URI of the test's primary ``kind=cellpy`` file, or None."""
    files = [
        f
        for f in (test_row.get("files") or [])
        if isinstance(f, dict)
        and f.get("kind") == "cellpy"
        and f.get("is_primary")
        and (f.get("uri") or "").strip()
    ]
    files.sort(key=lambda f: int(f.get("order") or 0))
    return files[0]["uri"].strip() if files else None


def readings_payload(test_id: int, readings) -> list[dict[str, Any]]:
    """cellpy `Reading`s → items for ``test-observation/bulk``."""
    items = []
    for reading in readings:
        note = reading.note
        if reading.cycle is not None:
            note = f"cycle {reading.cycle}: {note}" if note else f"cycle {reading.cycle}"
        items.append(
            {
                "experiment": test_id,
                "name": reading.name,
                "value": reading.value,
                "unit": reading.unit,
                "text": note,
            }
        )
    return items


# -- cell metadata (#25) -------------------------------------------------

#: Metadata keys that go to ``cellpy.get`` (steps and summary depend on them).
GET_META_KEYS = ("cycle_mode", "nominal_capacity", "nom_cap_specifics", "mass", "area")

#: Keys that identify one BatBase experiment inside a multi-test ``.cellpy``.
#: When ``readings_tests`` maps owner raws to compact ids, these are stamped
#: only onto those compact tests (not every sibling in the file).
IDENTITY_META_KEYS = frozenset({"uuid", "source_uuid", "cell_name", "channel", "tester_id"})

#: ``cellpy_meta`` aliases → TestMeta / stamp fields (data-id plan).
_CELLPY_META_ALIASES = {
    "data_id": "uuid",
    "external_test_id": "source_uuid",
}

#: BatBase ``nominal_capacity_unit`` → cellpy ``nom_cap_specifics``. Energy and
#: volumetric units have no cellpy nominal capacity and are dropped.
_NOM_CAP_SPECIFICS = {
    "Ah": "absolute",
    "mAh": "absolute",
    "Ah/g": "gravimetric",
    "mAh/g": "gravimetric",
    "mAh/mg": "gravimetric",
    "mAh/cm2": "areal",
}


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


def _positive(value: Any) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _pint_unit(unit: str) -> str:
    return unit.replace("cm2", "cm**2")


def _experiment_nominal_capacity(row: dict[str, Any]) -> tuple[str, str] | None:
    value = _positive(row.get("nominal_capacity_value"))
    unit = _text(row.get("nominal_capacity_unit"))
    specifics = _NOM_CAP_SPECIFICS.get(unit or "")
    if value is None or unit is None or specifics is None:
        return None
    return f"{value} {_pint_unit(unit)}", specifics


def cell_metadata(row: dict[str, Any]) -> CellMetadata:  # noqa: C901 - simplify with typed models (#43)
    """Map an ``api/test-experiment/<id>/`` row to cellpy load metadata.

    ``specific_basis`` is an object for in-house lab cells and ``null`` for
    other devices. A ``null`` basis with a ``device`` is a commercial or
    partner cell: ``cycle_mode="full_cell"``, and an absolute (Ah / mAh)
    nominal capacity when the test has one. No mass is passed for those.
    In-house cells get mass and area from the basis, ``cycle_mode`` from
    ``test_mode``, and a nominal capacity only when its mass or area is known.
    A row without ``specific_basis`` (older BatBase) passes nothing, so cellpy
    keeps its defaults. ``label`` becomes ``cell_name``. A ``cellpy_meta``
    object, when BatBase sends one, wins key by key.
    """
    get_kwargs: dict[str, Any] = {}
    meta: dict[str, Any] = {}
    basis = row.get("specific_basis")
    nominal = _experiment_nominal_capacity(row)
    if "specific_basis" in row and basis is None and row.get("device") is not None:
        get_kwargs["cycle_mode"] = "full_cell"
        if nominal is not None and nominal[1] == "absolute":
            get_kwargs["nominal_capacity"], get_kwargs["nom_cap_specifics"] = nominal
    elif isinstance(basis, dict):
        # A blank test_mode is BatBase's "normal".
        cycle_mode = _cycle_mode(_text(row.get("test_mode")) or "n", _text(row.get("cell_type")))
        if cycle_mode:
            get_kwargs["cycle_mode"] = cycle_mode
        mass = _positive(basis.get("mass"))
        area = _positive(basis.get("area"))
        if mass is not None:
            get_kwargs["mass"] = f"{mass} {_text(basis.get('mass_unit')) or 'mg'}"
        if area is not None:
            get_kwargs["area"] = f"{area} {_pint_unit(_text(basis.get('area_unit')) or 'cm2')}"
        if nominal is None and _positive(basis.get("nominal_gravimetric")):
            nominal = (f"{_positive(basis['nominal_gravimetric'])} mAh/g", "gravimetric")
        if nominal is None and _positive(basis.get("nominal_areal")):
            nominal = (f"{_positive(basis['nominal_areal'])} mAh/cm**2", "areal")
        known = {"absolute": True, "gravimetric": mass is not None, "areal": area is not None}
        if nominal is not None and known[nominal[1]]:
            get_kwargs["nominal_capacity"], get_kwargs["nom_cap_specifics"] = nominal
    label = _text(row.get("label"))
    if label:
        meta["cell_name"] = label
    external_id: str | None = None
    extra = row.get("cellpy_meta")
    if isinstance(extra, dict):
        for key, value in extra.items():
            if value is None or value == "":
                continue
            if key == "id":
                external_id = str(value)
                continue
            if key in _CELLPY_META_ALIASES:
                meta[_CELLPY_META_ALIASES[key]] = value
                continue
            (get_kwargs if key in GET_META_KEYS else meta)[key] = value
    return CellMetadata(get_kwargs=get_kwargs, meta=meta, external_id=external_id)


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


@dataclass(frozen=True)
class CellpyTargetSpec:
    """Where to write a ``.cellpy`` file, plus optional cell-level ingest (#20 / #23)."""

    target: str
    mode: str | None = None
    existing: str | None = None
    delta_uris: tuple[str, ...] = ()
    manifest_uris: tuple[str, ...] = ()
    readings_tests: dict[int, tuple[str, ...]] | None = None


def parse_cellpy_targets(text: str, test_ids: list[int]) -> dict[int, CellpyTargetSpec]:
    """JSON object of test id → target path or ingest object.

    Legacy values are a path string. Cell-level (#20 / #23 / batbase#1247) values
    are objects: ``{target, mode, existing?, delta?, manifest?}`` where
    ``delta`` / ``manifest`` are lists of raw stamps or uri strings. Manifest
    covers create/rebuild across a multi-test cell; delta is the append set.
    """
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--cellpy-targets is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("--cellpy-targets must be a JSON object")
    allowed = set(test_ids)
    found: dict[int, CellpyTargetSpec] = {}
    seen: dict[str, int] = {}
    for key, value in payload.items():
        if not isinstance(key, str) or re.fullmatch(r"[0-9]+", key) is None:
            raise ValueError(f"target key {key!r} is not an integer")
        test_id = int(key)
        if test_id not in allowed:
            raise ValueError(f"target id {test_id} is not in TEST_IDS")
        spec = _parse_one_target(test_id, value)
        previous = seen.get(spec.target)
        if previous is not None:
            raise ValueError(f"duplicate target {spec.target!r}")
        seen[spec.target] = test_id
        found[test_id] = spec
    return found


def _uris_from_stamp_list(test_id: int, field: str, value: Any) -> tuple[str, ...]:
    """Parse ``delta`` / ``manifest`` lists of uri strings or stamp objects."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"target for {test_id}: {field} must be a list")
    uris: list[str] = []
    for item in value:
        if isinstance(item, str):
            uris.append(item)
        elif isinstance(item, dict) and item.get("uri"):
            uris.append(str(item["uri"]))
        else:
            raise ValueError(f"target for {test_id}: {field} items need a uri")
    return tuple(uris)


def _parse_readings_tests(test_id: int, value: Any) -> dict[int, tuple[str, ...]] | None:
    """Parse ``readings_tests`` mapping ``{exp_id: [raw_uri, ...]}`` (batbase#1259)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id}: readings_tests must be an object")
    out: dict[int, tuple[str, ...]] = {}
    for key, raw_uris in value.items():
        if not isinstance(key, str) or re.fullmatch(r"[0-9]+", key) is None:
            raise ValueError(f"target for {test_id}: readings_tests key {key!r} is not an integer")
        if not isinstance(raw_uris, list) or not all(isinstance(u, str) and u.strip() for u in raw_uris):
            raise ValueError(f"target for {test_id}: readings_tests[{key!r}] must be a list of URIs")
        out[int(key)] = tuple(u.strip() for u in raw_uris)
    return out


def _parse_one_target(test_id: int, value: Any) -> CellpyTargetSpec:
    if isinstance(value, str):
        target = value.strip()
        if not target:
            raise ValueError(f"target for {test_id} must be a path")
        if not target.lower().endswith(".cellpy"):
            raise ValueError(f"target for {test_id} does not end in .cellpy")
        return CellpyTargetSpec(target=target)
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id} must be a path or object")
    raw_target = value.get("target")
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise ValueError(f"target for {test_id} must include a path string 'target'")
    target = raw_target.strip()
    if not target.lower().endswith(".cellpy"):
        raise ValueError(f"target for {test_id} does not end in .cellpy")
    mode = value.get("mode")
    if mode is not None and mode not in ("create", "append", "rebuild", "skip"):
        raise ValueError(f"target for {test_id} has unknown mode {mode!r}")
    existing = value.get("existing")
    if existing is not None and not isinstance(existing, str):
        raise ValueError(f"target for {test_id}: existing must be a path string or null")
    return CellpyTargetSpec(
        target=target,
        mode=mode,
        existing=existing.strip() if isinstance(existing, str) and existing.strip() else None,
        delta_uris=_uris_from_stamp_list(test_id, "delta", value.get("delta")),
        manifest_uris=_uris_from_stamp_list(test_id, "manifest", value.get("manifest")),
        readings_tests=_parse_readings_tests(test_id, value.get("readings_tests")),
    )


def read_targets_text(spec: str) -> str:
    """File contents for ``--cellpy-targets``, or stdin when ``spec`` is ``-``."""
    if spec == "-":
        import sys

        return sys.stdin.read()
    try:
        return Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--cellpy-targets is unreadable: {exc}") from exc


def _utc_stamp(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp, UTC).replace(microsecond=0)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _file_stamp(path: Path) -> tuple[int, str]:
    stat = path.stat()
    return stat.st_size, _utc_stamp(stat.st_mtime)


def _distribution_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _producer() -> str:
    cellpy_version = _distribution_version("cellpy") or "unknown"
    ours = _distribution_version("cellpy-connectors") or "unknown"
    return f"cellpy {cellpy_version}; cellpy-connectors {ours}"


def _ensure_inside(target: Path, root: Path) -> Path:
    resolved = target.expanduser().resolve()
    root_resolved = root.expanduser().resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ProcessingError(f"target {resolved} is outside {root_resolved}")
    return resolved


def write_cellpy(cell, target: Path, save: Callable[[Any, Path], None]) -> None:
    """Write ``cell`` via a same-folder partial file, then replace ``target``.

    On failure the partial file is removed and an existing target is left as it was.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.parent / f".{target.stem}.{os.getpid()}.partial.cellpy"
    try:
        save(cell, partial)
        os.replace(partial, target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise


def _default_save(cell, path: Path) -> None:
    cell.save(path, overwrite=True)


def _default_load(paths: list[Path], loader: str, **get_kwargs):
    import cellpy

    target = [str(p) for p in paths]
    return cellpy.get(target if len(target) > 1 else target[0], instrument=loader, **get_kwargs)


def _streaming():
    try:
        from cellpy.readers import streaming
    except ImportError as exc:  # pragma: no cover - depends on the installed cellpy
        raise ProcessingError(
            "Multi-file and cell-level processing need cellpy.readers.streaming "
            "(jepegit/cellpy#1234); install a cellpy that includes it."
        ) from exc
    return streaming


def _streaming_chunks() -> bool:
    """True when the installed cellpy's streaming builders take ``chunk_rows`` (jepegit/cellpy#1240)."""
    try:
        from cellpy.readers import streaming
    except ImportError:  # pragma: no cover - depends on the installed cellpy
        return False
    return "chunk_rows" in inspect.signature(streaming.build_cellpy_file).parameters


def _default_build(paths: list[Path], loader: str, out: Path, mode: str, **get_kwargs) -> None:
    _streaming().build_cellpy_file(
        [str(p) for p in paths], out, mode=mode, overwrite=True, instrument=loader, **get_kwargs
    )


def _default_append(existing: Path, paths: list[Path], loader: str, out: Path, **get_kwargs) -> list[str]:
    return _streaming().append_to_cellpy_file(
        existing, [str(p) for p in paths], mode="campaign", out=out, instrument=loader, **get_kwargs
    )


def soc_enabled(env: dict[str, str] | None = None) -> bool:
    """False when ``CELLPY_CONNECTORS_SOC`` is ``off`` (or ``0`` / ``false`` / ``no``)."""
    text = ((os.environ if env is None else env).get(SOC_ENV_VAR) or "").strip().lower()
    return text not in ("off", "0", "false", "no", "none", "never")


def soc_nominal(get_kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """``add_soc`` keywords from the test's ``cellpy.get`` keywords, or ``None``.

    The nominal capacity is passed with its unit (``"64.0 Ah"``): a ``.cellpy``
    file stores it as a bare number, which cellpy reads back as mAh/g.
    """
    nominal = get_kwargs.get("nominal_capacity")
    specifics = get_kwargs.get("nom_cap_specifics")
    if not nominal or not specifics:
        return None
    return {"nom_cap": nominal, "nom_cap_specifics": specifics}


def soc_reanchor(env: dict[str, str] | None = None) -> dict[str, Any] | None:
    """The re-anchor settings from the environment, or ``None`` when off.

    ``{"mode": ..., "rpt": <recipe name or document, rpt only>, "options": {...}}``.
    Nothing here imports cellpy; `reanchor_kwargs` turns it into ``add_soc``
    keywords. A value that cannot be read raises ``ValueError``.
    """
    source = os.environ if env is None else env
    mode = (source.get(SOC_REANCHOR_ENV_VAR) or "").strip().lower() or "rpt"
    if mode in ("off", "0", "false", "no", "none", "never"):
        return None
    if mode not in SOC_REANCHOR_MODES:
        raise ValueError(f"{SOC_REANCHOR_ENV_VAR}={mode!r}: expected one of {', '.join(SOC_REANCHOR_MODES)} or off")
    settings: dict[str, Any] = {"mode": mode}
    if mode == "rpt":
        text = (source.get(SOC_RPT_ENV_VAR) or "").strip()
        if not text:
            settings["rpt"] = DEFAULT_SOC_RPT
        elif text.startswith("{"):
            try:
                document = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{SOC_RPT_ENV_VAR} is not valid JSON: {exc}") from exc
            if not isinstance(document, dict):
                raise ValueError(f"{SOC_RPT_ENV_VAR} must be a JSON object (an RPT recipe document)")
            settings["rpt"] = document
        else:
            settings["rpt"] = text
    text = (source.get(SOC_REANCHOR_OPTIONS_ENV_VAR) or "").strip()
    if text:
        try:
            options = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{SOC_REANCHOR_OPTIONS_ENV_VAR} is not valid JSON: {exc}") from exc
        if not isinstance(options, dict):
            raise ValueError(f"{SOC_REANCHOR_OPTIONS_ENV_VAR} must be a JSON object")
        unknown = sorted(set(options) - SOC_REANCHOR_OPTIONS)
        if unknown:
            raise ValueError(
                f"{SOC_REANCHOR_OPTIONS_ENV_VAR}: unknown key(s) {unknown}; allowed: {sorted(SOC_REANCHOR_OPTIONS)}"
            )
        settings["options"] = options
    return settings


def reanchor_label(settings: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe description of `soc_reanchor` settings for the result."""
    label: dict[str, Any] = {"mode": settings["mode"]}
    rpt = settings.get("rpt")
    if isinstance(rpt, dict):
        label["rpt"] = rpt.get("name")
    elif rpt is not None:
        label["rpt"] = rpt
    if settings.get("options"):
        label["options"] = dict(settings["options"])
    return label


def reanchor_supported() -> bool:
    """True when the installed cellpy's ``add_soc`` takes ``reanchor`` (2.2.1 or newer)."""
    try:
        from cellpy.readers.cellreader import CellpyCell
    except Exception:  # noqa: BLE001 - a feature probe must never fail the run
        return False
    try:
        return "reanchor" in inspect.signature(CellpyCell.add_soc).parameters
    except (TypeError, ValueError):
        return False


def reanchor_kwargs(settings: dict[str, Any]) -> dict[str, Any]:
    """``add_soc`` keywords for `soc_reanchor` settings (imports cellpy for a recipe document)."""
    mode = settings["mode"]
    if mode != "rpt":
        reanchor: Any = mode
    elif isinstance(settings["rpt"], dict):
        from cellpy.utils.rpt import ReferencePerformanceTest

        reanchor = ReferencePerformanceTest.from_dict(settings["rpt"])
    else:
        reanchor = f"rpt:{settings['rpt']}"
    return {"reanchor": reanchor, **settings.get("options", {})}


REANCHOR_OFFSET_COLUMN = "ah_balance_reanchor_offset"


def _reanchor_count(cell, kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """``{"anchors": n}`` from the summary's re-anchor offset column, if there is one.

    Without ``reanchor`` in ``kwargs`` the column is dropped: a cellpy 2.2.0
    ``add_soc`` keeps one left by an earlier run on a newer cellpy.
    """
    summary = getattr(getattr(cell, "data", None), "summary", None)
    if summary is None or REANCHOR_OFFSET_COLUMN not in getattr(summary, "columns", ()):
        return None
    if "reanchor" not in kwargs:
        cell.data.summary = summary.drop(columns=[REANCHOR_OFFSET_COLUMN])
        return None
    return {"anchors": int(summary[REANCHOR_OFFSET_COLUMN].notna().sum())}


def _default_add_soc_cell(cell, nominal: dict[str, Any]) -> dict[str, Any] | None:
    cell.add_soc(**nominal)
    return _reanchor_count(cell, nominal)


def _summary_parquet_bytes(frame) -> bytes:
    """``summary.parquet`` bytes the way cellpy's v9 writer makes them."""
    import io

    to_write = frame
    name = getattr(getattr(frame, "index", None), "name", None)
    if name is not None:
        to_write = frame.reset_index(drop=name in frame.columns)
    buffer = io.BytesIO()
    to_write.to_parquet(buffer, index=False, engine="pyarrow", compression="zstd", compression_level=3)
    return buffer.getvalue()


def _default_add_soc_file(path: Path, nominal: dict[str, Any]) -> dict[str, Any] | None:
    """Add the SOC columns to a streamed v9 ``.cellpy`` in place.

    The file is opened without raw rows. Only ``summary.parquet`` is rewritten;
    the other members are copied byte for byte (see `_default_stamp`).
    """
    import cellpy
    from cellpy.readers.cellpy_file.format import V9_SUMMARY_PARQUET

    cell = cellpy.get(str(path), load_raw=False)
    cell.add_soc(**nominal)
    count = _reanchor_count(cell, nominal)
    summary = _summary_parquet_bytes(cell.data.summary)
    del cell
    rewritten = path.with_name(f".{path.stem}.soc{path.suffix}")
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(rewritten, "w") as target:
            for info in source.infolist():
                if info.filename == V9_SUMMARY_PARQUET:
                    target.writestr(info, summary)
                    continue
                with source.open(info) as src, target.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(rewritten, path)
    except Exception:
        rewritten.unlink(missing_ok=True)
        raise
    return count


def add_soc_columns(
    target: Any,
    get_kwargs: dict[str, Any],
    add: Callable[[Any, dict[str, Any]], dict[str, Any] | None],
    *,
    carry_across_tests: bool = False,
) -> dict[str, Any]:
    """Run ``add(target, kwargs)`` and say what happened; never raises.

    ``target`` is a loaded cell or a built ``.cellpy`` path. With
    ``carry_across_tests`` (a cell-level ``campaign`` file) cellpy counts one
    Ah balance across all the file's tests instead of starting again at each
    test (cellpy >= 2.2.0).

    Re-anchoring (`soc_reanchor`) resets the count at each reference
    performance test, so it does not drift. It needs a cellpy whose
    ``add_soc`` takes ``reanchor``. Without one, with unreadable settings, or
    when cellpy fails with them, the columns are added without re-anchoring.
    ``add`` may return ``{"anchors": n}``.

    The answer is the result's ``soc``: ``{"added": True, "nominal": ...,
    "carry_across_tests": ..., "reanchor": {"mode": ..., "used": ...}}`` or
    ``{"added": False, "reason": ...}``. ``reanchor`` carries ``reason`` when
    it was not used, ``anchors`` when cellpy reports them.
    """
    if not soc_enabled():
        return {"added": False, "reason": f"{SOC_ENV_VAR}=off"}
    nominal = soc_nominal(get_kwargs)
    if nominal is None:
        return {"added": False, "reason": "no nominal capacity"}
    if carry_across_tests:
        nominal = {**nominal, "carry_across_tests": True}

    note: dict[str, Any]
    extra: dict[str, Any] = {}
    try:
        settings = soc_reanchor()
    except ValueError as exc:
        settings = None
        note = {"mode": "invalid", "used": False, "reason": str(exc)}
    else:
        note = {"mode": "off", "used": False} if settings is None else {**reanchor_label(settings), "used": False}
    if settings is not None:
        if not reanchor_supported():
            note["reason"] = "this cellpy has no add_soc(reanchor=)"
        else:
            try:
                extra = reanchor_kwargs(settings)
            except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
                note["reason"] = f"{type(exc).__name__}: {exc}"

    info = None
    if extra:
        try:
            info = add(target, {**nominal, **extra})
            note["used"] = True
        except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
            note["reason"] = f"{type(exc).__name__}: {exc}"
    if not note["used"]:
        try:
            info = add(target, nominal)
        except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
            return {"added": False, "reason": f"{type(exc).__name__}: {exc}"}
    if note["used"] and isinstance(info, dict) and "anchors" in info:
        note["anchors"] = info["anchors"]
    return {
        "added": True,
        "nominal": nominal["nom_cap"],
        "carry_across_tests": carry_across_tests,
        "reanchor": note,
    }


V9_META_JSON = "meta.json"


def stamp_meta_document(
    document: dict[str, Any],
    meta: dict[str, Any],
    *,
    compact_test_ids: set[int] | None = None,
    external_id: str | None = None,
) -> None:
    """Set ``meta`` in a v9 ``meta.json`` document, in place.

    A key is set where the document already has it: the common ``cell``
    block, each test's ``cell`` block, and each test record (``cell_name``
    is per test). Other keys are skipped.

    Identity keys (`IDENTITY_META_KEYS`) are restricted to
    ``compact_test_ids`` when that set is given, so a cell-level create that
    owns only some raws does not overwrite sibling tests' ``uuid`` /
    ``cell_name``. Shared keys still land on every block. ``external_id``
    writes ``external_links["batbase"]``.
    """
    tests_doc = document.get("tests") or {}
    all_tests = [test for test in tests_doc.values() if isinstance(test, dict)]
    if compact_test_ids is None:
        identity_tests = all_tests
    else:
        identity_tests = [
            test
            for key, test in tests_doc.items()
            if isinstance(test, dict) and int(test.get("test_id", key)) in compact_test_ids
        ]
    shared = {key: value for key, value in meta.items() if key not in IDENTITY_META_KEYS}
    identity = {key: value for key, value in meta.items() if key in IDENTITY_META_KEYS}

    def _apply(blocks: list[Any], payload: dict[str, Any]) -> None:
        for key, value in payload.items():
            for block in blocks:
                if isinstance(block, dict) and key in block:
                    block[key] = value

    _apply([document.get("cell")] + [test.get("cell") for test in all_tests] + all_tests, shared)
    _apply([test.get("cell") for test in identity_tests] + identity_tests, identity)
    if external_id is not None:
        links = document.setdefault("external_links", {})
        if not isinstance(links, dict):
            links = {}
            document["external_links"] = links
        links["batbase"] = {"source_name": "batbase", "external_id": str(external_id)}


def _default_stamp(
    path: Path,
    meta: dict[str, Any],
    *,
    compact_test_ids: set[int] | None = None,
    external_id: str | None = None,
) -> None:
    """Set ``meta`` on a streamed v9 ``.cellpy`` in place.

    Only ``meta.json`` is rewritten; the other members are copied byte for
    byte. Reopening with cellpy and saving would replace the stored
    ``cellpy_units`` with the configured defaults, because a v9 load does not
    restore them.
    """
    stamped = path.with_name(f".{path.stem}.meta{path.suffix}")
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(stamped, "w") as target:
            for info in source.infolist():
                if info.filename == V9_META_JSON:
                    document = json.loads(source.read(info))
                    stamp_meta_document(
                        document,
                        meta,
                        compact_test_ids=compact_test_ids,
                        external_id=external_id,
                    )
                    target.writestr(info, json.dumps(document, indent=2))
                    continue
                with source.open(info) as src, target.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(stamped, path)
    except Exception:
        stamped.unlink(missing_ok=True)
        raise


def _default_open_built(path: Path):
    """Open a streamed ``.cellpy`` for readings: steps, summary and the last raw row.

    ``checkup_readings`` takes the OCV from the last raw row, so that row is
    read from the last parquet row group; the rest of the raw stays on disk.
    """
    import cellpy
    import pyarrow.parquet as pq
    from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

    cell = cellpy.get(str(path), load_raw=False)
    columns = list(cell.data.raw.columns)
    with zipfile.ZipFile(path) as archive, archive.open(V9_RAW_PARQUET) as handle:
        parquet = pq.ParquetFile(handle)
        groups = [i for i in range(parquet.metadata.num_row_groups) if parquet.metadata.row_group(i).num_rows]
        if not groups:
            return cell
        table = parquet.read_row_group(groups[-1])
        tail = table.slice(table.num_rows - 1).to_pandas()
    cell.data.raw = tail.reindex(columns=columns)
    return cell


class _CellSlice:
    """Lightweight per-experiment view over a loaded multi-test ``CellpyCell``."""

    def __init__(self, parent, steps, summary, raw) -> None:
        self._parent = parent
        self.data = SimpleNamespace(
            steps=steps,
            summary=summary,
            raw=raw,
            raw_units=parent.data.raw_units,
        )

    def unit_scaler_from_raw(self, *args, **kwargs):
        return self._parent.unit_scaler_from_raw(*args, **kwargs)


def _norm_path_key(raw_path: str) -> str:
    try:
        return Path(raw_path).resolve().as_posix().lower()
    except OSError:
        return Path(raw_path).as_posix().lower()


def _uri_basename(uri: str) -> str:
    parsed = urlparse(uri)
    raw = unquote(parsed.path) if parsed.scheme and len(parsed.scheme) > 1 else uri
    return Path(raw.replace("\\", "/")).name


def _match_compact_test_ids(
    raw_data_files: list[Any],
    readings_tests: dict[int, tuple[str, ...]],
    path_map: list[tuple[str, str]],
) -> dict[int, list[int]]:
    """Map each BatBase ``exp_id`` to the compact ``test_id`` indices in ``raw_data_files``."""
    by_resolved: dict[str, int] = {}
    by_name: dict[str, list[int]] = {}
    for idx, fid in enumerate(raw_data_files or []):
        full_name = getattr(fid, "full_name", None) or ""
        name = getattr(fid, "name", None) or full_name
        if full_name:
            by_resolved[_norm_path_key(str(full_name))] = idx
        base = Path(str(name).replace("\\", "/")).name
        if base:
            by_name.setdefault(base, []).append(idx)

    matched: dict[int, list[int]] = {}
    for exp_id, uris in readings_tests.items():
        tids: list[int] = []
        for uri in uris:
            found: int | None = None
            try:
                resolved = _norm_path_key(str(local_path(uri, path_map)))
                found = by_resolved.get(resolved)
            except ProcessingError:
                found = None
            if found is not None:
                tids.append(found)
                continue
            candidates = by_name.get(_uri_basename(uri)) or []
            tids.extend(candidates)
        matched[exp_id] = sorted(set(tids))
    return matched


def _compact_ids_for_uris(
    path: Path,
    raw_uris: tuple[str, ...],
    path_map: list[tuple[str, str]],
) -> set[int]:
    """Compact ``test_id``s in ``path`` that match ``raw_uris`` (basename / path_map)."""
    if not raw_uris:
        return set()
    import cellpy

    cell = cellpy.get(str(path), load_raw=False)
    matched = _match_compact_test_ids(
        getattr(getattr(cell, "data", None), "raw_data_files", None) or [],
        {0: raw_uris},
        path_map,
    )
    return set(matched.get(0) or [])


def _call_stamp(
    stamp: Callable[..., None],
    path: Path,
    meta: dict[str, Any],
    *,
    compact_test_ids: set[int] | None = None,
    external_id: str | None = None,
) -> None:
    """Call ``stamp`` with optional identity kwargs; fall back for simple fakes."""
    try:
        stamp(path, meta, compact_test_ids=compact_test_ids, external_id=external_id)
    except TypeError:
        stamp(path, meta)


def _read_last_raw_by_test_id(
    path: Path,
    needed_tids: set[int],
    columns: list[str],
) -> dict[int, Any]:
    """Read only the last raw row per compact ``test_id`` from ``raw.parquet``."""
    import pyarrow.parquet as pq
    from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

    if not needed_tids:
        return {}
    out: dict[int, Any] = {}
    with zipfile.ZipFile(path) as archive, archive.open(V9_RAW_PARQUET) as handle:
        parquet = pq.ParquetFile(handle)
        schema_names = list(parquet.schema_arrow.names)
        if "test_id" not in schema_names:
            groups = [
                i
                for i in range(parquet.metadata.num_row_groups)
                if parquet.metadata.row_group(i).num_rows
            ]
            if groups and 0 in needed_tids:
                table = parquet.read_row_group(groups[-1])
                tail = table.slice(table.num_rows - 1).to_pandas()
                out[0] = tail.reindex(columns=columns)
            return out

        read_cols = [c for c in ("test_id", "cycle_num", "potential", "current") if c in schema_names]
        tid_col_idx = schema_names.index("test_id")
        for g in range(parquet.metadata.num_row_groups):
            rg = parquet.metadata.row_group(g)
            if not rg.num_rows:
                continue
            stats = rg.column(tid_col_idx).statistics
            if stats is not None and stats.has_min_max:
                lo, hi = stats.min, stats.max
                if not any(lo <= tid <= hi for tid in needed_tids):
                    continue
            df = parquet.read_row_group(g, columns=read_cols).to_pandas()
            sub = df[df["test_id"].isin(needed_tids)]
            if sub.empty:
                continue
            for tid, group in sub.groupby("test_id", sort=False):
                out[int(tid)] = group.iloc[[-1]].reindex(columns=columns)
    return out


def _default_open_built_slices(
    path: Path,
    readings_tests: dict[int, tuple[str, ...]],
    path_map: list[tuple[str, str]],
) -> dict[int, Any]:
    """Open a streamed cell-level ``.cellpy`` and slice steps/summary/last raw per test (batbase#1259)."""
    import cellpy

    cell = cellpy.get(str(path), load_raw=False)
    exp_tids = _match_compact_test_ids(cell.data.raw_data_files, readings_tests, path_map)
    needed_tids = {max(tids) for tids in exp_tids.values() if tids}
    columns = list(cell.data.raw.columns)
    last_raw_by_tid = _read_last_raw_by_test_id(path, needed_tids, columns)
    empty_raw = cell.data.raw.iloc[0:0]

    steps = cell.data.steps
    summary = cell.data.summary
    slices: dict[int, Any] = {}
    for exp_id, tids in exp_tids.items():
        if not tids:
            slices[exp_id] = None
            continue
        has_ids = steps is not None and "test_id" in steps.columns
        exp_steps = steps[steps["test_id"].isin(tids)] if has_ids else steps
        if summary is not None and "test_id" in summary.columns:
            exp_summary = summary[summary["test_id"].isin(tids)]
        elif (
            summary is not None
            and exp_steps is not None
            and "cycle_num" in exp_steps.columns
            and "cycle_num" in summary.columns
        ):
            exp_cycles = set(exp_steps["cycle_num"].unique())
            exp_summary = summary[summary["cycle_num"].isin(exp_cycles)]
        else:
            exp_summary = summary
        exp_raw = last_raw_by_tid.get(max(tids), empty_raw)
        slices[exp_id] = _CellSlice(cell, exp_steps, exp_summary, exp_raw)
    return slices


def _default_extract(cell):
    """Default extract: ``checkup_readings`` with no reading-name rules."""
    from cellpy_connectors.reading_names import ReadingNamesError, extract_checkup_readings

    try:
        return extract_checkup_readings(cell)
    except ReadingNamesError as exc:
        raise ProcessingError(str(exc)) from exc


def _bound_extract(
    *,
    rules: list[dict[str, Any]] | None,
    names: list[str] | None,
    options: Any,
) -> Callable[[Any], Any]:
    """Build the extract callable for one test's reading-name rules / options."""
    from cellpy_connectors.reading_names import ReadingNamesError, extract_checkup_readings

    def extract(cell):
        try:
            return extract_checkup_readings(cell, rules=rules, names=names, options=options)
        except ReadingNamesError as exc:
            raise ProcessingError(str(exc)) from exc

    return extract


# -- cell-level create / append / rebuild (#20) ---------------------------

IngestMode = str  # "create" | "append" | "rebuild" | "skip"


def _stamp_tuple(stamp: dict[str, Any]) -> tuple[str, int, float]:
    return (str(stamp["uri"]), int(stamp["size"]), float(stamp["mtime"]))


def stamps_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when uri, size and mtime all match."""
    return _stamp_tuple(a) == _stamp_tuple(b)


def plan_ingest(
    *,
    manifest: list[dict[str, Any]] | None,
    current: list[dict[str, Any]],
    force: bool = False,
) -> tuple[IngestMode, list[dict[str, Any]]]:
    """Decide create / append / rebuild / skip from manifests.

    ``current`` is the full ordered list of raw stamps on disk for the cell.
    ``manifest`` is what was previously ingested into the ``.cellpy`` file
    (same shape as ``ProcessResult.raw_inputs``). Append returns only the
    never-seen stamps (preserving ``current`` order). Rebuild / create return
    the full ``current`` list. `process_test` streams them into the ``.cellpy``
    file (``build_cellpy_file`` / ``append_to_cellpy_file``), never
    ``cellpy.get([all])``.

    Args:
        manifest: Previously ingested stamps, or ``None`` / empty when none.
        current: Current on-disk raw stamps in ingest order.
        force: Always rebuild from ``current``.

    Returns:
        ``(mode, stamps_to_load)``. ``stamps_to_load`` is empty when mode is
        ``skip``.

    Raises:
        ProcessingError: If ``current`` is empty.
    """
    if not current:
        raise ProcessingError("plan_ingest needs at least one current raw stamp.")
    if force:
        return "rebuild", list(current)
    prior = list(manifest or [])
    if not prior:
        return "create", list(current)

    by_uri = {str(s["uri"]): s for s in current}
    for old in prior:
        uri = str(old["uri"])
        now = by_uri.get(uri)
        if now is None or not stamps_match(old, now):
            return "rebuild", list(current)

    seen = {str(s["uri"]) for s in prior}
    new = [s for s in current if str(s["uri"]) not in seen]
    if not new:
        return "skip", []
    return "append", new


def _streamed_mode(spec: CellpyTargetSpec | None, paths: list[Path], *, force: bool = False) -> str | None:
    """The cellpy streaming mode for this ingest, or ``None`` for an in-memory ``get``.

    Cell-level create / rebuild / append fold distinct tests (``campaign``).
    Several raw files of one test without an ingest mode are one test resumed
    across files (``continuation``). One raw file is loaded in memory unless
    ``force`` (a big or chunked file, see `MemoryPolicy`); it is then a
    one-file ``continuation`` build.
    """
    if spec is not None and spec.mode in ("create", "rebuild", "append"):
        return "campaign"
    if len(paths) > 1 or force:
        return "continuation"
    return None


def _existing_cellpy(spec: CellpyTargetSpec, path_map: list[tuple[str, str]]) -> Path:
    if not spec.existing:
        raise ProcessingError("append mode needs existing .cellpy path in targets.")
    existing = local_path(spec.existing, path_map)
    if not existing.is_file():
        # existing may already be a local path from BatBase.
        existing = Path(spec.existing)
    if not existing.is_file():
        raise ProcessingError(f"existing .cellpy not found: {spec.existing}")
    return existing


@contextmanager
def _scratch_dir(destination: Path | None, dry_run: bool) -> Iterator[Path]:
    """Temporary folder for a streamed build, removed afterwards.

    When the file will be written it sits beside ``destination``, so the
    finished file is moved into place with one ``os.replace``.
    """
    near = None
    if destination is not None and not dry_run:
        destination.parent.mkdir(parents=True, exist_ok=True)
        near = destination.parent
    prefix = f".{destination.stem}.partial-" if destination is not None else ".cellpy-connectors-"
    with tempfile.TemporaryDirectory(dir=near, prefix=prefix) as folder:
        yield Path(folder)


def _stream_ingest(
    paths: list[Path],
    loader: str,
    out: Path,
    *,
    mode: str,
    spec: CellpyTargetSpec | None,
    path_map: list[tuple[str, str]],
    build: Callable[..., None],
    append: Callable[..., list[str]],
    get_kwargs: dict[str, Any],
    run: Callable[..., Any] | None = None,
) -> None:
    """Write the ``.cellpy`` for this ingest to ``out`` without the merged raw in memory.

    ``run(fn, *args, **kwargs)`` calls ``build`` / ``append`` (e.g. `_run_in_child`);
    ``None`` calls them here.
    """
    def call(fn, *args, **kwargs):
        return fn(*args, **kwargs) if run is None else run(fn, *args, **kwargs)

    if spec is not None and spec.mode == "append":
        existing = _existing_cellpy(spec, path_map)
        if not paths:
            raise ProcessingError("append mode needs at least one new raw path.")
        if not call(append, existing, paths, loader, out, **get_kwargs):
            # cellpy found every delta file already recorded in ``existing``.
            shutil.copyfile(existing, out)
        return
    if not paths:
        raise ProcessingError(f"{spec.mode if spec else 'load'} needs at least one raw path.")
    call(build, paths, loader, out, mode, **get_kwargs)


def process_test(  # noqa: C901 - split into pipeline steps in #44
    client,
    test_id: int,
    *,
    source: str = DEFAULT_SOURCE,
    path_map: list[tuple[str, str]] | None = None,
    dry_run: bool = False,
    cellpy_target: str | CellpyTargetSpec | None = None,
    cellpy_root: Path | None = None,
    load: Callable[..., Any] = _default_load,
    extract: Callable[[Any], Any] | None = None,
    save: Callable[[Any, Path], None] = _default_save,
    build: Callable[..., None] = _default_build,
    append: Callable[..., list[str]] = _default_append,
    open_built: Callable[[Path], Any] = _default_open_built,
    open_built_slices: Callable[
        [Path, dict[int, tuple[str, ...]], list[tuple[str, str]]], dict[int, Any]
    ] = _default_open_built_slices,
    stamp: Callable[[Path, dict[str, Any]], None] = _default_stamp,
    add_soc_cell: Callable[[Any, dict[str, Any]], dict[str, Any] | None] = _default_add_soc_cell,
    add_soc_file: Callable[[Path, dict[str, Any]], dict[str, Any] | None] = _default_add_soc_file,
    memory: MemoryPolicy | None = None,
    run_isolated: Callable[..., Any] = _run_in_child,
    reading_names: dict[int, list[dict[str, Any]]] | list[str] | None = None,
    reading_options: Any | None = None,
) -> ProcessResult:
    """Load one BatBase test with cellpy and post its readings.

    When ``cellpy_target`` is set, the cell is written there after a
    successful extract. A failed write is reported and the readings are not
    posted. Never raises for a problem with this test; the result carries
    ``error``. Auth errors are raised: every other test would fail the same way.

    One raw file without an ingest mode is loaded with ``load`` and written
    with ``save``. Anything else is streamed (jepegit/cellpy#1234): a
    :class:`CellpyTargetSpec` with mode create / rebuild uses ``build``
    (``build_cellpy_file``, campaign), append uses ``append``
    (``append_to_cellpy_file``, campaign), and several raw files of one test
    use ``build`` in continuation mode. The streamed file is built in a
    scratch folder, read back with ``open_built`` for the readings, and moved
    onto the target; a dry run discards it.

    The test's cell metadata (`cell_metadata`) goes to ``load`` / ``build`` /
    ``append`` as ``cellpy.get`` keywords. Its ``meta`` part is set on the
    loaded cell, or on the streamed file with ``stamp``.

    State-of-charge columns (`add_soc_columns`) are added before the write:
    ``add_soc_cell`` on a loaded cell, ``add_soc_file`` on a streamed file. A
    ``campaign`` build carries the state of charge across its tests.

    ``memory`` (default `MemoryPolicy.from_env`) is checked against the
    largest raw file: above ``stream_min_mib`` a single file is streamed too;
    for ``pec_csv`` above ``chunk_min_mib`` it is streamed and ``build`` /
    ``append`` get ``chunk_rows``; above ``isolate_min_mib`` ``build`` /
    ``append`` run through ``run_isolated`` (a spawned child process; they
    must be picklable). Its ``passthrough_columns`` (``pec_csv`` only) go to
    ``load`` / ``build`` / ``append`` with the metadata. The result reports
    ``largest_raw_mib``, ``total_raw_mib``, ``estimated_peak_rss_mib`` and
    ``ingest``.

    ``reading_names`` is BatBase's ``{test_id: [rules]}`` map, or a list of
    rated names such as ``["capacity_3c4", "capacity_c4"]``. ``reading_options``
    (default `ReadingOptions.from_env`) passes ``cycle_policy`` /
    ``rate_tolerance`` / ``balance_tolerance`` into ``checkup_readings``.
    A custom ``extract`` callable wins over both.
    """
    from cellpy_connectors.errors import ConnectorAuthError
    from cellpy_connectors.reading_names import ReadingOptions, rules_for_test

    result = ProcessResult(test_id=test_id)
    if path_map is None:
        path_map = parse_path_map(os.environ.get(PATH_MAP_ENV_VAR))
    if memory is None:
        memory = MemoryPolicy.from_env()
    if reading_options is None:
        reading_options = ReadingOptions.from_env()
    if extract is None:
        rules, names = rules_for_test(reading_names, test_id)
        extract = _bound_extract(rules=rules, names=names, options=reading_options)
    spec = (
        CellpyTargetSpec(target=cellpy_target)
        if isinstance(cellpy_target, str)
        else cellpy_target
    )
    try:
        row = client.get(f"test-experiment/{test_id}")
        metadata = cell_metadata(row)
        uris, loader = raw_files(row)
        result.files, result.loader = uris, loader
        # Cell-level create/rebuild may load sibling-test raws from ``manifest``;
        # append may load sibling ``delta`` URIs (#23). Legacy / no-mode still
        # needs the owner test's own raw files.
        using_external_raws = spec is not None and (
            (spec.mode in ("create", "rebuild") and bool(spec.manifest_uris))
            or (spec.mode == "append" and bool(spec.delta_uris))
        )
        if not uris and not using_external_raws:
            raise ProcessingError(f"Test {test_id} has no raw files in BatBase (add them under Data files).")
        if not loader:
            raise ProcessingError(
                f"Test {test_id}: its raw files have no instrument_loader (e.g. pec_csv, arbin_res, neware_nda)."
            )
        owner_paths = [local_path(uri, path_map) for uri in uris]
        if uris and not using_external_raws:
            missing = [str(p) for p in owner_paths if not p.exists()]
            if missing:
                raise ProcessingError(f"Test {test_id}: file(s) not found here: {', '.join(missing)}")
        load_uris, load_paths = _ingest_raws(
            owner_uris=uris,
            owner_paths=owner_paths,
            spec=spec,
            path_map=path_map,
        )
        result.raw_inputs = [
            {"uri": uri, "size": size, "mtime": mtime}
            for uri, path in zip(load_uris, load_paths, strict=True)
            for size, mtime in [_file_stamp(path)]
        ]
        largest_mib, chunk_rows = _record_sizes(result, memory, loader)
        if spec is not None and spec.mode == "skip":
            raise ProcessingError(f"Test {test_id}: ingest mode skip with nothing to write.")
        destination = None
        if spec is not None:
            destination = local_path(spec.target, path_map)
            if cellpy_root is not None:
                destination = _ensure_inside(destination, cellpy_root)

        isolated = memory.isolates(largest_mib)
        forced = isolated or memory.streams(largest_mib) or chunk_rows is not None
        mode = _streamed_mode(spec, load_paths)
        if mode is None and forced:
            mode = _streamed_mode(spec, load_paths, force=True)
        else:
            forced = False
        get_kwargs = {**metadata.get_kwargs, **memory.loader_kwargs(loader)}
        result.ingest = {
            "path": "get" if mode is None else "stream",
            "mode": mode,
            "forced_stream": forced,
            "isolated": isolated,
            "chunk_rows": chunk_rows,
            "passthrough_columns": get_kwargs.get("passthrough_columns"),
        }
        if mode is None:
            cell = load(load_paths, loader, **get_kwargs)
            apply_cell_meta(cell, metadata.meta, external_id=metadata.external_id)
            result.readings = readings_payload(test_id, extract(cell))
            result.soc = add_soc_columns(cell, get_kwargs, add_soc_cell)
            if spec is not None and destination is not None:
                _record_target(result, spec, destination)
                if not dry_run:
                    try:
                        write_cellpy(cell, destination, save)
                    except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                        result.error = f"{type(exc).__name__}: {exc}"
                        return result
                    _record_written(result, destination)
        else:
            with _scratch_dir(destination, dry_run) as scratch:
                built = scratch / "build.cellpy"
                _stream_ingest(
                    load_paths,
                    loader,
                    built,
                    mode=mode,
                    spec=spec,
                    path_map=path_map,
                    build=build,
                    append=append,
                    get_kwargs=get_kwargs if chunk_rows is None else {**get_kwargs, "chunk_rows": chunk_rows},
                    run=run_isolated if isolated else None,
                )
                if metadata.meta or metadata.external_id:
                    owner_uris = (
                        (spec.readings_tests or {}).get(test_id)
                        if spec is not None and spec.readings_tests
                        else None
                    )
                    compact_ids = (
                        _compact_ids_for_uris(built, owner_uris, path_map)
                        if owner_uris is not None
                        else None
                    )
                    _call_stamp(
                        stamp,
                        built,
                        metadata.meta,
                        compact_test_ids=compact_ids,
                        external_id=metadata.external_id,
                    )
                result.soc = add_soc_columns(
                    built, get_kwargs, add_soc_file, carry_across_tests=mode == "campaign"
                )
                if spec is not None and spec.readings_tests:
                    slices = open_built_slices(built, spec.readings_tests, path_map)
                    owner_uris = spec.readings_tests.get(test_id)
                    owner_slice = slices.get(test_id)
                    if owner_uris and owner_slice is None:
                        raise ProcessingError(
                            f"Test {test_id}: none of its raw files matched the built .cellpy file."
                        )
                    result.readings = (
                        readings_payload(test_id, extract(owner_slice))
                        if owner_slice is not None
                        else []
                    )
                    for exp_id, exp_uris in spec.readings_tests.items():
                        if exp_id == test_id:
                            continue
                        comp = ProcessResult(test_id=exp_id, files=list(exp_uris), loader=loader)
                        comp_slice = slices.get(exp_id)
                        if exp_uris and comp_slice is None:
                            comp.error = (
                                f"Test {exp_id}: none of its raw files matched the built .cellpy file."
                            )
                        elif comp_slice is not None:
                            try:
                                comp.readings = readings_payload(exp_id, extract(comp_slice))
                            except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                                comp.error = f"{type(exc).__name__}: {exc}"
                        result.companion_results.append(comp)
                else:
                    result.readings = readings_payload(test_id, extract(open_built(built)))
                if spec is not None and destination is not None:
                    _record_target(result, spec, destination)
                    if not dry_run:
                        try:
                            os.replace(built, destination)
                        except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                            result.companion_results.clear()
                            result.error = f"{type(exc).__name__}: {exc}"
                            return result
                        _record_written(result, destination)
        if not dry_run:
            if result.readings:
                try:
                    result.answer = client.post(BULK_ENDPOINT, {"source": source, "readings": result.readings})
                except ConnectorAuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                    result.error = f"{type(exc).__name__}: {exc}"
            for comp in result.companion_results:
                if comp.error or not comp.readings:
                    continue
                try:
                    comp.answer = client.post(BULK_ENDPOINT, {"source": source, "readings": comp.readings})
                except ConnectorAuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                    comp.error = f"{type(exc).__name__}: {exc}"
    except ConnectorAuthError:
        raise
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop a batch
        result.companion_results.clear()
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def _record_target(result: ProcessResult, spec: CellpyTargetSpec, destination: Path) -> None:
    result.cellpy = {
        "target": spec.target,
        "path": str(destination),
        "written": False,
        "size": None,
        "mtime": None,
        "producer": None,
        "file_format": None,
    }


def _record_written(result: ProcessResult, destination: Path) -> None:
    size, mtime = _file_stamp(destination)
    assert result.cellpy is not None, "_record_target runs first"
    result.cellpy.update(
        written=True,
        size=size,
        mtime=mtime,
        producer=_producer(),
        file_format="v9",
    )


def _resolve_uri_paths(
    wanted: tuple[str, ...] | list[str],
    *,
    by_uri: dict[str, Path],
    path_map: list[tuple[str, str]],
    label: str,
) -> tuple[list[str], list[Path]]:
    """Resolve ``wanted`` URIs via owner ``by_uri`` first, else ``path_map``.

    Sibling-test raws on a multi-test cell are not on the owner experiment's
    ``files`` list (#23); BatBase still sends them in ``manifest`` / ``delta``.
    """
    resolved_uris: list[str] = []
    resolved_paths: list[Path] = []
    missing: list[str] = []
    for uri in wanted:
        path = by_uri.get(uri)
        if path is None:
            try:
                path = local_path(uri, path_map)
            except ProcessingError:
                missing.append(uri)
                continue
        if not path.exists():
            missing.append(uri)
            continue
        resolved_uris.append(uri)
        resolved_paths.append(path)
    if missing:
        raise ProcessingError(f"{label} uris not found locally: {missing}")
    return resolved_uris, resolved_paths


def _ingest_raws(
    *,
    owner_uris: list[str],
    owner_paths: list[Path],
    spec: CellpyTargetSpec | None,
    path_map: list[tuple[str, str]],
) -> tuple[list[str], list[Path]]:
    """URIs/paths actually opened for this process (owner, manifest, or delta)."""
    by_uri = {uri: path for uri, path in zip(owner_uris, owner_paths, strict=True)}
    if spec is None or not spec.mode or spec.mode == "skip":
        return list(owner_uris), list(owner_paths)
    if spec.mode == "append" and spec.delta_uris:
        return _resolve_uri_paths(
            spec.delta_uris, by_uri=by_uri, path_map=path_map, label="append delta"
        )
    if spec.mode in ("create", "rebuild") and spec.manifest_uris:
        return _resolve_uri_paths(
            spec.manifest_uris, by_uri=by_uri, path_map=path_map, label="ingest manifest"
        )
    return list(owner_uris), list(owner_paths)


# -- read -----------------------------------------------------------------

DEFAULT_SERIES = (
    "cycle",
    "discharge_capacity",
    "charge_capacity",
    "coulombic_efficiency",
    "capacity_retention",
)
SERIES_SOURCES = {
    "cycle": "cycle_index",
    "discharge_capacity": "discharge_capacity_absolute",
    "charge_capacity": "charge_capacity_absolute",
    "discharge_capacity_gravimetric": "discharge_capacity_gravimetric",
    "charge_capacity_gravimetric": "charge_capacity_gravimetric",
    "discharge_capacity_areal": "discharge_capacity_areal",
    "charge_capacity_areal": "charge_capacity_areal",
    "coulombic_efficiency": "coulombic_efficiency",
    "capacity_retention": "derived",
}
WHAT_CHOICES = ("summary", "steps", "meta")
META_KEYS = (
    "cell_name",
    "mass",
    "mass_unit",
    "area",
    "area_unit",
    "nominal_capacity",
    "nominal_capacity_unit",
    "instrument",
    "raw_file_names",
    "cycles",
    "first_test_time",
    "last_test_time",
    "cellpy_version",
    "file_format",
)


def known_series() -> str:
    return ", ".join(sorted(SERIES_SOURCES))


def parse_series(text: str | None, *, what: str) -> tuple[str, ...] | None:
    """Series names for a summary read. ``None`` when this ``what`` has no series."""
    if what != "summary":
        if text:
            raise ValueError(f"--series is only valid with --what summary, not {what}")
        return None
    names = [part.strip() for part in (text.split(",") if text else DEFAULT_SERIES) if part.strip()]
    if not names:
        raise ValueError(f"--series is empty; known names: {known_series()}")
    unknown = [name for name in names if name not in SERIES_SOURCES]
    if unknown:
        raise ValueError(f"unknown series {', '.join(unknown)}; known names: {known_series()}")
    ordered = ["cycle"] + [name for name in names if name != "cycle"]
    seen: list[str] = []
    for name in ordered:
        if name not in seen:
            seen.append(name)
    return tuple(seen)


def parse_columns(text: str | None) -> tuple[str, ...] | None:
    if not text:
        return None
    names = tuple(part.strip() for part in text.split(",") if part.strip())
    if not names:
        raise ValueError("--columns is empty")
    return names


_COLUMN_NAME = re.compile(r"^[A-Za-z0-9_.%()/-]{1,80}$")
_MAX_COLUMN_NAMES = 40


def parse_files_columns(text: str | None) -> tuple[str, ...] | None:
    """``--columns`` for ``--files``: vocabulary names and raw cellpy columns.

    ``None`` means the default for that ``--what``. At most 40 names, each
    matching BatBase's column pattern. ``cycle`` is placed first by the reader.
    """
    if text is None:
        return None
    names = [part.strip() for part in text.split(",")]
    if not names or any(not name for name in names):
        raise ValueError("--columns is empty")
    if len(names) > _MAX_COLUMN_NAMES:
        raise ValueError("--columns accepts at most 40 names")
    bad = [name for name in names if _COLUMN_NAME.fullmatch(name) is None]
    if bad:
        raise ValueError(f"bad --columns name {bad[0]!r}")
    seen: list[str] = []
    for name in names:
        if name not in seen:
            seen.append(name)
    return tuple(seen)


@dataclass(frozen=True)
class FilesTarget:
    """One ``--files`` entry: local ``.cellpy`` path plus optional owner raw URIs."""

    test_id: int
    path: Path
    raw_uris: tuple[str, ...] = ()


def load_files_map(spec: str) -> tuple[FilesTarget, ...]:
    """Read ``--files``: test id → local ``.cellpy`` path (and optional raw URIs).

    Values may be a path string (legacy) or an object
    ``{"path": "...", "raw_uris": ["uri", ...]}``. When ``raw_uris`` is set,
    ``read`` reuses the checkup URI→compact-id match and returns only that
    experiment's summary/steps rows from a cell-level file. Keys stay in file
    order. The path map is not required for basename matching.
    """
    try:
        text = Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--files is unreadable: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--files is not a JSON object: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("--files must be a JSON object of test id to path")
    items: list[FilesTarget] = []
    for key, value in payload.items():
        if not isinstance(key, str) or not key.isdigit():
            raise ValueError(f"--files key {key!r} is not an integer test id")
        test_id = int(key)
        if isinstance(value, str):
            if not value.strip():
                raise ValueError(f"--files value for {key} must be a path")
            items.append(FilesTarget(test_id=test_id, path=Path(value)))
            continue
        if not isinstance(value, dict):
            raise ValueError(f"--files value for {key} must be a path or object")
        raw_path = value.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError(f"--files value for {key} must include a path string 'path'")
        raw_uris = value.get("raw_uris")
        if raw_uris is None:
            uris: tuple[str, ...] = ()
        elif not isinstance(raw_uris, list) or not all(
            isinstance(u, str) and u.strip() for u in raw_uris
        ):
            raise ValueError(f"--files value for {key}: raw_uris must be a list of URIs")
        else:
            uris = tuple(u.strip() for u in raw_uris)
        items.append(FilesTarget(test_id=test_id, path=Path(raw_path), raw_uris=uris))
    return tuple(items)


def parse_cycles(spec: str | None) -> Callable[[int], bool] | None:
    """``1-10,20,50-`` → a predicate. Inclusive, 1-based. ``None`` keeps every cycle."""
    if spec is None:
        return None
    pieces = [part.strip() for part in spec.split(",")]
    if not pieces or any(not part for part in pieces):
        raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-")
    ranges: list[tuple[int, int | None]] = []
    for part in pieces:
        try:
            if part.endswith("-") and part[:-1].isdigit():
                ranges.append((int(part[:-1]), None))
            elif "-" in part:
                start_text, end_text = part.split("-", 1)
                start, end = int(start_text), int(end_text)
                if end < start:
                    raise ValueError
                ranges.append((start, end))
            else:
                ranges.append((int(part), int(part)))
        except ValueError as exc:
            raise ValueError(f"bad --cycles {spec!r}; expected 1-10,20,50-") from exc

    def wanted(cycle: int) -> bool:
        return any(start <= cycle and (end is None or cycle <= end) for start, end in ranges)

    return wanted


def parse_max_rows(value: int) -> int:
    if value < 1:
        raise ValueError("--max-rows must be at least 1")
    return value


def _default_load_cellpy(path: Path):
    """Open a ``.cellpy`` for ``read``. v9 (zip) files are opened without raw rows.

    ``read`` needs steps, summary and metadata only; a cell built from many raw
    files can hold far more raw rows than fit in memory. HDF5 files have no
    raw-less load.
    """
    import cellpy

    if zipfile.is_zipfile(path):
        return cellpy.get(str(path), load_raw=False)
    return cellpy.get(str(path))


def _missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        # NaN and pandas NaT are the only values unequal to themselves; no pandas import needed.
        return value != value  # noqa: PLR0124
    except Exception:  # noqa: BLE001 - exotic objects may refuse comparison
        return False


def _json_scalar(value: Any) -> Any:
    if _missing(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return value
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        text = isoformat()
        return text[:-6] + "Z" if text.endswith("+00:00") else text
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return None
    if type(value).__name__.startswith("int"):
        return int(number)
    return number


def _has_column(frame, name: str) -> bool:
    return name in list(getattr(frame, "columns", []))


def _column_values(frame, name: str) -> list[Any]:
    return [_json_scalar(value) for value in frame[name]]


def _cycle_column(frame, what: str) -> str | None:
    """Name of the cycle column in ``frame``, if any.

    cellpy v9 summaries store 1-based cycles in ``cycle_num`` and use a 0-based
    ``RangeIndex`` (#22). Prefer ``cycle_num``, then ``cycle_index`` (older
    files), then ``cycle``. Steps usually name the column ``cycle``.
    """
    names = ("cycle_num", "cycle_index", "cycle") if what == "summary" else ("cycle", "cycle_index", "cycle_num")
    for name in names:
        if _has_column(frame, name):
            return name
    return None


def _cycle_numbers(frame, what: str) -> list[Any]:
    name = _cycle_column(frame, what)
    if name is not None:
        return _column_values(frame, name)
    index = getattr(frame, "index", None)
    if index is None:
        return []
    return [_json_scalar(value) for value in index]


def _cycle_source(frame, what: str) -> str:
    """Reported ``source`` for the cycle series (actual column, or index fallback)."""
    return _cycle_column(frame, what) or "index"


def _unit(cell, kind: str) -> str | None:
    units = getattr(cell, "cellpy_units", None)
    if units is None:
        return None
    charge = getattr(units, "charge", None)
    if kind == "charge":
        return charge
    if kind == "gravimetric":
        specific = getattr(units, "specific_gravimetric", None)
        return f"{charge}/{specific}" if charge and specific else None
    if kind == "areal":
        specific = getattr(units, "specific_areal", None)
        return f"{charge}/{specific}" if charge and specific else None
    return None


def _positive_attr(cell, *names: str) -> bool:
    data = getattr(cell, "data", None)
    for obj in (cell, data):
        if obj is None:
            continue
        for name in names:
            value = getattr(obj, name, None)
            if value is None or _missing(value):
                continue
            try:
                return float(value) > 0
            except (TypeError, ValueError):
                return False
    return False


def _frame(cell, what: str):
    data = getattr(cell, "data", None)
    if data is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    frame = getattr(data, what, None)
    if frame is None:
        raise ProcessingError(f"loaded cell has no {what} table")
    return frame


def _slice_frame_for_uris(
    cell,
    frame,
    what: str,
    *,
    test_id: int,
    raw_uris: tuple[str, ...],
    path_map: list[tuple[str, str]],
):
    """Filter summary/steps to compact ids that match ``raw_uris`` (batbase graphs).

    Requires a ``test_id`` column on the frame. Cycle-number fallbacks are not
    used: cycle indices restart per test in campaign files, so filtering by
    ``cycle_num`` alone would keep sibling experiments' rows.
    """
    data = getattr(cell, "data", None)
    raw_files = getattr(data, "raw_data_files", None) or []
    matched = _match_compact_test_ids(raw_files, {test_id: raw_uris}, path_map)
    tids = matched.get(test_id) or []
    if not tids:
        raise ProcessingError(
            f"Test {test_id}: none of its raw files matched the .cellpy file."
        )
    if frame is None or not _has_column(frame, "test_id"):
        raise ProcessingError(
            f"Test {test_id}: {what} has no test_id column; cannot select one "
            "experiment from this cell-level .cellpy file."
        )
    return frame[frame["test_id"].isin(tids)]


def _select_rows(
    cycles: list[Any], wanted: Callable[[int], bool] | None, max_rows: int | None
) -> tuple[list[int], bool]:
    chosen = []
    for index, cycle in enumerate(cycles):
        if wanted is not None:
            if cycle is None:
                continue
            try:
                number = int(cycle)
            except (TypeError, ValueError):
                continue
            if not wanted(number):
                continue
        chosen.append(index)
    if max_rows is None:
        return chosen, False
    truncated = len(chosen) > max_rows
    return chosen[:max_rows], truncated


def _lookup_capacity(cycles: list[Any], capacities: list[Any], cycle: int) -> float | None:
    for current, capacity in zip(cycles, capacities, strict=False):
        if current is None or capacity is None:
            continue
        try:
            if int(current) == cycle and float(capacity) > 0:
                return float(capacity)
        except (TypeError, ValueError):
            continue
    return None


def _retention_reference(
    cycles: list[Any], absolute: list[Any], retention_ref: int | None
) -> tuple[int | None, float | None, str | None]:
    """First positive discharge cycle, or ``retention_ref`` when that cycle has capacity."""
    if retention_ref is None:
        for cycle, capacity in zip(cycles, absolute, strict=False):
            if cycle is None or capacity is None:
                continue
            try:
                if float(capacity) > 0:
                    return int(cycle), float(capacity), None
            except (TypeError, ValueError):
                continue
        return None, None, "retention reference cycle is missing or has no discharge capacity"
    ref_capacity = _lookup_capacity(cycles, absolute, retention_ref)
    if ref_capacity is None:
        message = f"retention reference cycle {retention_ref} is missing or has no discharge capacity"
        return retention_ref, None, message
    return retention_ref, ref_capacity, None


def _summary_columns(cell, frame, series: tuple[str, ...], retention_ref: int | None) -> tuple[list, dict, int | None, list[str]]:
    cycles = _cycle_numbers(frame, "summary")
    absolute = (
        _column_values(frame, "discharge_capacity_absolute")
        if _has_column(frame, "discharge_capacity_absolute")
        else [None] * len(cycles)
    )
    ref_cycle, ref_capacity, ref_warning = _retention_reference(cycles, absolute, retention_ref)
    warning: list[str] = []
    if retention_ref is not None and "capacity_retention" in series and ref_warning:
        warning.append(ref_warning)

    columns = []
    data: dict[str, list] = {}
    for name in series:
        source = _cycle_source(frame, "summary") if name == "cycle" else SERIES_SOURCES[name]
        if name == "cycle":
            unit = None
        elif name == "capacity_retention" or name == "coulombic_efficiency":
            unit = "%"
        elif name.endswith("_gravimetric"):
            unit = _unit(cell, "gravimetric")
        elif name.endswith("_areal"):
            unit = _unit(cell, "areal")
        else:
            unit = _unit(cell, "charge")
        columns.append({"name": name, "unit": unit, "source": source})
        if name == "cycle":
            data[name] = cycles
            continue
        if name == "capacity_retention":
            data[name] = []
            continue
        if name.endswith("_gravimetric") and not _positive_attr(cell, "mass", "active_mass"):
            warning.append("no active mass: *_gravimetric is null")
            data[name] = [None] * len(cycles)
            continue
        if name.endswith("_areal") and not _positive_attr(cell, "active_electrode_area", "area"):
            warning.append("no electrode area: *_areal is null")
            data[name] = [None] * len(cycles)
            continue
        if not _has_column(frame, source):
            warning.append(f"column {source} is missing in this file")
            data[name] = [None] * len(cycles)
            continue
        data[name] = _column_values(frame, source)
    if "capacity_retention" in series:
        values = data.get("discharge_capacity")
        if values is None:
            values = absolute
        data["capacity_retention"] = [
            None if ref_capacity is None or value is None else value / ref_capacity * 100 for value in values
        ]
    return columns, data, ref_cycle, warning


def _passthrough_columns(frame, names: tuple[str, ...]) -> tuple[list, dict, list[str]]:
    columns = []
    data: dict[str, list] = {}
    warnings: list[str] = []
    width = len(frame)
    for name in names:
        columns.append({"name": name, "unit": None, "source": name})
        if _has_column(frame, name):
            data[name] = _column_values(frame, name)
        else:
            warnings.append(f"column {name} is missing in this file")
            data[name] = [None] * width
    return columns, data, warnings


def _step_columns(frame) -> tuple[str, ...]:
    return tuple(str(name) for name in list(frame.columns))


def _series_unit(cell, name: str) -> str | None:
    if name in {"capacity_retention", "coulombic_efficiency"}:
        return "%"
    if name.endswith("_gravimetric"):
        return _unit(cell, "gravimetric")
    if name.endswith("_areal"):
        return _unit(cell, "areal")
    if name == "cycle":
        return None
    if name in SERIES_SOURCES:
        return _unit(cell, "charge")
    return None


def _aligned(values: list[Any], width: int) -> list[Any]:
    if len(values) == width:
        return values
    return (values + [None] * width)[:width]


def _cycle_first(names: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    ordered = list(names)
    if "cycle" in ordered:
        ordered = ["cycle"] + [name for name in ordered if name != "cycle"]
    return tuple(ordered)


def _vocabulary_values(
    cell, frame, name: str, cycles: list[Any], width: int
) -> tuple[str | None, list[Any], list[str]]:
    unit = _series_unit(cell, name)
    if name == "cycle":
        return unit, _aligned(cycles, width), []
    if name.endswith("_gravimetric") and not _positive_attr(cell, "mass", "active_mass"):
        return unit, [None] * width, ["no active mass: *_gravimetric is null"]
    if name.endswith("_areal") and not _positive_attr(cell, "active_electrode_area", "area"):
        return unit, [None] * width, ["no electrode area: *_areal is null"]
    source = SERIES_SOURCES[name]
    if not _has_column(frame, source):
        return unit, [None] * width, [f"column {name} is missing in this file"]
    return unit, _aligned(_column_values(frame, source), width), []


def _raw_values(frame, name: str, width: int) -> tuple[str | None, list[Any], list[str]]:
    if not _has_column(frame, name):
        return None, [None] * width, [f"column {name} is missing in this file"]
    return None, _aligned(_column_values(frame, name), width), []


def _batbase_table(
    cell, frame, what: str, names: tuple[str, ...] | None, retention_ref: int | None
) -> tuple[list, dict, int | None, list[str]]:
    """Columns for BatBase's row layout.

    ``names is None`` selects the summary vocabulary, or every step column.
    Names in ``SERIES_SOURCES`` are translated. Any other name is read from
    the frame. ``cycle`` is first when it is in the selection.
    """
    if names is None:
        names = DEFAULT_SERIES if what == "summary" else _step_columns(frame)
    names = _cycle_first(names)
    width = len(frame)
    cycles = _aligned(_cycle_numbers(frame, what), width)
    if _has_column(frame, "discharge_capacity_absolute"):
        absolute = _aligned(_column_values(frame, "discharge_capacity_absolute"), width)
    else:
        absolute = [None] * width
    ref_cycle, ref_capacity, ref_warning = _retention_reference(cycles, absolute, retention_ref)
    columns: list[dict[str, str | None]] = []
    data: dict[str, list] = {}
    warnings: list[str] = []
    if "capacity_retention" in names and ref_warning:
        warnings.append(ref_warning)
    for name in names:
        if name == "capacity_retention":
            columns.append({"name": name, "unit": "%", "source": "derived"})
            continue
        if name in SERIES_SOURCES:
            unit, values, notes = _vocabulary_values(cell, frame, name, cycles, width)
            source = _cycle_source(frame, what) if name == "cycle" else SERIES_SOURCES[name]
        else:
            unit, values, notes = _raw_values(frame, name, width)
            source = name
        warnings.extend(notes)
        columns.append({"name": name, "unit": unit, "source": source})
        data[name] = values
    if any(column["name"] == "capacity_retention" for column in columns):
        base = data.get("discharge_capacity", absolute)
        data["capacity_retention"] = [
            None if ref_capacity is None or value is None else value / ref_capacity * 100 for value in base
        ]
    return columns, data, ref_cycle, list(dict.fromkeys(warnings))


def _meta(cell, path: Path) -> dict[str, Any]:
    data = getattr(cell, "data", None)
    units = getattr(cell, "cellpy_units", None)
    summary = getattr(data, "summary", None) if data is not None else None
    cycles = _cycle_numbers(summary, "summary") if summary is not None else []
    times: list[Any] = []
    if summary is not None and _has_column(summary, "date_time"):
        times = [_json_scalar(value) for value in summary["date_time"]]
        times = [value for value in times if value is not None]
    raw_names = []
    for item in getattr(data, "raw_data_files", None) or []:
        raw_names.append(getattr(item, "name", None) or str(item))

    def number(*names: str):
        for obj in (cell, data):
            if obj is None:
                continue
            for name in names:
                value = getattr(obj, name, None)
                if not _missing(value):
                    return _json_scalar(value)
        return None

    def unit(name: str):
        return getattr(units, name, None) if units is not None else None

    meta = {
        "cell_name": getattr(cell, "cell_name", None),
        "mass": number("mass", "active_mass"),
        "mass_unit": unit("mass"),
        "area": number("active_electrode_area", "area"),
        "area_unit": unit("area"),
        "nominal_capacity": number("nominal_capacity", "nom_cap"),
        "nominal_capacity_unit": unit("nominal_capacity"),
        "instrument": getattr(cell, "tester", None) or getattr(cell, "instrument", None),
        "raw_file_names": raw_names,
        "cycles": len({cycle for cycle in cycles if cycle is not None}) or None,
        "first_test_time": times[0] if times else None,
        "last_test_time": times[-1] if times else None,
        "cellpy_version": _distribution_version("cellpy"),
        "file_format": _cellpy_file_format(path),
    }
    return {key: meta[key] for key in META_KEYS}


def _cellpy_file_format(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as archive:
            document = json.loads(archive.read("meta.json"))
    except (OSError, KeyError, json.JSONDecodeError, zipfile.BadZipFile):
        return None
    version_number = document.get("cellpy_file_version")
    return f"v{version_number}" if version_number else None


@dataclass
class ReadResult:
    """JSON for one ``read`` input."""

    ok: bool
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    test_id: int | None = None
    uri: str | None = None
    path: str | None = None
    size: int | None = None
    mtime: str | None = None
    what: str | None = None
    columns: list[dict[str, Any]] | None = None
    data: dict[str, list] | None = None
    meta: dict[str, Any] | None = None
    retention_ref_cycle: int | None = None
    rows: int | None = None
    truncated: bool | None = None
    layout: str = "columns"

    def as_dict(self) -> dict[str, Any]:
        if self.layout == "rows":
            return self._rows_dict()
        payload: dict[str, Any] = {
            "ok": self.ok,
            "error": self.error,
            "warnings": self.warnings,
            "test_id": self.test_id,
            "uri": self.uri,
            "path": self.path,
            "size": self.size,
            "mtime": self.mtime,
            "what": self.what,
        }
        if self.what == "meta":
            payload["meta"] = self.meta
            return payload
        payload["columns"] = self.columns
        payload["data"] = self.data
        if self.what == "summary":
            payload["retention_ref_cycle"] = self.retention_ref_cycle
        payload["rows"] = self.rows
        payload["truncated"] = self.truncated
        return payload

    def _rows_dict(self) -> dict[str, Any]:
        """BatBase worker shape: string columns, a units map, and list rows."""
        payload: dict[str, Any] = {
            "test_id": self.test_id,
            "ok": self.ok,
            "error": self.error,
        }
        if not self.ok:
            payload["mtime"] = self.mtime
            return payload
        if self.what == "meta":
            payload["columns"] = []
            payload["units"] = {}
            payload["rows"] = []
            payload["meta"] = self.meta
            payload["mtime"] = self.mtime
        else:
            names = [column["name"] for column in (self.columns or [])]
            table = self.data or {}
            payload["columns"] = names
            payload["units"] = {column["name"]: column["unit"] for column in (self.columns or [])}
            payload["rows"] = [[table[name][index] for name in names] for index in range(self.rows or 0)]
            payload["mtime"] = self.mtime
            if self.truncated:
                payload["truncated"] = True
        if self.warnings:
            payload["warnings"] = self.warnings
        return payload


def _slice_columns(columns: list[dict], data: dict[str, list], indexes: list[int]) -> dict[str, list]:
    return {column["name"]: [data[column["name"]][index] for index in indexes] for column in columns}


def read_cellpy(
    path: Path,
    *,
    uri: str,
    test_id: int | None,
    what: str,
    series: tuple[str, ...] | None,
    columns: tuple[str, ...] | None,
    cycles: Callable[[int], bool] | None,
    retention_ref: int | None,
    max_rows: int | None,
    layout: str = "columns",
    load: Callable[[Path], Any] = _default_load_cellpy,
    raw_uris: tuple[str, ...] = (),
    path_map: list[tuple[str, str]] | None = None,
) -> ReadResult:
    """Read one ``.cellpy`` file. Does not write and does not call the network.

    ``layout="columns"`` is the ``--file`` / test-id JSON (``rows`` is a count).
    ``layout="rows"`` is the BatBase ``--files`` JSON (``rows`` is a list of
    lists). In that layout ``columns`` is the ``--columns`` selection, and
    ``None`` selects the summary vocabulary or every step column. ``series``
    is ignored. ``max_rows is None`` does not cap the table.

    ``raw_uris`` (optional, with ``layout="rows"``) selects one BatBase
    experiment inside a cell-level file via the same URI→compact-id match as
    checkup ``readings_tests``.
    """
    result = ReadResult(ok=True, test_id=test_id, uri=uri, what=what, path=str(path), layout=layout)
    if not path.exists():
        result.ok = False
        result.error = f"FileNotFoundError: {path} not found"
        return result
    try:
        result.size, result.mtime = _file_stamp(path)
        cell = load(path)
        if what == "meta":
            result.meta = _meta(cell, path)
            return result
        frame = _frame(cell, what)
        if raw_uris:
            if test_id is None:
                raise ProcessingError("raw_uris requires a test_id")
            frame = _slice_frame_for_uris(
                cell,
                frame,
                what,
                test_id=test_id,
                raw_uris=raw_uris,
                path_map=path_map or [],
            )
        warnings: list[str] = []
        if layout == "rows":
            built, table, ref_cycle, warnings = _batbase_table(cell, frame, what, columns, retention_ref)
            if what == "summary":
                result.retention_ref_cycle = ref_cycle
            cycle_values = table.get("cycle") or _cycle_numbers(frame, what)
        elif what == "summary":
            built, table, ref_cycle, warnings = _summary_columns(cell, frame, series or DEFAULT_SERIES, retention_ref)
            if columns:
                extra_columns, extra_table, extra_warnings = _passthrough_columns(frame, columns)
                built.extend(extra_columns)
                table.update(extra_table)
                warnings.extend(extra_warnings)
            result.retention_ref_cycle = ref_cycle
            cycle_values = table.get("cycle") or _cycle_numbers(frame, "summary")
        else:
            chosen = columns or _step_columns(frame)
            built, table, warnings = _passthrough_columns(frame, chosen)
            cycle_values = _cycle_numbers(frame, "steps")
        indexes, truncated = _select_rows(cycle_values, cycles, max_rows)
        result.columns = built
        result.data = _slice_columns(built, table, indexes)
        result.rows = len(indexes)
        result.truncated = truncated
        result.warnings = list(dict.fromkeys(warnings))
    except Exception as exc:  # noqa: BLE001 - reported in the result
        result.ok = False
        result.error = f"{type(exc).__name__}: {exc}"
        result.columns = None
        result.data = None
        result.meta = None
        result.rows = None
        result.truncated = None
        result.warnings = []
    return result
