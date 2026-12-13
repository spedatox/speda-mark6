# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Filling the owner's PDF in place: interactive forms and flat pages."""

import io
from pathlib import Path

import pdfplumber
import pytest
from pypdf import PdfReader
from reportlab.lib.colors import black
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.services import pdf_fill
from app.services.ooxml.docx_fill import FillPlanError

FONT = Path(pdf_fill.__file__).resolve().parents[1] / "skills" / "fonts" / "DejaVuSans.ttf"


def _font():
    if "TestDejaVu" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("TestDejaVu", str(FONT)))


def _form_pdf() -> bytes:
    _font()
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=(595, 842))
    c.setFont("TestDejaVu", 11)
    c.drawString(50, 780, "Adı Soyadı")
    c.acroForm.textfield(name="ad_soyad", tooltip="Adı Soyadı", x=150, y=772, width=250, height=18, maxlen=40)
    c.drawString(50, 740, "KVKK onayı")
    c.acroForm.checkbox(name="kvkk", x=150, y=736, size=14, checked=False)
    c.drawString(50, 700, "Cinsiyet")
    c.acroForm.radio(name="cinsiyet", value="Kadin", x=150, y=696, size=14, selected=False)
    c.acroForm.radio(name="cinsiyet", value="Erkek", x=200, y=696, size=14, selected=False)
    c.drawString(50, 660, "Şehir")
    c.acroForm.choice(name="sehir", options=["Ankara", "İstanbul", "İzmir"], value="Ankara",
                      x=150, y=654, width=150, height=18)
    c.showPage()
    c.drawString(50, 780, "İkinci sayfa, dokunulmamalı.")
    c.showPage()
    c.save()
    return out.getvalue()


def _flat_pdf() -> bytes:
    _font()
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=(595, 842))
    c.setFont("TestDejaVu", 11)
    c.drawString(50, 780, "Adı Soyadı: ______________________")
    c.drawString(50, 750, "Telefon:")
    c.drawString(50, 720, "☐ Evli   ☐ Bekar")
    # A ruled two-column table: header row and one row whose value cell is empty.
    c.setStrokeColor(black)
    for y in (680, 660, 640):
        c.line(50, y, 350, y)
    for x in (50, 200, 350):
        c.line(x, 640, x, 680)
    c.drawString(55, 666, "Alan")
    c.drawString(205, 666, "Değer")
    c.drawString(55, 646, "Doğum Yeri")
    c.showPage()
    c.drawString(50, 780, "Ek sayfa.")
    c.showPage()
    c.save()
    return out.getvalue()


def _find(slots, kind, needle):
    matches = [s for s in slots if s.kind == kind and needle in f"{s.text} {s.label} {s.where}"]
    assert len(matches) == 1, (kind, needle, [s.public() for s in slots])
    return matches[0]


def test_interactive_form_fields_are_filled_and_read_back():
    blob = _form_pdf()
    mode, slots = pdf_fill.inspect(blob)
    assert mode == "form"
    name = _find(slots, "text", "ad_soyad")
    assert name.text == "Adı Soyadı" and name.max_length == 40
    radio = _find(slots, "radio", "cinsiyet")
    assert sorted(radio.options) == ["Erkek", "Kadin"]
    choice = _find(slots, "choice", "sehir")
    assert choice.options == ["Ankara", "İstanbul", "İzmir"]
    result = pdf_fill.fill(blob, [
        {"slot": name.id, "value": "Ahmet Erol Bayrak"},
        {"slot": _find(slots, "checkbox", "kvkk").id, "value": True},
        {"slot": radio.id, "value": "Erkek"},
        {"slot": choice.id, "value": "İstanbul"},
    ])
    assert result.verification["ok"], result.verification["problems"]
    assert result.data.startswith(blob)
    fields = PdfReader(io.BytesIO(result.data)).get_fields()
    assert fields["ad_soyad"]["/V"] == "Ahmet Erol Bayrak"
    assert fields["cinsiyet"]["/V"] == "/Erkek" and fields["sehir"]["/V"] == "İstanbul"
    assert str(fields["kvkk"]["/V"]) not in ("/Off", "None")


def test_flat_pdf_blanks_are_written_on_the_page_and_other_pages_untouched():
    blob = _flat_pdf()
    mode, slots = pdf_fill.inspect(blob)
    assert mode == "flat"
    cell = _find(slots, "empty_cell", "Doğum Yeri")
    assert "column 'Değer'" in cell.where
    result = pdf_fill.fill(blob, [
        {"slot": _find(slots, "blank", "Adı Soyadı").id, "value": "Ahmet Erol Bayrak"},
        {"slot": _find(slots, "after_label", "Telefon").id, "value": "0532 000 00 00"},
        {"slot": _find(slots, "checkbox", "⟦box⟧ Evli").id, "value": True},
        {"slot": cell.id, "value": "Ankara"},
    ])
    assert result.verification["ok"], result.verification["problems"]
    assert result.data.startswith(blob)
    with pdfplumber.open(io.BytesIO(blob)) as before, pdfplumber.open(io.BytesIO(result.data)) as pdf:
        text = pdf.pages[0].extract_text()
        assert "0532 000 00 00" in text and "Ankara" in text
        assert pdf.pages[1].extract_text().strip() == "Ek sayfa."
        # The name is written on its own blank: left edge at the underscores, baseline on the line.
        old = {(c["text"], round(c["x0"], 1), round(c["top"], 1)) for c in before.pages[0].chars}
        added = [c for c in pdf.pages[0].chars if (c["text"], round(c["x0"], 1), round(c["top"], 1)) not in old]
        blank = _find(slots, "blank", "Adı Soyadı").box
        first = min((c for c in added if abs(c["top"] - blank[1]) < 12), key=lambda c: c["x0"])
        assert first["text"] == "A" and abs(first["x0"] - blank[0]) < 3 and first["bottom"] <= blank[3] + 1


def test_invalid_pdf_plans_are_refused():
    blob = _form_pdf()
    _, slots = pdf_fill.inspect(blob)
    with pytest.raises(FillPlanError) as refused:
        pdf_fill.fill(blob, [
            {"slot": _find(slots, "radio", "cinsiyet").id, "value": "Diğer"},
            {"slot": _find(slots, "text", "ad_soyad").id, "value": "x" * 41},
            {"slot": "s99", "value": "x"},
        ])
    assert len(refused.value.errors) == 3
