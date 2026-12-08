"""Tests for BatBase reading-name rules → checkup_readings knobs."""

from __future__ import annotations

import json
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase.processing import BatBaseProcessingSource, reading_extract
from cellpy_connectors.batbase.reading_names import (
    ReadingNames,
    load_reading_names_arg,
    parse_reading_name_list,
    parse_reading_names_json,
)
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from cellpy_connectors.processing.readings import (
    ReadingNamesError,
    ReadingOptions,
    ReadingRule,
    checkup_supports,
    extract_checkup_readings,
    split_rated_name,
)
from cellpy_connectors.processing.settings import reading_options_from_env

_PEC_FIXTURE_CANDIDATES = [
    Path("/tmp/pec-fixtures/Test13311.csv"),
    Path("/agent/repos/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test13311.csv"),
    Path.home() / "cellpy-pec-fixtures" / "LGV_JP3_SK05A30027" / "pec01" / "Test13311.csv",
]
_ZIP = Path("/agent/repos/cellpy-pec-fixtures/LGV_JP3_SK05A30027/pec01/Test13311.csv.zip")


def _ensure_test13311() -> Path | None:
    for path in _PEC_FIXTURE_CANDIDATES:
        if path.is_file():
            return path
    if _ZIP.is_file():
        out = Path("/tmp/pec-fixtures")
        out.mkdir(parents=True, exist_ok=True)
        target = out / "Test13311.csv"
        if not target.is_file():
            with zipfile.ZipFile(_ZIP) as archive:
                archive.extract("Test13311.csv", path=out)
        return target if target.is_file() else None
    return None


TEST13311 = _ensure_test13311()
needs_test13311 = pytest.mark.skipif(
    TEST13311 is None,
    reason="Test13311.csv from cellpy-pec-fixtures is not available",
)
needs_rates = pytest.mark.skipif(
    not checkup_supports(rates=True),
    reason="installed cellpy has no checkup_readings(rates=…)",
)


class FakeClient:
    def __init__(self, rows):
        self.rows = rows
        self.posted = []

    def get(self, endpoint, **params):
        test_id = int(endpoint.rstrip("/").rsplit("/", 1)[-1])
        return self.rows[test_id]

    def post(self, endpoint, payload):
        self.posted.append((endpoint, payload))
        return {"created": len(payload["readings"]), "updated": 0, "readings": []}


def test_split_rated_name_uses_cellpy_token_grammar():
    assert split_rated_name("capacity_3c4") == ("capacity", "3c4")
    assert split_rated_name("charge_capacity_c20") == ("charge_capacity", "c20")
    assert split_rated_name("capacity_0c75") is None  # zero numerator rejected
    assert split_rated_name("capacity") is None


def test_parse_reading_name_list_and_json(tmp_path):
    assert parse_reading_name_list("capacity_3c4, capacity_c4") == ["capacity_3c4", "capacity_c4"]
    with pytest.raises(ReadingNamesError, match="rated"):
        parse_reading_name_list("capacity")
    payload = parse_reading_names_json(
        json.dumps({"7": [{"reading": "capacity", "rate": "c4", "name": "capacity_c4"}]})
    )
    assert payload.rules_for(7)[0].rate == "c4"
    path = tmp_path / "names.json"
    path.write_text(json.dumps({"9": [{"reading": "capacity", "cycles": "3", "name": "capacity_c3"}]}))
    assert load_reading_names_arg(str(path)).rules_for(9)[0].cycles == "3"
    assert load_reading_names_arg("capacity_c20,capacity_1c") == ReadingNames(names=("capacity_c20", "capacity_1c"))


def test_reading_options_from_env(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_CYCLE_POLICY", "balanced")
    monkeypatch.setenv("CELLPY_CONNECTORS_RATE_TOLERANCE", "0.02")
    monkeypatch.setenv("CELLPY_CONNECTORS_BALANCE_TOLERANCE", "0.15")
    options = reading_options_from_env()
    assert options == ReadingOptions(cycle_policy="balanced", rate_tolerance=0.02, balance_tolerance=0.15)
    monkeypatch.setenv("CELLPY_CONNECTORS_RATE_TOLERANCE", "off")
    assert reading_options_from_env().rate_tolerance is None


def test_default_extract_unchanged_without_rules():
    """No rules / options → same call shape as before (empty kwargs into checkup)."""
    calls = []

    class Cell:
        pass

    import cellpy_connectors.processing.readings as rn

    original = rn._import_checkup

    def fake_checkup():
        def checkup(cell, **kwargs):
            calls.append(kwargs)
            return []

        return checkup

    rn._import_checkup = fake_checkup  # type: ignore[assignment]
    try:
        assert extract_checkup_readings(Cell()) == []
        assert calls == [{}]
    finally:
        rn._import_checkup = original  # type: ignore[assignment]


@needs_rates
def test_extract_name_list_calls_rates(monkeypatch):
    calls = []

    class Cell:
        pass

    import cellpy_connectors.processing.readings as rn

    original = rn._import_checkup

    def fake_checkup():
        def checkup(cell, **kwargs):
            calls.append(kwargs)
            from cellpy.utils.readings import Reading

            return [
                Reading("capacity_3c4", 62.3, "Ah", 2, "rate"),
                Reading("capacity_c4", 64.3, "Ah", 3, "rate"),
                Reading("capacity_c20", 65.6, "Ah", 4, "rate"),
                Reading("charge_capacity_c4", 64.5, "Ah", 3, "rate"),
                Reading("ocv", 3.7, "V", 5, "rest"),
            ]

        return checkup

    rn._import_checkup = fake_checkup  # type: ignore[assignment]
    try:
        readings = extract_checkup_readings(
            Cell(),
            names=["capacity_3c4", "capacity_c4", "capacity_c20"],
            options=ReadingOptions(rate_tolerance=0.05),
        )
    finally:
        rn._import_checkup = original  # type: ignore[assignment]
    by_name = {r.name: r for r in readings}
    assert set(by_name) == {"capacity_3c4", "capacity_c4", "capacity_c20", "ocv"}
    assert by_name["capacity_3c4"].value == 62.3
    assert "rates" in calls[0]
    assert calls[0]["rate_tolerance"] == 0.05


@needs_rates
def test_process_dry_run_with_reading_names_posts_nothing(tmp_path):
    raw = tmp_path / "Test1.csv"
    raw.write_text("x")
    client = FakeClient(
        {
            7: {
                "id": 7,
                "files": [
                    {
                        "uri": "smb://share/Test1.csv",
                        "kind": "raw",
                        "order": 0,
                        "instrument_loader": "pec_csv",
                    }
                ],
            }
        }
    )
    from cellpy.utils.readings import Reading

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=lambda paths, loader, **kw: "cell"),
        7,
        extract=lambda cell: [
            Reading("capacity_c4", 64.3, "Ah", 3, "rate"),
            Reading("ocv", 3.6, "V", 5, "rest"),
        ],
        settings=ProcessSettings.from_env(path_map=[("smb://share", str(tmp_path))], dry_run=True),
    )
    assert result.ok
    assert client.posted == []
    assert result.readings[0]["name"] == "capacity_c4"


@needs_rates
@needs_test13311
def test_test13311_reading_names_match_cellpy_rates():
    import cellpy

    cell = cellpy.get(
        str(TEST13311),
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )
    readings = extract_checkup_readings(
        cell,
        names=["capacity_3c4", "capacity_c4", "capacity_c20"],
    )
    by_name = {r.name: r for r in readings}
    assert by_name["capacity_3c4"].value == pytest.approx(62.33, abs=0.05)
    assert by_name["capacity_c4"].value == pytest.approx(64.3, abs=0.05)
    assert by_name["capacity_c20"].value == pytest.approx(65.65, abs=0.05)
    assert by_name["capacity_3c4"].cycle == 2
    assert by_name["capacity_c4"].cycle == 3
    assert by_name["capacity_c20"].cycle == 4


@needs_rates
@needs_test13311
def test_process_dry_run_test13311_reading_names_json(tmp_path):
    """BatBase-shaped rules through process_test --dry-run (no post)."""
    raw_uri = f"smb://raw/{TEST13311.name}"
    client = FakeClient(
        {
            13311: {
                "id": 13311,
                "label": "SK05A30027",
                "specific_basis": None,
                "device": {"id": 1},
                "nominal_capacity_value": 64.0,
                "nominal_capacity_unit": "Ah",
                "files": [
                    {
                        "uri": raw_uri,
                        "kind": "raw",
                        "order": 0,
                        "instrument_loader": "pec_csv",
                    }
                ],
            }
        }
    )
    # Force stream threshold high so a ~35 MiB file stays in-memory for this test.
    from cellpy_connectors.processing.memory import MemoryPolicy

    reading_names = ReadingNames(
        by_test={
            13311: (
                ReadingRule(reading="capacity", rate="3c4", name="capacity_3c4"),
                ReadingRule(reading="capacity", rate="c4", name="capacity_c4"),
                ReadingRule(reading="capacity", rate="c20", name="capacity_c20"),
            )
        }
    )
    settings = replace(
        ProcessSettings.from_env(path_map=[("smb://raw", str(TEST13311.parent))], dry_run=True),
        memory=MemoryPolicy(stream_min_mib=None, chunk_rows=None, chunk_min_mib=None),
    )
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(),
        13311,
        extract=reading_extract(reading_names, 13311, settings.reading),
        settings=settings,
    )
    assert result.ok, result.error
    assert client.posted == []
    by_name = {item["name"]: item for item in result.readings}
    assert by_name["capacity_3c4"]["value"] == pytest.approx(62.33, abs=0.05)
    assert by_name["capacity_c4"]["value"] == pytest.approx(64.3, abs=0.05)
    assert by_name["capacity_c20"]["value"] == pytest.approx(65.65, abs=0.05)


@needs_rates
@needs_test13311
def test_extract_cli_json_from_cellpy(tmp_path):
    import cellpy

    cell = cellpy.get(
        str(TEST13311),
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )
    target = tmp_path / "Test13311.cellpy"
    cell.save(str(target))
    result = CliRunner().invoke(
        cli.app,
        [
            "batbase",
            "extract",
            "--file",
            str(target),
            "--reading-names",
            "capacity_3c4,capacity_c4,capacity_c20",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    by_name = {item["name"]: item for item in payload["readings"]}
    assert by_name["capacity_3c4"]["value"] == pytest.approx(62.33, abs=0.05)
    assert by_name["capacity_c4"]["value"] == pytest.approx(64.3, abs=0.05)
    assert by_name["capacity_c20"]["value"] == pytest.approx(65.65, abs=0.05)


def test_cli_process_accepts_reading_names_flag(tmp_path):
    from tests._text import plain

    names = tmp_path / "names.json"
    names.write_text(json.dumps({"7": [{"reading": "capacity", "rate": "c4", "name": "capacity_c4"}]}))
    result = CliRunner().invoke(cli.app, ["batbase", "process", "--help"])
    help_text = plain(result.output)
    assert result.exit_code == 0
    assert "--reading-names" in help_text
    assert "--cycle-policy" in help_text
    assert "--rate-tolerance" in help_text


def test_cli_rejects_bad_reading_names():
    result = CliRunner().invoke(
        cli.app,
        ["batbase", "process", "1", "--reading-names", "not-a-rated-name", "--dry-run", "--anonymous"],
    )
    assert result.exit_code != 0


# -- #79: what cellpy returns with rates=, and what is posted -------------------


@pytest.fixture(scope="module")
def cell13311():
    import cellpy

    return cellpy.get(
        str(TEST13311),
        instrument="pec_csv",
        cycle_mode="full_cell",
        nominal_capacity="64.0 Ah",
        nom_cap_specifics="absolute",
    )


@needs_rates
@needs_test13311
def test_cellpy_rates_return_only_rated_capacities_then_ocv(cell13311):
    """The contract #79 relies on: with rates=, no unrated capacity, and only capacities are rated."""
    from cellpy.utils.readings import checkup_readings

    names = [r.name for r in checkup_readings(cell13311, rates=["3c4", "c4", "c20"])]
    assert "capacity" not in names and "charge_capacity" not in names
    rated = [name for name in names if split_rated_name(name) is not None]
    assert {split_rated_name(name)[0] for name in rated} <= {"capacity", "charge_capacity"}
    assert names[: len(rated)] == rated, "rated capacities first, then ocv / dc_resistance"


@needs_rates
@needs_test13311
def test_test13311_rated_name_posts_the_rated_capacity_and_ocv(cell13311):
    readings = extract_checkup_readings(cell13311, names=["capacity_c4"])
    assert [r.name for r in readings] == ["capacity_c4", "ocv"]
    assert readings[0].value == pytest.approx(64.34, abs=0.01) and readings[0].cycle == 3


@needs_rates
@needs_test13311
def test_test13311_cycle_rule_and_rate_rule_agree(cell13311):
    by_cycle = extract_checkup_readings(cell13311, rules=[ReadingRule(reading="capacity", name="cap", cycles="3")])
    by_rate = extract_checkup_readings(cell13311, rules=[ReadingRule(reading="capacity", name="cap", rate="c4")])
    assert {r.name: (r.value, r.cycle) for r in by_cycle} == {r.name: (r.value, r.cycle) for r in by_rate}
