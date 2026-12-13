# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Change wording in the owner's DOCX in place.

Paragraphs get ordinal ids (``p1``…) over the body, headers and footers in
document order, so the same bytes always give the same ids. Edits are always
built as Word revisions authored by the agent, which keeps both the old and
new text in the tree and lets ``verify`` prove that only the targeted
paragraphs changed. When the owner wants a clean file, the agent's own
revisions are then accepted, a deterministic transform limited to the
revision ids this edit created.

Operations:

* ``replace_text``: an exact passage in one paragraph (it must occur once there)
* ``replace_paragraph``: the whole visible text of a paragraph
* ``insert_after``: new paragraphs after one, in its style (one per line)
* ``delete_paragraph``
* ``replace_all``: an exact passage everywhere it occurs
"""

from __future__ import annotations

import copy
import io
from dataclasses import dataclass
from typing import Any

from lxml import etree

from app.services.ooxml.docx_fill import (
    MASK_NS, MAX_VALUE, FillPlanError, Tracker, _INVALID_XML_CHARS, _PartContext, _ancestors, _clip,
    _heading_styles, _in_fallback, _is_heading, _isolate, _mark_field_runs, _nearest, _new, _part_label,
    _put, _value_rpr, _value_run, fill_parts, revision_date, w)
from app.services.ooxml.package import OoxmlPackage, read_parts

MAX_EDITS = 300
PAGE_CHARS = 12000


@dataclass
class Para:
    id: str
    part: str
    element: Any
    where: str
    style: str | None
    text: str
    hidden_content: bool

    def public(self) -> dict:
        out = {"id": self.id, "where": self.where, "text": self.text}
        if self.style:
            out["style"] = self.style
        if self.hidden_content:
            out["note"] = "also holds fields or content controls not shown here"
        return out


def _contexts(pkg: OoxmlPackage) -> dict[str, _PartContext]:
    headings = _heading_styles(pkg)
    out = {}
    for part in fill_parts(pkg):
        ctx = _PartContext(pkg.root(part), headings)
        _mark_field_runs(ctx.root, ctx)
        for sdt in ctx.root.iter(w("sdt")):
            ctx.blocked.add(sdt)
        out[part] = ctx
    return out


def paragraphs(pkg: OoxmlPackage, contexts: dict[str, _PartContext] | None = None) -> list[Para]:
    contexts = contexts or _contexts(pkg)
    out: list[Para] = []
    for part, ctx in contexts.items():
        heading = ""
        for para in ctx.root.iter(w("p")):
            if _in_fallback(para) or any(a.tag == w("del") for a in _ancestors(para)):
                continue
            units, text = ctx.units(para)
            if _is_heading(para, ctx):
                heading = _clip(text, 60)
            bits = [_part_label(part)]
            if heading and not _is_heading(para, ctx):
                bits.append(f"section '{heading}'")
            cell = _nearest(para, w("tc"))
            if cell is not None:
                tbl = _nearest(cell, w("tbl"))
                rows = [r for r in tbl if r.tag == w("tr")]
                row = cell.getparent()
                bits.append(f"table row {rows.index(row) + 1 if row in rows else '?'} "
                            f"cell {row.findall(w('tc')).index(cell) + 1 if cell in row.findall(w('tc')) else '?'}")
            ppr = para.find(w("pPr"))
            style = ppr.find(w("pStyle")).get(w("val")) if ppr is not None and ppr.find(w("pStyle")) is not None else None
            hidden = any(r in ctx.field_runs for r in para.iter(w("r"))) or para.find(f".//{w('sdt')}") is not None
            out.append(Para(id=f"p{len(out) + 1}", part=part, element=para, where=" · ".join(bits),
                            style=style, text=text, hidden_content=hidden))
    return out


def outline(blob: bytes, name: str, offset: int = 0) -> dict:
    pkg = OoxmlPackage(blob)
    paras = paragraphs(pkg)
    page, used = [], 0
    index = offset
    while index < len(paras):
        item = paras[index].public()
        size = len(item["text"]) + 80
        if page and used + size > PAGE_CHARS:
            break
        page.append(item)
        used += size
        index += 1
    return {"document": name, "paragraph_count": len(paras), "offset": offset, "paragraphs": page,
            "next_offset": index if index < len(paras) else None}


# ── Validation ──────────────────────────────────────────────────────────────

def _string(value, label, errors, *, allow_empty=False) -> str | None:
    if not isinstance(value, str) or (not allow_empty and not value):
        errors.append(f"{label} must be a{' ' if allow_empty else ' non-empty '}string.")
        return None
    if len(value) > MAX_VALUE or _INVALID_XML_CHARS.search(value):
        errors.append(f"{label} is too long or contains control characters.")
        return None
    return value


def _occurrences(text: str, find: str) -> list[int]:
    out, start = [], text.find(find)
    while start >= 0:
        out.append(start)
        start = text.find(find, start + len(find))
    return out


@dataclass
class _Span:
    para: Para
    start: int
    end: int
    value: str


def plan_edits(paras: list[Para], edits: list[dict]) -> tuple[list[_Span], list[Para], list[tuple[Para, list[str]]], dict]:
    by_id = {p.id: p for p in paras}
    errors: list[str] = []
    spans: list[_Span] = []
    deletes: list[Para] = []
    inserts: list[tuple[Para, list[str]]] = []
    counts: dict[str, int] = {}
    if not isinstance(edits, list) or not edits or len(edits) > MAX_EDITS:
        raise FillPlanError([f"edits must be a list of 1 to {MAX_EDITS} operations."])
    for n, edit in enumerate(edits, 1):
        label = f"edit {n}"
        op = edit.get("op") if isinstance(edit, dict) else None
        if op == "replace_all":
            find = _string(edit.get("find"), f"{label} find", errors)
            value = _string(edit.get("replace"), f"{label} replace", errors, allow_empty=True)
            if find is None or value is None:
                continue
            found = 0
            for para in paras:
                for start in _occurrences(para.text, find):
                    spans.append(_Span(para, start, start + len(find), value))
                    found += 1
            if not found:
                errors.append(f"{label}: '{_clip(find, 60)}' does not occur in the document.")
            counts[label] = found
            continue
        para = by_id.get(edit.get("paragraph")) if isinstance(edit, dict) else None
        if op not in ("replace_text", "replace_paragraph", "insert_after", "delete_paragraph"):
            errors.append(f"{label}: unknown op {op!r}.")
            continue
        if para is None:
            errors.append(f"{label}: no paragraph {edit.get('paragraph')!r}.")
            continue
        if op == "replace_text":
            find = _string(edit.get("find"), f"{label} find", errors)
            value = _string(edit.get("replace"), f"{label} replace", errors, allow_empty=True)
            if find is None or value is None:
                continue
            hits = _occurrences(para.text, find)
            if len(hits) != 1:
                errors.append(f"{label}: '{_clip(find, 60)}' occurs {len(hits)} times in {para.id}; "
                              "quote a longer, unique passage.")
                continue
            spans.append(_Span(para, hits[0], hits[0] + len(find), value))
        elif op == "replace_paragraph":
            value = _string(edit.get("text"), f"{label} text", errors)
            if value is None:
                continue
            if "\n" in value:
                errors.append(f"{label}: one paragraph only; use insert_after for more paragraphs.")
                continue
            spans.append(_Span(para, 0, len(para.text), value))
        elif op == "insert_after":
            value = _string(edit.get("text"), f"{label} text", errors)
            if value is None:
                continue
            inserts.append((para, [line for line in value.split("\n")]))
        else:
            deletes.append(para)
    # Spans in one paragraph must not overlap, and a deleted paragraph takes no other edit.
    by_para: dict[str, list[_Span]] = {}
    for span in spans:
        by_para.setdefault(span.para.id, []).append(span)
    for pid, group in by_para.items():
        group.sort(key=lambda s: s.start)
        for a, b in zip(group, group[1:]):
            if b.start < a.end or (a.start == a.end == b.start):
                errors.append(f"{pid}: two edits overlap in the same text.")
                break
        if any(p.id == pid for p in deletes):
            errors.append(f"{pid}: is deleted and also edited.")
    if len({p.id for p in deletes}) != len(deletes):
        errors.append("A paragraph is deleted twice.")
    if errors:
        raise FillPlanError(errors)
    return spans, deletes, inserts, counts


# ── Applying ────────────────────────────────────────────────────────────────

def _first_rpr(ctx, para):
    units, _ = ctx.units(para)
    run = next((u.run for u in units if u.node.tag == w("t")), None)
    if run is not None:
        return run.find(w("rPr"))
    mark = para.find(f"{w('pPr')}/{w('rPr')}")
    return mark


def _mark_paragraph(para, tracker: Tracker, kind: str) -> None:
    ppr = para.find(w("pPr"))
    if ppr is None:
        ppr = _new("pPr")
        para.insert(0, ppr)
    rpr = ppr.find(w("rPr"))
    if rpr is None:
        rpr = _new("rPr")
        sect = ppr.find(w("sectPr"))
        change = ppr.find(w("pPrChange"))
        anchor = sect if sect is not None else change
        if anchor is not None:
            anchor.addprevious(rpr)
        else:
            ppr.append(rpr)
    rpr.insert(0, tracker._mark(kind))


def _apply_span(ctx, span: _Span, tracker: Tracker) -> None:
    para = span.para.element
    if span.start == span.end:
        new = _value_run(span.value, _value_rpr(_first_rpr(ctx, para)))
        units, _ = ctx.units(para)
        if units:
            units[-1].run.addnext(new)
        else:
            para.append(new)
        tracker.insert(new)
        return
    runs = _isolate(ctx, para, span.start, span.end)
    template = runs[0].find(w("rPr"))
    if span.value:
        new = _value_run(span.value, _value_rpr(template))
        runs[0].addprevious(new)
        tracker.insert(new)
    tracker.delete(runs)


def _apply_delete(para, tracker: Tracker) -> None:
    runs = [r for r in para.iter(w("r")) if _nearest(r, w("p")) is para
            and not any(a.tag == w("del") for a in _ancestors(r))]
    tracker.delete(runs)
    _mark_paragraph(para, tracker, "del")


def _apply_insert(ctx, anchor, lines: list[str], tracker: Tracker) -> list:
    template_rpr = _value_rpr(_first_rpr(ctx, anchor))
    ppr = anchor.find(w("pPr"))
    created, after = [], anchor
    for line in lines:
        para = _new("p")
        if ppr is not None:
            copied = copy.deepcopy(ppr)
            for tag in ("sectPr", "pPrChange", "rPr"):
                node = copied.find(w(tag))
                if node is not None:
                    copied.remove(node)
            para.append(copied)
        _mark_paragraph(para, tracker, "ins")
        if line:
            run = _value_run(line, template_rpr)
            para.append(run)
            _put(run, tracker)
        after.addnext(para)
        after = para
        created.append(para)
    return created


@dataclass
class EditResult:
    data: bytes
    verification: dict
    applied: int
    replaced_counts: dict


def _masked(root, scopes: list, extras: list) -> bytes:
    for extra in extras:
        extra.getparent().remove(extra)
    for i, scope in enumerate(dict.fromkeys(scopes)):
        if any(a in scopes for a in _ancestors(scope)):
            continue
        mask = etree.Element(f"{{{MASK_NS}}}scope", id=str(i))
        scope.getparent().replace(scope, mask)
    return etree.tostring(root, method="c14n")


def accept_own(pkg: OoxmlPackage, ids: set[str]) -> None:
    """Accept exactly the revisions with these ids, leaving any others alone."""
    for part in fill_parts(pkg):
        root = pkg.root(part)
        changed = False
        for mark in list(root.iter(w("ins"), w("del"))):
            if mark.get(w("id")) not in ids:
                continue
            parent = mark.getparent()
            if parent is None:
                continue
            changed = True
            if parent.tag == w("rPr") and parent.getparent() is not None and parent.getparent().tag == w("pPr"):
                para = parent.getparent().getparent()
                parent.remove(mark)
                if not len(parent):
                    parent.getparent().remove(parent)
                if mark.tag == w("del") and para.getparent() is not None:
                    para.getparent().remove(para)
            elif parent.tag == w("trPr"):
                parent.remove(mark)
                if not len(parent):
                    parent.getparent().remove(parent)
            elif mark.tag == w("ins"):
                for child in list(mark):
                    mark.addprevious(child)
                parent.remove(mark)
            else:
                parent.remove(mark)
        if changed:
            pkg.mark_changed(part)


def edit(blob: bytes, edits: list[dict], *, track_changes: bool = True, author: str = "Speda") -> EditResult:
    pkg = OoxmlPackage(blob)
    contexts = _contexts(pkg)
    paras = paragraphs(pkg, contexts)
    spans, deletes, inserts, counts = plan_edits(paras, edits)
    tracker = Tracker(pkg, author, revision_date())

    for span in sorted(spans, key=lambda s: (s.para.part, id(s.para.element), -s.start)):
        _apply_span(contexts[span.para.part], span, tracker)
        pkg.mark_changed(span.para.part)
    for para in deletes:
        _apply_delete(para.element, tracker)
        pkg.mark_changed(para.part)
    created: dict[str, list] = {}
    for anchor, lines in inserts:
        new = _apply_insert(contexts[anchor.part], anchor.element, lines, tracker)
        created.setdefault(anchor.part, []).extend(new)
        pkg.mark_changed(anchor.part)

    # Read back: every paragraph says what the edits said it would.
    problems: list[str] = []
    for para in {s.para.id: s.para for s in spans}.values():
        expected = para.text
        for span in sorted((s for s in spans if s.para is para), key=lambda s: -s.start):
            expected = expected[:span.start] + span.value + expected[span.end:]
        _, now = contexts[para.part].units(para.element)
        if now != expected:
            problems.append(f"{para.id} does not read back as edited.")
    for para in deletes:
        if contexts[para.part].units(para.element)[1]:
            problems.append(f"{para.id} still has visible text after deletion.")
    data_tracked = pkg.save()

    before, after = read_parts(blob), read_parts(data_tracked)
    if list(before) != list(after):
        problems.append("The set or order of parts in the file changed.")
    reference = OoxmlPackage(blob)
    reference_paras = {p.id: p for p in paragraphs(reference)}
    touched: dict[str, list[str]] = {}
    for para in [s.para for s in spans] + deletes + [a for a, _ in inserts]:
        touched.setdefault(para.part, []).append(para.id)
    for name in before:
        if name not in pkg.changed:
            if before[name] != after.get(name):
                problems.append(f"Part {name} changed although nothing targeted it.")
            continue
        mine_ids = touched.get(name, [])
        mine = _masked(pkg.root(name), [next(p.element for p in paras if p.id == i) for i in mine_ids],
                       created.get(name, []))
        theirs = _masked(reference.root(name), [reference_paras[i].element for i in mine_ids], [])
        if mine != theirs:
            problems.append(f"Part {name} changed outside the edited paragraphs.")

    data = data_tracked
    if not track_changes and not problems:
        clean = OoxmlPackage(data_tracked)
        accept_own(clean, set(tracker.ids))
        data = clean.save()
        final = paragraphs(OoxmlPackage(data))
        texts = [p.text for p in final]
        for span in spans:
            if span.value and not any(span.value in t for t in texts):
                problems.append("An edit did not survive accepting the revisions.")
                break
        expected_count = len(paras) - len(deletes) + sum(len(lines) for _, lines in inserts)
        if len(final) != expected_count:
            problems.append("The paragraph count after accepting the revisions is not what the edits imply.")
    try:
        from docx import Document
        Document(io.BytesIO(data))
    except Exception as exc:
        problems.append(f"The edited file does not open as a Word document ({type(exc).__name__}).")
    return EditResult(
        data=data,
        verification={"ok": not problems, "problems": problems,
                      "checks": ["untouched parts byte-identical", "edited parts identical outside the edited paragraphs",
                                 "every edited paragraph reads back as intended", "file opens as a Word document"]},
        applied=len(edits), replaced_counts=counts)
