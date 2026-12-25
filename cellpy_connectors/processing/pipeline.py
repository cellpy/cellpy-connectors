"""Process one test with cellpy: the connector-neutral pipeline (`process_test`).

A connector describes a test and receives its readings through a
`ProcessingSource`; every cellpy call goes through a `CellpyBackend`
(`DefaultCellpyBackend` for the real ones). For each test:

1. **Describe:** the source gives the raw-file URIs, the cellpy loader and
   the cell metadata (`TestJob`). The URIs are mapped to local paths
   (``path_map``; see `parse_path_map`), and their sizes go to the result.
2. **Plan:** one raw file is loaded in memory with ``cellpy.get``. Several raw
   files, one raw file at or above ``CELLPY_CONNECTORS_STREAM_MIN_MIB``
   (`MemoryPolicy`), and every cell-level create / rebuild / append
   (`plan_ingest`, #20) are streamed with ``cellpy.readers.streaming`` instead,
   which writes the ``.cellpy`` file without holding the merged raw data in
   memory (jepegit/cellpy#1234). A ``pec_csv`` file at or above
   ``CELLPY_CONNECTORS_CHUNK_MIN_MIB`` is also read in row chunks; above
   ``CELLPY_CONNECTORS_ISOLATE_MIN_MIB`` the build runs in a child process.
   The cell metadata (cycle mode, mass, area, nominal capacity) goes to the
   load or build, so CE and C-rates use the right basis.
   Counter rules (`counter_resets`, #127) restart the capacity counter in the
   raw files they name, before anything is computed from the capacities. An
   append is refused then: a changed rule needs a rebuild.
3. **Load or stream:** a loaded cell gets the metadata set on it; a streamed
   file gets it stamped into ``meta.json``. State-of-charge columns are added
   (`add_soc_columns`); a cell-level (``campaign``) file counts one state of
   charge across all its tests.
4. **Readings:** ``extract`` picks the readings (default
   ``cellpy.utils.readings.checkup_readings``). A cell-level file with
   ``readings_tests`` is sliced per test: the owner test's readings, plus one
   companion result for each other test in the file.
5. **Write:** with a target, the file is written atomically. A failed write is
   reported and nothing is posted. A dry run writes nothing.
6. **Post:** the source receives each test's readings. A failed owner post is
   reported; the companions are still posted.

Errors: ``ConnectorAuthError`` is raised (every other test would fail the same
way). Any other failure is reported in the test's `ProcessResult` and never
raised, so one bad file does not stop a batch. `_attempt` is that boundary.

cellpy is imported lazily (by the backend), so this package does not depend
on it at runtime.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from cellpy_connectors.client import JsonValue
from cellpy_connectors.errors import ConnectorAuthError, ProcessingError
from cellpy_connectors.processing.backend import CellpyBackend
from cellpy_connectors.processing.cellmeta import CellMetadata, apply_cell_meta
from cellpy_connectors.processing.cellpy_types import CellLike, ReadingLike
from cellpy_connectors.processing.counter_resets import CounterRule, CounterRules, rules_for
from cellpy_connectors.processing.cycle_times import CycleTimes, raw_cycle_times
from cellpy_connectors.processing.files import (
    CellpyWriteInfo,
    ensure_inside,
    file_stamp,
    streaming_chunks,
    write_cellpy,
)
from cellpy_connectors.processing.ingest import (
    CellpyTargetSpec,
    IngestInfo,
    existing_cellpy,
    ingest_raws,
    scratch_dir,
    stream_ingest,
    streamed_mode,
)
from cellpy_connectors.processing.memory import MIB, MemoryPolicy
from cellpy_connectors.processing.paths import local_path
from cellpy_connectors.processing.readings import ReadingOptions, bound_extract
from cellpy_connectors.processing.results import ProcessResult
from cellpy_connectors.processing.settings import ProcessingSettings
from cellpy_connectors.processing.slices import compact_ids_for_uris, uris_in_file
from cellpy_connectors.processing.soc import SocSettings, add_soc_columns

# -- what a connector provides ----------------------------------------------


logger = logging.getLogger(__name__)

# Raw files up to this size are probed for data rows before a multi-file streamed
# build (#108); a header-only file is small, a real test file is rarely this small.
EMPTY_PROBE_MAX_BYTES = 2**20

@dataclass(frozen=True)
class TestJob:
    """What a connector says about one test.

    ``uris`` are the test's raw files in order; ``loader`` the cellpy
    instrument that reads them (``None`` when the connector has none).
    ``raw_files_hint`` is appended to the "has no raw files" error (e.g. where
    to add them); ``loader_field`` names the connector's loader setting in the
    "no loader" error.
    """

    __test__ = False  # not a pytest test class

    test_id: int
    uris: tuple[str, ...]
    loader: str | None
    metadata: CellMetadata = field(default_factory=CellMetadata)
    raw_files_hint: str = ""
    loader_field: str = "loader"


class ProcessingSource(Protocol):
    """The connector side of `process_test`.

    - ``describe_test(test_id)``: the test's raw files, loader and metadata.
    - ``readings_payload(test_id, readings)``: the connector's JSON for
      cellpy readings (``name``, ``value``, ``unit``, ``cycle``, ``note``); it
      is the result's ``readings`` and what ``post_readings`` receives.
    - ``post_readings(test_id, payload)``: store the readings; the answer is
      the result's ``answer``. Not called for a dry run.
    - ``post_rpt(test_id, payload)`` (only when ``process_test`` gets ``rpt``):
      store the RPT blocks (`cellpy_connectors.processing.rpt.rpt_payload`).
    """

    def describe_test(self, test_id: int) -> TestJob: ...

    def readings_payload(self, test_id: int, readings: Sequence[ReadingLike]) -> list[dict[str, Any]]: ...

    def post_readings(self, test_id: int, payload: list[dict[str, Any]]) -> JsonValue: ...


@dataclass(frozen=True)
class ProcessSettings:
    """Settings shared by every test of one run.

    ``path_map`` maps stored URIs to local folders (the connector supplies
    it); ``memory``, ``reading`` and ``soc`` are the processing settings
    (`ProcessingSettings`). The defaults are what an empty environment gives.
    """

    path_map: list[tuple[str, str]] = field(default_factory=list)
    dry_run: bool = False
    cellpy_root: Path | None = None
    memory: MemoryPolicy = field(default_factory=MemoryPolicy)
    reading: ReadingOptions = field(default_factory=ReadingOptions)
    soc: SocSettings = field(default_factory=SocSettings)

    @classmethod
    def from_env(
        cls,
        *,
        path_map: list[tuple[str, str]] | None = None,
        dry_run: bool = False,
        cellpy_root: Path | None = None,
    ) -> ProcessSettings:
        """The ``CELLPY_CONNECTORS_*`` settings from the environment (`ProcessingSettings.from_env`)."""
        processing = ProcessingSettings.from_env()
        return cls(
            path_map=list(path_map or []),
            dry_run=dry_run,
            cellpy_root=cellpy_root,
            memory=processing.memory,
            reading=processing.reading,
            soc=processing.soc,
        )


# -- the pipeline ---------------------------------------------------------------


def process_test(
    source: ProcessingSource,
    backend: CellpyBackend,
    test_id: int,
    *,
    target: CellpyTargetSpec | None = None,
    extract: Callable[[Any], Any] | None = None,
    settings: ProcessSettings | None = None,
    rpt: RptHook | None = None,
    counter_rules: CounterRules | None = None,
) -> ProcessResult:
    """Process one test with cellpy and hand its readings to ``source``.

    ``target`` says where to write the ``.cellpy`` file and how to ingest it
    (cell-level create / append / rebuild, `CellpyTargetSpec`); without one
    nothing is written. ``extract`` picks the readings from a cell (default:
    ``checkup_readings`` with ``settings.reading``). With ``rpt`` the whole
    cell's RPT blocks are taken and posted instead of readings (``rpt(cell,
    readings_tests, path_map)``, see `cellpy_connectors.processing.rpt`); the
    other tests of a cell-level file get an empty companion result. When no
    block is found, the readings are posted as without ``rpt``. ``counter_rules``
    (``{raw file uri: rules}``) restart the capacity counter where the tester did not
    (`cellpy_connectors.processing.counter_resets`). ``settings`` default to
    `ProcessSettings.from_env`. Never raises for a problem with this test
    (the result carries ``error``); auth errors are raised.
    """
    settings = settings or ProcessSettings.from_env()
    run = _Run(
        source=source,
        backend=backend,
        test_id=test_id,
        spec=target,
        extract=extract or bound_extract(rules=None, names=None, options=settings.reading),
        settings=settings,
        result=ProcessResult(test_id=test_id),
        rpt=rpt,
        counter_rules=counter_rules or {},
    )
    _, error = _attempt(partial(_ingest_and_read, run))
    if error is not None:
        run.result.companion_results.clear()
        run.result.error = error
        return run.result
    if not run.settings.dry_run:
        _post_all(run)
    return run.result


def _attempt[T](step: Callable[[], T]) -> tuple[T | None, str | None]:
    """Run ``step``; return ``(value, None)`` or ``(None, "Type: message")``. Auth errors are raised."""
    try:
        return step(), None
    except ConnectorAuthError:
        raise
    except Exception as exc:  # noqa: BLE001 - one test's failure is reported in its result, never raised
        return None, f"{type(exc).__name__}: {exc}"


@dataclass
class _Run:
    """One test's inputs and its result, passed between the steps."""

    source: ProcessingSource
    backend: CellpyBackend
    test_id: int
    spec: CellpyTargetSpec | None
    extract: Callable[[Any], Any]
    settings: ProcessSettings
    result: ProcessResult
    rpt: RptHook | None = None
    counter_rules: CounterRules = field(default_factory=dict)


#: ``rpt(cell, readings_tests, path_map, times)`` -> the payload to post (`rpt_payload`).
RptHook = Callable[[Any, Any, list[tuple[str, str]], CycleTimes], dict[str, Any]]


@dataclass(frozen=True)
class _Plan:
    """How this test's raw files become a cell."""

    job: TestJob
    loader: str
    paths: list[Path]
    mode: str | None
    isolated: bool
    chunk_rows: int | None
    get_kwargs: dict[str, Any]
    destination: Path | None


def _ingest_and_read(run: _Run) -> None:
    plan = _plan(run, *_describe(run))
    _check_counter_rules(run)
    if plan.mode is None:
        _in_memory(run, plan)
    else:
        _streamed(run, plan)


def _check_counter_rules(run: _Run) -> None:
    """Refuse an append when a raw file of this cell has counter rules; else start the report."""
    spec = run.spec
    uris = [item["uri"] for item in run.result.raw_inputs]
    if spec is not None and spec.mode == "append":
        path_map = run.settings.path_map
        # The new files, or the ones already in the file.
        if rules_for(run.counter_rules, uris) or (
            run.counter_rules and uris_in_file(existing_cellpy(spec, path_map), tuple(run.counter_rules), path_map)
        ):
            raise ProcessingError(f"Test {run.test_id}: counter resets need a rebuild, not an append.")
    elif rules_for(run.counter_rules, uris):
        run.result.counter_resets = []


def _describe(run: _Run) -> tuple[TestJob, str, list[Path], float, int | None]:
    """Ask the source; check the raw files; record their sizes. Returns the job, loader, paths, sizes."""
    result, spec, path_map = run.result, run.spec, run.settings.path_map
    job = run.source.describe_test(run.test_id)
    result.files, result.loader = list(job.uris), job.loader
    external = _uses_external_raws(spec)
    loader = _checked_loader(run.test_id, job, external)
    owner_paths = _owner_paths(run.test_id, job, path_map, check=not external)
    load_uris, load_paths = ingest_raws(owner_uris=list(job.uris), owner_paths=owner_paths, spec=spec, path_map=path_map)
    result.raw_inputs = _stamps(load_uris, load_paths)
    largest_mib, chunk_rows = _record_sizes(result, run.settings.memory, loader)
    return job, loader, load_paths, largest_mib, chunk_rows


def _uses_external_raws(spec: CellpyTargetSpec | None) -> bool:
    """True when the raws come from the target spec, not the owner test.

    Cell-level create / rebuild may load sibling-test raws from ``manifest``;
    append may load sibling ``delta`` URIs (#23). Legacy / no-mode still needs
    the owner test's own raw files.
    """
    if spec is None:
        return False
    if spec.mode in ("create", "rebuild"):
        return bool(spec.manifest_uris)
    return spec.mode == "append" and bool(spec.delta_uris)


def _checked_loader(test_id: int, job: TestJob, external: bool) -> str:
    """The job's loader, after checking it has raw files (unless they come from the spec) and a loader."""
    if not job.uris and not external:
        raise ProcessingError(f"Test {test_id} has no raw files{job.raw_files_hint}.")
    if not job.loader:
        raise ProcessingError(
            f"Test {test_id}: its raw files have no {job.loader_field} (e.g. pec_csv, arbin_res, neware_nda)."
        )
    return job.loader


def _owner_paths(test_id: int, job: TestJob, path_map: list[tuple[str, str]], *, check: bool) -> list[Path]:
    """The owner test's raw files as local paths; with ``check``, every one must exist."""
    paths = [local_path(uri, path_map) for uri in job.uris]
    missing = [str(p) for p in paths if not p.exists()] if check else []
    if missing:
        raise ProcessingError(f"Test {test_id}: file(s) not found here: {', '.join(missing)}")
    return paths


def _stamps(uris: list[str], paths: list[Path]) -> list[dict[str, Any]]:
    """``raw_inputs``: each loaded file's uri, size and mtime."""
    stamps = []
    for uri, path in zip(uris, paths, strict=True):
        size, mtime = file_stamp(path)
        stamps.append({"uri": uri, "size": size, "mtime": mtime})
    return stamps


def _plan(run: _Run, job: TestJob, loader: str, paths: list[Path], largest_mib: float, chunk_rows: int | None) -> _Plan:
    """Choose in-memory or streamed ingest and the target path; record ``ingest``."""
    spec, settings, memory = run.spec, run.settings, run.settings.memory
    if spec is not None and spec.mode == "skip":
        raise ProcessingError(f"Test {run.test_id}: ingest mode skip with nothing to write.")
    destination = None
    if spec is not None:
        destination = local_path(spec.target, settings.path_map)
        if settings.cellpy_root is not None:
            destination = ensure_inside(destination, settings.cellpy_root)
    isolated = memory.isolates(largest_mib)
    forced = isolated or memory.streams(largest_mib) or chunk_rows is not None
    mode = streamed_mode(spec, paths)
    if mode is None and forced:
        mode = streamed_mode(spec, paths, force=True)
    else:
        forced = False
    get_kwargs = {**job.metadata.get_kwargs, **memory.loader_kwargs(loader)}
    run.result.ingest = IngestInfo(
        path="get" if mode is None else "stream",
        mode=mode,
        forced_stream=forced,
        isolated=isolated,
        chunk_rows=chunk_rows,
        passthrough_columns=get_kwargs.get("passthrough_columns"),
    )
    return _Plan(job, loader, paths, mode, isolated, chunk_rows, get_kwargs, destination)


def _in_memory(run: _Run, plan: _Plan) -> None:
    """``cellpy.get`` one raw file, read it, add SoC, write it."""
    result, backend, metadata = run.result, run.backend, plan.job.metadata
    cell = backend.load(plan.paths, plan.loader, **plan.get_kwargs)
    uris = [item["uri"] for item in result.raw_inputs]
    if rules := rules_for(run.counter_rules, uris):
        _record_resets(run, uris, backend.reset_cell(cell, rules))
    apply_cell_meta(cell, metadata.meta, external_id=metadata.external_id, external_source=metadata.external_source)
    if run.rpt is not None:
        result.rpt = run.rpt(cell, None, run.settings.path_map, raw_cycle_times(cell.data.raw))
    if not result.has_rpt_blocks:
        result.readings = run.source.readings_payload(run.test_id, run.extract(cell))
    result.soc = add_soc_columns(cell, plan.get_kwargs, backend.add_soc_cell, soc=run.settings.soc)
    if run.spec is not None and plan.destination is not None:
        _record_target(result, run.spec, plan.destination)
        if not run.settings.dry_run:
            write_cellpy(cell, plan.destination, backend.save)
            _record_written(result, plan.destination)


def _streamed(run: _Run, plan: _Plan) -> None:
    """Build the file in a scratch folder, stamp it, add SoC, read it, move it onto the target."""
    result, backend, spec, settings = run.result, run.backend, run.spec, run.settings
    assert plan.mode is not None, "only called for a streamed ingest"
    paths = _skip_empty_raws(run, plan)
    with scratch_dir(plan.destination, settings.dry_run) as scratch:
        built = scratch / "build.cellpy"
        get_kwargs = plan.get_kwargs if plan.chunk_rows is None else {**plan.get_kwargs, "chunk_rows": plan.chunk_rows}
        loader: str | None = plan.loader
        isolated = plan.isolated
        if plan.mode == "campaign" and result.counter_resets is not None:
            paths = _corrected_raws(run, plan, paths, get_kwargs, scratch)
            loader, get_kwargs = None, plan.job.metadata.get_kwargs  # .cellpy files: no raw loader, no chunks
            isolated = _loads_big_frames(plan)
        stream_ingest(
            paths,
            loader,
            built,
            mode=plan.mode,
            spec=spec,
            path_map=settings.path_map,
            build=backend.build,
            append=backend.append,
            get_kwargs=get_kwargs,
            run=backend.run_isolated if isolated else None,
        )
        if plan.mode == "continuation":  # one test: corrected as a whole, a step may run on into the next file
            uris = [item["uri"] for item in result.raw_inputs]
            if rules := rules_for(run.counter_rules, uris):
                _record_resets(run, uris, _reset_file(run, plan, built, rules))
        _stamp(run, plan.job.metadata, built)
        result.soc = add_soc_columns(
            built,
            plan.get_kwargs,
            backend.add_soc_file,
            soc=settings.soc,
            carry_across_tests=plan.mode == "campaign",
        )
        _streamed_readings(run, plan.loader, built)
        if spec is not None and plan.destination is not None:
            _record_target(result, spec, plan.destination)
            if not settings.dry_run:
                os.replace(built, plan.destination)
                _record_written(result, plan.destination)


def _corrected_raws(
    run: _Run, plan: _Plan, paths: list[Path], get_kwargs: dict[str, Any], scratch: Path
) -> list[Path]:
    """One ``.cellpy`` file per raw file, corrected where the raw file has counter rules.

    All of them, not only the corrected ones: a chunked build reads no ``.cellpy`` file.
    """
    backend = run.backend
    uris = dict(zip(plan.paths, (item["uri"] for item in run.result.raw_inputs), strict=True))
    singles = []
    for number, path in enumerate(paths):
        single = scratch / f"single-{number}.cellpy"
        build = partial(backend.run_isolated, backend.build) if plan.isolated else backend.build
        build([path], plan.loader, single, "continuation", **get_kwargs)
        if rules := rules_for(run.counter_rules, [uris[path]]):
            _record_resets(run, [uris[path]], _reset_file(run, plan, single, rules))
        singles.append(single)
    return singles


def _loads_big_frames(plan: _Plan) -> bool:
    """True when loading one of these files whole belongs in a child process."""
    return plan.isolated or plan.chunk_rows is not None


def _reset_file(run: _Run, plan: _Plan, path: Path, rules: Sequence[CounterRule]) -> list[dict[str, Any]]:
    """Correct a one-test file. The whole raw frame is loaded, also for a file that was read in chunks."""
    if _loads_big_frames(plan):
        return run.backend.run_isolated(run.backend.reset_file, path, rules)
    return run.backend.reset_file(path, rules)


def _record_resets(run: _Run, uris: list[str], changed: list[dict[str, Any]]) -> None:
    assert run.result.counter_resets is not None, "_check_counter_rules runs first"
    run.result.counter_resets.append({"uris": uris, "changed": changed})


def _stamp(run: _Run, metadata: CellMetadata, built: Path) -> None:
    """Stamp the metadata into a streamed file; only into the owner's tests of a cell-level file."""
    if not (metadata.meta or metadata.external_id):
        return
    spec = run.spec
    owner_uris = spec.readings_tests.get(run.test_id) if spec is not None and spec.readings_tests else None
    compact_ids = compact_ids_for_uris(built, owner_uris, run.settings.path_map) if owner_uris is not None else None
    run.backend.stamp(
        built,
        metadata.meta,
        compact_test_ids=compact_ids,
        external_id=metadata.external_id,
        external_source=metadata.external_source,
    )


def _skip_empty_raws(run: _Run, plan: _Plan) -> list[Path]:
    """``plan.paths`` without small raw files that have no data rows (#108).

    Only a multi-file ingest is probed: one empty file there is a skipped file,
    recorded in ``skipped_raw``; a single file fails in the build as before.
    """
    if len(plan.paths) < 2:
        return plan.paths
    kept: list[Path] = []
    for path, item in zip(plan.paths, run.result.raw_inputs, strict=True):
        if int(item["size"]) <= EMPTY_PROBE_MAX_BYTES and not run.backend.has_rows(path, plan.loader):
            run.result.skipped_raw.append({"uri": str(item["uri"]), "reason": "no data rows"})
            logger.warning("Test %s: skipping %s (no data rows)", run.test_id, item["uri"])
        else:
            kept.append(path)
    if not kept:
        names = ", ".join(path.name for path in plan.paths)
        raise ProcessingError(f"Test {run.test_id}: no raw file has data rows: {names}")
    return kept


def _streamed_readings(run: _Run, loader: str, built: Path) -> None:
    """The owner's readings, and one companion result per other test of a sliced cell-level file.

    With ``run.rpt`` and at least one RPT block: the blocks instead, and empty companion results.
    """
    result, spec, source = run.result, run.spec, run.source
    if run.rpt is not None:
        readings_tests = spec.readings_tests if spec is not None else None
        result.rpt = run.rpt(
            run.backend.open_built(built), readings_tests, run.settings.path_map, run.backend.cycle_times(built)
        )
        if result.has_rpt_blocks:
            for exp_id, exp_uris in (readings_tests or {}).items():
                if exp_id != run.test_id:
                    result.companion_results.append(ProcessResult(test_id=exp_id, files=list(exp_uris), loader=loader))
            return
    if spec is None or not spec.readings_tests:
        result.readings = source.readings_payload(run.test_id, run.extract(run.backend.open_built(built)))
        return
    slices = run.backend.open_built_slices(built, spec.readings_tests, run.settings.path_map)
    owner_slice = slices.get(run.test_id)
    if spec.readings_tests.get(run.test_id) and owner_slice is None:
        raise ProcessingError(f"Test {run.test_id}: none of its raw files matched the built .cellpy file.")
    result.readings = source.readings_payload(run.test_id, run.extract(owner_slice)) if owner_slice is not None else []
    for exp_id, exp_uris in spec.readings_tests.items():
        if exp_id != run.test_id:
            result.companion_results.append(_companion(run, loader, exp_id, exp_uris, slices.get(exp_id)))


def _companion(
    run: _Run, loader: str, exp_id: int, exp_uris: tuple[str, ...], piece: CellLike | None
) -> ProcessResult:
    """One other test in a cell-level file; its failure is its own."""
    comp = ProcessResult(test_id=exp_id, files=list(exp_uris), loader=loader)
    if exp_uris and piece is None:
        comp.error = f"Test {exp_id}: none of its raw files matched the built .cellpy file."
    elif piece is not None:
        readings, error = _attempt(lambda: run.source.readings_payload(exp_id, run.extract(piece)))
        if error is not None:
            comp.error = error
        else:
            comp.readings = readings or []
    return comp


def _post_all(run: _Run) -> None:
    """Post the owner's readings, then each companion's; a failed post is that result's error.

    RPT results go first, also without blocks: that post removes RPT rows that no longer match,
    and a BatBase without ife-bat/batbase#1549 deletes the cell's check-up readings on it.
    """
    result = run.result
    if result.rpt is not None:
        post_rpt = getattr(run.source, "post_rpt", None)
        if post_rpt is None:
            result.error = "This connector cannot store RPT results."
        else:
            result.answer, result.error = _attempt(partial(post_rpt, run.test_id, result.rpt))
        if result.error is not None:
            for comp in result.companion_results:
                if comp.readings:  # taken because no RPT was found, and not posted now
                    comp.error = f"Not posted: the RPT post of test {run.test_id} failed."
        if result.error is not None or result.has_rpt_blocks:
            return
    if result.readings:
        result.answer, result.error = _attempt(partial(run.source.post_readings, run.test_id, result.readings))
    for comp in result.companion_results:
        if comp.error or not comp.readings:
            continue
        comp.answer, comp.error = _attempt(partial(run.source.post_readings, comp.test_id, comp.readings))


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


def _record_target(result: ProcessResult, spec: CellpyTargetSpec, destination: Path) -> None:
    result.cellpy = CellpyWriteInfo(target=spec.target, path=str(destination))


def _record_written(result: ProcessResult, destination: Path) -> None:
    assert result.cellpy is not None, "_record_target runs first"
    result.cellpy = result.cellpy.stamped(destination)
