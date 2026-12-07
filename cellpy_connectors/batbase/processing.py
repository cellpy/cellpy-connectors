"""Process BatBase tests with cellpy (`process_test`).

The results half of Epic M stage M3 (jepegit/cellpy#783). The metadata half,
``SupportsMetadataPush.register``, is a different thing: it would push a
cell's description, while this posts numbers measured in one test.

For each BatBase test id:

1. GET ``api/test-experiment/<id>/``. Its ``files`` list (``TestDataFile``)
   says where the raw files are and which cellpy loader reads them
   (``effective_instrument_loader``, else ``instrument_loader``).
2. Map each ``uri`` to a local path (``path_map``; see `parse_path_map`).
   One raw file is loaded with ``cellpy.get``. Several raw files, one raw
   file at or above ``CELLPY_CONNECTORS_STREAM_MIN_MIB`` (`MemoryPolicy`), and
   every cell-level create / rebuild / append (``plan_ingest``, #20), go
   through ``cellpy.readers.streaming`` instead, which writes the ``.cellpy``
   file without holding the merged raw data in memory (jepegit/cellpy#1234).
   A ``pec_csv`` raw file at or above ``CELLPY_CONNECTORS_CHUNK_MIN_MIB`` is
   also read in row chunks (``chunk_rows``, jepegit/cellpy#1240), so one big
   export never sits in memory whole.
   Both get the test's cell metadata (cycle mode, mass, area, nominal
   capacity; `cell_metadata`), so CE and C-rates use the right basis.
3. Pick the readings with ``cellpy.utils.readings.checkup_readings``
   (capacity Ah, dc_resistance mOhm, ocv V). Optional ``reading_names`` /
   ``ReadingOptions`` pass BatBase rated names into ``rates=`` / cycle pick
   (`cellpy_connectors.batbase.reading_names`).
4. Add state-of-charge columns to the summary (`add_soc_columns`, cellpy
   ``add_soc``): ``soc_start`` / ``soc_end`` (%) and the Ah-balance columns,
   from the test's nominal capacity. A cell-level (``campaign``) file counts
   one state of charge across all its tests (``carry_across_tests``). Skipped,
   never failed, when the test has
   no nominal capacity or cellpy cannot add them (``soc`` in the result);
   ``CELLPY_CONNECTORS_SOC=off`` turns it off. The count is reset at each
   reference performance test (``CELLPY_CONNECTORS_SOC_REANCHOR``, default
   ``rpt`` with a C/20 recipe, `soc_reanchor`) so it does not drift over a
   long campaign. Without cellpy support, or when re-anchoring fails, the
   columns are added without it and ``soc["reanchor"]`` says why.
5. When a ``.cellpy`` target is set, write that file atomically (callers
   register it).
6. POST the readings to ``api/test-observation/bulk/`` with a ``source``.
   BatBase keeps one reading per (test, name, source), so processing again
   updates. A failed write skips the post. ``dry_run`` skips the post (and
   the write); ``batbase extract`` returns readings JSON without an API post.

The connector-neutral steps live in `cellpy_connectors.processing` (paths,
memory, ingest, SoC, readings); this module is the BatBase pipeline around
them. Reading ``.cellpy`` files back is `cellpy_connectors.processing.read`.

cellpy is imported lazily: this package still does not depend on it at
runtime. Processing needs cellpy with ``cellpy.utils.readings``, and
multi-file or cell-level processing needs ``cellpy.readers.streaming``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cellpy_connectors.batbase.formats import BULK_ENDPOINT, DEFAULT_SOURCE, raw_files, readings_payload
from cellpy_connectors.batbase.metadata import cell_metadata
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellmeta import apply_cell_meta
from cellpy_connectors.processing.files import (
    call_stamp,
    default_append,
    default_build,
    default_load,
    default_open_built,
    default_save,
    default_stamp,
    ensure_inside,
    file_stamp,
    producer,
    streaming_chunks,
    write_cellpy,
)
from cellpy_connectors.processing.ingest import CellpyTargetSpec, ingest_raws, scratch_dir, stream_ingest, streamed_mode
from cellpy_connectors.processing.memory import MIB, MemoryPolicy, run_in_child
from cellpy_connectors.processing.paths import PATH_MAP_ENV_VAR, local_path, parse_path_map
from cellpy_connectors.processing.readings import bound_extract
from cellpy_connectors.processing.slices import compact_ids_for_uris, default_open_built_slices
from cellpy_connectors.processing.soc import add_soc_columns, default_add_soc_cell, default_add_soc_file


@dataclass
class ProcessResult:
    """What happened to one test."""

    test_id: int
    files: list[str] = field(default_factory=list)
    loader: str | None = None
    readings: list[dict[str, Any]] = field(default_factory=list)
    answer: dict[str, Any] | None = None
    error: str | None = None
    raw_inputs: list[dict[str, Any]] = field(default_factory=list)
    cellpy: dict[str, Any] | None = None
    companion_results: list[ProcessResult] = field(default_factory=list)
    largest_raw_mib: float | None = None
    total_raw_mib: float | None = None
    estimated_peak_rss_mib: float | None = None
    ingest: dict[str, Any] | None = None
    soc: dict[str, Any] | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_dict(self) -> dict[str, Any]:
        return {
            "test_id": self.test_id,
            "ok": self.ok,
            "files": self.files,
            "loader": self.loader,
            "readings": self.readings,
            "answer": self.answer,
            "error": self.error,
            "raw_inputs": self.raw_inputs,
            "cellpy": self.cellpy,
            "largest_raw_mib": self.largest_raw_mib,
            "total_raw_mib": self.total_raw_mib,
            "estimated_peak_rss_mib": self.estimated_peak_rss_mib,
            "ingest": self.ingest,
            "soc": self.soc,
        }


def _record_sizes(result: ProcessResult, policy: MemoryPolicy, loader: str | None) -> tuple[float, int | None]:
    """Set the size fields of ``result``; return the largest raw MiB and this ingest's ``chunk_rows``."""
    sizes = [int(item["size"]) for item in result.raw_inputs]
    largest = max(sizes, default=0) / MIB
    chunk_rows = policy.chunks(loader, largest) if streaming_chunks() else None
    core_only = policy.loader_kwargs(loader).get("passthrough_columns") == []
    result.largest_raw_mib = round(largest, 1)
    result.total_raw_mib = round(sum(sizes) / MIB, 1)
    result.estimated_peak_rss_mib = round(policy.peak_mib(largest, chunk_rows, core_only), 1)
    return largest, chunk_rows


def process_test(  # noqa: C901 - split into pipeline steps in #44
    client,
    test_id: int,
    *,
    source: str = DEFAULT_SOURCE,
    path_map: list[tuple[str, str]] | None = None,
    dry_run: bool = False,
    cellpy_target: str | CellpyTargetSpec | None = None,
    cellpy_root: Path | None = None,
    load: Callable[..., Any] = default_load,
    extract: Callable[[Any], Any] | None = None,
    save: Callable[[Any, Path], None] = default_save,
    build: Callable[..., None] = default_build,
    append: Callable[..., list[str]] = default_append,
    open_built: Callable[[Path], Any] = default_open_built,
    open_built_slices: Callable[
        [Path, dict[int, tuple[str, ...]], list[tuple[str, str]]], dict[int, Any]
    ] = default_open_built_slices,
    stamp: Callable[[Path, dict[str, Any]], None] = default_stamp,
    add_soc_cell: Callable[[Any, dict[str, Any]], dict[str, Any] | None] = default_add_soc_cell,
    add_soc_file: Callable[[Path, dict[str, Any]], dict[str, Any] | None] = default_add_soc_file,
    memory: MemoryPolicy | None = None,
    run_isolated: Callable[..., Any] = run_in_child,
    reading_names: dict[int, list[dict[str, Any]]] | list[str] | None = None,
    reading_options: Any | None = None,
) -> ProcessResult:
    """Load one BatBase test with cellpy and post its readings.

    When ``cellpy_target`` is set, the cell is written there after a
    successful extract. A failed write is reported and the readings are not
    posted. Never raises for a problem with this test; the result carries
    ``error``. Auth errors are raised: every other test would fail the same way.

    One raw file without an ingest mode is loaded with ``load`` and written
    with ``save``. Anything else is streamed (jepegit/cellpy#1234): a
    :class:`CellpyTargetSpec` with mode create / rebuild uses ``build``
    (``build_cellpy_file``, campaign), append uses ``append``
    (``append_to_cellpy_file``, campaign), and several raw files of one test
    use ``build`` in continuation mode. The streamed file is built in a
    scratch folder, read back with ``open_built`` for the readings, and moved
    onto the target; a dry run discards it.

    The test's cell metadata (`cell_metadata`) goes to ``load`` / ``build`` /
    ``append`` as ``cellpy.get`` keywords. Its ``meta`` part is set on the
    loaded cell, or on the streamed file with ``stamp``.

    State-of-charge columns (`add_soc_columns`) are added before the write:
    ``add_soc_cell`` on a loaded cell, ``add_soc_file`` on a streamed file. A
    ``campaign`` build carries the state of charge across its tests.

    ``memory`` (default `MemoryPolicy.from_env`) is checked against the
    largest raw file: above ``stream_min_mib`` a single file is streamed too;
    for ``pec_csv`` above ``chunk_min_mib`` it is streamed and ``build`` /
    ``append`` get ``chunk_rows``; above ``isolate_min_mib`` ``build`` /
    ``append`` run through ``run_isolated`` (a spawned child process; they
    must be picklable). Its ``passthrough_columns`` (``pec_csv`` only) go to
    ``load`` / ``build`` / ``append`` with the metadata. The result reports
    ``largest_raw_mib``, ``total_raw_mib``, ``estimated_peak_rss_mib`` and
    ``ingest``.

    ``reading_names`` is BatBase's ``{test_id: [rules]}`` map, or a list of
    rated names such as ``["capacity_3c4", "capacity_c4"]``. ``reading_options``
    (default `ReadingOptions.from_env`) passes ``cycle_policy`` /
    ``rate_tolerance`` / ``balance_tolerance`` into ``checkup_readings``.
    A custom ``extract`` callable wins over both.
    """
    from cellpy_connectors.batbase.reading_names import rules_for_test
    from cellpy_connectors.errors import ConnectorAuthError
    from cellpy_connectors.processing.readings import ReadingOptions

    result = ProcessResult(test_id=test_id)
    if path_map is None:
        path_map = parse_path_map(os.environ.get(PATH_MAP_ENV_VAR))
    if memory is None:
        memory = MemoryPolicy.from_env()
    if reading_options is None:
        reading_options = ReadingOptions.from_env()
    if extract is None:
        rules, names = rules_for_test(reading_names, test_id)
        extract = bound_extract(rules=rules, names=names, options=reading_options)
    spec = (
        CellpyTargetSpec(target=cellpy_target)
        if isinstance(cellpy_target, str)
        else cellpy_target
    )
    try:
        row = client.get(f"test-experiment/{test_id}")
        metadata = cell_metadata(row)
        uris, loader = raw_files(row)
        result.files, result.loader = uris, loader
        # Cell-level create/rebuild may load sibling-test raws from ``manifest``;
        # append may load sibling ``delta`` URIs (#23). Legacy / no-mode still
        # needs the owner test's own raw files.
        using_external_raws = spec is not None and (
            (spec.mode in ("create", "rebuild") and bool(spec.manifest_uris))
            or (spec.mode == "append" and bool(spec.delta_uris))
        )
        if not uris and not using_external_raws:
            raise ProcessingError(f"Test {test_id} has no raw files in BatBase (add them under Data files).")
        if not loader:
            raise ProcessingError(
                f"Test {test_id}: its raw files have no instrument_loader (e.g. pec_csv, arbin_res, neware_nda)."
            )
        owner_paths = [local_path(uri, path_map) for uri in uris]
        if uris and not using_external_raws:
            missing = [str(p) for p in owner_paths if not p.exists()]
            if missing:
                raise ProcessingError(f"Test {test_id}: file(s) not found here: {', '.join(missing)}")
        load_uris, load_paths = ingest_raws(
            owner_uris=uris,
            owner_paths=owner_paths,
            spec=spec,
            path_map=path_map,
        )
        result.raw_inputs = [
            {"uri": uri, "size": size, "mtime": mtime}
            for uri, path in zip(load_uris, load_paths, strict=True)
            for size, mtime in [file_stamp(path)]
        ]
        largest_mib, chunk_rows = _record_sizes(result, memory, loader)
        if spec is not None and spec.mode == "skip":
            raise ProcessingError(f"Test {test_id}: ingest mode skip with nothing to write.")
        destination = None
        if spec is not None:
            destination = local_path(spec.target, path_map)
            if cellpy_root is not None:
                destination = ensure_inside(destination, cellpy_root)

        isolated = memory.isolates(largest_mib)
        forced = isolated or memory.streams(largest_mib) or chunk_rows is not None
        mode = streamed_mode(spec, load_paths)
        if mode is None and forced:
            mode = streamed_mode(spec, load_paths, force=True)
        else:
            forced = False
        get_kwargs = {**metadata.get_kwargs, **memory.loader_kwargs(loader)}
        result.ingest = {
            "path": "get" if mode is None else "stream",
            "mode": mode,
            "forced_stream": forced,
            "isolated": isolated,
            "chunk_rows": chunk_rows,
            "passthrough_columns": get_kwargs.get("passthrough_columns"),
        }
        if mode is None:
            cell = load(load_paths, loader, **get_kwargs)
            apply_cell_meta(cell, metadata.meta, external_id=metadata.external_id)
            result.readings = readings_payload(test_id, extract(cell))
            result.soc = add_soc_columns(cell, get_kwargs, add_soc_cell)
            if spec is not None and destination is not None:
                _record_target(result, spec, destination)
                if not dry_run:
                    try:
                        write_cellpy(cell, destination, save)
                    except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                        result.error = f"{type(exc).__name__}: {exc}"
                        return result
                    _record_written(result, destination)
        else:
            with scratch_dir(destination, dry_run) as scratch:
                built = scratch / "build.cellpy"
                stream_ingest(
                    load_paths,
                    loader,
                    built,
                    mode=mode,
                    spec=spec,
                    path_map=path_map,
                    build=build,
                    append=append,
                    get_kwargs=get_kwargs if chunk_rows is None else {**get_kwargs, "chunk_rows": chunk_rows},
                    run=run_isolated if isolated else None,
                )
                if metadata.meta or metadata.external_id:
                    owner_uris = (
                        (spec.readings_tests or {}).get(test_id)
                        if spec is not None and spec.readings_tests
                        else None
                    )
                    compact_ids = (
                        compact_ids_for_uris(built, owner_uris, path_map)
                        if owner_uris is not None
                        else None
                    )
                    call_stamp(
                        stamp,
                        built,
                        metadata.meta,
                        compact_test_ids=compact_ids,
                        external_id=metadata.external_id,
                    )
                result.soc = add_soc_columns(
                    built, get_kwargs, add_soc_file, carry_across_tests=mode == "campaign"
                )
                if spec is not None and spec.readings_tests:
                    slices = open_built_slices(built, spec.readings_tests, path_map)
                    owner_uris = spec.readings_tests.get(test_id)
                    owner_slice = slices.get(test_id)
                    if owner_uris and owner_slice is None:
                        raise ProcessingError(
                            f"Test {test_id}: none of its raw files matched the built .cellpy file."
                        )
                    result.readings = (
                        readings_payload(test_id, extract(owner_slice))
                        if owner_slice is not None
                        else []
                    )
                    for exp_id, exp_uris in spec.readings_tests.items():
                        if exp_id == test_id:
                            continue
                        comp = ProcessResult(test_id=exp_id, files=list(exp_uris), loader=loader)
                        comp_slice = slices.get(exp_id)
                        if exp_uris and comp_slice is None:
                            comp.error = (
                                f"Test {exp_id}: none of its raw files matched the built .cellpy file."
                            )
                        elif comp_slice is not None:
                            try:
                                comp.readings = readings_payload(exp_id, extract(comp_slice))
                            except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                                comp.error = f"{type(exc).__name__}: {exc}"
                        result.companion_results.append(comp)
                else:
                    result.readings = readings_payload(test_id, extract(open_built(built)))
                if spec is not None and destination is not None:
                    _record_target(result, spec, destination)
                    if not dry_run:
                        try:
                            os.replace(built, destination)
                        except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                            result.companion_results.clear()
                            result.error = f"{type(exc).__name__}: {exc}"
                            return result
                        _record_written(result, destination)
        if not dry_run:
            if result.readings:
                try:
                    result.answer = client.post(BULK_ENDPOINT, {"source": source, "readings": result.readings})
                except ConnectorAuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                    result.error = f"{type(exc).__name__}: {exc}"
            for comp in result.companion_results:
                if comp.error or not comp.readings:
                    continue
                try:
                    comp.answer = client.post(BULK_ENDPOINT, {"source": source, "readings": comp.readings})
                except ConnectorAuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 - reported in the result (#44)
                    comp.error = f"{type(exc).__name__}: {exc}"
    except ConnectorAuthError:
        raise
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop a batch
        result.companion_results.clear()
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def _record_target(result: ProcessResult, spec: CellpyTargetSpec, destination: Path) -> None:
    result.cellpy = {
        "target": spec.target,
        "path": str(destination),
        "written": False,
        "size": None,
        "mtime": None,
        "producer": None,
        "file_format": None,
    }


def _record_written(result: ProcessResult, destination: Path) -> None:
    size, mtime = file_stamp(destination)
    assert result.cellpy is not None, "_record_target runs first"
    result.cellpy.update(
        written=True,
        size=size,
        mtime=mtime,
        producer=producer(),
        file_format="v9",
    )
