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

    monkeypatch.setattr("app.services.document_render.convert_to_pdf", convert)
    monkeypatch.setattr(module.Attachments, "__init__", lambda self, coordination: None)
    monkeypatch.setattr(module.Attachments, "shared_original", shared)
    return conversions


class Context:
    coordination = object()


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
