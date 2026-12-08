"""BatBase worker input and the ``--files`` row JSON, message by message (#84). No cellpy.

``--cellpy-targets`` and ``--files`` come from BatBase's worker; their error
messages reach the worker as usage errors, so they are pinned word for word.
Written before #84's refactor, on the code as it was.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from cellpy_connectors.batbase.formats import (
    FilesTarget,
    files_row_json,
    load_files_map,
    parse_cellpy_targets,
    primary_cellpy_uri,
    raw_files,
    read_targets_text,
)
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.read import ReadResult

# -- --cellpy-targets -----------------------------------------------------------------


def _targets(payload: object, ids: tuple[int, ...] = (7, 8)) -> dict[int, CellpyTargetSpec]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return parse_cellpy_targets(text, list(ids))


def _target_error(payload: object) -> str:
    with pytest.raises(ValueError) as caught:
        _targets(payload)
    return str(caught.value)


def test_targets_path_form() -> None:
    assert _targets({"7": " /data/a.cellpy ", "8": "/data/B.CELLPY"}) == {
        7: CellpyTargetSpec(target="/data/a.cellpy"),
        8: CellpyTargetSpec(target="/data/B.CELLPY"),
    }


def test_targets_object_form() -> None:
    spec = _targets(
        {
            "7": {
                "target": " /d/cell.cellpy ",
                "mode": "append",
                "existing": " /d/old.cellpy ",
                "delta": ["smb://raw/a.csv", {"uri": "smb://raw/b.csv", "size": 3}],
                "manifest": [{"uri": "smb://raw/a.csv"}],
                "readings_tests": {"7": [" smb://raw/a.csv "], "8": []},
            }
        }
    )[7]
    assert spec == CellpyTargetSpec(
        target="/d/cell.cellpy",
        mode="append",
        existing="/d/old.cellpy",
        delta_uris=("smb://raw/a.csv", "smb://raw/b.csv"),
        manifest_uris=("smb://raw/a.csv",),
        readings_tests={7: ("smb://raw/a.csv",), 8: ()},
    )


@pytest.mark.parametrize("mode", [None, "create", "append", "rebuild", "skip"])
def test_targets_modes(mode: str | None) -> None:
    assert _targets({"7": {"target": "a.cellpy", "mode": mode}})[7].mode == mode


def test_targets_blank_existing_is_none() -> None:
    assert _targets({"7": {"target": "a.cellpy", "existing": " "}})[7].existing is None


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{nope", "--cellpy-targets is not JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        ([], "--cellpy-targets must be a JSON object"),
        ({"seven": "a.cellpy"}, "target key 'seven' is not an integer"),
        ({"-7": "a.cellpy"}, "target key '-7' is not an integer"),
        ({"9": "a.cellpy"}, "target id 9 is not in TEST_IDS"),
        ({"7": "a.cellpy", "8": "a.cellpy"}, "duplicate target 'a.cellpy'"),
        ({"7": " "}, "target for 7 must be a path"),
        ({"7": "a.h5"}, "target for 7 does not end in .cellpy"),
        ({"7": 5}, "target for 7 must be a path or object"),
        ({"7": None}, "target for 7 must be a path or object"),
        ({"7": {"mode": "create"}}, "target for 7 must include a path string 'target'"),
        ({"7": {"target": " "}}, "target for 7 must include a path string 'target'"),
        ({"7": {"target": 3}}, "target for 7 must include a path string 'target'"),
        ({"7": {"target": "a.h5"}}, "target for 7 does not end in .cellpy"),
        ({"7": {"target": "a.cellpy", "mode": "merge"}}, "target for 7 has unknown mode 'merge'"),
        ({"7": {"target": "a.cellpy", "existing": 3}}, "target for 7: existing must be a path string or null"),
        ({"7": {"target": "a.cellpy", "delta": "a.csv"}}, "target for 7: delta must be a list"),
        ({"7": {"target": "a.cellpy", "manifest": [{"size": 3}]}}, "target for 7: manifest items need a uri"),
        ({"7": {"target": "a.cellpy", "delta": [3]}}, "target for 7: delta items need a uri"),
        ({"7": {"target": "a.cellpy", "readings_tests": []}}, "target for 7: readings_tests must be an object"),
        ({"7": {"target": "a.cellpy", "readings_tests": {"x": []}}}, "target for 7: readings_tests key 'x' is not an integer"),
        ({"7": {"target": "a.cellpy", "readings_tests": {"8": "a.csv"}}}, "target for 7: readings_tests['8'] must be a list of URIs"),
        ({"7": {"target": "a.cellpy", "readings_tests": {"8": [" "]}}}, "target for 7: readings_tests['8'] must be a list of URIs"),
        ({"7": {"target": "a.cellpy", "readings_tests": {"8": [3]}}}, "target for 7: readings_tests['8'] must be a list of URIs"),
    ],
)
def test_targets_errors(payload: object, message: str) -> None:
    assert _target_error(payload) == message


def test_read_targets_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "targets.json"
    path.write_text('{"7": "a.cellpy"}', encoding="utf-8")
    assert read_targets_text(str(path)) == '{"7": "a.cellpy"}'
    monkeypatch.setattr("sys.stdin", io.StringIO("from stdin"))
    assert read_targets_text("-") == "from stdin"
    with pytest.raises(ValueError, match=r"^--cellpy-targets is unreadable: "):
        read_targets_text(str(tmp_path / "missing.json"))


# -- --files --------------------------------------------------------------------------


def _files(tmp_path: Path, payload: object) -> tuple[FilesTarget, ...]:
    path = tmp_path / "files.json"
    path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
    return load_files_map(str(path))


def test_files_map_shapes_in_file_order(tmp_path: Path) -> None:
    assert _files(tmp_path, {"9": "/d/b.cellpy", "3": {"path": "/d/a.cellpy", "raw_uris": [" smb://raw/a.csv "]}, "4": {"path": "x"}}) == (
        FilesTarget(test_id=9, path=Path("/d/b.cellpy")),
        FilesTarget(test_id=3, path=Path("/d/a.cellpy"), raw_uris=("smb://raw/a.csv",)),
        FilesTarget(test_id=4, path=Path("x")),
    )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{nope", "--files is not a JSON object: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        ([], "--files must be a JSON object of test id to path"),
        ({"seven": "a.cellpy"}, "--files key 'seven' is not an integer test id"),
        ({"7": " "}, "--files value for 7 must be a path"),
        ({"7": 5}, "--files value for 7 must be a path or object"),
        ({"7": {"raw_uris": []}}, "--files value for 7 must include a path string 'path'"),
        ({"7": {"path": " "}}, "--files value for 7 must include a path string 'path'"),
        ({"7": {"path": "a", "raw_uris": "a.csv"}}, "--files value for 7: raw_uris must be a list of URIs"),
        ({"7": {"path": "a", "raw_uris": ["a.csv", " "]}}, "--files value for 7: raw_uris must be a list of URIs"),
    ],
)
def test_files_map_errors(tmp_path: Path, payload: object, message: str) -> None:
    with pytest.raises(ValueError) as caught:
        _files(tmp_path, payload)
    assert str(caught.value) == message


@pytest.mark.parametrize("key", ["²", "١٢", " 7", "7.0"])
def test_test_id_keys_are_ascii_digits_in_both_maps(tmp_path: Path, key: str) -> None:
    """#84: ``--files`` uses the same key rule as ``--cellpy-targets`` (``"²"`` used to reach ``int()``)."""
    with pytest.raises(ValueError) as caught:
        _files(tmp_path, {key: "a.cellpy"})
    assert str(caught.value) == f"--files key {key!r} is not an integer test id"
    assert _target_error({key: "a.cellpy"}) == f"target key {key!r} is not an integer"


def test_worker_input_names_are_still_exported_by_formats() -> None:
    from cellpy_connectors.batbase import formats, worker_input

    for name in ("parse_cellpy_targets", "read_targets_text", "FilesTarget", "load_files_map"):
        assert getattr(formats, name) is getattr(worker_input, name)


def test_files_map_unreadable(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"^--files is unreadable: "):
        load_files_map(str(tmp_path / "missing.json"))


# -- a test row's files ------------------------------------------------------------------


def _f(uri: Any, kind: str = "raw", **extra: Any) -> dict[str, Any]:
    return {"uri": uri, "kind": kind, **extra}


def test_raw_files_order_kind_and_loader() -> None:
    row = {
        "files": [
            _f(" b.csv ", order=2, instrument_loader="pec_csv"),
            _f("a.csv", order=1, effective_instrument_loader="pec_csv", instrument_loader="arbin_res"),
            _f("c.csv", instrument_loader=""),
            _f(" ", order=0),
            _f("x.cellpy", kind="cellpy"),
            "junk",
        ]
    }
    assert raw_files(row) == (["c.csv", "a.csv", "b.csv"], "pec_csv")


def test_raw_files_without_files_or_loader() -> None:
    assert raw_files({}) == ([], None)
    assert raw_files({"files": None}) == ([], None)
    assert raw_files({"files": [_f("a.csv")]}) == (["a.csv"], None)


def test_raw_files_with_different_loaders_is_an_error() -> None:
    row = {"files": [_f("a.csv", instrument_loader="pec_csv"), _f("b.csv", instrument_loader="arbin_res")]}
    with pytest.raises(ProcessingError, match=r"Raw files use different loaders: \['arbin_res', 'pec_csv'\]"):
        raw_files(row)


def test_primary_cellpy_uri() -> None:
    files = [
        _f("raw.csv", is_primary=True),
        _f("old.cellpy", kind="cellpy", is_primary=False, order=0),
        _f(" b.cellpy ", kind="cellpy", is_primary=True, order=2),
        _f("a.cellpy", kind="cellpy", is_primary=True, order=1),
        _f(" ", kind="cellpy", is_primary=True, order=0),
    ]
    assert primary_cellpy_uri({"files": files}) == "a.cellpy"
    assert primary_cellpy_uri({"files": files[:2]}) is None
    assert primary_cellpy_uri({}) is None


# -- the --files row JSON -----------------------------------------------------------------


def test_row_json_of_a_failure() -> None:
    result = ReadResult(ok=False, error="ValueError: bad", test_id=7, mtime="2026-01-01T00:00:00Z", warnings=["w"])
    assert files_row_json(result) == {"test_id": 7, "ok": False, "error": "ValueError: bad", "mtime": "2026-01-01T00:00:00Z"}


def test_row_json_of_meta() -> None:
    result = ReadResult(ok=True, test_id=7, what="meta", meta={"cell_name": "LGV"}, mtime="m", warnings=["w"])
    assert files_row_json(result) == {
        "test_id": 7, "ok": True, "error": None, "columns": [], "units": {}, "rows": [], "meta": {"cell_name": "LGV"},
        "mtime": "m", "warnings": ["w"],
    }


def test_row_json_of_a_table() -> None:
    result = ReadResult(
        ok=True,
        test_id=7,
        what="summary",
        columns=[{"name": "cycle", "unit": None}, {"name": "discharge_capacity", "unit": "mAh"}],
        data={"cycle": [1, 2], "discharge_capacity": [10.0, 9.5]},
        rows=2,
        mtime="m",
        truncated=True,
    )
    assert files_row_json(result) == {
        "test_id": 7, "ok": True, "error": None, "columns": ["cycle", "discharge_capacity"],
        "units": {"cycle": None, "discharge_capacity": "mAh"}, "rows": [[1, 10.0], [2, 9.5]], "mtime": "m", "truncated": True,
    }


def test_row_json_of_an_empty_table() -> None:
    assert files_row_json(ReadResult(ok=True, test_id=7, what="steps")) == {
        "test_id": 7, "ok": True, "error": None, "columns": [], "units": {}, "rows": [], "mtime": None,
    }
