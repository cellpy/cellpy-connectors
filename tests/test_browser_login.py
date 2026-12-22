"""Sign-in with the browser against a stub BatBase that keeps ife-bat/batbase#1484's rules."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import NoKeyringError

from cellpy_connectors.batbase import browser_login
from cellpy_connectors.batbase.browser_login import (
    BrowserBatBaseClient,
    BrowserSession,
    BrowserSignInError,
    SignIn,
    SignInStore,
)
from cellpy_connectors.batbase.mcp import session as mcp_session
from cellpy_connectors.batbase.mcp.__main__ import main
from cellpy_connectors.errors import ConnectorError


class StubBatBase:
    """One user (kari), one family of tokens per sign-in; reuse ends the family."""

    def __init__(self) -> None:
        self.families: list[dict] = []
        self.codes: dict[str, dict] = {}
        self.posts: list[str] = []
        self.renew_delay = 0.0
        self.discovery = 200
        self.token_status: int | None = None
        self.lifetime = 36000
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                stub.get(self)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
                stub.post(self, body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @staticmethod
    def send(handler: BaseHTTPRequestHandler, status: int, data: dict) -> None:
        body = json.dumps(data).encode()
        handler.send_response(status)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    def get(self, handler: BaseHTTPRequestHandler) -> None:
        if handler.path.startswith("/.well-known/"):
            self.send(handler, self.discovery, {})
            return
        if handler.path.startswith("/o/authorize/"):  # a browser that presses Allow by itself
            asked = {k: v[0] for k, v in parse_qs(urlsplit(handler.path).query).items()}
            self.codes["code-auto"] = asked
            handler.send_response(302)
            handler.send_header("Location", f"{asked['redirect_uri']}?code=code-auto&state={asked['state']}")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        token = (handler.headers.get("Authorization") or "").removeprefix("Bearer ")
        if any(f["live"] and f["access"] == token for f in self.families):
            self.send(handler, 200, {"username": "kari"})
        else:  # as in production: 403, not 401
            self.send(handler, 403, {"detail": "Authentication credentials were not provided."})

    def tokens(self, family: dict) -> dict:
        family["n"] += 1
        family["access"] = f"access-{family['id']}-{family['n']}"
        family["refresh"].append(f"refresh-{family['id']}-{family['n']}")
        return {
            "access_token": family["access"],
            "refresh_token": family["refresh"][-1],
            "expires_in": self.lifetime,
        }

    def post(self, handler: BaseHTTPRequestHandler, body: dict) -> None:
        assert body["client_id"] == "batbase-agent"
        if handler.path == "/o/revoke_token/":
            self.posts.append("revoke")
            for family in self.families:
                family["live"] &= body["token"] not in family["refresh"]
            self.send(handler, 200, {})
            return
        self.posts.append(body["grant_type"])
        if self.token_status:
            self.send(handler, self.token_status, {})
            return
        if body["grant_type"] == "authorization_code":
            asked = self.codes.pop(body["code"], None)
            digest = hashlib.sha256(body["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if not asked or asked["code_challenge"] != challenge or asked["redirect_uri"] != body["redirect_uri"]:
                self.send(handler, 400, {"error": "invalid_grant"})
                return
            family = {"id": len(self.families), "n": 0, "live": True, "refresh": [], "scope": asked["scope"]}
            self.families.append(family)
            self.send(handler, 200, self.tokens(family))
            return
        time.sleep(self.renew_delay)
        for family in self.families:
            if body["refresh_token"] in family["refresh"]:
                family["live"] &= body["refresh_token"] == family["refresh"][-1]
                if family["live"]:
                    self.send(handler, 200, self.tokens(family))
                    return
        self.send(handler, 400, {"error": "invalid_grant"})

    def allow(self, url: str, **changes: str) -> str:
        """What the browser does after Allow; returns the text of the tab."""
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert asked["code_challenge_method"] == "S256"
        code = f"code-{len(self.codes)}-{len(self.families)}"
        self.codes[code] = asked
        return visit(asked["redirect_uri"], {"code": code, "state": asked["state"]} | changes)

    @staticmethod
    def cancel(url: str) -> str:
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        return visit(asked["redirect_uri"], {"error": "access_denied", "state": asked["state"]})


def visit(address: str, query: dict) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"{address}?{urlencode(query)}", timeout=5) as response:
        return response.read().decode()


class MemoryKeyring(KeyringBackend):
    priority = 1  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.entries: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.entries.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.entries[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        self.entries.pop((service, username), None)


class NoKeyring(MemoryKeyring):
    def _fail(self, *_args: str) -> None:
        raise NoKeyringError

    get_password = set_password = delete_password = _fail  # type: ignore[assignment]


@pytest.fixture
def ring(monkeypatch: pytest.MonkeyPatch) -> Iterator[MemoryKeyring]:
    before = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
    keyring.set_keyring(before)


@pytest.fixture
def batbase(ring: MemoryKeyring, monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[StubBatBase]:
    stub = StubBatBase()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("CELLPY_BATBASE_URL", stub.url)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in ("BATBASE_MCP_TOKEN", "CELLPY_BATBASE_TOKEN", "CELLPY_BATBASE_CLIENT_ID", "CELLPY_BATBASE_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(mcp_session, "_BROWSER", mcp_session._BrowserSignIns())
    monkeypatch.setattr(mcp_session, "_LIMITER", mcp_session.RateLimiter())
    yield stub
    stub.server.shutdown()
    stub.server.server_close()


class Browser:
    """An opener that records the page and answers it from another thread."""

    def __init__(self, answer=None) -> None:
        self.urls: list[str] = []
        self.answer = answer

    def __call__(self, url: str) -> bool:
        self.urls.append(url)
        if self.answer:
            threading.Thread(target=self.answer, args=(url,), daemon=True).start()
        return True


def _end_access(batbase: StubBatBase, session: BrowserSession) -> None:
    """The stored access token has run out."""
    old = session.store.load()
    assert old is not None
    session.store.save(SignIn(old.access_token, old.refresh_token, time.time() - 1))
    session._current = None


# --- signing in ---------------------------------------------------------------


def test_sign_in_once_then_reuse_after_a_restart(batbase: StubBatBase) -> None:
    browser = Browser(batbase.allow)
    client = BrowserBatBaseClient(BrowserSession(opener=browser, wait=5))
    assert client.get("me") == {"username": "kari"}
    again = BrowserBatBaseClient(BrowserSession(opener=browser, wait=5))
    assert again.get("me") == {"username": "kari"}
    assert len(browser.urls) == 1
    assert batbase.posts == ["authorization_code"]


def test_drafts_and_read_are_separate_sign_ins(batbase: StubBatBase) -> None:
    browser = Browser(batbase.allow)
    for scope in ("read", "read draft"):
        BrowserSession(scope=scope, opener=browser, wait=5).access_token()
    assert [family["scope"] for family in batbase.families] == ["read", "read draft"]


def test_a_slow_user_can_finish_later(batbase: StubBatBase) -> None:
    browser = Browser()
    session = BrowserSession(opener=browser, wait=0.05)
    for _ in range(2):
        with pytest.raises(BrowserSignInError, match="call this tool again"):
            session.access_token()
    assert len(browser.urls) == 1  # the same page, not a second one
    assert "You are signed in" in batbase.allow(browser.urls[0])
    assert session.access_token() == "access-0-1"


def test_calls_at_the_same_time_open_one_page(batbase: StubBatBase) -> None:
    browser = Browser(lambda url: (time.sleep(0.2), batbase.allow(url)))
    session = BrowserSession(opener=browser, wait=5)
    tokens: list[str] = []
    threads = [threading.Thread(target=lambda: tokens.append(session.access_token())) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert tokens == ["access-0-1"] * 5
    assert len(browser.urls) == 1


def test_an_answer_with_the_wrong_state_is_ignored(batbase: StubBatBase) -> None:
    browser = Browser()
    session = BrowserSession(opener=browser, wait=0.05)
    with pytest.raises(BrowserSignInError):
        session.access_token()
    with pytest.raises(HTTPError):
        batbase.allow(browser.urls[0], state="another")
    assert batbase.posts == []
    batbase.allow(browser.urls[0])  # the real answer still works
    assert session.access_token() == "access-0-1"


def test_cancel_is_reported_and_no_new_page_opens_at_once(batbase: StubBatBase) -> None:
    browser = Browser(batbase.cancel)
    session = BrowserSession(opener=browser, wait=5)
    for _ in range(2):
        with pytest.raises(BrowserSignInError, match="pressed Cancel"):
            session.access_token()
    assert len(browser.urls) == 1


def test_a_page_nobody_answered_is_replaced(batbase: StubBatBase, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser_login, "PAGE_SECONDS", 0.05)
    browser = Browser()
    session = BrowserSession(opener=browser, wait=0.5)
    with pytest.raises(BrowserSignInError, match="Nobody answered"):
        session.access_token()
    monkeypatch.setattr(browser_login, "PAGE_SECONDS", 30)
    browser.answer = batbase.allow
    assert session.access_token() == "access-0-1"
    assert len(browser.urls) == 2


def test_without_a_browser_the_message_has_the_whole_address(batbase: StubBatBase) -> None:
    session = BrowserSession(opener=lambda url: False, wait=5)
    with pytest.raises(BrowserSignInError) as error:
        session.access_token()
    message = str(error.value)
    assert len(message) + len("https://a-rather-long-host-name.example.org") < 500  # run_tool cuts at 500
    batbase.allow(message.split(": ", 1)[1])
    assert session.access_token() == "access-0-1"


def test_an_older_batbase_is_named(batbase: StubBatBase) -> None:
    batbase.discovery = 404
    browser = Browser()
    with pytest.raises(BrowserSignInError, match="older version"):
        BrowserSession(opener=browser).access_token()
    assert browser.urls == []


def test_batbase_out_of_reach(ring: MemoryKeyring) -> None:
    with pytest.raises(ConnectorError, match="Could not reach BatBase"):
        BrowserSession("http://127.0.0.1:9", opener=Browser()).access_token()


def test_without_a_keyring_it_lasts_while_the_program_runs(batbase: StubBatBase) -> None:
    keyring.set_keyring(NoKeyring())
    browser = Browser(batbase.allow)
    session = BrowserSession(opener=browser, wait=5)
    session.access_token()
    _end_access(batbase, session)
    assert session.access_token() == "access-0-2"
    assert len(browser.urls) == 1


# --- renewing and ending ------------------------------------------------------


def test_programs_that_renew_together_renew_once(batbase: StubBatBase) -> None:
    first = BrowserSession(opener=Browser(batbase.allow), wait=5)
    first.access_token()
    _end_access(batbase, first)
    batbase.renew_delay = 0.2
    programs = [BrowserSession(opener=Browser(), wait=0.1) for _ in range(4)]
    tokens: list[str] = []
    threads = [threading.Thread(target=lambda p=p: tokens.append(p.access_token())) for p in programs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert tokens == ["access-0-2"] * 4
    assert batbase.posts.count("refresh_token") == 1
    assert batbase.families[0]["live"]


def test_a_token_refused_early_is_renewed(batbase: StubBatBase) -> None:
    client = BrowserBatBaseClient(BrowserSession(opener=Browser(batbase.allow), wait=5))
    client.get("me")
    batbase.families[0]["access"] = "changed"
    assert client.get("me") == {"username": "kari"}
    assert batbase.posts.count("refresh_token") == 1


def test_after_disconnect_the_user_is_asked_again(batbase: StubBatBase) -> None:
    browser = Browser(batbase.allow)
    client = BrowserBatBaseClient(BrowserSession(opener=browser, wait=5))
    client.get("me")
    batbase.families[0]["live"] = False
    assert client.get("me") == {"username": "kari"}
    assert len(browser.urls) == 2


def test_a_server_error_does_not_end_the_sign_in(batbase: StubBatBase) -> None:
    browser = Browser(batbase.allow)
    session = BrowserSession(opener=browser, wait=5)
    session.access_token()
    _end_access(batbase, session)
    batbase.token_status = 503
    with pytest.raises(ConnectorError, match="HTTP 503"):
        session.access_token()
    batbase.token_status = None
    assert session.access_token() == "access-0-2"
    assert len(browser.urls) == 1


def test_logout_ends_it_here_and_in_batbase(batbase: StubBatBase, ring: MemoryKeyring) -> None:
    session = BrowserSession(opener=Browser(batbase.allow), wait=5)
    session.access_token()
    assert session.logout() is True
    assert not batbase.families[0]["live"]
    assert ring.entries == {}
    assert session.stored_token() is None
    assert session.logout() is False


def test_an_unreadable_keyring_entry_means_signed_out(batbase: StubBatBase, ring: MemoryKeyring) -> None:
    store = SignInStore(batbase.url, "read")
    ring.set_password(browser_login.KEYRING_SERVICE, store.username, '{"other": 1}')
    assert store.load() is None


def test_tokens_stay_out_of_logs_and_repr(batbase: StubBatBase, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    session = BrowserSession(opener=Browser(batbase.allow), wait=5)
    session.access_token()
    _end_access(batbase, session)
    session.access_token()
    text = caplog.text + repr(session.store.load())
    assert "access-0" not in text
    assert "refresh-0" not in text


# --- which credentials an MCP call uses ----------------------------------------


def test_the_browser_is_only_used_on_stdio_without_credentials(
    batbase: StubBatBase, monkeypatch: pytest.MonkeyPatch
) -> None:
    def kind(headers=None) -> type:
        return type(mcp_session.client_for(headers))

    assert kind() is not BrowserBatBaseClient  # not enabled: not a stdio server
    mcp_session.enable_browser_sign_in()
    assert kind() is BrowserBatBaseClient
    assert kind({"authorization": "Bearer x"}) is not BrowserBatBaseClient
    monkeypatch.setenv("BATBASE_MCP_SHARE_CREDENTIALS", "1")
    assert kind({"host": "x"}) is not BrowserBatBaseClient
    monkeypatch.setenv("CELLPY_BATBASE_CLIENT_ID", "id")
    assert kind() is not BrowserBatBaseClient
    monkeypatch.delenv("CELLPY_BATBASE_CLIENT_ID")
    monkeypatch.setenv("CELLPY_BATBASE_TOKEN", "token")
    assert kind() is not BrowserBatBaseClient


def test_guides_never_open_the_browser(batbase: StubBatBase) -> None:
    mcp_session.enable_browser_sign_in()
    client = mcp_session.guide_client()
    assert client.anonymous
    assert client.auth_headers() == {}


# --- the commands ---------------------------------------------------------------


def test_login_status_logout(
    batbase: StubBatBase, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    browser = Browser(batbase.allow)
    monkeypatch.setattr(BrowserSession.__init__, "__kwdefaults__", BrowserSession.__init__.__kwdefaults__ | {"opener": browser})

    assert main(["status"]) == 1
    assert "Nobody is signed in" in capsys.readouterr().out
    assert main(["login", "--allow-drafts"]) == 0
    assert "as kari. May: read, and add records" in capsys.readouterr().out
    assert main(["status"]) == 0
    assert "as kari" in capsys.readouterr().out
    monkeypatch.setenv("BATBASE_MCP_TOKEN", "t")
    main(["status"])
    assert "uses that first" in capsys.readouterr().out
    assert main(["logout"]) == 0
    assert "Signed out." in capsys.readouterr().out
    assert main(["logout"]) == 0
    assert "Nobody was signed in" in capsys.readouterr().out
    assert len(browser.urls) == 1


def test_login_reports_a_problem(batbase: StubBatBase, capsys: pytest.CaptureFixture[str]) -> None:
    batbase.discovery = 404
    assert main(["login"]) == 1
    assert "older version" in capsys.readouterr().err


@pytest.mark.skipif(sys.platform == "win32", reason="BROWSER is not used on Windows")
def test_open_browser_keeps_stdout_clean(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], tmp_path
) -> None:
    script = tmp_path / "browser.py"
    script.write_text("print('noise')")
    monkeypatch.setenv("BROWSER", f"{sys.executable} {script} %s")
    assert browser_login.open_browser("http://127.0.0.1/") is True
    assert capfd.readouterr().out == ""


@pytest.mark.skipif(sys.platform == "win32", reason="BROWSER is not used on Windows")
def test_stdio_server_with_only_the_address_signs_in(batbase: StubBatBase, tmp_path) -> None:
    """The real server as an agent starts it: connecting asks nothing, the first question does."""
    pytest.importorskip("mcp")
    import asyncio

    from mcp import Client, StdioServerParameters

    script = tmp_path / "browser.py"
    script.write_text("import sys, urllib.request\nprint(urllib.request.urlopen(sys.argv[1]).read())\n")
    env = {
        **os.environ,
        "BROWSER": f"{sys.executable} {script} %s",
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
        "no_proxy": "127.0.0.1",
    }
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "cellpy_connectors.batbase.mcp", "--stdio"], env=env
    )

    async def ask() -> None:
        async with Client(params, read_timeout_seconds=30) as client:
            await client.list_tools()
            assert batbase.families == []
            who = await client.call_tool("bb_whoami", {})
            assert not who.is_error, who.content
            assert who.structured_content is not None
            assert who.structured_content["username"] == "kari"

    started = time.monotonic()
    asyncio.run(ask())
    assert time.monotonic() - started < 5  # a browser that waits for the answer does not hold it up
    assert batbase.posts == ["authorization_code"]
