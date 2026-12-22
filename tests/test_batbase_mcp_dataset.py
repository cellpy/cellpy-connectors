"""``bb_dataset_columns`` and ``bb_export_dataset`` (BatBase #1443): the CSV, its name, its folder.

Offline: a fake client answers in the shape of BatBase's ``src/api/dataset.py``.
"""

from __future__ import annotations

import asyncio
import csv
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver.exceptions import ToolError

from cellpy_connectors.batbase.mcp import common
from cellpy_connectors.batbase.mcp.server import build_server
from cellpy_connectors.errors import ConnectorError

TOOLS = {"bb_dataset_columns", "bb_export_dataset"}
COLUMNS = ["sheet_id", "sheet_name", "sheet_porosity", "hidden_parts"]
OFFERED = [
    {"name": "sheet_id", "unit": "", "type": "integer", "description": "Id."},
    {"name": "sheet_porosity", "unit": "%", "type": "number", "description": "Porosity."},
    {"name": "sheet_density", "unit": "g/cm³", "type": "number", "description": "Density."},
]


class FakeClient:
    """Serves ``pages`` of rows, and records every question."""

    def __init__(self, *pages: list[list[Any]]):
        self.pages = pages or ([],)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get(self, endpoint: str, **params: Any) -> Any:
        self.calls.append((endpoint, params))
        if endpoint == "dataset/columns":
            return {"per": params["per"], "columns": OFFERED}
        page = params["page"]
        return {
            "per": params["per"],
            "count": sum(map(len, self.pages)),
            "next": "http://bb.test/api/dataset/?page=2" if page < len(self.pages) else None,
            "columns": COLUMNS,
            "rows": self.pages[page - 1],
        }


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "not" / "there yet"
    monkeypatch.setenv("BATBASE_MCP_EXPORT_DIR", str(folder))
    return folder


@pytest.fixture
def ask(folder, monkeypatch) -> Callable[..., Any]:
    server = build_server(local_files=True)

    def call(client: Any, tool: str = "bb_export_dataset", **arguments: Any) -> Any:
        monkeypatch.setattr(common, "client_for", lambda headers=None, **kw: client)
        return server._tool_manager.get_tool(tool).fn(None, **arguments)

    return call


def read(path: str) -> list[list[str]]:
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.reader(file))


def test_all_pages_end_up_in_one_file(ask, folder):
    client = FakeClient([[1, "A", 40.5, None], [2, "B", None, None]], [[3, "Ø", 30.0, "slurry"]])
    answer = ask(client, per="sheet", project=7, columns=" sheet_name ", filename="porosity.csv")
    assert Path(answer["path"]) == (folder / "porosity.csv").resolve()
    assert read(answer["path"]) == [
        COLUMNS,
        ["1", "A", "40.5", ""],
        ["2", "B", "", ""],
        ["3", "Ø", "30.0", "slurry"],
    ]
    assert answer["row_count"] == 3
    assert answer["columns"] == COLUMNS
    assert answer["units"] == {"sheet_porosity": "%"}
    assert answer["empty_columns"] == []
    asked = {"per": "sheet", "project": 7, "columns": "sheet_name"}
    assert client.calls[:2] == [("dataset", {**asked, "page": 1}), ("dataset", {**asked, "page": 2})]


def test_first_rows_and_empty_columns(ask):
    answer = ask(FakeClient([[n, "S", None, None] for n in range(8)]))
    assert answer["first_rows"] == [[n, "S", None, None] for n in range(5)]
    assert answer["empty_columns"] == ["sheet_porosity", "hidden_parts"]
    assert Path(answer["path"]).name.startswith("batbase-test-")


def test_an_existing_file_is_never_overwritten(ask, folder):
    folder.mkdir(parents=True)
    (folder / "mine.csv").write_text("keep me")
    names = [Path(ask(FakeClient(), filename="mine")["path"]).name for _ in range(2)]
    assert names == ["mine-2.csv", "mine-3.csv"]
    assert (folder / "mine.csv").read_text() == "keep me"


@pytest.mark.parametrize("name", ["../up", "a/b", "a\\b", "/etc/x", "C:x", "..", ".hidden", "~x", "a\nb", "a" * 200])
def test_a_filename_cannot_leave_the_folder(ask, folder, name):
    client = FakeClient()
    with pytest.raises(ToolError, match="plain name"):
        ask(client, filename=name)
    assert client.calls == [] and not folder.exists()


@pytest.mark.parametrize("text", ["=HYPERLINK(1)", "+1", "-1", "@x", "\t=1"])
def test_text_that_looks_like_a_formula_is_defused(ask, text):
    rows = read(ask(FakeClient([[-1, text, -2.5, None]]))["path"])
    assert rows[1] == ["-1", "'" + text, "-2.5", ""]


def test_a_folder_that_cannot_be_written_is_an_error(ask, folder):
    folder.parent.mkdir(parents=True)
    folder.write_text("a file, not a folder")
    with pytest.raises(ToolError, match="Could not write"):
        ask(FakeClient())


def test_an_older_batbase_and_other_errors(ask):
    class Failing:
        def __init__(self, status: int):
            self.status = status

        def get(self, endpoint: str, **params: Any) -> Any:
            raise ConnectorError("BatBase says no", status_code=self.status)

    with pytest.raises(ToolError, match="newer version"):
        ask(Failing(404))
    with pytest.raises(ToolError, match="BatBase says no"):
        ask(Failing(400))


def test_an_unexpected_answer_is_an_error(ask):
    class Odd:
        def get(self, endpoint: str, **params: Any) -> Any:
            return []

    with pytest.raises(ToolError, match="Unexpected answer"):
        ask(Odd(), tool="bb_dataset_columns")


def test_columns_are_passed_through(ask):
    assert ask(FakeClient(), tool="bb_dataset_columns", per="sheet") == {"per": "sheet", "columns": OFFERED}


def test_only_a_local_server_has_the_tools():
    remote, local = build_server(), build_server(local_files=True)
    assert not TOOLS & {t.name for t in asyncio.run(remote.list_tools())}
    assert "bb_export_dataset" not in remote.instructions
    tools = {t.name: t for t in asyncio.run(local.list_tools())}
    assert set(tools) >= TOOLS
    assert "bb_export_dataset" in local.instructions
    assert tools["bb_export_dataset"].annotations.read_only_hint is False
    assert tools["bb_export_dataset"].annotations.destructive_hint is False
