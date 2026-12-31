"""process_test with real cellpy streaming (jepegit/cellpy#1234) on three small PEC tests.

Oracle: the in-memory path BatBase used before, ``cellpy.get`` per file folded
with ``merge(..., mode="campaign")``. Summary, steps and readings (including the
OCV that ``checkup_readings`` takes from the last raw row) must match.
"""

from __future__ import annotations

import shutil
import warnings
from dataclasses import replace
from pathlib import Path

import pytest

cellpy = pytest.importorskip("cellpy")
pytest.importorskip("cellpy.readers.streaming")
pytest.importorskip("cellpy.utils.readings")

import pandas as pd  # noqa: E402
from cellpy.exceptions import LoaderError  # noqa: E402
from cellpy.utils.readings import checkup_readings  # noqa: E402

from cellpy_connectors.batbase.formats import FilesRowsLayout, readings_payload  # noqa: E402
from cellpy_connectors.batbase.processing import BatBaseProcessingSource  # noqa: E402
from cellpy_connectors.processing.backend import DefaultCellpyBackend  # noqa: E402
from cellpy_connectors.processing.files import default_has_rows, default_open_built, is_no_data_error  # noqa: E402
from cellpy_connectors.processing.ingest import CellpyTargetSpec  # noqa: E402
from cellpy_connectors.processing.memory import MemoryPolicy  # noqa: E402
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test  # noqa: E402
from cellpy_connectors.processing.read import (  # noqa: E402
    ReadInput,
    ReadRequest,
    default_load_cellpy,
    read_cellpy,
)
from cellpy_connectors.processing.soc import reanchor_supported  # noqa: E402

PEC_DIR = Path(__file__).parent / "data" / "pec_multiple_tests"
NAMES = ("Test25195.csv", "Test25205.csv", "Test25209.csv")


class Client:
    def __init__(self, owner: Path):
        self.owner = owner
        self.posted = []

    def get(self, endpoint, **params):
        return {"files": [{"uri": f"smb://raw/{self.owner.name}", "kind": "raw", "order": 0, "instrument_loader": "pec_csv"}]}

    def post(self, endpoint, payload):
        self.posted.append(payload)
        return {"created": len(payload["readings"]), "updated": 0, "readings": []}


@pytest.fixture
def raws(tmp_path) -> list[Path]:
    folder = tmp_path / "raw"
    folder.mkdir()
    return [Path(shutil.copy2(PEC_DIR / name, folder / name)) for name in NAMES]


def _in_memory_campaign(paths, **get_kwargs):
    cell = cellpy.get(str(paths[0]), instrument="pec_csv", **get_kwargs)
    for path in paths[1:]:
        cell.merge([cellpy.get(str(path), instrument="pec_csv", **get_kwargs)], mode="campaign")
    return cell


def _process(raws, target, spec_kwargs, *, dry_run=False, memory=None):
    client = Client(raws[0])
    settings = ProcessSettings.from_env(
        path_map=[("smb://raw", str(raws[0].parent)), ("smb://processed", str(target.parent))],
        dry_run=dry_run,
    )
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(),
        25195,
        target=CellpyTargetSpec(target=f"smb://processed/{target.name}", **spec_kwargs),
        settings=settings if memory is None else replace(settings, memory=memory),
    )
    return result, client


def _uris(paths):
    return tuple(f"smb://raw/{path.name}" for path in paths)


def _assert_same_tables(path: Path, oracle) -> None:
    built = cellpy.get(str(path))
    for name in ("summary", "steps"):
        pd.testing.assert_frame_equal(
            getattr(built.data, name).reset_index(drop=True),
            getattr(oracle.data, name).reset_index(drop=True),
            check_dtype=False,
            obj=name,
        )
    assert len(built.data.raw) == len(oracle.data.raw)


def test_create_streams_the_whole_manifest(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    result, client = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws)})

    assert result.ok, result.error
    assert result.cellpy.written is True
    oracle = _in_memory_campaign(raws)
    _assert_same_tables(target, oracle)
    assert result.readings == readings_payload(25195, checkup_readings(oracle))
    assert any(item["name"] == "ocv" for item in result.readings)
    assert client.posted[0]["readings"] == result.readings
    assert sorted(path.name for path in target.parent.iterdir()) == ["cell.cellpy"]


def test_create_then_append_matches_a_full_create(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    first, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws[:2])})
    assert first.ok, first.error

    second, _ = _process(
        raws,
        target,
        {"mode": "append", "existing": f"smb://processed/{target.name}", "delta_uris": _uris(raws[2:])},
    )

    assert second.ok, second.error
    assert [item["uri"] for item in second.raw_inputs] == list(_uris(raws[2:]))
    oracle = _in_memory_campaign(raws)
    _assert_same_tables(target, oracle)
    assert second.readings == readings_payload(25195, checkup_readings(oracle))
    assert sorted(path.name for path in target.parent.iterdir()) == ["cell.cellpy"]


def test_append_of_recorded_files_rewrites_nothing_new(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    created, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws)})
    assert created.ok, created.error

    again, _ = _process(
        raws,
        target,
        {"mode": "append", "existing": f"smb://processed/{target.name}", "delta_uris": _uris(raws[2:])},
    )

    assert again.ok, again.error
    assert again.readings == created.readings
    _assert_same_tables(target, _in_memory_campaign(raws))


def test_dry_run_rebuild_leaves_the_target_alone(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    target.parent.mkdir()
    target.write_bytes(b"old")
    result, client = _process(
        raws,
        target,
        {"mode": "rebuild", "manifest_uris": _uris(raws)},
        dry_run=True,
    )

    assert result.ok, result.error
    assert result.readings == readings_payload(25195, checkup_readings(_in_memory_campaign(raws)))
    assert target.read_bytes() == b"old"
    assert sorted(path.name for path in target.parent.iterdir()) == ["cell.cellpy"]
    assert not client.posted


def test_open_built_reads_only_the_last_raw_row(raws, tmp_path):
    from cellpy.readers.streaming import build_cellpy_file

    path = build_cellpy_file(raws, tmp_path / "cell.cellpy", mode="campaign", instrument="pec_csv")
    opened = default_open_built(path)
    full = cellpy.get(str(path))

    assert len(opened.data.raw) == 1
    assert list(opened.data.raw.columns) == list(full.data.raw.columns)
    pd.testing.assert_series_equal(
        opened.data.raw.iloc[0], full.data.raw.iloc[-1], check_names=False, check_dtype=False
    )
    assert checkup_readings(opened) == checkup_readings(full)


def test_read_opens_a_built_cell_without_raw_rows(raws, tmp_path):
    from cellpy.readers.streaming import build_cellpy_file

    path = build_cellpy_file(raws, tmp_path / "cell.cellpy", mode="campaign", instrument="pec_csv")
    opened = default_load_cellpy(path)
    full = cellpy.get(str(path))

    assert len(opened.data.raw) == 0
    pd.testing.assert_frame_equal(opened.data.summary, full.data.summary)
    result = read_cellpy(ReadInput(path, str(path), 1), ReadRequest(what="meta"), layout=FilesRowsLayout())
    assert result.ok, result.error
    assert sorted(result.meta["raw_file_names"]) == sorted(NAMES)


def test_readings_tests_slices_each_test_to_match_standalone_cellpy(raws, tmp_path):
    """batbase#1259: per-test slices match standalone cellpy.get(f) readings, not the cell tail."""
    target = tmp_path / "processed" / "cell.cellpy"
    uris = _uris(raws)
    readings_tests = {
        25195: (uris[0],),
        25205: (uris[1],),
        25209: (uris[2],),
    }
    result, client = _process(raws, target, {"mode": "create", "manifest_uris": uris, "readings_tests": readings_tests})
    assert result.ok, result.error
    assert result.cellpy.written is True
    assert [c.test_id for c in result.companion_results] == [25205, 25209]

    standalone = {
        exp_id: checkup_readings(cellpy.get(str(path), instrument="pec_csv"))
        for exp_id, path in zip((25195, 25205, 25209), raws, strict=True)
    }
    by_id = {result.test_id: result, **{c.test_id: c for c in result.companion_results}}
    for exp_id, expected in standalone.items():
        actual = by_id[exp_id].readings
        assert [(r["experiment"], r["name"], r["unit"]) for r in actual] == [
            (exp_id, r.name, r.unit) for r in expected
        ]
        for got, want in zip(actual, expected, strict=True):
            assert got["value"] == pytest.approx(want.value)

    # Confirm owner (25195) did NOT receive the last test's (25209) OCV.
    owner_ocv = next(r["value"] for r in by_id[25195].readings if r["name"] == "ocv")
    last_ocv = next(r["value"] for r in by_id[25209].readings if r["name"] == "ocv")
    assert owner_ocv != pytest.approx(last_ocv)
    assert [p["readings"][0]["experiment"] for p in client.posted] == [25195, 25205, 25209]



@pytest.mark.parametrize(
    "memory",
    [
        MemoryPolicy(stream_min_mib=0),
        MemoryPolicy(stream_min_mib=None, isolate_min_mib=0),
        MemoryPolicy(stream_min_mib=None, chunk_rows=100, chunk_min_mib=0),
        MemoryPolicy(stream_min_mib=None, isolate_min_mib=0, chunk_rows=100, chunk_min_mib=0),
    ],
    ids=["forced-stream", "isolated-child", "chunked", "chunked-isolated-child"],
)
def test_big_single_file_streams_to_the_same_cell_as_get(raws, tmp_path, memory):
    target = tmp_path / "processed" / "cell.cellpy"
    result = process_test(
        BatBaseProcessingSource(Client(raws[0])),
        DefaultCellpyBackend(),
        25195,
        target=CellpyTargetSpec(target=f"smb://processed/{target.name}"),
        settings=replace(
            ProcessSettings.from_env(
                path_map=[("smb://raw", str(raws[0].parent)), ("smb://processed", str(target.parent))],
            ),
            memory=memory,
        ),
    )

    assert result.ok, result.error
    assert result.ingest.path == "stream" and result.ingest.mode == "continuation"
    assert result.ingest.chunk_rows == (memory.chunk_rows if memory.chunk_min_mib == 0 else None)
    oracle = cellpy.get(str(raws[0]), instrument="pec_csv")
    _assert_same_tables(target, oracle)
    assert result.readings == readings_payload(25195, checkup_readings(oracle))
    assert result.largest_raw_mib == round(raws[0].stat().st_size / 2**20, 1)


# 100 rows splits Test25205 (535 lines) and Test25209 (327 lines) into several chunks.
CHUNKED = MemoryPolicy(chunk_rows=100, chunk_min_mib=0)


def test_chunked_create_then_append_matches_an_in_memory_campaign(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    first, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws[:2])}, memory=CHUNKED)
    assert first.ok, first.error
    assert first.ingest.chunk_rows == 100

    second, _ = _process(
        raws,
        target,
        {"mode": "append", "existing": f"smb://processed/{target.name}", "delta_uris": _uris(raws[2:])},
        memory=CHUNKED,
    )

    assert second.ok, second.error
    assert second.ingest.chunk_rows == 100
    oracle = _in_memory_campaign(raws)
    _assert_same_tables(target, oracle)
    assert second.readings == readings_payload(25195, checkup_readings(oracle))
    assert sorted(path.name for path in target.parent.iterdir()) == ["cell.cellpy"]


def test_core_only_raw_keeps_steps_summary_and_readings(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    memory = MemoryPolicy(chunk_rows=100, chunk_min_mib=0, passthrough_columns=())
    result, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws)}, memory=memory)

    assert result.ok, result.error
    assert result.ingest.passthrough_columns == []
    oracle = _in_memory_campaign(raws)
    _assert_same_tables(target, oracle)
    assert result.readings == readings_payload(25195, checkup_readings(oracle))
    built_columns = set(cellpy.get(str(target)).data.raw.columns)
    assert built_columns < set(oracle.data.raw.columns)
    assert "temp_degc" in oracle.data.raw.columns and "temp_degc" not in built_columns


class CommercialClient(Client):
    """A commercial cell (``specific_basis`` null) with an absolute nominal capacity."""

    def get(self, endpoint, **params):
        row = super().get(endpoint, **params)
        return {
            **row,
            "device": 1,
            "specific_basis": None,
            "nominal_capacity_value": 0.5,
            "nominal_capacity_unit": "Ah",
        }


#: What cellpy may say while re-anchoring these raws (and on every PEC load); anything else fails.
_CELLPY_RPT_AND_LOADER_WARNINGS = (
    "matched no blocks",
    "has no finite step c_rate",
    "raw limits have not been subject for testing yet",
)


def test_create_adds_soc_columns_and_leaves_the_rest(raws, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    client = CommercialClient(raws[0])
    # The default re-anchoring looks for C/20 checkups; these raws have none, and cellpy says so.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = process_test(
            BatBaseProcessingSource(client),
            DefaultCellpyBackend(),
            25195,
            target=CellpyTargetSpec(
                target=f"smb://processed/{target.name}", mode="create", manifest_uris=_uris(raws)
            ),
            settings=ProcessSettings.from_env(
                path_map=[("smb://raw", str(raws[0].parent)), ("smb://processed", str(target.parent))],
            ),
        )
    messages = [str(w.message) for w in caught]
    if reanchor_supported():
        assert any("matched no blocks" in m for m in messages)
    assert all(any(known in m for known in _CELLPY_RPT_AND_LOADER_WARNINGS) for m in messages), messages

    assert result.ok, result.error
    # A cell-level file counts one state of charge across its tests.
    assert {k: result.soc.as_dict()[k] for k in ("added", "nominal", "carry_across_tests")} == {
        "added": True,
        "nominal": "0.5 Ah",
        "carry_across_tests": True,
    }
    # Default re-anchoring at C/20 checkups: these raws have none, so the count is unchanged
    # (and a cellpy without add_soc(reanchor=) falls back to plain SoC).
    assert result.soc.as_dict()["reanchor"]["mode"] == "rpt"
    assert result.soc.as_dict()["reanchor"].get("anchors", 0) == 0
    built = cellpy.get(str(target))
    summary = built.data.summary
    for name in ("soc_start", "soc_end", "ah_balance_start", "ah_balance_end"):
        assert name in summary.columns
    # Each test starts where the one before ended (no reset to 0 Ah per test).
    rows = summary.reset_index(drop=True)
    assert rows["ah_balance_start"].iloc[1:].to_numpy() == pytest.approx(
        rows["ah_balance_end"].iloc[:-1].to_numpy()
    )
    oracle = _in_memory_campaign(
        raws, cycle_mode="full_cell", nominal_capacity="0.5 Ah", nom_cap_specifics="absolute"
    )
    oracle.add_soc(nom_cap="0.5 Ah", nom_cap_specifics="absolute", carry_across_tests=True)
    expected = oracle.data.summary.reset_index(drop=True)
    pd.testing.assert_frame_equal(
        summary.reset_index(drop=True)[list(expected.columns)], expected, check_dtype=False
    )
    pd.testing.assert_frame_equal(
        built.data.steps.reset_index(drop=True), oracle.data.steps.reset_index(drop=True), check_dtype=False
    )
    assert len(built.data.raw) == len(oracle.data.raw)
    assert sorted(path.name for path in target.parent.iterdir()) == ["cell.cellpy"]


def test_soc_off_leaves_the_summary_without_soc(raws, tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC", "off")
    target = tmp_path / "processed" / "cell.cellpy"
    result = process_test(
        BatBaseProcessingSource(CommercialClient(raws[0])),
        DefaultCellpyBackend(),
        25195,
        target=CellpyTargetSpec(target=f"smb://processed/{target.name}", mode="create", manifest_uris=_uris(raws)),
        settings=ProcessSettings.from_env(
            path_map=[("smb://raw", str(raws[0].parent)), ("smb://processed", str(target.parent))],
        ),
    )

    assert result.ok, result.error
    assert result.soc.as_dict() == {"added": False, "reason": "CELLPY_CONNECTORS_SOC=off"}
    assert "soc_end" not in cellpy.get(str(target)).data.summary.columns


# --- #108: a raw file with no data rows ------------------------------------------------

EMPTY = Path(__file__).parent / "data" / "pec_header_only" / "Test99999.csv"


@pytest.fixture
def empty_raw(raws) -> Path:
    """A PEC file cut off after its column header: the file of a test that never started."""
    return Path(shutil.copy2(EMPTY, raws[0].parent / EMPTY.name))


def _skipped(*paths):
    return [{"uri": uri, "reason": "no data rows"} for uri in _uris(paths)]


@pytest.mark.parametrize("at", [0, 1, 3], ids=["first", "middle", "last"])
def test_create_skips_a_raw_file_with_no_data_rows(raws, empty_raw, tmp_path, at):
    manifest = list(raws)
    manifest.insert(at, empty_raw)
    target = tmp_path / "processed" / "cell.cellpy"
    result, client = _process(raws, target, {"mode": "create", "manifest_uris": _uris(manifest)})

    assert result.ok, result.error
    assert result.skipped_raw == _skipped(empty_raw)
    assert sorted(item["uri"] for item in result.raw_inputs) == sorted(_uris(manifest))
    oracle = _in_memory_campaign(raws)
    _assert_same_tables(target, oracle)
    assert result.readings == readings_payload(25195, checkup_readings(oracle))
    assert client.posted[0]["readings"] == result.readings


def test_rebuild_skips_a_raw_file_with_no_data_rows(raws, empty_raw, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    created, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws[:2])})
    assert created.ok, created.error

    rebuilt, _ = _process(raws, target, {"mode": "rebuild", "manifest_uris": _uris([*raws, empty_raw])})

    assert rebuilt.ok, rebuilt.error
    assert rebuilt.skipped_raw == _skipped(empty_raw)
    _assert_same_tables(target, _in_memory_campaign(raws))


def test_append_skips_a_new_raw_file_with_no_data_rows(raws, empty_raw, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    created, _ = _process(raws, target, {"mode": "create", "manifest_uris": _uris(raws[:2])})
    assert created.ok, created.error

    appended, _ = _process(
        raws,
        target,
        {"mode": "append", "existing": f"smb://processed/{target.name}", "delta_uris": _uris([empty_raw, raws[2]])},
    )

    assert appended.ok, appended.error
    assert appended.skipped_raw == _skipped(empty_raw)
    _assert_same_tables(target, _in_memory_campaign(raws))


def test_a_build_with_only_empty_raw_files_fails_and_writes_nothing(raws, empty_raw, tmp_path):
    second = Path(shutil.copy2(empty_raw, empty_raw.with_name("Test99998.csv")))
    target = tmp_path / "processed" / "cell.cellpy"
    target.parent.mkdir()
    result, client = _process(raws, target, {"mode": "create", "manifest_uris": _uris([empty_raw, second])})

    assert result.error == "ProcessingError: Test 25195: no raw file has data rows: Test99999.csv, Test99998.csv"
    assert result.skipped_raw == _skipped(empty_raw, second)
    assert client.posted == []
    assert list(target.parent.iterdir()) == []


def test_a_single_empty_raw_file_still_fails_in_cellpy(raws, empty_raw, tmp_path):
    target = tmp_path / "processed" / "cell.cellpy"
    result, client = _process(raws, target, {"mode": "create", "manifest_uris": _uris([empty_raw])})

    assert result.error is not None
    # cellpy 2.2 / 2.3, 2.4, and 2.5
    assert result.error.startswith(
        (
            "OSError: Could not read any data from ",
            "LoaderError: pec_csv: no data rows in ",
            "EmptyRawFile: pec_csv: no data rows in ",
        )
    )
    assert result.skipped_raw == []
    assert client.posted == []


def test_default_has_rows_is_false_only_for_cellpys_no_data_error(raws, empty_raw, tmp_path):
    placeholder = tmp_path / "placeholder.csv"
    placeholder.write_text("raw")  # cellpy fails on it, but not with "no data": the build reports that

    assert default_has_rows(empty_raw, "pec_csv") is False
    assert default_has_rows(raws[0], "pec_csv") is True
    assert default_has_rows(placeholder, "pec_csv") is True


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("pec_csv: no data rows in /raw/Test1.csv", True),
        ("pec_csv: could not read /raw/no data rows in/Test1.csv: bad header", False),
    ],
)
def test_no_data_error_from_cellpy_2_4(message, expected):
    """cellpy 2.4 raises its own LoaderError instead of the OSError of 2.2 and 2.3."""
    assert is_no_data_error(LoaderError(message)) is expected
    assert is_no_data_error(ValueError(message)) is False


def test_the_no_data_probe_hides_only_the_missing_metadata_warning(monkeypatch):
    """The probe loads without cell metadata on purpose; cellpy 2.4 warns about that."""

    def fake_get(*args, **kwargs):
        warnings.warn("No nominal_capacity given for this cell; its C-rates use ...", UserWarning, stacklevel=2)
        warnings.warn("something else", UserWarning, stacklevel=2)

    monkeypatch.setattr(cellpy, "get", fake_get)
    with pytest.warns(UserWarning) as caught:
        assert default_has_rows(Path("Test1.csv"), "pec_csv") is True
    assert [str(w.message) for w in caught] == ["something else"]
