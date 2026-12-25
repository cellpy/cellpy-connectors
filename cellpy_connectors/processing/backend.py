"""The cellpy side of processing: every cellpy call the pipeline makes, in one place.

`CellpyBackend` lists them; `DefaultCellpyBackend` holds the real functions
(cellpy is imported only when one runs). Tests replace one part:
``DefaultCellpyBackend(load=fake_load)``. Every field is a plain function, so
``build`` / ``append`` can still be pickled for an isolated build
(`run_in_child`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from cellpy_connectors.processing.counter_resets import default_reset_file, reset_cell
from cellpy_connectors.processing.cycle_times import CycleTimes, default_cycle_times
from cellpy_connectors.processing.files import (
    default_append,
    default_build,
    default_has_rows,
    default_load,
    default_open_built,
    default_save,
    default_stamp,
)
from cellpy_connectors.processing.memory import run_in_child
from cellpy_connectors.processing.slices import default_open_built_slices
from cellpy_connectors.processing.soc import default_add_soc_cell, default_add_soc_file


class CellpyBackend(Protocol):
    """The cellpy calls `process_test` makes.

    - ``load(paths, loader, **get_kwargs)``: one test in memory (``cellpy.get``).
    - ``save(cell, path)``: write a loaded cell.
    - ``build(paths, loader, out, mode, **get_kwargs)`` /
      ``append(existing, paths, loader, out, **get_kwargs)``: streamed ingest.
    - ``open_built(path)``: reopen a streamed file for readings;
      ``open_built_slices(path, readings_tests, path_map)``: one slice per test.
    - ``cycle_times(path)``: when each cycle of a streamed file ended.
    - ``stamp(path, meta, *, compact_test_ids, external_id, external_source)``:
      metadata into a streamed file.
    - ``add_soc_cell(cell, kwargs)`` / ``add_soc_file(path, kwargs)``: state of
      charge; may return ``{"anchors": n}``.
    - ``run_isolated(fn, *args, **kwargs)``: run a big build in a child process.
    - ``has_rows(path, loader)``: False when a raw file has no data rows (#108).
    - ``reset_cell(cell, rules)`` / ``reset_file(path, rules)``: restart the
      capacity counter of one test; returns the changed cycles (#127).
    """

    # Read-only: a backend is configured once (e.g. the frozen `DefaultCellpyBackend`).
    @property
    def load(self) -> Callable[..., Any]: ...

    @property
    def save(self) -> Callable[[Any, Path], None]: ...

    @property
    def build(self) -> Callable[..., None]: ...

    @property
    def append(self) -> Callable[..., list[str]]: ...

    @property
    def open_built(self) -> Callable[[Path], Any]: ...

    @property
    def open_built_slices(self) -> Callable[[Path, dict[int, tuple[str, ...]], list[tuple[str, str]]], dict[int, Any]]: ...

    @property
    def cycle_times(self) -> Callable[[Path], CycleTimes]: ...

    @property
    def stamp(self) -> Callable[..., None]: ...

    @property
    def add_soc_cell(self) -> Callable[[Any, dict[str, Any]], dict[str, Any] | None]: ...

    @property
    def add_soc_file(self) -> Callable[[Path, dict[str, Any]], dict[str, Any] | None]: ...

    @property
    def run_isolated(self) -> Callable[..., Any]: ...

    @property
    def has_rows(self) -> Callable[[Path, str], bool]: ...

    @property
    def reset_cell(self) -> Callable[..., list[dict[str, Any]]]: ...

    @property
    def reset_file(self) -> Callable[..., list[dict[str, Any]]]: ...


@dataclass(frozen=True)
class DefaultCellpyBackend:
    """The real cellpy calls; pass a field to replace one (tests, tools)."""

    load: Callable[..., Any] = default_load
    save: Callable[[Any, Path], None] = default_save
    build: Callable[..., None] = default_build
    append: Callable[..., list[str]] = default_append
    open_built: Callable[[Path], Any] = default_open_built
    open_built_slices: Callable[
        [Path, dict[int, tuple[str, ...]], list[tuple[str, str]]], dict[int, Any]
    ] = default_open_built_slices
    cycle_times: Callable[[Path], CycleTimes] = default_cycle_times
    stamp: Callable[..., None] = default_stamp
    add_soc_cell: Callable[[Any, dict[str, Any]], dict[str, Any] | None] = default_add_soc_cell
    add_soc_file: Callable[[Path, dict[str, Any]], dict[str, Any] | None] = default_add_soc_file
    run_isolated: Callable[..., Any] = run_in_child
    has_rows: Callable[[Path, str], bool] = default_has_rows
    reset_cell: Callable[..., list[dict[str, Any]]] = reset_cell
    reset_file: Callable[..., list[dict[str, Any]]] = default_reset_file
