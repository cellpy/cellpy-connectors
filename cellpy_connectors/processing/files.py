"""Write, load, build, stamp and reopen ``.cellpy`` files.

Default implementations for the cellpy calls a processing pipeline injects:
``cellpy.get`` load / save, the streaming builders (``build_cellpy_file``,
``append_to_cellpy_file``; jepegit/cellpy#1234), stamping metadata into a v9
file's ``meta.json``, and reopening a built file without its raw data.
cellpy is imported lazily.
"""

from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import warnings
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import ModuleType
from typing import Any

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.cellmeta import IDENTITY_META_KEYS
from cellpy_connectors.processing.cellpy_types import CellLike, SupportsSave


def _utc_stamp(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp, UTC).replace(microsecond=0)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def file_stamp(path: Path) -> tuple[int, str]:
    stat = path.stat()
    return stat.st_size, _utc_stamp(stat.st_mtime)


def distribution_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def producer() -> str:
    cellpy_version = distribution_version("cellpy") or "unknown"
    ours = distribution_version("cellpy-connectors") or "unknown"
    return f"cellpy {cellpy_version}; cellpy-connectors {ours}"


@dataclass(frozen=True)
class CellpyWriteInfo:
    """Where a ``.cellpy`` file goes and, once written, what was written.

    ``written`` is ``False`` (and the stamp fields ``None``) until `stamped`
    records the file on disk. `as_dict` is the result's ``cellpy`` JSON.
    """

    target: str
    path: str
    written: bool = False
    size: int | None = None
    mtime: str | None = None
    producer: str | None = None
    file_format: str | None = None

    def stamped(self, destination: Path) -> CellpyWriteInfo:
        """A copy marked written, with ``destination``'s size, mtime and the producer."""
        size, mtime = file_stamp(destination)
        return replace(self, written=True, size=size, mtime=mtime, producer=producer(), file_format="v9")

    def as_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "path": self.path,
            "written": self.written,
            "size": self.size,
            "mtime": self.mtime,
            "producer": self.producer,
            "file_format": self.file_format,
        }


def ensure_inside(target: Path, root: Path) -> Path:
    resolved = target.expanduser().resolve()
    root_resolved = root.expanduser().resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ProcessingError(f"target {resolved} is outside {root_resolved}")
    return resolved


def write_cellpy(cell: object, target: Path, save: Callable[[Any, Path], None]) -> None:
    """Write ``cell`` via a same-folder partial file, then replace ``target``.

    On failure the partial file is removed and an existing target is left as it was.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.parent / f".{target.stem}.{os.getpid()}.partial.cellpy"
    try:
        save(cell, partial)
        os.replace(partial, target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise


def default_save(cell: SupportsSave, path: Path) -> None:
    cell.save(path, overwrite=True)


def default_load(paths: list[Path], loader: str, **get_kwargs: Any) -> CellLike:
    import cellpy

    target = [str(p) for p in paths]
    return cellpy.get(target if len(target) > 1 else target[0], instrument=loader, **get_kwargs)


_NO_DATA_MESSAGES = ("Could not read any data from ",)
_LOADER_NO_DATA = re.compile(r"\w+: no data rows in ")


def is_no_data_error(exc: BaseException) -> bool:
    """True for cellpy's "this raw file has no data rows" error (#108).

    cellpy 2.2 and 2.3 raise a builtin ``OSError`` with one of two messages
    (``cellreader.from_raw`` / ``_continuation_raw``). cellpy 2.4 raises
    ``LoaderError("<loader>: no data rows in <file>")``, the type it uses for
    every loader failure. Match the messages here until cellpy has an exception
    type of its own for this case.
    """
    from cellpy.exceptions import LoaderError

    message = str(exc)
    if isinstance(exc, LoaderError):
        return _LOADER_NO_DATA.match(message) is not None
    if not isinstance(exc, OSError):
        return False
    if message.startswith(_NO_DATA_MESSAGES):
        return True
    return message.startswith("Could not read ") and "Loader returned None" in message


def default_has_rows(path: Path, loader: str) -> bool:
    """False only when cellpy says ``path`` has no data rows; other errors are left to the build.

    The file is loaded without cell metadata, since only its rows matter here, so
    cellpy 2.4's warning about missing metadata is hidden. The build has the metadata.
    """
    import cellpy

    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="No .* given for this cell", category=UserWarning)
            cellpy.get(str(path), instrument=loader)
    except Exception as exc:  # noqa: BLE001 - any other error is the build's to report
        return not is_no_data_error(exc)
    return True


def _streaming() -> ModuleType:
    try:
        from cellpy.readers import streaming
    except ImportError as exc:  # pragma: no cover - depends on the installed cellpy
        raise ProcessingError(
            "Multi-file and cell-level processing need cellpy.readers.streaming "
            "(jepegit/cellpy#1234); install a cellpy that includes it."
        ) from exc
    return streaming


def streaming_chunks() -> bool:
    """True when the installed cellpy's streaming builders take ``chunk_rows`` (jepegit/cellpy#1240)."""
    try:
        from cellpy.readers import streaming
    except ImportError:  # pragma: no cover - depends on the installed cellpy
        return False
    return "chunk_rows" in inspect.signature(streaming.build_cellpy_file).parameters


def default_build(paths: list[Path], loader: str | None, out: Path, mode: str, **get_kwargs: Any) -> None:
    _streaming().build_cellpy_file(
        [str(p) for p in paths], out, mode=mode, overwrite=True, instrument=loader, **get_kwargs
    )


def default_append(existing: Path, paths: list[Path], loader: str, out: Path, **get_kwargs: Any) -> list[str]:
    return _streaming().append_to_cellpy_file(
        existing, [str(p) for p in paths], mode="campaign", out=out, instrument=loader, **get_kwargs
    )


V9_META_JSON = "meta.json"


def stamp_meta_document(
    document: dict[str, Any],
    meta: dict[str, Any],
    *,
    compact_test_ids: set[int] | None = None,
    external_id: str | None = None,
    external_source: str | None = None,
) -> None:
    """Set ``meta`` in a v9 ``meta.json`` document, in place.

    A key is set where the document already has it: the common ``cell``
    block, each test's ``cell`` block, and each test record (``cell_name``
    is per test). Other keys are skipped.

    Identity keys (`IDENTITY_META_KEYS`) are restricted to
    ``compact_test_ids`` when that set is given, so a cell-level create that
    owns only some raws does not overwrite sibling tests' ``uuid`` /
    ``cell_name``. Shared keys still land on every block. ``external_id``
    with ``external_source`` writes ``external_links[external_source]``.
    """
    tests_doc = document.get("tests") or {}
    shared, identity = _split_identity(meta)
    _set_where_present([document.get("cell"), *_test_blocks(_identity_tests(tests_doc, None))], shared)
    _set_where_present(_test_blocks(_identity_tests(tests_doc, compact_test_ids)), identity)
    if external_id is not None and external_source is not None:
        _set_external_link(document, external_source, str(external_id))


def _identity_tests(tests_doc: dict[str, Any], compact_test_ids: set[int] | None) -> list[dict[str, Any]]:
    """The test records whose ``test_id`` (else their key) is one of ``compact_test_ids``; all for ``None``."""
    return [
        test
        for key, test in tests_doc.items()
        if isinstance(test, dict) and (compact_test_ids is None or int(test.get("test_id", key)) in compact_test_ids)
    ]


def _split_identity(meta: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """``meta`` as (shared keys, identity keys: `IDENTITY_META_KEYS`)."""
    shared = {key: value for key, value in meta.items() if key not in IDENTITY_META_KEYS}
    identity = {key: value for key, value in meta.items() if key in IDENTITY_META_KEYS}
    return shared, identity


def _test_blocks(tests: list[dict[str, Any]]) -> list[Any]:
    """Each test's ``cell`` block, then the test records themselves."""
    return [test.get("cell") for test in tests] + list(tests)


def _set_where_present(blocks: list[Any], payload: dict[str, Any]) -> None:
    """Set each key of ``payload`` in every dict block that already has it."""
    for key, value in payload.items():
        for block in blocks:
            if isinstance(block, dict) and key in block:
                block[key] = value


def _set_external_link(document: dict[str, Any], source: str, external_id: str) -> None:
    """``external_links[source]``, replacing an ``external_links`` that is not a dict."""
    links = document.get("external_links")
    if not isinstance(links, dict):
        links = document["external_links"] = {}
    links[source] = {"source_name": source, "external_id": external_id}


def default_stamp(
    path: Path,
    meta: dict[str, Any],
    *,
    compact_test_ids: set[int] | None = None,
    external_id: str | None = None,
    external_source: str | None = None,
) -> None:
    """Set ``meta`` on a streamed v9 ``.cellpy`` in place.

    Only ``meta.json`` is rewritten; the other members are copied byte for
    byte. Reopening with cellpy and saving would replace the stored
    ``cellpy_units`` with the configured defaults, because a v9 load does not
    restore them.
    """

    def stamped(raw: bytes) -> str:
        document = json.loads(raw)
        stamp_meta_document(
            document,
            meta,
            compact_test_ids=compact_test_ids,
            external_id=external_id,
            external_source=external_source,
        )
        return json.dumps(document, indent=2)

    replace_zip_member(path, V9_META_JSON, stamped, tag="meta")


def replace_zip_member(
    path: Path,
    member: str,
    new_content: Callable[[bytes], bytes | str],
    *,
    tag: str,
) -> None:
    """Rewrite ``member`` of the zip at ``path`` from its current bytes, then replace ``path`` atomically.

    ``new_content`` gets the member's bytes and returns its new content. Every
    other member is copied byte for byte with its own ``ZipInfo`` (name, date,
    compression), so a v9 ``.cellpy`` keeps everything else as it was. The
    work goes to ``.<stem>.<tag><suffix>`` beside ``path``. Any failure,
    including a missing ``member`` (`ProcessingError`), leaves ``path`` as it
    was and no temporary file (#72).
    """
    temporary = path.with_name(f".{path.stem}.{tag}{path.suffix}")
    try:
        with zipfile.ZipFile(path) as source:
            if member not in source.namelist():
                raise ProcessingError(f"{path.name} has no {member}; not a v9 .cellpy file?")
            with zipfile.ZipFile(temporary, "w") as target:
                for info in source.infolist():
                    if info.filename == member:
                        target.writestr(info, new_content(source.read(info)))
                        continue
                    with source.open(info) as src, target.open(info, "w", force_zip64=True) as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(temporary, path)  # after closing the source: Windows cannot replace an open file
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def default_open_built(path: Path) -> CellLike:
    """Open a streamed ``.cellpy`` for readings: steps, summary and the last raw row.

    ``checkup_readings`` takes the OCV from the last raw row, so that row is
    read from the last parquet row group; the rest of the raw stays on disk.
    """
    import cellpy
    import pyarrow.parquet as pq
    from cellpy.readers.cellpy_file.format import V9_RAW_PARQUET

    cell = cellpy.get(str(path), load_raw=False)
    columns = list(cell.data.raw.columns)
    with zipfile.ZipFile(path) as archive, archive.open(V9_RAW_PARQUET) as handle:
        parquet = pq.ParquetFile(handle)
        groups = [i for i in range(parquet.metadata.num_row_groups) if parquet.metadata.row_group(i).num_rows]
        if not groups:
            return cell
        table = parquet.read_row_group(groups[-1])
        tail = table.slice(table.num_rows - 1).to_pandas()
    cell.data.raw = tail.reindex(columns=columns)
    return cell
