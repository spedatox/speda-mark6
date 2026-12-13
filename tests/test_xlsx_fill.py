# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Filling the owner's Excel workbook in place."""

import datetime as dt
import io

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Protection
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table

from app.services.ooxml.docx_fill import FillPlanError
from app.services.ooxml.package import OoxmlPackage, read_parts
from app.services.ooxml.xlsx_fill import fill, inspect


def _book() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Başvuru"
    ws["A1"], ws["A2"], ws["A3"], ws["A4"] = "Adı Soyadı", "Doğum Tarihi", "Bölüm", "Not: ______"
    ws["B2"].number_format = "DD.MM.YYYY"
    dv = DataValidation(type="list", formula1='"Hukuk,Tıp,Mühendislik"')
    ws.add_data_validation(dv)
    dv.add("B3")
    gider = wb.create_sheet("Giderler")
    gider.append(["Kalem", "Tutar", "KDV"])
    gider.append(["Kira", 10000, "=B2*0.2"])
    gider.append([None, None, None])
    gider.append([None, None, None])
    table = Table(displayName="Giderler", ref="A1:C4")
    gider.add_table(table)
    gider["E1"] = "Toplam"
    gider["F1"] = "=SUM(B2:B100)"
    chart = BarChart()
    chart.add_data(Reference(gider, min_col=2, min_row=1, max_row=4), titles_from_data=True)
    gider.add_chart(chart, "H2")
    korumali = wb.create_sheet("Korumalı")
    korumali["A1"] = "Sabit"
    korumali["B5"] = None
    korumali["B5"].protection = Protection(locked=False)
    korumali.protection.sheet = True
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _find(slots, kind, needle):
    matches = [x for x in slots if x.kind == kind and needle in f"{x.where} {x.label} {x.text}"]
    assert len(matches) == 1, (kind, needle, [x.public() for x in slots])
    return matches[0]


def test_workbook_inputs_are_found_from_structure():
    slots = inspect(OoxmlPackage(_book()))
    assert _find(slots, "cell", "'Başvuru' · B1").label == "Adı Soyadı"
    assert _find(slots, "cell", "'Başvuru' · B2").number_format == "date"
    assert _find(slots, "cell", "'Başvuru' · B3").options == ["Hukuk", "Tıp", "Mühendislik"]
    assert _find(slots, "placeholder", "A4").text == "Not: ⟦______⟧"
    rows = _find(slots, "table_rows", "Giderler")
    assert rows.columns == ["Kalem", "Tutar", "KDV"] and rows.empty_rows == 2
    assert _find(slots, "cell", "'Korumalı' · B5").ref == "B5"


def test_fill_keeps_charts_and_formulas_and_only_changes_inputs():
    blob = _book()
    slots = inspect(OoxmlPackage(blob))
    result = fill(blob, [
        {"slot": _find(slots, "cell", "'Başvuru' · B1").id, "value": "Ahmet Erol Bayrak"},
        {"slot": _find(slots, "cell", "'Başvuru' · B2").id, "value": "1998-04-23"},
        {"slot": _find(slots, "cell", "'Başvuru' · B3").id, "value": "Mühendislik"},
        {"slot": _find(slots, "placeholder", "A4").id, "value": "Burslu"},
        {"slot": _find(slots, "table_rows", "Giderler").id,
         "value": [["Aidat", 1500, ""], ["İnternet", 400, ""], ["Elektrik", 900, ""]]},
        {"slot": _find(slots, "cell", "'Korumalı' · B5").id, "value": 42},
    ])
    assert result.verification["ok"], result.verification["problems"]
    before, after = read_parts(blob), read_parts(result.data)
    assert [n for n in before if "chart" in n] and all(before[n] == after[n] for n in before if "chart" in n or "drawing" in n)
    wb = load_workbook(io.BytesIO(result.data))
    ws = wb["Başvuru"]
    assert ws["B1"].value == "Ahmet Erol Bayrak" and ws["B3"].value == "Mühendislik" and ws["A4"].value == "Not: Burslu"
    assert ws["B2"].value == dt.datetime(1998, 4, 23)
    gider = wb["Giderler"]
    assert [[c.value for c in row] for row in gider["A3:B5"]] == [["Aidat", 1500], ["İnternet", 400], ["Elektrik", 900]]
    assert gider.tables["Giderler"].ref == "A1:C5"
    assert gider["F1"].value == "=SUM(B2:B100)"
    assert wb["Korumalı"]["B5"].value == 42
    assert b'fullCalcOnLoad="1"' in after["xl/workbook.xml"]


def test_invalid_workbook_plans_are_refused():
    blob = _book()
    slots = inspect(OoxmlPackage(blob))
    with pytest.raises(FillPlanError):
        fill(blob, [{"slot": _find(slots, "cell", "'Başvuru' · B3").id, "value": "Mimarlık"}])
