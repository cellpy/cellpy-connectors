"""Offline tests for processing BatBase tests and posting readings. No network, no cellpy."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cellpy_connectors import cli
from cellpy_connectors.batbase import BatBaseAuthError
from cellpy_connectors.batbase import cli as batbase_cli
from cellpy_connectors.batbase.formats import parse_cellpy_targets, raw_files, readings_payload
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.paths import local_path, parse_path_map
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test
from cellpy_connectors.processing.settings import ProcessingSettings
from cellpy_connectors.processing.soc import add_soc_columns


@dataclass(frozen=True)
class FakeReading:
    name: str
    value: float
    unit: str
    cycle: int | None = None
    note: str = ""


class FakeClient:
    def __init__(self, rows, fail_post=None):
        self.rows = rows
        self.posted = []
        self.fail_post = fail_post

    def get(self, endpoint, **params):
        test_id = int(endpoint.rstrip("/").rsplit("/", 1)[-1])
        return self.rows[test_id]

    def post(self, endpoint, payload):
        if self.fail_post:
            raise self.fail_post
        self.posted.append((endpoint, payload))
        return {"created": len(payload["readings"]), "updated": 0, "readings": []}


def _row(*files):
    return {"id": 7, "files": list(files)}


def _file(uri, kind="raw", order=0, loader="pec_csv"):
    return {"uri": uri, "kind": kind, "order": order, "instrument_loader": loader}


def test_path_map_longest_prefix_wins():
    mapping = parse_path_map("smb://share=/a; smb://share/raw=/b ;")
    assert local_path("smb://share/raw/x/Test1.csv", mapping) == Path("/b/x/Test1.csv")
    assert local_path("smb://share/other.csv", mapping) == Path("/a/other.csv")
    assert local_path("file:///data/T%201.csv", []) == Path("/data/T 1.csv")
    assert local_path("/plain/path.csv", []) == Path("/plain/path.csv")
    with pytest.raises(ProcessingError, match="CELLPY_BATBASE_PATH_MAP"):
        local_path("smb://unmapped/x.csv", [])
    with pytest.raises(ValueError):
        parse_path_map("no-equals-sign")


def test_raw_files_prefer_effective_loader_and_fall_back():
    assert raw_files(_row(_file("a.csv", loader="")))[1] is None
    row = _row({"uri": "a.csv", "kind": "raw", "order": 0, "instrument_loader": "", "effective_instrument_loader": "pec_csv"})
    assert raw_files(row) == (["a.csv"], "pec_csv")
    assert raw_files(_row(_file("a.csv", loader="arbin_res")))[1] == "arbin_res"
    both = _row(
        {
            "uri": "a.csv",
            "kind": "raw",
            "effective_instrument_loader": "neware_nda",
            "instrument_loader": "neware_nda",
        }
    )
    assert raw_files(both)[1] == "neware_nda"
    with pytest.raises(ProcessingError, match="pec_csv"):
        raw_files(
            _row(
                {"uri": "a.csv", "kind": "raw", "effective_instrument_loader": "pec_csv"},
                {"uri": "b.csv", "kind": "raw", "effective_instrument_loader": "arbin_res"},
            )
        )


def test_raw_files_keep_order_skip_other_kinds_and_need_one_loader():
    row = _row(
        _file("b.csv", order=2),
        _file("a.csv", order=1),
        _file("x.cellpy", kind="cellpy", loader=""),
        _file("  ", order=0),
    )
    assert raw_files(row) == (["a.csv", "b.csv"], "pec_csv")
    with pytest.raises(ProcessingError, match="different loaders"):
        raw_files(_row(_file("a.res", loader="arbin_res"), _file("b.csv")))


def test_readings_payload_carries_cycle_in_text():
    items = readings_payload(7, [FakeReading("capacity", 1.5, "Ah", 3, "discharge"), FakeReading("ocv", 3.6, "V")])
    assert items == [
        {"experiment": 7, "name": "capacity", "value": 1.5, "unit": "Ah", "text": "cycle 3: discharge"},
        {"experiment": 7, "name": "ocv", "value": 3.6, "unit": "V", "text": ""},
    ]


def test_process_posts_readings_with_the_source(tmp_path):
    raw = tmp_path / "Test1.csv"
    raw.write_text("x")
    client = FakeClient({7: _row(_file("smb://share/Test1.csv"))})
    loaded = []

    result = process_test(
        BatBaseProcessingSource(client, label="cellpy-checkup"),
        DefaultCellpyBackend(load=lambda paths, loader: loaded.append((paths, loader)) or "cell"),
        7,
        extract=lambda cell: [FakeReading("ocv", 3.57, "V", 1)],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://share={tmp_path}")),
    )

    assert result.ok, result.error
    assert loaded == [([raw], "pec_csv")]
    endpoint, payload = client.posted[0]
    assert endpoint == "test-observation/bulk"
    assert payload["source"] == "cellpy-checkup"
    assert payload["readings"][0]["value"] == 3.57


def test_dry_run_posts_nothing(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    client = FakeClient({7: _row(_file(str(tmp_path / "a.csv")))})
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=lambda paths, loader: "c"),
        7,
        extract=lambda c: [FakeReading("ocv", 1, "V")],
        settings=ProcessSettings.from_env(dry_run=True),
    )
    assert result.ok and result.readings and not client.posted


@pytest.mark.parametrize(
    "row, message",
    [
        (_row(), "no raw files"),
        (_row(_file("/nowhere/a.csv", loader="")), "instrument_loader"),
        (_row(_file("/nowhere/a.csv")), "not found"),
    ],
)
def test_problems_are_reported_not_raised(row, message):
    result = process_test(BatBaseProcessingSource(FakeClient({7: row})), DefaultCellpyBackend(), 7)
    assert not result.ok
    assert message in result.error


def test_auth_errors_are_raised(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    client = FakeClient({7: _row(_file(str(tmp_path / "a.csv")))}, fail_post=BatBaseAuthError("no write scope"))
    with pytest.raises(BatBaseAuthError):
        process_test(
            BatBaseProcessingSource(client),
            DefaultCellpyBackend(load=lambda paths, loader: "c"),
            7,
            extract=lambda c: [FakeReading("ocv", 1, "V")],
        )


def test_cli_process_reports_each_test_and_fails_if_one_failed(monkeypatch, tmp_path):
    (tmp_path / "a.csv").write_text("x")
    client = FakeClient({7: _row(_file(str(tmp_path / "a.csv"))), 8: _row()})
    monkeypatch.setattr(batbase_cli, "_client", lambda url, anonymous, scope: client)
    monkeypatch.setattr(batbase_cli, "_backend", lambda: DefaultCellpyBackend(load=lambda paths, loader: "cell"))
    monkeypatch.setattr(
        "cellpy_connectors.batbase.processing.reading_extract",
        lambda names, test_id, options: lambda c: [FakeReading("ocv", 3.5, "V")],
    )

    outcome = CliRunner().invoke(cli.app, ["batbase", "process", "7", "8", "--json", "--path-map", ""])

    lines = [json.loads(line) for line in outcome.stdout.splitlines() if line.startswith("{")]
    assert outcome.exit_code == 1
    assert [(line["test_id"], line["ok"]) for line in lines] == [(7, True), (8, False)]
    assert client.posted[0][1]["readings"][0]["name"] == "ocv"


def test_zero_or_negative_mass_from_batbase_is_left_out():
    from cellpy_connectors.batbase.source import journal_row_to_meta

    cell, _test = journal_row_to_meta({"mass": 0.0, "total_mass": -1, "area": 1.5, "loading": 0})
    assert cell == {"active_electrode_area": 1.5}


def _save_bytes(payload: bytes):
    def save(cell, path: Path) -> None:
        path.write_bytes(payload)

    return save


def _process(tmp_path, client, test_id=7, *, target=None, extract=None, settings=None, **backend_parts):
    """One test through the pipeline with a fake cell and one reading; ``backend_parts`` override the backend."""
    return process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(**({"load": lambda paths, loader: "cell"} | backend_parts)),
        test_id,
        target=target,
        extract=extract or (lambda cell: [FakeReading("ocv", 1.0, "V")]),
        settings=settings,
    )


def test_target_write_reports_stat_and_raw_inputs(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw-bytes")
    target = tmp_path / "out.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(tmp_path, client, save=_save_bytes(b"cellpy-bytes"), target=CellpyTargetSpec(target=str(target)))

    assert result.ok, result.error
    assert target.read_bytes() == b"cellpy-bytes"
    assert result.cellpy.written is True
    assert result.cellpy.size == target.stat().st_size
    assert result.cellpy.mtime
    assert result.cellpy.file_format == "v9"
    assert result.raw_inputs == [
        {"uri": str(raw), "size": raw.stat().st_size, "mtime": result.raw_inputs[0]["mtime"]}
    ]
    assert client.posted


def test_failed_save_keeps_the_old_file_and_skips_the_post(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "out.cellpy"
    target.write_bytes(b"old")

    def boom(cell, path: Path) -> None:
        path.write_bytes(b"partial")
        raise OSError("disk full")

    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(tmp_path, client, save=boom, target=CellpyTargetSpec(target=str(target)))

    assert not result.ok
    assert "disk full" in result.error
    assert target.read_bytes() == b"old"
    assert not any("partial" in path.name for path in tmp_path.iterdir())
    assert result.cellpy.written is False
    assert not client.posted


def test_successful_save_replaces_and_leaves_no_partial(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "out.cellpy"
    target.write_bytes(b"old")
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(tmp_path, client, save=_save_bytes(b"new"), target=CellpyTargetSpec(target=str(target)))

    assert result.ok, result.error
    assert target.read_bytes() == b"new"
    assert not any("partial" in path.name for path in tmp_path.iterdir())


def test_write_creates_missing_parent_folders(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "year" / "exp.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(tmp_path, client, save=_save_bytes(b"new"), target=CellpyTargetSpec(target=str(target)))
    assert result.ok, result.error
    assert target.read_bytes() == b"new"


def test_cellpy_root_refuses_parent_escape(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    root = tmp_path / "processed"
    root.mkdir()
    target = root / "sub" / ".." / ".." / "escaped.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(
        tmp_path,
        client,
        save=_save_bytes(b"new"),
        target=CellpyTargetSpec(target=str(target)),
        settings=ProcessSettings.from_env(cellpy_root=root),
    )
    assert not result.ok
    assert "outside" in result.error
    assert not (tmp_path / "escaped.cellpy").exists()
    assert not client.posted


def test_cellpy_root_refuses_symlink_escape(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    root = tmp_path / "processed"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    link = root / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating a directory symlink needs extra privilege on this machine")
    target = link / "escaped.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(
        tmp_path,
        client,
        save=_save_bytes(b"new"),
        target=CellpyTargetSpec(target=str(target)),
        settings=ProcessSettings.from_env(cellpy_root=root),
    )
    assert not result.ok
    assert "outside" in result.error
    assert not target.exists()
    assert not client.posted


def test_dry_run_with_target_writes_and_posts_nothing(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "out.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(
        tmp_path,
        client,
        save=_save_bytes(b"new"),
        target=CellpyTargetSpec(target=str(target)),
        settings=ProcessSettings.from_env(dry_run=True),
    )
    assert result.ok, result.error
    assert result.cellpy.written is False
    assert result.cellpy.size is None
    assert not target.exists()
    assert not client.posted
    assert result.readings


def test_mixed_batch_without_a_target_posts_and_leaves_cellpy_null(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    client = FakeClient({7: _row(_file(str(raw))), 8: _row(_file(str(raw)))})
    target = tmp_path / "out.cellpy"
    with_target = _process(tmp_path, client, save=_save_bytes(b"new"), target=CellpyTargetSpec(target=str(target)))
    without = _process(tmp_path, client, test_id=8)
    assert with_target.ok and with_target.cellpy.written is True
    assert without.ok and without.cellpy is None
    assert [posted[0] for posted in client.posted] == ["test-observation/bulk", "test-observation/bulk"]


def test_uri_target_uses_the_path_map(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    client = FakeClient({7: _row(_file(str(raw)))})
    result = _process(
        tmp_path,
        client,
        save=_save_bytes(b"mapped"),
        target=CellpyTargetSpec(target="smb://share/out.cellpy"),
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://share={tmp_path}")),
    )
    assert result.ok, result.error
    assert (tmp_path / "out.cellpy").read_bytes() == b"mapped"
    assert result.cellpy.target == "smb://share/out.cellpy"


def test_post_failure_after_a_write_keeps_written_true(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "out.cellpy"
    client = FakeClient({7: _row(_file(str(raw)))}, fail_post=RuntimeError("post failed"))
    result = _process(tmp_path, client, save=_save_bytes(b"kept"), target=CellpyTargetSpec(target=str(target)))
    assert not result.ok
    assert result.cellpy.written is True
    assert target.read_bytes() == b"kept"


def test_without_targets_json_adds_cellpy_null_and_raw_inputs(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"abc")
    result = _process(tmp_path, FakeClient({7: _row(_file(str(raw)))}))
    payload = result.as_dict()
    assert payload["cellpy"] is None
    assert payload["raw_inputs"][0]["uri"] == str(raw)
    assert payload["raw_inputs"][0]["size"] == 3
    assert set(payload) == {
        "test_id",
        "ok",
        "files",
        "loader",
        "readings",
        "answer",
        "error",
        "raw_inputs",
        "cellpy",
        "largest_raw_mib",
        "total_raw_mib",
        "estimated_peak_rss_mib",
        "ingest",
        "soc",
    }
    assert payload["ingest"] == {
        "path": "get",
        "mode": None,
        "forced_stream": False,
        "isolated": False,
        "chunk_rows": None,
        "passthrough_columns": None,
    }


def test_cli_targets_from_stdin_and_effective_loader(monkeypatch, tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    target = tmp_path / "out.cellpy"
    row = {
        "uri": str(raw),
        "kind": "raw",
        "order": 0,
        "instrument_loader": "",
        "effective_instrument_loader": "pec_csv",
    }
    client = FakeClient({7: _row(row)})
    monkeypatch.setattr(batbase_cli, "_client", lambda url, anonymous, scope: client)
    monkeypatch.setattr(
        batbase_cli,
        "_backend",
        lambda: DefaultCellpyBackend(load=lambda paths, loader: "cell", save=_save_bytes(b"from-cli")),
    )
    monkeypatch.setattr(
        "cellpy_connectors.batbase.processing.reading_extract",
        lambda names, test_id, options: lambda cell: [FakeReading("ocv", 1, "V")],
    )
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "process", "7", "--json", "--path-map", "", "--cellpy-targets", "-"],
        input=json.dumps({"7": str(target)}),
    )
    assert outcome.exit_code == 0, outcome.stdout + outcome.stderr
    line = json.loads(outcome.stdout)
    assert line["loader"] == "pec_csv"
    assert line["cellpy"]["written"] is True
    assert target.read_bytes() == b"from-cli"


@pytest.mark.parametrize(
    "payload, message",
    [
        ("[]", "JSON object"),
        ('{"nope": "a.cellpy"}', "not an integer"),
        ('{"8": "a.cellpy"}', "not in TEST_IDS"),
        ('{"7": "a.csv"}', "does not end in .cellpy"),
        ('{"7": "a.cellpy", "9": "a.cellpy"}', "duplicate target"),
    ],
)
def test_cli_target_usage_errors_exit_2_before_load(monkeypatch, tmp_path, payload, message):
    called = []
    monkeypatch.setattr(batbase_cli, "_client", lambda *a, **k: called.append("client") or FakeClient({}))
    target_file = tmp_path / "targets.json"
    target_file.write_text(payload)
    from tests._text import plain

    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "process", "7", "9", "--cellpy-targets", str(target_file), "--path-map", ""],
    )
    assert outcome.exit_code == 2
    assert message in plain(outcome.output)
    assert called == []


def test_cli_unreadable_targets_exit_2(monkeypatch, tmp_path):
    from tests._text import plain

    called = []
    monkeypatch.setattr(batbase_cli, "_client", lambda *a, **k: called.append("client"))
    missing = tmp_path / "missing.json"
    outcome = CliRunner().invoke(
        cli.app,
        ["batbase", "process", "7", "--cellpy-targets", str(missing)],
    )
    assert outcome.exit_code == 2
    assert "unreadable" in plain(outcome.output)
    assert called == []


def test_parse_cellpy_targets_accepts_integer_keys():
    assert parse_cellpy_targets('{"12": "a.cellpy"}', [12]) == {
        12: CellpyTargetSpec(target="a.cellpy")
    }


def test_parse_cellpy_targets_accepts_ingest_object():
    text = json.dumps(
        {
            "12": {
                "target": "out.cellpy",
                "mode": "append",
                "existing": "old.cellpy",
                "delta": [{"uri": "smb://raw/b.csv", "size": 1, "mtime": 2.0}],
                "manifest": [
                    {"uri": "smb://raw/a.csv", "size": 1, "mtime": 1.0},
                    {"uri": "smb://raw/b.csv", "size": 1, "mtime": 2.0},
                ],
            }
        }
    )
    assert parse_cellpy_targets(text, [12]) == {
        12: CellpyTargetSpec(
            target="out.cellpy",
            mode="append",
            existing="old.cellpy",
            delta_uris=("smb://raw/b.csv",),
            manifest_uris=("smb://raw/a.csv", "smb://raw/b.csv"),
        )
    }


class FakeStreaming:
    """Stands in for ``build_cellpy_file`` / ``append_to_cellpy_file`` and the reopen."""

    def __init__(self, appended=("new",), fail_build=None):
        self.builds: list[tuple[list[Path], str, Path, str]] = []
        self.appends: list[tuple[Path, list[Path], str, Path]] = []
        self.opened: list[bytes] = []
        self.appended = list(appended)
        self.fail_build = fail_build

    def build(self, paths, loader, out, mode):
        self.builds.append((list(paths), loader, out, mode))
        if self.fail_build:
            out.write_bytes(b"half")
            raise self.fail_build
        out.write_bytes(f"{mode}:".encode() + b"+".join(p.name.encode() for p in paths))

    def append(self, existing, paths, loader, out):
        self.appends.append((existing, list(paths), loader, out))
        if self.appended:
            out.write_bytes(existing.read_bytes() + b"+" + b"+".join(p.name.encode() for p in paths))
        return self.appended

    def open_built(self, path):
        self.opened.append(path.read_bytes())
        return "built-cell"

    def kwargs(self):
        return {"build": self.build, "append": self.append, "open_built": self.open_built}


def _no_in_memory_load(paths, loader):
    raise AssertionError(f"in-memory load of {paths}")


def test_append_resolves_sibling_delta_via_path_map(tmp_path):
    """Append must accept delta URIs that belong to a sibling test (#23)."""
    owner_raw = tmp_path / "Test13310.csv"
    sibling_raw = tmp_path / "Test13311.csv"
    existing = tmp_path / "SK05A30027.cellpy"
    target = tmp_path / ".SK05A30027.run1.tmp.cellpy"
    owner_raw.write_text("owner")
    sibling_raw.write_text("sibling")
    existing.write_bytes(b"old-cellpy")

    client = FakeClient({1: _row(_file(f"smb://raw/{owner_raw.name}"))})
    streaming = FakeStreaming()

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target),
            mode="append",
            existing=str(existing),
            delta_uris=(f"smb://raw/{sibling_raw.name}",),
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://raw={tmp_path}")),
    )

    assert result.ok, result.error
    assert [(e, p, loader) for e, p, loader, _out in streaming.appends] == [(existing, [sibling_raw], "pec_csv")]
    assert streaming.builds == []
    assert result.raw_inputs[0]["uri"] == f"smb://raw/{sibling_raw.name}"
    assert target.read_bytes() == b"old-cellpy+Test13311.csv"
    assert streaming.opened == [b"old-cellpy+Test13311.csv"]
    assert existing.read_bytes() == b"old-cellpy"
    assert client.posted


def test_create_loads_full_cell_manifest_including_siblings(tmp_path):
    """Create/rebuild must stream every manifest URI, not only the owner test (#23)."""
    owner_raw = tmp_path / "Test13310.csv"
    sibling_raw = tmp_path / "Test13311.csv"
    target = tmp_path / "SK05A30027.cellpy"
    owner_raw.write_text("owner")
    sibling_raw.write_text("sibling")
    owner_uri = f"smb://raw/{owner_raw.name}"
    sibling_uri = f"smb://raw/{sibling_raw.name}"

    client = FakeClient({1: _row(_file(owner_uri))})
    streaming = FakeStreaming()

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=(owner_uri, sibling_uri),
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://raw={tmp_path}")),
    )

    assert result.ok, result.error
    assert [(paths, loader, mode) for paths, loader, _out, mode in streaming.builds] == [
        ([owner_raw, sibling_raw], "pec_csv", "campaign")
    ]
    assert [item["uri"] for item in result.raw_inputs] == [owner_uri, sibling_uri]
    assert target.read_bytes() == b"campaign:Test13310.csv+Test13311.csv"
    assert result.cellpy.written is True
    assert result.cellpy.size == target.stat().st_size
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        [owner_raw.name, sibling_raw.name, target.name]
    )


def test_rebuild_streams_the_manifest_and_replaces_the_target(tmp_path):
    raws = [tmp_path / f"Test{i}.csv" for i in (1, 2, 3)]
    for raw in raws:
        raw.write_text(raw.name)
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")
    streaming = FakeStreaming()
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raws[0])))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target), mode="rebuild", manifest_uris=tuple(str(raw) for raw in raws)
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
    )
    assert result.ok, result.error
    assert [mode for *_rest, mode in streaming.builds] == ["campaign"]
    assert streaming.builds[0][0] == raws
    assert target.read_bytes() == b"campaign:Test1.csv+Test2.csv+Test3.csv"


def test_append_with_every_delta_already_recorded_keeps_the_existing_file(tmp_path):
    raw = tmp_path / "Test2.csv"
    raw.write_text("raw")
    existing = tmp_path / "cell.cellpy"
    existing.write_bytes(b"already-has-Test2")
    target = tmp_path / "out.cellpy"
    streaming = FakeStreaming(appended=())
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raw)))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(
            target=str(target), mode="append", existing=str(existing), delta_uris=(str(raw),)
        ),
        extract=lambda cell: [FakeReading("ocv", 1.0, "V")],
    )
    assert result.ok, result.error
    assert len(streaming.appends) == 1
    assert target.read_bytes() == b"already-has-Test2"
    assert streaming.opened == [b"already-has-Test2"]


def test_append_without_existing_is_reported(tmp_path):
    raw = tmp_path / "Test2.csv"
    raw.write_text("raw")
    streaming = FakeStreaming()
    result = process_test(
        BatBaseProcessingSource(FakeClient({1: _row(_file(str(raw)))})),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy"), mode="append"),
        extract=lambda cell: [],
    )
    assert not result.ok
    assert "existing .cellpy" in result.error
    assert streaming.appends == []


def test_several_raw_files_of_one_test_stream_in_continuation_mode(tmp_path):
    first, second = tmp_path / "t_01.res", tmp_path / "t_02.res"
    first.write_text("1")
    second.write_text("2")
    target = tmp_path / "out.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({7: _row(_file(str(second), order=2), _file(str(first), order=1))})
    result = _process(
        tmp_path,
        client,
        load=_no_in_memory_load,
        **streaming.kwargs(),
        target=CellpyTargetSpec(target=str(target)),
    )
    assert result.ok, result.error
    assert [(paths, mode) for paths, _loader, _out, mode in streaming.builds] == [([first, second], "continuation")]
    assert target.read_bytes() == b"continuation:t_01.res+t_02.res"


def test_several_raw_files_without_a_target_leave_no_files(tmp_path):
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("1")
    second.write_text("2")
    streaming = FakeStreaming()
    client = FakeClient({7: _row(_file(str(first), order=1), _file(str(second), order=2))})
    result = _process(tmp_path, client, load=_no_in_memory_load, **streaming.kwargs())
    assert result.ok, result.error
    assert result.cellpy is None
    assert streaming.opened == [b"continuation:a.csv+b.csv"]
    assert not streaming.builds[0][2].exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.csv", "b.csv"]
    assert client.posted


def test_one_raw_file_without_a_mode_does_not_stream(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_text("x")
    streaming = FakeStreaming()
    result = _process(
        tmp_path,
        FakeClient({7: _row(_file(str(raw)))}),
        save=_save_bytes(b"in-memory"),
        **streaming.kwargs(),
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy")),
    )
    assert result.ok, result.error
    assert streaming.builds == [] and streaming.appends == []
    assert (tmp_path / "out.cellpy").read_bytes() == b"in-memory"


def _streamed_create(tmp_path, streaming, *, target=None, extract=None, fail_post=None, settings=None):
    raws = [tmp_path / "Test1.csv", tmp_path / "Test2.csv"]
    for raw in raws:
        raw.write_text(raw.name)
    target = target or tmp_path / "out" / "cell.cellpy"
    client = FakeClient({1: _row(_file(str(raws[0])))}, fail_post=fail_post)
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=_no_in_memory_load, **streaming.kwargs()),
        1,
        target=CellpyTargetSpec(target=str(target), mode="create", manifest_uris=tuple(str(raw) for raw in raws)),
        extract=extract or (lambda cell: [FakeReading("ocv", 1.0, "V")]),
        settings=settings,
    )
    return result, client, target


def test_streamed_dry_run_writes_and_posts_nothing(tmp_path):
    streaming = FakeStreaming()
    result, client, target = _streamed_create(tmp_path, streaming, settings=ProcessSettings.from_env(dry_run=True))
    assert result.ok, result.error
    assert result.readings
    assert result.cellpy.written is False
    assert not target.parent.exists()
    assert not streaming.builds[0][2].exists()
    assert not client.posted


def test_streamed_build_failure_keeps_the_old_file(tmp_path):
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")
    streaming = FakeStreaming(fail_build=OSError("disk full"))
    result, client, _ = _streamed_create(tmp_path, streaming, target=target)
    assert not result.ok
    assert "disk full" in result.error
    assert target.read_bytes() == b"old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Test1.csv", "Test2.csv", "cell.cellpy"]
    assert result.cellpy is None
    assert not client.posted


def test_streamed_extract_failure_keeps_the_old_file(tmp_path):
    target = tmp_path / "cell.cellpy"
    target.write_bytes(b"old")

    def boom(cell):
        raise ValueError("no summary")

    result, client, _ = _streamed_create(tmp_path, FakeStreaming(), target=target, extract=boom)
    assert not result.ok
    assert "no summary" in result.error
    assert target.read_bytes() == b"old"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["Test1.csv", "Test2.csv", "cell.cellpy"]
    assert not client.posted


def test_streamed_target_outside_root_is_refused_before_building(tmp_path):
    root = tmp_path / "processed"
    root.mkdir()
    streaming = FakeStreaming()
    result, _client, _ = _streamed_create(
        tmp_path, streaming, target=root / ".." / "escaped.cellpy", settings=ProcessSettings.from_env(cellpy_root=root)
    )
    assert not result.ok
    assert "outside" in result.error
    assert streaming.builds == []
    assert not (tmp_path / "escaped.cellpy").exists()


def test_streamed_post_failure_after_a_write_keeps_written_true(tmp_path):
    result, _client, target = _streamed_create(tmp_path, FakeStreaming(), fail_post=RuntimeError("post failed"))
    assert not result.ok
    assert result.cellpy.written is True
    assert target.read_bytes() == b"campaign:Test1.csv+Test2.csv"


def test_append_still_errors_when_delta_uri_cannot_be_resolved(tmp_path):
    owner_raw = tmp_path / "a.csv"
    owner_raw.write_text("a")
    existing = tmp_path / "old.cellpy"
    existing.write_bytes(b"old")
    client = FakeClient({1: _row(_file(str(owner_raw)))})
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(load=lambda paths, loader: "cell", save=_save_bytes(b"x")),
        1,
        target=CellpyTargetSpec(
            target=str(tmp_path / "out.cellpy"),
            mode="append",
            existing=str(existing),
            delta_uris=("smb://raw/missing.csv",),
        ),
        extract=lambda cell: [],
    )
    assert not result.ok
    assert "append delta uris not found locally" in result.error
    assert "smb://raw/missing.csv" in result.error


def test_parse_cellpy_targets_accepts_and_validates_readings_tests():
    parsed = parse_cellpy_targets(
        json.dumps(
            {
                "10": {
                    "target": "/data/processed/lion/SK05.cellpy",
                    "mode": "create",
                    "manifest": ["smb://raw/a.csv", "smb://raw/b.csv"],
                    "readings_tests": {
                        "10": ["smb://raw/a.csv"],
                        "11": ["smb://raw/b.csv"],
                    },
                }
            }
        ),
        [10],
    )
    assert parsed[10].readings_tests == {
        10: ("smb://raw/a.csv",),
        11: ("smb://raw/b.csv",),
    }

    with pytest.raises(ValueError, match="readings_tests must be an object"):
        parse_cellpy_targets(
            json.dumps({"10": {"target": "/x.cellpy", "readings_tests": ["a"]}}),
            [10],
        )
    with pytest.raises(ValueError, match="not an integer"):
        parse_cellpy_targets(
            json.dumps({"10": {"target": "/x.cellpy", "readings_tests": {"bad": ["a"]}}}),
            [10],
        )


def test_streamed_readings_tests_posts_owner_and_companions(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})
    seen_slices = []

    def fake_slices(path, readings_tests, path_map):
        seen_slices.append((path.name, readings_tests))
        return {10: "slice-10", 11: "slice-11"}

    def fake_extract(cell):
        if cell == "slice-10":
            return [FakeReading("capacity", 42.0, "Ah", 1, "owner")]
        if cell == "slice-11":
            return [FakeReading("capacity", 38.5, "Ah", 10, "companion")]
        raise AssertionError(f"unexpected slice {cell!r}")

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=fake_slices,
            stamp=lambda p, m, **kw: None,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=fake_extract,
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert result.cellpy.written is True
    assert result.readings == [
        {
            "experiment": 10,
            "name": "capacity",
            "value": 42.0,
            "unit": "Ah",
            "text": "cycle 1: owner",
        }
    ]
    assert len(result.companion_results) == 1
    comp = result.companion_results[0]
    assert comp.ok
    assert comp.test_id == 11
    assert comp.files == ["smb://raw/Test2.csv"]
    assert comp.readings == [
        {
            "experiment": 11,
            "name": "capacity",
            "value": 38.5,
            "unit": "Ah",
            "text": "cycle 10: companion",
        }
    ]
    assert len(client.posted) == 2
    assert client.posted[0][1]["readings"][0]["experiment"] == 10
    assert client.posted[1][1]["readings"][0]["experiment"] == 11
    assert seen_slices[0][1] == {
        10: ("smb://raw/Test1.csv",),
        11: ("smb://raw/Test2.csv",),
    }


def test_owner_post_failure_still_posts_companion_readings(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()

    class OwnerFailsPostClient(FakeClient):
        def post(self, endpoint, payload):
            if payload["readings"][0]["experiment"] == 10:
                raise RuntimeError("owner post rejected")
            return super().post(endpoint, payload)

    client = OwnerFailsPostClient({10: _row(_file("smb://raw/Test1.csv"))})
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: "s11"},
            stamp=lambda p, m, **kw: None,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert not result.ok
    assert "owner post rejected" in result.error
    assert result.cellpy.written is True
    assert len(result.companion_results) == 1
    assert result.companion_results[0].ok
    assert result.companion_results[0].answer is not None
    assert [p[1]["readings"][0]["experiment"] for p in client.posted] == [11]


def test_companion_extract_failure_does_not_fail_owner_or_other_companions(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_c = tmp_path / "Test3.csv"
    for p in (raw_a, raw_b, raw_c):
        p.write_text("x")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})

    def flaky_extract(cell):
        if cell == "s11":
            raise ValueError("corrupt step table")
        return [FakeReading("capacity", 40.0, "Ah", 1, cell)]

    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: "s11", 12: "s12"},
            stamp=lambda p, m, **kw: None,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv", "smb://raw/Test3.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
                12: ("smb://raw/Test3.csv",),
            },
        ),
        extract=flaky_extract,
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert result.cellpy.written is True
    assert target.is_file()
    by_id = {c.test_id: c for c in result.companion_results}
    assert not by_id[11].ok and "corrupt step table" in by_id[11].error
    assert by_id[12].ok and by_id[12].answer is not None
    assert [p[1]["readings"][0]["experiment"] for p in client.posted] == [10, 12]


def test_unmatched_readings_tests_report_errors(tmp_path):
    raw_a = tmp_path / "Test1.csv"
    raw_b = tmp_path / "Test2.csv"
    raw_a.write_text("a")
    raw_b.write_text("b")
    target = tmp_path / "cell.cellpy"
    streaming = FakeStreaming()
    client = FakeClient({10: _row(_file("smb://raw/Test1.csv"))})

    # Companion unmatched: owner + file still succeed, companion reports error.
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: "s10", 11: None},
            stamp=lambda p, m, **kw: None,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert result.ok, result.error
    assert target.is_file()
    assert not result.companion_results[0].ok
    assert "none of its raw files matched" in result.companion_results[0].error

    # Owner unmatched: fails before overwriting target, emits no bogus ok companions.
    target2 = tmp_path / "cell2.cellpy"
    target2.write_bytes(b"old")
    result2 = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(
            build=streaming.build,
            append=streaming.append,
            open_built_slices=lambda p, rt, pm: {10: None, 11: "s11"},
            stamp=lambda p, m, **kw: None,
        ),
        10,
        target=CellpyTargetSpec(
            target=str(target2),
            mode="create",
            manifest_uris=("smb://raw/Test1.csv", "smb://raw/Test2.csv"),
            readings_tests={
                10: ("smb://raw/Test1.csv",),
                11: ("smb://raw/Test2.csv",),
            },
        ),
        extract=lambda c: [FakeReading("capacity", 40.0, "Ah", 1, c)],
        settings=ProcessSettings.from_env(path_map=[("smb://raw", str(tmp_path))]),
    )
    assert not result2.ok
    assert "none of its raw files matched" in result2.error
    assert result2.companion_results == []
    assert target2.read_bytes() == b"old"




def _commercial_row(raw, **extra):
    return {
        "id": 7,
        "device": 3,
        "specific_basis": None,
        "nominal_capacity_value": 64,
        "nominal_capacity_unit": "Ah",
        "files": [_file(str(raw))],
        **extra,
    }


def test_soc_is_added_with_the_nominal_capacity_and_its_unit(tmp_path, monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: False)
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    calls = []
    result = _process(
        tmp_path,
        FakeClient({7: _commercial_row(raw)}),
        load=lambda paths, loader, **kwargs: "cell",
        save=_save_bytes(b"cellpy"),
        add_soc_cell=lambda cell, nominal: calls.append((cell, nominal)),
        target=CellpyTargetSpec(target=str(tmp_path / "out.cellpy")),
    )

    assert result.ok, result.error
    # One test loaded in memory: nothing to carry across.
    assert calls == [("cell", {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute"})]
    assert result.soc.as_dict() == {
        "added": True,
        "nominal": "64.0 Ah",
        "carry_across_tests": False,
        "reanchor": {
            "mode": "rpt",
            "rpt": "c20_any_temp",
            "used": False,
            "reason": "this cellpy has no add_soc(reanchor=)",
        },
    }
    assert result.as_dict()["soc"] == result.soc.as_dict()


def test_soc_carry_across_tests_goes_to_add_when_asked(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "off")

    calls = []
    answer = add_soc_columns(
        "built.cellpy",
        {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"},
        lambda target, nominal: calls.append((target, nominal)), soc=ProcessingSettings.from_env().soc,
        carry_across_tests=True,
    )

    assert calls == [
        ("built.cellpy", {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute", "carry_across_tests": True})
    ]
    assert answer.as_dict() == {
        "added": True,
        "nominal": "64.0 Ah",
        "carry_across_tests": True,
        "reanchor": {"mode": "off", "used": False},
    }


def test_soc_is_skipped_without_a_nominal_capacity(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    calls = []
    result = _process(
        tmp_path,
        FakeClient({7: _row(_file(str(raw)))}),
        add_soc_cell=lambda cell, nominal: calls.append(nominal),
    )

    assert result.ok, result.error
    assert calls == []
    assert result.soc.as_dict() == {"added": False, "reason": "no nominal capacity"}


def test_a_failed_soc_is_reported_and_the_file_still_written(tmp_path):
    raw = tmp_path / "a.csv"
    raw.write_bytes(b"raw")
    target = tmp_path / "out.cellpy"

    def fail(cell, nominal):
        raise ValueError("add_soc: summary is empty")

    client = FakeClient({7: _commercial_row(raw)})
    result = _process(
        tmp_path,
        client,
        load=lambda paths, loader, **kwargs: "cell",
        save=_save_bytes(b"cellpy"),
        add_soc_cell=fail,
        target=CellpyTargetSpec(target=str(target)),
    )

    assert result.ok, result.error
    assert result.soc.as_dict() == {"added": False, "reason": "ValueError: add_soc: summary is empty"}
    assert target.read_bytes() == b"cellpy"
    assert client.posted


@pytest.mark.parametrize("value", ["off", "OFF", "0", "false", "no"])
def test_soc_env_turns_it_off(monkeypatch, value):
    import os

    from cellpy_connectors.processing.settings import soc_enabled
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC", value)
    assert soc_enabled(os.environ) is False
    answer = add_soc_columns("cell", {"nominal_capacity": "1 Ah", "nom_cap_specifics": "absolute"}, lambda c, n: None, soc=ProcessingSettings.from_env().soc)
    assert answer.as_dict() == {"added": False, "reason": "CELLPY_CONNECTORS_SOC=off"}


# --- SoC re-anchoring (jepegit/cellpy#1276) ---------------------------------------------------

_NOMINAL = {"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"}
_PLAIN = {"nom_cap": "64.0 Ah", "nom_cap_specifics": "absolute", "carry_across_tests": True}


def test_soc_reanchor_default_is_the_c20_recipe_without_temperature():
    from cellpy_connectors.processing.settings import soc_reanchor
    from cellpy_connectors.processing.soc import DEFAULT_SOC_RPT, ReanchorSettings

    settings = soc_reanchor({})
    assert settings == ReanchorSettings(mode="rpt", rpt=DEFAULT_SOC_RPT)
    assert DEFAULT_SOC_RPT["temperature"] is None
    role = DEFAULT_SOC_RPT["roles"][0]
    assert (role["charge_rate"], role["discharge_rate"]) == ("c20", "c20")


@pytest.mark.parametrize(
    "env, expected",
    [
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "off"}, None),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "None"}, None),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge"}, {"mode": "deep_discharge"}),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "Full_Charge"}, {"mode": "full_charge"}),
        ({"CELLPY_CONNECTORS_SOC_RPT": "c20_25c"}, {"mode": "rpt", "rpt": "c20_25c"}),
        (
            {"CELLPY_CONNECTORS_SOC_RPT": '{"schema": 1, "name": "lab_c10"}'},
            {"mode": "rpt", "rpt": {"schema": 1, "name": "lab_c10"}},
        ),
        (
            {
                "CELLPY_CONNECTORS_SOC_REANCHOR": "deep_discharge",
                "CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"reanchor_reference": "previous", "reanchor_min_gap": 5}',
            },
            {"mode": "deep_discharge", "options": {"reanchor_reference": "previous", "reanchor_min_gap": 5}},
        ),
    ],
)
def test_soc_reanchor_reads_the_environment(env, expected):
    from cellpy_connectors.processing.settings import soc_reanchor
    from cellpy_connectors.processing.soc import ReanchorSettings

    assert soc_reanchor(env) == (None if expected is None else ReanchorSettings(**expected))


@pytest.mark.parametrize(
    "env, message",
    [
        ({"CELLPY_CONNECTORS_SOC_REANCHOR": "sometimes"}, "expected one of"),
        ({"CELLPY_CONNECTORS_SOC_RPT": "{not json"}, "not valid JSON"),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": "[1, 2]"}, "JSON object"),
        ({"CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS": '{"anchor": "none"}'}, "unknown key"),
    ],
)
def test_soc_reanchor_refuses_what_it_cannot_read(env, message):
    from cellpy_connectors.processing.settings import soc_reanchor

    with pytest.raises(ValueError, match=message):
        soc_reanchor(env)


def test_reanchor_is_passed_to_add_with_its_options(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "deep_discharge")
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR_OPTIONS", '{"reanchor_reference": "previous"}')
    calls = []

    def add(target, kwargs):
        calls.append(kwargs)
        return {"anchors": 27}

    answer = add_soc_columns("built.cellpy", _NOMINAL, add, soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "deep_discharge", "reanchor_reference": "previous"}]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"] == {
        "mode": "deep_discharge",
        "options": {"reanchor_reference": "previous"},
        "used": True,
        "anchors": 27,
    }


def test_a_named_rpt_recipe_goes_to_cellpy_by_name(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_RPT", "lab_45c")
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "rpt:lab_45c"}]
    assert answer.as_dict()["reanchor"] == {"mode": "rpt", "rpt": "lab_45c", "used": True}


def test_a_failed_reanchor_still_adds_plain_soc(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_RPT", "c20_25c")
    calls = []

    def add(target, kwargs):
        calls.append(kwargs)
        if "reanchor" in kwargs:
            raise KeyError("filter_summary: missing column(s) ['temperature_mean']")

    answer = add_soc_columns("cell", _NOMINAL, add, soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [{**_PLAIN, "reanchor": "rpt:c20_25c"}, _PLAIN]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"]["used"] is False
    assert "temperature_mean" in answer.as_dict()["reanchor"]["reason"]


def test_an_old_cellpy_gets_plain_soc(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: False)
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [_PLAIN]
    assert answer.as_dict()["reanchor"]["reason"] == "this cellpy has no add_soc(reanchor=)"


def test_unreadable_reanchor_settings_still_add_plain_soc(monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "sometimes")
    calls = []
    answer = add_soc_columns("cell", _NOMINAL, lambda target, kwargs: calls.append(kwargs), soc=ProcessingSettings.from_env().soc, carry_across_tests=True)

    assert calls == [_PLAIN]
    assert answer.as_dict()["added"] is True
    assert answer.as_dict()["reanchor"]["mode"] == "invalid"
    assert "CELLPY_CONNECTORS_SOC_REANCHOR" in answer.as_dict()["reanchor"]["reason"]


def test_soc_is_not_added_when_plain_soc_fails_too(monkeypatch):
    monkeypatch.setattr("cellpy_connectors.processing.soc.reanchor_supported", lambda: True)
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "deep_discharge")

    def add(target, kwargs):
        raise ValueError("add_soc: summary is empty")

    answer = add_soc_columns("cell", _NOMINAL, add, soc=ProcessingSettings.from_env().soc)
    assert answer.as_dict() == {"added": False, "reason": "ValueError: add_soc: summary is empty"}


def test_the_default_recipe_is_a_valid_cellpy_rpt():
    from cellpy_connectors.processing.soc import DEFAULT_SOC_RPT, ReanchorSettings, reanchor_kwargs, reanchor_supported

    rpt = pytest.importorskip("cellpy.utils.rpt")
    if not reanchor_supported():
        pytest.skip("cellpy without add_soc(reanchor=)")
    recipe = rpt.ReferencePerformanceTest.from_dict(DEFAULT_SOC_RPT)
    assert recipe.to_dict() == DEFAULT_SOC_RPT
    kwargs = reanchor_kwargs(ReanchorSettings(mode="rpt", rpt=DEFAULT_SOC_RPT))
    assert kwargs["reanchor"] == recipe


def test_the_default_writer_counts_anchors_and_drops_a_stale_offset_column():
    from types import SimpleNamespace

    import pandas as pd

    from cellpy_connectors.processing.soc import default_add_soc_cell

    class Cell:
        def __init__(self):
            self.data = SimpleNamespace(summary=None)
            self.seen = None

        def add_soc(self, **kwargs):
            self.seen = kwargs
            self.data.summary = pd.DataFrame(
                {"soc_end": [1.0, 2.0, 3.0], "ah_balance_reanchor_offset": [float("nan"), 0.8, 1.0]}
            )

    cell = Cell()
    assert default_add_soc_cell(cell, {"nom_cap": "1 Ah", "reanchor": "deep_discharge"}) == {"anchors": 2}
    assert "ah_balance_reanchor_offset" in cell.data.summary.columns

    cell = Cell()
    assert default_add_soc_cell(cell, {"nom_cap": "1 Ah"}) is None
    assert list(cell.data.summary.columns) == ["soc_end"]
