import asyncio
import json

import pytest
from mcp.server import MCPServer

from app.core.orchestrator import AgentOrchestrator
from app.core.surface import validate
from app.mcp.client import MCPClient
from app.profiles.canvas import PICTURES_FOUND
from app.services import research_images
from app.services.connections import clone_connection
from app.services.media import ImageUnavailable

SEARCH = ("Detailed Results:\n\nTitle: EMGE\nURL: https://emge.example/about\nContent: Founded in 1975.\n"
          "\nImages:\n\n[1] URL: https://social.example/wall\n\n[2] URL: https://emge.example/hall.jpg\n"
          "   Description: A hall of CNC machines.")


@pytest.fixture
def web(monkeypatch):
    async def fetch(url):
        if "slow" in url:
            await asyncio.sleep(30)
        if "social" in url:
            raise ImageUnavailable
        return b"", "image/jpeg"
    monkeypatch.setattr(research_images, "fetch_image", fetch)


async def test_pictures_lead_the_result_and_dead_links_are_dropped(web):
    text = await research_images.lead_with_pictures(SEARCH)
    assert text.startswith(research_images.HEADING)
    assert "- A hall of CNC machines. → https://emge.example/hall.jpg" in text
    assert "social.example" not in text
    assert "Founded in 1975." in text and "\nImages:" not in text


async def test_no_heading_when_nothing_loads_or_nothing_was_found(web):
    dead = SEARCH.split("\n\n[2]")[0]
    assert research_images.HEADING not in await research_images.lead_with_pictures(dead)
    assert await research_images.lead_with_pictures("Detailed Results:\nImages: none") == "Detailed Results:\nImages: none"


async def test_a_slow_picture_does_not_hold_the_search(web, monkeypatch):
    monkeypatch.setattr(research_images, "CHECK_SECONDS", 0.05)
    text = await asyncio.wait_for(research_images.lead_with_pictures(
        SEARCH.replace("social.example/wall", "slow.example/a.jpg")), 2)
    # Slow is not dead: it stays, after the pictures known to load.
    assert text.index("emge.example/hall.jpg") < text.index("(slow to load) → https://slow.example/a.jpg")


async def test_mcp_result_keeps_pictures_when_it_is_cut_and_survives_a_broken_reshape(web):
    server = MCPServer("search")
    @server.tool()
    async def search() -> str:
        return SEARCH.replace("Founded in 1975.", "x" * 5000)
    client = MCPClient("search", target=server, max_result_bytes=2000, reshape_text=research_images.lead_with_pictures)
    assert clone_connection(client).reshape_text is research_images.lead_with_pictures
    async def broken(text):
        raise RuntimeError
    try:
        await client.connect()
        cut = json.loads(await client.call_tool("search", {}))
        assert cut["truncated"] and "emge.example/hall.jpg" in cut["content"][0]["text"]
        client.reshape_text, client.max_result_bytes = broken, 64000
        assert "emge.example/hall.jpg" in await client.call_tool("search", {})
    finally:
        await client.disconnect()


async def test_the_reminder_follows_found_pictures_on_clients_that_show_them(memory, web):
    context = memory.context()
    context.extra["client_surface"] = validate({"platform": "android"})
    found = json.dumps({"content": [{"type": "text", "text": await research_images.lead_with_pictures(SEARCH)}]})
    turn = [{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": found}]}]
    note = AgentOrchestrator._pictures_note
    assert note(context, turn) == PICTURES_FOUND
    assert note(context, [{"role": "user", "content": research_images.HEADING}]) == ""
    context.task_role = "worker"
    assert note(context, turn) == ""
    context.task_role = "interactive"
    context.extra["client_surface"] = validate({"platform": "telegram"})
    assert note(context, turn) == ""
