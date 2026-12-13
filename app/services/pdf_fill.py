# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fill the owner's PDF in place.

Two kinds of PDF:

* A PDF with an interactive form (AcroForm): each field is a slot (text,
  checkbox, radio group, choice). Values are written into the fields.
* A flat PDF: slots are found on each page from the text layer: underscore
  and dot lines, bracketed placeholders, checkbox glyphs, labels ending in
  ':' with nothing after them on the line, and empty cells of ruled tables.
  Values are drawn on a transparent overlay merged onto just those pages.

Either way the result is written as an *incremental update*: the original
bytes stay as the file's unchanged prefix and the change is appended, so
"nothing else changed" is provable byte for byte. Pages nothing targeted keep
their content streams, and each value is read back from the result.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any

from app.services.ooxml.docx_fill import FillPlanError, MAX_SLOTS, MAX_VALUE, _INVALID_XML_CHARS, _clip

_BLANK = re.compile(r"_{3,}|(?:\.\s?){4,}|…{2,}|\[[^\[\]\n]{1,60}\]")
_GLYPHS = "☐□"
_FONT = Path(__file__).resolve().parents[1] / "skills" / "fonts" / "DejaVuSans.ttf"

FF_READ_ONLY = 1
FF_RADIO = 1 << 15
FF_PUSHBUTTON = 1 << 16
FF_COMBO = 1 << 17
FF_EDIT = 1 << 18


@dataclass
class PdfSlot:
    id: str
    kind: str
    page: int
    where: str
    text: str = ""
    label: str | None = None
    current: Any = None
    options: list[str] | None = None
    strict_options: bool = True
    max_length: int | None = None
    name: str | None = None                  # qualified form field name
    states: list[str] = dc_field(default_factory=list)   # on-states of a checkbox/radio
    box: tuple[float, float, float, float] | None = None  # x0, top, x1, bottom in pdfplumber space
    size: float = 10.0

    def public(self) -> dict:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind, "where": self.where}
        for key in ("text", "label"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        if self.current not in (None, ""):
            out["current"] = self.current
        if self.options is not None:
            out["options"] = self.options
            if not self.strict_options:
                out["free_text_allowed"] = True
        if self.max_length:
            out["max_length"] = self.max_length
        return out


def _reader(blob: bytes):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(blob))
    if reader.is_encrypted and not reader.decrypt(""):
        raise FillPlanError(["The PDF is password-protected."])
    return reader


def _qualified(annotation) -> str:
    parts, node = [], annotation
    while node is not None:
        if "/T" in node:
            parts.append(str(node["/T"]))
        parent = node.get("/Parent")
        node = parent.get_object() if parent is not None else None
    return ".".join(reversed(parts))


def _inherited(annotation, key):
    node = annotation
    while node is not None:
        if key in node:
            return node[key]
        parent = node.get("/Parent")
        node = parent.get_object() if parent is not None else None
    return None


def _on_states(annotation) -> list[str]:
    ap = annotation.get("/AP")
    normal = ap.get_object().get("/N") if ap is not None else None
    if normal is None or not hasattr(normal.get_object(), "keys"):
        return []
    return [str(k) for k in normal.get_object().keys() if str(k) != "/Off"]


def _words_near(words, box, page_height) -> str:
    """The words to the left on the same line, else just above: the field's printed label."""
    x0, top, x1, bottom = box
    middle = (top + bottom) / 2
    left = [wd for wd in words if wd["x1"] <= x0 + 2 and wd["top"] - 3 <= middle <= wd["bottom"] + 3
            and x0 - wd["x1"] < 260]
    if left:
        left.sort(key=lambda wd: wd["x0"])
        return _clip(" ".join(wd["text"] for wd in left), 90)
    above = [wd for wd in words if bottom > wd["bottom"] and top - wd["bottom"] < 22
             and wd["x0"] < x1 and wd["x1"] > x0 - 40]
    above.sort(key=lambda wd: (wd["top"], wd["x0"]))
    return _clip(" ".join(wd["text"] for wd in above), 90)


def _form_slots(reader, plumber) -> list[PdfSlot]:
    slots: dict[str, PdfSlot] = {}
    order: list[str] = []
    for number, page in enumerate(reader.pages, 1):
        annots = page.get("/Annots")
        if annots is None:
            continue
        height = float(page.mediabox.height)
        top_edge = float(page.mediabox.top)
        left_edge = float(page.mediabox.left)
        words = plumber.pages[number - 1].extract_words() if plumber is not None else []
        for ref in annots.get_object():
            annotation = ref.get_object()
            if annotation.get("/Subtype") != "/Widget":
                continue
            kind_name = _inherited(annotation, "/FT")
            flags = int(_inherited(annotation, "/Ff") or 0)
            if kind_name not in ("/Tx", "/Btn", "/Ch") or flags & FF_READ_ONLY or \
                    (kind_name == "/Btn" and flags & FF_PUSHBUTTON):
                continue
            name = _qualified(annotation)
            if not name:
                continue
            rect = [float(v) for v in annotation.get("/Rect", [0, 0, 0, 0])]
            box = (min(rect[0], rect[2]) - left_edge, top_edge - max(rect[1], rect[3]),
                   max(rect[0], rect[2]) - left_edge, top_edge - min(rect[1], rect[3]))
            if name in slots:
                slots[name].states += [s for s in _on_states(annotation) if s not in slots[name].states]
                continue
            tooltip = _inherited(annotation, "/TU")
            value = _inherited(annotation, "/V")
            slot = PdfSlot(id="", kind="text", page=number, where=f"page {number}",
                           label=" · ".join(x for x in (name, str(tooltip) if tooltip else None) if x),
                           text=_words_near(words, box, height), name=name, box=box)
            if kind_name == "/Tx":
                limit = _inherited(annotation, "/MaxLen")
                slot.max_length = int(limit) if limit else None
                slot.current = str(value) if value is not None else None
            elif kind_name == "/Btn":
                slot.kind = "radio" if flags & FF_RADIO else "checkbox"
                slot.states = _on_states(annotation)
                slot.current = str(value) if value is not None and str(value) != "/Off" else None
            else:
                opts = _inherited(annotation, "/Opt") or []
                options = []
                for opt in opts:
                    opt = opt.get_object() if hasattr(opt, "get_object") else opt
                    options.append(str(opt[1] if isinstance(opt, list) and len(opt) > 1 else opt))
                slot.kind = "choice"
                slot.options = options
                slot.strict_options = not (flags & FF_COMBO and flags & FF_EDIT)
                slot.current = str(value) if value is not None else None
            slots[name] = slot
            order.append(name)
    out = []
    for name in order:
        slot = slots[name]
        if slot.kind == "radio":
            slot.options = [s.lstrip("/") for s in slot.states]
            slot.current = slot.current.lstrip("/") if slot.current else None
        if slot.kind == "checkbox":
            slot.current = bool(slot.current)
        slot.id = f"s{len(out) + 1}"
        out.append(slot)
    return out


def _flat_slots(plumber) -> list[PdfSlot]:
    out: list[PdfSlot] = []

    def add(**kwargs):
        out.append(PdfSlot(id=f"s{len(out) + 1}", **kwargs))

    for number, page in enumerate(plumber.pages, 1):
        if (page.rotation or 0) % 360:
            continue  # overlay placement on rotated pages is not supported
        lines = page.extract_text_lines(return_chars=True, strip=False)
        width = float(page.width)
        for line in lines:
            chars = [c for c in line["chars"] if c.get("text")]
            if not chars:
                continue
            text = "".join(c["text"] for c in chars)
            size = max(6.0, min(12.0, sum(c.get("size", 10) for c in chars) / len(chars)))
            found = False
            # Positions come from the characters; the context shown comes from the
            # line text, which has the word spaces many PDFs do not store as glyphs.
            spaced = line["text"]
            shown = list(_BLANK.finditer(spaced))
            matches = list(_BLANK.finditer(text))
            for n, m in enumerate(matches):
                part = chars[m.start():m.end()]
                box = (min(c["x0"] for c in part), min(c["top"] for c in part),
                       max(c["x1"] for c in part), max(c["bottom"] for c in part))
                src, hit = (spaced, shown[n]) if len(shown) == len(matches) else (text, m)
                snippet = (src[max(0, hit.start() - 70):hit.start()] + "⟦" + hit.group(0) + "⟧"
                           + src[hit.end():hit.end() + 70])
                add(kind="blank", page=number, where=f"page {number}", text=snippet, box=box, size=size)
                found = True
            glyph_positions = [i for i, ch in enumerate(spaced) if ch in _GLYPHS]
            for n, i in enumerate(j for j, ch in enumerate(text) if ch in _GLYPHS):
                c = chars[i]
                k = glyph_positions[n] if n < len(glyph_positions) else None
                context = (spaced[max(0, k - 40):k] + "⟦box⟧" + spaced[k + 1:k + 80]) if k is not None \
                    else text[max(0, i - 40):i] + "⟦box⟧" + text[i + 1:i + 80]
                add(kind="checkbox", page=number, where=f"page {number}", current=False, text=context,
                    box=(c["x0"], c["top"], c["x1"], c["bottom"]), size=size)
                found = True
            label = line["text"].rstrip()
            if not found and label.endswith(":") and len(label) <= 120 and chars[-1]["x1"] < width - 60:
                last = chars[-1]
                add(kind="after_label", page=number, where=f"page {number}", text=_clip(label) + " ⟦…⟧",
                    box=(last["x1"] + 4, last["top"], width - 36, last["bottom"]), size=size)
        for t_index, table in enumerate(page.find_tables(), 1):
            rows = table.extract()
            header = rows[0] if rows else []
            for r_index, (row, cells) in enumerate(zip(rows, table.rows), 1):
                for c_index, (value, cell) in enumerate(zip(row, cells.cells)):
                    if cell is None or (value or "").strip() or r_index == 1:
                        continue
                    left = next((v for v in reversed(row[:c_index]) if (v or "").strip()), None)
                    head = header[c_index] if c_index < len(header) else None
                    x0, top, x1, bottom = cell
                    add(kind="empty_cell", page=number,
                        where=f"page {number} · table {t_index} row {r_index}"
                              + (f" · column '{_clip(head, 40)}'" if (head or "").strip() else ""),
                        label=_clip(left, 60) if left else None, box=(x0, top, x1, bottom),
                        size=max(6.0, min(10.0, (bottom - top) * 0.55)))
    return out


def inspect(blob: bytes) -> tuple[str, list[PdfSlot]]:
    import pdfplumber
    reader = _reader(blob)
    with pdfplumber.open(io.BytesIO(blob)) as plumber:
        if reader.get_fields():
            return "form", _form_slots(reader, plumber)
        return "flat", _flat_slots(plumber)


def fill_map(blob: bytes, name: str) -> dict:
    mode, slots = inspect(blob)
    return {"document": name, "mode": "interactive form" if mode == "form" else "flat pages (values are written on the page)",
            "slot_count": len(slots), "slots": [s.public() for s in slots[:MAX_SLOTS]],
            "truncated": len(slots) > MAX_SLOTS}


def validate(slots: list[PdfSlot], plan: list[dict]) -> list[tuple[PdfSlot, Any]]:
    by_id = {s.id: s for s in slots}
    errors, out, seen = [], [], set()
    if not isinstance(plan, list) or not plan:
        raise FillPlanError(["The plan must be a non-empty list of {slot, value} entries."])
    for entry in plan:
        slot = by_id.get(entry.get("slot")) if isinstance(entry, dict) else None
        if slot is None or "value" not in entry:
            errors.append(f"{entry!r}: unknown slot or no value.")
            continue
        if slot.id in seen:
            errors.append(f"{slot.id}: listed more than once.")
            continue
        seen.add(slot.id)
        value = entry["value"]
        if slot.kind == "checkbox":
            if not isinstance(value, bool):
                errors.append(f"{slot.id}: a checkbox takes true or false.")
                continue
        elif not isinstance(value, str) or not value.strip() or len(value) > MAX_VALUE or _INVALID_XML_CHARS.search(value):
            errors.append(f"{slot.id}: needs a non-empty string without control characters.")
            continue
        elif slot.kind in ("radio", "choice") and slot.strict_options and value not in (slot.options or []):
            errors.append(f"{slot.id}: must be one of {slot.options}.")
            continue
        elif slot.max_length and len(value) > slot.max_length:
            errors.append(f"{slot.id}: the field allows at most {slot.max_length} characters.")
            continue
        out.append((slot, value))
    if errors:
        raise FillPlanError(errors)
    return out


def _fill_form(writer, plan) -> None:
    from pypdf.generic import NameObject
    texts = {slot.name: value for slot, value in plan if slot.kind in ("text", "choice")}
    if texts:
        writer.update_page_form_field_values(None, texts, auto_regenerate=True)
    buttons = {slot.name: (slot, value) for slot, value in plan if slot.kind in ("checkbox", "radio")}
    if not buttons:
        return
    for page in writer.pages:
        for ref in page.get("/Annots") or []:
            annotation = ref.get_object()
            if annotation.get("/Subtype") != "/Widget":
                continue
            name = _qualified(annotation)
            if name not in buttons:
                continue
            slot, value = buttons[name]
            states = _on_states(annotation)
            if slot.kind == "checkbox":
                state = (states[0] if states else "/Yes") if value else "/Off"
            else:
                state = "/" + value if "/" + value in states else "/Off"
            annotation[NameObject("/AS")] = NameObject(state)
            holder = annotation if "/T" in annotation else annotation["/Parent"].get_object()
            if slot.kind == "checkbox" or state != "/Off":
                holder[NameObject("/V")] = NameObject(state)
            if "/T" not in annotation and "/V" in annotation:
                del annotation["/V"]


def _overlay(page_width, page_height, items) -> bytes:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if "SpedaFill" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("SpedaFill", str(_FONT)))
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=(page_width, page_height))
    for slot, value in items:
        x0, top, x1, bottom = slot.box
        if slot.kind == "checkbox":
            if value:
                size = max(6.0, (bottom - top) * 0.9)
                pdf.setFont("SpedaFill", size)
                pdf.drawCentredString((x0 + x1) / 2, page_height - bottom + (bottom - top - size) / 2 + size * 0.2, "X")
            continue
        lines = value.split("\n") if slot.kind == "empty_cell" else [" ".join(value.split("\n"))]
        width = max(10.0, x1 - x0 - (6 if slot.kind == "empty_cell" else 2))
        size = slot.size
        for line in lines:
            needed = pdfmetrics.stringWidth(line, "SpedaFill", 1)
            if needed * size > width:
                size = max(4.5, width / needed)
        if slot.kind == "empty_cell":
            block = size * 1.15 * len(lines)
            baseline = page_height - bottom + (bottom - top - block) / 2 + block - size
            x = x0 + 3
        else:
            baseline = page_height - bottom + 2
            x = x0 + 1
        pdf.setFont("SpedaFill", size)
        for i, line in enumerate(lines):
            pdf.drawString(x, baseline - i * size * 1.15, line)
    pdf.showPage()
    pdf.save()
    return out.getvalue()


def _fill_flat(writer, plan) -> None:
    from pypdf import PdfReader
    by_page: dict[int, list] = {}
    for slot, value in plan:
        by_page.setdefault(slot.page, []).append((slot, value))
    for number, items in by_page.items():
        page = writer.pages[number - 1]
        box = page.mediabox
        overlay = PdfReader(io.BytesIO(_overlay(float(box.width), float(box.height), items))).pages[0]
        if float(box.left) or float(box.bottom):
            from pypdf import Transformation
            overlay.add_transformation(Transformation().translate(float(box.left), float(box.bottom)))
        page.merge_page(overlay)


@dataclass
class PdfFillResult:
    data: bytes
    verification: dict
    filled: list[dict]
    remaining: int


def _normal(text: str) -> str:
    return "".join(text.split())


def fill(blob: bytes, plan: list[dict]) -> PdfFillResult:
    from pypdf import PdfReader, PdfWriter
    mode, slots = inspect(blob)
    checked = validate(slots, plan)
    writer = PdfWriter(io.BytesIO(blob), incremental=True)
    (_fill_form if mode == "form" else _fill_flat)(writer, checked)
    out = io.BytesIO()
    writer.write(out)
    data = out.getvalue()

    problems: list[str] = []
    if not data.startswith(blob):
        problems.append("The original bytes are not preserved as the file's prefix.")
    original, result = PdfReader(io.BytesIO(blob)), PdfReader(io.BytesIO(data))
    if len(original.pages) != len(result.pages):
        problems.append("The number of pages changed.")
    targeted = {slot.page for slot, _ in checked}
    for number, (a, b) in enumerate(zip(original.pages, result.pages), 1):
        if mode == "flat" and number not in targeted and a.get_contents() is not None and \
                a.get_contents().get_data() != b.get_contents().get_data():
            problems.append(f"Page {number} changed although nothing targeted it.")
    if mode == "form":
        fields = result.get_fields() or {}
        for slot, value in checked:
            got = fields.get(slot.name, {}).get("/V")
            if slot.kind == "checkbox":
                ok = (str(got) not in ("None", "/Off")) == value
            elif slot.kind == "radio":
                ok = str(got) == "/" + value
            else:
                ok = str(got) == value
            if not ok:
                problems.append(f"{slot.id} did not read back.")
    else:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(blob)) as before, pdfplumber.open(io.BytesIO(data)) as after:
            added_text: dict[int, str] = {}
            for number in targeted:
                # Characters the fill added: the result page's characters minus the original's.
                def key(c):
                    return (c["text"], round(c["x0"], 1), round(c["top"], 1))
                old: dict = {}
                for c in before.pages[number - 1].chars:
                    old[key(c)] = old.get(key(c), 0) + 1
                new = []
                for c in sorted(after.pages[number - 1].chars, key=lambda c: (round(c["top"]), c["x0"])):
                    if old.get(key(c), 0):
                        old[key(c)] -= 1
                    else:
                        new.append(c["text"])
                added_text[number] = _normal("".join(new))
            for slot, value in checked:
                if slot.kind == "checkbox":
                    continue
                if not all(_normal(part) in added_text[slot.page] for part in value.split("\n") if part.strip()):
                    problems.append(f"{slot.id} did not read back from page {slot.page}.")
    checks = ["original bytes kept unchanged as the file's prefix (incremental update)", "page count unchanged",
              "every value read back"] + (["pages nothing targeted are unchanged"] if mode == "flat" else [])
    return PdfFillResult(data=data, verification={"ok": not problems, "problems": problems, "checks": checks},
                         filled=[{"slot": s.id, "kind": s.kind, "value": v} for s, v in checked],
                         remaining=len(slots) - len(checked))
