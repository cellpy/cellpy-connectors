"""BatBase test-experiment row → `CellMetadata` (#25)."""

from __future__ import annotations

import math
from typing import Any

from cellpy_connectors.batbase.source import batbase_cycle_mode, clean_text
from cellpy_connectors.client import JsonValue
from cellpy_connectors.processing.cellmeta import CellMetadata

#: The ``external_links`` key for a BatBase experiment id on a cell.
EXTERNAL_SOURCE = "batbase"


# -- cell metadata (#25) -------------------------------------------------

#: Metadata keys that go to ``cellpy.get`` (steps and summary depend on them).
GET_META_KEYS = ("cycle_mode", "nominal_capacity", "nom_cap_specifics", "mass", "area")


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


def _positive(value: JsonValue) -> float | None:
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
    unit = clean_text(row.get("nominal_capacity_unit"))
    specifics = _NOM_CAP_SPECIFICS.get(unit or "")
    if value is None or unit is None or specifics is None:
        return None
    return f"{value} {_pint_unit(unit)}", specifics


def cell_metadata(row: dict[str, Any]) -> CellMetadata:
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
        get_kwargs.update(_lab_cell_kwargs(row, basis, nominal))
    label = clean_text(row.get("label"))
    if label:
        meta["cell_name"] = label
    external_id = _apply_cellpy_meta(row.get("cellpy_meta"), get_kwargs, meta)
    return CellMetadata(get_kwargs=get_kwargs, meta=meta, external_id=external_id, external_source=EXTERNAL_SOURCE)


def _lab_cell_kwargs(row: dict[str, Any], basis: dict[str, Any], nominal: tuple[str, str] | None) -> dict[str, Any]:
    """``cellpy.get`` keywords for an in-house cell: cycle mode, mass, area, nominal capacity."""
    get_kwargs: dict[str, Any] = {}
    # A blank test_mode is BatBase's "normal".
    cycle_mode = batbase_cycle_mode(clean_text(row.get("test_mode")) or "n", clean_text(row.get("cell_type")))
    if cycle_mode:
        get_kwargs["cycle_mode"] = cycle_mode
    for key, default_unit in (("mass", "mg"), ("area", "cm2")):
        quantity = _quantity(basis, key, default_unit)
        if quantity is not None:
            get_kwargs[key] = quantity
    nominal = nominal or _basis_nominal(basis)
    known = {"absolute": True, "gravimetric": "mass" in get_kwargs, "areal": "area" in get_kwargs}
    if nominal is not None and known[nominal[1]]:
        get_kwargs["nominal_capacity"], get_kwargs["nom_cap_specifics"] = nominal
    return get_kwargs


def _quantity(basis: dict[str, Any], key: str, default_unit: str) -> str | None:
    """``"<value> <unit>"`` for a positive basis ``mass`` / ``area``, with its unit or ``default_unit``."""
    value = _positive(basis.get(key))
    if value is None:
        return None
    return f"{value} {_pint_unit(clean_text(basis.get(f'{key}_unit')) or default_unit)}"


def _basis_nominal(basis: dict[str, Any]) -> tuple[str, str] | None:
    """The basis' specific nominal capacity: gravimetric (mAh/g), else areal (mAh/cm²)."""
    gravimetric = _positive(basis.get("nominal_gravimetric"))
    if gravimetric:
        return f"{gravimetric} mAh/g", "gravimetric"
    areal = _positive(basis.get("nominal_areal"))
    if areal:
        return f"{areal} mAh/cm**2", "areal"
    return None


def _apply_cellpy_meta(extra: JsonValue, get_kwargs: dict[str, Any], meta: dict[str, Any]) -> str | None:
    """Let BatBase's ``cellpy_meta`` win key by key; return its ``id`` (the external id)."""
    external_id: str | None = None
    if not isinstance(extra, dict):
        return external_id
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
    return external_id
