"""Typer group mounted on ``cellpy connectors`` via ``cellpy.cli_plugins``."""

from __future__ import annotations

import typer

PING_MESSAGE = "cellpy-connectors: ok"

app = typer.Typer(
    name="connectors",
    help="Connector commands.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def _connectors() -> None:
    """Connector commands."""


@app.command()
def ping() -> None:
    """Prove the cellpy CLI plugin hook is alive."""
    typer.echo(PING_MESSAGE)


@app.command()
def configure(name: str) -> None:
    """Store a connector's credentials in the OS keyring.

    Headless runs should set the connector's environment variables instead
    of calling this command. Values typed here are not printed.
    """
    from cellpy_connectors.credentials import store_secret
    from cellpy_connectors.errors import ConnectorError
    from cellpy_connectors.registry import get, names

    _load_builtin_connectors()
    spec = get(name)
    if spec is None:
        known = names()
        if known:
            typer.echo(
                f"Unknown connector {name!r}. Known: {', '.join(known)}",
                err=True,
            )
        else:
            typer.echo(
                f"Unknown connector {name!r}. No connectors are registered.",
                err=True,
            )
        raise typer.Exit(code=1)

    for field in spec.fields:
        value = typer.prompt(field.prompt, hide_input=True)
        try:
            store_secret(field, value)
        except ConnectorError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
    typer.echo(f"Stored credentials for {name} in the OS keyring.")


def _load_builtin_connectors() -> None:
    """Import the shipped connectors so their specs are registered."""
    import cellpy_connectors.batbase  # noqa: F401  (registers "batbase")


# -- batbase ---------------------------------------------------------------

batbase_app = typer.Typer(
    name="batbase",
    help="BatBase connector.",
    no_args_is_help=True,
    add_completion=False,
)
app.add_typer(batbase_app, name="batbase")

_URL_OPTION = typer.Option(
    None,
    "--url",
    help="BatBase host, e.g. https://d1-odin-01.ad.ife.no. Default: $CELLPY_BATBASE_URL or the local dev server.",
)
_ANON_OPTION = typer.Option(False, "--anonymous", help="Skip authentication (local dev server only).")
_SCOPE_OPTION = typer.Option("read", "--scope", help="OAuth2 scope to request.")


def _client(url: str | None, anonymous: bool, scope: str):
    from cellpy_connectors.batbase import BatBaseClient

    return BatBaseClient(url, anonymous=anonymous, scope=scope)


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

    from cellpy_connectors.errors import ConnectorError

    try:
        report = _client(url, anonymous, scope).whoami()
    except ConnectorError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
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

    from cellpy_connectors.errors import ConnectorError

    client = _client(url, anonymous, scope)
    try:
        params = _parse_params(param)
        payload = client.get_all(endpoint, **params) if all_pages else client.get(endpoint, **params)
    except ConnectorError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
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
    """
    import json
    import os
    from pathlib import Path

    from cellpy_connectors.batbase_results import (
        PATH_MAP_ENV_VAR,
        MemoryPolicy,
        parse_cellpy_targets,
        parse_path_map,
        process_test,
        read_targets_text,
    )
    from cellpy_connectors.errors import ConnectorError

    try:
        mapping = parse_path_map(path_map if path_map is not None else os.environ.get(PATH_MAP_ENV_VAR))
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--path-map") from exc
    try:
        memory = MemoryPolicy.from_env()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2) from exc
    try:
        targets = (
            parse_cellpy_targets(read_targets_text(cellpy_targets), test_ids) if cellpy_targets is not None else {}
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--cellpy-targets") from exc
    root = Path(cellpy_root) if cellpy_root else None
    client = _client(url, anonymous, "read" if dry_run else "read write")
    failed = 0
    for test_id in test_ids:
        try:
            result = process_test(
                client,
                test_id,
                source=source,
                path_map=mapping,
                dry_run=dry_run,
                cellpy_target=targets.get(test_id),
                cellpy_root=root,
                memory=memory,
            )
        except ConnectorError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=1) from exc
        for item in (result, *result.companion_results):
            failed += not item.ok
            if as_json:
                typer.echo(json.dumps(item.as_dict(), ensure_ascii=False))
            elif item.ok:
                values = ", ".join(f"{r['name']}={r['value']:.6g} {r['unit']}" for r in item.readings) or "no readings"
                action = "would post" if dry_run else "posted"
                wrote = ""
                if item.cellpy and item.cellpy.get("written"):
                    wrote = f" wrote {item.cellpy['path']}"
                typer.echo(f"test {item.test_id}: {action} {values}{wrote}")
            else:
                typer.echo(f"test {item.test_id}: {item.error}", err=True)
    if failed:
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
    import json
    import os

    from cellpy_connectors.batbase import BatBaseAuthError
    from cellpy_connectors.batbase_results import (
        PATH_MAP_ENV_VAR,
        ProcessingError,
        load_files_map,
        local_path,
        parse_columns,
        parse_cycles,
        parse_files_columns,
        parse_max_rows,
        parse_path_map,
        parse_series,
        primary_cellpy_uri,
        ReadResult,
        read_cellpy,
    )
    from cellpy_connectors.errors import ConnectorError

    files = file or []
    ids = test_ids or []
    modes = sum(bool(item) for item in (files, ids, files_json))
    if modes > 1:
        raise typer.BadParameter("pass only one of TEST_IDS, --file, or --files")
    if modes == 0:
        raise typer.BadParameter("pass TEST_IDS, --file, or --files")
    if what not in {"summary", "steps", "meta"}:
        raise typer.BadParameter("--what must be summary, steps, or meta", param_hint="--what")

    def emit(result) -> None:
        if as_json:
            typer.echo(json.dumps(result.as_dict(), ensure_ascii=False))
        elif result.ok:
            typer.echo(f"{result.what}: {result.rows if result.rows is not None else 'meta'} {result.path}")
        else:
            typer.echo(result.error or "failed", err=True)

    if files_json:
        if series:
            raise typer.BadParameter("use --columns with --files")
        try:
            chosen = parse_files_columns(columns)
            chosen_cycles = parse_cycles(cycles)
            row_cap = None if max_rows is None else parse_max_rows(max_rows)
            targets = load_files_map(files_json)
            # Path map is unused for legacy path-only maps. When raw_uris are
            # present, resolve URIs the same way checkup readings_tests does;
            # basename matching still works without a map.
            mapping: list[tuple[str, str]] = []
            if any(target.raw_uris for target in targets):
                mapping = parse_path_map(
                    path_map if path_map is not None else os.environ.get(PATH_MAP_ENV_VAR)
                )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        failed = 0
        for target in targets:
            result = read_cellpy(
                target.path,
                uri=str(target.path),
                test_id=target.test_id,
                what=what,
                series=None,
                columns=chosen,
                cycles=chosen_cycles,
                retention_ref=retention_ref,
                max_rows=row_cap,
                layout="rows",
                raw_uris=target.raw_uris,
                path_map=mapping,
            )
            failed += not result.ok
            emit(result)
        if failed:
            raise typer.Exit(code=1)
        return

    try:
        chosen_series = parse_series(series, what=what)
        chosen_columns = parse_columns(columns)
        chosen_cycles = parse_cycles(cycles)
        row_cap = parse_max_rows(10000 if max_rows is None else max_rows)
        mapping = parse_path_map(path_map if path_map is not None else os.environ.get(PATH_MAP_ENV_VAR))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    failed = 0
    if files:
        for uri in files:
            try:
                path = local_path(uri, mapping)
            except ProcessingError as exc:
                result = ReadResult(ok=False, error=f"{type(exc).__name__}: {exc}", uri=uri, what=what)
                failed += 1
                emit(result)
                continue
            result = read_cellpy(
                path,
                uri=uri,
                test_id=None,
                what=what,
                series=chosen_series,
                columns=chosen_columns,
                cycles=chosen_cycles,
                retention_ref=retention_ref,
                max_rows=row_cap,
            )
            failed += not result.ok
            emit(result)
    else:
        client = _client(url, anonymous, "read")
        for test_id in ids:
            try:
                row = client.get(f"test-experiment/{test_id}")
            except BatBaseAuthError as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
            except ConnectorError as exc:
                typer.echo(str(exc), err=True)
                raise typer.Exit(code=1) from exc
            uri = primary_cellpy_uri(row)
            if not uri:
                result = ReadResult(
                    ok=False,
                    error=f"test {test_id} has no cellpy file in BatBase",
                    test_id=test_id,
                    what=what,
                )
                failed += 1
                emit(result)
                continue
            try:
                path = local_path(uri, mapping)
            except ProcessingError as exc:
                result = ReadResult(
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}",
                    test_id=test_id,
                    uri=uri,
                    what=what,
                )
                failed += 1
                emit(result)
                continue
            result = read_cellpy(
                path,
                uri=uri,
                test_id=test_id,
                what=what,
                series=chosen_series,
                columns=chosen_columns,
                cycles=chosen_cycles,
                retention_ref=retention_ref,
                max_rows=row_cap,
            )
            failed += not result.ok
            emit(result)
    if failed:
        raise typer.Exit(code=1)
