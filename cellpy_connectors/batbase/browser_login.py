"""Sign in to BatBase with the browser, for a program on the user's own computer.

BatBase has a built-in public OAuth client, ``batbase-agent`` (ife-bat/batbase#1484).
`BrowserSession` opens BatBase's Allow page, receives the answer on a free port
of 127.0.0.1, and swaps it for an access token and a refresh token
(authorization code with PKCE, RFC 8252). `SignInStore` keeps them in the OS
keyring, one entry per BatBase address and scope.

BatBase accepts a refresh token once and ends the whole sign-in if an old one
comes back. Several programs share the keyring entry, so a renewal holds a file
lock and first looks for a token that another program has just stored.

Tokens never appear in log lines, ``repr`` or error messages.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import html
import json
import logging
import secrets
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from cellpy_connectors.batbase.client import BatBaseClient, resolve_base_url
from cellpy_connectors.client import SupportsRequest
from cellpy_connectors.errors import ConnectorAuthError, ConnectorError

logger = logging.getLogger("cellpy_connectors.batbase.sign_in")

CLIENT_ID = "batbase-agent"
AUTHORIZE_PATH = "o/authorize/"
TOKEN_PATH = "o/token/"
REVOKE_PATH = "o/revoke_token/"
DISCOVERY_PATH = ".well-known/oauth-authorization-server"
CALLBACK_PATH = "/callback"
KEYRING_SERVICE = "cellpy-connectors/batbase-sign-in"

#: How long one call waits for the user. MCP clients give up on slow tools.
WAIT_SECONDS = 45.0
#: How long the Allow page keeps working after it was opened.
PAGE_SECONDS = 300.0
#: After Cancel, no new page for this long: agents often call several tools in a row.
CANCEL_PAUSE_SECONDS = 60.0
#: An access token this close to its end is renewed.
EXPIRY_MARGIN = 60.0
HTTP_TIMEOUT = 15.0


class BrowserSignInError(ConnectorAuthError):
    """The user is not signed in, and the message says what to do about it."""


@dataclass(frozen=True)
class SignIn:
    """What BatBase gave for one Allow."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float  # time.time() seconds; compared between programs

    def is_fresh(self, now: float) -> bool:
        return now < self.expires_at - EXPIRY_MARGIN


class SignInStore:
    """The sign-in for one BatBase address and scope, in the OS keyring.

    Without a working keyring it is kept in memory, so it lasts as long as
    this program runs.
    """

    def __init__(self, base_url: str, scope: str, *, lock_dir: Path | None = None) -> None:
        self.username = f"{base_url.rstrip('/')} {scope}"
        self._memory: SignIn | None = None
        self._lock_dir = lock_dir or Path.home() / ".cache" / "cellpy-connectors"

    def load(self) -> SignIn | None:
        import keyring
        from keyring.errors import KeyringError

        if self._memory is not None:
            return self._memory
        try:
            text = keyring.get_password(KEYRING_SERVICE, self.username)
        except KeyringError:
            return None
        if not text:
            return None
        try:
            return SignIn(**json.loads(text))
        except (ValueError, TypeError):
            return None  # written by another version: sign in again

    def save(self, sign_in: SignIn) -> None:
        import keyring
        from keyring.errors import KeyringError

        try:
            keyring.set_password(KEYRING_SERVICE, self.username, json.dumps(asdict(sign_in)))
        except KeyringError:
            logger.warning("No keyring here: the BatBase sign-in lasts until this program stops.")
            self._memory = sign_in
        else:
            self._memory = None

    def delete(self) -> None:
        import keyring
        from keyring.errors import KeyringError

        self._memory = None
        with contextlib.suppress(KeyringError):
            keyring.delete_password(KEYRING_SERVICE, self.username)

    @contextlib.contextmanager
    def lock(self) -> Iterator[None]:
        """One program at a time renews. Without a place for the lock file, no lock."""
        from filelock import FileLock, Timeout

        name = hashlib.sha256(self.username.encode()).hexdigest()[:16]
        try:
            self._lock_dir.mkdir(parents=True, exist_ok=True)
            lock = FileLock(self._lock_dir / f"batbase-{name}.lock", timeout=2 * HTTP_TIMEOUT)
            lock.acquire()
        except Timeout as exc:
            raise ConnectorError("Another program is renewing the BatBase sign-in. Try again.") from exc
        except OSError:
            yield
            return
        try:
            yield
        finally:
            lock.release()


class _Page:
    """One opened Allow page: its address, and the event that ends the wait."""

    def __init__(self, base_url: str, scope: str, finish: Callable[[str, str, str], None]) -> None:
        self.done = threading.Event()
        self.error: str | None = None
        self.cancelled = False
        self.expired = False
        self._finish = finish
        self._state = secrets.token_urlsafe(16)
        self._verifier = secrets.token_urlsafe(48)
        self._answered = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self.redirect_uri = f"http://127.0.0.1:{self._server.server_address[1]}{CALLBACK_PATH}"
        digest = hashlib.sha256(self._verifier.encode()).digest()
        query = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": self.redirect_uri,
            "scope": scope,
            "state": self._state,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        self.url = f"{base_url}{AUTHORIZE_PATH}?{urlencode(query)}"
        self._timer = threading.Timer(PAGE_SECONDS, self._expire)
        self._timer.daemon = True

    def serve(self) -> None:
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        self._timer.start()

    def _expire(self) -> None:
        self.expired = True
        self._end(f"Nobody answered the BatBase sign-in page within {PAGE_SECONDS / 60:.0f} minutes.")

    def _end(self, error: str | None = None) -> None:
        if self.done.is_set():
            return
        self.error = error
        self._timer.cancel()
        self.done.set()
        # shutdown() waits for serve_forever, so not from the thread that serves.
        threading.Thread(target=self._close, daemon=True).start()

    def _close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def answer(self, query: dict[str, str]) -> tuple[int, str]:
        """Handle BatBase's answer; returns the status and text for the browser tab."""
        if not secrets.compare_digest(query.get("state", "").encode(), self._state.encode()):
            return 400, "This is not the answer to the sign-in that was started here."
        with self._answered:
            if self.done.is_set():
                return 400, "This sign-in has already ended."
            if "code" not in query:
                self.cancelled = query.get("error") == "access_denied"
                self._end(
                    "The user pressed Cancel on the BatBase sign-in page. Ask before trying again."
                    if self.cancelled
                    else f"BatBase refused the sign-in ({query.get('error', 'no code')[:60]})."
                )
                return 200, "Nothing was shared. You can close this tab."
            try:
                self._finish(query["code"], self.redirect_uri, self._verifier)
            except ConnectorError as exc:
                self._end(str(exc))
                return 200, "The sign-in did not work. Go back to your agent for the reason."
            self._end()
            return 200, "You are signed in. You can close this tab and go back to your agent."

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        page = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10  # a browser may open a connection and send nothing

            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                if parts.path != CALLBACK_PATH:
                    self.send_error(404)
                    return
                status, text = page.answer({k: v[0] for k, v in parse_qs(parts.query).items()})
                body = (
                    '<!doctype html><html lang="en"><meta charset="utf-8"><title>BatBase</title>'
                    '<body style="font:16px system-ui;margin:4rem auto;max-width:32rem">'
                    f"<h1>BatBase</h1><p>{html.escape(text)}</p></body></html>"
                ).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                """Silent: the request line holds the code."""

        return Handler


def open_browser(url: str) -> bool:
    """Open ``url`` in the user's browser; ``False`` when there is none.

    In a child process with its output thrown away: on stdio our stdout
    carries the MCP protocol, and a browser command may write to it.
    """
    code = "import sys, webbrowser; sys.exit(not webbrowser.open(sys.argv[1]))"
    try:
        child = subprocess.Popen(
            [sys.executable, "-c", code, url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return child.wait(timeout=5) == 0
    except subprocess.TimeoutExpired:
        return True  # still running: a browser that stays in the foreground
    except OSError:
        return False


class BrowserSession:
    """The signed-in user for one BatBase address and scope. Thread-safe."""

    def __init__(
        self,
        base_url: str | None = None,
        scope: str = "read",
        *,
        store: SignInStore | None = None,
        http: SupportsRequest | None = None,
        opener: Callable[[str], bool] = open_browser,
        wait: float = WAIT_SECONDS,
    ) -> None:
        self.base_url = resolve_base_url(base_url) + "/"
        self.scope = scope
        self.store = store or SignInStore(self.base_url, scope)
        self.wait = wait
        self._http = http if http is not None else requests.Session()
        self._open = opener
        self._lock = threading.Lock()
        self._current: SignIn | None = None
        self._page: _Page | None = None
        self._cancelled_at: float | None = None

    # -- tokens -----------------------------------------------------------
    def access_token(self) -> str:
        """A working access token; opens the browser when nobody is signed in.

        Raises `BrowserSignInError` when the user has not finished after
        ``wait`` seconds. The page keeps working, so a later call succeeds.
        """
        with self._lock:
            token = self._stored_token()
            if token is not None:
                return token
            if self._page is not None and self._page.expired:
                self._page = None
            opened_here = self._page is None
            page = self._page or self._start()
        # Not under the lock: the answer needs it, and may come before this returns.
        if opened_here and not self._open(page.url):
            raise BrowserSignInError(f"To sign in to BatBase, open this in a browser on this computer: {page.url}")
        finished = page.done.wait(self.wait)
        with self._lock:
            if not finished:
                raise BrowserSignInError(
                    "Waiting for the user to sign in to BatBase. A page is open in their browser: they press "
                    "Allow there. Tell them, and call this tool again when they have done it."
                )
            if self._page is page:
                self._page = None
                if page.cancelled:
                    self._cancelled_at = time.monotonic()
            if page.error:
                raise BrowserSignInError(page.error)
            token = self._stored_token()
        if token is None:
            raise BrowserSignInError("The BatBase sign-in has ended. Call this tool again to sign in.")
        return token

    def stored_token(self) -> str | None:
        """A working access token if somebody is signed in. Never opens the browser."""
        with self._lock:
            return self._stored_token()

    def reject(self, token: str) -> None:
        """BatBase refused ``token``: renew it, or forget it when that fails."""
        with self._lock:
            self._current = None
            self._renew(refused=token)

    def _stored_token(self) -> str | None:
        if self._current is None or not self._current.is_fresh(time.time()):
            self._renew()
        return self._current.access_token if self._current else None

    def _renew(self, refused: str | None = None) -> None:
        """Set ``_current`` from the store, renewed if needed, or to ``None``."""
        self._current = None
        if self.store.load() is None:
            return
        with self.store.lock():
            stored = self.store.load()  # again: another program may have renewed it
            if stored is None:
                return
            if stored.is_fresh(time.time()) and stored.access_token != refused:
                self._current = stored
                return
            response = self._post(TOKEN_PATH, grant_type="refresh_token", refresh_token=stored.refresh_token)
            if response.status_code in (400, 401):
                self.store.delete()  # disconnected, or unused for too long
                return
            self._keep(response)

    def _keep(self, response: requests.Response) -> None:
        try:
            if response.status_code != 200:
                raise ValueError
            data = response.json()
            sign_in = SignIn(data["access_token"], data["refresh_token"], time.time() + float(data["expires_in"]))
        except (ValueError, KeyError, TypeError):
            raise ConnectorError(
                f"BatBase could not complete the sign-in (HTTP {response.status_code}). Try again.",
                status_code=response.status_code,
            ) from None
        self.store.save(sign_in)
        self._current = sign_in

    def _post(self, path: str, **data: str) -> requests.Response:
        url = self.base_url + path
        try:
            return self._http.request(
                "POST", url, data={"client_id": CLIENT_ID, **data}, timeout=HTTP_TIMEOUT, allow_redirects=False
            )
        except requests.RequestException as exc:
            raise ConnectorError(f"Could not reach BatBase at {url} ({type(exc).__name__}).") from None

    # -- the browser ------------------------------------------------------
    def _start(self) -> _Page:
        if self._cancelled_at is not None and time.monotonic() - self._cancelled_at < CANCEL_PAUSE_SECONDS:
            raise BrowserSignInError(
                "The user pressed Cancel on the BatBase sign-in page. Ask before trying again."
            )
        self._cancelled_at = None
        self._check_supported()
        page = _Page(self.base_url, self.scope, self._finish)
        page.serve()
        self._page = page
        logger.info("Opening the BatBase sign-in page in the browser")
        return page

    def _finish(self, code: str, redirect_uri: str, verifier: str) -> None:
        """Swap the code for tokens. Runs in the page's thread."""
        response = self._post(
            TOKEN_PATH,
            grant_type="authorization_code",
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=verifier,
        )
        with self._lock, self.store.lock():
            self._keep(response)

    def _check_supported(self) -> None:
        url = self.base_url + DISCOVERY_PATH
        try:
            response = self._http.request("GET", url, timeout=HTTP_TIMEOUT)
        except requests.RequestException as exc:
            raise ConnectorError(f"Could not reach BatBase at {self.base_url} ({type(exc).__name__}).") from None
        if response.status_code != 200:
            raise BrowserSignInError(
                f"BatBase at {self.base_url} has no browser sign-in (HTTP {response.status_code}). "
                "It may be an older version: use a client id and secret from its API credentials page "
                "(CELLPY_BATBASE_CLIENT_ID and CELLPY_BATBASE_CLIENT_SECRET)."
            )
        if not response.url.startswith(self.base_url):
            raise BrowserSignInError(
                f"{self.base_url} leads to {response.url.removesuffix(DISCOVERY_PATH)}. Set CELLPY_BATBASE_URL to that."
            )

    # -- ending it --------------------------------------------------------
    def logout(self) -> bool:
        """End the sign-in here and in BatBase. ``False`` when there was none.

        Raises `ConnectorError` when BatBase could not be told; it is forgotten
        here all the same.
        """
        with self._lock, self.store.lock():
            stored = self.store.load()
            self._current = None
            if stored is None:
                return False
            self.store.delete()
            response = self._post(REVOKE_PATH, token=stored.refresh_token, token_type_hint="refresh_token")
            if response.status_code != 200:
                raise ConnectorError(
                    f"Signed out on this computer, but BatBase answered HTTP {response.status_code}. "
                    "Press Disconnect on its API credentials page."
                )
            return True


class BrowserBatBaseClient(BatBaseClient):
    """A `BatBaseClient` that acts as the user who signed in with the browser."""

    def __init__(self, sign_in: BrowserSession, *, session: SupportsRequest | None = None) -> None:
        super().__init__(sign_in.base_url, scope=sign_in.scope, session=session)
        self._static_token = None
        self._sign_in = sign_in

    def token(self) -> str:
        return self._sign_in.access_token()

    def refresh_auth(self) -> bool:
        """`_send` has already renewed and tried again."""
        return False

    def _send(self, method: str, url: str, headers: dict[str, str], kwargs: dict[str, Any]) -> requests.Response:
        token = self.token()
        response = super()._send(method, url, headers, kwargs)
        if not _token_refused(response):
            return response
        self._sign_in.reject(token)
        return super()._send(method, url, headers, kwargs)


def _token_refused(response: requests.Response) -> bool:
    """BatBase answers a dead token with 403, and says so only in the text."""
    if response.status_code == 401:
        return True
    return response.status_code == 403 and "credentials were not provided" in (response.text or "")
