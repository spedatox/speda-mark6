# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Filling the owner's PowerPoint template in place."""

import io

from pptx import Presentation
from pptx.util import Inches, Pt

from app.services.ooxml.package import OoxmlPackage, read_parts
from app.services.ooxml.pptx_fill import fill, inspect


def _deck() -> bytes:
    deck = Presentation()
    cover = deck.slides.add_slide(deck.slide_layouts[0])
    cover.shapes.title.text = "Proje Raporu: {{Proje Adı}}"
    cover.placeholders[1].text = ""
    content = deck.slides.add_slide(deck.slide_layouts[5])
    content.shapes.title.text = "Bütçe"
    table = content.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(2)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Kalem", "Tutar"
    table.cell(1, 0).text = "Donanım"
    table.cell(2, 0).text = "Yazılım"
    box = content.shapes.add_textbox(Inches(1), Inches(5), Inches(6), Inches(1))
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "Hazırlayan: ________"
    run.font.size = Pt(20)
    deck.slides.add_slide(deck.slide_layouts[6])
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def _find(slots, kind, needle):
    matches = [x for x in slots if x.kind == kind and needle in f"{x.where} {x.label} {x.text}"]
    assert len(matches) == 1, (kind, needle, [x.public() for x in slots])
    return matches[0]


def test_deck_slots_are_filled_in_place():
    blob = _deck()
    slots = inspect(OoxmlPackage(blob))
    subtitle = _find(slots, "empty_placeholder", "subTitle")
    result = fill(blob, [
        {"slot": _find(slots, "blank", "Proje Raporu").id, "value": "SPEDA"},
        {"slot": subtitle.id, "value": "Aralık 2026\nAhmet Erol Bayrak"},
        {"slot": _find(slots, "empty_cell", "Donanım").id, "value": "120.000 TL"},
        {"slot": _find(slots, "blank", "Hazırlayan").id, "value": "Ahmet"},
    ])
    assert result.verification["ok"], result.verification["problems"]
    deck = Presentation(io.BytesIO(result.data))
    cover, content = deck.slides[0], deck.slides[1]
    assert cover.shapes.title.text == "Proje Raporu: SPEDA"
    assert cover.placeholders[1].text_frame.text == "Aralık 2026\nAhmet Erol Bayrak"
    table = next(s for s in content.shapes if s.has_table).table
    assert table.cell(1, 1).text == "120.000 TL" and table.cell(2, 1).text == ""
    box = next(s for s in content.shapes if s.has_text_frame and "Hazırlayan" in s.text_frame.text)
    assert box.text_frame.text == "Hazırlayan: Ahmet"
    assert box.text_frame.paragraphs[0].runs[-1].font.size == Pt(20)
    before, after = read_parts(blob), read_parts(result.data)
    assert {n for n in before if before[n] != after[n]} == {"ppt/slides/slide1.xml", "ppt/slides/slide2.xml"}
