"""Pictures found by research tools: keep the ones that load, where the agent will see them."""

import asyncio
import logging
import re

from app.services.media import ImageUnavailable, fetch_image

logger = logging.getLogger(__name__)

# The one heading every research tool lists its pictures under.
HEADING = "## Images"
CHECK_SECONDS = 5
# tavily-mcp 0.2.22 closes a search with "\nImages:" and "[n] URL: ..." entries.
_LIST = re.compile(r"\n\nImages:\n(?=\s*\[1\] URL: )")
_ENTRY = re.compile(r"^\[\d+\] URL: (\S+)[ \t]*(?:\n[ \t]+Description: (.*))?$", re.M)


async def _loads(url: str) -> bool:
    try:
        await fetch_image(url)
        return True
    except ImageUnavailable:
        return False


async def _check(urls: list[str]) -> tuple[list[str], list[str]]:
    """(addresses that load, addresses still unanswered), through the fetch the owner's clients use.

    Only a definite failure drops a picture: on a busy server a slow one is not a dead one.
    """
    tasks = {asyncio.create_task(_loads(url)): url for url in urls}
    if not tasks:
        return [], []
    try:
        done, waiting = await asyncio.wait(tasks, timeout=CHECK_SECONDS)
        loads = {tasks[task] for task in done if not task.exception() and task.result()}
        slow = {tasks[task] for task in waiting}
        return [url for url in urls if url in loads], [url for url in urls if url in slow]
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def lead_with_pictures(text: str) -> str:
    """Move a search's picture list above its results, without pictures that cannot be shown.

    At the end it sat behind thousands of characters of page text, and was the first
    thing lost when a long result was cut.
    """
    lists = list(_LIST.finditer(text))
    if not lists:
        return text
    found = dict(_ENTRY.findall(text[lists[-1].end():]))
    loading, slow = await _check(list(found))
    logger.info("research_images_checked",
                extra={"found": len(found), "loading": len(loading), "unanswered": len(slow)})
    rest = text[:lists[-1].start()]
    if not loading and not slow:
        return rest
    rows = [f"- {found[url].strip() or '(no description)'} → {url}" for url in loading]
    rows += [f"- {found[url].strip() or '(no description)'} (slow to load) → {url}" for url in slow]
    return (f"{HEADING}\nFound for this search; addresses that do not load were removed. "
            "The search does not say which page each came from.\n" + "\n".join(rows) + "\n\n" + rest)


def listed(messages: list) -> bool:
    """Whether a tool result in these messages lists pictures."""
    for message in messages:
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result" or block.get("is_error"):
                continue
            body = block.get("content")
            parts = body if isinstance(body, list) else [{"text": body}]
            if any(HEADING in str(part.get("text") or "") for part in parts if isinstance(part, dict)):
                return True
    return False
