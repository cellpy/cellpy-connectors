"""BatBase cell metadata into cellpy.get during process (#25).

The mapping and the wiring are tested offline with a fake BatBase client. The
CE / C-rate tests load a synthetic PEC file with real cellpy: a 64 Ah
commercial cell cycled at C/4 (16 A) with 99.75 % coulombic efficiency.
"""

from __future__ import annotations

import importlib.util
import json
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from cellpy_connectors.batbase.metadata import cell_metadata
from cellpy_connectors.batbase.processing import BatBaseProcessingSource
from cellpy_connectors.processing.backend import DefaultCellpyBackend
from cellpy_connectors.processing.cellmeta import CellMetadata, apply_cell_meta
from cellpy_connectors.processing.files import default_stamp, stamp_meta_document
from cellpy_connectors.processing.ingest import CellpyTargetSpec
from cellpy_connectors.processing.paths import parse_path_map
from cellpy_connectors.processing.pipeline import ProcessSettings, process_test

PEC_HEADER_SOURCE = Path(__file__).parent / "data" / "pec_multiple_tests" / "Test25209.csv"
COMMERCIAL_KWARGS = {"cycle_mode": "full_cell", "nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute"}


def _commercial(**extra):
    row = {
        "id": 1,
        "device": 42,
        "label": "LGV JP3_SK05A30027",
        "test_mode": "n",
        "nominal_capacity_value": 64.0,
        "nominal_capacity_unit": "Ah",
        "specific_basis": None,
    }
    row.update(extra)
    return row


def _in_house(basis=None, **extra):
    row = {
        "id": 2,
        "device": 7,
        "label": "20250925_siba001_01_hcicc_lif",
        "test_mode": "i",
        "nominal_capacity_value": 372.0,
        "nominal_capacity_unit": "mAh/g",
        "specific_basis": {
            "electrode": "negative_electrode",
            "mass": 1.2,
            "mass_unit": "mg",
            "area": 1.54,
            "area_unit": "cm2",
        }
        if basis is None
        else basis,
    }
    row.update(extra)
    return row


# -- mapping ------------------------------------------------------------------


def test_commercial_full_cell_gets_absolute_nominal_capacity_and_no_mass():
    found = cell_metadata(_commercial())
    assert found.get_kwargs == COMMERCIAL_KWARGS
    assert found.meta == {"cell_name": "LGV JP3_SK05A30027"}


def test_commercial_cell_ignores_specific_nominal_capacity_and_test_mode():
    # BatBase stores mAh/g on cell tests; with no mass that is no basis for a C-rate.
    found = cell_metadata(_commercial(nominal_capacity_unit="mAh/g", nominal_capacity_value=150, test_mode="i"))
    assert found.get_kwargs == {"cycle_mode": "full_cell"}
    assert cell_metadata(_commercial(nominal_capacity_value=64000, nominal_capacity_unit="mAh")).get_kwargs == {
        "cycle_mode": "full_cell",
        "nominal_capacity": "64000.0 mAh",
        "nom_cap_specifics": "absolute",
    }


def test_in_house_anode_half_cell_uses_specific_basis():
    found = cell_metadata(_in_house())
    assert found.get_kwargs == {
        "cycle_mode": "anode",
        "mass": "1.2 mg",
        "area": "1.54 cm**2",
        "nominal_capacity": "372.0 mAh/g",
        "nom_cap_specifics": "gravimetric",
    }
    assert found.meta == {"cell_name": "20250925_siba001_01_hcicc_lif"}


def test_in_house_normal_mode_and_full_cell_topology():
    assert cell_metadata(_in_house(test_mode="n")).get_kwargs["cycle_mode"] == "cathode"
    assert cell_metadata(_in_house(test_mode="")).get_kwargs["cycle_mode"] == "cathode"
    assert cell_metadata(_in_house(test_mode="n", cell_type="fc")).get_kwargs["cycle_mode"] == "full_cell"


def test_in_house_nominal_capacity_needs_its_basis():
    no_mass = cell_metadata(_in_house(basis={"electrode": "positive_electrode", "mass": None, "area": 1.54, "area_unit": "cm2"}))
    assert "mass" not in no_mass.get_kwargs
    assert "nominal_capacity" not in no_mass.get_kwargs
    areal = cell_metadata(
        _in_house(
            basis={"electrode": "positive_electrode", "mass": 0, "area": 1.54, "area_unit": "cm2"},
            nominal_capacity_value=2.5,
            nominal_capacity_unit="mAh/cm2",
        )
    )
    assert areal.get_kwargs["nominal_capacity"] == "2.5 mAh/cm**2"
    assert areal.get_kwargs["nom_cap_specifics"] == "areal"
    energy = cell_metadata(_in_house(nominal_capacity_unit="mWh/g"))
    assert "nominal_capacity" not in energy.get_kwargs


def test_in_house_basis_nominal_fallback():
    basis = {"electrode": "negative_electrode", "mass": 1.2, "mass_unit": "mg", "nominal_gravimetric": 360}
    found = cell_metadata(_in_house(basis=basis, nominal_capacity_value=None))
    assert found.get_kwargs["nominal_capacity"] == "360.0 mAh/g"


def test_missing_metadata_falls_back_to_cellpy_defaults():
    assert cell_metadata({"id": 1, "files": []}) == CellMetadata(external_source="batbase")
    # Older BatBase: no specific_basis key at all.
    old = _commercial()
    del old["specific_basis"]
    assert cell_metadata(old).get_kwargs == {}
    assert cell_metadata(_commercial(device=None)).get_kwargs == {}
    assert cell_metadata(_commercial(label="  ")).meta == {}


def test_cellpy_meta_block_wins_key_by_key():
    row = _commercial(
        nominal_capacity_unit="mAh/g",
        cellpy_meta={"nominal_capacity": "64.0 Ah", "nom_cap_specifics": "absolute", "cell_name": "SK05A30027", "cell_type": "LGV JP3", "mass": None},
    )
    found = cell_metadata(row)
    assert found.get_kwargs == COMMERCIAL_KWARGS
    assert found.meta == {"cell_name": "SK05A30027", "cell_type": "LGV JP3"}
    assert found.external_id is None


def test_cellpy_meta_maps_data_id_and_external_ids():
    row = _commercial(
        cellpy_meta={
            "data_id": "20240806_LGV JP3_SK05A30027_oth_01",
            "external_test_id": "PEC-42",
            "id": 25195,
            "cell_name": "SK05A30027",
        },
    )
    found = cell_metadata(row)
    assert found.meta["uuid"] == "20240806_LGV JP3_SK05A30027_oth_01"
    assert found.meta["source_uuid"] == "PEC-42"
    assert found.meta["cell_name"] == "SK05A30027"
    assert found.external_id == "25195"
    assert "data_id" not in found.meta
    assert "id" not in found.meta


def test_apply_cell_meta_sets_known_fields_only():
    common = SimpleNamespace(cell_name="Test13310", cell_type=None)
    test_dependent = SimpleNamespace(channel_index=None)
    provenance: dict = {}
    cell = SimpleNamespace(
        data=SimpleNamespace(
            meta_common=common,
            meta_test_dependent=test_dependent,
            _provenance=provenance,
            external_links={},
        )
    )
    apply_cell_meta(
        cell,
        {"cell_name": "LGV JP3_SK05A30027", "channel_index": "3", "uuid": "data-id-1", "unknown": 1},
        external_id="99",
        external_source="batbase",
    )
    assert common.cell_name == "LGV JP3_SK05A30027"
    assert test_dependent.channel_index == "3"
    assert not hasattr(common, "unknown")
    assert provenance["uuid"] == "data-id-1"
    assert "unknown" not in provenance
    assert cell.data.external_links["batbase"].external_id == "99"
    apply_cell_meta("not-a-cell", {"cell_name": "x"})


def test_stamp_meta_document_sets_existing_keys_in_every_test():
    document = {
        "cell": {"cell_type": "standard", "nom_cap": 64.0},
        "tests": {
            "0": {"test_id": 0, "cell_name": "Test13310", "uuid": None, "cell": {"cell_type": "standard"}},
            "1": {"test_id": 1, "cell_name": "Test13311", "uuid": None, "cell": {"cell_type": "standard"}},
        },
        "cellpy_units": {"nominal_capacity": "Ah"},
    }
    stamp_meta_document(
        document,
        {"cell_name": "LGV JP3_SK05A30027", "cell_type": "LGV JP3", "uuid": "data-0", "unknown": 1},
        external_id="10",
        external_source="batbase",
    )
    assert [test["cell_name"] for test in document["tests"].values()] == ["LGV JP3_SK05A30027"] * 2
    assert [test["uuid"] for test in document["tests"].values()] == ["data-0"] * 2
    assert document["cell"] == {"cell_type": "LGV JP3", "nom_cap": 64.0}
    assert [test["cell"]["cell_type"] for test in document["tests"].values()] == ["LGV JP3"] * 2
    assert document["cellpy_units"] == {"nominal_capacity": "Ah"}
    assert document["external_links"]["batbase"]["external_id"] == "10"
    assert "unknown" not in str(document)


def test_stamp_meta_document_keeps_sibling_identity_keys():
    document = {
        "cell": {"cell_type": "standard"},
        "tests": {
            "0": {"test_id": 0, "cell_name": "old-0", "uuid": "uuid-0", "cell": {"cell_type": "standard"}},
            "1": {"test_id": 1, "cell_name": "old-1", "uuid": "uuid-1", "cell": {"cell_type": "standard"}},
        },
    }
    stamp_meta_document(
        document,
        {"cell_name": "owner", "uuid": "owner-data-id", "cell_type": "LGV JP3"},
        compact_test_ids={0},
    )
    assert document["tests"]["0"]["cell_name"] == "owner"
    assert document["tests"]["0"]["uuid"] == "owner-data-id"
    assert document["tests"]["1"]["cell_name"] == "old-1"
    assert document["tests"]["1"]["uuid"] == "uuid-1"
    assert document["tests"]["0"]["cell"]["cell_type"] == "LGV JP3"
    assert document["tests"]["1"]["cell"]["cell_type"] == "LGV JP3"


# -- wiring (fake client, fake loaders) -------------------------------------


class FakeClient:
    def __init__(self, row):
        self.row = row
        self.posted = []

    def get(self, endpoint, **params):
        return self.row

    def post(self, endpoint, payload):
        self.posted.append(payload)
        return {"created": len(payload["readings"]), "updated": 0}


def _with_files(row, *names):
    return {**row, "files": [{"uri": f"smb://raw/{name}", "kind": "raw", "order": i, "instrument_loader": "pec_csv"} for i, name in enumerate(names)]}


def _raws(tmp_path, *names):
    for name in names:
        (tmp_path / name).write_text(name)
    return parse_path_map(f"smb://raw={tmp_path}")


def test_single_file_load_gets_metadata(tmp_path):
    path_map = _raws(tmp_path, "Test13310.csv")
    calls = []
    cell = SimpleNamespace(data=SimpleNamespace(meta_common=SimpleNamespace(cell_name="Test13310"), meta_test_dependent=None))

    def load(paths, loader, **kwargs):
        calls.append((paths, loader, kwargs))
        return cell

    result = process_test(
        BatBaseProcessingSource(FakeClient(_with_files(_commercial(), "Test13310.csv"))),
        DefaultCellpyBackend(load=load),
        1,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=path_map, dry_run=True),
    )
    assert result.ok, result.error
    assert calls == [([tmp_path / "Test13310.csv"], "pec_csv", COMMERCIAL_KWARGS)]
    assert cell.data.meta_common.cell_name == "LGV JP3_SK05A30027"


def test_streamed_create_and_append_get_metadata_and_stamp(tmp_path):
    names = ("Test13310.csv", "Test13311.csv", "Test13387.csv")
    path_map = _raws(tmp_path, *names)
    existing = tmp_path / "SK05A30027.cellpy"
    existing.write_bytes(b"old")
    builds, appends, stamps = [], [], []

    def build(paths, loader, out, mode, **kwargs):
        builds.append((mode, kwargs))
        out.write_bytes(b"built")

    def append(old, paths, loader, out, **kwargs):
        appends.append(kwargs)
        out.write_bytes(b"appended")
        return ["Test13387.csv"]

    hooks = dict(
        load=lambda *a, **k: pytest.fail("in-memory load"),
        build=build,
        append=append,
        open_built=lambda path: "cell",
        stamp=lambda path, meta, **kw: stamps.append((path.read_bytes(), meta)),
        has_rows=lambda path, loader: True,
    )
    client = FakeClient(_with_files(_commercial(), names[0]))
    create = CellpyTargetSpec(target=str(tmp_path / "out.cellpy"), mode="create", manifest_uris=tuple(f"smb://raw/{n}" for n in names[:2]))
    assert process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(**hooks),
        1,
        target=create,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=path_map),
    ).ok
    add = CellpyTargetSpec(target=str(tmp_path / "out2.cellpy"), mode="append", existing=str(existing), delta_uris=(f"smb://raw/{names[2]}",))
    assert process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(**hooks),
        1,
        target=add,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=path_map),
    ).ok
    continuation = _with_files(_commercial(), *names[:2])
    assert process_test(
        BatBaseProcessingSource(FakeClient(continuation)),
        DefaultCellpyBackend(**hooks),
        1,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=path_map, dry_run=True),
    ).ok

    assert builds == [("campaign", COMMERCIAL_KWARGS), ("continuation", COMMERCIAL_KWARGS)]
    assert appends == [COMMERCIAL_KWARGS]
    meta = {"cell_name": "LGV JP3_SK05A30027"}
    assert stamps == [(b"built", meta), (b"appended", meta), (b"built", meta)]


def test_no_metadata_keeps_the_old_calls(tmp_path):
    path_map = _raws(tmp_path, "a.csv")
    row = _with_files({"id": 1}, "a.csv")
    result = process_test(
        BatBaseProcessingSource(FakeClient(row)),
        DefaultCellpyBackend(load=lambda paths, loader: "cell", stamp=lambda *a, **kw: pytest.fail("nothing to stamp")),
        1,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=path_map, dry_run=True),
    )
    assert result.ok, result.error


# -- real cellpy: wrong CE / C-rate without metadata, right with it ---------


def _hms(seconds: float) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{int(hours):02d}:{int(minutes):02d}:{secs:06.3f}"


def write_pec_cycles(path: Path, *, cycles=3, amps=16.0, minutes=10, efficiency=0.9975, start=datetime(2026, 1, 9, 15)) -> Path:
    """A PEC csv: rest, charge at ``amps``, rest, discharge at ``amps * efficiency``."""
    header = PEC_HEADER_SOURCE.read_text().splitlines()[:46]
    stamp = start.strftime("%m/%d/%Y %H:%M:%S")
    rows, seconds, step = [], 0.0, 0
    for cycle in range(1, cycles + 1):
        charged = discharged = 0.0
        for name, current, points in (("Rest", 0.0, 3), ("Charge", amps, minutes), ("Rest", 0.0, 3), ("Discharge", -amps * efficiency, minutes)):
            step += 1
            for i in range(points):
                seconds += 60
                charged += max(current, 0) * 1000 / 60
                discharged += max(-current, 0) * 1000 / 60
                voltage = 3.7 + 0.001 * i * (1 if current > 0 else -1 if current < 0 else 0)
                now = (start + timedelta(seconds=seconds)).strftime("%m/%d/%Y %H:%M:%S")
                rows.append(
                    f"25209,1,ACT4,014,1,X,{step},{name},{cycle},{_hms(seconds)},{_hms(seconds)},0,"
                    f"00:00:00.000,00:00:00.000,{now},{stamp},{voltage},{current},"
                    f"{charged:.3f},{discharged:.3f},0,0,1" + "," * 13
                )
    path.write_text("\n".join(header + rows) + "\n")
    return path


@pytest.fixture
def cellpy():
    module = pytest.importorskip("cellpy")
    pytest.importorskip("cellpy.readers.streaming")
    return module


def _summary(cell):
    return cell.data.summary[["coulombic_efficiency", "charge_c_rate", "discharge_c_rate"]]


def _process_real(tmp_path, row, names, spec=None):
    folder = tmp_path / "raw"
    folder.mkdir(exist_ok=True)
    for i, name in enumerate(names):
        write_pec_cycles(folder / name, start=datetime(2026, 1, 9 + i, 15))
    target = tmp_path / "SK05A30027.cellpy"
    spec = spec or CellpyTargetSpec(target=str(target))
    client = FakeClient(_with_files(row, names[0]))
    result = process_test(
        BatBaseProcessingSource(client),
        DefaultCellpyBackend(),
        1,
        target=spec,
        extract=lambda c: [],
        settings=ProcessSettings.from_env(path_map=parse_path_map(f"smb://raw={folder}")),
    )
    assert result.ok, result.error
    return target


def test_without_metadata_cellpys_defaults_apply_and_c_rate_is_absurd(cellpy, tmp_path):
    """The behaviour reported in #25: BatBase rows without cell metadata.

    cellpy 2.4 loads PEC files as full cells by default (jepegit/cellpy#1248);
    before that the default was ``anode``, which inverts the coulombic efficiency.
    """
    full_cell_default = importlib.util.find_spec("cellpy.config.profiles") is not None
    old_row = {"id": 1, "label": None}
    target = _process_real(tmp_path, old_row, ["Test13310.csv"])
    cell = cellpy.get(str(target))
    summary = _summary(cell)
    assert cell.cycle_mode == ("full_cell" if full_cell_default else "anode")
    expected_ce = 99.75 if full_cell_default else 100.25
    assert summary["coulombic_efficiency"].iloc[0] == pytest.approx(expected_ce, abs=0.01)
    assert summary["charge_c_rate"].iloc[0] > 1e3  # really C/4; how far off depends on cellpy's default unit


def test_commercial_metadata_fixes_ce_and_c_rate_single_file(cellpy, tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "off")  # not under test; the fixture has no C/20 checkup
    target = _process_real(tmp_path, _commercial(), ["Test13310.csv"])
    cell = cellpy.get(str(target))
    summary = _summary(cell)
    assert cell.cycle_mode == "full_cell"
    assert cell.cell_name == "LGV JP3_SK05A30027"
    assert cell.data.meta_common.nom_cap == pytest.approx(64.0)
    assert cell.data.meta_common.nom_cap_specifics == "absolute"
    assert summary["coulombic_efficiency"].tolist() == pytest.approx([99.75] * 3, abs=0.01)
    assert summary["charge_c_rate"].tolist() == pytest.approx([0.25] * 3, abs=1e-3)
    assert summary["discharge_c_rate"].tolist() == pytest.approx([0.249] * 3, abs=1e-3)


def test_commercial_metadata_fixes_ce_and_c_rate_cell_level(cellpy, tmp_path, monkeypatch):
    monkeypatch.setenv("CELLPY_CONNECTORS_SOC_REANCHOR", "off")  # not under test; the fixture has no C/20 checkup
    names = ["Test13310.csv", "Test13311.csv"]
    target = tmp_path / "SK05A30027.cellpy"
    spec = CellpyTargetSpec(target=str(target), mode="create", manifest_uris=tuple(f"smb://raw/{n}" for n in names))
    _process_real(tmp_path, _commercial(), names, spec=spec)
    cell = cellpy.get(str(target))
    summary = _summary(cell)
    assert cell.cycle_mode == "full_cell"
    assert cell.cell_name == "LGV JP3_SK05A30027"
    assert len(summary) == 6
    assert summary["coulombic_efficiency"].tolist() == pytest.approx([99.75] * 6, abs=0.01)
    assert summary["charge_c_rate"].tolist() == pytest.approx([0.25] * 6, abs=1e-3)
    assert len(cell.data.raw) == len(cellpy.get(str(tmp_path / "raw" / names[0]), instrument="pec_csv").data.raw) * 2
    document = _meta_json(target)
    assert document["cellpy_units"]["nominal_capacity"] == "Ah"
    assert document["cell"]["nom_cap"] == pytest.approx(64.0)
    assert document["cell"]["nom_cap_specifics"] == "absolute"
    assert [test["cell_name"] for test in document["tests"].values()] == ["LGV JP3_SK05A30027"] * 2


def _meta_json(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("meta.json"))


def _members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name != "meta.json"}


def test_stamping_a_streamed_build_keeps_its_units(cellpy, tmp_path):
    """Only cell_name changes; cellpy_units, nominal capacity and provenance stay as built."""
    from cellpy.readers import streaming

    raws = [write_pec_cycles(tmp_path / f"Test1331{i}.csv", start=datetime(2026, 1, 9 + i, 15)) for i in range(2)]
    built = tmp_path / "build.cellpy"
    streaming.build_cellpy_file([str(p) for p in raws], built, mode="campaign", instrument="pec_csv", **COMMERCIAL_KWARGS)
    before, members = _meta_json(built), _members(built)

    default_stamp(built, {"cell_name": "LGV JP3_SK05A30027"})

    after = _meta_json(built)
    assert after["cellpy_units"] == before["cellpy_units"]
    assert after["cellpy_units"]["nominal_capacity"] == "Ah"
    assert after["loaded_from"] == before["loaded_from"]
    assert [test["cell_name"] for test in after["tests"].values()] == ["LGV JP3_SK05A30027"] * 2
    for test in after["tests"].values():
        test["cell_name"] = None
    for test in before["tests"].values():
        test["cell_name"] = None
    assert after == before
    assert _members(built) == members
    assert not list(tmp_path.glob(".*.meta.cellpy"))
    cell = cellpy.get(str(built))
    assert cell.cell_name == "LGV JP3_SK05A30027"
    assert cell.data.meta_common.nom_cap_specifics == "absolute"
