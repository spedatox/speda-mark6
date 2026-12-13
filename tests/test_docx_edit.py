# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Editing wording in the owner's DOCX in place, as tracked changes or clean."""

import io

import pytest
from docx import Document
from docx.shared import Pt
from lxml import etree

from app.services.ooxml.docx_edit import edit, outline
from app.services.ooxml.docx_fill import FillPlanError, w
from app.services.ooxml.package import read_parts


def _contract() -> bytes:
    doc = Document()
    doc.add_heading("Kira Sözleşmesi", level=1)
    p = doc.add_paragraph()
    p.add_run("Madde 1. ").bold = True
    body = p.add_run("Kira bedeli aylık 10.000 TL olup her ayın 5'inde ödenir.")
    body.font.name, body.font.size = "Cambria", Pt(12)
    doc.add_paragraph("Madde 2. Sözleşme süresi 1 yıldır.")
    doc.add_paragraph("Madde 3. Depozito 20.000 TL'dir.")
    doc.add_paragraph("Taraflar: Ahmet Bey ve Mehmet Bey. Ahmet Bey kiracıdır.")
    doc.sections[0].footer.paragraphs[0].text = "Ahmet Bey – sayfa"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _ids(blob):
    return {p["text"]: p["id"] for p in outline(blob, "c.docx")["paragraphs"]}


def _texts(data):
    from app.services.ooxml.docx_edit import paragraphs
    from app.services.ooxml.package import OoxmlPackage
    return [p.text for p in paragraphs(OoxmlPackage(data))]


def _edits(blob):
    ids = _ids(blob)
    first = next(i for t, i in ids.items() if t.startswith("Madde 1."))
    return [
        {"op": "replace_text", "paragraph": first, "find": "10.000 TL", "replace": "12.500 TL"},
        {"op": "replace_paragraph", "paragraph": ids["Madde 2. Sözleşme süresi 1 yıldır."],
         "text": "Madde 2. Sözleşme süresi 2 yıldır."},
        {"op": "delete_paragraph", "paragraph": ids["Madde 3. Depozito 20.000 TL'dir."]},
        {"op": "insert_after", "paragraph": ids["Madde 2. Sözleşme süresi 1 yıldır."],
         "text": "Madde 2a. Erken fesih bir ay önceden bildirilir.\nMadde 2b. Aidat kiracıya aittir."},
        {"op": "replace_all", "find": "Ahmet Bey", "replace": "Ahmet Erol Bayrak"},
    ]


def test_outline_lists_paragraphs_with_ids_and_places():
    listed = outline(_contract(), "c.docx")
    assert listed["paragraph_count"] == 6 and listed["next_offset"] is None
    assert listed["paragraphs"][1]["where"] == "body · section 'Kira Sözleşmesi'"
    assert listed["paragraphs"][-1]["where"].startswith("footer")


def test_tracked_edits_keep_old_and_new_and_prove_nothing_else_changed():
    blob = _contract()
    result = edit(blob, _edits(blob), track_changes=True, author="Speda Mark VI")
    assert result.verification["ok"], result.verification["problems"]
    assert result.replaced_counts == {"edit 5": 3}
    root = etree.fromstring(read_parts(result.data)["word/document.xml"])
    assert {m.get(w("author")) for m in root.iter(w("ins"), w("del"))} == {"Speda Mark VI"}
    deleted = "".join(t.text for t in root.iter(w("delText")))
    assert "10.000 TL" in deleted and "Depozito" in deleted
    # The new text keeps the formatting of what it replaced.
    run = next(r for r in root.iter(w("r")) if "".join(r.itertext()) == "12.500 TL")
    assert run.find(f"{w('rPr')}/{w('rFonts')}").get(w("ascii")) == "Cambria"
    texts = _texts(result.data)
    assert "Madde 1. Kira bedeli aylık 12.500 TL olup her ayın 5'inde ödenir." in texts
    assert "Madde 2a. Erken fesih bir ay önceden bildirilir." in texts
    assert texts[-1] == "Ahmet Erol Bayrak – sayfa"


def test_clean_edits_accept_only_the_agents_revisions():
    blob = _contract()
    result = edit(blob, _edits(blob), track_changes=False)
    assert result.verification["ok"], result.verification["problems"]
    document_xml = read_parts(result.data)["word/document.xml"]
    assert b"w:ins " not in document_xml and b"w:del " not in document_xml and b"delText" not in document_xml
    doc = Document(io.BytesIO(result.data))
    assert [p.text for p in doc.paragraphs] == [
        "Kira Sözleşmesi",
        "Madde 1. Kira bedeli aylık 12.500 TL olup her ayın 5'inde ödenir.",
        "Madde 2. Sözleşme süresi 2 yıldır.",
        "Madde 2a. Erken fesih bir ay önceden bildirilir.",
        "Madde 2b. Aidat kiracıya aittir.",
        "Taraflar: Ahmet Erol Bayrak ve Mehmet Bey. Ahmet Erol Bayrak kiracıdır.",
    ]
    assert doc.sections[0].footer.paragraphs[0].text == "Ahmet Erol Bayrak – sayfa"
    before, after = read_parts(blob), read_parts(result.data)
    assert {n for n in before if before[n] != after[n]} == {"word/document.xml", "word/footer1.xml"}


def test_ambiguous_or_conflicting_edits_are_refused():
    blob = _contract()
    ids = _ids(blob)
    parties = ids["Taraflar: Ahmet Bey ve Mehmet Bey. Ahmet Bey kiracıdır."]
    with pytest.raises(FillPlanError) as refused:
        edit(blob, [
            {"op": "replace_text", "paragraph": parties, "find": "Ahmet Bey", "replace": "X"},
            {"op": "replace_all", "find": "yok böyle bir metin", "replace": "X"},
            {"op": "delete_paragraph", "paragraph": "p999"},
            {"op": "replace_paragraph", "paragraph": parties, "text": "iki\nsatır"},
        ])
    assert len(refused.value.errors) == 4
