"""Per-test slices of a cell-level (multi-test) ``.cellpy`` file.

A cell-level file holds several tests under compact ``test_id`` indices.
`match_compact_test_ids` maps each external test's raw-file URIs to those
indices; `default_open_built_slices` opens the file once and returns one
cell-like slice (steps, summary, last raw row) per test.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote, urlparse

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellpy_types import FrameLike
from cellpy_connectors.processing.paths import local_path


class _CellSlice:
    """Lightweight per-experiment view over a loaded multi-test ``CellpyCell``."""

    def __init__(self, parent: Any, steps: FrameLike, summary: FrameLike, raw: FrameLike) -> None:  # noqa: ANN401 - the loaded CellpyCell (untyped)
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
    """Map each BatBase ``exp_id`` to the compact ``test_id`` indices in ``raw_data_files``."""
    by_resolved: dict[str, int] = {}
    by_name: dict[str, list[int]] = {}
    for idx, fid in enumerate(raw_data_files or []):
        full_name = getattr(fid, "full_name", None) or ""
        name = getattr(fid, "name", None) or full_name
        if full_name:
            by_resolved[_norm_path_key(str(full_name))] = idx
        base = Path(str(name).replace("\\", "/")).name
        if base:
            by_name.setdefault(base, []).append(idx)

    matched: dict[int, list[int]] = {}
    for exp_id, uris in readings_tests.items():
        tids: list[int] = []
        for uri in uris:
            found: int | None = None
            try:
                resolved = _norm_path_key(str(local_path(uri, path_map)))
                found = by_resolved.get(resolved)
            except ProcessingError:
                found = None
            if found is not None:
                tids.append(found)
                continue
            candidates = by_name.get(_uri_basename(uri)) or []
            tids.extend(candidates)
        matched[exp_id] = sorted(set(tids))
    return matched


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
        schema_names = list(parquet.schema_arrow.names)
        if "test_id" not in schema_names:
            groups = [
                i
                for i in range(parquet.metadata.num_row_groups)
                if parquet.metadata.row_group(i).num_rows
            ]
            if groups and 0 in needed_tids:
                table = parquet.read_row_group(groups[-1])
                tail = table.slice(table.num_rows - 1).to_pandas()
                out[0] = tail.reindex(columns=columns)
            return out

        read_cols = [c for c in ("test_id", "cycle_num", "potential", "current") if c in schema_names]
        tid_col_idx = schema_names.index("test_id")
        for g in range(parquet.metadata.num_row_groups):
            rg = parquet.metadata.row_group(g)
            if not rg.num_rows:
                continue
            stats = rg.column(tid_col_idx).statistics
            if stats is not None and stats.has_min_max:
                lo, hi = stats.min, stats.max
                if not any(lo <= tid <= hi for tid in needed_tids):
                    continue
            df = parquet.read_row_group(g, columns=read_cols).to_pandas()
            sub = df[df["test_id"].isin(needed_tids)]
            if sub.empty:
                continue
            for tid, group in sub.groupby("test_id", sort=False):
                out[int(tid)] = group.iloc[[-1]].reindex(columns=columns)
    return out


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

    steps = cell.data.steps
    summary = cell.data.summary
    slices: dict[int, Any] = {}
    for exp_id, tids in exp_tids.items():
        if not tids:
            slices[exp_id] = None
            continue
        has_ids = steps is not None and "test_id" in steps.columns
        exp_steps = steps[steps["test_id"].isin(tids)] if has_ids else steps
        if summary is not None and "test_id" in summary.columns:
            exp_summary = summary[summary["test_id"].isin(tids)]
        elif (
            summary is not None
            and exp_steps is not None
            and "cycle_num" in exp_steps.columns
            and "cycle_num" in summary.columns
        ):
            exp_cycles = set(exp_steps["cycle_num"].unique())
            exp_summary = summary[summary["cycle_num"].isin(exp_cycles)]
        else:
            exp_summary = summary
        exp_raw = last_raw_by_tid.get(max(tids), empty_raw)
        slices[exp_id] = _CellSlice(cell, exp_steps, exp_summary, exp_raw)
    return slices
