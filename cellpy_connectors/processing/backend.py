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

from cellpy_connectors.processing.files import (
    default_append,
    default_build,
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
    - ``stamp(path, meta, *, compact_test_ids, external_id, external_source)``:
      metadata into a streamed file.
    - ``add_soc_cell(cell, kwargs)`` / ``add_soc_file(path, kwargs)``: state of
      charge; may return ``{"anchors": n}``.
    - ``run_isolated(fn, *args, **kwargs)``: run a big build in a child process.
    """

    load: Callable[..., Any]
    save: Callable[[Any, Path], None]
    build: Callable[..., None]
    append: Callable[..., list[str]]
    open_built: Callable[[Path], Any]
    open_built_slices: Callable[[Path, dict[int, tuple[str, ...]], list[tuple[str, str]]], dict[int, Any]]
    stamp: Callable[..., None]
    add_soc_cell: Callable[[Any, dict[str, Any]], dict[str, Any] | None]
    add_soc_file: Callable[[Path, dict[str, Any]], dict[str, Any] | None]
    run_isolated: Callable[..., Any]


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
    stamp: Callable[..., None] = default_stamp
    add_soc_cell: Callable[[Any, dict[str, Any]], dict[str, Any] | None] = default_add_soc_cell
    add_soc_file: Callable[[Path, dict[str, Any]], dict[str, Any] | None] = default_add_soc_file
    run_isolated: Callable[..., Any] = run_in_child
