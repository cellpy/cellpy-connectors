"""The metadata mapping, branch by branch (#85): ``meta_json``, ``stamp_meta_document``,
``apply_cell_meta`` and the BatBase lab-cell keywords. Written before #85's refactor,
on the code as it was. No cellpy data files.
"""

from __future__ import annotations

import json
import logging
import math
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cellpy_connectors.batbase.metadata import cell_metadata
from cellpy_connectors.processing.cellmeta import apply_cell_meta
from cellpy_connectors.processing.cellpy_meta import meta_json
from cellpy_connectors.processing.files import distribution_version, stamp_meta_document
from cellpy_connectors.processing.read_options import META_KEYS

# -- meta_json --------------------------------------------------------------------


class _Summary:
    """A summary frame: columns, index and item access."""

    def __init__(self, columns: dict[str, list[Any]]) -> None:
        self._columns = columns
        self.columns = list(columns)
        self.index = list(range(len(next(iter(columns.values()))))) if columns else []

    def __getitem__(self, name: str) -> list[Any]:
        return self._columns[name]


def _cell(data: Any = None, units: Any = None, **attrs: Any) -> SimpleNamespace:
    return SimpleNamespace(data=data, cellpy_units=units, **attrs)


def _meta(cell: object, tmp_path: Path) -> dict[str, Any]:
    return meta_json(cell, tmp_path / "missing.cellpy")


def test_meta_has_every_key_in_order(tmp_path: Path) -> None:
    assert list(_meta(_cell(), tmp_path)) == list(META_KEYS)


@pytest.mark.parametrize(
    ("on_cell", "on_data", "key", "expected"),
    [
        ({"mass": 1.5}, {"mass": 9.0}, "mass", 1.5),  # the cell wins over data
        ({}, {"mass": 2.5}, "mass", 2.5),  # else data
        ({"active_mass": 3.5}, {}, "mass", 3.5),  # second name
        ({"mass": math.nan}, {"active_mass": 4.5}, "mass", 4.5),  # NaN is missing
        ({"area": 1.0}, {}, "area", 1.0),
        ({"active_electrode_area": 2.0, "area": 9.0}, {}, "area", 2.0),
        ({}, {"nom_cap": 64.0}, "nominal_capacity", 64.0),
        ({"nominal_capacity": None}, {}, "nominal_capacity", None),
    ],
)
def test_meta_numbers_come_from_the_cell_then_its_data(
    tmp_path: Path, on_cell: dict[str, Any], on_data: dict[str, Any], key: str, expected: object
) -> None:
    assert _meta(_cell(SimpleNamespace(**on_data), **on_cell), tmp_path)[key] == expected


def test_meta_without_data_units_or_summary(tmp_path: Path) -> None:
    meta = _meta(_cell(None, None, mass=1.0, cell_name="LGV"), tmp_path)
    assert meta["mass"] == 1.0 and meta["cell_name"] == "LGV"
    assert (meta["mass_unit"], meta["area_unit"], meta["nominal_capacity_unit"]) == (None, None, None)
    assert (meta["cycles"], meta["first_test_time"], meta["last_test_time"]) == (None, None, None)
    assert meta["raw_file_names"] == []
    assert meta["instrument"] is None
    assert meta["file_format"] is None
    assert meta["cellpy_version"] == distribution_version("cellpy")


def test_meta_units_instrument_and_raw_names(tmp_path: Path) -> None:
    units = SimpleNamespace(mass="mg", area="cm**2", nominal_capacity="mAh/g")
    data = SimpleNamespace(raw_data_files=[SimpleNamespace(name="Test1.csv"), "Test2.csv", SimpleNamespace(name="")])
    meta = _meta(_cell(data, units, tester="pec", instrument="arbin"), tmp_path)
    assert (meta["mass_unit"], meta["area_unit"], meta["nominal_capacity_unit"]) == ("mg", "cm**2", "mAh/g")
    assert meta["instrument"] == "pec", "tester before instrument"
    assert meta["raw_file_names"][:2] == ["Test1.csv", "Test2.csv"]
    assert meta["raw_file_names"][2].startswith("namespace("), "no name: str() of the item"
    assert _meta(_cell(None, instrument="arbin"), tmp_path)["instrument"] == "arbin"


def test_meta_cycles_and_test_times(tmp_path: Path) -> None:
    summary = _Summary(
        {
            "cycle_num": [1, 2, 2, 3],
            "date_time": [None, "2026-01-01T00:00:00", "2026-01-02T00:00:00", math.nan],
        }
    )
    meta = _meta(_cell(SimpleNamespace(summary=summary)), tmp_path)
    assert meta["cycles"] == 3, "distinct cycles"
    assert (meta["first_test_time"], meta["last_test_time"]) == ("2026-01-01T00:00:00", "2026-01-02T00:00:00")


def test_meta_no_cycles_is_none(tmp_path: Path) -> None:
    meta = _meta(_cell(SimpleNamespace(summary=_Summary({"other": []}))), tmp_path)
    assert meta["cycles"] is None and meta["first_test_time"] is None


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        ({"meta.json": json.dumps({"cellpy_file_version": 9})}, "v9"),
        ({"meta.json": json.dumps({"other": 1})}, None),
        ({"meta.json": "{nope"}, None),
        ({"raw.parquet": "x"}, None),
        (None, None),  # not a zip
    ],
)
def test_meta_file_format(tmp_path: Path, members: dict[str, str] | None, expected: str | None) -> None:
    path = tmp_path / "cell.cellpy"
    if members is None:
        path.write_bytes(b"not a zip")
    else:
        with zipfile.ZipFile(path, "w") as archive:
            for name, body in members.items():
                archive.writestr(name, body)
    assert meta_json(_cell(), path)["file_format"] == expected


# -- stamp_meta_document ----------------------------------------------------------


def _document() -> dict[str, Any]:
    return {
        "cell": {"cell_name": "old", "mass": 0, "comment": "c"},
        "tests": {
            "0": {"test_id": 0, "cell_name": "old", "uuid": "u0", "cell": {"cell_name": "old", "mass": 0}},
            "1": {"test_id": 1, "cell_name": "old", "uuid": "u1", "cell": {"mass": 0}},
            "2": "not a test",
        },
    }


def test_stamp_sets_shared_keys_only_where_they_exist() -> None:
    document = _document()
    stamp_meta_document(document, {"mass": 1.5, "colour": "red"})
    assert document["cell"] == {"cell_name": "old", "mass": 1.5, "comment": "c"}
    assert document["tests"]["0"]["cell"]["mass"] == 1.5 and document["tests"]["1"]["cell"]["mass"] == 1.5
    assert "colour" not in json.dumps(document)
    assert document["tests"]["2"] == "not a test"


def test_stamp_identity_keys_go_to_every_test_without_compact_ids() -> None:
    document = _document()
    stamp_meta_document(document, {"cell_name": "new", "uuid": "U"})
    tests = document["tests"]
    assert [tests[k]["cell_name"] for k in ("0", "1")] == ["new", "new"]
    assert [tests[k]["uuid"] for k in ("0", "1")] == ["U", "U"]
    assert tests["0"]["cell"]["cell_name"] == "new"
    assert document["cell"]["cell_name"] == "old", "identity keys never go to the common block"


def test_stamp_identity_keys_only_go_to_the_compact_tests() -> None:
    document = _document()
    stamp_meta_document(document, {"cell_name": "new", "mass": 2.0}, compact_test_ids={1})
    tests = document["tests"]
    assert (tests["0"]["cell_name"], tests["1"]["cell_name"]) == ("old", "new")
    assert tests["0"]["cell"]["mass"] == 2.0, "shared keys still go everywhere"


def test_stamp_matches_compact_ids_by_key_when_a_test_has_no_test_id() -> None:
    document = {"tests": {"3": {"cell_name": "old"}, "4": {"cell_name": "old"}}}
    stamp_meta_document(document, {"cell_name": "new"}, compact_test_ids={4})
    assert (document["tests"]["3"]["cell_name"], document["tests"]["4"]["cell_name"]) == ("old", "new")


def test_stamp_without_tests_or_cell() -> None:
    document: dict[str, Any] = {}
    stamp_meta_document(document, {"mass": 1.0})
    assert document == {}


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        (None, {"batbase": {"source_name": "batbase", "external_id": "7"}}),
        ({"other": {"x": 1}}, {"other": {"x": 1}, "batbase": {"source_name": "batbase", "external_id": "7"}}),
        ("broken", {"batbase": {"source_name": "batbase", "external_id": "7"}}),
    ],
)
def test_stamp_external_link(before: object, expected: dict[str, Any]) -> None:
    document: dict[str, Any] = {} if before is None else {"external_links": before}
    stamp_meta_document(document, {}, external_id=7, external_source="batbase")
    assert document["external_links"] == expected


def test_stamp_external_link_needs_id_and_source() -> None:
    for kwargs in ({"external_id": 7}, {"external_source": "batbase"}):
        document: dict[str, Any] = {}
        stamp_meta_document(document, {}, **kwargs)
        assert "external_links" not in document


# -- apply_cell_meta --------------------------------------------------------------


def _loaded_cell(provenance: object = None) -> SimpleNamespace:
    data = SimpleNamespace(
        meta_common=SimpleNamespace(cell_name=None, mass=None),
        meta_test_dependent=SimpleNamespace(channel=None, mass=None),
    )
    if provenance is not None:
        data._provenance = provenance
    return SimpleNamespace(data=data)


def test_apply_puts_each_key_on_the_first_holder_that_has_it() -> None:
    cell = _loaded_cell()
    apply_cell_meta(cell, {"cell_name": "LGV", "mass": 1.5, "channel": 3, "colour": "red"})
    assert (cell.data.meta_common.cell_name, cell.data.meta_common.mass) == ("LGV", 1.5)
    assert cell.data.meta_test_dependent.mass is None, "meta_common first"
    assert cell.data.meta_test_dependent.channel == 3
    assert not hasattr(cell.data.meta_common, "colour")


def test_apply_puts_uuids_without_a_holder_into_provenance() -> None:
    cell = _loaded_cell(provenance={})
    apply_cell_meta(cell, {"uuid": "U", "source_uuid": "S", "colour": "red"})
    assert cell.data._provenance == {"uuid": "U", "source_uuid": "S"}
    no_provenance = _loaded_cell(provenance="not a dict")
    apply_cell_meta(no_provenance, {"uuid": "U"})
    assert no_provenance.data._provenance == "not a dict"


def test_apply_without_data_does_nothing() -> None:
    cell = SimpleNamespace()
    apply_cell_meta(cell, {"cell_name": "LGV", "uuid": "U"}, external_id=7, external_source="batbase")
    assert vars(cell) == {}


def test_apply_sets_the_external_link_beside_existing_ones() -> None:
    contract = pytest.importorskip("cellpy.readers.metadata_sources.contract")
    cell = _loaded_cell()
    cell.data.external_links = {"other": "kept"}
    apply_cell_meta(cell, {}, external_id=7, external_source="batbase")
    assert cell.data.external_links["other"] == "kept"
    link = cell.data.external_links["batbase"]
    assert isinstance(link, contract.ExternalLink)
    assert (link.source_name, link.external_id) == ("batbase", "7")


def test_apply_only_logs_when_the_link_cannot_be_set(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setitem(sys.modules, "cellpy.readers.metadata_sources.contract", None)
    cell = _loaded_cell()
    with caplog.at_level(logging.DEBUG, logger="cellpy_connectors.processing.cellmeta"):
        apply_cell_meta(cell, {"cell_name": "LGV"}, external_id=7, external_source="batbase")
    assert cell.data.meta_common.cell_name == "LGV"
    assert not hasattr(cell.data, "external_links")
    assert "batbase: could not set external link on the cell" in caplog.text


# -- BatBase lab-cell keywords (through cell_metadata) --------------------------------


def _lab(basis: dict[str, Any], **row: Any) -> dict[str, Any]:
    return cell_metadata({"specific_basis": basis, **row}).get_kwargs


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({}, "cathode"),  # blank test_mode is BatBase's "normal"
        ({"test_mode": "normal", "cell_type": "fc"}, "full_cell"),
        ({"test_mode": "inverted (anode mode)"}, "anode"),
        ({"test_mode": "x"}, None),  # unknown: no cycle_mode keyword
    ],
)
def test_lab_cycle_mode(row: dict[str, Any], expected: str | None) -> None:
    assert _lab({}, **row).get("cycle_mode") == expected


@pytest.mark.parametrize(
    ("basis", "expected"),
    [
        ({"mass": 1.2}, {"mass": "1.2 mg"}),
        ({"mass": 1.2, "mass_unit": "g"}, {"mass": "1.2 g"}),
        ({"area": 2.0}, {"area": "2.0 cm**2"}),
        ({"area": 2.0, "area_unit": "mm2"}, {"area": "2.0 mm2"}),
        ({"mass": 0, "area": -1, "mass_unit": "g"}, {}),
        ({"mass": "x", "area": True}, {}),
    ],
)
def test_lab_mass_and_area(basis: dict[str, Any], expected: dict[str, str]) -> None:
    got = _lab(basis)
    assert {k: got[k] for k in ("mass", "area") if k in got} == expected


@pytest.mark.parametrize(
    ("basis", "row", "expected"),
    [
        # the test's own nominal capacity wins, when its basis is known
        ({"mass": 1.0, "nominal_gravimetric": 300}, {"nominal_capacity_value": 350, "nominal_capacity_unit": "mAh/g"},
         ("350.0 mAh/g", "gravimetric")),
        ({}, {"nominal_capacity_value": 2, "nominal_capacity_unit": "Ah"}, ("2.0 Ah", "absolute")),
        # else the basis' gravimetric, then areal value
        ({"mass": 1.0, "nominal_gravimetric": 300}, {}, ("300.0 mAh/g", "gravimetric")),
        ({"area": 1.0, "nominal_areal": 3}, {}, ("3.0 mAh/cm**2", "areal")),
        ({"mass": 1.0, "area": 1.0, "nominal_gravimetric": 300, "nominal_areal": 3}, {}, ("300.0 mAh/g", "gravimetric")),
        # a specific capacity without its basis is dropped
        ({"nominal_gravimetric": 300}, {}, None),
        ({"mass": 1.0, "nominal_areal": 3}, {}, None),
        ({}, {"nominal_capacity_value": 350, "nominal_capacity_unit": "mAh/g"}, None),
    ],
)
def test_lab_nominal_capacity(basis: dict[str, Any], row: dict[str, Any], expected: tuple[str, str] | None) -> None:
    got = _lab(basis, **row)
    pair = (got["nominal_capacity"], got["nom_cap_specifics"]) if "nominal_capacity" in got else None
    assert pair == expected
