"""`batbase/mcp/common.py`: paging, row helpers and the tool wrapper, branch by branch (#93).

A fake client serves DRF-style pages and records each ``get``. Written before
#93's refactor of ``list_page``, on the code as it was.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("mcp")

from cellpy_connectors.batbase.mcp import common
from cellpy_connectors.errors import ConnectorError


class Pages:
    """A DRF list endpoint over ``rows``, ``size`` per page; ``count`` can be overridden or left out."""

    def __init__(self, rows: list[Any], size: int, count: Any = "auto", missing_page_404: bool = True) -> None:
        self.rows, self.size, self.count, self.missing_page_404 = rows, size, count, missing_page_404
        self.pages: list[int] = []

    def get(self, endpoint: str, **params: Any) -> Any:
        page = int(params["page"])
        self.pages.append(page)
        start = (page - 1) * self.size
        if start >= len(self.rows) and page > 1 and self.missing_page_404:
            raise ConnectorError("Invalid page.", status_code=404)
        payload: dict[str, Any] = {
            "next": f"?page={page + 1}" if start + self.size < len(self.rows) else None,
            "results": self.rows[start : start + self.size],
        }
        if self.count == "auto":
            payload["count"] = len(self.rows)
        elif self.count is not None:
            payload["count"] = self.count
        return payload


def _ids(rows: list[Any]) -> list[int]:
    return [row["id"] for row in rows]


ROWS = [{"id": i} for i in range(1, 12)]  # 11 rows


# -- the window: logical page -> API pages --------------------------------------------


@pytest.mark.parametrize(
    ("page", "size", "ids", "api_pages", "has_next"),
    [
        (1, 2, [1, 2], [1], True),  # inside API page 1
        (2, 2, [3, 4], [1], True),  # skip 2 on API page 1
        (2, 3, [4, 5, 6], [1, 2], True),  # skip 3 on API page 1 (4 rows), then API page 2
        (3, 4, [9, 10, 11], [3], False),  # the last rows; API page 3 has no next, so no more calls
        (1, 11, list(range(1, 12)), [1, 2, 3], False),  # every row, three API pages
        (6, 2, [11], [3], False),  # the last page is short
    ],
)
def test_logical_pages_map_onto_api_pages(page: int, size: int, ids: list[int], api_pages: list[int], has_next: bool) -> None:
    client = Pages(ROWS, size=4)
    rows, meta = common.list_page(client, "cell", page=page, page_size=size, api_page_size=4)
    assert _ids(rows) == ids
    assert client.pages == api_pages
    assert meta == {"count": 11, "next": has_next}


def test_a_page_beyond_the_rows_is_empty() -> None:
    client = Pages(ROWS, size=4)
    rows, meta = common.list_page(client, "cell", page=9, page_size=4, api_page_size=4)
    # BatBase 404s before any page is read, so the count is unknown there.
    assert rows == [] and meta == {"count": None, "next": False}
    assert client.pages == [9]


def test_an_api_page_empty_after_the_skip_ends_the_page() -> None:
    client = Pages(ROWS, size=4, missing_page_404=False)  # BatBase answering an empty page instead of 404
    rows, meta = common.list_page(client, "cell", page=12, page_size=1, api_page_size=4)
    assert rows == [] and meta == {"count": 11, "next": False}


def test_page_and_sizes_are_clamped() -> None:
    client = Pages(ROWS, size=4)
    rows, _ = common.list_page(client, "cell", page=0, page_size=0, api_page_size=0)
    assert _ids(rows) == [1], "page and page_size at least 1"
    assert client.pages == [1]


def test_filters_go_to_every_api_call() -> None:
    seen: list[dict[str, Any]] = []

    class Recording(Pages):
        def get(self, endpoint: str, **params: Any) -> Any:
            seen.append(params)
            return super().get(endpoint, **params)

    common.list_page(Recording(ROWS, size=4), "cell", page=1, page_size=6, api_page_size=4, project=7)
    assert seen == [{"page": 1, "project": 7}, {"page": 2, "project": 7}]


# -- counts and "next" --------------------------------------------------------------------


@pytest.mark.parametrize("count", [None, "many", [1]])
def test_without_a_usable_count_next_comes_from_the_rows(count: Any) -> None:
    rows, meta = common.list_page(Pages(ROWS, size=4, count=count), "cell", page=1, page_size=4, api_page_size=4)
    assert _ids(rows) == [1, 2, 3, 4]
    assert meta == {"count": None, "next": True}
    rows, meta = common.list_page(Pages(ROWS, size=4, count=count), "cell", page=3, page_size=4, api_page_size=4)
    assert _ids(rows) == [9, 10, 11] and meta == {"count": None, "next": False}


def test_a_count_given_as_text_is_used() -> None:
    _, meta = common.list_page(Pages(ROWS, size=4, count="11"), "cell", page=1, page_size=4, api_page_size=4)
    assert meta == {"count": 11, "next": True}


def test_errors_other_than_404_past_the_end_are_raised() -> None:
    class Failing:
        def get(self, endpoint: str, **params: Any) -> Any:
            if params["page"] == 2:
                raise ConnectorError("server error", status_code=500)
            return {"count": 20, "next": "?page=2", "results": [{"id": 1}]}

    with pytest.raises(ConnectorError, match="server error"):
        common.list_page(Failing(), "cell", page=1, page_size=3, api_page_size=1)


# -- payload shapes and row helpers --------------------------------------------------------


def test_page_payload_shapes() -> None:
    assert common._page([{"id": 1}, {"id": 2}]) == ([{"id": 1}, {"id": 2}], {"count": 2, "next": False})
    assert common._page({"count": 5, "next": "x", "results": None}) == ([], {"count": 5, "next": True})
    assert common._page({"id": 3}) == ([{"id": 3}], {"count": 1, "next": False})


def test_a_plain_list_endpoint_is_one_page() -> None:
    class Plain:
        def get(self, endpoint: str, **params: Any) -> Any:
            return [{"id": 1}, {"id": 2}, {"id": 3}]

    rows, meta = common.list_page(Plain(), "cell", page=1, page_size=2, api_page_size=10)
    assert _ids(rows) == [1, 2] and meta == {"count": 3, "next": True}


@pytest.mark.parametrize(
    ("row", "expected"),
    [({"id": 1, "pk": 2}, 1), ({"pk": 2}, 2), ({"id": None, "pk": 3}, 3), ({}, None), ("x", None)],
)
def test_entity_id(row: Any, expected: Any) -> None:
    assert common.entity_id(row) == expected


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"project": 7}, 7),
        ({"project": {"pk": 8}}, 8),
        ({"project": None}, None),  # unassigned: a genuine null stays null
        ({"project_id": 9}, 9),
        ({}, None),
        (["not", "a", "row"], None),
    ],
)
def test_project_ref(row: Any, expected: Any) -> None:
    assert common.project_ref(row) == expected


def test_project_summary() -> None:
    assert common.project_summary({"pk": 7, "project_name": "SAL"}) == {"id": 7, "name": "SAL"}
    assert common.project_summary({"id": 1, "name": "A", "project_name": "B"}) == {"id": 1, "name": "A"}
    assert common.project_summary(None) == {"id": None, "name": None}


def test_headers_from_the_request_context() -> None:
    assert common._headers(None) is None
    assert common._headers(SimpleNamespace(headers=None)) is None  # stdio
    assert common._headers(SimpleNamespace(headers={})) == {}  # HTTP, without any
    assert common._headers(SimpleNamespace(headers={"authorization": "Bearer x"})) == {"authorization": "Bearer x"}


# -- run_tool's audit row count --------------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "rows"),
    [({"count": 4, "items": [1]}, 4), ({"items": [1, 2, 3]}, 3), ({"other": 1}, None), ([1, 2], None)],
)
def test_run_tool_audits_the_row_count(monkeypatch: pytest.MonkeyPatch, result: Any, rows: Any) -> None:
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(common, "client_for", lambda headers: "client")
    monkeypatch.setattr(common, "audit", lambda tool, **kwargs: audits.append({"tool": tool, **kwargs}))
    assert common.run_tool("bb_x", None, {"a": 1}, lambda client: result) == result
    assert audits[0]["tool"] == "bb_x" and audits[0]["status"] == "ok" and audits[0]["rows"] == rows
