"""Processing settings: every ``CELLPY_CONNECTORS_*`` variable, read in one place.

`ProcessingSettings.from_env` is the only reader of these variables. It is
called at the edge (a CLI command, `ProcessSettings.from_env`) and the values
are passed down; the processing code does not read the environment.

| Variable | Field | Default | Off |
| --- | --- | --- | --- |
| ``CELLPY_CONNECTORS_STREAM_MIN_MIB`` | ``memory.stream_min_mib`` | 256 | blank / off |
| ``CELLPY_CONNECTORS_ISOLATE_MIN_MIB`` | ``memory.isolate_min_mib`` | off | blank / off |
| ``CELLPY_CONNECTORS_RSS_FACTOR`` | ``memory.rss_factor`` | 12 | blank / off = default |
| ``CELLPY_CONNECTORS_CHUNK_ROWS`` | ``memory.chunk_rows`` | 200000 | blank / off |
| ``CELLPY_CONNECTORS_CHUNK_MIN_MIB`` | ``memory.chunk_min_mib`` | 256 | blank / off |
| ``CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS`` | ``memory.passthrough_columns`` | all | ``none`` = core only |
| ``CELLPY_CONNECTORS_CYCLE_POLICY`` | ``reading.cycle_policy`` | cellpy's | blank |
| ``CELLPY_CONNECTORS_RATE_TOLERANCE`` | ``reading.rate_tolerance`` | cellpy's | blank / off / default |
| ``CELLPY_CONNECTORS_BALANCE_TOLERANCE`` | ``reading.balance_tolerance`` | cellpy's | blank / off / default |
| ``CELLPY_CONNECTORS_SOC`` | ``soc.enabled`` | on | off / 0 / false / no |
| ``CELLPY_CONNECTORS_SOC_REANCHOR`` | ``soc.reanchor.mode`` | ``rpt`` | off / 0 / false / no |
| ``CELLPY_CONNECTORS_SOC_RPT`` | ``soc.reanchor.rpt`` | ``DEFAULT_SOC_RPT`` | — |
| ``CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS`` | ``soc.reanchor.options`` | none | — |

"Off" is one rule (`OFF_WORDS`: ``off``, ``none``, ``never``; flags also take
``0``, ``false``, ``no``). What a blank value means stays per variable, as in
the table. A connector's own variables (``CELLPY_<NAME>_*``) live in that
connector's settings module, e.g. `cellpy_connectors.batbase.settings`.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from cellpy_connectors.processing.memory import (
    CHUNK_MIN_MIB_ENV_VAR,
    CHUNK_ROWS_ENV_VAR,
    DEFAULT_CHUNK_MIN_MIB,
    DEFAULT_CHUNK_ROWS,
    DEFAULT_RSS_FACTOR,
    DEFAULT_STREAM_MIN_MIB,
    ISOLATE_MIN_MIB_ENV_VAR,
    PASSTHROUGH_ENV_VAR,
    RSS_FACTOR_ENV_VAR,
    STREAM_MIN_MIB_ENV_VAR,
    MemoryPolicy,
)
from cellpy_connectors.processing.readings import (
    BALANCE_TOLERANCE_ENV_VAR,
    CYCLE_POLICY_ENV_VAR,
    RATE_TOLERANCE_ENV_VAR,
    ReadingOptions,
)
from cellpy_connectors.processing.soc import (
    DEFAULT_SOC_RPT,
    SOC_ENV_VAR,
    SOC_REANCHOR_ENV_VAR,
    SOC_REANCHOR_MODES,
    SOC_REANCHOR_OPTIONS,
    SOC_REANCHOR_OPTIONS_ENV_VAR,
    SOC_RPT_ENV_VAR,
    ReanchorSettings,
    SocSettings,
)

#: Words that turn a setting off, in any letter case.
OFF_WORDS = frozenset({"off", "none", "never"})
#: Flags (on/off settings) also take these.
FALSE_WORDS = frozenset({"0", "false", "no"})


def is_off(text: str | None) -> bool:
    """True for one of `OFF_WORDS`. ``None`` and blank are not "off" here; each setting says what they mean."""
    return text is not None and text.strip().lower() in OFF_WORDS


def _flag_off(text: str) -> bool:
    return is_off(text) or text.strip().lower() in FALSE_WORDS


# -- memory ------------------------------------------------------------------


def _threshold(text: str | None, default: float | None, name: str) -> float | None:
    if text is None:
        return default
    if not text.strip() or is_off(text):
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number of MiB or 'off', got {text!r}.") from None
    if value < 0 or math.isnan(value):
        raise ValueError(f"{name} must be >= 0, got {text!r}.")
    return value


def _rows(text: str | None, default: int | None, name: str) -> int | None:
    if text is None:
        return default
    if not text.strip() or is_off(text):
        return None
    try:
        value = int(text.strip().replace("_", ""))
    except ValueError:
        raise ValueError(f"{name} must be a whole number of rows or 'off', got {text!r}.") from None
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {text!r}.")
    return value


def _passthrough(text: str | None) -> tuple[str, ...] | None:
    """``None`` / blank / ``all`` keeps every column, ``none`` keeps only core ones, else a name list."""
    if text is None or text.strip().lower() in ("", "all"):
        return None
    if text.strip().lower() == "none":
        return ()
    return tuple(name.strip() for name in text.split(",") if name.strip())


def memory_policy(env: Mapping[str, str]) -> MemoryPolicy:
    """`MemoryPolicy` from the ``CELLPY_CONNECTORS_*`` memory variables; unset keeps the default."""
    factor = _threshold(env.get(RSS_FACTOR_ENV_VAR), DEFAULT_RSS_FACTOR, RSS_FACTOR_ENV_VAR)
    return MemoryPolicy(
        stream_min_mib=_threshold(env.get(STREAM_MIN_MIB_ENV_VAR), DEFAULT_STREAM_MIN_MIB, STREAM_MIN_MIB_ENV_VAR),
        isolate_min_mib=_threshold(env.get(ISOLATE_MIN_MIB_ENV_VAR), None, ISOLATE_MIN_MIB_ENV_VAR),
        rss_factor=DEFAULT_RSS_FACTOR if factor is None else factor,
        chunk_rows=_rows(env.get(CHUNK_ROWS_ENV_VAR), DEFAULT_CHUNK_ROWS, CHUNK_ROWS_ENV_VAR),
        chunk_min_mib=_threshold(env.get(CHUNK_MIN_MIB_ENV_VAR), DEFAULT_CHUNK_MIN_MIB, CHUNK_MIN_MIB_ENV_VAR),
        passthrough_columns=_passthrough(env.get(PASSTHROUGH_ENV_VAR)),
    )


# -- check-up readings -----------------------------------------------------------


def _optional_float(text: str | None, name: str) -> float | None:
    if text is None or not text.strip() or is_off(text) or text.strip().lower() == "default":
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {text!r}.") from None
    if math.isnan(value) or value < 0:
        raise ValueError(f"{name} must be >= 0, got {text!r}.")
    return value


def reading_options(env: Mapping[str, str]) -> ReadingOptions:
    """`ReadingOptions` from the ``CELLPY_CONNECTORS_*`` reading knobs; unset leaves cellpy's default."""
    policy = env.get(CYCLE_POLICY_ENV_VAR)
    if policy is not None:
        policy = policy.strip() or None
    return ReadingOptions(
        cycle_policy=policy,
        rate_tolerance=_optional_float(env.get(RATE_TOLERANCE_ENV_VAR), RATE_TOLERANCE_ENV_VAR),
        balance_tolerance=_optional_float(env.get(BALANCE_TOLERANCE_ENV_VAR), BALANCE_TOLERANCE_ENV_VAR),
    )


def reading_options_from_env(environ: Mapping[str, str] | None = None) -> ReadingOptions:
    """Only the reading knobs (for commands that do not process, such as ``extract``)."""
    return reading_options(os.environ if environ is None else environ)


# -- state of charge -----------------------------------------------------------------


def soc_enabled(env: Mapping[str, str]) -> bool:
    """False when ``CELLPY_CONNECTORS_SOC`` is off (``off`` / ``0`` / ``false`` / ``no`` / ``none`` / ``never``)."""
    return not _flag_off(env.get(SOC_ENV_VAR) or "")


def soc_reanchor(env: Mapping[str, str]) -> ReanchorSettings | None:
    """The re-anchor settings, or ``None`` when off. A value that cannot be read raises ``ValueError``.

    Nothing here imports cellpy; `reanchor_kwargs` turns them into ``add_soc``
    keywords.
    """
    mode = (env.get(SOC_REANCHOR_ENV_VAR) or "").strip().lower() or "rpt"
    if _flag_off(mode):
        return None
    if mode not in SOC_REANCHOR_MODES:
        raise ValueError(f"{SOC_REANCHOR_ENV_VAR}={mode!r}: expected one of {', '.join(SOC_REANCHOR_MODES)} or off")
    rpt: str | dict[str, Any] | None = _rpt(env) if mode == "rpt" else None
    return ReanchorSettings(mode=mode, rpt=rpt, options=_reanchor_options(env))


def _rpt(env: Mapping[str, str]) -> str | dict[str, Any]:
    text = (env.get(SOC_RPT_ENV_VAR) or "").strip()
    if not text:
        return DEFAULT_SOC_RPT
    if not text.startswith("{"):
        return text
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{SOC_RPT_ENV_VAR} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError(f"{SOC_RPT_ENV_VAR} must be a JSON object (an RPT recipe document)")
    return document


def _reanchor_options(env: Mapping[str, str]) -> dict[str, Any]:
    text = (env.get(SOC_REANCHOR_OPTIONS_ENV_VAR) or "").strip()
    if not text:
        return {}
    try:
        options = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{SOC_REANCHOR_OPTIONS_ENV_VAR} is not valid JSON: {exc}") from exc
    if not isinstance(options, dict):
        raise ValueError(f"{SOC_REANCHOR_OPTIONS_ENV_VAR} must be a JSON object")
    unknown = sorted(set(options) - SOC_REANCHOR_OPTIONS)
    if unknown:
        raise ValueError(
            f"{SOC_REANCHOR_OPTIONS_ENV_VAR}: unknown key(s) {unknown}; allowed: {sorted(SOC_REANCHOR_OPTIONS)}"
        )
    return options


def soc_settings(env: Mapping[str, str]) -> SocSettings:
    """`SocSettings`; unreadable re-anchor settings are kept as ``reanchor_error`` (SoC is still added)."""
    try:
        reanchor, error = soc_reanchor(env), None
    except ValueError as exc:
        reanchor, error = None, str(exc)
    return SocSettings(enabled=soc_enabled(env), reanchor=reanchor, reanchor_error=error)


# -- all of them -----------------------------------------------------------------------


@dataclass(frozen=True)
class ProcessingSettings:
    """Every ``CELLPY_CONNECTORS_*`` setting. The defaults are what an empty environment gives."""

    memory: MemoryPolicy = field(default_factory=MemoryPolicy)
    reading: ReadingOptions = field(default_factory=ReadingOptions)
    soc: SocSettings = field(default_factory=SocSettings)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ProcessingSettings:
        """Read the variables (``environ`` defaults to ``os.environ``). A bad value raises ``ValueError``."""
        env = os.environ if environ is None else environ
        return cls(memory=memory_policy(env), reading=reading_options(env), soc=soc_settings(env))
