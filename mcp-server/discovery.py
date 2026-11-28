"""English tool registry and keyword search for Autodesk Inventor MCP (`inv_*`) tools."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ToolEntry:
    """Metadata and callable handler for a registered `inv_*` MCP tool."""

    name: str
    category: str
    summary: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[..., dict[str, Any]]
    keywords: tuple[str, ...] = field(default_factory=tuple)
    min_major: int = 25
    effect: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        """Return a compact discovery record for search results."""
        record: dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "summary": self.summary,
            "min_major": self.min_major,
            "keywords": list(self.keywords),
        }
        if self.effect is not None:
            record["effect"] = self.effect
        return record

    def to_detail_dict(self) -> dict[str, Any]:
        """Return the complete schema and documentation record for describe calls."""
        record: dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "summary": self.summary,
            "description": self.description,
            "min_major": self.min_major,
            "keywords": list(self.keywords),
            "input_schema": self.input_schema,
        }
        if self.effect is not None:
            record["effect"] = self.effect
        return record


class ToolRegistry:
    """In-memory registry supporting keyword search, schema inspection, and dispatch."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolEntry] = {}

    def register(self, entry: ToolEntry) -> None:
        """Register an `inv_*` tool entry."""
        if not entry.name.startswith("inv_"):
            raise ValueError(
                f"All Inventor MCP tools must start with 'inv_'; got '{entry.name}'."
            )
        if entry.name in self._tools:
            raise ValueError(f"Duplicate tool registration for '{entry.name}'.")
        self._tools[entry.name] = entry

    def names(self) -> list[str]:
        """Return all registered tool names in registration order."""
        return list(self._tools.keys())

    def get(self, tool_name: str) -> ToolEntry | None:
        """Fetch a ToolEntry by exact name."""
        return self._tools.get(tool_name)

    def search(
        self,
        query: str = "",
        category: str | None = None,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Search registered `inv_*` tools by keywords and/or category."""
        normalized_query = (query or "").strip().lower()
        tokens = [tok for tok in normalized_query.split() if tok]
        normalized_category = (category or "").strip().lower()
        max_items = max(1, int(limit))

        scored: list[tuple[int, ToolEntry]] = []
        for entry in self._tools.values():
            if normalized_category and entry.category.lower() != normalized_category:
                continue

            if not tokens:
                scored.append((1, entry))
                continue

            haystack_name = entry.name.lower()
            haystack_summary = entry.summary.lower()
            haystack_desc = entry.description.lower()
            haystack_cat = entry.category.lower()
            haystack_kw = " ".join(k.lower() for k in entry.keywords)

            score = 0
            for token in tokens:
                if token in haystack_name:
                    score += 5
                if token in haystack_kw:
                    score += 4
                if token in haystack_cat:
                    score += 3
                if token in haystack_summary:
                    score += 2
                if token in haystack_desc:
                    score += 1

            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda item: (-item[0], item[1].name))
        matches = [entry.to_summary_dict() for _, entry in scored[:max_items]]

        return {
            "ok": True,
            "query": query,
            "category": category or None,
            "total_registered": len(self._tools),
            "match_count": len(matches),
            "tools": matches,
        }

    def describe(self, tool_name: str) -> dict[str, Any]:
        """Return full metadata and JSON input schema for a registered tool."""
        entry = self._tools.get(tool_name)
        if entry is None:
            return {
                "ok": False,
                "error": f"Unknown tool '{tool_name}'.",
                "available_tools": self.names(),
            }
        return {
            "ok": True,
            "tool": entry.to_detail_dict(),
        }

    def call(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate parameter names and execute a registered tool handler."""
        entry = self._tools.get(tool_name)
        if entry is None:
            return {
                "ok": False,
                "tool": tool_name,
                "error": f"Unknown tool '{tool_name}'.",
                "available_tools": self.names(),
            }

        kwargs = dict(arguments or {})
        sig = inspect.signature(entry.handler)
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
        )
        if not accepts_var_kw:
            allowed = set(sig.parameters.keys())
            unknown = sorted(set(kwargs.keys()) - allowed)
            if unknown:
                return {
                    "ok": False,
                    "tool": tool_name,
                    "error": f"Unexpected argument(s) for '{tool_name}': {', '.join(unknown)}.",
                    "allowed_arguments": sorted(allowed),
                }

        try:
            result = entry.handler(**kwargs)
            if isinstance(result, dict):
                return result
            return {"ok": True, "tool": tool_name, "result": result}
        except Exception as exc:
            return {
                "ok": False,
                "tool": tool_name,
                "error": str(exc),
            }
