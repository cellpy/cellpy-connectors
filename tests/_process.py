"""Test adapter: run the pipeline for a BatBase test with keyword overrides.

The scenario tests were written against the old ``process_test(client,
test_id, load=..., save=..., ...)``. This maps those keywords onto the
pipeline (#44): ``client`` becomes a `BatBaseProcessingSource`, the cellpy
callables (``load``, ``save``, ``build``, ``append``, ``open_built``,
``open_built_slices``, ``stamp``, ``add_soc_cell``, ``add_soc_file``,
``run_isolated``) a `DefaultCellpyBackend`, and the rest `ProcessSettings`,
the target and the extract. The pipeline that runs is the real one; new tests
should call it directly (see ``tests/test_pipeline.py``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import fields
from pathlib import Path
from typing import Any

from cellpy_connectors.batbase.formats import DEFAULT_SOURCE
from cellpy_connectors.batbase.processing import BatBaseProcessingSource, reading_extract
from cellpy_connectors.batbase.settings import BatBaseSettings
from cellpy_connectors.processing import pipeline
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.memory import MemoryPolicy
from cellpy_connectors.processing.settings import ProcessingSettings

_BACKEND_PARTS = frozenset(f.name for f in fields(DefaultCellpyBackend))


def process_test(
    client: Any,
    test_id: int,
    *,
    source: str = DEFAULT_SOURCE,
    path_map: list[tuple[str, str]] | None = None,
    dry_run: bool = False,
    cellpy_target: str | CellpyTargetSpec | None = None,
    cellpy_root: Path | None = None,
    memory: MemoryPolicy | None = None,
    extract: Callable[[Any], Any] | None = None,
    reading_names: Any = None,
    reading_options: Any = None,
    **backend_parts: Callable[..., Any],
) -> pipeline.ProcessResult:
    unknown = sorted(set(backend_parts) - _BACKEND_PARTS)
    if unknown:
        raise TypeError(f"not a CellpyBackend part: {', '.join(unknown)}")
    env = ProcessingSettings.from_env()  # the old process_test read these per call
    reading = env.reading if reading_options is None else reading_options
    settings = pipeline.ProcessSettings(
        path_map=BatBaseSettings.from_env().path_map() if path_map is None else path_map,
        dry_run=dry_run,
        cellpy_root=cellpy_root,
        memory=env.memory if memory is None else memory,
        reading=reading,
        soc=env.soc,
    )
    return pipeline.process_test(
        BatBaseProcessingSource(client, label=source),
        DefaultCellpyBackend(**backend_parts),
        test_id,
        target=CellpyTargetSpec(target=cellpy_target) if isinstance(cellpy_target, str) else cellpy_target,
        extract=extract or reading_extract(reading_names, test_id, reading),
        settings=settings,
    )


def add_soc_columns(target: Any, get_kwargs: dict[str, Any], add: Callable[..., Any], **kwargs: Any):
    """`add_soc_columns` with its SoC settings read from the environment now, as before #46."""
    from cellpy_connectors.processing.soc import add_soc_columns as add_soc

    return add_soc(target, get_kwargs, add, soc=ProcessingSettings.from_env().soc, **kwargs)
