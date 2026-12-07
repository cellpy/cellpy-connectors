"""State-of-charge columns on the cellpy summary (cellpy ``add_soc``).

`add_soc_columns` adds ``soc_start`` / ``soc_end`` (%) and the Ah-balance
columns from the test's nominal capacity. A cell-level (``campaign``) file
counts one state of charge across all its tests. The count is reset at each
reference performance test (``CELLPY_CONNECTORS_SOC_REANCHOR``, default
``rpt`` with a C/20 recipe, `soc_reanchor`) so it does not drift over a long
campaign. ``CELLPY_CONNECTORS_SOC=off`` turns it off. Skipped, never failed,
when the test has no nominal capacity or cellpy cannot add the columns.
"""

from __future__ import annotations

import inspect
import json
import os
import shutil
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SOC_ENV_VAR = "CELLPY_CONNECTORS_SOC"
#: ``rpt`` (default), ``deep_discharge``, ``full_charge`` or ``off``: where cellpy resets the
#: coulomb count (``add_soc(reanchor=...)``, jepegit/cellpy#1276).
SOC_REANCHOR_ENV_VAR = "CELLPY_CONNECTORS_SOC_REANCHOR"
#: The RPT recipe for ``rpt``: a cellpy recipe name (``c20_25c``, or one from ``[rpt].definitions``)
#: or a JSON recipe document. Unset: `DEFAULT_SOC_RPT`.
SOC_RPT_ENV_VAR = "CELLPY_CONNECTORS_SOC_RPT"
#: JSON object of extra ``add_soc`` re-anchor keywords (`SOC_REANCHOR_OPTIONS`).
SOC_REANCHOR_OPTIONS_ENV_VAR = "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS"
SOC_REANCHOR_MODES = ("rpt", "deep_discharge", "full_charge")
SOC_REANCHOR_OPTIONS = frozenset(
    {
        "reanchor_state",
        "reanchor_fraction",
        "reanchor_reference",
        "reanchor_window",
        "reanchor_min_gap",
        "reanchor_rpt_role",
    }
)
#: Slow C/20 charge and discharge, any temperature. cellpy's builtin ``c20_25c`` also filters on
#: ``temperature_mean`` and raises when the summary has none (PEC campaign files do not).
DEFAULT_SOC_RPT: dict[str, Any] = {
    "schema": 1,
    "name": "c20_any_temp",
    "version": 1,
    "rate_tolerance": 0.01,
    "temperature": None,
    "temperature_delta": 1.0,
    "max_gap": 0,
    "isolate_cycles": False,
    "roles": [
        {
            "name": "capacity",
            "charge_rate": "c20",
            "discharge_rate": "c20",
            "curves": True,
            "required": True,
            "variables": ["discharge_capacity", "charge_capacity", "ir_discharge", "ir_charge"],
        }
    ],
}


def soc_enabled(env: dict[str, str] | None = None) -> bool:
    """False when ``CELLPY_CONNECTORS_SOC`` is ``off`` (or ``0`` / ``false`` / ``no``)."""
    text = ((os.environ if env is None else env).get(SOC_ENV_VAR) or "").strip().lower()
    return text not in ("off", "0", "false", "no", "none", "never")


def soc_nominal(get_kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """``add_soc`` keywords from the test's ``cellpy.get`` keywords, or ``None``.

    The nominal capacity is passed with its unit (``"64.0 Ah"``): a ``.cellpy``
    file stores it as a bare number, which cellpy reads back as mAh/g.
    """
    nominal = get_kwargs.get("nominal_capacity")
    specifics = get_kwargs.get("nom_cap_specifics")
    if not nominal or not specifics:
        return None
    return {"nom_cap": nominal, "nom_cap_specifics": specifics}


@dataclass(frozen=True)
class ReanchorSettings:
    """How the state of charge is re-anchored (`soc_reanchor`).

    ``mode`` is one of `SOC_REANCHOR_MODES`; ``rpt`` the recipe name or
    document (``rpt`` mode only); ``options`` extra ``add_soc`` keywords
    (keys from `SOC_REANCHOR_OPTIONS`).
    """

    mode: str
    rpt: str | dict[str, Any] | None = None
    options: Mapping[str, Any] = field(default_factory=dict)


def soc_reanchor(env: dict[str, str] | None = None) -> ReanchorSettings | None:
    """The re-anchor settings from the environment, or ``None`` when off.

    Nothing here imports cellpy; `reanchor_kwargs` turns them into ``add_soc``
    keywords. A value that cannot be read raises ``ValueError``.
    """
    source = os.environ if env is None else env
    mode = (source.get(SOC_REANCHOR_ENV_VAR) or "").strip().lower() or "rpt"
    if mode in ("off", "0", "false", "no", "none", "never"):
        return None
    if mode not in SOC_REANCHOR_MODES:
        raise ValueError(f"{SOC_REANCHOR_ENV_VAR}={mode!r}: expected one of {', '.join(SOC_REANCHOR_MODES)} or off")
    rpt: str | dict[str, Any] | None = None
    if mode == "rpt":
        text = (source.get(SOC_RPT_ENV_VAR) or "").strip()
        if not text:
            rpt = DEFAULT_SOC_RPT
        elif text.startswith("{"):
            try:
                document = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{SOC_RPT_ENV_VAR} is not valid JSON: {exc}") from exc
            if not isinstance(document, dict):
                raise ValueError(f"{SOC_RPT_ENV_VAR} must be a JSON object (an RPT recipe document)")
            rpt = document
        else:
            rpt = text
    options: dict[str, Any] = {}
    text = (source.get(SOC_REANCHOR_OPTIONS_ENV_VAR) or "").strip()
    if text:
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
    return ReanchorSettings(mode=mode, rpt=rpt, options=options)


def reanchor_label(settings: ReanchorSettings) -> dict[str, Any]:
    """JSON-safe description of `soc_reanchor` settings for the result."""
    label: dict[str, Any] = {"mode": settings.mode}
    rpt = settings.rpt
    if isinstance(rpt, dict):
        label["rpt"] = rpt.get("name")
    elif rpt is not None:
        label["rpt"] = rpt
    if settings.options:
        label["options"] = dict(settings.options)
    return label


def reanchor_supported() -> bool:
    """True when the installed cellpy's ``add_soc`` takes ``reanchor`` (2.2.1 or newer)."""
    try:
        from cellpy.readers.cellreader import CellpyCell
    except Exception:  # noqa: BLE001 - a feature probe must never fail the run
        return False
    try:
        return "reanchor" in inspect.signature(CellpyCell.add_soc).parameters
    except (TypeError, ValueError):
        return False


def reanchor_kwargs(settings: ReanchorSettings) -> dict[str, Any]:
    """``add_soc`` keywords for `soc_reanchor` settings (imports cellpy for a recipe document)."""
    mode = settings.mode
    if mode != "rpt":
        reanchor: Any = mode
    elif isinstance(settings.rpt, dict):
        from cellpy.utils.rpt import ReferencePerformanceTest

        reanchor = ReferencePerformanceTest.from_dict(settings.rpt)
    else:
        reanchor = f"rpt:{settings.rpt}"
    return {"reanchor": reanchor, **settings.options}


REANCHOR_OFFSET_COLUMN = "ah_balance_reanchor_offset"


def _reanchor_count(cell, kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """``{"anchors": n}`` from the summary's re-anchor offset column, if there is one.

    Without ``reanchor`` in ``kwargs`` the column is dropped: a cellpy 2.2.0
    ``add_soc`` keeps one left by an earlier run on a newer cellpy.
    """
    summary = getattr(getattr(cell, "data", None), "summary", None)
    if summary is None or REANCHOR_OFFSET_COLUMN not in getattr(summary, "columns", ()):
        return None
    if "reanchor" not in kwargs:
        cell.data.summary = summary.drop(columns=[REANCHOR_OFFSET_COLUMN])
        return None
    return {"anchors": int(summary[REANCHOR_OFFSET_COLUMN].notna().sum())}


def default_add_soc_cell(cell, nominal: dict[str, Any]) -> dict[str, Any] | None:
    cell.add_soc(**nominal)
    return _reanchor_count(cell, nominal)


def _summary_parquet_bytes(frame) -> bytes:
    """``summary.parquet`` bytes the way cellpy's v9 writer makes them."""
    import io

    to_write = frame
    name = getattr(getattr(frame, "index", None), "name", None)
    if name is not None:
        to_write = frame.reset_index(drop=name in frame.columns)
    buffer = io.BytesIO()
    to_write.to_parquet(buffer, index=False, engine="pyarrow", compression="zstd", compression_level=3)
    return buffer.getvalue()


def default_add_soc_file(path: Path, nominal: dict[str, Any]) -> dict[str, Any] | None:
    """Add the SOC columns to a streamed v9 ``.cellpy`` in place.

    The file is opened without raw rows. Only ``summary.parquet`` is rewritten;
    the other members are copied byte for byte (see `default_stamp`).
    """
    import cellpy
    from cellpy.readers.cellpy_file.format import V9_SUMMARY_PARQUET

    cell = cellpy.get(str(path), load_raw=False)
    cell.add_soc(**nominal)
    count = _reanchor_count(cell, nominal)
    summary = _summary_parquet_bytes(cell.data.summary)
    del cell
    rewritten = path.with_name(f".{path.stem}.soc{path.suffix}")
    try:
        with zipfile.ZipFile(path) as source, zipfile.ZipFile(rewritten, "w") as target:
            for info in source.infolist():
                if info.filename == V9_SUMMARY_PARQUET:
                    target.writestr(info, summary)
                    continue
                with source.open(info) as src, target.open(info, "w", force_zip64=True) as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(rewritten, path)
    except Exception:
        rewritten.unlink(missing_ok=True)
        raise
    return count


@dataclass(frozen=True)
class ReanchorNote:
    """What happened to re-anchoring in one `add_soc_columns` call.

    ``mode`` is the settings' mode, ``"off"``, or ``"invalid"`` (unreadable
    settings). ``reason`` says why it was not used; ``anchors`` is the count
    cellpy reports when it was.
    """

    mode: str
    settings: ReanchorSettings | None = None
    used: bool = False
    reason: str | None = None
    anchors: int | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = reanchor_label(self.settings) if self.settings is not None else {"mode": self.mode}
        out["used"] = self.used
        if self.reason is not None:
            out["reason"] = self.reason
        if self.anchors is not None:
            out["anchors"] = self.anchors
        return out


@dataclass(frozen=True)
class SocReport:
    """The result's ``soc``: whether state-of-charge columns were added, and how."""

    added: bool
    reason: str | None = None
    nominal: str | None = None
    carry_across_tests: bool = False
    reanchor: ReanchorNote | None = None

    def as_dict(self) -> dict[str, Any]:
        if not self.added:
            return {"added": False, "reason": self.reason}
        return {
            "added": True,
            "nominal": self.nominal,
            "carry_across_tests": self.carry_across_tests,
            "reanchor": self.reanchor.as_dict() if self.reanchor is not None else None,
        }


def add_soc_columns(
    target: Any,
    get_kwargs: dict[str, Any],
    add: Callable[[Any, dict[str, Any]], dict[str, Any] | None],
    *,
    carry_across_tests: bool = False,
) -> SocReport:
    """Run ``add(target, kwargs)`` and say what happened; never raises.

    ``target`` is a loaded cell or a built ``.cellpy`` path. With
    ``carry_across_tests`` (a cell-level ``campaign`` file) cellpy counts one
    Ah balance across all the file's tests instead of starting again at each
    test (cellpy >= 2.2.0).

    Re-anchoring (`soc_reanchor`) resets the count at each reference
    performance test, so it does not drift. It needs a cellpy whose
    ``add_soc`` takes ``reanchor``. Without one, with unreadable settings, or
    when cellpy fails with them, the columns are added without re-anchoring.
    ``add`` may return ``{"anchors": n}``.

    The answer is the result's ``soc`` (`SocReport`): added with the nominal
    capacity and a `ReanchorNote`, or not added with a reason.
    """
    if not soc_enabled():
        return SocReport(added=False, reason=f"{SOC_ENV_VAR}=off")
    nominal = soc_nominal(get_kwargs)
    if nominal is None:
        return SocReport(added=False, reason="no nominal capacity")
    if carry_across_tests:
        nominal = {**nominal, "carry_across_tests": True}

    reason: str | None = None
    extra: dict[str, Any] = {}
    settings: ReanchorSettings | None
    try:
        settings = soc_reanchor()
    except ValueError as exc:
        settings = None
        mode, reason = "invalid", str(exc)
    else:
        mode = "off" if settings is None else settings.mode
    if settings is not None:
        if not reanchor_supported():
            reason = "this cellpy has no add_soc(reanchor=)"
        else:
            try:
                extra = reanchor_kwargs(settings)
            except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
                reason = f"{type(exc).__name__}: {exc}"

    info = None
    used = False
    if extra:
        try:
            info = add(target, {**nominal, **extra})
            used = True
        except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
            reason = f"{type(exc).__name__}: {exc}"
    if not used:
        try:
            info = add(target, nominal)
        except Exception as exc:  # noqa: BLE001 - SoC is skipped, never failed
            return SocReport(added=False, reason=f"{type(exc).__name__}: {exc}")
    anchors = info["anchors"] if used and isinstance(info, dict) and "anchors" in info else None
    return SocReport(
        added=True,
        nominal=nominal["nom_cap"],
        carry_across_tests=carry_across_tests,
        reanchor=ReanchorNote(mode=mode, settings=settings, used=used, reason=reason, anchors=anchors),
    )
