"""Plan and run a cell-level ingest: create, append, rebuild, or skip.

`CellpyTargetSpec` says where a ``.cellpy`` file goes and how to build it.
`plan_ingest` compares stored raw-file stamps with the current ones;
`stream_ingest` runs the streaming builder in a scratch folder (#20).
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.paths import local_path


@dataclass(frozen=True)
class CellpyTargetSpec:
    """Where to write a ``.cellpy`` file, plus optional cell-level ingest (#20 / #23)."""

    target: str
    mode: str | None = None
    existing: str | None = None
    delta_uris: tuple[str, ...] = ()
    manifest_uris: tuple[str, ...] = ()
    readings_tests: dict[int, tuple[str, ...]] | None = None


@dataclass(frozen=True)
class IngestInfo:
    """How one test's raw files were turned into a cell; the result's ``ingest`` JSON.

    ``path`` is ``"get"`` (one file loaded in memory) or ``"stream"``; ``mode``
    the streamed ingest mode, ``None`` for ``"get"``. ``forced_stream`` says the
    memory policy (not the target) chose streaming.
    """

    path: str
    mode: str | None
    forced_stream: bool
    isolated: bool
    chunk_rows: int | None
    passthrough_columns: list[str] | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "mode": self.mode,
            "forced_stream": self.forced_stream,
            "isolated": self.isolated,
            "chunk_rows": self.chunk_rows,
            "passthrough_columns": self.passthrough_columns,
        }


# -- cell-level create / append / rebuild (#20) ---------------------------

IngestMode = str  # "create" | "append" | "rebuild" | "skip"


def _stamp_tuple(stamp: dict[str, Any]) -> tuple[str, int, float]:
    return (str(stamp["uri"]), int(stamp["size"]), float(stamp["mtime"]))


def stamps_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when uri, size and mtime all match."""
    return _stamp_tuple(a) == _stamp_tuple(b)


def plan_ingest(
    *,
    manifest: list[dict[str, Any]] | None,
    current: list[dict[str, Any]],
    force: bool = False,
) -> tuple[IngestMode, list[dict[str, Any]]]:
    """Decide create / append / rebuild / skip from manifests.

    ``current`` is the full ordered list of raw stamps on disk for the cell.
    ``manifest`` is what was previously ingested into the ``.cellpy`` file
    (same shape as ``ProcessResult.raw_inputs``). Append returns only the
    never-seen stamps (preserving ``current`` order). Rebuild / create return
    the full ``current`` list. `process_test` streams them into the ``.cellpy``
    file (``build_cellpy_file`` / ``append_to_cellpy_file``), never
    ``cellpy.get([all])``.

    Args:
        manifest: Previously ingested stamps, or ``None`` / empty when none.
        current: Current on-disk raw stamps in ingest order.
        force: Always rebuild from ``current``.

    Returns:
        ``(mode, stamps_to_load)``. ``stamps_to_load`` is empty when mode is
        ``skip``.

    Raises:
        ProcessingError: If ``current`` is empty.
    """
    if not current:
        raise ProcessingError("plan_ingest needs at least one current raw stamp.")
    if force:
        return "rebuild", list(current)
    prior = list(manifest or [])
    if not prior:
        return "create", list(current)
    if _prior_changed(prior, current):
        return "rebuild", list(current)
    new = _new_stamps(prior, current)
    return ("append", new) if new else ("skip", [])


def _prior_changed(prior: list[dict[str, Any]], current: list[dict[str, Any]]) -> bool:
    """True when an ingested stamp is gone from ``current`` or its size / mtime changed."""
    by_uri = {str(s["uri"]): s for s in current}
    return any(str(old["uri"]) not in by_uri or not stamps_match(old, by_uri[str(old["uri"])]) for old in prior)


def _new_stamps(prior: list[dict[str, Any]], current: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The stamps of ``current`` never ingested before, in ``current`` order."""
    seen = {str(s["uri"]) for s in prior}
    return [s for s in current if str(s["uri"]) not in seen]


def streamed_mode(spec: CellpyTargetSpec | None, paths: list[Path], *, force: bool = False) -> str | None:
    """The cellpy streaming mode for this ingest, or ``None`` for an in-memory ``get``.

    Cell-level create / rebuild / append fold distinct tests (``campaign``).
    Several raw files of one test without an ingest mode are one test resumed
    across files (``continuation``). One raw file is loaded in memory unless
    ``force`` (a big or chunked file, see `MemoryPolicy`); it is then a
    one-file ``continuation`` build.
    """
    if spec is not None and spec.mode in ("create", "rebuild", "append"):
        return "campaign"
    if len(paths) > 1 or force:
        return "continuation"
    return None


def _existing_cellpy(spec: CellpyTargetSpec, path_map: list[tuple[str, str]]) -> Path:
    if not spec.existing:
        raise ProcessingError("append mode needs existing .cellpy path in targets.")
    existing = local_path(spec.existing, path_map)
    if not existing.is_file():
        # existing may already be a local path from BatBase.
        existing = Path(spec.existing)
    if not existing.is_file():
        raise ProcessingError(f"existing .cellpy not found: {spec.existing}")
    return existing


@contextmanager
def scratch_dir(destination: Path | None, dry_run: bool) -> Iterator[Path]:
    """Temporary folder for a streamed build, removed afterwards.

    When the file will be written it sits beside ``destination``, so the
    finished file is moved into place with one ``os.replace``.
    """
    near = None
    if destination is not None and not dry_run:
        destination.parent.mkdir(parents=True, exist_ok=True)
        near = destination.parent
    prefix = f".{destination.stem}.partial-" if destination is not None else ".cellpy-connectors-"
    with tempfile.TemporaryDirectory(dir=near, prefix=prefix) as folder:
        yield Path(folder)


def stream_ingest(
    paths: list[Path],
    loader: str | None,
    out: Path,
    *,
    mode: str,
    spec: CellpyTargetSpec | None,
    path_map: list[tuple[str, str]],
    build: Callable[..., None],
    append: Callable[..., list[str]],
    get_kwargs: dict[str, Any],
    run: Callable[..., Any] | None = None,
) -> None:
    """Write the ``.cellpy`` for this ingest to ``out`` without the merged raw in memory.

    ``run(fn, *args, **kwargs)`` calls ``build`` / ``append`` (e.g. `run_in_child`);
    ``None`` calls them here. ``loader`` is ``None`` for ``.cellpy`` files.
    """
    def call(fn: Callable[..., object], *args: Any, **kwargs: Any) -> object:
        return fn(*args, **kwargs) if run is None else run(fn, *args, **kwargs)

    if spec is not None and spec.mode == "append":
        existing = _existing_cellpy(spec, path_map)
        if not paths:
            raise ProcessingError("append mode needs at least one new raw path.")
        if not call(append, existing, paths, loader, out, **get_kwargs):
            # cellpy found every delta file already recorded in ``existing``.
            shutil.copyfile(existing, out)
        return
    if not paths:
        raise ProcessingError(f"{spec.mode if spec else 'load'} needs at least one raw path.")
    call(build, paths, loader, out, mode, **get_kwargs)


def _resolve_uri_paths(
    wanted: tuple[str, ...] | list[str],
    *,
    by_uri: dict[str, Path],
    path_map: list[tuple[str, str]],
    label: str,
) -> tuple[list[str], list[Path]]:
    """Resolve ``wanted`` URIs via owner ``by_uri`` first, else ``path_map``.

    Sibling-test raws on a multi-test cell are not on the owner experiment's
    ``files`` list (#23); BatBase still sends them in ``manifest`` / ``delta``.
    """
    resolved_uris: list[str] = []
    resolved_paths: list[Path] = []
    missing: list[str] = []
    for uri in wanted:
        path = by_uri.get(uri)
        if path is None:
            try:
                path = local_path(uri, path_map)
            except ProcessingError:
                missing.append(uri)
                continue
        if not path.exists():
            missing.append(uri)
            continue
        resolved_uris.append(uri)
        resolved_paths.append(path)
    if missing:
        raise ProcessingError(f"{label} uris not found locally: {missing}")
    return resolved_uris, resolved_paths


def ingest_raws(
    *,
    owner_uris: list[str],
    owner_paths: list[Path],
    spec: CellpyTargetSpec | None,
    path_map: list[tuple[str, str]],
) -> tuple[list[str], list[Path]]:
    """URIs/paths actually opened for this process (owner, manifest, or delta)."""
    by_uri = {uri: path for uri, path in zip(owner_uris, owner_paths, strict=True)}
    if spec is None or not spec.mode or spec.mode == "skip":
        return list(owner_uris), list(owner_paths)
    if spec.mode == "append" and spec.delta_uris:
        return _resolve_uri_paths(
            spec.delta_uris, by_uri=by_uri, path_map=path_map, label="append delta"
        )
    if spec.mode in ("create", "rebuild") and spec.manifest_uris:
        return _resolve_uri_paths(
            spec.manifest_uris, by_uri=by_uri, path_map=path_map, label="ingest manifest"
        )
    return list(owner_uris), list(owner_paths)
