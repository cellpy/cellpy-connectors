"""``cellpy connectors batbase read``: the inputs, the request and the output (#71).

CLI internals, not API. `check_read_mode` and `read_request` hold the usage
errors (exit 2). The inputs come from ``--file`` (`file_inputs`), test ids
(`test_id_inputs`, one GET per test) or a ``--files`` map (`read_files_map`,
BatBase's worker shape). `emitter` prints each result.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import typer

from cellpy_connectors.batbase.cli_common import fail_on, path_map_option

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.processing import BatBaseApi
    from cellpy_connectors.processing.read import ReadRequest, ReadResult


def check_read_mode(test_ids: list[int], files: list[str], files_json: str | None, what: str, series: str | None) -> None:
    """Exactly one input kind, a known ``--what``, and no ``--series`` with ``--files``."""
    modes = sum(bool(item) for item in (files, test_ids, files_json))
    if modes > 1:
        raise typer.BadParameter("pass only one of TEST_IDS, --file, or --files")
    if modes == 0:
        raise typer.BadParameter("pass TEST_IDS, --file, or --files")
    if what not in {"summary", "steps", "meta"}:
        raise typer.BadParameter("--what must be summary, steps, or meta", param_hint="--what")
    if files_json and series:
        raise typer.BadParameter("use --columns with --files")


def read_request(
    what: str,
    series: str | None,
    columns: str | None,
    cycles: str | None,
    retention_ref: int | None,
    max_rows: int | None,
) -> ReadRequest:
    """The `ReadRequest` for ``--file`` / test ids (at most 10000 rows by default); a bad option exits 2."""
    from cellpy_connectors.processing.read import ReadRequest
    from cellpy_connectors.processing.read_options import (
        parse_columns,
        parse_cycle_values,
        parse_cycles,
        parse_max_rows,
        parse_series,
    )

    try:
        return ReadRequest(
            what=what,
            series=parse_series(series, what=what),
            columns=parse_columns(columns),
            cycles=parse_cycles(cycles),
            cycle_values=parse_cycle_values(cycles),
            retention_ref=retention_ref,
            max_rows=parse_max_rows(10000 if max_rows is None else max_rows),
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


class ReadSource(NamedTuple):
    """One ``read`` input: a local path, or why there is none."""

    uri: str | None
    test_id: int | None
    path: Path | None = None
    error: str | None = None


def file_inputs(files: list[str], mapping: list[tuple[str, str]]) -> Iterator[ReadSource]:
    """``--file`` URIs or paths, mapped to local paths."""
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.paths import local_path

    for uri in files:
        try:
            yield ReadSource(uri, None, path=local_path(uri, mapping))
        except ProcessingError as exc:
            yield ReadSource(uri, None, error=f"{type(exc).__name__}: {exc}")


def test_id_inputs(
    ids: list[int], mapping: list[tuple[str, str]], client: Callable[[], BatBaseApi]
) -> Iterator[ReadSource]:
    """Each test's primary ``.cellpy`` file from BatBase; an API error stops the command (exit 1).

    ``client`` makes the client when the first test is read.
    """
    from cellpy_connectors.batbase.formats import primary_cellpy_uri
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.paths import local_path

    api = client()
    for test_id in ids:
        with fail_on():  # includes BatBaseAuthError
            row = api.get(f"test-experiment/{test_id}")
        test_uri = primary_cellpy_uri(row)
        if not test_uri:
            yield ReadSource(None, test_id, error=f"test {test_id} has no cellpy file in BatBase")
            continue
        try:
            yield ReadSource(test_uri, test_id, path=local_path(test_uri, mapping))
        except ProcessingError as exc:
            yield ReadSource(test_uri, test_id, error=f"{type(exc).__name__}: {exc}")


def read_inputs(inputs: Iterable[ReadSource], request: ReadRequest, emit: Callable[[ReadResult], None]) -> int:
    """Read and print each input; returns how many failed."""
    from cellpy_connectors.processing.read import ReadInput, ReadResult, read_cellpy

    failed = 0
    for item in inputs:
        if item.path is None:
            result = ReadResult(ok=False, error=item.error, test_id=item.test_id, uri=item.uri, what=request.what)
        else:
            result = read_cellpy(ReadInput(item.path, item.uri or str(item.path), item.test_id), request)
        failed += not result.ok
        emit(result)
    return failed


def emitter(
    as_json: bool, to_json: Callable[[ReadResult], dict[str, Any]] | None = None
) -> Callable[[ReadResult], None]:
    """How ``read`` prints one result: a JSON line (``to_json``, default ``as_dict``), or a short line."""
    import json

    def emit(result: ReadResult) -> None:
        if as_json:
            typer.echo(json.dumps(to_json(result) if to_json else result.as_dict(), ensure_ascii=False))
        elif result.ok:
            typer.echo(f"{result.what}: {result.rows if result.rows is not None else 'meta'} {result.path}")
        else:
            typer.echo(result.error or "failed", err=True)

    return emit


def peek_manifest(path: Path) -> dict[str, Any]:
    """Cheap v9 manifest via ``cellpy.peek`` when available; else a clear error dict."""
    import cellpy

    if not hasattr(cellpy, "peek"):
        return {
            "ok": False,
            "error": "cellpy.peek is not available; upgrade cellpy (jepegit/cellpy#1294).",
            "path": str(path),
        }
    if not path.exists():
        return {"ok": False, "error": f"FileNotFoundError: {path} not found", "path": str(path)}
    try:
        manifest = cellpy.peek(path)
    except Exception as exc:  # noqa: BLE001 - reported to the caller
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "path": str(path)}
    payload = {
        "ok": True,
        "path": getattr(manifest, "path", str(path)),
        "cellpy_file_version": getattr(manifest, "cellpy_file_version", None),
        "frames": list(getattr(manifest, "frames", ()) or ()),
        "columns": {key: list(value) for key, value in (getattr(manifest, "columns", None) or {}).items()},
        "num_rows": dict(getattr(manifest, "num_rows", None) or {}),
        "member_sizes": dict(getattr(manifest, "member_sizes", None) or {}),
        "cycle_count": getattr(manifest, "cycle_count", None),
        "raw_data_files": getattr(manifest, "raw_data_files", None),
        "cell": dict(getattr(manifest, "cell", None) or {}),
        "tests": dict(getattr(manifest, "tests", None) or {}),
    }
    return payload


def files_read_request(
    what: str,
    columns: str | None,
    cycles: str | None,
    retention_ref: int | None,
    max_rows: int | None,
    path_map: list[tuple[str, str]],
) -> ReadRequest:
    """The `ReadRequest` of ``read --files`` and of the read service (#123); a bad option raises ValueError."""
    from cellpy_connectors.processing.read import ReadRequest
    from cellpy_connectors.processing.read_options import (
        parse_cycle_values,
        parse_cycles,
        parse_files_columns,
        parse_max_rows,
    )

    return ReadRequest(
        what=what,
        columns=parse_files_columns(columns),
        cycles=parse_cycles(cycles),
        cycle_values=parse_cycle_values(cycles),
        retention_ref=retention_ref,
        max_rows=None if max_rows is None else parse_max_rows(max_rows),
        path_map=path_map,
    )


def read_files_map(
    files_json: str,
    what: str,
    columns: str | None,
    cycles: str | None,
    retention_ref: int | None,
    max_rows: int | None,
    path_map: str | None,
    as_json: bool,
) -> int:
    """``read --files``: BatBase's worker shape (row-oriented JSON, no API call). Returns the failures."""
    from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json
    from cellpy_connectors.batbase.worker_input import load_files_map
    from cellpy_connectors.processing.read import ReadInput, read_cellpy

    try:
        targets = load_files_map(files_json)
        # Path map is unused for legacy path-only maps. When raw_uris are present,
        # resolve URIs the same way checkup readings_tests does; basename matching
        # still works without a map.
        mapping = path_map_option(path_map) if any(target.raw_uris for target in targets) else []
        request = files_read_request(what, columns, cycles, retention_ref, max_rows, mapping)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    emit = emitter(as_json, to_json=files_row_json)
    layout = FilesRowsLayout()
    failed = 0
    for target in targets:
        item = ReadInput(target.path, str(target.path), target.test_id, target.raw_uris)
        result = read_cellpy(item, request, layout=layout)
        failed += not result.ok
        emit(result)
    return failed
