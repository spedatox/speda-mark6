# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fill the owner's Excel workbook in place.

The workbook's XML is edited directly: openpyxl would rewrite the whole file
and drop charts, images and features it does not model. Slots are input cells,
found from structure:

* unlocked cells on a protected sheet (the author marked them as inputs)
* empty cells with a data-validation rule (its list gives the options)
* empty cells right of a text label
* cell strings holding a placeholder (underscores, dots, [..], {{..}})
* trailing empty rows of an Excel table (extra rows extend the table)

Formulas are never written over. The workbook is set to recalculate on open,
so totals that depend on the inputs are right when the owner opens it.
"""

from __future__ import annotations

import copy
import datetime as dt
import io
import posixpath
import re
from dataclasses import dataclass, field as dc_field
from typing import Any

from lxml import etree

from app.services.ooxml.docx_fill import (
    MASK_NS, MAX_ROWS, MAX_SLOTS, MAX_VALUE, FillPlanError, _BLANK, _INVALID_XML_CHARS, _clip)
from app.services.ooxml.package import OoxmlPackage, read_parts

S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"

_DATE_FORMATS = set(range(14, 23)) | {45, 46, 47}


def s(tag: str) -> str:
    return f"{{{S_NS}}}{tag}"


def col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


def col_letters(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def split_ref(ref: str) -> tuple[int, int]:
    m = re.fullmatch(r"\$?([A-Z]{1,3})\$?(\d+)", ref)
    if not m:
        raise ValueError(ref)
    return int(m.group(2)), col_index(m.group(1))


def _range(ref: str) -> tuple[int, int, int, int]:
    a, _, b = ref.partition(":")
    r1, c1 = split_ref(a)
    r2, c2 = split_ref(b or a)
    return r1, c1, r2, c2


@dataclass
class XSlot:
    id: str
    kind: str
    part: str
    sheet: str
    ref: str
    where: str
    label: str | None = None
    current: Any = None
    options: list[str] | None = None
    number_format: str | None = None
    columns: list[str] | None = None
    empty_rows: int = 0
    text: str = ""
    span: tuple[int, int] | None = None
    table_part: str | None = None
    table_cols: list[tuple[int, str, str | None]] = dc_field(default_factory=list)  # (col, name, formula)
    table_rows: list[int] = dc_field(default_factory=list)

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
        if self.number_format:
            out["format"] = self.number_format
        if self.columns is not None:
            out["columns"] = self.columns
            out["empty_rows"] = self.empty_rows
        return out


class _Book:
    def __init__(self, pkg: OoxmlPackage):
        self.pkg = pkg
        self.shared = []
        if "xl/sharedStrings.xml" in pkg.parts:
            for si in pkg.root("xl/sharedStrings.xml").findall(s("si")):
                self.shared.append("".join(t.text or "" for t in si.iter(s("t"))))
        self.formats: list[tuple[int, bool]] = []      # per style index: (numFmtId, locked)
        self.codes: dict[int, str] = {}
        if "xl/styles.xml" in pkg.parts:
            styles = pkg.root("xl/styles.xml")
            for fmt in styles.iter(s("numFmt")):
                self.codes[int(fmt.get("numFmtId"))] = fmt.get("formatCode") or ""
            xfs = styles.find(s("cellXfs"))
            for xf in (xfs if xfs is not None else []):
                prot = xf.find(s("protection"))
                locked = not (prot is not None and prot.get("locked") in ("0", "false"))
                self.formats.append((int(xf.get("numFmtId") or 0), locked))
        self.sheets: list[tuple[str, str]] = []
        rels = self.rels("xl/workbook.xml")
        for sheet in pkg.root("xl/workbook.xml").iter(s("sheet")):
            target = rels.get(sheet.get(f"{{{R_NS}}}id"))
            if target and target in pkg.parts and sheet.get("state") not in ("hidden", "veryHidden"):
                self.sheets.append((sheet.get("name"), target))

    def rels(self, part: str) -> dict[str, str]:
        folder, base = posixpath.split(part)
        rel_part = f"{folder}/_rels/{base}.rels"
        if rel_part not in self.pkg.parts:
            return {}
        out = {}
        for rel in self.pkg.root(rel_part).iter(f"{{{PKG_REL}}}Relationship"):
            target = rel.get("Target") or ""
            if rel.get("TargetMode") == "External":
                continue
            out[rel.get("Id")] = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                posixpath.join(folder, target))
        return out

    def cell_text(self, c) -> str:
        kind = c.get("t")
        if kind == "s":
            v = c.find(s("v"))
            try:
                return self.shared[int(v.text)] if v is not None else ""
            except (ValueError, IndexError):
                return ""
        if kind == "inlineStr":
            return "".join(t.text or "" for t in c.iter(s("t")))
        v = c.find(s("v"))
        return v.text or "" if v is not None else ""

    def number_format(self, style: int) -> tuple[int, str | None]:
        fid = self.formats[style][0] if 0 <= style < len(self.formats) else 0
        return fid, self.codes.get(fid)

    def is_date(self, style: int) -> bool:
        fid, code = self.number_format(style)
        if fid in _DATE_FORMATS:
            return True
        return bool(code) and bool(re.search(r"(?<![\"\\])[dmy]", re.sub(r'"[^"]*"|\[[^\]]*\]', "", code.lower())))


def _grid(root) -> dict[tuple[int, int], Any]:
    grid = {}
    for row in root.iter(s("row")):
        for c in row.findall(s("c")):
            if c.get("r"):
                grid[split_ref(c.get("r"))] = c
    return grid


def _is_empty(c) -> bool:
    return c is None or (c.find(s("f")) is None and c.find(s("v")) is None and c.find(s("is")) is None)


def _merged(root) -> list[tuple[int, int, int, int]]:
    return [_range(m.get("ref")) for m in root.iter(s("mergeCell")) if m.get("ref")]


def _validations(root) -> list[tuple[list, list[str] | None]]:
    out = []
    for dv in root.iter(s("dataValidation")):
        ranges = [_range(r) for r in (dv.get("sqref") or "").split()]
        formula = dv.find(s("formula1"))
        options = None
        if dv.get("type") == "list" and formula is not None and (formula.text or "").startswith('"'):
            options = [o.strip() for o in formula.text.strip('"').split(",")]
        out.append((ranges, options))
    return out


def _inside(r, c, box) -> bool:
    return box[0] <= r <= box[2] and box[1] <= c <= box[3]


def inspect(pkg: OoxmlPackage) -> list[XSlot]:
    book = _Book(pkg)
    slots: list[XSlot] = []

    def add(**kwargs) -> XSlot:
        slot = XSlot(id=f"s{len(slots) + 1}", **kwargs)
        slots.append(slot)
        return slot

    for sheet_name, part in book.sheets:
        root = pkg.root(part)
        grid = _grid(root)
        merged = _merged(root)
        validations = _validations(root)
        protected = root.find(s("sheetProtection")) is not None and \
            root.find(s("sheetProtection")).get("sheet") in ("1", "true")
        texts = {k: book.cell_text(c) for k, c in grid.items()}

        def label_left(r, col):
            for cc in range(col - 1, max(0, col - 4), -1):
                text = texts.get((r, cc), "").strip()
                if text:
                    return text if not _looks_number(text) else None
            return None

        def header_above(r, col):
            for rr in range(r - 1, max(0, r - 40), -1):
                text = texts.get((rr, col), "").strip()
                if text and not _looks_number(text):
                    return text
            return None

        def covered(r, col):
            return any(_inside(r, col, m) and (r, col) != (m[0], m[1]) for m in merged)

        table_cells: set[tuple[int, int]] = set()
        for rel_target in book.rels(part).values():
            if "/tables/" not in rel_target or rel_target not in pkg.parts:
                continue
            table = pkg.root(rel_target)
            r1, c1, r2, c2 = _range(table.get("ref"))
            header_rows = int(table.get("headerRowCount", "1"))
            columns = []
            for offset, tc in enumerate(table.iter(s("tableColumn"))):
                formula = tc.find(s("calculatedColumnFormula"))
                columns.append((c1 + offset, tc.get("name"), formula.text if formula is not None else None))
            for r in range(r1, r2 + 1):
                for col in range(c1, c2 + 1):
                    table_cells.add((r, col))
            body = list(range(r1 + header_rows, r2 + 1))
            trailing = []
            for r in reversed(body):
                if all(_is_empty(grid.get((r, col))) for col, _, f in columns if not f):
                    trailing.insert(0, r)
                else:
                    break
            add(kind="table_rows", part=part, sheet=sheet_name, ref=table.get("ref"),
                where=f"sheet '{sheet_name}' · table '{table.get('displayName') or table.get('name')}'",
                columns=[name for _, name, f in columns if not f], empty_rows=len(trailing),
                table_part=rel_target, table_cols=columns, table_rows=trailing,
                label="formula columns fill themselves" if any(f for _, _, f in columns) else None)

        candidates: dict[tuple[int, int], str] = {}
        max_row = max((k[0] for k in grid), default=0)
        max_col = max((k[1] for k in grid), default=0)
        for (r, col), c in grid.items():
            style = int(c.get("s") or 0)
            unlocked = 0 <= style < len(book.formats) and not book.formats[style][1]
            if protected and unlocked and _is_empty(c):
                candidates[(r, col)] = "input"
        for ranges, options in validations:
            for box in ranges:
                for r in range(box[0], min(box[2], box[0] + 200) + 1):
                    for col in range(box[1], min(box[3], box[1] + 30) + 1):
                        if _is_empty(grid.get((r, col))):
                            candidates.setdefault((r, col), "validated")
        for (r, col), text in texts.items():
            if not text.strip() or _looks_number(text) or grid[(r, col)].find(s("f")) is not None:
                continue
            target_col = col + 1
            for m in merged:
                if (m[0], m[1]) == (r, col):
                    target_col = m[3] + 1
            if target_col <= max_col + 1 and _is_empty(grid.get((r, target_col))):
                candidates.setdefault((r, target_col), "after_label")

        for (r, col) in sorted(candidates):
            if (r, col) in table_cells or covered(r, col) or r > max_row + 1:
                continue
            ref = f"{col_letters(col)}{r}"
            c = grid.get((r, col))
            style = int(c.get("s") or 0) if c is not None else _column_style(root, col)
            fid, code = book.number_format(style)
            options = next((o for ranges, o in validations if o and any(_inside(r, col, b) for b in ranges)), None)
            label = label_left(r, col)
            header = header_above(r, col)
            add(kind="cell", part=part, sheet=sheet_name, ref=ref,
                where=f"sheet '{sheet_name}' · {ref}" + (f" · column '{_clip(header, 40)}'" if header and header != label else ""),
                label=_clip(label, 60) if label else None, options=options,
                number_format="date" if book.is_date(style) else (code or (None if fid == 0 else f"builtin {fid}")))

        for (r, col), c in sorted(grid.items()):
            text = texts.get((r, col), "")
            if c.get("t") not in ("s", "inlineStr", "str") or c.find(s("f")) is not None:
                continue
            for m in _BLANK.finditer(text):
                ref = f"{col_letters(col)}{r}"
                add(kind="placeholder", part=part, sheet=sheet_name, ref=ref, where=f"sheet '{sheet_name}' · {ref}",
                    text=text[max(0, m.start() - 80):m.start()] + "⟦" + m.group(0) + "⟧" + text[m.end():m.end() + 80],
                    span=(m.start(), m.end()))
    return slots


def _looks_number(text: str) -> bool:
    return bool(re.fullmatch(r"[-+]?[\d.,]+%?", text.strip()))


def _column_style(root, col: int) -> int:
    for c in root.iter(s("col")):
        if int(c.get("min")) <= col <= int(c.get("max")) and c.get("style"):
            return int(c.get("style"))
    return 0


def fill_map(blob: bytes, name: str) -> dict:
    slots = inspect(OoxmlPackage(blob))
    return {"document": name, "slot_count": len(slots), "slots": [x.public() for x in slots[:MAX_SLOTS]],
            "truncated": len(slots) > MAX_SLOTS}


# ── Writing ─────────────────────────────────────────────────────────────────

def _row(root, r: int, created: list):
    data = root.find(s("sheetData"))
    for row in data.findall(s("row")):
        n = int(row.get("r"))
        if n == r:
            return row
        if n > r:
            new = etree.Element(s("row"), r=str(r))
            row.addprevious(new)
            created.append(new)
            return new
    new = etree.SubElement(data, s("row"), r=str(r))
    created.append(new)
    return new


def _cell(root, r: int, col: int, created: list, style: int | None = None):
    row = _row(root, r, created)
    ref = f"{col_letters(col)}{r}"
    for c in row.findall(s("c")):
        n = split_ref(c.get("r"))[1]
        if n == col:
            return c
        if n > col:
            new = etree.Element(s("c"), r=ref)
            c.addprevious(new)
            break
    else:
        new = etree.SubElement(row, s("c"), r=ref)
    if style:
        new.set("s", str(style))
    if row not in created:
        created.append(new)
    return new


def _excel_serial(day: dt.date) -> float:
    return (day - dt.date(1899, 12, 30)).days


def _write(book: _Book, c, value) -> None:
    for child in list(c):
        if child.tag in (s("v"), s("is")):
            c.remove(child)
    if "t" in c.attrib:
        del c.attrib["t"]
    style = int(c.get("s") or 0)
    if isinstance(value, bool):
        c.set("t", "b")
        etree.SubElement(c, s("v")).text = "1" if value else "0"
    elif isinstance(value, (int, float)):
        etree.SubElement(c, s("v")).text = repr(value) if isinstance(value, float) else str(value)
    elif book.is_date(style) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        etree.SubElement(c, s("v")).text = str(_excel_serial(dt.date.fromisoformat(value)))
    else:
        c.set("t", "inlineStr")
        is_ = etree.SubElement(c, s("is"))
        t = etree.SubElement(is_, s("t"))
        t.text = value
        if value != value.strip() or "\n" in value:
            t.set(f"{{{XML_NS}}}space", "preserve")


def _validate(slots: list[XSlot], plan: list[dict]) -> list[tuple[XSlot, Any]]:
    by_id = {x.id: x for x in slots}
    errors, out, seen = [], [], set()
    if not isinstance(plan, list) or not plan:
        raise FillPlanError(["The plan must be a non-empty list of {slot, value} entries."])
    for entry in plan:
        slot = by_id.get(entry.get("slot")) if isinstance(entry, dict) else None
        if slot is None or "value" not in entry or slot.id in seen:
            errors.append(f"{entry!r}: unknown or repeated slot, or no value.")
            continue
        seen.add(slot.id)
        value = entry["value"]
        if slot.kind == "table_rows":
            ok = isinstance(value, list) and 0 < len(value) <= MAX_ROWS and all(
                isinstance(row, list) and len(row) <= len(slot.columns) and
                all(isinstance(v, (str, int, float, bool)) and not (isinstance(v, str) and (
                    len(v) > MAX_VALUE or _INVALID_XML_CHARS.search(v))) for v in row) for row in value)
            if not ok:
                errors.append(f"{slot.id}: needs rows, each a list of at most {len(slot.columns)} values "
                              f"in column order {slot.columns}.")
                continue
        elif isinstance(value, str):
            if not value.strip() or len(value) > MAX_VALUE or _INVALID_XML_CHARS.search(value):
                errors.append(f"{slot.id}: needs a non-empty string without control characters.")
                continue
            if slot.options and value not in slot.options:
                errors.append(f"{slot.id}: must be one of {slot.options}.")
                continue
        elif not isinstance(value, (int, float, bool)) or slot.kind == "placeholder":
            errors.append(f"{slot.id}: needs a string, number or true/false.")
            continue
        out.append((slot, value))
    if errors:
        raise FillPlanError(errors)
    return out


@dataclass
class XlsxFillResult:
    data: bytes
    verification: dict
    filled: list[dict]
    remaining: int


def _normalised(root, masks: list, created: list) -> bytes:
    for el in created:
        if el.getparent() is not None:
            el.getparent().remove(el)
    for i, el in enumerate(masks):
        if el.getparent() is not None:
            el.getparent().replace(el, etree.Element(f"{{{MASK_NS}}}scope", id=str(i)))
    for row in root.iter(s("row")):
        row.attrib.pop("spans", None)
    for dim in root.iter(s("dimension")):
        dim.attrib.pop("ref", None)
    return etree.tostring(root, method="c14n")


def fill(blob: bytes, plan: list[dict]) -> XlsxFillResult:
    pkg = OoxmlPackage(blob)
    book = _Book(pkg)
    slots = inspect(pkg)
    checked = _validate(slots, plan)
    targets: dict[str, list] = {}     # part -> existing cells written (to mask)
    created: dict[str, list] = {}     # part -> created rows/cells (to remove before comparing)
    written: list[tuple[str, str, str, Any]] = []   # (sheet, part, ref, value) for read-back
    for slot, value in checked:
        root = pkg.root(slot.part)
        grid = _grid(root)
        made = created.setdefault(slot.part, [])
        if slot.kind == "table_rows":
            data_cols = [(col, f) for col, _, f in slot.table_cols]
            rows = list(slot.table_rows)
            r1, c1, r2, c2 = _range(slot.ref)
            template_row = rows[0] if rows else r2
            while len(rows) < len(value):
                r2 += 1
                rows.append(r2)
            for r, values in zip(rows, value):
                inputs = iter(values)
                for col, formula in data_cols:
                    style = grid.get((template_row, col))
                    style = int(style.get("s") or 0) if style is not None else None
                    c = grid.get((r, col))
                    existed = c is not None
                    if c is None:
                        c = _cell(root, r, col, made, style)
                    if formula:
                        if c.find(s("f")) is None:
                            etree.SubElement(c, s("f")).text = formula
                        continue
                    v = next(inputs, "")
                    if v == "":
                        continue
                    if existed:
                        targets.setdefault(slot.part, []).append(c)
                    _write(book, c, v)
                    written.append((slot.sheet, slot.part, f"{col_letters(col)}{r}", v))
            if r2 != _range(slot.ref)[2]:
                new_ref = f"{col_letters(c1)}{r1}:{col_letters(c2)}{r2}"
                table = pkg.root(slot.table_part)
                table.set("ref", new_ref)
                auto = table.find(s("autoFilter"))
                if auto is not None:
                    auto.set("ref", new_ref)
                pkg.mark_changed(slot.table_part)
        elif slot.kind == "placeholder":
            r, col = split_ref(slot.ref)
            c = grid[(r, col)]
            text = book.cell_text(c)
            targets.setdefault(slot.part, []).append(c)
            new = text[:slot.span[0]] + str(value) + text[slot.span[1]:]
            _write(book, c, new)
            written.append((slot.sheet, slot.part, slot.ref, new))
        else:
            r, col = split_ref(slot.ref)
            c = grid.get((r, col))
            if c is None:
                c = _cell(root, r, col, made, _column_style(root, col) or None)
            else:
                targets.setdefault(slot.part, []).append(c)
            _write(book, c, value)
            written.append((slot.sheet, slot.part, slot.ref, value))
        pkg.mark_changed(slot.part)

    workbook = pkg.root("xl/workbook.xml")
    calc = workbook.find(s("calcPr"))
    if calc is None:
        calc = etree.SubElement(workbook, s("calcPr"))
    if calc.get("fullCalcOnLoad") != "1":
        calc.set("fullCalcOnLoad", "1")
        pkg.mark_changed("xl/workbook.xml")
    data = pkg.save()

    problems: list[str] = []
    before, after = read_parts(blob), read_parts(data)
    if list(before) != list(after):
        problems.append("The set or order of parts in the file changed.")
    reference = OoxmlPackage(blob)
    for name in before:
        if name not in pkg.changed:
            if before[name] != after.get(name):
                problems.append(f"Part {name} changed although nothing targeted it.")
            continue
        if name in targets or name in created:
            ref_root = reference.root(name)
            ref_grid = _grid(ref_root)
            ref_masks = [ref_grid[split_ref(c.get("r"))] for c in targets.get(name, [])]
            if _normalised(pkg.root(name), targets.get(name, []), created.get(name, [])) != \
                    _normalised(ref_root, ref_masks, []):
                problems.append(f"Part {name} changed outside the filled cells.")
        else:
            mine, theirs = copy.deepcopy(pkg.root(name)), copy.deepcopy(reference.root(name))
            for root in (mine, theirs):
                for el in root.iter(s("calcPr"), s("table"), s("autoFilter")):
                    el.attrib.pop("fullCalcOnLoad", None)
                    el.attrib.pop("ref", None)
            if etree.tostring(mine, method="c14n") != etree.tostring(theirs, method="c14n"):
                problems.append(f"Part {name} changed beyond recalculation and table size.")
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data))
        for sheet, _, ref, value in written:
            got = wb[sheet][ref].value
            if isinstance(got, dt.datetime) and isinstance(value, str):
                got = got.date().isoformat()
            if got != value and str(got) != str(value):
                problems.append(f"{sheet}!{ref} did not read back.")
    except Exception as exc:
        problems.append(f"The filled workbook does not open ({type(exc).__name__}).")
    return XlsxFillResult(
        data=data,
        verification={"ok": not problems, "problems": problems,
                      "checks": ["untouched parts byte-identical", "sheets identical outside the filled cells",
                                 "every value read back", "workbook opens"],
                      "note": "The workbook recalculates its formulas when opened."},
        filled=[{"slot": x.id, "kind": x.kind, "value": v} for x, v in checked],
        remaining=len(slots) - len(checked))
