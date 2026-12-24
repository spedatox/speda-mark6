# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Generated documents carry the Markdown's structure, and are reviewed before delivery."""

import asyncio
import json
from types import SimpleNamespace

from docx import Document
from pptx import Presentation

from app.config import settings
from app.services import document_render
from app.services.doc_markdown import parse, plain, to_html
from app.services.document_render import Rendering
from app.skills.documents import DocumentsSkill, _generate_docx, _generate_pptx

MD = """# Rapor

Giriş **kalın** ve *eğik*, bir [bağlantı](https://example.com) ve `kod`.

## Bulgular

1. Birinci madde
   - iç madde
2. İkinci madde

> Önemli bir alıntı.

```python
print("merhaba")
```

| Bölge | Ciro |
|:--|--:|
| Ege | **12** |

## Sonuç

""" + "\n".join(f"- Madde {i}" for i in range(14))


def test_markdown_is_parsed_into_structure():
    blocks = parse(MD)
    intro = next(b for b in blocks if b["type"] == "paragraph")
    assert [r["text"] for r in intro["runs"] if r["bold"]] == ["kalın"]
    assert next(r for r in intro["runs"] if r["link"])["link"] == "https://example.com"
    items = [(b["level"], b["ordered"], plain(b["runs"])) for b in blocks if b["type"] == "item"][:3]
    assert items == [(0, True, "Birinci madde"), (1, False, "iç madde"), (0, True, "İkinci madde")]
    table = next(b for b in blocks if b["type"] == "table")
    assert table["align"] == ["left", "right"] and table["rows"][0][1][0]["bold"]
    assert any(b["type"] == "code" and b["language"] == "python" for b in blocks)
    assert "<blockquote>" in to_html(MD, "Rapor") and "<h1>" not in to_html(MD, "Rapor")
    assert "&lt;script&gt;" in to_html("<script>x</script>", "t")


def test_word_and_powerpoint_render_the_structure(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "temp_outputs_dir", str(tmp_path))
    doc = Document(_generate_docx("Rapor", MD))
    styles = [(p.style.name, p.text) for p in doc.paragraphs]
    assert ("List Bullet 2", "iç madde") in styles and ("Quote", "Önemli bir alıntı.") in styles
    assert not any("**" in text or text.startswith("#") for _, text in styles)
    assert [[c.text for c in r.cells] for r in doc.tables[0].rows] == [["Bölge", "Ciro"], ["Ege", "12"]]
    deck = Presentation(_generate_pptx("Rapor", MD))
    titles = [s.shapes.title.text for s in deck.slides]
    assert titles[2:] == ["Bulgular", "Bulgular (cont.)", "Sonuç", "Sonuç (cont.)"]
    assert any(shape.has_table for shape in deck.slides[3].shapes)


def test_generated_document_is_reviewed_then_delivered(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "temp_outputs_dir", str(tmp_path))

    async def fake_render(blob, suffix, **kwargs):
        assert suffix == ".docx" and blob.startswith(b"PK")
        return Rendering(page_count=2, images=[b"\xff\xd8page"])

    monkeypatch.setattr(document_render, "render_pages", fake_render)
    delivered = []
    monkeypatch.setattr("app.core.files.register_file",
                        lambda context, path, title: delivered.append(path) or {"size": 1, "name": "Rapor.docx"})
    context = SimpleNamespace(extra={}, request_id="r")
    skill = DocumentsSkill()
    args = {"format": "docx", "title": "Rapor", "content": MD}
    review = asyncio.run(skill.execute(args, context))
    body = json.loads(review[0]["text"])
    assert body["status"] == "review" and body["pages"] == 2 and review[2]["type"] == "image"
    assert not delivered and not list(tmp_path.iterdir())
    assert "not the ones" in asyncio.run(skill.execute({**args, "content": MD + "x", "reviewed": body["review_token"]},
                                                       context))
    done = asyncio.run(skill.execute({**args, "reviewed": body["review_token"]}, context))
    assert "You reviewed its pages." in done and len(delivered) == 1


def test_studio_opens_with_its_tools_and_never_offers_reportlab(monkeypatch):
    from pathlib import Path

    from app.skills.document_studio import STUDIO_TOOLS, DocumentStudioSkill
    monkeypatch.setattr(settings, "sandbox_url", "http://sandbox.fixture")
    context = SimpleNamespace(extra={"loaded_tools": {"weather"}}, task_role="interactive")
    skill = DocumentStudioSkill()
    assert skill.offered(context)
    guide = asyncio.run(skill.execute({}, context))
    assert context.extra["loaded_tools"] == STUDIO_TOOLS | {"weather"}
    assert "weasyprint document.html" in guide and "Never use ReportLab" in guide
    assert not skill.offered(SimpleNamespace(extra={}, task_role="worker"))
    image = Path("packages/sandbox/Dockerfile").read_text(encoding="utf-8")
    assert "weasyprint" in image and "python3-reportlab" not in image


def test_markdown_conversion_is_refused_while_the_studio_works(tmp_path, monkeypatch):
    from app.schemas.llm import ProviderError
    from app.services import remote_tools
    monkeypatch.setattr(settings, "temp_outputs_dir", str(tmp_path))
    monkeypatch.setattr(settings, "sandbox_url", "http://sandbox.fixture")
    monkeypatch.setattr("app.core.files.register_file", lambda context, path, title: {"size": 1, "name": "Rapor.docx"})

    async def no_render(blob, suffix, **kwargs):
        return None

    async def healthy(method, url, **kwargs):
        assert url.endswith("/health")
        return 200, b"ok"

    async def down(method, url, **kwargs):
        raise ProviderError("remote_not_dispatched", "down")

    monkeypatch.setattr(document_render, "render_pages", no_render)
    context = SimpleNamespace(extra={}, request_id="r")
    args = {"format": "docx", "title": "Rapor", "content": MD, "reason": "sandbox_unavailable"}
    skill = DocumentsSkill()
    assert "reason" in skill.input_schema["required"]
    monkeypatch.setattr(remote_tools, "request_bytes", healthy)
    assert "call document_studio" in asyncio.run(skill.execute(args, context))
    assert not list(tmp_path.iterdir())
    assert "Created DOCX" in asyncio.run(skill.execute({**args, "reason": "owner_asked_quick_or_plain"}, context))
    monkeypatch.setattr(remote_tools, "request_bytes", down)
    assert "Created DOCX" in asyncio.run(skill.execute(args, context))
