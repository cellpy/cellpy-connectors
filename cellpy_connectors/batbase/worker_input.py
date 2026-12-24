"""BatBase worker input: ``--cellpy-targets`` and ``--files`` (#84).

The worker hands ``process`` a JSON map of test id → ``.cellpy`` target (a path,
or an ingest object for cell-level files), and ``read --files`` a JSON map of
test id → local ``.cellpy`` path (with optional raw URIs). These parsers check
that untrusted JSON and say exactly what is wrong; the CLI reports their
`ValueError` as a usage error. Moved out of `cellpy_connectors.batbase.formats`,
which still exports the public names.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cellpy_connectors.client import JsonValue
from cellpy_connectors.processing.ingest import CellpyTargetSpec


def parse_cellpy_targets(text: str, test_ids: list[int]) -> dict[int, CellpyTargetSpec]:
    """JSON object of test id → target path or ingest object.

    Legacy values are a path string. Cell-level (#20 / #23 / batbase#1247) values
    are objects: ``{target, mode, existing?, delta?, manifest?}`` where
    ``delta`` / ``manifest`` are lists of raw stamps or uri strings. Manifest
    covers create/rebuild across a multi-test cell; delta is the append set.
    """
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--cellpy-targets is not JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("--cellpy-targets must be a JSON object")
    allowed = set(test_ids)
    found: dict[int, CellpyTargetSpec] = {}
    seen: set[str] = set()
    for key, value in payload.items():
        test_id = _test_id(key, f"target key {key!r} is not an integer")
        if test_id not in allowed:
            raise ValueError(f"target id {test_id} is not in TEST_IDS")
        spec = _parse_one_target(test_id, value)
        if spec.target in seen:
            raise ValueError(f"duplicate target {spec.target!r}")
        seen.add(spec.target)
        found[test_id] = spec
    return found


# -- shared checks of worker input (#84): each caller passes its own message -----------------------

_DIGITS = re.compile(r"[0-9]+")
_TARGET_MODES = ("create", "append", "rebuild", "skip")


def _test_id(key: object, message: str) -> int:
    """A JSON key that is a test id (ASCII digits), else ``ValueError(message)``."""
    if not isinstance(key, str) or _DIGITS.fullmatch(key) is None:
        raise ValueError(message)
    return int(key)


def _uri_list(value: JsonValue, message: str) -> tuple[str, ...]:
    """A list of non-blank URI strings, stripped, else ``ValueError(message)``."""
    if not isinstance(value, list) or not all(isinstance(u, str) and u.strip() for u in value):
        raise ValueError(message)
    return tuple(u.strip() for u in value)


def _cellpy_target(target: str, test_id: int) -> str:
    if not target.lower().endswith(".cellpy"):
        raise ValueError(f"target for {test_id} does not end in .cellpy")
    return target


def _uris_from_stamp_list(test_id: int, field: str, value: JsonValue) -> tuple[str, ...]:
    """Parse ``delta`` / ``manifest`` lists of uri strings or stamp objects."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"target for {test_id}: {field} must be a list")
    uris: list[str] = []
    for item in value:
        if isinstance(item, str):
            uris.append(item)
        elif isinstance(item, dict) and item.get("uri"):
            uris.append(str(item["uri"]))
        else:
            raise ValueError(f"target for {test_id}: {field} items need a uri")
    return tuple(uris)


def _parse_readings_tests(test_id: int, value: JsonValue) -> dict[int, tuple[str, ...]] | None:
    """Parse ``readings_tests`` mapping ``{exp_id: [raw_uri, ...]}`` (batbase#1259)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id}: readings_tests must be an object")
    return {
        _test_id(key, f"target for {test_id}: readings_tests key {key!r} is not an integer"): _uri_list(
            raw_uris, f"target for {test_id}: readings_tests[{key!r}] must be a list of URIs"
        )
        for key, raw_uris in value.items()
    }


def _parse_one_target(test_id: int, value: JsonValue) -> CellpyTargetSpec:
    """A ``--cellpy-targets`` value: a ``.cellpy`` path (legacy) or an ingest object."""
    if isinstance(value, str):
        target = value.strip()
        if not target:
            raise ValueError(f"target for {test_id} must be a path")
        return CellpyTargetSpec(target=_cellpy_target(target, test_id))
    if not isinstance(value, dict):
        raise ValueError(f"target for {test_id} must be a path or object")
    return _target_object(test_id, value)


def _target_object(test_id: int, value: dict[str, Any]) -> CellpyTargetSpec:
    raw_target = value.get("target")
    if not isinstance(raw_target, str) or not raw_target.strip():
        raise ValueError(f"target for {test_id} must include a path string 'target'")
    target = _cellpy_target(raw_target.strip(), test_id)
    mode = value.get("mode")
    if mode is not None and mode not in _TARGET_MODES:
        raise ValueError(f"target for {test_id} has unknown mode {mode!r}")
    existing = value.get("existing")
    if existing is not None and not isinstance(existing, str):
        raise ValueError(f"target for {test_id}: existing must be a path string or null")
    return CellpyTargetSpec(
        target=target,
        mode=mode,
        existing=(existing or "").strip() or None,
        delta_uris=_uris_from_stamp_list(test_id, "delta", value.get("delta")),
        manifest_uris=_uris_from_stamp_list(test_id, "manifest", value.get("manifest")),
        readings_tests=_parse_readings_tests(test_id, value.get("readings_tests")),
    )


def read_targets_text(spec: str) -> str:
    """File contents for ``--cellpy-targets``, or stdin when ``spec`` is ``-``."""
    if spec == "-":
        import sys

        return sys.stdin.read()
    try:
        return Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--cellpy-targets is unreadable: {exc}") from exc


@dataclass(frozen=True)
class FilesTarget:
    """One ``--files`` entry: local ``.cellpy`` path plus optional owner raw URIs."""

    test_id: int
    path: Path
    raw_uris: tuple[str, ...] = ()


def load_files_map(spec: str) -> tuple[FilesTarget, ...]:
    """Read ``--files``: test id → local ``.cellpy`` path (and optional raw URIs).

    Values may be a path string (legacy) or an object
    ``{"path": "...", "raw_uris": ["uri", ...]}``. When ``raw_uris`` is set,
    ``read`` reuses the checkup URI→compact-id match and returns only that
    experiment's summary/steps rows from a cell-level file. Keys stay in file
    order. The path map is not required for basename matching.
    """
    return parse_files_map(_read_files_json(spec))


def parse_files_map(payload: JsonValue) -> tuple[FilesTarget, ...]:
    """A ``--files`` JSON object already parsed (the read service gets it inline, #123)."""
    if not isinstance(payload, dict):
        raise ValueError("--files must be a JSON object of test id to path")
    return tuple(_files_target(key, value) for key, value in payload.items())


def _read_files_json(spec: str) -> JsonValue:
    try:
        text = Path(spec).read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"--files is unreadable: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"--files is not a JSON object: {exc}") from exc
    return payload


def _files_target(key: str, value: JsonValue) -> FilesTarget:
    """One ``--files`` entry: a path string (legacy) or ``{"path", "raw_uris"?}``."""
    test_id = _test_id(key, f"--files key {key!r} is not an integer test id")
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"--files value for {key} must be a path")
        return FilesTarget(test_id=test_id, path=Path(value))
    if not isinstance(value, dict):
        raise ValueError(f"--files value for {key} must be a path or object")
    raw_path = value.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError(f"--files value for {key} must include a path string 'path'")
    raw_uris = value.get("raw_uris")
    message = f"--files value for {key}: raw_uris must be a list of URIs"
    uris = () if raw_uris is None else _uri_list(raw_uris, message)
    return FilesTarget(test_id=test_id, path=Path(raw_path), raw_uris=uris)
