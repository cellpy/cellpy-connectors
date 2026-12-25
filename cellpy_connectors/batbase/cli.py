"""``cellpy connectors batbase …``: the BatBase connector's commands.

Mounted by `cellpy_connectors.cli.build_app` through BatBase's
``ConnectorSpec.cli`` (registered via the ``cellpy_connectors.connectors``
entry point). Output is parsed by BatBase's worker: keep it stable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import typer

from cellpy_connectors.batbase.cli_common import fail_on, path_map_option

if TYPE_CHECKING:  # pragma: no cover
    from cellpy_connectors.batbase.client import BatBaseClient
    from cellpy_connectors.processing.backend import DefaultCellpyBackend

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

    with fail_on():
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
    with fail_on():
        params = _parse_params(param)
        payload = client.get_all(endpoint, **params) if all_pages else client.get(endpoint, **params)
    typer.echo(json.dumps(payload, indent=2, ensure_ascii=False))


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
    rpt_recipes: str | None = typer.Option(
        None,
        "--rpt-recipes",
        help=(
            "JSON file {test_id: [cellpy RPT recipe]}. Those tests post RPT blocks with the cell's age "
            "to rpt-result/bulk instead of check-up readings (ife-bat/batbase#1514). "
            "Without an RPT in the data the check-up readings are posted as usual."
        ),
    ),
    counter_resets: str | None = typer.Option(
        None,
        "--counter-resets",
        help=(
            'JSON file {raw file uri: [{"step": 269, "visit": "each", "columns": ["discharge"]}]}. Restarts the '
            "capacity counter at those steps, where the tester did not (cellpy >= 2.3.0; not with append)."
        ),
    ),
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
    from cellpy_connectors.batbase.cli_process import plan_process, run_process

    plan = plan_process(
        test_ids,
        source=source,
        path_map=path_map,
        dry_run=dry_run,
        reading_names=reading_names,
        cycle_policy=cycle_policy,
        rate_tolerance=rate_tolerance,
        balance_tolerance=balance_tolerance,
        cellpy_targets=cellpy_targets,
        cellpy_root=cellpy_root,
        as_json=as_json,
        rpt_recipes=rpt_recipes,
        counter_resets=counter_resets,
    )
    if run_process(plan, _client(url, anonymous, plan.scope), _backend()):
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
    from cellpy_connectors.batbase.cli_extract import echo_readings, plan_extract, run_extract

    plan = plan_extract(
        file,
        instrument=instrument,
        reading_names=reading_names,
        cycle_policy=cycle_policy,
        rate_tolerance=rate_tolerance,
        balance_tolerance=balance_tolerance,
        path_map=path_map,
    )
    echo_readings(plan.path, run_extract(plan), as_json=as_json)


@batbase_app.command("peek")
def batbase_peek(
    file: str = typer.Argument(..., help="Local `.cellpy` path (v9 zip)."),
    as_json: bool = typer.Option(True, "--json/--no-json", help="Print JSON (default)."),
) -> None:
    """Print a cheap v9 manifest (frame schemas, row counts, member sizes). Writes nothing.

    Needs a cellpy with ``peek`` (jepegit/cellpy#1294). Older cellpy exits 1
    with a clear error. No BatBase token.
    """
    import json
    from pathlib import Path

    from cellpy_connectors.batbase import cli_read

    payload = cli_read.peek_manifest(Path(file))
    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False))
    elif payload.get("ok"):
        frames = ",".join(payload.get("frames") or [])
        typer.echo(f"v{payload.get('cellpy_file_version')}: {frames} cycles={payload.get('cycle_count')}")
    else:
        typer.echo(payload.get("error") or "failed", err=True)
    if not payload.get("ok"):
        raise typer.Exit(code=1)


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
    from cellpy_connectors.batbase import cli_read

    files, ids = file or [], test_ids or []
    cli_read.check_read_mode(ids, files, files_json, what, series)
    if files_json:
        failed = cli_read.read_files_map(files_json, what, columns, cycles, retention_ref, max_rows, path_map, as_json)
    else:
        request = cli_read.read_request(what, series, columns, cycles, retention_ref, max_rows)
        mapping = path_map_option(path_map)
        inputs = (
            cli_read.file_inputs(files, mapping)
            if files
            else cli_read.test_id_inputs(ids, mapping, lambda: _client(url, anonymous, "read"))
        )
        failed = cli_read.read_inputs(inputs, request, cli_read.emitter(as_json))
    if failed:
        raise typer.Exit(code=1)


@batbase_app.command("serve-reads")
def batbase_serve_reads(
    listen_on: str = typer.Option(
        ...,
        "--listen",
        help="unix:/run/batbase/cellpy-read.sock or 127.0.0.1:PORT (loopback only).",
    ),
    max_steps_mib: int = typer.Option(256, "--max-steps-mib", help="Refuse steps of a larger file (0 = no limit)."),
    max_rss_mib: int = typer.Option(
        2048, "--max-rss-mib", help="Drop the cache, then stop, above this memory (0 = no limit)."
    ),
    cache_entries: int = typer.Option(16, "--cache-entries", help="Loaded files kept in memory (0 = none)."),
    socket_mode: str = typer.Option("660", "--socket-mode", help="Octal permissions of the Unix socket."),
    ping: bool = typer.Option(False, "--ping", help="Ask a running service for its state and exit."),
) -> None:
    """Answer BatBase's `read --files` questions from a process that stays running (#123)."""
    import json
    import logging

    from cellpy_connectors.batbase import read_service

    try:
        address = read_service.parse_address(listen_on)
        mode = int(socket_mode, 8)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if ping:
        try:
            answer = read_service.ask(address, {"ping": True})
        except OSError as exc:
            typer.echo(f"no read service at {address}: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(json.dumps(answer))
        return
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    import cellpy  # noqa: F401 - import once, before the first request

    limits = read_service.ServiceLimits(max_steps_mib, max_rss_mib, cache_entries)
    service = read_service.ReadService(limits)
    try:
        sock = read_service.listen(address, socket_mode=mode)
    except (OSError, ValueError) as exc:
        typer.echo(f"cannot listen on {address}: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"cellpy read service on {address}", err=True)
    with sock:
        read_service.serve(sock, service)
    # Stopped for memory: a non-zero exit so systemd (Restart=always) starts a fresh process.
    raise typer.Exit(code=75)
