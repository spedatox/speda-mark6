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
