"""Search results as a spreadsheet: every match, not a page. Exact amounts, no formulas from ledger text."""
import csv
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.services.solus.payees import PayeeIndex
from app.services.solus.search import groups, totals

HEADERS = ("Date", "Description", "Payee", "Direction", "Amount", "Currency", "From", "To", "Status")
TURKISH = {"Date": "Tarih", "Description": "Açıklama", "Payee": "Kişi / kurum", "Direction": "Yön", "Amount": "Tutar",
    "Currency": "Para birimi", "From": "Nereden", "To": "Nereye", "Status": "Durum", "in": "Gelen", "out": "Giden",
    "transfer": "Transfer", "undone": "Geri alındı", "possible": "Olası", "Transactions": "Hareketler", "Summary": "Özet",
    "Possible": "Olası eşleşmeler", "Total": "Toplam", "Count": "Adet", "Group": "Grup", "No payee": "Kişi / kurum yok",
    "Several payees": "Birden fazla", "No category": "Kategorisiz"}


def rows_of(found, matches, tr):
    index = PayeeIndex(found.payees)
    for match in matches:
        row = match.row
        owners = [found.payee] if found.payee and not match.reason else index.owners(row.id, match.found)
        payee = " / ".join(p.name for p in owners) or (row.details.get("document") or {}).get("party") or ""
        side = lambda sign: " + ".join(a.name for a, v in match.lines if v * sign > 0)
        status = "possible" if match.reason else "undone" if row.id in found.undone else ""
        for currency, value in match.flow.items():
            amount = Decimal(value).scaleb(-found.scales[currency])
            yield (row.occurred_on, row.description, payee, tr(match.direction), amount, currency, side(-1), side(1), tr(status))


def spreadsheet(found, kind, language="en"):
    """(bytes, media type). Runs outside the event loop."""
    tr = (lambda text: TURKISH.get(text, text)) if language == "tr" else (lambda text: text)
    if kind == "csv":
        out = io.StringIO()
        # Excel reads a CSV by locale: Turkish expects semicolons and decimal commas.
        writer = csv.writer(out, delimiter=";" if language == "tr" else ",")
        writer.writerow([tr(h) for h in HEADERS])
        for row in rows_of(found, found.confident, tr):
            amount = str(row[4]).replace(".", ",") if language == "tr" else str(row[4])
            writer.writerow([row[0].isoformat(), *map(literal, row[1:4]), amount, *map(literal, row[5:])])
        return ("\ufeff" + out.getvalue()).encode(), "text/csv; charset=utf-8"
    book = Workbook()
    table(book.active, tr("Transactions"), [tr(h) for h in HEADERS], rows_of(found, found.confident, tr), (12, 60, 26, 11, 14, 10, 24, 24, 13))
    heads = [tr("Group"), tr("Count"), tr("Currency"), tr("in"), tr("out"), tr("transfer")]
    def summary():
        for currency, sides in totals(found).items():
            yield tr("Total"), len(found.counted), currency, *(Decimal(sides[s]) for s in ("in", "out", "transfer"))
        for group in groups(found) if found.query.group_by else []:
            for currency, sides in group["totals"].items():
                yield tr(group["label"]), group["count"], currency, *(Decimal(sides[s]) for s in ("in", "out", "transfer"))
    table(book.create_sheet(), tr("Summary"), heads, summary(), (36, 9, 12, 16, 16, 16))
    if found.possible:
        table(book.create_sheet(), tr("Possible"), [tr(h) for h in HEADERS], rows_of(found, found.possible, tr), (12, 60, 26, 11, 14, 10, 24, 24, 13))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def literal(value):
    """A bank line starting with = or + must open as text, not run as a formula."""
    return "'" + value if value[:1] in {"=", "+", "-", "@", "\t", "\r"} else value


def table(sheet, title, heads, rows, widths):
    sheet.title = title
    sheet.append(heads)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in row])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f":
                cell.data_type = "s"
            elif isinstance(cell.value, Decimal):
                cell.number_format = "#,##0." + "0" * max(0, -cell.value.as_tuple().exponent) if cell.value.as_tuple().exponent else "#,##0"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for position, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(position)].width = width
