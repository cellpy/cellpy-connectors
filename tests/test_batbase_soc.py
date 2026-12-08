"""State of charge on process, and SoC re-anchoring (jepegit/cellpy#1276)."""

from __future__ import annotations

import pytest

from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.settings import ProcessingSettings
from cellpy_connectors.processing.soc import add_soc_columns
from tests.batbase_fakes import (
    FakeClient,
    _commercial_row,
    _file,
    _process,
    _row,
    _save_bytes,
)


def test_soc_is_added_with_the_nominal_capacity_and_its_unit(tmp_path, monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: False)
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    calls = []
    result = _process(
        tmp_path,
        FakeClient({7: _commercial_row(raw)}),
        load=lambda paths, loader, **kwargs: "cell",
        save=_save_bytes(b"cellpy"),
        add_soc_cell=lambda cell, nominal: calls.append((cell, nominal)),
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy")),
    )

    assert result.ok, result.error
    # One test loaded in memory: nothing to carry across.
    assert calls == [("cell", {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute"})]
    assert result.soc.as_dict() == {
        "added": True,
        "nominal": "64.0 Ah",
        "carry_across_tests": False,
        "reanchor": {
            "mode": "rpt",
            "rpt": "c20_any_temp",
            "used": False,
            "reason": "this cellpy has no add_soc(reanchor=)",
        },
    }
    assert result.as_dict()["soc"] == result.soc.as_dict()


def test_soc_carry_across_tests_goes_to_add_when_asked(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "off")

    calls = []
    answer = add_soc_columns(
        "built.cellpy",
        {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"},
        lambda target, nominal: calls.append((target, nominal)), soc=ProcessingSettings.from_env().soc,
        carry_across_tests=True,
    )

    assert calls == [
        ("built.cellpy", {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute", "carry_across_tests": True})
    ]
    assert answer.as_dict() == {
        "added": True,
        "nominal": "64.0 Ah",
        "carry_across_tests": True,
        "reanchor": {"mode": "off", "used": False},
    }


def test_soc_is_skipped_without_a_nominal_capacity(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    calls = []
    result = _process(
        tmp_path,
        FakeClient({7: _row(_file(str(raw)))}),
        add_soc_cell=lambda cell, nominal: calls.append(nominal),
    )

    assert result.ok, result.error
    assert calls == []
    assert result.soc.as_dict() == {"added": False, "reason": "no nominal capacity"}


def test_a_failed_soc_is_reported_and_the_file_still_written(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    target = tmp_path / "out.cellpy"

    def fail(cell, nominal):
        raise ValueError("add_soc: summary is empty")

    client = FakeClient({7: _commercial_row(raw)})
    result = _process(
        tmp_path,
        client,
        load=lambda paths, loader, **kwargs: "cell",
        save=_save_bytes(b"cellpy"),
        add_soc_cell=fail,
        target=CellpyTargetSpec(target=str(target)),
    )

    assert result.ok, result.error
    assert result.soc.as_dict() == {"added": False, "reason": "ValueError: add_soc: summary is empty"}
    assert target.read_bytes() == b"cellpy"
    assert client.posted


@pytest.mark.parametrize("value", ["off", "OFF", "0", "false", "no"])
def test_soc_env_turns_it_off(monkeypatch, value):
    import os

    from cellpy_connectors.processing.settings import soc_enabled
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC", value)
    assert soc_enabled(os.environ) is False
    answer = add_soc_columns("cell", {"nominal_capacity": "1 Ah", "nom_cap_specifics": "absolute"}, lambda c, n: None, soc=ProcessingSettings.from_env().soc)
    assert answer.as_dict() == {"added": False, "reason": "CELLPY_CONNECTORS_SOC=off"}


# --- SoC re-anchoring (jepegit/cellpy#1276) ---------------------------------------------------

_NOMINAL = {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"}
_PLAIN = {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute", "carry_across_tests": True}


def test_soc_reanchor_default_is_the_c20_recipe_without_temperature():
    from cellpy_connectors.processing.settings import soc_reanchor
    from cellpy_connectors.processing.soc import DEFAULT_SOC_RPT, ReanchorSettings

    settings = soc_reanchor({})
    assert settings == ReanchorSettings(mode="rpt", rpt=DEFAULT_SOC_RPT)
    assert DEFAULT_SOC_RPT["temperature"] is None
    role = DEFAULT_SOC_RPT["roles"][0]
    assert (role["charge_rate"], role["discharge_rate"]) == ("c20", "c20")


@pytest.mark.parametrize(
    "env, expected",
    [
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "off"}, None),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "None"}, None),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge"}, {"mode": "deep_discharge"}),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "Full_Charge"}, {"mode": "full_charge"}),
        ({"CELLPY_CONNECTORS_SOC_RPT": "c20_25c"}, {"mode": "rpt", "rpt": "c20_25c"}),
        (
            {"CELLPY_CONNECTORS_SOC_RPT": '{"schema": 1, "name": "lab_c10"}'},
            {"mode": "rpt", "rpt": {"schema": 1, "name": "lab_c10"}},
        ),
        (
            {
                "CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge",
                "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"reanchor_reference": "previous", "reanchor_min_gap": 5}',
            },
            {"mode": "deep_discharge", "options": {"reanchor_reference": "previous", "reanchor_min_gap": 5}},
        ),
    ],
)
def test_soc_reanchor_reads_the_environment(env, expected):
    from cellpy_connectors.processing.settings import soc_reanchor
    from cellpy_connectors.processing.soc import ReanchorSettings

    assert soc_reanchor(env) == (None if expected is None else ReanchorSettings(**expected))


@pytest.mark.parametrize(
    "env, message",
    [
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "sometimes"}, "expected one of"),
        ({"CELLPY_CONNECTORS_SOC_RPT": "{not json"}, "not valid JSON"),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": "[1, 2]"}, "JSON object"),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"anchor": "none"}'}, "unknown key"),
    ],
)
def test_soc_reanchor_refuses_what_it_cannot_read(env, message):
    from cellpy_connectors.processing.settings import soc_reanchor

    with pytest.raises(ValueError, match=message):
        soc_reanchor(env)


def test_reanchor_is_passed_to_add_with_its_options(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "deep_discharge")
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS", '{"reanchor_reference": "previous"}')
    calls = []

    def add(target, kwargs):
        calls.append(kwargs)
        return {"anchors": 27}

    answer = add_soc_columns("built.cellpy", _NOMINAL, add, soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "deep_discharge", "reanchor_reference": "previous"}]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"] == {
        "mode": "deep_discharge",
        "options": {"reanchor_reference": "previous"},
        "used": True,
        "anchors": 27,
    }


def test_a_named_rpt_recipe_goes_to_cellpy_by_name(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_RPT", "lab_45c")
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "rpt:lab_45c"}]
    assert answer.as_dict()["reanchor"] == {"mode": "rpt", "rpt": "lab_45c", "used": True}


def test_a_failed_reanchor_still_adds_plain_soc(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_RPT", "c20_25c")
    calls = []

    def add(target, kwargs):
        calls.append(kwargs)
        if "reanchor" in kwargs:
            raise KeyError("filter_summary: missing column(s) ['temperature_mean']")

    answer = add_soc_columns("cell", _NOMINAL, add, soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "rpt:c20_25c"}, _PLAIN]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"]["used"] is False
    assert "temperature_mean" in answer.as_dict()["reanchor"]["reason"]


def test_an_old_cellpy_gets_plain_soc(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: False)
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [_PLAIN]
    assert answer.as_dict()["reanchor"]["reason"] == "this cellpy has no add_soc(reanchor=)"


def test_unreadable_reanchor_settings_still_add_plain_soc(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "sometimes")
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [_PLAIN]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"]["mode"] == "invalid"
    assert "CELLPY_CONNECTORS_SOC_REANCHOR" in answer.as_dict()["reanchor"]["reason"]


def test_soc_is_not_added_when_plain_soc_fails_too(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "deep_discharge")

    def add(target, kwargs):
        raise ValueError("add_soc: summary is empty")

    answer = add_soc_columns("cell", _NOMINAL, add, soc=ProcessingSettings.from_env().soc)
    assert answer.as_dict() == {"added": False, "reason": "ValueError: add_soc: summary is empty"}


def test_the_default_recipe_is_a_valid_cellpy_rpt():
    from cellpy_connectors.processing.soc import DEFAULT_SOC_RPT, ReanchorSettings, reanchor_kwargs, reanchor_supported

    rpt = pytest.importorskip("cellpy.utils.rpt")
    if not reanchor_supported():
        pytest.skip("cellpy without add_soc(reanchor=)")
    recipe = rpt.ReferencePerformanceTest.from_dict(DEFAULT_SOC_RPT)
    assert recipe.to_dict() == DEFAULT_SOC_RPT
    kwargs = reanchor_kwargs(ReanchorSettings(mode="rpt", rpt=DEFAULT_SOC_RPT))
    assert kwargs["reanchor"] == recipe


def test_the_default_writer_counts_anchors_and_drops_a_stale_offset_column():
    from types import SimpleNamespace

    import pandas as pd

    from cellpy_connectors.processing.soc import default_add_soc_cell

    class Cell:
        def __init__(self):
            self.data = SimpleNamespace(summary=None)
            self.seen = None

        def add_soc(self, **kwargs):
            self.seen = kwargs
            self.data.summary = pd.DataFrame(
                {"soc_end": [1.0, 2.0, 3.0], "ah_balance_reanchor_offset": [float("nan"), 0.8, 1.0]}
            )

    cell = Cell()
    assert default_add_soc_cell(cell, {"nom_cap": "1 Ah", "reanchor": "deep_discharge"}) == {"anchors": 2}
    assert "ah_balance_reanchor_offset" in cell.data.summary.columns

    cell = Cell()
    assert default_add_soc_cell(cell, {"nom_cap": "1 Ah"}) is None
    assert list(cell.data.summary.columns) == ["soc_end"]
