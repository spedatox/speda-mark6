# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fill the owner's PowerPoint template in place.

Slots on each slide, found from structure: placeholder text inside a
paragraph (underscore and dot lines, [..], {{..}}, «..»), empty placeholder
shapes (an empty title, subtitle or body the layout expects to be filled), and
empty table cells. Values take the formatting of the text they replace, or of
the paragraph's end-of-paragraph properties when the shape is empty. Only the
slide parts that hold a filled slot change, and only inside those slots.
"""

from __future__ import annotations

import copy
import io
import posixpath
from dataclasses import dataclass
from typing import Any

from lxml import etree

from app.services.ooxml.docx_fill import (
    MASK_NS, MAX_SLOTS, MAX_VALUE, FillPlanError, _BLANK, _INVALID_XML_CHARS, _clip)
from app.services.ooxml.package import OoxmlPackage, read_parts

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def a(tag: str) -> str:
    return f"{{{A_NS}}}{tag}"


def p(tag: str) -> str:
    return f"{{{P_NS}}}{tag}"


@dataclass
class PSlot:
    id: str
    kind: str
    part: str
    slide: int
    where: str
    scope: Any
    text: str = ""
    label: str | None = None
    span: tuple[int, int] | None = None

    def public(self) -> dict:
        out = {"id": self.id, "kind": self.kind, "where": self.where}
        if self.text:
            out["text"] = self.text
        if self.label:
            out["label"] = self.label
        return out


def slide_parts(pkg: OoxmlPackage) -> list[str]:
    rels = {}
    rel_part = "ppt/_rels/presentation.xml.rels"
    for rel in pkg.root(rel_part).iter(f"{{{PKG_REL}}}Relationship"):
        rels[rel.get("Id")] = posixpath.normpath(posixpath.join("ppt", rel.get("Target")))
    out = []
    for sld in pkg.root("ppt/presentation.xml").iter(p("sldId")):
        target = rels.get(sld.get(f"{{{R_NS}}}id"))
        if target in pkg.parts:
            out.append(target)
    return out


def _units(para) -> tuple[list, str]:
    units, pos = [], 0
    for child in para:
        if child.tag == a("r"):
            t = child.find(a("t"))
            text = (t.text or "") if t is not None else ""
        elif child.tag == a("br"):
            text = "\n"
        else:
            continue
        units.append((child, pos, text))
        pos += len(text)
    return units, "".join(u[2] for u in units)


def _shape_name(sp) -> str:
    c_nv = sp.find(f".//{p('cNvPr')}")
    return c_nv.get("name") if c_nv is not None else "shape"


def _placeholder(sp) -> str | None:
    ph = sp.find(f"{p('nvSpPr')}/{p('nvPr')}/{p('ph')}")
    if ph is None:
        return None
    return ph.get("type") or "body"


def _body_text(body) -> str:
    return "\n".join(_units(par)[1] for par in body.findall(a("p")))


def inspect(pkg: OoxmlPackage) -> list[PSlot]:
    slots: list[PSlot] = []

    def add(**kwargs):
        slots.append(PSlot(id=f"s{len(slots) + 1}", **kwargs))

    for number, part in enumerate(slide_parts(pkg), 1):
        root = pkg.root(part)
        title = ""
        for sp in root.iter(p("sp")):
            if _placeholder(sp) in ("title", "ctrTitle"):
                body = sp.find(p("txBody"))
                title = _clip(_body_text(body), 50) if body is not None else ""
        heading = f"slide {number}" + (f" '{title}'" if title else "")
        for sp in root.iter(p("sp")):
            body = sp.find(p("txBody"))
            if body is None:
                continue
            name = _shape_name(sp)
            kind = _placeholder(sp)
            text = _body_text(body)
            if kind in ("dt", "ftr", "sldNum"):
                continue
            if not text.strip() and kind is not None:
                add(kind="empty_placeholder", part=part, slide=number, scope=body,
                    where=f"{heading} · {kind} placeholder '{name}'", label=kind)
                continue
            for par in body.findall(a("p")):
                _, ptext = _units(par)
                for m in _BLANK.finditer(ptext):
                    add(kind="blank", part=part, slide=number, scope=par, span=(m.start(), m.end()),
                        where=f"{heading} · shape '{name}'",
                        text=ptext[max(0, m.start() - 80):m.start()] + "⟦" + m.group(0) + "⟧" + ptext[m.end():m.end() + 80])
        for t_index, tbl in enumerate(root.iter(a("tbl")), 1):
            rows = tbl.findall(a("tr"))
            header = [_body_text(tc.find(a("txBody"))) if tc.find(a("txBody")) is not None else ""
                      for tc in rows[0].findall(a("tc"))] if rows else []
            for r_index, tr in enumerate(rows, 1):
                cells = tr.findall(a("tc"))
                for c_index, tc in enumerate(cells):
                    if tc.get("hMerge") or tc.get("vMerge") or r_index == 1:
                        continue
                    body = tc.find(a("txBody"))
                    if body is None or _body_text(body).strip():
                        continue
                    left = next((_body_text(x.find(a("txBody"))) for x in reversed(cells[:c_index])
                                 if x.find(a("txBody")) is not None and _body_text(x.find(a("txBody"))).strip()), None)
                    head = header[c_index] if c_index < len(header) else ""
                    add(kind="empty_cell", part=part, slide=number, scope=tc,
                        where=f"{heading} · table {t_index} row {r_index}" + (f" · column '{_clip(head, 40)}'" if head.strip() else ""),
                        label=_clip(left, 60) if left else None)
    return slots


def fill_map(blob: bytes, name: str) -> dict:
    slots = inspect(OoxmlPackage(blob))
    return {"document": name, "slot_count": len(slots), "slots": [x.public() for x in slots[:MAX_SLOTS]],
            "truncated": len(slots) > MAX_SLOTS}


def _run(text: str, rpr) -> etree._Element:
    run = etree.Element(a("r"))
    if rpr is not None:
        props = copy.deepcopy(rpr)
        props.tag = a("rPr")
        run.append(props)
    etree.SubElement(run, a("t")).text = text
    return run


def _split(run, at: int) -> None:
    t = run.find(a("t"))
    twin = copy.deepcopy(run)
    twin.find(a("t")).text = (t.text or "")[at:]
    t.text = (t.text or "")[:at]
    run.addnext(twin)


def _apply_blank(slot: PSlot, value: str) -> None:
    para = slot.scope
    start, end = slot.span
    for boundary in (start, end):
        for run, pos, text in _units(para)[0]:
            if run.tag == a("r") and pos < boundary < pos + len(text):
                _split(run, boundary - pos)
                break
    covered = [run for run, pos, text in _units(para)[0] if pos >= start and pos + len(text) <= end and text]
    rpr = covered[0].find(a("rPr"))
    for i, line in enumerate(value.split("\n")):
        if i:
            covered[0].addprevious(etree.Element(a("br")))
        covered[0].addprevious(_run(line, rpr))
    for run in covered:
        para.remove(run)


def _fill_body(body, value: str) -> None:
    paragraphs = body.findall(a("p"))
    first = paragraphs[0] if paragraphs else etree.SubElement(body, a("p"))
    end = first.find(a("endParaRPr"))
    ppr = first.find(a("pPr"))
    for extra in paragraphs[1:]:
        body.remove(extra)
    for child in list(first):
        if child.tag not in (a("pPr"), a("endParaRPr")):
            first.remove(child)
    lines = value.split("\n")
    target = first
    for i, line in enumerate(lines):
        if i:
            target = etree.Element(a("p"))
            if ppr is not None:
                target.append(copy.deepcopy(ppr))
            if end is not None:
                target.append(copy.deepcopy(end))
            body.append(target)
        run = _run(line, end)
        marker = target.find(a("endParaRPr"))
        if marker is not None:
            marker.addprevious(run)
        else:
            target.append(run)


@dataclass
class PptxFillResult:
    data: bytes
    verification: dict
    filled: list[dict]
    remaining: int


def fill(blob: bytes, plan: list[dict]) -> PptxFillResult:
    pkg = OoxmlPackage(blob)
    slots = inspect(pkg)
    by_id = {x.id: x for x in slots}
    errors, checked, seen = [], [], set()
    if not isinstance(plan, list) or not plan:
        raise FillPlanError(["The plan must be a non-empty list of {slot, value} entries."])
    for entry in plan:
        slot = by_id.get(entry.get("slot")) if isinstance(entry, dict) else None
        value = entry.get("value") if isinstance(entry, dict) else None
        if slot is None or slot.id in seen or not isinstance(value, str) or not value.strip() \
                or len(value) > MAX_VALUE or _INVALID_XML_CHARS.search(value):
            errors.append(f"{entry!r}: unknown or repeated slot, or not a non-empty string.")
            continue
        seen.add(slot.id)
        checked.append((slot, value))
    if errors:
        raise FillPlanError(errors)
    # Later spans in a paragraph first, so earlier offsets stay valid.
    for slot, value in sorted(checked, key=lambda item: -(item[0].span or (0, 0))[0]):
        if slot.kind == "blank":
            _apply_blank(slot, value)
        else:
            _fill_body(slot.scope if slot.kind == "empty_placeholder" else slot.scope.find(a("txBody")), value)
        pkg.mark_changed(slot.part)
    data = pkg.save()

    problems = []
    before, after = read_parts(blob), read_parts(data)
    if list(before) != list(after):
        problems.append("The set or order of parts in the file changed.")
    reference = OoxmlPackage(blob)
    ref_slots = {x.id: x for x in inspect(reference)}
    for name in before:
        if name not in pkg.changed:
            if before[name] != after.get(name):
                problems.append(f"Part {name} changed although nothing targeted it.")
            continue
        mine_scopes = list(dict.fromkeys(x.scope for x, _ in checked if x.part == name))
        theirs_scopes = list(dict.fromkeys(ref_slots[x.id].scope for x, _ in checked if x.part == name))
        for root, scopes in ((pkg.root(name), mine_scopes), (reference.root(name), theirs_scopes)):
            for i, scope in enumerate(scopes):
                scope.getparent().replace(scope, etree.Element(f"{{{MASK_NS}}}scope", id=str(i)))
        if etree.tostring(pkg.root(name), method="c14n") != etree.tostring(reference.root(name), method="c14n"):
            problems.append(f"Part {name} changed outside the filled slots.")
    try:
        from pptx import Presentation
        deck = Presentation(io.BytesIO(data))
        texts = []
        for slide in deck.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    texts.append(shape.text_frame.text)
                if shape.has_table:
                    texts.extend(cell.text for row in shape.table.rows for cell in row.cells)
        joined = "\n".join(texts).replace("\x0b", "\n")
        for slot, value in checked:
            if not all(line in joined for line in value.split("\n") if line):
                problems.append(f"{slot.id} did not read back.")
    except Exception as exc:
        problems.append(f"The filled deck does not open ({type(exc).__name__}).")
    return PptxFillResult(
        data=data,
        verification={"ok": not problems, "problems": problems,
                      "checks": ["untouched parts byte-identical", "slides identical outside the filled slots",
                                 "every value read back", "deck opens"]},
        filled=[{"slot": x.id, "kind": x.kind, "value": v} for x, v in checked],
        remaining=len(slots) - len(checked))
