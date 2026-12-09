"""Human-readable labels for tool calls shown in client step cards.

The registry exposes MCP tools under collision-safe identifiers such as
``mcp_google_tasks_tasks_list_lists_0a2cf2f17a``. Those are right for the
model and wrong for a person. ``humanize_tool_name`` turns the tool's own
name (``tasks_list_lists``) into a short verb-first phrase
(``List task lists``). Clients carry literal ports of this function as a
fallback for messages stored before ``display_name`` was sent:
``packages/heartbreaker/src/renderer/src/lib/toolName.ts`` and
``packages/speda-go/.../domain/ToolStatus.kt``. Keep the three in step.
"""
from __future__ import annotations

import re

_VERBS = frozenset({
    "add", "archive", "cancel", "check", "clear", "click", "close", "copy", "create",
    "delete", "download", "draft", "edit", "execute", "fetch", "fill", "find", "forward",
    "generate", "get", "hover", "insert", "label", "list", "lookup", "mark", "move",
    "navigate", "open", "patch", "post", "press", "query", "read", "remove", "rename",
    "reply", "resolve", "respond", "run", "scan", "schedule", "search", "select", "send",
    "set", "share", "start", "stop", "submit", "summarize", "take", "trash", "type",
    "update", "upload", "watch", "write",
})
# Verbs that act on a collection read best with the plural noun ("List tasks").
_COLLECTION_VERBS = frozenset({"list", "search", "find", "query", "clear", "scan"})
_PREPOSITIONS = frozenset({"to", "from", "for", "in", "on", "by", "with", "into", "of"})

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEP = re.compile(r"[_\-\s.]+")


def _words(raw: str) -> list[str]:
    words = [w.lower() for w in _SEP.split(_CAMEL.sub("_", raw.strip())) if w]
    deduped: list[str] = []
    for w in words:
        if not deduped or deduped[-1] != w:
            deduped.append(w)
    return deduped


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def humanize_tool_name(raw: str) -> str:
    """``tasks_list_lists`` -> ``List task lists``; ``tasks_create`` -> ``Create task``."""
    words = _words(raw)
    if not words:
        return raw.strip()
    phrase = words
    if len(words) >= 2 and words[0] not in _VERBS and words[1] in _VERBS:
        domain, verb, rest = words[0], words[1], words[2:]
        if not rest:
            phrase = [verb, domain if verb in _COLLECTION_VERBS else _singular(domain)]
        elif rest[0] in _PREPOSITIONS:
            phrase = [verb, *rest]
        elif len(rest) == 1 and rest[0].endswith("ed"):
            phrase = [verb, rest[0], domain]
        else:
            phrase = [verb, _singular(domain), *rest]
    text = " ".join(phrase)
    return text[:1].upper() + text[1:]


def mcp_display_name(original: str, definition: dict | None) -> str:
    """Prefer the server's own human title (MCP ``title`` / ``annotations.title``)."""
    definition = definition or {}
    annotations = definition.get("annotations") or {}
    title = definition.get("title") or (annotations.get("title") if isinstance(annotations, dict) else None)
    if isinstance(title, str) and title.strip():
        return title.strip()
    return humanize_tool_name(original)
