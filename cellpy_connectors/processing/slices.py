"""Per-test slices of a cell-level (multi-test) ``.cellpy`` file.

A cell-level file holds several tests under compact ``test_id`` indices.
`match_compact_test_ids` maps each external test's raw-file URIs to those
indices; `default_open_built_slices` opens the file once and returns one
cell-like slice (steps, summary, last raw row) per test.
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeGuard
from urllib.parse import unquote, urlparse

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_types import FrameLike, ParquetFileLike
from cellpy_connectors.processing.paths import local_path


class _CellSlice:
    """Lightweight per-experiment view over a loaded multi-test ``CellpyCell``."""

    def __init__(self, parent: Any, steps: FrameLike | None, summary: FrameLike | None, raw: FrameLike) -> None:  # noqa: ANN401 - the loaded CellpyCell (untyped)
        self._parent = parent
        self.data = SimpleNamespace(
            steps=steps,
            summary=summary,
            raw=raw,
            raw_units=parent.data.raw_units,
        )

    def unit_scaler_from_raw(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401 - cellpy's own return value
        return self._parent.unit_scaler_from_raw(*args, **kwargs)


def _norm_path_key(raw_path: str) -> str:
    try:
        return Path(raw_path).resolve().as_posix().lower()
    except OSError:
        return Path(raw_path).as_posix().lower()


def _uri_basename(uri: str) -> str:
    parsed = urlparse(uri)
    raw = unquote(parsed.path) if parsed.scheme and len(parsed.scheme) > 1 else uri
    return Path(raw.replace("\\", "/")).name


def match_compact_test_ids(
    raw_data_files: list[Any],
    readings_tests: dict[int, tuple[str, ...]],
    path_map: list[tuple[str, str]],
) -> dict[int, list[int]]:
    """Map each BatBase ``exp_id`` to the compact ``test_id`` indices in ``raw_data_files``.

    A URI that maps to a raw file's full path (``path_map``) picks that file;
    otherwise every raw file with the URI's basename matches.
    """
    by_path, by_name = _index_raw_files(raw_data_files or [])
    matched: dict[int, list[int]] = {}
    for exp_id, uris in readings_tests.items():
        tids = [tid for uri in uris for tid in _match_uri(uri, by_path, by_name, path_map)]
        matched[exp_id] = sorted(set(tids))
    return matched


def _index_raw_files(raw_data_files: list[Any]) -> tuple[dict[str, int], dict[str, list[int]]]:
    """Each raw file's index by its normalised full path, and the indices for each basename."""
    by_path: dict[str, int] = {}
    by_name: dict[str, list[int]] = {}
    for idx, fid in enumerate(raw_data_files):
        full_name = getattr(fid, "full_name", None) or ""
        name = getattr(fid, "name", None) or full_name
        if full_name:
            by_path[_norm_path_key(str(full_name))] = idx
        base = Path(str(name).replace("\\", "/")).name
        if base:
            by_name.setdefault(base, []).append(idx)
    return by_path, by_name


def _match_uri(
    uri: str, by_path: dict[str, int], by_name: dict[str, list[int]], path_map: list[tuple[str, str]]
) -> list[int]:
    try:
        found = by_path.get(_norm_path_key(str(local_path(uri, path_map))))
    except ProcessingError:
        found = None
    if found is not None:
        return [found]
    return by_name.get(_uri_basename(uri)) or []


def compact_ids_for_uris(
    path: Path,
    raw_uris: tuple[str, ...],
    path_map: list[tuple[str, str]],
) -> set[int]:
    """Compact ``test_id``s in ``path`` that match ``raw_uris`` (basename / path_map)."""
    if not raw_uris:
        return set()
    import cellpy

    cell = cellpy.get(str(path), load_raw=False)
    matched = match_compact_test_ids(
        getattr(getattr(cell, "data", None), "raw_data_files", None) or [],
        {0: raw_uris},
        path_map,
    )
    return set(matched.get(0) or [])


def uris_in_file(path: Path, raw_uris: tuple[str, ...], path_map: list[tuple[str, str]]) -> list[str]:
    """The ``raw_uris`` whose raw file is in the ``.cellpy`` file ``path``.

    A basename match counts unless both files exist and are different ones: a
    raw file that has moved since still matches.
    """
    if not raw_uris:
        return []
    import cellpy

    files = getattr(getattr(cellpy.get(str(path), load_raw=False), "data", None), "raw_data_files", None) or []
    by_path, by_name = _index_raw_files(files)
    return [
        uri
        for uri in raw_uris
        if any(not _is_another_file(uri, files[i], path_map) for i in _match_uri(uri, by_path, by_name, path_map))
    ]


def _is_another_file(uri: str, raw_file: Any, path_map: list[tuple[str, str]]) -> bool:  # noqa: ANN401 - cellpy FileID
    """Whether ``uri`` and ``raw_file`` both exist, at different places."""
    try:
        return not local_path(uri, path_map).samefile(getattr(raw_file, "full_name", None) or "")
    except (OSError, ProcessingError):
        return False


def _read_last_raw_by_test_id(
    path: Path,
    needed_tids: set[int],
    columns: list[str],
) -> dict[int, Any]:
    """Read only the last raw row per compact ``test_id`` from ``raw.parquet``."""
    import pyarrow.parquet as pq
    from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

    if not needed_tids:
        return {}
    out: dict[int, Any] = {}
    with zipfile.ZipFile(path) as archive, archive.open(V9_RAW_PARQUET) as handle:
        parquet = pq.ParquetFile(handle)
        names = list(parquet.schema_arrow.names)
        if "test_id" not in names:
            return _last_row_without_test_id(parquet, needed_tids, columns)
        read_cols = [c for c in ("test_id", "cycle_num", "potential", "current") if c in names]
        for g in _row_groups_with(parquet, names.index("test_id"), needed_tids):
            frame = parquet.read_row_group(g, columns=read_cols).to_pandas()
            wanted = frame[frame["test_id"].isin(needed_tids)]
            for tid, group in wanted.groupby("test_id", sort=False):
                out[int(tid)] = group.iloc[[-1]].reindex(columns=columns)
    return out


def _last_row_without_test_id(parquet: ParquetFileLike, needed_tids: set[int], columns: list[str]) -> dict[int, Any]:
    """A raw table without ``test_id`` is one test (0): the last row of its last non-empty row group."""
    groups = [i for i in range(parquet.metadata.num_row_groups) if parquet.metadata.row_group(i).num_rows]
    if not groups or 0 not in needed_tids:
        return {}
    table = parquet.read_row_group(groups[-1])
    return {0: table.slice(table.num_rows - 1).to_pandas().reindex(columns=columns)}


def _row_groups_with(parquet: ParquetFileLike, tid_column: int, needed_tids: set[int]) -> Iterator[int]:
    """The non-empty row groups whose ``test_id`` statistics may hold a wanted id."""
    for g in range(parquet.metadata.num_row_groups):
        group = parquet.metadata.row_group(g)
        if not group.num_rows:
            continue
        stats = group.column(tid_column).statistics
        if stats is not None and stats.has_min_max and not any(stats.min <= t <= stats.max for t in needed_tids):
            continue
        yield g


def default_open_built_slices(
    path: Path,
    readings_tests: dict[int, tuple[str, ...]],
    path_map: list[tuple[str, str]],
) -> dict[int, Any]:
    """Open a streamed cell-level ``.cellpy`` and slice steps/summary/last raw per test (batbase#1259)."""
    import cellpy

    cell = cellpy.get(str(path), load_raw=False)
    exp_tids = match_compact_test_ids(cell.data.raw_data_files, readings_tests, path_map)
    needed_tids = {max(tids) for tids in exp_tids.values() if tids}
    columns = list(cell.data.raw.columns)
    last_raw_by_tid = _read_last_raw_by_test_id(path, needed_tids, columns)
    empty_raw = cell.data.raw.iloc[0:0]

    slices: dict[int, Any] = {}
    for exp_id, tids in exp_tids.items():
        if not tids:
            slices[exp_id] = None
            continue
        exp_steps, exp_summary = _test_frames(cell.data.steps, cell.data.summary, tids)
        slices[exp_id] = _CellSlice(cell, exp_steps, exp_summary, last_raw_by_tid.get(max(tids), empty_raw))
    return slices


def _has(frame: FrameLike | None, column: str) -> TypeGuard[FrameLike]:
    return frame is not None and column in frame.columns


def _test_frames(
    steps: FrameLike | None, summary: FrameLike | None, tids: list[int]
) -> tuple[FrameLike | None, FrameLike | None]:
    """One test's steps and summary: by ``test_id``; a summary without it by the steps' cycles; else whole."""
    exp_steps = steps[steps["test_id"].isin(tids)] if _has(steps, "test_id") else steps
    if _has(summary, "test_id"):
        return exp_steps, summary[summary["test_id"].isin(tids)]
    if _has(summary, "cycle_num") and _has(exp_steps, "cycle_num"):
        return exp_steps, summary[summary["cycle_num"].isin(set(exp_steps["cycle_num"].unique()))]
    return exp_steps, summary
