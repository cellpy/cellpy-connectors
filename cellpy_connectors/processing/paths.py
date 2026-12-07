"""Map stored file URIs to local paths (``--path-map``, ``CELLPY_BATBASE_PATH_MAP``).

A path map is a list of ``prefix=replacement`` pairs; the first prefix that
matches a URI wins. See `parse_path_map` and `local_path`.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlparse

from cellpy_connectors.errors import ProcessingError

PATH_MAP_ENV_VAR = "CELLPY_BATBASE_PATH_MAP"


def parse_path_map(text: str | None) -> list[tuple[str, str]]:
    """``"smb://share/raw=/data/raw;file:///mnt/x=/data/x"`` → prefix pairs.

    Pairs are separated by ``;``, prefix and local path by the first ``=``.
    Longer prefixes are tried first. Empty text → no mapping.
    """
    pairs = []
    for part in (text or "").split(";"):
        part = part.strip()
        if not part:
            continue
        prefix, sep, local = part.partition("=")
        if not sep or not prefix.strip() or not local.strip():
            raise ValueError(f"Bad path map entry {part!r}; expected prefix=/local/path")
        pairs.append((prefix.strip(), local.strip()))
    return sorted(pairs, key=lambda pair: -len(pair[0]))


def local_path(uri: str, path_map: list[tuple[str, str]]) -> Path:
    """The local path for a BatBase ``uri``.

    The first matching prefix in ``path_map`` is replaced. Otherwise a
    ``file://`` URI becomes its path, and anything else is taken as a path.
    """
    for prefix, local in path_map:
        if uri.startswith(prefix):
            rest = uri[len(prefix) :].lstrip("/\\")
            return Path(local) / unquote(rest).replace("\\", "/")
    parsed = urlparse(uri)
    if parsed.scheme == "file":
        return Path(unquote(parsed.path))
    if parsed.scheme and len(parsed.scheme) > 1:
        raise ProcessingError(
            f"No local path for {uri!r}. Add its prefix to {PATH_MAP_ENV_VAR} "
            "(e.g. 'smb://share/raw=/data/raw')."
        )
    return Path(uri)
