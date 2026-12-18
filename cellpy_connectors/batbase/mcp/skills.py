"""BatBase guides as MCP resources and as skills (#112).

Each guide in BatBase's ``/llms.txt`` is offered three ways, so every client
finds it:

* tools ``bb_search_guides`` / ``bb_get_guide`` (every client);
* resources ``batbase://llms.txt`` and ``batbase://guides/{slug}``;
* the Skills extension (``io.modelcontextprotocol/skills``, SEP-2640):
  ``skills/list`` and ``skills/get`` describe one skill per guide, named
  ``batbase-<slug>``, whose ``SKILL.md`` is read at
  ``skill://batbase-<slug>/SKILL.md``.

Skill content is generated per BatBase host, so the manifest is ``"dynamic"``
(no digests). Guides need no token, but they go through the same client as
the tools so the host and TLS settings match.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from mcp.server.context import ServerRequestContext
from mcp.server.extension import Extension, MethodBinding
from mcp.types import RequestParams

from cellpy_connectors.batbase.mcp.guides import (
    INDEX_TTL_SECONDS,
    SLUG_RE,
    GuideNotFound,
    GuideRef,
    get_guide_text,
    guide_index,
)
from cellpy_connectors.batbase.mcp.session import client_for

if TYPE_CHECKING:  # pragma: no cover
    from mcp.server import MCPServer

SKILLS_EXTENSION = "io.modelcontextprotocol/skills"
SKILL_PREFIX = "batbase-"
_CACHE = {"ttlMs": INDEX_TTL_SECONDS * 1000, "cacheScope": "private"}


def skill_name(slug: str) -> str:
    return f"{SKILL_PREFIX}{slug}"


def skill_uri(slug: str) -> str:
    return f"skill://{skill_name(slug)}/SKILL.md"


def _entry(guide: GuideRef) -> dict[str, Any]:
    return {
        "uri": skill_uri(guide.slug),
        "frontmatter": {"name": skill_name(guide.slug), "description": guide.summary or guide.title},
        "resources": "dynamic",
    }


def _slug_from_skill_uri(uri: str) -> str:
    prefix, suffix = f"skill://{SKILL_PREFIX}", "/SKILL.md"
    if not (uri.startswith(prefix) and uri.endswith(suffix)):
        raise GuideNotFound(f"Not a BatBase skill: {uri}")
    slug = uri[len(prefix) : -len(suffix)]
    if not SLUG_RE.match(slug):
        raise GuideNotFound(f"Not a BatBase skill: {uri}")
    return slug


def skill_markdown(slug: str) -> str:
    """``SKILL.md`` for one guide: front matter, then the guide's Markdown."""
    client = client_for(None)
    guide = next((g for g in guide_index(client) if g.slug == slug), None)
    if guide is None:
        raise GuideNotFound(f"No guide {slug!r} on this BatBase.")
    description = (guide.summary or guide.title).replace("\n", " ")
    body = get_guide_text(client, slug)
    return f"---\nname: {skill_name(slug)}\ndescription: {_yaml_str(description)}\n---\n\n{body}"


def _yaml_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SkillGetParams(RequestParams):
    uri: str


class GuidesSkillsExtension(Extension):
    """``skills/list`` and ``skills/get`` over BatBase's guides."""

    identifier = SKILLS_EXTENSION

    def settings(self) -> dict[str, Any]:
        return {"directoryRead": False}

    def methods(self) -> Sequence[MethodBinding]:
        return (
            MethodBinding("skills/list", RequestParams, self._list),
            MethodBinding("skills/get", SkillGetParams, self._get),
        )

    async def _list(self, _ctx: ServerRequestContext[Any, Any], _params: RequestParams) -> dict[str, Any]:
        guides = guide_index(client_for(None))
        return {"resultType": "complete", "skills": [_entry(g) for g in guides], **_CACHE}

    async def _get(self, _ctx: ServerRequestContext[Any, Any], params: SkillGetParams) -> dict[str, Any]:
        slug = _slug_from_skill_uri(params.uri)
        guide = next((g for g in guide_index(client_for(None)) if g.slug == slug), None)
        if guide is None:
            raise GuideNotFound(f"No guide {slug!r} on this BatBase.")
        return {"resultType": "complete", "skill": _entry(guide), **_CACHE}


def register_guide_resources(server: MCPServer) -> None:
    """Resources for ``llms.txt``, each guide, and each skill's ``SKILL.md``."""

    @server.resource("batbase://llms.txt", name="batbase-llms-txt", mime_type="text/markdown")
    def llms_txt() -> str:
        """BatBase's index of guides and API entry points for language models."""
        return client_for(None).get_text("llms.txt")

    @server.resource("batbase://guides/{slug}", name="batbase-guide", mime_type="text/markdown")
    def guide(slug: str) -> str:
        """One BatBase how-to guide as Markdown."""
        return get_guide_text(client_for(None), slug)

    @server.resource("skill://batbase-{slug}/SKILL.md", name="batbase-skill", mime_type="text/markdown")
    def skill(slug: str) -> str:
        """A BatBase guide as an Agent Skill (``SKILL.md``)."""
        return skill_markdown(slug)
