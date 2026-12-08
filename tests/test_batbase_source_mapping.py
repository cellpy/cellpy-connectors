"""`batbase/source.py` query dispatch and journal mapping, branch by branch (#86). No cellpy.

A fake client records each API call, so the tests state exactly which BatBase
queries each lookup makes. Written before #86's refactor, on the code as it was.
"""

from __future__ import annotations

import logging
import math
from typing import Any

import pytest

from cellpy_connectors.batbase import source as source_module
from cellpy_connectors.batbase.source import (
    JOURNAL_ENDPOINT,
    TAG_ENDPOINT,
    BatBaseMetadataSource,
    journal_row_files,
    journal_row_to_meta,
)
from cellpy_connectors.errors import ConnectorError


class FakeClient:
    """``get`` / ``get_all`` answered from tables; every call recorded."""

    base_url = "https://batbase.test/"

    def __init__(self, journal: list[Any] | None = None, tags: list[Any] | None = None) -> None:
        self.journal = journal or []
        self.tags = tags or []
        self.by_id: dict[str, Any] = {}
        self.by_tag: dict[Any, list[Any]] = {}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.fail: ConnectorError | None = None

    def get(self, endpoint: str, **params: Any) -> Any:
        self.calls.append(("get", endpoint, params))
        if self.fail is not None:
            raise self.fail
        return self.by_id[endpoint.rsplit("/", 1)[-1]]

    def get_all(self, endpoint: str, **params: Any) -> list[Any]:
        self.calls.append(("get_all", endpoint, params))
        if endpoint == TAG_ENDPOINT:
            return self.tags
        if "cellpy_tag" in params:
            return self.by_tag.get(params["cellpy_tag"], [])
        if "cellpy_tag__name" in params:
            return self.by_tag.get((params["cellpy_tag__name"], params["cellpy_tag__project"]), [])
        return self.journal


def _source(client: FakeClient) -> BatBaseMetadataSource:
    return BatBaseMetadataSource(client)


# -- query kinds ------------------------------------------------------------------


def test_external_id_fetches_one_row() -> None:
    client = FakeClient()
    client.by_id["12"] = {"id": 12}
    assert _source(client)._rows_for("external_id", "12", None) == [{"id": 12}]
    assert client.calls == [("get", f"{JOURNAL_ENDPOINT}/12", {})]


def test_external_id_must_be_digits_and_makes_no_call() -> None:
    client = FakeClient()
    assert _source(client)._rows_for("external_id", "12a", None) == []
    assert client.calls == []


def test_external_id_that_is_not_a_row_gives_nothing() -> None:
    client = FakeClient()
    client.by_id["12"] = ["not", "a", "row"]
    assert _source(client)._rows_for("external_id", "12", None) == []


def test_external_id_not_found_gives_nothing_but_other_errors_are_raised() -> None:
    client = FakeClient()
    client.fail = ConnectorError("gone", status_code=404)
    assert _source(client)._rows_for("external_id", "12", None) == []
    client.fail = ConnectorError("boom", status_code=500)
    with pytest.raises(ConnectorError, match="boom"):
        _source(client)._rows_for("external_id", "12", None)


def test_cell_name_matches_the_label_first() -> None:
    rows = [{"id": 1, "label": " LGV "}, {"id": 2, "name": "LGV"}, {"id": 3, "device_name": "LGV"}]
    assert _source(FakeClient(rows))._rows_for("cell_name", "LGV", None) == [rows[0]]


def test_cell_name_falls_back_to_test_name_or_device_name() -> None:
    rows = [{"id": 1, "label": "other"}, {"id": 2, "name": "LGV"}, {"id": 3, "device_name": "LGV"}, {"id": 4}]
    assert _source(FakeClient(rows))._rows_for("cell_name", "LGV", None) == [rows[1], rows[2]]


def test_test_name_matches_the_name_only() -> None:
    rows = [{"id": 1, "label": "T1"}, {"id": 2, "name": "T1"}]
    assert _source(FakeClient(rows))._rows_for("test_name", "T1", None) == [rows[1]]


def test_journal_listing_drops_non_rows() -> None:
    rows = [{"id": 1, "name": "T1"}, "junk", None]
    assert _source(FakeClient(rows))._rows_for("test_name", "T1", None) == [rows[0]]


def test_an_unknown_kind_gives_nothing_and_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    client = FakeClient([{"id": 1}])
    with caplog.at_level(logging.DEBUG, logger="cellpy_connectors.batbase.source"):
        assert _source(client)._rows_for("colour", "red", None) == []
    assert client.calls == []
    assert "query kind 'colour' not supported" in caplog.text


# -- tags -------------------------------------------------------------------------


def test_numeric_tag_is_a_tag_id() -> None:
    client = FakeClient()
    client.by_tag[5] = [{"id": 1}, "junk"]
    assert _source(client)._rows_for("tag", "5", None) == [{"id": 1}]
    assert client.calls == [("get_all", JOURNAL_ENDPOINT, {"cellpy_tag": 5})]


def test_tag_name_with_a_project_is_filtered_by_the_server() -> None:
    client = FakeClient()
    client.by_tag[("rpt", "7")] = [{"id": 1}, None]
    assert _source(client)._rows_for("tag", "rpt", "7") == [{"id": 1}]
    assert client.calls == [("get_all", JOURNAL_ENDPOINT, {"cellpy_tag__name": "rpt", "cellpy_tag__project": "7"})]


def test_tag_name_without_a_project_resolves_ids_and_dedupes_rows() -> None:
    client = FakeClient(tags=[{"id": 5, "name": "rpt"}, {"id": 6, "name": " rpt "}, {"id": 7, "name": "other"}, "junk"])
    client.by_tag[5] = [{"id": 1}, {"id": 2}]
    client.by_tag[6] = [{"id": 2}, {"id": 3}, "junk"]
    assert _source(client)._rows_for("tag", "rpt", None) == [{"id": 1}, {"id": 2}, {"id": 3}]
    assert client.calls == [
        ("get_all", TAG_ENDPOINT, {}),
        ("get_all", JOURNAL_ENDPOINT, {"cellpy_tag": 5}),
        ("get_all", JOURNAL_ENDPOINT, {"cellpy_tag": 6}),
    ]


# -- the client -------------------------------------------------------------------


def test_the_client_comes_from_the_factory_once() -> None:
    made: list[FakeClient] = []
    source = BatBaseMetadataSource(client_factory=lambda: made.append(FakeClient()) or made[-1])
    assert source.client is source.client
    assert len(made) == 1


def test_the_default_client_is_built_on_first_use(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[object] = []
    monkeypatch.setattr("cellpy_connectors.batbase.client.BatBaseClient", lambda: built.append(1) or "client")
    source = BatBaseMetadataSource()
    assert built == []
    assert source.client == "client" and source.client == "client"
    assert built == [1]


# -- journal_row_to_meta ----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "kept"),
    [(1.5, 1.5), ("2.5", 2.5), (0, None), (-1, None), ("", None), ("heavy", None), (math.nan, None), (None, None), ([1], None)],
)
def test_numbers_must_be_positive_floats(value: Any, kept: float | None) -> None:
    for source_key, target in (("mass", "mass"), ("total_mass", "tot_mass"), ("area", "active_electrode_area"),
                               ("loading", "active_electrode_loading")):
        cell, _ = journal_row_to_meta({source_key: value})
        assert cell.get(target) == kept, (source_key, value)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"nominal_capacity_value": 300, "nominal_capacity_unit": "mAh/g"}, {"nom_cap": 300.0, "nom_cap_specifics": "gravimetric"}),
        ({"nominal_capacity_value": 0.3, "nominal_capacity_unit": "Ah/g"}, {"nom_cap": 300.0, "nom_cap_specifics": "gravimetric"}),
        ({"nominal_capacity_value": 2, "nominal_capacity_unit": "Ah"}, {"nom_cap": 2000.0, "nom_cap_specifics": "absolute"}),
        ({"nom_cap": 3.0, "nominal_capacity_unit": "mAh/cm2"}, {"nom_cap": 3.0, "nom_cap_specifics": "areal"}),
        ({"nominal_capacity_value": 300}, {"nom_cap": 300.0}),  # no unit: value only
        ({"nominal_capacity_value": 5, "nominal_capacity_unit": "Wh"}, {"nom_cap": 5.0}),  # unknown unit
        ({"nominal_capacity_unit": "mAh/g"}, {}),
    ],
)
def test_nominal_capacity(row: dict[str, Any], expected: dict[str, Any]) -> None:
    cell, _ = journal_row_to_meta(row)
    assert {k: cell[k] for k in ("nom_cap", "nom_cap_specifics") if k in cell} == expected


@pytest.mark.parametrize(("code", "expected"), [("hc", "half_cell"), ("fc", "full_cell"), ("3e", "three_electrode"),
                                                 ("sym", "symmetrical"), ("pouch", "pouch"), (" ", None), (None, None)])
def test_cell_type(code: str | None, expected: str | None) -> None:
    cell, _ = journal_row_to_meta({"cell_type": code})
    assert cell.get("cell_type") == expected


def test_text_fields_and_cycle_mode() -> None:
    cell, test = journal_row_to_meta(
        {"comments": " good cell ", "label": "LGV", "test_schedule": "rpt.sdu", "test_mode": "n", "cell_type": "fc", "instrument": "pec"}
    )
    assert cell == {"comment": "good cell", "cell_type": "full_cell"}
    assert test == {"cell_name": "LGV", "cycle_mode": "full_cell", "schedule_file_name": "rpt.sdu"}


def test_blank_text_fields_are_left_out() -> None:
    assert journal_row_to_meta({"comments": " ", "label": "", "test_schedule": None, "test_mode": "x"}) == ({}, {})


# -- journal_row_files ------------------------------------------------------------


@pytest.mark.parametrize("files", [None, "x", {"uri": "a"}])
def test_files_that_are_not_a_list_give_nothing(files: Any) -> None:
    assert journal_row_files({"files": files}) == ()
    assert journal_row_files({}) == ()


def test_each_file_entry() -> None:
    files = [
        {"uri": " smb://raw/a.csv ", "kind": "raw", "order": 2, "size": 10, "mtime": "2026-01-01", "checksum": "abc",
         "instrument_loader": "pec_csv", "location": "lab", "is_primary": False},
        {"uri": "b.csv", "size": "", "kind": None},
        {"uri": "c.csv", "size": 0, "order": None, "mtime": " "},
        {"uri": " "},
        "junk",
    ]
    assert journal_row_files({"files": files}) == (
        {"kind": "raw", "uri": "smb://raw/a.csv", "order": 2, "size": 10, "mtime": "2026-01-01", "checksum": "abc",
         "loader": "pec_csv", "location": "lab"},
        {"kind": "", "uri": "b.csv", "order": 0},
        {"kind": "", "uri": "c.csv", "order": 0, "size": 0},
    )


def test_module_keeps_its_public_names() -> None:
    for name in ("journal_row_to_meta", "journal_row_files", "batbase_cycle_mode", "clean_text", "BatBaseMetadataSource"):
        assert hasattr(source_module, name)
