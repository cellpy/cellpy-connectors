"""Processing BatBase tests: paths, raw files, readings, target writes, --cellpy-targets, CLI. No network, no cellpy."""

from __future__ import annotations

import json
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
from tests.batbase_fakes import (
    FakeClient,
    FakeReading,
    _file,
    _process,
    _row,
    _save_bytes,
)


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
    assert payload["skipped_raw"] == []
    assert set(payload) == {
        "test_id",
        "ok",
        "files",
        "loader",
        "readings",
        "answer",
        "error",
        "raw_inputs",
        "skipped_raw",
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
