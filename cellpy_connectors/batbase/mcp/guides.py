"""BatBase's how-to guides for the MCP server (#112).

BatBase lists its user guides in ``/llms.txt`` (llmstxt.org layout) and serves
each as Markdown at ``/help/<slug>.md``. This module parses that index, ranks
guides for a question, and fetches one guide. It has no MCP imports, so the
tools, resources and skills in this package share it.

The index is cached per BatBase host for ``INDEX_TTL_SECONDS``: guides change
with a BatBase release, not between tool calls.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from cellpy_connectors.errors import ConnectorError

INDEX_TTL_SECONDS = 600
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
# "- [Title](https://host/help/<slug>.md): summary"
_ENTRY_RE = re.compile(r"^- \[(?P<title>[^\]]+)\]\((?P<url>[^)]+/help/(?P<slug>[a-z0-9-]+)\.md)\)(?::\s*(?P<summary>.*))?$")


class SupportsText(Protocol):
    base_url: str

    def get_text(self, path: str) -> str: ...


@dataclass(frozen=True)
class GuideRef:
    slug: str
    title: str
    summary: str
    url: str


class GuideNotFound(ConnectorError):
    """No guide with that slug, or this BatBase has no guides yet."""


def parse_llms_txt(text: str) -> list[GuideRef]:
    """Guide entries of the ``## Guides`` section of a BatBase ``/llms.txt``."""
    guides: list[GuideRef] = []
    in_guides = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            in_guides = line[3:].strip().lower() == "guides"
            continue
        if not in_guides:
            continue
        match = _ENTRY_RE.match(line)
        if match:
            guides.append(
                GuideRef(
                    slug=match["slug"],
                    title=match["title"].strip(),
                    summary=(match["summary"] or "").strip(),
                    url=match["url"],
                )
            )
    return guides


_cache: dict[str, tuple[float, list[GuideRef]]] = {}
_lock = threading.Lock()


def guide_index(client: SupportsText) -> list[GuideRef]:
    """The guides of ``client``'s BatBase, cached for ``INDEX_TTL_SECONDS``."""
    key = client.base_url
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
        if cached and now - cached[0] < INDEX_TTL_SECONDS:
            return cached[1]
    try:
        guides = parse_llms_txt(client.get_text("llms.txt"))
    except ConnectorError as exc:
        if exc.status_code == 404:
            raise GuideNotFound(
                "This BatBase has no /llms.txt yet (guides came with BatBase's #1429); "
                "upgrade BatBase or read its /help/ page.",
                status_code=404,
            ) from None
        raise
    with _lock:
        _cache[key] = (now, guides)
    return guides


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def search_guides(guides: list[GuideRef], query: str, limit: int = 5) -> list[GuideRef]:
    """Guides ranked by how many query words their title, summary or slug contain.

    An empty query returns every guide in BatBase's order.
    """
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) > 1]
    if not words:
        return guides[:limit] if limit else list(guides)
    scored = []
    for position, guide in enumerate(guides):
        title = guide.title.lower()
        rest = f"{guide.summary} {guide.slug}".lower()
        score = sum(2 for w in words if w in title) + sum(1 for w in words if w in rest)
        if score:
            scored.append((-score, position, guide))
    scored.sort()
    return [guide for _score, _pos, guide in scored[:limit]]


def get_guide_text(client: SupportsText, slug: str) -> str:
    """The Markdown of one guide (``/help/<slug>.md``)."""
    if not SLUG_RE.match(slug):
        raise GuideNotFound(f"Not a guide name: {slug!r} (lowercase letters, digits and '-').")
    try:
        return client.get_text(f"help/{slug}.md")
    except ConnectorError as exc:
        if exc.status_code == 404:
            raise GuideNotFound(
                f"No guide {slug!r} on this BatBase; bb_search_guides lists the guides.",
                status_code=404,
            ) from None
        raise
