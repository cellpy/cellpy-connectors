"""Every decision of ``add_soc_columns`` and ``plan_ingest``, as tables (#95). No cellpy data.

Written before #95's refactor, on the code as it was: each row states the
``add`` calls made and the ``soc`` / ingest answer that comes out.
"""

from __future__ import annotations

import sys
from typing import Any

import pytest

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing import soc as soc_module
from cellpy_connectors.processing.ingest import plan_ingest
from cellpy_connectors.processing.soc import ReanchorSettings, SocSettings, add_soc_columns, soc_nominal

GET_KWARGS = {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"}
NOMINAL = soc_nominal(GET_KWARGS)
RPT = ReanchorSettings(mode="rpt", rpt="lab_45c")


class Add:
    """``add(target, kwargs)``: records calls; fails on the call numbers in ``fail``; returns ``info``."""

    def __init__(self, fail: tuple[int, ...] = (), info: Any = None) -> None:
        self.fail, self.info, self.calls = fail, info, []

    def __call__(self, target: object, kwargs: dict[str, Any]) -> Any:
        self.calls.append(kwargs)
        if len(self.calls) in self.fail:
            raise RuntimeError(f"add failed ({len(self.calls)})")
        return self.info


def _run(
    monkeypatch: pytest.MonkeyPatch,
    soc: SocSettings,
    add: Add,
    *,
    supported: bool = True,
    kwargs: Any = None,
    get_kwargs: dict[str, Any] = GET_KWARGS,
    carry: bool = False,
) -> dict[str, Any]:
    monkeypatch.setattr(soc_module, "reanchor_supported", lambda: supported)
    if isinstance(kwargs, Exception):
        def broken(settings: ReanchorSettings) -> dict[str, Any]:
            raise kwargs
        monkeypatch.setattr(soc_module, "reanchor_kwargs", broken)
    elif kwargs is not None:
        monkeypatch.setattr(soc_module, "reanchor_kwargs", lambda settings: dict(kwargs))
    return add_soc_columns("cell", get_kwargs, add, soc=soc, carry_across_tests=carry).as_dict()


def test_off(monkeypatch: pytest.MonkeyPatch) -> None:
    add = Add()
    assert _run(monkeypatch, SocSettings(enabled=False), add) == {"added": False, "reason": "CELLPY_CONNECTORS_SOC=off"}
    assert add.calls == []


def test_no_nominal_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    add = Add()
    assert _run(monkeypatch, SocSettings(), add, get_kwargs={}) == {"added": False, "reason": "no nominal capacity"}
    assert add.calls == []


def _added(reanchor: dict[str, Any], carry: bool = False) -> dict[str, Any]:
    return {"added": True, "nominal": NOMINAL["nom_cap"], "carry_across_tests": carry, "reanchor": reanchor}


@pytest.mark.parametrize(
    ("soc", "options", "calls", "reanchor"),
    [
        # re-anchoring off: plain SoC
        (SocSettings(reanchor=None), {}, [NOMINAL], {"mode": "off", "used": False}),
        # unreadable settings: plain SoC, the error is the reason
        (SocSettings(reanchor=None, reanchor_error="bad recipe"), {}, [NOMINAL],
         {"mode": "invalid", "used": False, "reason": "bad recipe"}),
        # an old cellpy: plain SoC
        (SocSettings(reanchor=RPT), {"supported": False}, [NOMINAL],
         {"mode": "rpt", "rpt": "lab_45c", "used": False, "reason": "this cellpy has no add_soc(reanchor=)"}),
        # the settings cannot be turned into keywords: plain SoC
        (SocSettings(reanchor=RPT), {"kwargs": ValueError("no such recipe")}, [NOMINAL],
         {"mode": "rpt", "rpt": "lab_45c", "used": False, "reason": "ValueError: no such recipe"}),
        # no re-anchor keywords at all: plain SoC, no reason
        (SocSettings(reanchor=RPT), {"kwargs": {}}, [NOMINAL], {"mode": "rpt", "rpt": "lab_45c", "used": False}),
        # re-anchoring used, cellpy reports anchors
        (SocSettings(reanchor=RPT), {"kwargs": {"reanchor": "rpt:lab_45c"}, "info": {"anchors": 4}},
         [{**NOMINAL, "reanchor": "rpt:lab_45c"}], {"mode": "rpt", "rpt": "lab_45c", "used": True, "anchors": 4}),
        # re-anchoring used, no anchor count
        (SocSettings(reanchor=RPT), {"kwargs": {"reanchor": "rpt:lab_45c"}, "info": {"other": 1}},
         [{**NOMINAL, "reanchor": "rpt:lab_45c"}], {"mode": "rpt", "rpt": "lab_45c", "used": True}),
        # re-anchoring fails: plain SoC is added, the failure is the reason
        (SocSettings(reanchor=RPT), {"kwargs": {"reanchor": "rpt:lab_45c"}, "fail": (1,)},
         [{**NOMINAL, "reanchor": "rpt:lab_45c"}, NOMINAL],
         {"mode": "rpt", "rpt": "lab_45c", "used": False, "reason": "RuntimeError: add failed (1)"}),
    ],
    ids=["off", "invalid", "unsupported", "kwargs-error", "no-kwargs", "used-anchors", "used", "reanchor-fails"],
)
def test_added(monkeypatch: pytest.MonkeyPatch, soc: SocSettings, options: dict[str, Any], calls: list[Any], reanchor: dict[str, Any]) -> None:
    add = Add(fail=options.get("fail", ()), info=options.get("info"))
    got = _run(monkeypatch, soc, add, supported=options.get("supported", True), kwargs=options.get("kwargs"))
    assert add.calls == calls
    assert got == _added(reanchor)


def test_carry_across_tests_goes_to_every_call(monkeypatch: pytest.MonkeyPatch) -> None:
    add = Add(fail=(1,))
    got = _run(monkeypatch, SocSettings(reanchor=RPT), add, kwargs={"reanchor": "x"}, carry=True)
    assert add.calls == [{**NOMINAL, "carry_across_tests": True, "reanchor": "x"}, {**NOMINAL, "carry_across_tests": True}]
    assert got["carry_across_tests"] is True


@pytest.mark.parametrize(("settings", "kwargs", "fail"), [(None, None, (1,)), (RPT, {"reanchor": "x"}, (1, 2))])
def test_not_added_when_plain_soc_fails(monkeypatch: pytest.MonkeyPatch, settings: Any, kwargs: Any, fail: tuple[int, ...]) -> None:
    add = Add(fail=fail)
    got = _run(monkeypatch, SocSettings(reanchor=settings), add, kwargs=kwargs)
    assert got == {"added": False, "reason": f"RuntimeError: add failed ({len(fail)})"}


# -- the feature probe ----------------------------------------------------------------


def test_probe_is_false_when_cellpy_will_not_import(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "cellpy.readers.cellreader", None)
    assert soc_module.reanchor_supported() is False


def test_probe_is_false_when_add_soc_has_no_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    cellreader = pytest.importorskip("cellpy.readers.cellreader")
    monkeypatch.setattr(cellreader.CellpyCell, "add_soc", 5)
    assert soc_module.reanchor_supported() is False


# -- plan_ingest -------------------------------------------------------------------------


def _s(uri: str, size: int = 10, mtime: float = 1.0) -> dict[str, Any]:
    return {"uri": uri, "size": size, "mtime": mtime}


A, B, C = _s("a"), _s("b"), _s("c")


@pytest.mark.parametrize(
    ("manifest", "current", "force", "mode", "stamps"),
    [
        (None, [A, B], False, "create", [A, B]),
        ([], [A], False, "create", [A]),
        ([A], [A, B], True, "rebuild", [A, B]),
        ([A, B], [A, B], False, "skip", []),
        ([A], [A, B, C], False, "append", [B, C]),
        ([A, C], [A, B, C], False, "append", [B]),  # a new stamp in the middle keeps current order
        ([_s("a", size=9)], [A, B], False, "rebuild", [A, B]),
        ([_s("a", mtime=2.0)], [A, B], False, "rebuild", [A, B]),
        ([A, _s("gone")], [A, B], False, "rebuild", [A, B]),
        ([B, A], [A, B], False, "skip", []),  # manifest order does not matter
    ],
    ids=["no-manifest", "empty-manifest", "force", "unchanged", "append", "append-middle", "size", "mtime", "missing",
         "reordered"],
)
def test_plan_ingest(manifest: Any, current: list[Any], force: bool, mode: str, stamps: list[Any]) -> None:
    assert plan_ingest(manifest=manifest, current=current, force=force) == (mode, stamps)


def test_plan_ingest_needs_current_stamps() -> None:
    with pytest.raises(ProcessingError, match="plan_ingest needs at least one current raw stamp"):
        plan_ingest(manifest=[A], current=[])
