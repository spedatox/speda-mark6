# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fill the owner's DOCX in place.

Three steps, each deterministic code:

* ``inspect`` lists every place a value can be written (a *slot*), found from
  the document's structure: content controls, legacy form fields, merge
  fields, placeholder runs (underscore and dot lines, bracketed placeholders,
  underlined blanks), checkbox glyphs, empty table cells, trailing empty table
  rows, and paragraphs that end in a label with nothing after it. Structure
  only says *where* something can go; what a slot means is left to the model
  that reads the fill map.
* ``apply`` writes a fill plan into those slots and nowhere else. Values take
  the formatting of the blank they replace.
* ``verify`` proves it: every part outside the edited ones is byte-identical,
  each edited part is canonically identical once the targeted slot scopes are
  masked, and every planned value reads back from its slot.

Slot ids are ordinal and the inspection is deterministic, so the same bytes
always give the same ids; ``apply`` re-inspects the original to resolve them.
"""

from __future__ import annotations

import copy
import hashlib
import io
import re
from dataclasses import dataclass, field as dc_field
from typing import Any

from lxml import etree

from app.services.ooxml.package import OoxmlPackage, read_parts

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
XML_NS = "http://www.w3.org/XML/1998/namespace"
MASK_NS = "urn:speda:fill-mask"


def w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def w14(tag: str) -> str:
    return f"{{{W14_NS}}}{tag}"


def wval(el, attr: str = "val") -> str | None:
    return None if el is None else el.get(w(attr))


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_FILL_PART = re.compile(r"^word/(document|header\d*|footer\d*)\.xml$")

# Structural blanks: a line of underscores or dots, or a bracketed template token.
_BLANK = re.compile(
    r"_{3,}"
    r"|(?:\.\s?){4,}|…{2,}"
    r"|\[[^\[\]\n]{1,60}\]"
    r"|\{\{[^{}\n]{1,60}\}\}"
    r"|«[^«»\n]{1,60}»"
    r"|<<[^<>\n]{1,60}>>"
)
_LINE_BLANK = re.compile(r"^(?:_{3,}|(?:\.\s?){4,}|…{2,})$")

# Checkbox glyphs written as characters, and their toggled forms.
_GLYPH_UNCHECKED = {"☐": "☒", "□": "■"}
_GLYPH_CHECKED = {"☒": "☐", "☑": "☐", "■": "□", "✓": "☐", "✔": "☐"}
# Checkbox glyphs written as symbol-font characters (w:sym), common in forms.
_SYM_BOXES = {
    "wingdings": ({"F06F", "F0A8", "F071", "F072"}, {"F0FE", "F0FD", "F078"}, "F0FE", "F0A8"),
    "wingdings 2": ({"F0A3", "F02A"}, {"F052", "F053", "F054", "F051"}, "F053", "F0A3"),
}

_TEXT_UNITS = {w("tab"): "\t", w("br"): "\n", w("cr"): "\n", w("noBreakHyphen"): "-"}

# Schema order of w:rPr children, so an inserted property keeps the file valid.
_RPR_ORDER = [w(t) for t in (
    "rStyle", "rFonts", "b", "bCs", "i", "iCs", "caps", "smallCaps", "strike", "dstrike", "outline",
    "shadow", "emboss", "imprint", "noProof", "snapToGrid", "vanish", "webHidden", "color", "spacing",
    "w", "kern", "position", "sz", "szCs", "highlight", "u", "effect", "bdr", "shd", "fitText",
    "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath")]
_REVISION_TAGS = {w("ins"), w("del"), w("moveFrom"), w("moveTo"), w("rPrChange")}

_INVALID_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")

MAX_SLOTS = 600
MAX_VALUE = 5000
MAX_ROWS = 200
SNIPPET = 110


class FillPlanError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class Slot:
    id: str
    kind: str
    part: str
    scope: Any
    where: str
    text: str = ""
    current: Any = None
    label: str | None = None
    options: list[str] | None = None
    strict_options: bool = False
    max_length: int | None = None
    columns: list[str] | None = None
    empty_rows: int = 0
    # Locators (elements of the inspected tree, or offsets into a paragraph).
    para: Any = None
    span: tuple[int, int] | None = None
    blank: str | None = None
    element: Any = None
    field: dict | None = None
    rows: list = dc_field(default_factory=list)

    def public(self) -> dict:
        out: dict[str, Any] = {"id": self.id, "kind": self.kind, "where": self.where}
        if self.text:
            out["text"] = self.text
        if self.label:
            out["label"] = self.label
        if self.current not in (None, ""):
            out["current"] = self.current
        if self.options is not None:
            out["options"] = self.options
            if not self.strict_options:
                out["free_text_allowed"] = True
        if self.max_length:
            out["max_length"] = self.max_length
        if self.columns is not None:
            out["columns"] = self.columns
            out["empty_rows"] = self.empty_rows
        return out


# ── Tree helpers ────────────────────────────────────────────────────────────

def _ancestors(el):
    parent = el.getparent()
    while parent is not None:
        yield parent
        parent = parent.getparent()


def _nearest(el, tag):
    return next((a for a in _ancestors(el) if a.tag == tag), None)


def _in_fallback(el) -> bool:
    return any(a.tag == f"{{{MC_NS}}}Fallback" for a in _ancestors(el))


def _text(el) -> str:
    parts = []
    for node in el.iter(w("t"), w("tab"), w("br"), w("cr"), w("noBreakHyphen")):
        if node.tag == w("t"):
            if _nearest(node, w("del")) is None:
                parts.append(node.text or "")
        else:
            parts.append(_TEXT_UNITS[node.tag])
    return "".join(parts)


def _clip(text: str, limit: int = SNIPPET) -> str:
    text = " ".join(text.replace("\t", " ").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _snippet(text: str, start: int, end: int, marker: str | None = None) -> str:
    before = text[max(0, start - SNIPPET):start]
    after = text[end:end + SNIPPET]
    middle = text[start:end] if marker is None else marker
    return (("…" if start > SNIPPET else "") + before + "⟦" + middle + "⟧" + after
            + ("…" if end + SNIPPET < len(text) else "")).replace("\t", " ")


@dataclass
class _Unit:
    run: Any
    node: Any
    start: int
    text: str

    @property
    def end(self) -> int:
        return self.start + len(self.text)


class _PartContext:
    def __init__(self, root, heading_styles):
        self.root = root
        self.heading_styles = heading_styles
        self.field_runs: set = set()
        self.blocked: set = set()      # elements whose text is not paragraph text (content controls)

    def run_ok(self, run, para) -> bool:
        if run in self.field_runs:
            return False
        for anc in _ancestors(run):
            if anc is para:
                return True
            if anc.tag in (w("sdt"), w("del"), w("moveFrom"), f"{{{MC_NS}}}Fallback") or anc.tag == w("p"):
                return False
        return False

    def units(self, para) -> tuple[list[_Unit], str]:
        units: list[_Unit] = []
        pos = 0
        for run in para.iter(w("r")):
            if not self.run_ok(run, para):
                continue
            for node in run:
                if node.tag == w("t"):
                    text = node.text or ""
                elif node.tag in _TEXT_UNITS:
                    text = _TEXT_UNITS[node.tag]
                else:
                    continue
                units.append(_Unit(run, node, pos, text))
                pos += len(text)
        return units, "".join(u.text for u in units)


def _heading_styles(pkg: OoxmlPackage) -> set[str]:
    if "word/styles.xml" not in pkg.parts:
        return set()
    ids = set()
    for style in pkg.root("word/styles.xml").iter(w("style")):
        name = (wval(style.find(w("name"))) or "").lower()
        if name.startswith("heading") or name == "title" or style.find(f"{w('pPr')}/{w('outlineLvl')}") is not None:
            ids.add(style.get(w("styleId")))
    return ids


def _is_heading(para, ctx: _PartContext) -> bool:
    ppr = para.find(w("pPr"))
    if ppr is None:
        return False
    if ppr.find(w("outlineLvl")) is not None:
        return True
    return wval(ppr.find(w("pStyle"))) in ctx.heading_styles


def _mark_field_runs(root, ctx: _PartContext) -> list[dict]:
    """Walk complex fields in document order; return the form and merge fields."""
    found: list[dict] = []
    stack: list[dict] = []
    for run in root.iter(w("r")):
        if _in_fallback(run):
            continue
        char = run.find(w("fldChar"))
        kind = wval(char, "fldCharType") if char is not None else None
        if kind == "begin":
            stack.append({"begin": run, "ffdata": char.find(w("ffData")), "instr": "",
                          "separate": None, "result": [], "end": None, "phase": "instr"})
        if stack:
            ctx.field_runs.add(run)
            top = stack[-1]
            instr = run.find(w("instrText"))
            if instr is not None and top["phase"] == "instr":
                top["instr"] += instr.text or ""
            if kind == "separate":
                top["separate"], top["phase"] = run, "result"
            elif kind == "end":
                top["end"] = run
                done = stack.pop()
                if not stack:
                    found.append(done)
            elif kind != "begin" and top["phase"] == "result" and len(stack) == 1:
                top["result"].append(run)
    return found


# ── Inspection ──────────────────────────────────────────────────────────────

def fill_parts(pkg: OoxmlPackage) -> list[str]:
    def order(name: str):
        base = name.rsplit("/", 1)[-1]
        group = 0 if base == "document.xml" else 1 if base.startswith("header") else 2
        number = int(re.sub(r"\D", "", base) or 0)
        return (group, number)
    return sorted((n for n in pkg.names() if _FILL_PART.match(n)), key=order)


def _part_label(part: str) -> str:
    base = part.rsplit("/", 1)[-1].removesuffix(".xml")
    return "body" if base == "document" else base


class _Inspector:
    def __init__(self, pkg: OoxmlPackage):
        self.pkg = pkg
        self.slots: list[Slot] = []
        self.headings = _heading_styles(pkg)

    def add(self, **kwargs) -> Slot:
        slot = Slot(id=f"s{len(self.slots) + 1}", **kwargs)
        self.slots.append(slot)
        return slot

    def run(self) -> list[Slot]:
        for part in fill_parts(self.pkg):
            self.part(part)
        return self.slots

    def part(self, part: str) -> None:
        root = self.pkg.root(part)
        ctx = _PartContext(root, self.headings)
        fields = _mark_field_runs(root, ctx)
        heading_of: dict = {}
        heading = ""
        for para in root.iter(w("p")):
            if _is_heading(para, ctx):
                heading = _clip(_text(para), 60)
            heading_of[para] = heading
        tables = {tbl: i + 1 for i, tbl in enumerate(root.iter(w("tbl")))}

        def where(el) -> str:
            para = el if el.tag == w("p") else _nearest(el, w("p"))
            if para is None:
                para = next(el.iter(w("p")), None)
            bits = [_part_label(part)]
            section = heading_of.get(para, "")
            if section:
                bits.append(f"section '{section}'")
            cell = el if el.tag == w("tc") else _nearest(el, w("tc"))
            if cell is not None:
                row = cell.getparent()
                tbl = _nearest(cell, w("tbl"))
                rows = [r for r in tbl if r.tag == w("tr")]
                index = rows.index(row) + 1 if row in rows else 0
                bits.append(f"table {tables.get(tbl, '?')} row {index}")
                header = _column_header(cell)
                if header:
                    bits.append(f"column '{header}'")
            return " · ".join(bits)

        self.content_controls(part, root, ctx, where)
        self.fields(part, fields, ctx, where)
        self.paragraphs(part, root, ctx, where)
        self.tables(part, root, ctx, where)

    # Content controls ------------------------------------------------------

    def content_controls(self, part, root, ctx, where) -> None:
        for sdt in root.iter(w("sdt")):
            if _in_fallback(sdt):
                continue
            ctx.blocked.add(sdt)
            if any(d is not sdt for d in sdt.iter(w("sdt"))):
                continue  # a container of other controls; its leaves are the slots
            pr = sdt.find(w("sdtPr"))
            if pr is None or any(pr.find(w(t)) is not None for t in
                                 ("docPartObj", "docPartList", "group", "picture", "citation",
                                  "bibliography", "equation")):
                continue
            content = sdt.find(w("sdtContent"))
            if content is None:
                continue
            label = " / ".join(v for v in (wval(pr.find(w("alias"))), wval(pr.find(w("tag")))) if v) or None
            placeholder = pr.find(w("showingPlcHdr")) is not None
            current = None if placeholder else _text(content)
            box = pr.find(w14("checkbox"))
            context = _around(sdt, ctx, "box" if box is not None else "control")
            common = dict(part=part, scope=sdt, where=where(sdt), label=label, element=sdt, text=context)
            if box is not None:
                state = box.find(w14("checked"))
                checked = state is not None and state.get(w14("val")) in ("1", "true")
                self.add(kind="checkbox", current=checked, **common)
                continue
            if pr.find(w("date")) is not None:
                fmt = wval(pr.find(f"{w('date')}/{w('dateFormat')}"))
                self.add(kind="date_control", current=current,
                         **{**common, "label": " · ".join(x for x in (label, f"format {fmt}" if fmt else None) if x) or None})
                continue
            choices = pr.find(w("dropDownList"))
            combo = pr.find(w("comboBox"))
            if choices is not None or combo is not None:
                lst = choices if choices is not None else combo
                options = [item.get(w("displayText")) or item.get(w("value")) or ""
                           for item in lst.findall(w("listItem"))]
                self.add(kind="choice", current=current, options=[o for o in options if o],
                         strict_options=choices is not None, **common)
                continue
            self.add(kind="content_control", current=current, **common)

    # Legacy form fields and merge fields -----------------------------------

    def fields(self, part, fields, ctx, where) -> None:
        for fld in fields:
            begin, end = fld["begin"], fld["end"]
            para = _nearest(begin, w("p"))
            if para is None or _nearest(end, w("p")) is not para or ctx_blocked(begin, ctx):
                continue
            ff = fld["ffdata"]
            instr = fld["instr"].strip()
            current = "".join(_text(r) for r in fld["result"])
            name = wval(ff.find(w("name"))) if ff is not None else None
            help_text = None
            if ff is not None:
                for tag in ("helpText", "statusText"):
                    node = ff.find(w(tag))
                    if node is not None and wval(node):
                        help_text = wval(node)
                        break
            label = " · ".join(x for x in (name, help_text) if x) or None
            context = _around(begin, ctx, "box" if ff is not None and ff.find(w("checkBox")) is not None
                              else "field", end=end)
            common = dict(part=part, scope=para, where=where(para), field=fld, label=label, text=context)
            if ff is not None and ff.find(w("checkBox")) is not None:
                self.add(kind="checkbox", current=_form_checked(ff.find(w("checkBox"))), **common)
            elif ff is not None and ff.find(w("ddList")) is not None:
                options = [wval(e) or "" for e in ff.find(w("ddList")).findall(w("listEntry"))]
                self.add(kind="choice", current=current, options=options, strict_options=True, **common)
            elif ff is not None and (ff.find(w("textInput")) is not None or instr.upper().startswith("FORMTEXT")):
                limit = wval(ff.find(f"{w('textInput')}/{w('maxLength')}"))
                self.add(kind="form_field", current=current.strip() or None,
                         max_length=int(limit) if limit and limit.isdigit() and int(limit) > 0 else None, **common)
            elif instr.upper().startswith("MERGEFIELD"):
                tokens = instr.split()
                merge_name = tokens[1].strip('"') if len(tokens) > 1 else None
                self.add(kind="merge_field", current=None, **{**common, "label": merge_name})

    # Paragraph slots: blanks, glyph checkboxes, labels ----------------------

    def paragraphs(self, part, root, ctx, where) -> None:
        for para in root.iter(w("p")):
            if _in_fallback(para) or ctx_blocked(para, ctx):
                continue
            units, text = ctx.units(para)
            spans = self._blank_spans(units, text)
            items: list[tuple[int, str, dict]] = []
            for start, end, blank in spans:
                items.append((start, "blank", dict(span=(start, end), blank=blank,
                                                   text=_snippet(text, start, end))))
            for unit in units:
                if unit.node.tag != w("t"):
                    continue
                for offset, char in enumerate(unit.text):
                    if char in _GLYPH_UNCHECKED or char in _GLYPH_CHECKED:
                        pos = unit.start + offset
                        if any(s <= pos < e for s, e, _ in spans):
                            continue
                        items.append((pos, "glyph", dict(span=(pos, pos + 1), current=char in _GLYPH_CHECKED,
                                                         text=_snippet(text, pos, pos + 1))))
            for run in para.iter(w("r")):
                if not ctx.run_ok(run, para):
                    continue
                for sym in run.findall(w("sym")):
                    state = _sym_state(sym)
                    if state is not None:
                        offset = _offset_of(sym, para, units)
                        items.append((offset, "sym", dict(element=sym, current=state,
                                                          text=_snippet(text, offset, offset, "box"))))
            items.sort(key=lambda item: item[0])
            for _, kind, extra in items:
                if kind == "blank":
                    self.add(kind="blank", part=part, scope=para, where=where(para), para=para, **extra)
                else:
                    self.add(kind="checkbox", part=part, scope=para, where=where(para),
                             para=para if kind == "glyph" else None, **extra)
            if not items and self._is_label(para, text):
                self.add(kind="after_label", part=part, scope=para, where=where(para), para=para,
                         span=(len(text), len(text)), text=_clip(text) + " ⟦…⟧")

    @staticmethod
    def _blank_spans(units, text) -> list[tuple[int, int, str]]:
        spans = [(m.start(), m.end(), m.group(0)) for m in _BLANK.finditer(text)]
        for unit in units:
            run = unit.run
            underline = wval(run.find(f"{w('rPr')}/{w('u')}"))
            if underline and underline != "none" and unit.text and not unit.text.strip() \
                    and ("\t" in unit.text or len(unit.text) >= 3):
                spans.append((unit.start, unit.end, unit.text))
        spans.sort()
        merged: list[tuple[int, int, str]] = []
        for start, end, blank in spans:
            if merged and start <= merged[-1][1]:
                s, e, b = merged[-1]
                merged[-1] = (s, max(e, end), text[s:max(e, end)])
            else:
                merged.append((start, end, blank))
        return merged

    @staticmethod
    def _is_label(para, text) -> bool:
        stripped = text.rstrip(" \t ")
        if not stripped.endswith(":") or len(stripped) > 120 or len(stripped) < 2:
            return False
        cell = _nearest(para, w("tc"))
        if cell is not None:
            row = cell.getparent()
            if any(_cell_empty(c) for c in row.findall(w("tc")) if c is not cell):
                return False  # the empty neighbour cell is the slot
        return True

    # Tables ------------------------------------------------------------------

    def tables(self, part, root, ctx, where) -> None:
        for tbl in root.iter(w("tbl")):
            if _in_fallback(tbl) or ctx_blocked(tbl, ctx):
                continue
            rows = [r for r in tbl if r.tag == w("tr")]
            if not rows or all(_row_empty(r) for r in rows):
                continue
            trailing: list = []
            for row in reversed(rows):
                if _row_empty(row):
                    trailing.insert(0, row)
                else:
                    break
            row_slot_rows = set(trailing) if len(trailing) >= 2 else set()
            for row in rows:
                if row in row_slot_rows:
                    continue
                for cell in row.findall(w("tc")):
                    if not _cell_empty(cell) or _vmerge_continue(cell):
                        continue
                    left = _row_label(cell)
                    row_text = _clip(" | ".join(_clip(_text(c), 40) for c in row.findall(w("tc")) if _text(c).strip()))
                    self.add(kind="empty_cell", part=part, scope=cell, where=where(cell), element=cell,
                             label=left, text=row_text)
            if row_slot_rows:
                template = trailing[0]
                header_row = rows[0] if rows[0] not in row_slot_rows else None
                columns = []
                for cell in template.findall(w("tc")):
                    header = _column_header(cell) if header_row is not None else ""
                    columns.append(header or f"column {len(columns) + 1}")
                self.add(kind="table_rows", part=part, scope=tbl, where=where(trailing[0].find(w("tc"))),
                         element=tbl, rows=trailing, columns=columns, empty_rows=len(trailing))


def ctx_blocked(el, ctx: _PartContext) -> bool:
    return any(a in ctx.blocked for a in _ancestors(el))


def _around(el, ctx: _PartContext, marker: str, end=None) -> str:
    """The paragraph text around an element, with the element shown as ⟦marker⟧."""
    para = _nearest(el, w("p"))
    if para is None:
        return f"⟦{marker}⟧"
    units, _ = ctx.units(para)
    order = {node: i for i, node in enumerate(para.iter())}
    first = order.get(el, -1)
    last = max((order[n] for n in (end if end is not None else el).iter() if n in order), default=first)
    head = "".join(u.text for u in units if order.get(u.node, -1) < first)
    tail = "".join(u.text for u in units if order.get(u.node, -1) > last)
    return (_clip(head)[-SNIPPET:] + f" ⟦{marker}⟧ " + _clip(tail)).strip()


def _form_checked(box) -> bool:
    state = box.find(w("checked"))
    if state is not None:
        return wval(state) in (None, "1", "true", "on")
    default = box.find(w("default"))
    return default is not None and wval(default) in ("1", "true", "on")


def _offset_of(el, para, units) -> int:
    order = {node: i for i, node in enumerate(para.iter())}
    mine = order.get(el, -1)
    for unit in units:
        if order.get(unit.node, -1) > mine:
            return unit.start
    return units[-1].end if units else 0


def _sym_state(sym) -> bool | None:
    font = (sym.get(w("font")) or "").lower()
    char = (sym.get(w("char")) or "").upper()
    if len(char) == 2:
        char = "F0" + char
    boxes = _SYM_BOXES.get(font)
    if boxes is None:
        return None
    unchecked, checked, _, _ = boxes
    if char in unchecked:
        return False
    if char in checked:
        return True
    return None


def _cell_empty(cell) -> bool:
    if cell.find(f".//{w('tbl')}") is not None or cell.find(f".//{w('drawing')}") is not None \
            or cell.find(f".//{w('pict')}") is not None or cell.find(f".//{w('sdt')}") is not None \
            or cell.find(f".//{w('fldChar')}") is not None or cell.find(f".//{w('sym')}") is not None:
        return False
    return not _text(cell).strip()


def _vmerge_continue(cell) -> bool:
    vm = cell.find(f"{w('tcPr')}/{w('vMerge')}")
    return vm is not None and wval(vm) in (None, "continue")


def _row_empty(row) -> bool:
    cells = row.findall(w("tc"))
    return bool(cells) and all(_cell_empty(c) for c in cells)


def _grid_index(cell) -> int:
    index = 0
    for sibling in cell.getparent().findall(w("tc")):
        if sibling is cell:
            return index
        span = wval(sibling.find(f"{w('tcPr')}/{w('gridSpan')}"))
        index += int(span) if span and span.isdigit() else 1
    return index


def _column_header(cell) -> str:
    tbl = _nearest(cell, w("tbl"))
    rows = [r for r in tbl if r.tag == w("tr")]
    if not rows or rows[0] is cell.getparent():
        return ""
    target = _grid_index(cell)
    for head in rows[0].findall(w("tc")):
        if _grid_index(head) == target:
            return _clip(_text(head), 50)
    return ""


def _row_label(cell) -> str | None:
    cells = cell.getparent().findall(w("tc"))
    for other in reversed(cells[: cells.index(cell)]):
        text = _text(other).strip()
        if text:
            return _clip(text, 60)
    return None


def inspect(pkg: OoxmlPackage) -> list[Slot]:
    return _Inspector(pkg).run()


def fill_map(blob: bytes, name: str) -> dict:
    pkg = OoxmlPackage(blob)
    slots = inspect(pkg)
    return {
        "document": name,
        "sha256": hashlib.sha256(blob).hexdigest(),
        "slot_count": len(slots),
        "slots": [s.public() for s in slots[:MAX_SLOTS]],
        "truncated": len(slots) > MAX_SLOTS,
    }


# ── Plan validation ─────────────────────────────────────────────────────────

def _clean_text(value: Any, slot: Slot, errors: list[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{slot.id}: needs a non-empty string (omit the slot to leave it blank).")
        return None
    if len(value) > MAX_VALUE or _INVALID_XML_CHARS.search(value):
        errors.append(f"{slot.id}: value is too long or contains control characters.")
        return None
    if slot.max_length and len(value) > slot.max_length:
        errors.append(f"{slot.id}: the form field allows at most {slot.max_length} characters.")
        return None
    if slot.options is not None and slot.strict_options and value not in slot.options:
        errors.append(f"{slot.id}: must be one of {slot.options}.")
        return None
    return value


def validate_plan(slots: list[Slot], plan: list[dict]) -> list[tuple[Slot, Any]]:
    by_id = {s.id: s for s in slots}
    errors: list[str] = []
    seen: set[str] = set()
    out: list[tuple[Slot, Any]] = []
    if not isinstance(plan, list) or not plan:
        raise FillPlanError(["The plan must be a non-empty list of {slot, value} entries."])
    for entry in plan:
        if not isinstance(entry, dict) or "slot" not in entry or "value" not in entry:
            errors.append(f"Entry {entry!r} needs 'slot' and 'value'.")
            continue
        slot = by_id.get(entry["slot"])
        if slot is None:
            errors.append(f"{entry['slot']}: no such slot in this document.")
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
        elif slot.kind == "table_rows":
            if not isinstance(value, list) or not value or len(value) > MAX_ROWS or not all(
                    isinstance(row, list) and len(row) <= len(slot.columns or []) and
                    all(isinstance(c, str) and len(c) <= MAX_VALUE and not _INVALID_XML_CHARS.search(c) for c in row)
                    for row in value):
                errors.append(f"{slot.id}: needs a list of rows, each a list of at most "
                              f"{len(slot.columns or [])} strings, in column order {slot.columns}.")
                continue
        else:
            value = _clean_text(value, slot, errors)
            if value is None:
                continue
        out.append((slot, value))
    if errors:
        raise FillPlanError(errors)
    return out


# ── Applying ────────────────────────────────────────────────────────────────

def _new(tag: str, **attrs) -> etree._Element:
    el = etree.Element(w(tag))
    for key, val in attrs.items():
        el.set(w(key), val)
    return el


def _set_rpr(rpr, tag: str, **attrs) -> None:
    existing = rpr.find(w(tag))
    if existing is not None:
        rpr.remove(existing)
    el = _new(tag, **attrs)
    rank = _RPR_ORDER.index(w(tag))
    for i, child in enumerate(rpr):
        if child.tag in _RPR_ORDER and _RPR_ORDER.index(child.tag) > rank:
            rpr.insert(i, el)
            return
    rpr.append(el)


def _value_rpr(template, *, underline: bool = False, drop_highlight: bool = False,
               drop_bold: bool = False) -> etree._Element | None:
    rpr = copy.deepcopy(template) if template is not None else _new("rPr")
    for child in list(rpr):
        if child.tag in _REVISION_TAGS:
            rpr.remove(child)
    style = rpr.find(w("rStyle"))
    if style is not None and wval(style) == "PlaceholderText":
        rpr.remove(style)
    if drop_highlight:
        for tag in ("highlight", "shd"):
            node = rpr.find(w(tag))
            if node is not None:
                rpr.remove(node)
    if drop_bold:
        for tag in ("b", "bCs"):
            node = rpr.find(w(tag))
            if node is not None:
                rpr.remove(node)
    if underline and wval(rpr.find(w("u"))) in (None, "none"):
        _set_rpr(rpr, "u", val="single")
    return rpr if len(rpr) else None


def _value_run(value: str, rpr) -> etree._Element:
    run = _new("r")
    if rpr is not None:
        run.append(copy.deepcopy(rpr))
    for i, line in enumerate(value.split("\n")):
        if i:
            run.append(_new("br"))
        for j, piece in enumerate(line.split("\t")):
            if j:
                run.append(_new("tab"))
            if piece:
                t = _new("t")
                t.text = piece
                if piece != piece.strip() or "  " in piece:
                    t.set(f"{{{XML_NS}}}space", "preserve")
                run.append(t)
    return run


def _strip_ids(el) -> None:
    for node in el.iter():
        for attr in (w14("paraId"), w14("textId")):
            if attr in node.attrib:
                del node.attrib[attr]


class Tracker:
    """Writes edits as Word revisions (w:ins / w:del) the owner can accept or reject."""

    def __init__(self, pkg: OoxmlPackage, author: str, date: str):
        self.author, self.date = author, date
        highest = 0
        for part in fill_parts(pkg):
            for el in pkg.root(part).iter():
                value = el.get(w("id"))
                if value and value.lstrip("-").isdigit():
                    highest = max(highest, int(value))
        self.next_id = highest + 1
        self.ids: list[str] = []

    def _mark(self, tag: str) -> etree._Element:
        el = _new(tag, id=str(self.next_id), author=self.author, date=self.date)
        self.ids.append(str(self.next_id))
        self.next_id += 1
        return el

    def insert(self, run) -> None:
        ins = self._mark("ins")
        run.addprevious(ins)
        ins.append(run)

    def delete(self, runs) -> None:
        for run in runs:
            for node in run.iter(w("t"), w("instrText")):
                node.tag = w("delText") if node.tag == w("t") else w("delInstrText")
                node.set(f"{{{XML_NS}}}space", "preserve")
            mark = self._mark("del")
            run.addprevious(mark)
            mark.append(run)

    def insert_row(self, row) -> None:
        trpr = row.find(w("trPr"))
        if trpr is None:
            trpr = _new("trPr")
            row.insert(1 if row.find(w("tblPrEx")) is not None else 0, trpr)
        trpr.append(self._mark("ins"))


def _put(run, tracker: "Tracker | None") -> None:
    if tracker is not None:
        tracker.insert(run)


def _drop(runs, tracker: "Tracker | None") -> None:
    if tracker is not None:
        tracker.delete(runs)
    else:
        for run in runs:
            run.getparent().remove(run)


def _explode(run) -> list:
    """Split a run so each holds one content node; rendering is unchanged."""
    content = [c for c in run if c.tag != w("rPr")]
    if len(content) <= 1:
        return [run]
    rpr = run.find(w("rPr"))
    parent = run.getparent()
    index = parent.index(run)
    pieces = []
    for node in content:
        piece = etree.Element(run.tag, attrib=dict(run.attrib))
        if rpr is not None:
            piece.append(copy.deepcopy(rpr))
        piece.append(node)
        pieces.append(piece)
    parent.remove(run)
    for offset, piece in enumerate(pieces):
        parent.insert(index + offset, piece)
    return pieces


def _split_text_run(run, at: int) -> None:
    """Split a single-text run at a character offset into two runs."""
    t = run.find(w("t"))
    text = t.text or ""
    twin = etree.Element(run.tag, attrib=dict(run.attrib))
    rpr = run.find(w("rPr"))
    if rpr is not None:
        twin.append(copy.deepcopy(rpr))
    t2 = _new("t")
    t2.text = text[at:]
    t.text = text[:at]
    for node in (t, t2):
        node.set(f"{{{XML_NS}}}space", "preserve")
    twin.append(t2)
    run.addnext(twin)


def _isolate(ctx: _PartContext, para, start: int, end: int) -> list:
    units, _ = ctx.units(para)
    for run in {u.run for u in units if u.start < end and u.end > start}:
        _explode(run)
    for boundary in (start, end):
        units, _ = ctx.units(para)
        for unit in units:
            if unit.node.tag == w("t") and unit.start < boundary < unit.end:
                _split_text_run(unit.run, boundary - unit.start)
                break
    units, _ = ctx.units(para)
    return [u.run for u in units if u.start >= start and u.end <= end and u.end > u.start]


def _apply_blank(ctx, slot: Slot, value: str, tracker=None) -> None:
    start, end = slot.span
    runs = _isolate(ctx, slot.para, start, end)
    if not runs:
        raise RuntimeError(f"{slot.id}: the blank could not be located")
    blank = (slot.blank or "").strip()
    # An underscore line or an underlined empty run is the line the value is written on.
    underline = blank.startswith("_") or not blank
    bracket = bool(blank) and not _LINE_BLANK.match(blank)
    rpr = _value_rpr(runs[0].find(w("rPr")), underline=underline, drop_highlight=bracket)
    new = _value_run(value, rpr)
    runs[0].addprevious(new)
    _put(new, tracker)
    _drop(runs, tracker)


def _apply_after_label(ctx, slot: Slot, value: str, tracker=None) -> None:
    units, text = ctx.units(slot.para)
    last = next((u.run for u in reversed(units) if u.node.tag == w("t")), None)
    rpr = _value_rpr(last.find(w("rPr")) if last is not None else None, drop_bold=True)
    run = _value_run(value if text[-1:].isspace() else " " + value, rpr)
    if last is not None:
        last.addnext(run)
    else:
        slot.para.append(run)
    _put(run, tracker)


def _apply_glyph(ctx, slot: Slot, checked: bool) -> None:
    pos = slot.span[0]
    units, _ = ctx.units(slot.para)
    unit = next(u for u in units if u.node.tag == w("t") and u.start <= pos < u.end)
    char = unit.text[pos - unit.start]
    if checked and char in _GLYPH_UNCHECKED:
        char = _GLYPH_UNCHECKED[char]
    elif not checked and char in _GLYPH_CHECKED:
        char = _GLYPH_CHECKED[char]
    offset = pos - unit.start
    unit.node.text = unit.text[:offset] + char + unit.text[offset + 1:]


def _apply_sym(slot: Slot, checked: bool) -> None:
    sym = slot.element
    _, _, on, off = _SYM_BOXES[(sym.get(w("font")) or "").lower()]
    if _sym_state(sym) != checked:
        sym.set(w("char"), on if checked else off)


def _apply_control(slot: Slot, value: str, tracker=None) -> None:
    sdt = slot.element
    pr = sdt.find(w("sdtPr"))
    content = sdt.find(w("sdtContent"))
    placeholder = pr.find(w("showingPlcHdr"))
    template = pr.find(w("rPr"))
    first_run = next(content.iter(w("r")), None)
    if template is None and first_run is not None:
        template = first_run.find(w("rPr"))
    rpr = _value_rpr(template)
    if placeholder is not None:
        pr.remove(placeholder)
    paragraphs = [c for c in content if c.tag == w("p")]
    if tracker is not None and placeholder is None:
        # The old value stays visible as a deletion next to the new one.
        old = [r for r in content.iter(w("r")) if _nearest(r, w("del")) is None]
        tracker.delete(old)
        new = _value_run(value, rpr)
        (paragraphs[0] if paragraphs else content).append(new)
        tracker.insert(new)
        return
    if paragraphs:
        keep = paragraphs[0]
        for extra in paragraphs[1:]:
            content.remove(extra)
        for child in list(keep):
            if child.tag != w("pPr"):
                keep.remove(child)
        new = _value_run(value, rpr)
        keep.append(new)
    else:
        for child in list(content):
            content.remove(child)
        new = _value_run(value, rpr)
        content.append(new)
    _put(new, tracker)


def _apply_control_checkbox(slot: Slot, checked: bool) -> None:
    sdt = slot.element
    box = sdt.find(f"{w('sdtPr')}/{w14('checkbox')}")
    state = box.find(w14("checked"))
    if state is None:
        state = etree.SubElement(box, w14("checked"))
        box.insert(0, state)
    state.set(w14("val"), "1" if checked else "0")
    glyph = box.find(w14("checkedState" if checked else "uncheckedState"))
    char = chr(int(glyph.get(w14("val")), 16)) if glyph is not None and glyph.get(w14("val")) else ("☒" if checked else "☐")
    t = next(sdt.find(w("sdtContent")).iter(w("t")), None)
    if t is not None:
        t.text = char


def _apply_field_text(slot: Slot, value: str, tracker=None) -> None:
    fld = slot.field
    results = fld["result"]
    template = (results[0] if results else fld["begin"]).find(w("rPr"))
    run = _value_run(value, _value_rpr(template))
    if results:
        results[0].addprevious(run)
        _drop(results, tracker)
    elif fld["separate"] is not None:
        fld["separate"].addnext(run)
    else:
        sep = _new("r")
        sep.append(_new("fldChar", fldCharType="separate"))
        fld["end"].addprevious(sep)
        fld["end"].addprevious(run)
    _put(run, tracker)
    fld["result"] = [run]


def _apply_field_choice(slot: Slot, value: str, tracker=None) -> None:
    dd = slot.field["ffdata"].find(w("ddList"))
    result = dd.find(w("result"))
    if result is None:
        result = _new("result")
        dd.insert(0, result)
    result.set(w("val"), str(slot.options.index(value)))
    _apply_field_text(slot, value, tracker)


def _apply_field_checkbox(slot: Slot, checked: bool) -> None:
    box = slot.field["ffdata"].find(w("checkBox"))
    state = box.find(w("checked"))
    if state is None:
        state = _new("checked")
        box.append(state)
    state.set(w("val"), "1" if checked else "0")


def _apply_merge(slot: Slot, value: str, tracker=None) -> None:
    """A filled merge field becomes plain text, so a later merge cannot revert it."""
    fld = slot.field
    template = (fld["result"][0] if fld["result"] else fld["begin"]).find(w("rPr"))
    begin = fld["begin"]
    run = _value_run(value, _value_rpr(template))
    begin.addprevious(run)
    field_runs = []
    node = begin
    while node is not None:
        field_runs.append(node)
        if node is fld["end"]:
            break
        node = node.getnext()
    _put(run, tracker)
    _drop(field_runs, tracker)


def _cell_rpr(cell):
    para = cell.find(w("p"))
    mark = para.find(f"{w('pPr')}/{w('rPr')}") if para is not None else None
    if mark is not None:
        rpr = _new("rPr")
        for child in mark:
            if child.tag not in _REVISION_TAGS:
                rpr.append(copy.deepcopy(child))
        return rpr
    for other in cell.getparent().findall(w("tc")):
        run = next((r for r in other.iter(w("r")) if r.find(w("t")) is not None), None)
        if run is not None:
            return run.find(w("rPr"))
    return None


def _fill_cell(cell, value: str, tracker=None) -> None:
    if not value:
        return
    para = cell.find(w("p"))
    if para is None:
        para = _new("p")
        cell.append(para)
    rpr = _value_rpr(_cell_rpr(cell))
    for run in [r for r in para if r.tag == w("r")]:
        para.remove(run)  # whitespace only: the cell is empty
    new = _value_run(value, rpr)
    para.append(new)
    _put(new, tracker)


def _apply_rows(slot: Slot, rows: list[list[str]], tracker=None) -> None:
    template = copy.deepcopy(slot.rows[0])
    _strip_ids(template)
    targets = list(slot.rows)
    last = targets[-1]
    for _ in range(len(rows) - len(targets)):
        clone = copy.deepcopy(template)
        last.addnext(clone)
        if tracker is not None:
            tracker.insert_row(clone)
        targets.append(clone)
        last = clone
    for row_el, values in zip(targets, rows):
        cells = row_el.findall(w("tc"))
        for cell, value in zip(cells, values):
            _fill_cell(cell, value, tracker)


def apply(pkg: OoxmlPackage, plan: list[tuple[Slot, Any]], tracker: Tracker | None = None) -> None:
    contexts: dict[str, _PartContext] = {}

    def ctx_for(part: str) -> _PartContext:
        if part not in contexts:
            ctx = _PartContext(pkg.root(part), _heading_styles(pkg))
            _mark_field_runs(ctx.root, ctx)
            for sdt in ctx.root.iter(w("sdt")):
                ctx.blocked.add(sdt)
            contexts[part] = ctx
        return contexts[part]

    # 1. Edits addressed by offsets within a paragraph, last offset first.
    para_items = [(s, v) for s, v in plan if s.para is not None]
    para_items.sort(key=lambda item: (item[0].part, id(item[0].para), -item[0].span[0]))
    for slot, value in para_items:
        ctx = ctx_for(slot.part)
        if slot.kind == "blank":
            _apply_blank(ctx, slot, value, tracker)
        elif slot.kind == "after_label":
            _apply_after_label(ctx, slot, value, tracker)
        else:
            _apply_glyph(ctx, slot, value)
        pkg.mark_changed(slot.part)
    # 2. Everything addressed by element.
    for slot, value in plan:
        if slot.para is not None:
            continue
        if slot.kind == "checkbox" and slot.field is not None:
            _apply_field_checkbox(slot, value)
        elif slot.kind == "checkbox" and slot.element is not None and slot.element.tag == w("sym"):
            _apply_sym(slot, value)
        elif slot.kind == "checkbox":
            _apply_control_checkbox(slot, value)
        elif slot.kind in ("content_control", "date_control") or (slot.kind == "choice" and slot.field is None):
            _apply_control(slot, value, tracker)
        elif slot.kind == "choice":
            _apply_field_choice(slot, value, tracker)
        elif slot.kind == "form_field":
            _apply_field_text(slot, value, tracker)
        elif slot.kind == "merge_field":
            _apply_merge(slot, value, tracker)
        elif slot.kind == "empty_cell":
            _fill_cell(slot.element, value, tracker)
        elif slot.kind == "table_rows":
            _apply_rows(slot, value, tracker)
        else:
            raise RuntimeError(f"{slot.id}: unsupported slot kind {slot.kind}")
        pkg.mark_changed(slot.part)


# ── Verification ────────────────────────────────────────────────────────────

def _outermost(scopes: list) -> list:
    chosen = []
    for scope in scopes:
        if not any(a in scopes for a in _ancestors(scope)) and scope not in chosen:
            chosen.append(scope)
    return chosen


def _masked(root, scopes: list) -> bytes:
    for i, scope in enumerate(_outermost(scopes)):
        mask = etree.Element(f"{{{MASK_NS}}}scope", id=str(i))
        scope.getparent().replace(scope, mask)
    return etree.tostring(root, method="c14n")


def _read_back(slot: Slot, value: Any) -> bool:
    if slot.kind == "checkbox":
        if slot.field is not None:
            state = slot.field["ffdata"].find(f"{w('checkBox')}/{w('checked')}")
            return state is not None and (wval(state) in ("1", "true")) == value
        if slot.element is not None and slot.element.tag == w("sym"):
            return _sym_state(slot.element) == value
        if slot.element is not None and slot.element.tag == w("sdt"):
            state = slot.element.find(f"{w('sdtPr')}/{w14('checkbox')}/{w14('checked')}")
            return state is not None and (state.get(w14("val")) in ("1", "true")) == value
        char = _text(slot.para)
        return any((c in _GLYPH_CHECKED) == value for c in char if c in _GLYPH_CHECKED or c in _GLYPH_UNCHECKED)
    scope_text = _text(slot.scope)
    if slot.kind == "table_rows":
        wanted = [c for row in value for c in row if c]
    else:
        wanted = [value]
    return all(all(piece in scope_text for piece in v.replace("\t", "\n").split("\n") if piece)
               for v in wanted)


def verify(original: bytes, output: bytes, pkg: OoxmlPackage, plan: list[tuple[Slot, Any]]) -> dict:
    """Prove the fill touched only its targets. ``pkg`` is the edited package."""
    problems: list[str] = []
    before, after = read_parts(original), read_parts(output)
    if list(before) != list(after):
        problems.append("The set or order of parts in the file changed.")
    readback = [slot.id for slot, value in plan if not _read_back(slot, value)]
    if readback:
        problems.append(f"Values did not read back from slots {readback}.")
    reference = OoxmlPackage(original)
    reference_slots = {s.id: s for s in inspect(reference)}
    for name in before:
        if name not in pkg.changed:
            if before[name] != after.get(name):
                problems.append(f"Part {name} changed although nothing targeted it.")
            continue
        edited = [slot for slot, _ in plan if slot.part == name]
        mine = _masked(pkg.root(name), [slot.scope for slot in edited])
        theirs = _masked(reference.root(name), [reference_slots[slot.id].scope for slot in edited])
        if mine != theirs:
            problems.append(f"Part {name} changed outside the targeted slots.")
    try:
        from docx import Document
        Document(io.BytesIO(output))
    except Exception as exc:  # the result must still open as a Word document
        problems.append(f"The filled file does not open as a Word document ({type(exc).__name__}).")
    return {"ok": not problems, "problems": problems,
            "checks": ["untouched parts byte-identical", "edited parts identical outside the slots",
                       "every value read back from its slot", "file opens as a Word document"]}


@dataclass
class FillResult:
    data: bytes
    verification: dict
    filled: list[dict]
    remaining: int


def revision_date() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fill(blob: bytes, plan: list[dict], *, track_changes: bool = False, author: str = "Speda") -> FillResult:
    pkg = OoxmlPackage(blob)
    slots = inspect(pkg)
    checked = validate_plan(slots, plan)
    apply(pkg, checked, Tracker(pkg, author, revision_date()) if track_changes else None)
    data = pkg.save()
    verification = verify(blob, data, pkg, checked)
    filled = [{"slot": s.id, "kind": s.kind, "value": v} for s, v in checked]
    return FillResult(data=data, verification=verification, filled=filled, remaining=len(slots) - len(checked))
