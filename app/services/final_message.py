"""What the owner is sent from a finished turn.

A turn interleaves working notes with its tool calls and ends with the answer. The chat shows all of
it beside the tool cards; a pushed message has no cards, so it carries only the answer.
"""
import re

_TAG = re.compile(r"\[\[thread:(\d{1,12})\]\]\s*")


def take_thread(text, tools, allowed):
    """Remove every [[thread:N]] tag, wherever the model put it, and keep the tool offsets true.
    Returns (offered session id or None, clean text, tools)."""
    text, found = text or "", list(_TAG.finditer(text or ""))
    if not found:
        return None, text, tools
    offered = [int(m.group(1)) for m in found if int(m.group(1)) in allowed]
    moved = [{**t, "afterChars": t["afterChars"] - sum(
        min(m.end(), t["afterChars"]) - m.start() for m in found if m.start() < t["afterChars"])} for t in tools]
    return (offered[-1] if offered else None), _TAG.sub("", text), moved


def final_answer(text, tools, accept=bool):
    """The text after the last tool call, or the nearest earlier passage when the turn ended on a tool.
    `accept` says which passage counts; the whole text is returned when none does."""
    cuts = sorted({0, len(text), *(min(t["afterChars"], len(text)) for t in tools)})
    for start, end in reversed(list(zip(cuts, cuts[1:]))):
        passage = text[start:end].strip()
        if passage and accept(passage):
            return passage
    return text.strip()
