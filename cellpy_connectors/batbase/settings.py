"""BatBase settings: every ``CELLPY_BATBASE_*`` and ``BATBASE_MCP_*`` variable, read in one place.

`BatBaseSettings.from_env` is the only reader of these variables. Commands and
the MCP server build it once; `BatBaseClient()` and the metadata source build
it when no value is passed (cellpy creates the metadata source without
arguments).

| Variable | Field | Default |
| --- | --- | --- |
| ``CELLPY_BATBASE_URL`` | ``url`` | ``http://localhost:8000`` |
| ``CELLPY_BATBASE_TOKEN`` | ``token`` | none (client credentials) |
| ``CELLPY_BATBASE_PATH_MAP`` | ``path_map_text`` | none |
| ``BATBASE_MCP_HOST`` | ``mcp_host`` | ``127.0.0.1`` |
| ``BATBASE_MCP_PORT`` | ``mcp_port`` | ``8100`` |
| ``BATBASE_MCP_PATH`` | ``mcp_path`` | ``/mcp`` |
| ``BATBASE_MCP_TOKEN`` | ``mcp_token`` | ``CELLPY_BATBASE_TOKEN`` |
| ``BATBASE_MCP_ALLOW_DRAFTS`` | ``mcp_allow_drafts`` | off (``1``/``true``/``yes`` turns on) |
| ``BATBASE_MCP_SHARE_CREDENTIALS`` | ``mcp_share_credentials`` | off (``1``/``true``/``yes`` turns on) |
| ``BATBASE_MCP_EXPORT_DIR`` | ``mcp_export_dir`` | ``~/batbase-exports`` |

``CELLPY_BATBASE_CLIENT_ID`` / ``CELLPY_BATBASE_CLIENT_SECRET`` are secrets:
`cellpy_connectors.credentials.resolve_secret` reads them (argument, then
environment, then keyring). Processing settings (``CELLPY_CONNECTORS_*``) are
`cellpy_connectors.processing.settings`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from cellpy_connectors.processing.paths import PATH_MAP_ENV_VAR, parse_path_map

DEFAULT_URL = "http://localhost:8000"
URL_ENV_VAR = "CELLPY_BATBASE_URL"
#: A bearer token issued elsewhere (e.g. by a BatBase worker for one job).
#: Used as is: no client credentials, no refresh.
TOKEN_ENV_VAR = "CELLPY_BATBASE_TOKEN"
MCP_HOST_ENV_VAR = "BATBASE_MCP_HOST"
MCP_PORT_ENV_VAR = "BATBASE_MCP_PORT"
MCP_PATH_ENV_VAR = "BATBASE_MCP_PATH"
MCP_TOKEN_ENV_VAR = "BATBASE_MCP_TOKEN"
MCP_ALLOW_DRAFTS_ENV_VAR = "BATBASE_MCP_ALLOW_DRAFTS"
MCP_SHARE_CREDENTIALS_ENV_VAR = "BATBASE_MCP_SHARE_CREDENTIALS"
MCP_EXPORT_DIR_ENV_VAR = "BATBASE_MCP_EXPORT_DIR"
DEFAULT_MCP_EXPORT_DIR = "~/batbase-exports"

__all__ = [
    "DEFAULT_URL",
    "MCP_EXPORT_DIR_ENV_VAR",
    "MCP_HOST_ENV_VAR",
    "MCP_PATH_ENV_VAR",
    "MCP_PORT_ENV_VAR",
    "MCP_SHARE_CREDENTIALS_ENV_VAR",
    "MCP_TOKEN_ENV_VAR",
    "PATH_MAP_ENV_VAR",
    "TOKEN_ENV_VAR",
    "URL_ENV_VAR",
    "BatBaseSettings",
]


def _is_on(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes")


@dataclass(frozen=True)
class BatBaseSettings:
    """BatBase's settings. Blank values count as unset."""

    url: str = DEFAULT_URL
    token: str | None = None
    path_map_text: str | None = None
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8100
    mcp_path: str = "/mcp"
    mcp_token: str | None = None
    mcp_allow_drafts: bool = False
    mcp_share_credentials: bool = False
    mcp_export_dir: str = DEFAULT_MCP_EXPORT_DIR

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> BatBaseSettings:
        """Read the variables (``environ`` defaults to ``os.environ``)."""
        env = os.environ if environ is None else environ
        token = env.get(TOKEN_ENV_VAR) or None
        return cls(
            url=env.get(URL_ENV_VAR) or DEFAULT_URL,
            token=token,
            path_map_text=env.get(PATH_MAP_ENV_VAR),
            mcp_host=env.get(MCP_HOST_ENV_VAR, "127.0.0.1"),
            mcp_port=int(env.get(MCP_PORT_ENV_VAR, "8100")),
            mcp_path=env.get(MCP_PATH_ENV_VAR, "/mcp"),
            mcp_token=env.get(MCP_TOKEN_ENV_VAR) or token,
            mcp_allow_drafts=_is_on(env.get(MCP_ALLOW_DRAFTS_ENV_VAR)),
            mcp_share_credentials=_is_on(env.get(MCP_SHARE_CREDENTIALS_ENV_VAR)),
            mcp_export_dir=env.get(MCP_EXPORT_DIR_ENV_VAR) or DEFAULT_MCP_EXPORT_DIR,
        )

    def path_map(self, option: str | None = None) -> list[tuple[str, str]]:
        """The ``--path-map`` option, else ``CELLPY_BATBASE_PATH_MAP``, parsed. Raises ``ValueError``."""
        return parse_path_map(option if option is not None else self.path_map_text)
