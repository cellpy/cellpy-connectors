"""`processing.files.replace_zip_member`: rewrite one member of a ``.cellpy`` zip (#72); `is_no_data_error` (#108). No cellpy."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from cellpy_connectors.errors import ProcessingError
from cellpy_connectors.processing.files import V9_META_JSON, default_stamp, is_no_data_error, replace_zip_member

#: (name, bytes, compression) of the members of a small test zip, in order.
MEMBERS = [
    ("data/raw.parquet", b"raw-bytes" * 1000, zipfile.ZIP_STORED),
    (V9_META_JSON, b'{"tests": {"1": {"test_id": 1, "cell_name": "old"}}}', zipfile.ZIP_DEFLATED),
    ("data/summary.parquet", b"summary-bytes" * 1000, zipfile.ZIP_DEFLATED),
]


def _zip(path: Path, members: list[tuple[str, bytes, int]] = MEMBERS) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data, compression in members:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 2, 3, 4, 6))
            info.compress_type = compression
            archive.writestr(info, data)
    return path


def _members(path: Path) -> list[tuple[str, tuple[int, ...], int, bytes]]:
    with zipfile.ZipFile(path) as archive:
        return [(i.filename, i.date_time, i.compress_type, archive.read(i)) for i in archive.infolist()]


def _leftovers(folder: Path, keep: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p != keep)


def test_replaces_the_member_from_its_old_bytes(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy")
    seen = []

    def new_content(old: bytes) -> bytes:
        seen.append(old)
        return b"summary-new"

    replace_zip_member(path, "data/summary.parquet", new_content, tag="soc")

    assert seen == [MEMBERS[2][1]]
    assert dict((name, data) for name, *_rest, data in _members(path))["data/summary.parquet"] == b"summary-new"
    assert _leftovers(tmp_path, path) == []


def test_other_members_keep_bytes_date_compression_and_order(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy")
    before = _members(path)

    replace_zip_member(path, V9_META_JSON, lambda old: old.decode().replace("old", "new"), tag="meta")

    after = _members(path)
    assert [m[0] for m in after] == [m[0] for m in before]
    assert after[0] == before[0] and after[2] == before[2]
    name, date_time, compression, data = after[1]
    assert (name, date_time, compression) == before[1][:3], "the replaced member keeps its ZipInfo"
    assert data == b'{"tests": {"1": {"test_id": 1, "cell_name": "new"}}}'


def test_a_failure_leaves_the_file_and_no_temporary(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy")
    original = path.read_bytes()

    def boom(old: bytes) -> bytes:
        raise ValueError("cannot rewrite")

    with pytest.raises(ValueError, match="cannot rewrite"):
        replace_zip_member(path, V9_META_JSON, boom, tag="meta")

    assert path.read_bytes() == original
    assert _leftovers(tmp_path, path) == []


def test_a_missing_member_is_reported(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy", MEMBERS[:1])
    original = path.read_bytes()

    with pytest.raises(ProcessingError, match=r"cell\.cellpy has no data/summary\.parquet"):
        replace_zip_member(path, "data/summary.parquet", lambda old: b"x", tag="soc")

    assert path.read_bytes() == original
    assert _leftovers(tmp_path, path) == []


def test_stamp_without_meta_json_is_reported(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy", [MEMBERS[0], MEMBERS[2]])

    with pytest.raises(ProcessingError, match=r"has no meta\.json"):
        default_stamp(path, {"cell_name": "LGV JP3_SK05A30027"})


def test_stamp_rewrites_only_meta_json(tmp_path: Path) -> None:
    path = _zip(tmp_path / "cell.cellpy")
    before = _members(path)

    default_stamp(path, {"cell_name": "LGV JP3_SK05A30027"})

    after = _members(path)
    assert after[0] == before[0] and after[2] == before[2]
    assert json.loads(after[1][3]) == {"tests": {"1": {"test_id": 1, "cell_name": "LGV JP3_SK05A30027"}}}


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (OSError("Could not read any data from /raw/Test1.csv. Aborting."), True),
        (OSError("Could not read /raw/Test1.csv. Loader returned None. Aborting."), True),
        (OSError("Could not detect PEC header row in /raw/Test1.csv"), False),
        (OSError("Could not read /raw/Test1.csv: permission denied"), False),
        (FileNotFoundError("Could not read any data from x"), True),  # an OSError subclass
        (ValueError("Could not read any data from /raw/Test1.csv. Aborting."), False),
        (RuntimeError("boom"), False),
    ],
)
def test_is_no_data_error_matches_only_cellpys_no_data_messages(exc, expected):
    assert is_no_data_error(exc) is expected
