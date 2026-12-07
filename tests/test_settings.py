"""Settings per owner (#46): processing (CELLPY_CONNECTORS_*) and BatBase (CELLPY_BATBASE_*, BATBASE_MCP_*)."""

from __future__ import annotations

from pathlib import Path

import pytest

from cellpy_connectors.batbase.settings import BatBaseSettings
from cellpy_connectors.processing.memory import DEFAULT_CHUNK_ROWS, DEFAULT_STREAM_MIN_MIB, MemoryPolicy
from cellpy_connectors.processing.readings import ReadingOptions
from cellpy_connectors.processing.settings import (
    ProcessingSettings,
    is_off,
    memory_policy,
    reading_options,
    soc_enabled,
    soc_settings,
)
from cellpy_connectors.processing.soc import DEFAULT_SOC_RPT, ReanchorSettings, SocSettings

PACKAGE = Path(__file__).resolve().parents[1] / "cellpy_connectors"


def test_an_empty_environment_gives_the_dataclass_defaults():
    assert ProcessingSettings.from_env({}) == ProcessingSettings()
    assert ProcessingSettings().soc == SocSettings(enabled=True, reanchor=ReanchorSettings("rpt", DEFAULT_SOC_RPT))
    assert BatBaseSettings.from_env({}) == BatBaseSettings()


def test_every_processing_variable_reaches_its_field():
    settings = ProcessingSettings.from_env(
        {
            "CELLPY_CONNECTORS_STREAM_MIN_MIB": "100",
            "CELLPY_CONNECTORS_ISOLATE_MIN_MIB": "500",
            "CELLPY_CONNECTORS_RSS_FACTOR": "3",
            "CELLPY_CONNECTORS_CHUNK_ROWS": "1_000",
            "CELLPY_CONNECTORS_CHUNK_MIN_MIB": "50",
            "CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS": "none",
            "CELLPY_CONNECTORS_CYCLE_POLICY": "balanced",
            "CELLPY_CONNECTORS_RATE_TOLERANCE": "0.05",
            "CELLPY_CONNECTORS_BALANCE_TOLERANCE": "0.2",
            "CELLPY_CONNECTORS_SOC": "on",
            "CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge",
            "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"reanchor_min_gap": 5}',
        }
    )
    assert settings.memory == MemoryPolicy(100.0, 500.0, 3.0, 1000, 50.0, ())
    assert settings.reading == ReadingOptions("balanced", 0.05, 0.2)
    assert settings.soc == SocSettings(True, ReanchorSettings("deep_discharge", None, {"reanchor_min_gap": 5}), None)


@pytest.mark.parametrize("text", ["off", "OFF", " none ", "never"])
def test_off_words_are_one_rule(text):
    assert is_off(text)
    assert memory_policy({"CELLPY_CONNECTORS_STREAM_MIN_MIB": text}).stream_min_mib is None
    assert reading_options({"CELLPY_CONNECTORS_RATE_TOLERANCE": text}).rate_tolerance is None
    assert soc_enabled({"CELLPY_CONNECTORS_SOC": text}) is False
    assert soc_settings({"CELLPY_CONNECTORS_SOC_REANCHOR": text}).reanchor is None


def test_meanings_that_differ_per_variable_are_kept():
    # A number is a number: 0 MiB streams everything, it does not switch streaming off.
    assert memory_policy({"CELLPY_CONNECTORS_STREAM_MIN_MIB": "0"}).stream_min_mib == 0.0
    # Blank switches a memory threshold off, but leaves SoC on and a reading knob at cellpy's default.
    assert memory_policy({"CELLPY_CONNECTORS_STREAM_MIN_MIB": ""}).stream_min_mib is None
    assert soc_enabled({"CELLPY_CONNECTORS_SOC": ""}) is True
    assert reading_options({"CELLPY_CONNECTORS_RATE_TOLERANCE": " "}).rate_tolerance is None
    # Flags also take 0 / false / no; reading knobs also take "default".
    assert soc_enabled({"CELLPY_CONNECTORS_SOC": "false"}) is False
    assert soc_enabled({"CELLPY_CONNECTORS_SOC": "0"}) is False
    assert reading_options({"CELLPY_CONNECTORS_RATE_TOLERANCE": "default"}).rate_tolerance is None
    # Unset keeps the defaults.
    assert memory_policy({}).stream_min_mib == DEFAULT_STREAM_MIN_MIB
    assert memory_policy({}).chunk_rows == DEFAULT_CHUNK_ROWS


@pytest.mark.parametrize(
    ("env", "message"),
    [
        (
            {"CELLPY_CONNECTORS_STREAM_MIN_MIB": "big"},
            "CELLPY_CONNECTORS_STREAM_MIN_MIB must be a number of MiB or 'off', got 'big'.",
        ),
        ({"CELLPY_CONNECTORS_CHUNK_ROWS": "0"}, "CELLPY_CONNECTORS_CHUNK_ROWS must be >= 1, got '0'."),
        (
            {"CELLPY_CONNECTORS_RATE_TOLERANCE": "fast"},
            "CELLPY_CONNECTORS_RATE_TOLERANCE must be a number, got 'fast'.",
        ),
    ],
)
def test_bad_values_keep_their_messages(env, message):
    with pytest.raises(ValueError) as caught:
        ProcessingSettings.from_env(env)
    assert str(caught.value) == message


def test_unreadable_reanchor_settings_are_kept_not_raised():
    soc = soc_settings({"CELLPY_CONNECTORS_SOC_REANCHOR": "sometimes"})
    assert soc.enabled and soc.reanchor is None
    assert soc.reanchor_error == (
        "CELLPY_CONNECTORS_SOC_REANCHOR='sometimes': expected one of rpt, deep_discharge, full_charge or off"
    )


def test_batbase_settings():
    settings = BatBaseSettings.from_env(
        {
            "CELLPY_BATBASE_URL": "https://bb.example",
            "CELLPY_BATBASE_TOKEN": "job-token",
            "CELLPY_BATBASE_PATH_MAP": "smb://share=/data",
            "BATBASE_MCP_PORT": "9000",
        }
    )
    assert settings.url == "https://bb.example"
    assert settings.mcp_port == 9000 and settings.mcp_host == "127.0.0.1" and settings.mcp_path == "/mcp"
    assert settings.mcp_token == "job-token"  # falls back to CELLPY_BATBASE_TOKEN
    assert BatBaseSettings.from_env({"BATBASE_MCP_TOKEN": "mcp", "CELLPY_BATBASE_TOKEN": "x"}).mcp_token == "mcp"
    assert settings.path_map() == [("smb://share", "/data")]
    assert settings.path_map("file:///x=/y") == [("file:///x", "/y")]  # the option wins
    assert settings.path_map("") == []  # an empty option means no map, not the env value
    assert BatBaseSettings.from_env({"CELLPY_BATBASE_URL": "", "CELLPY_BATBASE_TOKEN": ""}) == BatBaseSettings()


def test_processing_settings_name_no_connector_variable():
    assert "CELLPY_BATBASE_" not in (PACKAGE / "processing" / "settings.py").read_text(encoding="utf-8")
