# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Office files are read in reading order with their structure."""

import io

from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from app.services.office_read import read_docx, read_pptx, read_xlsx
from app.services.ooxml.docx_edit import edit
from app.services.pdf_navigation import preview_pdf, render_pdf_page


def _docx() -> bytes:
    doc = Document()
    doc.add_heading("Kira Sözleşmesi", level=1)
    intro = doc.add_paragraph("Taraflar aşağıdaki şartlarda anlaşmıştır.")
    doc.add_comment(intro.runs, text="Taraf isimleri eksik", author="Avukat")
    doc.add_paragraph("Kira bedeli aylık ödenir.", style="List Number")
    doc.add_paragraph("Depozito iade edilir.", style="List Number")
    doc.add_paragraph("Not", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Kalem", "Tutar"
    table.cell(1, 0).text, table.cell(1, 1).text = "Kira", "20.000 TL"
    doc.add_paragraph("Tablodan sonra gelen paragraf.")
    doc.sections[0].footer.paragraphs[0].text = "Gizli"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_word_reads_in_order_with_tables_lists_comments_and_revisions():
    blob = edit(_docx(), [{"op": "replace_all", "find": "20.000 TL", "replace": "25.000 TL"}],
                track_changes=True, author="Speda").data
    text = read_docx(blob)
    assert "# Kira Sözleşmesi" in text
    assert "1. Kira bedeli aylık ödenir." in text and "2. Depozito iade edilir." in text and "- Not" in text
    assert "| Kalem | Tutar |" in text and "{+25.000 TL+}{-20.000 TL-}" in text
    assert text.index("| Kalem") < text.index("Tablodan sonra")
    assert "tracked changes" in text
    assert "Gizli" in text.split("## Page footers")[1]
    assert "Avukat on “Taraflar aşağıdaki şartlarda anlaşmıştır.”: Taraf isimleri eksik" in text
    assert "\ue000" not in text and "\ue001" not in text


def test_powerpoint_reads_shapes_tables_charts_and_notes():
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Satışlar"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(4), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Bölge", "Ciro"
    table.cell(1, 0).text, table.cell(1, 1).text = "Ege", "12"
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series("Ciro", (10, 14))
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1.5), Inches(4), Inches(2), data)
    slide.notes_slide.notes_text_frame.text = "Q2 artışını vurgula"
    out = io.BytesIO()
    deck.save(out)
    text = read_pptx(out.getvalue())
    assert "## Slide 1" in text and "### Satışlar" in text
    assert "| Bölge | Ciro |" in text and "Ciro — Q1: 10, Q2: 14" in text
    assert text.index("Q1: 10") < text.index("| Bölge")  # the chart sits above the table
    assert "Speaker notes: Q2 artışını vurgula" in text


def test_excel_reads_formulas_with_values_and_merges():
    wb = Workbook()
    ws = wb.active
    ws.title = "Bütçe"
    ws["A1"], ws["B1"], ws["B2"], ws["B3"] = "Toplam", 10, 20, "=SUM(B1:B2)"
    ws.merge_cells("C1:D1")
    hidden = wb.create_sheet("Gizli")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "x"
    out = io.BytesIO()
    wb.save(out)
    text = read_xlsx(out.getvalue())
    assert "## Sheet 'Bütçe'" in text and "B3: =SUM(B1:B2) → (not calculated)" in text
    assert "Merged: C1:D1" in text and "## Sheet 'Gizli' (hidden)" in text


def test_pdf_page_renders_and_scans_are_flagged():
    from reportlab.pdfgen import canvas
    out = io.BytesIO()
    c = canvas.Canvas(out)
    c.rect(100, 100, 200, 200, fill=1)   # a page with no text at all, like a scan
    c.showPage()
    c.save()
    blob = out.getvalue()
    assert "no text layer" in preview_pdf(blob)
    total, image = render_pdf_page(blob, 1)
    assert total == 1 and image.startswith(b"\xff\xd8")
    assert render_pdf_page(blob, 2) == (1, None)


def test_pdf_layout_recovers_tables_locally_when_the_sandbox_is_unavailable(monkeypatch):
    import asyncio

    from reportlab.lib.colors import black
    from reportlab.pdfgen import canvas

    from app.services import pdf_layout

    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=(595, 842))
    c.drawString(50, 780, "Fiyat listesi")
    c.setStrokeColor(black)
    for y in (700, 680, 660):
        c.line(50, y, 350, y)
    for x in (50, 200, 350):
        c.line(x, 660, x, 700)
    c.drawString(55, 686, "Ürün")
    c.drawString(205, 686, "Fiyat")
    c.drawString(55, 666, "Kalem")
    c.drawString(205, 666, "12 TL")
    c.showPage()
    c.save()

    async def no_sandbox(*args, **kwargs):
        return None

    monkeypatch.setattr(pdf_layout, "sandbox_job", no_sandbox)
    result = asyncio.run(pdf_layout.read_layout(out.getvalue(), 1, 9))
    assert result["engine"] == "tables_only" and result["last_page"] == 5
    assert "Fiyat listesi" in result["markdown"]
    assert "| Ürün | Fiyat |" in result["markdown"] and "| Kalem | 12 TL |" in result["markdown"]


def test_pdf_layout_uses_docling_output_from_the_sandbox(monkeypatch):
    import asyncio
    import json as _json

    from app.services import pdf_layout

    seen = {}

    async def fake_job(files, command, **kwargs):
        seen["command"] = command
        return {"exit_code": 0, "stdout": _json.dumps({"engine": "docling", "markdown": "# Başlık\n\n| a | b |"})}, {}

    monkeypatch.setattr(pdf_layout, "sandbox_job", fake_job)
    result = asyncio.run(pdf_layout.read_layout(b"%PDF-", 3, 4, ocr=True))
    assert result == {"engine": "docling", "first_page": 3, "last_page": 4, "markdown": "# Başlık\n\n| a | b |"}
    assert "pdf_layout.py document.pdf 3 4 ocr" in seen["command"]
