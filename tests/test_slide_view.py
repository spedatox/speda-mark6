import io
import json

import pytest

from app.skills import read_chat_attachment as module


@pytest.fixture
def deck(monkeypatch):
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    for _ in range(10):
        writer.add_blank_page(400, 300)
    out = io.BytesIO()
    writer.write(out)
    conversions = []

    async def convert(blob, suffix):
        conversions.append(suffix)
        return out.getvalue()

    async def shared(self, context, attachment_id):
        return "deck.pptx", "application/pptx", b"deck"

    from app.services import document_render
    monkeypatch.setattr(document_render, "convert_to_pdf", convert)
    document_render._finished.clear()
    monkeypatch.setattr(module.Attachments, "__init__", lambda self, coordination: None)
    monkeypatch.setattr(module.Attachments, "shared_original", shared)
    return conversions


class Context:
    coordination = object()

    def __init__(self):
        self.extra = {}


async def test_a_deck_is_converted_once_and_shown_in_batches(deck):
    skill = module.ReadChatAttachmentSkill()
    first = await skill.execute({"id": "a" * 32, "view": True, "page": 1, "pages": 8}, Context())
    head = json.loads(first[0]["text"])
    assert (head["last_page"], head["next_page"], head["total_pages"]) == (8, 9, 10)
    assert sum(block["type"] == "image" for block in first) == 8
    rest = await skill.execute({"id": "a" * 32, "view": True, "page": 9, "pages": 8}, Context())
    assert json.loads(rest[0]["text"])["next_page"] is None and sum(b["type"] == "image" for b in rest) == 2
    beyond = json.loads(await skill.execute({"id": "a" * 32, "view": True, "page": 11}, Context()))
    assert beyond == {"status": "invalid_page", "total_pages": 10}
    assert deck == [".pptx"]


async def test_hidden_slides_do_not_shift_the_slide_numbers(deck, monkeypatch):
    monkeypatch.setattr(module, "hidden_slides", lambda blob: [2])
    shown = await module.ReadChatAttachmentSkill().execute({"id": "a" * 32, "view": True, "page": 1, "pages": 2}, Context())
    assert [b["text"] for b in shown[1:] if b["type"] == "text"] == [
        "deck.pptx, page 1 of 10 (slide 1):", "deck.pptx, page 2 of 10 (slide 3):"]


async def test_a_deck_is_read_as_text_once_and_the_turn_knows_how_much(deck, monkeypatch):
    from types import SimpleNamespace

    from app.services import slide_reader
    calls, sight = [], SimpleNamespace(spec=SimpleNamespace(vision=True, ref="zai:sees"))

    class Client:
        class policy:
            @staticmethod
            async def resolve(**_):
                return sight

        async def create_message(self, **args):
            calls.append(args["model"])
            if len(calls) == 3:
                raise RuntimeError("one page fails once")
            return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="x" * 50)])

    async def soon(_):
        return None
    monkeypatch.setattr(slide_reader.asyncio, "sleep", soon)
    slide_reader._pages.clear()
    monkeypatch.setattr(module, "TEXT_BUDGET", 320)
    context = Context()
    context.user_id, context.agent_id, context.budget_handle = 1, "ultron", SimpleNamespace(client=Client())
    skill, identity = module.ReadChatAttachmentSkill(), "b" * 32
    first = json.loads(await skill.execute({"id": identity, "slides": True}, context))
    assert (first["status"], first["total_pages"], first["next_page"]) == ("ok", 10, 7)
    assert slide_reader.unread(context, identity) == "pages 7-10 of 10 were not read"
    rest = json.loads(await skill.execute({"id": identity, "slides": True, "page": 7}, context))
    assert rest["next_page"] is None and slide_reader.unread(context, identity) is None
    assert slide_reader.coverage(context) == [{"document": "deck.pptx", "read": "all of it"}]
    assert len(calls) == 11 and len(await skill.whole(context, identity)) == 10  # one retry, nothing read twice


async def test_an_unreadable_page_is_named_and_not_counted(deck, monkeypatch):
    from types import SimpleNamespace

    from app.services import slide_reader

    async def pages(*_, **__):
        return {"name": "deck.pptx", "total": 3, "pages": {1: "one", 2: None, 3: "three"}}
    monkeypatch.setattr(module, "read_pages", pages)
    context = Context()
    result = json.loads(await module.ReadChatAttachmentSkill().execute({"id": "c" * 32, "slides": True}, context))
    assert result["status"] == "partial" and result["could_not_read"] == [2]
    assert slide_reader.unread(context, "c" * 32) == "pages 2 of 3 were not read"


async def test_a_conversion_outlives_the_call_that_asked_and_runs_alone(monkeypatch):
    import asyncio

    from app.services import document_render
    document_render._finished.clear()
    at_once, peak, started, go = 0, 0, [], asyncio.Event()

    async def convert(blob, suffix):
        nonlocal at_once, peak
        at_once += 1
        peak = max(peak, at_once)
        started.append(blob)
        await go.wait()
        at_once -= 1
        return b"pdf of " + blob
    monkeypatch.setattr(document_render, "convert_to_pdf", convert)
    monkeypatch.setattr(document_render.settings, "sandbox_url", "http://sandbox")
    document_render.prepare(b"one", "one.pptx")
    document_render.prepare(b"note", "note.txt")
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await document_render.office_pdf(b"one", ".pptx")
    both = asyncio.gather(document_render.office_pdf(b"one", ".pptx"), document_render.office_pdf(b"two", ".pptx"))
    await asyncio.sleep(0)
    go.set()
    assert await both == [b"pdf of one", b"pdf of two"] and started == [b"one", b"two"] and peak == 1


async def test_a_long_conversion_is_followed_until_it_finishes(monkeypatch):
    from app.services import document_render
    asked, left = [], [1, 1, 0]

    async def sandbox(method, url, **kwargs):
        command = (kwargs.get("json") or {}).get("command", "")
        asked.append((method, command))
        if method == "GET":
            return 200, b"%PDF"
        waiting = "[ -e finished ]" in command and left.pop(0)
        return 200, json.dumps({"stdout": "" if waiting else "finished", "exit_code": 0}).encode()
    monkeypatch.setattr(document_render, "request_bytes", sandbox)
    monkeypatch.setattr(document_render.settings, "sandbox_url", "http://sandbox")
    monkeypatch.setattr(document_render, "POLL_SECONDS", 0)
    assert await document_render.convert_to_pdf(b"deck", ".pptx") == b"%PDF"
    assert not left and "rm -rf" in asked[-1][1]
