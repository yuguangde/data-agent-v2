"""On-demand tool catalog: lexical search + ``search_tools`` / ``load_tools``.

Resident tools are bound on every turn; the tools in this catalog are "lazy" —
never bound until the model discovers them with ``search_tools`` and asks for
them with ``load_tools``. Loading is derived from the per-step message buffer
(see ``graph.nodes._requested_tools``), so chosen tools are bound on the next
loop turn and reset automatically between steps.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from langchain_core.tools import BaseTool, tool

_WORD_RE = re.compile(r"[a-z0-9]+")
# CJK ideographs carry no spaces, so a word regex would drop them entirely and
# make search useless for Chinese queries. Tokenise runs of CJK to unigrams and
# bigrams (bigrams keep precision reasonable for short queries like 趋势图).
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")

# Family tag for externally supplied visualization tools (the AntV chart MCP).
VISUALIZATION = "visualization"
# Family tag for built-in analysis operators (e.g. the contribution / attribution tool).
ANALYTICS = "analytics"


def _tokens(text: str) -> list[str]:
    text = text.lower()
    tokens = _WORD_RE.findall(text)
    for run in _CJK_RE.findall(text):
        tokens.extend(run)  # unigrams
        tokens.extend(run[i : i + 2] for i in range(len(run) - 1))  # bigrams
    return tokens


@dataclass(frozen=True)
class ToolEntry:
    """One catalogued (lazy) tool."""

    name: str
    description: str
    family: str
    # Extra search-only terms (e.g. Chinese synonyms) that are indexed by
    # ``search`` but not shown to the model.
    keywords: str = ""


class ToolCatalog:
    """A searchable index of on-demand tools grouped into families."""

    def __init__(self, entries: list[ToolEntry]) -> None:
        self._entries = list(entries)
        self._by_name = {e.name: e for e in entries}

    def names(self) -> list[str]:
        return sorted(self._by_name)

    def has(self, name: str) -> bool:
        return name in self._by_name

    def families(self) -> list[str]:
        return sorted({e.family for e in self._entries})

    def by_family(self, family: str) -> list[ToolEntry]:
        """Return the catalogued entries belonging to ``family``."""
        return [e for e in self._entries if e.family == family]

    def search(self, query: str, limit: int = 8) -> list[ToolEntry]:
        """Rank entries by lexical overlap of the query with name/description/family."""
        query_tokens = set(_tokens(query))
        if not query_tokens:
            return []
        scored: list[tuple[int, str, ToolEntry]] = []
        for entry in self._entries:
            name_tokens = set(_tokens(entry.name))
            haystack = set(
                _tokens(f"{entry.name} {entry.description} {entry.family} {entry.keywords}")
            )
            overlap = query_tokens & haystack
            if not overlap:
                continue
            # Name hits weigh more than description/family hits.
            score = len(overlap) + 2 * len(query_tokens & name_tokens)
            scored.append((score, entry.name, entry))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [entry for _, _, entry in scored[:limit]]


def build_search_tools_tool(catalog: ToolCatalog, limit: int = 8) -> BaseTool:
    """Build the resident ``search_tools`` discovery tool (read-only, no binding)."""
    families = ", ".join(catalog.families()) or "(none)"
    description = (
        "Search the on-demand tool catalog. Use this only when the tools you already "
        "have are not enough. Returns matching tool names and descriptions; then call "
        f"load_tools([...]) to make them callable next turn. Families: {families}."
    )

    @tool("search_tools", description=description)
    def search_tools(query: str) -> str:
        hits = catalog.search(query, limit)
        if not hits:
            return f"No matching tools for '{query}'. Try broader keywords. Families: {families}."
        lines = [f"- {e.name} — {e.description} (family: {e.family})" for e in hits]
        return "Matching tools (call load_tools to use them on your next turn):\n" + "\n".join(
            lines
        )

    return search_tools


def build_load_tools_tool(catalog: ToolCatalog) -> BaseTool:
    """Build the resident ``load_tools`` tool that marks tools for next-turn binding."""
    description = (
        "Load one or more on-demand tools by name so they become callable on your "
        "next turn. Pass exact names returned by search_tools."
    )

    @tool("load_tools", description=description)
    def load_tools(names: list[str]) -> str:
        if isinstance(names, str):  # tolerate a single name passed as a bare string
            names = [names]
        requested = [n for n in dict.fromkeys(names) if isinstance(n, str) and n]
        known = [n for n in requested if catalog.has(n)]
        unknown = [n for n in requested if not catalog.has(n)]
        if not known:
            return "None of those tool names are valid. Call search_tools to find names." + (
                f" Ignored: {', '.join(unknown)}" if unknown else ""
            )
        message = "Loaded (available on your next turn): " + ", ".join(known)
        if unknown:
            message += "\nUnknown (ignored): " + ", ".join(unknown)
        return message

    return load_tools


__all__ = [
    "ANALYTICS",
    "VISUALIZATION",
    "ToolCatalog",
    "ToolEntry",
    "build_load_tools_tool",
    "build_search_tools_tool",
]
