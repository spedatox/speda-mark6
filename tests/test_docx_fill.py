# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""In-place DOCX filling: the owner's file comes back with only its blanks changed."""

import io

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.shared import Pt
from lxml import etree

from app.services.ooxml import docx_fill
from app.services.ooxml.docx_fill import W_NS, FillPlanError, fill, fill_map, inspect, w
from app.services.ooxml.package import OoxmlPackage, read_parts

NS = f'xmlns:w="{W_NS}" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'


def _xml(fragment: str):
    return parse_xml(fragment.replace("<NS>", NS))


def _form() -> bytes:
    doc = Document()
    doc.add_heading("Kişisel Bilgiler", level=1)

    p = doc.add_paragraph()
    p.add_run("Adı Soyadı: ")
    first = p.add_run("______")
    first.font.name, first.font.size = "Times New Roman", Pt(13)
    second = p.add_run("______")
    second.font.name, second.font.size = "Times New Roman", Pt(13)
    p.add_run(" (büyük harfle)")

    doc.add_paragraph("Tarih: ....................")
    para = doc.add_paragraph("Sayın ")
    token = para.add_run("[Müşteri Adı]")
    token.font.highlight_color = 7  # yellow
    para.add_run(",")
    doc.add_paragraph("Telefon:")
    doc.add_paragraph("☐ Evli   ☐ Bekar")

    body = doc.element.body
    sect = body[-1]
    for fragment in (
        # Wingdings box drawn as a symbol character.
        '<w:p <NS>><w:r><w:sym w:font="Wingdings" w:char="F0A8"/></w:r><w:r><w:t xml:space="preserve"> Bilgilerin doğruluğunu onaylıyorum</w:t></w:r></w:p>',
        # Inline plain-text content control still showing its placeholder.
        '<w:p <NS>><w:r><w:t xml:space="preserve">E-posta: </w:t></w:r><w:sdt><w:sdtPr><w:alias w:val="E-posta"/><w:tag w:val="email"/>'
        '<w:showingPlcHdr/></w:sdtPr><w:sdtContent><w:r><w:rPr><w:rStyle w:val="PlaceholderText"/></w:rPr>'
        '<w:t>Metin girmek için tıklayın.</w:t></w:r></w:sdtContent></w:sdt></w:p>',
        # Checkbox content control.
        '<w:p <NS>><w:sdt><w:sdtPr><w:alias w:val="KVKK"/><w14:checkbox><w14:checked w14:val="0"/>'
        '<w14:checkedState w14:val="2612" w14:font="MS Gothic"/><w14:uncheckedState w14:val="2610" w14:font="MS Gothic"/>'
        '</w14:checkbox></w:sdtPr><w:sdtContent><w:r><w:t>☐</w:t></w:r></w:sdtContent></w:sdt>'
        '<w:r><w:t xml:space="preserve"> KVKK metnini okudum</w:t></w:r></w:p>',
        # Drop-down content control.
        '<w:p <NS>><w:r><w:t xml:space="preserve">Öğrenim: </w:t></w:r><w:sdt><w:sdtPr><w:alias w:val="Öğrenim"/>'
        '<w:showingPlcHdr/><w:dropDownList><w:listItem w:displayText="Lise" w:value="1"/>'
        '<w:listItem w:displayText="Lisans" w:value="2"/></w:dropDownList></w:sdtPr>'
        '<w:sdtContent><w:r><w:t>Bir öğe seçin.</w:t></w:r></w:sdtContent></w:sdt></w:p>',
        # Legacy text form field with a length limit.
        '<w:p <NS>><w:r><w:t xml:space="preserve">T.C. Kimlik No: </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="TCKimlik"/><w:enabled/>'
        '<w:textInput><w:maxLength w:val="11"/></w:textInput></w:ffData></w:fldChar></w:r>'
        '<w:r><w:instrText xml:space="preserve"> FORMTEXT </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:rPr><w:noProof/></w:rPr><w:t>     </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>',
        # Legacy checkbox form field.
        '<w:p <NS>><w:r><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="Onay"/><w:enabled/>'
        '<w:checkBox><w:sizeAuto/><w:default w:val="0"/></w:checkBox></w:ffData></w:fldChar></w:r>'
        '<w:r><w:instrText xml:space="preserve"> FORMCHECKBOX </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:r><w:t xml:space="preserve"> Sözleşmeyi kabul ediyorum</w:t></w:r></w:p>',
        # Merge field.
        '<w:p <NS>><w:r><w:t xml:space="preserve">Adres: </w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
        '<w:r><w:instrText xml:space="preserve"> MERGEFIELD Adres \\* MERGEFORMAT </w:instrText></w:r>'
        '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
        '<w:r><w:t>«Adres»</w:t></w:r>'
        '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>',
    ):
        sect.addprevious(_xml(fragment))

    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Alan", "Değer"
    table.rows[1].cells[0].text = "Doğum Yeri"

    history = doc.add_table(rows=4, cols=2)
    history.rows[0].cells[0].text, history.rows[0].cells[1].text = "Okul", "Yıl"
    history.rows[1].cells[0].text, history.rows[1].cells[1].text = "Ortaokul", "2006"

    doc.sections[0].header.paragraphs[0].text = "Belge No: ______"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _find(slots, kind, needle):
    matches = [s for s in slots if s.kind == kind and needle in f"{s.text} {s.label} {s.where}"]
    assert len(matches) == 1, (kind, needle, [s.public() for s in slots])
    return matches[0]


def test_round_trip_without_edits_keeps_every_part_identical():
    blob = _form()
    pkg = OoxmlPackage(blob)
    inspect(pkg)
    assert read_parts(pkg.save()) == read_parts(blob)


def test_inspection_finds_every_kind_of_blank():
    slots = inspect(OoxmlPackage(_form()))
    kinds = {s.kind for s in slots}
    assert kinds >= {"blank", "after_label", "checkbox", "content_control", "choice", "form_field",
                     "merge_field", "empty_cell", "table_rows"}
    name = _find(slots, "blank", "Adı Soyadı")
    assert name.text.startswith("Adı Soyadı: ⟦____________⟧")
    assert "section 'Kişisel Bilgiler'" in name.where
    assert _find(slots, "blank", "Belge No").where.startswith("header")
    assert _find(slots, "choice", "Öğrenim").options == ["Lise", "Lisans"]
    assert _find(slots, "form_field", "TCKimlik").max_length == 11
    rows = _find(slots, "table_rows", "table 2")
    assert rows.columns == ["Okul", "Yıl"] and rows.empty_rows == 2
    assert _find(slots, "empty_cell", "Doğum Yeri").where.endswith("column 'Değer'")
    # The same bytes always give the same ids.
    assert [s.public() for s in slots] == [s.public() for s in inspect(OoxmlPackage(_form()))]
    assert fill_map(_form(), "form.docx")["slot_count"] == len(slots)


def test_fill_changes_only_the_blanks_and_proves_it():
    blob = _form()
    slots = inspect(OoxmlPackage(blob))
    plan = [
        {"slot": _find(slots, "blank", "Adı Soyadı").id, "value": "AHMET EROL BAYRAK"},
        {"slot": _find(slots, "blank", "Tarih").id, "value": "13.12.2026"},
        {"slot": _find(slots, "blank", "Sayın").id, "value": "Ayşe Yılmaz"},
        {"slot": _find(slots, "blank", "Belge No").id, "value": "2026/481"},
        {"slot": _find(slots, "after_label", "Telefon").id, "value": "0532 000 00 00"},
        {"slot": _find(slots, "checkbox", "⟦☐⟧ Evli").id, "value": True},
        {"slot": _find(slots, "checkbox", "Evli   ⟦☐⟧ Bekar").id, "value": False},
        {"slot": _find(slots, "checkbox", "onaylıyorum").id, "value": True},
        {"slot": _find(slots, "checkbox", "KVKK").id, "value": True},
        {"slot": _find(slots, "checkbox", "Sözleşmeyi").id, "value": True},
        {"slot": _find(slots, "content_control", "E-posta").id, "value": "ahmet@example.com"},
        {"slot": _find(slots, "choice", "Öğrenim").id, "value": "Lisans"},
        {"slot": _find(slots, "form_field", "TCKimlik").id, "value": "12345678901"},
        {"slot": _find(slots, "merge_field", "Adres").id, "value": "Kadıköy, İstanbul"},
        {"slot": _find(slots, "empty_cell", "Doğum Yeri").id, "value": "Ankara"},
        {"slot": _find(slots, "table_rows", "table 2").id,
         "value": [["Lise", "2010"], ["Lisans", "2014"], ["Yüksek Lisans", "2017"]]},
    ]
    result = fill(blob, plan)
    assert result.verification["ok"], result.verification["problems"]

    document_xml = read_parts(result.data)["word/document.xml"]
    root = etree.fromstring(document_xml)
    # python-docx's paragraph.text skips content controls, so read the XML itself.
    paragraphs = [docx_fill._text(p) for p in root.iter(w("p"))]
    assert "Adı Soyadı: AHMET EROL BAYRAK (büyük harfle)" in paragraphs
    assert "Tarih: 13.12.2026" in paragraphs and "Sayın Ayşe Yılmaz," in paragraphs
    assert "Telefon: 0532 000 00 00" in paragraphs and "☒ Evli   ☐ Bekar" in paragraphs
    assert "E-posta: ahmet@example.com" in paragraphs and "Öğrenim: Lisans" in paragraphs
    assert "☒ KVKK metnini okudum" in paragraphs and "T.C. Kimlik No: 12345678901" in paragraphs
    assert "Adres: Kadıköy, İstanbul" in paragraphs and b"MERGEFIELD" not in document_xml

    doc = Document(io.BytesIO(result.data))
    assert doc.sections[0].header.paragraphs[0].text == "Belge No: 2026/481"
    assert doc.tables[0].rows[1].cells[1].text == "Ankara"
    assert [[c.text for c in r.cells] for r in doc.tables[1].rows] == [
        ["Okul", "Yıl"], ["Ortaokul", "2006"], ["Lise", "2010"], ["Lisans", "2014"], ["Yüksek Lisans", "2017"]]

    # The value takes the blank's own formatting and stays on the line.
    run = next(r for r in root.iter(w("r")) if "".join(r.itertext()) == "AHMET EROL BAYRAK")
    assert run.find(f"{w('rPr')}/{w('rFonts')}").get(w("ascii")) == "Times New Roman"
    assert run.find(f"{w('rPr')}/{w('sz')}").get(w("val")) == "26"
    assert run.find(f"{w('rPr')}/{w('u')}").get(w("val")) == "single"
    # A bracketed placeholder loses its highlight once filled.
    filled = next(r for r in root.iter(w("r")) if "".join(r.itertext()) == "Ayşe Yılmaz")
    assert filled.find(f"{w('rPr')}/{w('highlight')}") is None
    assert root.find(f".//{w('sym')}").get(w("char")) == "F0FE"
    assert root.find(f".//{w('checkBox')}/{w('checked')}").get(w("val")) == "1"
    # Parts nothing targeted are byte-identical.
    before, after = read_parts(blob), read_parts(result.data)
    assert [n for n in before if before[n] != after[n]] == ["word/document.xml", "word/header1.xml"] or \
        set(n for n in before if before[n] != after[n]) == {"word/document.xml", "word/header1.xml"}
    assert result.remaining == len(slots) - len(plan)


def test_invalid_plans_are_refused_with_every_reason():
    blob = _form()
    slots = inspect(OoxmlPackage(blob))
    with pytest.raises(FillPlanError) as refused:
        fill(blob, [
            {"slot": "s999", "value": "x"},
            {"slot": _find(slots, "form_field", "TCKimlik").id, "value": "123456789012"},
            {"slot": _find(slots, "choice", "Öğrenim").id, "value": "Doktora"},
            {"slot": _find(slots, "checkbox", "KVKK").id, "value": "yes"},
            {"slot": _find(slots, "blank", "Tarih").id, "value": "  "},
        ])
    assert len(refused.value.errors) == 5


def test_verification_catches_an_edit_outside_the_slots(monkeypatch):
    blob = _form()
    slots = inspect(OoxmlPackage(blob))
    target = _find(slots, "blank", "Tarih")
    real_apply = docx_fill.apply

    def sloppy(pkg, plan, tracker=None):
        real_apply(pkg, plan, tracker)
        heading = next(pkg.root("word/document.xml").iter(w("t")))
        heading.text = "Değiştirildi"

    monkeypatch.setattr(docx_fill, "apply", sloppy)
    result = fill(blob, [{"slot": target.id, "value": "13.12.2026"}])
    assert not result.verification["ok"]
    assert any("outside the targeted slots" in p for p in result.verification["problems"])


def test_tracked_fill_writes_revisions_the_owner_can_accept_or_reject():
    blob = _form()
    slots = inspect(OoxmlPackage(blob))
    plan = [
        {"slot": _find(slots, "blank", "Adı Soyadı").id, "value": "AHMET EROL BAYRAK"},
        {"slot": _find(slots, "merge_field", "Adres").id, "value": "Kadıköy, İstanbul"},
        {"slot": _find(slots, "form_field", "TCKimlik").id, "value": "12345678901"},
        {"slot": _find(slots, "table_rows", "table 2").id,
         "value": [["Lise", "2010"], ["Lisans", "2014"], ["Yüksek Lisans", "2017"]]},
    ]
    result = fill(blob, plan, track_changes=True, author="Atomix Mark I")
    assert result.verification["ok"], result.verification["problems"]
    root = etree.fromstring(read_parts(result.data)["word/document.xml"])
    inserted = root.findall(f".//{w('ins')}")
    deleted = root.findall(f".//{w('del')}")
    assert inserted and deleted
    assert {el.get(w("author")) for el in inserted + deleted} == {"Atomix Mark I"}
    ids = [el.get(w("id")) for el in inserted + deleted]
    assert len(ids) == len(set(ids))
    # The underscores are kept as a deletion beside the inserted value.
    assert any("".join(d.itertext()) == "____________" for d in deleted) or \
        "____________" in "".join("".join(d.itertext()) for d in deleted)
    paragraphs = [docx_fill._text(p) for p in root.iter(w("p"))]
    assert "Adı Soyadı: AHMET EROL BAYRAK (büyük harfle)" in paragraphs
    assert "Adres: Kadıköy, İstanbul" in paragraphs
    # The added third row is marked as an inserted row.
    assert root.find(f".//{w('trPr')}/{w('ins')}") is not None
    Document(io.BytesIO(result.data))


def test_render_command_converts_then_rasterises_and_cleans_up():
    from app.services.document_render import _command

    command = _command("document.docx", 4, 80, "abc")
    assert "soffice -env:UserInstallation=file:///tmp/speda-lo-abc --headless --convert-to pdf" in command
    assert "pdfinfo document.pdf" in command and "-f 1 -l 4 document.pdf page" in command
    count_only = _command("document.docx", 0, 80, "abc")
    assert "pdftoppm" not in count_only and "pdfinfo document.pdf" in count_only


async def test_render_pages_round_trips_through_the_sandbox(monkeypatch):
    import json

    from app.config import settings
    from app.services import document_render

    calls = []

    async def fake(method, url, **kwargs):
        calls.append((method, url.rsplit("/", 1)[-1], kwargs.get("params"), kwargs.get("json")))
        if method == "PUT":
            return 200, b'{"written": 3}'
        if method == "POST" and "rm -rf" in kwargs["json"]["command"] and "soffice" not in kwargs["json"]["command"]:
            return 200, b'{"exit_code": 0}'
        if method == "POST":
            return 200, json.dumps({"exit_code": 0, "stdout": "3\npage-1.jpg\npage-2.jpg\n"}).encode()
        return 200, b"\xff\xd8jpeg"

    monkeypatch.setattr(settings, "sandbox_url", "http://sandbox:9000")
    monkeypatch.setattr(document_render, "request_bytes", fake)
    rendering = await document_render.render_pages(b"doc", ".docx", max_pages=2)
    assert rendering.page_count == 3 and rendering.images == [b"\xff\xd8jpeg", b"\xff\xd8jpeg"]
    assert calls[0][0] == "PUT" and calls[0][2]["path"].endswith("/document.docx")
    assert "rm -rf .render/" in calls[-1][3]["command"]
    blocks = rendering.blocks("Filled document")
    assert blocks[0]["text"] == "Filled document, page 1 of 3:" and blocks[1]["type"] == "image"
    monkeypatch.setattr(settings, "sandbox_url", "")
    assert await document_render.render_pages(b"doc", ".docx") is None
