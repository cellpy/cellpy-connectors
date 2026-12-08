"""``cellpy connectors batbase …``: the BatBase connector's commands.

Mounted by `cellpy_connectors.cli.build_app` through BatBase's
``ConnectorSpec.cli`` (registered via the ``cellpy_connectors.connectors``
entry point). Output is parsed by BatBase's worker: keep it stable.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import typer

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.client import BatBaseClient
    from cellpy_connectors.processing.backend import DefaultCellpyBackend
    from cellpy_connectors.processing.read import ReadResult
    from cellpy_connectors.processing.readings import ReadingOptions

batbase_app = typer.Typer(
    name="batbase",
    help="BatBase connector.",
    no_args_is_help=True,
    add_completion=False,
    # Plain text: BatBase parses CLI stdout/stderr (see cli.py).
    rich_markup_mode=None,
)


def build_app() -> typer.Typer:
    """The ``cellpy connectors batbase`` sub-app (``ConnectorSpec.cli`` for BatBase)."""
    return batbase_app

_URL_OPTION = typer.Option(
    None,
    "--url",
    help="BatBase host, e.g. https://d1-odin-01.ad.ife.no. Default: $CELLPY_BATBASE_URL or the local dev server.",
)
_ANON_OPTION = typer.Option(False, "--anonymous", help="Skip authentication (local dev server only).")
_SCOPE_OPTION = typer.Option("read", "--scope", help="OAuth2 scope to request.")


def _client(url: str | None, anonymous: bool, scope: str) -> BatBaseClient:
    from cellpy_connectors.batbase.client import BatBaseClient

    return BatBaseClient(url, anonymous=anonymous, scope=scope)


@contextmanager
def _fail_on(*errors: type[Exception]) -> Iterator[None]:
    """Report one of ``errors`` (default `ConnectorError`) on stderr and exit 1."""
    from cellpy_connectors.errors import ConnectorError

    caught = errors or (ConnectorError,)
    try:
        yield
    except caught as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc


def _path_map(option: str | None, *, hint: str | None = None) -> list[tuple[str, str]]:
    """``--path-map``, else ``$CELLPY_BATBASE_PATH_MAP``, parsed; a bad map is a usage error."""
    from cellpy_connectors.batbase.settings import BatBaseSettings

    try:
        return BatBaseSettings.from_env().path_map(option)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint=hint) from exc


def _backend() -> DefaultCellpyBackend:
    """The cellpy calls for ``process``; tests replace this, like `_client`."""
    from cellpy_connectors.processing.backend import DefaultCellpyBackend

    return DefaultCellpyBackend()


def _parse_params(items: list[str] | None) -> dict[str, str]:
    params: dict[str, str] = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise typer.BadParameter(f"expected key=value, got {item!r}", param_hint="--param")
        params[key] = value
    return params


@batbase_app.command("check")
def batbase_check(
    url: str | None = _URL_OPTION,
    anonymous: bool = _ANON_OPTION,
    scope: str = _SCOPE_OPTION,
) -> None:
    """Fetch a token and GET /api/ to prove the connection works."""
    import json

    with _fail_on():
        report = _client(url, anonymous, scope).whoami()
    typer.echo(json.dumps(report, indent=2))


@batbase_app.command("get")
def batbase_get(
    endpoint: str = typer.Argument(..., help="Resource under /api/, e.g. test-cellpy-tag or project/12."),
    param: list[str] | None = typer.Option(None, "--param", "-p", help="Query parameter key=value (repeatable)."),
    all_pages: bool = typer.Option(False, "--all", help="Follow DRF pagination and print every row."),
    url: str | None = _URL_OPTION,
    anonymous: bool = _ANON_OPTION,
    scope: str = _SCOPE_OPTION,
) -> None:
    """GET an endpoint and print the JSON. Use `get ''` for the API index."""
    import json

    client = _client(url, anonymous, scope)
    with _fail_on():
        params = _parse_params(param)
        payload = client.get_all(endpoint, **params) if all_pages else client.get(endpoint, **params)
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


def _reading_options_from_cli(
    env: ReadingOptions,
    cycle_policy: str | None,
    rate_tolerance: float | None,
    balance_tolerance: float | None,
) -> ReadingOptions:
    """Merge CLI reading knobs over the environment's (``env``, `ReadingOptions`); CLI wins when set."""
    from cellpy_connectors.processing.readings import ReadingOptions

    return ReadingOptions(
        cycle_policy=cycle_policy if cycle_policy is not None else env.cycle_policy,
        rate_tolerance=rate_tolerance if rate_tolerance is not None else env.rate_tolerance,
        balance_tolerance=(
            balance_tolerance if balance_tolerance is not None else env.balance_tolerance
        ),
    )


@batbase_app.command("process")
def batbase_process(
    test_ids: list[int] = typer.Argument(..., help="BatBase test ids (the `id` of /api/test-experiment/)."),
    source: str = typer.Option("cellpy-checkup", "--source", help="Stored with each reading; same source = update."),
    path_map: str | None = typer.Option(
        None,
        "--path-map",
        help="URI prefix to local folder, e.g. 'smb://share/raw=/data/raw'. Default: $CELLPY_BATBASE_PATH_MAP.",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Load and extract, do not post or write."),
    reading_names: str | None = typer.Option(
        None,
        "--reading-names",
        help=(
            "BatBase JSON file {test_id: [rules]}, inline JSON object, or comma-separated "
            "rated names (capacity_3c4,capacity_c4). Uses cellpy rates= / cycle pick."
        ),
    ),
    cycle_policy: str | None = typer.Option(
        None,
        "--cycle-policy",
        help="checkup_readings cycle_policy (complete|balanced). Default: $CELLPY_CONNECTORS_CYCLE_POLICY or cellpy default.",
    ),
    rate_tolerance: float | None = typer.Option(
        None,
        "--rate-tolerance",
        help="Absolute C-rate slack for rate matching. Default: $CELLPY_CONNECTORS_RATE_TOLERANCE or cellpy default.",
    ),
    balance_tolerance: float | None = typer.Option(
        None,
        "--balance-tolerance",
        help="For cycle_policy=balanced. Default: $CELLPY_CONNECTORS_BALANCE_TOLERANCE or cellpy default.",
    ),
    cellpy_targets: str | None = typer.Option(
        None,
        "--cellpy-targets",
        help="JSON file mapping test id to a .cellpy path (or - for stdin). Ids without an entry are unchanged.",
    ),
    cellpy_root: str | None = typer.Option(
        None,
        "--cellpy-root",
        help="Refuse targets that resolve outside this directory.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Print one JSON object per test."),
    url: str | None = _URL_OPTION,
    anonymous: bool = _ANON_OPTION,
) -> None:
    """Load tests' raw files with cellpy and post check-up readings to BatBase.

    Big raw files: CELLPY_CONNECTORS_STREAM_MIN_MIB (default 256) streams a single file at or above it;
    CELLPY_CONNECTORS_ISOLATE_MIN_MIB (default off) builds in a child process; CELLPY_CONNECTORS_RSS_FACTOR
    (default 12) scales estimated_peak_rss_mib. 'off' disables a threshold. pec_csv only:
    CELLPY_CONNECTORS_CHUNK_MIN_MIB (default 256) reads a file at or above it CELLPY_CONNECTORS_CHUNK_ROWS
    (default 200000) rows at a time; CELLPY_CONNECTORS_PASSTHROUGH_COLUMNS (default all; 'none' = core
    columns only, or a comma list) picks the extra raw columns kept.

    Reading knobs: --reading-names / CELLPY_CONNECTORS_CYCLE_POLICY /
    CELLPY_CONNECTORS_RATE_TOLERANCE / CELLPY_CONNECTORS_BALANCE_TOLERANCE.
    """
    import json

    from cellpy_connectors.batbase.formats import parse_cellpy_targets, read_targets_text
    from cellpy_connectors.batbase.processing import BatBaseProcessingSource, reading_extract
    from cellpy_connectors.batbase.reading_names import load_reading_names_arg
    from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
    from cellpy_connectors.processing.readings import ReadingNamesError
    from cellpy_connectors.processing.settings import ProcessingSettings

    mapping = _path_map(path_map, hint="--path-map")
    try:
        processing = ProcessingSettings.from_env()
        options = _reading_options_from_cli(processing.reading, cycle_policy, rate_tolerance, balance_tolerance)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    names_arg = None
    if reading_names is not None:
        try:
            names_arg = load_reading_names_arg(reading_names)
        except ReadingNamesError as exc:
            raise typer.BadParameter(str(exc), param_hint="--reading-names") from exc
    try:
        targets = (
            parse_cellpy_targets(read_targets_text(cellpy_targets), test_ids) if cellpy_targets is not None else {}
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--cellpy-targets") from exc
    root = Path(cellpy_root) if cellpy_root else None
    client = _client(url, anonymous, "read" if dry_run else "read write")
    batbase = BatBaseProcessingSource(client, label=source)
    backend = _backend()
    settings = ProcessSettings(
        path_map=mapping,
        dry_run=dry_run,
        cellpy_root=root,
        memory=processing.memory,
        reading=options,
        soc=processing.soc,
    )
    failed = 0
    for test_id in test_ids:
        with _fail_on():
            result = process_test(
                batbase,
                backend,
                test_id,
                target=targets.get(test_id),
                extract=reading_extract(names_arg, test_id, options),
                settings=settings,
            )
        for item in (result, *result.companion_results):
            failed += not item.ok
            if as_json:
                typer.echo(json.dumps(item.as_dict(), ensure_ascii=False))
            elif item.ok:
                values = ", ".join(f"{r['name']}={r['value']:.6g} {r['unit']}" for r in item.readings) or "no readings"
                action = "would post" if dry_run else "posted"
                wrote = ""
                if item.cellpy and item.cellpy.written:
                    wrote = f" wrote {item.cellpy.path}"
                typer.echo(f"test {item.test_id}: {action} {values}{wrote}")
            else:
                typer.echo(f"test {item.test_id}: {item.error}", err=True)
    if failed:
        raise typer.Exit(code=1)


@batbase_app.command("extract")
def batbase_extract(
    file: str = typer.Option(..., "--file", help="Local `.cellpy` or raw path/URI to extract readings from."),
    instrument: str | None = typer.Option(
        None,
        "--instrument",
        help="cellpy loader for a raw file (e.g. pec_csv). Ignored for `.cellpy`.",
    ),
    reading_names: str | None = typer.Option(
        None,
        "--reading-names",
        help="JSON file/object of rules, or comma-separated rated names (capacity_3c4,capacity_c4).",
    ),
    cycle_policy: str | None = typer.Option(None, "--cycle-policy", help="complete|balanced."),
    rate_tolerance: float | None = typer.Option(None, "--rate-tolerance", help="Absolute C-rate slack."),
    balance_tolerance: float | None = typer.Option(None, "--balance-tolerance", help="For balanced policy."),
    path_map: str | None = typer.Option(
        None,
        "--path-map",
        help="URI prefix to local folder. Default: $CELLPY_BATBASE_PATH_MAP.",
    ),
    as_json: bool = typer.Option(True, "--json/--no-json", help="Print readings as JSON (default)."),
) -> None:
    """Extract check-up readings from one file without posting to BatBase.

    Opens a v9 ``.cellpy`` with ``load_raw=False`` plus the last raw row (same
    bounded-memory path as process). Posts nothing. For explorer dry-runs and tests.
    """
    import json

    from cellpy_connectors.batbase.reading_names import load_reading_names_arg
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.files import default_open_built
    from cellpy_connectors.processing.paths import local_path
    from cellpy_connectors.processing.readings import ReadingNamesError, extract_checkup_readings
    from cellpy_connectors.processing.settings import reading_options_from_env

    mapping = _path_map(path_map)
    try:
        path = local_path(file, mapping)
        options = _reading_options_from_cli(reading_options_from_env(), cycle_policy, rate_tolerance, balance_tolerance)
        names_arg = load_reading_names_arg(reading_names) if reading_names is not None else None
    except (ValueError, ReadingNamesError, ProcessingError) as exc:
        raise typer.BadParameter(str(exc)) from exc

    if not path.exists():
        typer.echo(f"file not found: {path}", err=True)
        raise typer.Exit(code=2)

    rules, names = (None, None)
    if names_arg is not None and names_arg.names is not None:
        names = names_arg.names
    elif names_arg is not None:
        # File-only extract: a one-test map's rules, else test 0's.
        rules = names_arg.single_test_rules()
        if rules is None:
            typer.echo(
                "reading-names JSON has several test ids; pass a one-test map or a name list",
                err=True,
            )
            raise typer.Exit(code=2)

    is_cellpy = path.suffix.lower() == ".cellpy" or path.name.endswith(".cellpy")
    if not is_cellpy and not instrument:
        typer.echo("--instrument is required for raw files", err=True)
        raise typer.Exit(code=2)

    try:
        if is_cellpy:
            cell = default_open_built(path)
        else:
            import cellpy

            cell = cellpy.get(str(path), instrument=instrument)
        readings = extract_checkup_readings(cell, rules=rules, names=names, options=options)
    except ReadingNamesError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # CLI surface: report any failure, exit 1
        typer.echo(f"{type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    payload = [
        {"name": r.name, "value": r.value, "unit": r.unit, "cycle": getattr(r, "cycle", None), "note": getattr(r, "note", "")}
        for r in readings
    ]
    if as_json:
        typer.echo(json.dumps({"ok": True, "path": str(path), "readings": payload}, ensure_ascii=False))
    else:
        for item in payload:
            cycle = f" cycle {item['cycle']}" if item.get("cycle") is not None else ""
            typer.echo(f"{item['name']}={item['value']:.6g} {item['unit']}{cycle}")


@batbase_app.command("read")
def batbase_read(
    test_ids: list[int] | None = typer.Argument(None, help="BatBase test ids. Omit when using --file or --files."),
    file: list[str] | None = typer.Option(None, "--file", help="`.cellpy` URI or path. Repeatable. No API call."),
    files_json: str | None = typer.Option(
        None,
        "--files",
        help="JSON file of test id to a local .cellpy path. No API call. Row-oriented JSON.",
    ),
    what: str = typer.Option(..., "--what", help="summary, steps, or meta."),
    series: str | None = typer.Option(None, "--series", help="Summary series, comma-separated. cycle is always included."),
    columns: str | None = typer.Option(
        None,
        "--columns",
        help="With --files, vocabulary or cellpy columns. Otherwise cellpy columns passed through.",
    ),
    cycles: str | None = typer.Option(None, "--cycles", help="Cycle filter, e.g. 1-10,20,50-."),
    retention_ref: int | None = typer.Option(None, "--retention-ref", help="Cycle used as 100% capacity. Default: first cycle with discharge capacity."),
    max_rows: int | None = typer.Option(
        None,
        "--max-rows",
        help="Drop rows beyond this and set truncated. Default 10000 for --file and test ids.",
    ),
    path_map: str | None = typer.Option(
        None,
        "--path-map",
        help="URI prefix to local folder. Default: $CELLPY_BATBASE_PATH_MAP.",
    ),
    as_json: bool = typer.Option(True, "--json/--no-json", help="Print one JSON object per input."),
    url: str | None = _URL_OPTION,
    anonymous: bool = _ANON_OPTION,
) -> None:
    """Print summary, steps, or metadata from `.cellpy` files. Writes nothing."""
    from cellpy_connectors.processing.read import ReadInput, ReadRequest, ReadResult, read_cellpy
    from cellpy_connectors.processing.read_options import parse_columns, parse_cycles, parse_max_rows, parse_series

    files = file or []
    ids = test_ids or []
    modes = sum(bool(item) for item in (files, ids, files_json))
    if modes > 1:
        raise typer.BadParameter("pass only one of TEST_IDS, --file, or --files")
    if modes == 0:
        raise typer.BadParameter("pass TEST_IDS, --file, or --files")
    if what not in {"summary", "steps", "meta"}:
        raise typer.BadParameter("--what must be summary, steps, or meta", param_hint="--what")
    emit = _emitter(as_json)

    if files_json:
        if series:
            raise typer.BadParameter("use --columns with --files")
        failed = _read_files_map(files_json, what, columns, cycles, retention_ref, max_rows, path_map, as_json)
    else:
        try:
            request = ReadRequest(
                what=what,
                series=parse_series(series, what=what),
                columns=parse_columns(columns),
                cycles=parse_cycles(cycles),
                retention_ref=retention_ref,
                max_rows=parse_max_rows(10000 if max_rows is None else max_rows),
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        mapping = _path_map(path_map)
        inputs = _file_inputs(files, mapping) if files else _test_inputs(ids, mapping, url, anonymous)
        failed = 0
        for item in inputs:
            if item.path is None:
                result = ReadResult(ok=False, error=item.error, test_id=item.test_id, uri=item.uri, what=what)
            else:
                result = read_cellpy(ReadInput(item.path, item.uri or str(item.path), item.test_id), request)
            failed += not result.ok
            emit(result)
    if failed:
        raise typer.Exit(code=1)


def _emitter(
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


class _ReadInput(NamedTuple):
    """One ``read`` input: a local path, or why there is none."""

    uri: str | None
    test_id: int | None
    path: Path | None = None
    error: str | None = None


def _file_inputs(files: list[str], mapping: list[tuple[str, str]]) -> Iterator[_ReadInput]:
    """``--file`` URIs or paths, mapped to local paths."""
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.paths import local_path

    for uri in files:
        try:
            yield _ReadInput(uri, None, path=local_path(uri, mapping))
        except ProcessingError as exc:
            yield _ReadInput(uri, None, error=f"{type(exc).__name__}: {exc}")


def _test_inputs(ids: list[int], mapping: list[tuple[str, str]], url: str | None, anonymous: bool) -> Iterator[_ReadInput]:
    """Each test's primary ``.cellpy`` file from BatBase; an API error stops the command (exit 1)."""
    from cellpy_connectors.batbase.formats import primary_cellpy_uri
    from cellpy_connectors.errors import ProcessingError
    from cellpy_connectors.processing.paths import local_path

    client = _client(url, anonymous, "read")
    for test_id in ids:
        with _fail_on():  # includes BatBaseAuthError
            row = client.get(f"test-experiment/{test_id}")
        test_uri = primary_cellpy_uri(row)
        if not test_uri:
            yield _ReadInput(None, test_id, error=f"test {test_id} has no cellpy file in BatBase")
            continue
        try:
            yield _ReadInput(test_uri, test_id, path=local_path(test_uri, mapping))
        except ProcessingError as exc:
            yield _ReadInput(test_uri, test_id, error=f"{type(exc).__name__}: {exc}")


def _read_files_map(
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
    from cellpy_connectors.batbase.formats import FilesRowsLayout, files_row_json, load_files_map
    from cellpy_connectors.processing.read import ReadInput, ReadRequest, read_cellpy
    from cellpy_connectors.processing.read_options import parse_cycles, parse_files_columns, parse_max_rows

    try:
        chosen = parse_files_columns(columns)
        chosen_cycles = parse_cycles(cycles)
        row_cap = None if max_rows is None else parse_max_rows(max_rows)
        targets = load_files_map(files_json)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    # Path map is unused for legacy path-only maps. When raw_uris are present,
    # resolve URIs the same way checkup readings_tests does; basename matching
    # still works without a map.
    mapping = _path_map(path_map) if any(target.raw_uris for target in targets) else []
    request = ReadRequest(
        what=what, columns=chosen, cycles=chosen_cycles, retention_ref=retention_ref, max_rows=row_cap, path_map=mapping
    )
    emit = _emitter(as_json, to_json=files_row_json)
    layout = FilesRowsLayout()
    failed = 0
    for target in targets:
        item = ReadInput(target.path, str(target.path), target.test_id, target.raw_uris)
        result = read_cellpy(item, request, layout=layout)
        failed += not result.ok
        emit(result)
    return failed
