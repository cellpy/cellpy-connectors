"""Pin the exact JSON text BatBase parses: keys, key order, and which keys appear (#43).

Other tests compare dicts, which ignores key order and cannot tell a missing
key from ``null``. Here each scenario's ``as_dict()`` is dumped the way the CLI
prints it (``json.dumps(..., ensure_ascii=False)``) and compared, as text, with
one line of ``data/json_contract.txt``. Run-dependent values (temp folder,
mtime, producer version) are replaced by placeholders first.

The expected lines were captured from the code before #43 replaced the dicts
with typed models. Do not regenerate them to make a change pass: a difference
here is a change to BatBase's input. To add a scenario, append its line with
``uv run python -m tests.test_json_contract --regen`` and check the diff only
adds lines.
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

from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.pipeline import ProcessSettings
from cellpy_connectors.processing.settings import ProcessingSettings
from cellpy_connectors.processing.soc import add_soc_columns
from tests.batbase_fakes import (
    FakeClient,
    FakeReading,
    FakeStreaming,
    _commercial_row,
    _file,
    _process,
    _row,
    _save_bytes,
    every_file_has_rows,
)

EXPECTED = Path(__file__).parent / "data" / "json_contract.txt"
SOC_MODULE = "cellpy_connectors.processing.soc"
NOMINAL = {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"}


def _text(payload: dict[str, Any], tmp: Path) -> str:
    text = json.dumps(payload, ensure_ascii=False)
    text = text.replace(str(tmp), "<tmp>")
    text = re.sub(r'"mtime": "[^"]*"', '"mtime": "<mtime>"', text)
    return re.sub(r'"producer": "[^"]*"', '"producer": "<producer>"', text)


# -- process_test results ---------------------------------------------------


def _loaded_without_target(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
    raw = tmp / "a.csv"
    raw.write_text("x")
    result = _process(tmp, FakeClient({7: _row(_file(str(raw)))}))
    return [result.as_dict()]


def _written_target_with_anchors(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
    mp.setattr(f"{SOC_MODULE}.reanchor_supported", lambda: True)
    mp.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "deep_discharge")
    raw = tmp / "a.csv"
    raw.write_bytes(b"raw")
    result = _process(
        tmp,
        FakeClient({7: _commercial_row(raw)}),
        load=lambda paths, loader, **kwargs: "cell",
        save=_save_bytes(b"cellpy"),
        add_soc_cell=lambda cell, nominal: {"anchors": 3},
        target=CellpyTargetSpec(target=str(tmp / "out.cellpy")),
    )
    return [result.as_dict()]


def _dry_run_target(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
    mp.setattr(f"{SOC_MODULE}.reanchor_supported", lambda: False)
    raw = tmp / "a.csv"
    raw.write_bytes(b"raw")
    result = _process(
        tmp,
        FakeClient({7: _commercial_row(raw)}),
        load=lambda paths, loader, **kwargs: "cell",
        add_soc_cell=lambda cell, nominal: None,
        target=CellpyTargetSpec(target=str(tmp / "out.cellpy")),
        settings=ProcessSettings.from_env(dry_run=True),
    )
    return [result.as_dict()]


def _streamed_with_companion(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
    (tmp / "Test1.csv").write_text("a")
    (tmp / "Test2.csv").write_text("b")
    streaming = FakeStreaming()
    readings = {"slice-10": [FakeReading("capacity", 42.0, "Ah", 1, "owner")]}
    readings["slice-11"] = [FakeReading("capacity", 38.5, "Ah", 10, "companion")]
    result = _process(
        tmp,
        FakeClient({10: _row(_file("smb://raw/Test1.csv"))}),
        test_id=10,
        load=lambda paths, loader: pytest.fail("in-memory load"),
        build=streaming.build,
        append=streaming.append,
        open_built_slices=lambda path, readings_tests, path_map: {10: "slice-10", 11: "slice-11"},
        extract=lambda cell: readings[cell],
        stamp=lambda path, meta, **kw: None,
        has_rows=every_file_has_rows,
        target=CellpyTargetSpec(
            target=str(tmp / "cell.cellpy"),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={10: ("smb://raw/Test1.csv",), 11: ("smb://raw/Test2.csv",)},
        ),
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp))]),
    )
    return [item.as_dict() for item in (result, *result.companion_results)]


def _error_without_raw_files(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
    result = _process(tmp, FakeClient({7: _row()}))
    return [result.as_dict()]


# -- add_soc_columns (the result's "soc") -----------------------------------


def _soc(env: dict[str, str], *, supported: bool = True, add: Callable[..., Any] | None = None, **kwargs: Any):
    def scenario(tmp: Path, mp: pytest.MonkeyPatch) -> list[dict]:
        for name, value in env.items():
            mp.setenv(name, value)
        mp.setattr(f"{SOC_MODULE}.reanchor_supported", lambda: supported)
        get_kwargs = kwargs.pop("get_kwargs", NOMINAL)
        return [add_soc_columns("cell", get_kwargs, add or (lambda target, kw: None), soc=ProcessingSettings.from_env().soc, **kwargs).as_dict()]

    return scenario


def _fail(*_args: Any) -> None:
    raise ValueError("add_soc: summary is empty")


def _fail_with_reanchor(target: Any, kwargs: dict[str, Any]) -> None:
    if "reanchor" in kwargs:
        raise RuntimeError("no RPT blocks")


def _patched_document(tmp: Path, mp: pytest.MonkeyPatch, document: str) -> list[dict]:
    mp.setattr(f"{SOC_MODULE}.reanchor_kwargs", lambda settings: {"reanchor": "recipe-object"})
    return _soc({"CELLPY_CONNECTORS_SOC_RPT": document})(tmp, mp)


SCENARIOS: dict[str, Callable[[Path, pytest.MonkeyPatch], list[dict]]] = {
    "process_loaded_without_target": _loaded_without_target,
    "process_written_target_with_anchors": _written_target_with_anchors,
    "process_dry_run_target": _dry_run_target,
    "process_streamed_with_companion": _streamed_with_companion,
    "process_error_without_raw_files": _error_without_raw_files,
    "soc_off": _soc({"CELLPY_CONNECTORS_SOC": "off"}),
    "soc_no_nominal": _soc({}, get_kwargs={}),
    "soc_add_fails": _soc({}, supported=False, add=_fail),
    "soc_reanchor_off": _soc({"CELLPY_CONNECTORS_SOC_REANCHOR": "off"}),
    "soc_rpt_default_used": _soc({}),
    "soc_rpt_name_carry": _soc({"CELLPY_CONNECTORS_SOC_RPT": "lab_45c"}, carry_across_tests=True),
    "soc_rpt_document_named": lambda tmp, mp: _patched_document(tmp, mp, '{"name": "lab-doc", "blocks": []}'),
    "soc_rpt_document_unnamed": lambda tmp, mp: _patched_document(tmp, mp, '{"blocks": []}'),
    "soc_options_and_anchors": _soc(
        {
            "CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge",
            "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"reanchor_reference": "previous"}',
        },
        add=lambda target, kwargs: {"anchors": 2},
    ),
    "soc_unsupported_cellpy": _soc({}, supported=False),
    "soc_invalid_settings": _soc({"CELLPY_CONNECTORS_SOC_REANCHOR": "sometimes"}),
    "soc_reanchor_fails_then_plain": _soc({"CELLPY_CONNECTORS_SOC_REANCHOR": "full_charge"}, add=_fail_with_reanchor),
}

_SOC_ENV = (
    "CELLPY_CONNECTORS_SOC",
    "CELLPY_CONNECTORS_SOC_REANCHOR",
    "CELLPY_CONNECTORS_SOC_RPT",
    "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS",
)


def _run(name: str, tmp: Path, mp: pytest.MonkeyPatch) -> list[str]:
    for var in _SOC_ENV:
        mp.delenv(var, raising=False)
    return [_text(payload, tmp) for payload in SCENARIOS[name](tmp, mp)]


def _expected() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in EXPECTED.read_text(encoding="utf-8").splitlines():
        name, _, text = line.partition("\t")
        out.setdefault(name, []).append(text)
    return out


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_json_text_is_unchanged(name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(name, tmp_path, monkeypatch) == _expected()[name]


def test_every_expected_line_has_a_scenario() -> None:
    assert set(_expected()) == set(SCENARIOS)


def _regen() -> None:
    lines = []
    for name in SCENARIOS:
        mp = pytest.MonkeyPatch()
        try:
            with tempfile.TemporaryDirectory() as folder:
                lines += [f"{name}\t{text}" for text in _run(name, Path(folder).resolve(), mp)]
        finally:
            mp.undo()
    EXPECTED.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(lines)} lines to {EXPECTED}")


if __name__ == "__main__" and sys.argv[1:] == ["--regen"]:
    _regen()
