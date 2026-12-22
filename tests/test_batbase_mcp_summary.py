"""``bb_get_cycle_summary`` (BatBase #1442): rows, the pending handle, errors, the old alias.

Offline: a fake client returns ``(status, body)`` pairs in BatBase's shape
(``runs/views.py``, ``ElectroChemicalExperimentViewSet.summary``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
import requests

pytest.importorskip("mcp")

from cellpy_connectors.batbase.client import BatBaseClient
from cellpy_connectors.batbase.mcp import common, tools_summary
from cellpy_connectors.batbase.mcp.server import build_server
from cellpy_connectors.errors import ConnectorError

DEFAULTS = {"columns": "cycle,discharge_capacity,charge_capacity,coulombic_efficiency"}
QUEUED = (202, {"status": "queued", "poll": "http://bb.test/api/test-experiment/3/summary/?columns=cycle&request=r-1"})
GONE = (400, {"error": "No such read request."})


def ready(count: int, **extra: Any) -> tuple[int, dict[str, Any]]:
    body = {
        "test": 3,
        "ok": True,
        "uri": "smb://x/a.cellpy",
        "stamp": "s",
        "columns": ["cycle", "discharge_capacity"],
        "units": {"cycle": None, "discharge_capacity": "mAh"},
        "rows": [[n, 1.5] for n in range(1, count + 1)],
        "mtime": "2026-12-22T10:00:00",
    }
    return 200, {**body, **extra}


class FakeClient:
    """Gives ``answers`` in turn; the last one repeats."""

    def __init__(self, *answers: tuple[int, dict[str, Any]]):
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    def get_cycle_summary(self, test: int, **params: Any) -> tuple[int, dict[str, Any]]:
        assert test == 3
        self.calls.append(params)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def ask(monkeypatch) -> Callable[..., Any]:
    """``ask(client, **arguments)`` with a clock that only ``sleep`` moves."""
    clock = [0.0]
    monkeypatch.setattr(tools_summary.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tools_summary.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    server = build_server()

    def call(client: FakeClient, tool: str = "bb_get_cycle_summary", **arguments: Any) -> Any:
        monkeypatch.setattr(common, "client_for", lambda headers=None, **kw: client)
        if tool == "bb_get_cycle_summary":
            arguments = {"test": 3, **arguments}
        return server._tool_manager.get_tool(tool).fn(None, **arguments)

    return call


def test_rows_units_and_default_columns(ask):
    client = FakeClient(ready(2))
    assert ask(client) == {
        "test": 3,
        "columns": ["cycle", "discharge_capacity"],
        "units": {"cycle": None, "discharge_capacity": "mAh"},
        "rows": [[1, 1.5], [2, 1.5]],
        "total_rows": 2,
        "truncated": False,
        "first_cycle": 1,
        "last_cycle": 2,
        "mtime": "2026-12-22T10:00:00",
    }
    assert client.calls == [DEFAULTS]


def test_columns_and_cycles_are_passed_on(ask):
    client = FakeClient(ready(1))
    ask(client, columns="cycle,ir_charge", cycles="1-50,100")
    ask(client, columns="all")
    assert client.calls == [{"columns": "cycle,ir_charge", "cycles": "1-50,100"}, {}]


@pytest.mark.parametrize(("asked", "shown"), [(5, 5), (0, 1), (10**6, 1000)])
def test_row_limit(ask, asked, shown):
    answer = ask(FakeClient(ready(1200)), max_rows=asked)
    assert len(answer["rows"]) == shown and answer["truncated"] is True
    assert (answer["total_rows"], answer["first_cycle"], answer["last_cycle"]) == (1200, 1, 1200)
    assert "cycles" in answer["note"]


def test_rows_dropped_by_batbase_count_as_truncated(ask):
    assert ask(FakeClient(ready(2, truncated=True)))["truncated"] is True


def test_waits_for_a_short_read(ask):
    client = FakeClient(QUEUED, (202, {**QUEUED[1], "status": "running"}), ready(1))
    assert ask(client)["rows"] == [[1, 1.5]]
    assert client.calls == [DEFAULTS, {**DEFAULTS, "request": "r-1"}, {**DEFAULTS, "request": "r-1"}]


def test_a_long_read_gives_a_handle_that_works(ask):
    client = FakeClient(QUEUED)
    answer = ask(client)
    assert (answer["status"], answer["request"]) == ("queued", "r-1")
    assert answer["retry_after_s"] > 0 and "rows" not in answer
    assert len(client.calls) == 1 + tools_summary.WAIT_SECONDS / tools_summary.POLL_SECONDS

    again = FakeClient(ready(1))
    assert ask(again, request="r-1")["total_rows"] == 1
    assert again.calls == [{**DEFAULTS, "request": "r-1"}]


def test_an_expired_handle_asks_again(ask):
    client = FakeClient(GONE, ready(1))
    assert ask(client, request="old")["total_rows"] == 1
    assert client.calls[-1] == DEFAULTS


def test_errors_say_what_to_do(ask):
    no_file = ask(FakeClient((400, {"error": "Test 3 has no .cellpy file yet; process it."})))
    assert no_file["retryable"] is False and "bb_cellpy_status" in no_file["note"]
    late = ask(FakeClient((503, {"error": "cellpy did not answer within 60 s.", "retryable": True})))
    assert late == {"test": 3, "error": "cellpy did not answer within 60 s.", "retryable": True}


def test_the_old_name_gives_the_same_answer(ask):
    old = ask(FakeClient(ready(30)), "bb_summary_preview", experiment=3)
    assert old == ask(FakeClient(ready(30)), max_rows=20)


# --- BatBaseClient.get_cycle_summary ------------------------------------------


class _Session:
    def __init__(self, status: int, content: bytes):
        self.status, self.content = status, content
        self.calls: list[tuple[str, str, Any]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        self.calls.append((method, url, kwargs.get("params")))
        response = requests.Response()
        response.status_code, response.url, response._content = self.status, url, self.content
        return response


def _client(status: int, body: Any) -> tuple[BatBaseClient, _Session]:
    fake = _Session(status, body if isinstance(body, bytes) else json.dumps(body).encode())
    return BatBaseClient("http://example.test", access_token="t", session=fake), fake


@pytest.mark.parametrize("status", [200, 202, 400, 503])
def test_client_returns_status_and_body(status):
    client, fake = _client(status, {"error": "x"})
    assert client.get_cycle_summary(3, cycles="1-5") == (status, {"error": "x"})
    assert fake.calls == [("GET", "http://example.test/api/test-experiment/3/summary/", {"cycles": "1-5"})]


@pytest.mark.parametrize(("status", "body"), [(404, {"detail": "x"}), (503, b"<html>"), (200, ["x"])])
def test_client_raises_on_other_answers(status, body):
    client, _ = _client(status, body)
    with pytest.raises(ConnectorError):
        client.get_cycle_summary(3)
