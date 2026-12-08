"""Pin the exact JSON text of ``cellpy connectors batbase read`` (#62).

``read --file`` / ``read <test ids>`` print the column layout; ``read --files``
(BatBase's worker) prints the row layout. Each scenario reads a fake cell (no
cellpy) and its JSON line is compared, as text, with one line of
``data/read_contract.txt``. The temp folder and the mtime are replaced by
placeholders first.

The expected lines were captured before #62 refactored ``processing/read.py``.
Do not regenerate them to make a change pass. To add a scenario, append its
line with ``uv run python -m tests.test_read_contract --regen`` and check the
diff only adds lines.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json
from cellpy_connectors.processing.read import ReadInput, ReadRequest, read_cellpy
from cellpy_connectors.processing.read_options import parse_cycles, parse_series
from tests.test_batbase_read import Cell, FileId, Frame, _summary

EXPECTED = Path(__file__).parent / "data" / "read_contract.txt"


# -- the one place that knows the read API -------------------------------------------


def _read_json(path: Path, cell: Any, *, layout: str, raise_on_load: bool = False, **options: Any) -> str:
    """Read ``cell`` as if it were the file at ``path``; return the line the CLI prints."""

    # ``series`` and ``cycles`` are given as the CLI text and parsed the way the CLI does.
    what = options.pop("what", "summary")
    series = options.pop("series", None)
    if isinstance(series, str):
        series = parse_series(series, what=what)
    cycles = options.pop("cycles", None)
    if isinstance(cycles, str):
        cycles = parse_cycles(cycles)

    def load(_path: Path) -> Any:
        if raise_on_load:
            raise OSError("cannot open this file")
        return cell

    item = ReadInput(path, options.pop("uri", str(path)), options.pop("test_id", None), options.pop("raw_uris", ()))
    request = ReadRequest(
        what=what,
        series=series,
        columns=options.pop("columns", None),
        cycles=cycles,
        retention_ref=options.pop("retention_ref", None),
        max_rows=options.pop("max_rows", 10000 if layout == "columns" else None),
        path_map=options.pop("path_map", None) or [],
    )
    assert not options, options
    if layout == "rows":
        return json.dumps(files_row_json(read_cellpy(item, request, layout=FilesRowsLayout(), load=load)), ensure_ascii=False)
    return json.dumps(read_cellpy(item, request, load=load).as_dict(), ensure_ascii=False)


# -- scenarios ------------------------------------------------------------------------


def _file(tmp: Path) -> Path:
    path = tmp / "cell.cellpy"
    path.write_bytes(b"not-a-zip")
    return path


def _steps() -> Frame:
    return Frame({"cycle": [1, 1, 2], "step": [1, 2, 1], "voltage": [3.0, 3.1, 3.2]})


def _columns(**options: Any) -> Callable[[Path], list[str]]:
    def scenario(tmp: Path) -> list[str]:
        cell = options.pop("cell", None) or Cell(_summary(), _steps())
        return [_read_json(_file(tmp), cell, layout="columns", **options)]

    return scenario


def _rows(**options: Any) -> Callable[[Path], list[str]]:
    def scenario(tmp: Path) -> list[str]:
        cell = options.pop("cell", None) or Cell(_summary(), _steps())
        return [_read_json(_file(tmp), cell, layout="rows", test_id=25195, **options)]

    return scenario


def _not_found(layout: str) -> Callable[[Path], list[str]]:
    def scenario(tmp: Path) -> list[str]:
        test_id = 25195 if layout == "rows" else None
        return [_read_json(tmp / "gone.cellpy", Cell(_summary()), layout=layout, test_id=test_id)]

    return scenario


def _raw_uris_slice(tmp: Path) -> list[str]:
    pd = pytest.importorskip("pandas")
    summary = pd.DataFrame(
        {
            "test_id": [0, 0, 1, 1],
            "cycle_num": [1, 2, 1, 2],
            "discharge_capacity_absolute": [10.0, 9.0, 20.0, 19.0],
            "charge_capacity_absolute": [11.0, 10.0, 21.0, 20.0],
            "coulombic_efficiency": [90.0, 91.0, 95.0, 96.0],
        }
    )
    cell = Cell(summary)
    cell.data.raw_data_files = [FileId("TestA.csv"), FileId("TestB.csv")]
    path = _file(tmp)
    lines = [
        _read_json(path, cell, layout="rows", test_id=10, raw_uris=("smb://raw/TestB.csv",)),
        _read_json(path, cell, layout="rows", test_id=10, raw_uris=("smb://raw/gone.csv",)),
    ]
    no_test_id = Cell(pd.DataFrame({"cycle_num": [1], "discharge_capacity_absolute": [1.0]}))
    lines.append(_read_json(path, no_test_id, layout="rows", test_id=10, raw_uris=("smb://raw/Test1.csv",)))
    return lines


SCENARIOS: dict[str, Callable[[Path], list[str]]] = {
    # --file / test ids: column layout
    "columns_summary_default": _columns(),
    "columns_summary_series_with_mass_and_area": _columns(
        series="cycle,discharge_capacity_gravimetric,charge_capacity_areal,coulombic_efficiency"
    ),
    "columns_summary_series_without_mass_or_area": _columns(
        cell=Cell(_summary(), mass=None, area=None),
        series="discharge_capacity_gravimetric,discharge_capacity_areal",
    ),
    "columns_summary_retention_good_ref": _columns(series="capacity_retention,discharge_capacity", retention_ref=3),
    "columns_summary_retention_missing_ref": _columns(series="capacity_retention", retention_ref=4),
    "columns_summary_retention_zero_ref": _columns(series="capacity_retention", retention_ref=5),
    "columns_summary_retention_first_positive": _columns(series="capacity_retention"),
    "columns_summary_extra_columns": _columns(columns=("date_time", "not_there")),
    "columns_summary_cycles_and_truncation": _columns(cycles="2-", max_rows=1),
    "columns_summary_missing_source_column": _columns(series="discharge_capacity_areal,charge_capacity"),
    "columns_steps_all": _columns(what="steps"),
    "columns_steps_named_and_missing": _columns(what="steps", columns=("voltage", "missing")),
    "columns_meta": _columns(what="meta"),
    "columns_load_fails": _columns(raise_on_load=True),
    "columns_not_found": _not_found("columns"),
    # --files: BatBase's row layout
    "rows_summary_default": _rows(),
    "rows_summary_selection": _rows(
        columns=("discharge_capacity", "cycle", "capacity_retention", "date_time", "not_there"), retention_ref=1
    ),
    "rows_summary_bad_retention_ref": _rows(columns=("capacity_retention",), retention_ref=9),
    "rows_summary_gravimetric_without_mass": _rows(
        cell=Cell(_summary(), mass=None), columns=("cycle", "discharge_capacity_gravimetric")
    ),
    "rows_summary_cycles_and_truncation": _rows(cycles="1-3", max_rows=2),
    "rows_steps_all": _rows(what="steps"),
    "rows_meta": _rows(what="meta"),
    "rows_load_fails": _rows(raise_on_load=True),
    "rows_not_found": _not_found("rows"),
    "rows_raw_uris_slice": _raw_uris_slice,
}


def _normalised(text: str, tmp: Path) -> str:
    text = text.replace(str(tmp), "<tmp>")
    text = re.sub(r'"mtime": "[^"]*"', '"mtime": "<mtime>"', text)
    return re.sub(r'"cellpy_version": "[^"]*"', '"cellpy_version": "<version>"', text)


def _run(name: str, tmp: Path) -> list[str]:
    return [_normalised(line, tmp) for line in SCENARIOS[name](tmp)]


def _expected() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in EXPECTED.read_text(encoding="utf-8").splitlines():
        name, _, text = line.partition("\t")
        out.setdefault(name, []).append(text)
    return out


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_read_json_text_is_unchanged(name: str, tmp_path: Path) -> None:
    assert _run(name, tmp_path) == _expected()[name]


def test_every_expected_line_has_a_scenario() -> None:
    assert set(_expected()) == set(SCENARIOS)


def _regen() -> None:
    lines = []
    for name in SCENARIOS:
        with tempfile.TemporaryDirectory() as folder:
            lines += [f"{name}\t{text}" for text in _run(name, Path(folder).resolve())]
    EXPECTED.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} lines to {EXPECTED}")


if __name__ == "__main__" and sys.argv[1:] == ["--regen"]:
    _regen()
