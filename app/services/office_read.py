# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Read Word, PowerPoint and Excel files as structured text, in reading order.

The model reads what a person would see, in the order they would see it:

* Word: headings as Markdown headings, list items with their level, tables as
  Markdown tables *where they stand*, content controls and text boxes,
  tracked insertions and deletions marked {+…+} and {-…-}, comments with
  author and the text they anchor to, footnotes and endnotes, and headers and
  footers.
* PowerPoint: per slide, shapes in reading order (top to bottom, left to
  right), group shapes, tables, chart titles and series values, and speaker
  notes.
* Excel: per sheet, every populated cell with its reference; a formula shows
  as `=formula → cached value`; merged ranges, hidden sheets and Excel tables
  are named.

Every reader is bounded and never resolves XML entities.
"""

from __future__ import annotations

import io
import re
import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
MAX_ENTRIES = 2000
MAX_UNCOMPRESSED = 256 * 1024 * 1024
MAX_CELLS = 200_000


def _parser():
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, remove_blank_text=False)


def _archive(blob: bytes) -> zipfile.ZipFile:
    archive = zipfile.ZipFile(io.BytesIO(blob))
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED:
        raise ValueError("Office archive exceeds safe limits")
    # No part may declare a DTD or entities, read or not: such a file is refused whole.
    for info in infos:
        if info.filename.endswith((".xml", ".rels")):
            head = archive.read(info).upper()
            if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
                raise ValueError("Office XML entity declarations are unsupported")
    return archive


def _visual_note(archive: zipfile.ZipFile, prefix: str) -> str | None:
    folders = tuple(f"{prefix}/{name}/" for name in ("media", "embeddings", "charts", "diagrams"))
    if any(n.startswith(folders) for n in archive.namelist()):
        return ("[Extraction note: Images and embedded objects were not inspected as text; look at a page with "
                "read_chat_attachment view=true to see them.]")
    return None


def _xml(archive: zipfile.ZipFile, name: str):
    try:
        data = archive.read(name)
    except KeyError:
        return None
    return etree.fromstring(data, parser=_parser())


def _cell_md(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _md_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(_cell_md(c) for c in rows[0]) + " |", "|" + " --- |" * width]
    lines += ["| " + " | ".join(_cell_md(c) for c in r) + " |" for r in rows[1:]]
    return "\n".join(lines)


# ── Word ────────────────────────────────────────────────────────────────────

class _Word:
    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self.styles: dict[str, tuple[str, int | None]] = {}   # id -> (name, outline level)
        self.style_num: dict[str, object] = {}                 # id -> the style's w:numPr
        styles = _xml(archive, "word/styles.xml")
        if styles is not None:
            for style in styles.iter(f"{W}style"):
                num = style.find(f"{W}pPr/{W}numPr")
                if num is not None:
                    self.style_num[style.get(f"{W}styleId")] = num
                name = style.find(f"{W}name")
                level = style.find(f"{W}pPr/{W}outlineLvl")
                self.styles[style.get(f"{W}styleId")] = (
                    name.get(f"{W}val") if name is not None else "",
                    int(level.get(f"{W}val")) if level is not None else None)
        self.numbered: dict[str, set[int]] = {}  # numId -> levels that are ordered
        numbering = _xml(archive, "word/numbering.xml")
        if numbering is not None:
            abstract = {}
            for ab in numbering.iter(f"{W}abstractNum"):
                ordered = set()
                for lvl in ab.iter(f"{W}lvl"):
                    fmt = lvl.find(f"{W}numFmt")
                    if fmt is not None and fmt.get(f"{W}val") not in ("bullet", "none"):
                        ordered.add(int(lvl.get(f"{W}ilvl")))
                abstract[ab.get(f"{W}abstractNumId")] = ordered
            for num in numbering.iter(f"{W}num"):
                ref = num.find(f"{W}abstractNumId")
                if ref is not None:
                    self.numbered[num.get(f"{W}numId")] = abstract.get(ref.get(f"{W}val"), set())
        self.counters: dict[tuple[str, int], int] = {}
        self.comment_marks: dict[str, str] = {}

    def run_text(self, node, out: list[str]) -> None:
        tag = node.tag
        if tag == f"{W}t":
            out.append(node.text or "")
        elif tag == f"{W}delText":
            out.append(node.text or "")
        elif tag == f"{W}tab":
            out.append("\t")
        elif tag in (f"{W}br", f"{W}cr"):
            out.append("\n")
        elif tag == f"{W}noBreakHyphen":
            out.append("-")
        elif tag == f"{W}sym":
            out.append("☒" if node.get(f"{W}char", "").upper() in ("F0FE", "F078") else "☐"
                       if node.get(f"{W}char", "").upper() in ("F0A8", "F06F") else "")
        elif tag in (f"{W}footnoteReference", f"{W}endnoteReference"):
            out.append(f"[^{node.get(f'{W}id')}]")

    def inline(self, parent, out: list[str]) -> None:
        for child in parent:
            tag = child.tag
            if not isinstance(tag, str):
                continue
            if tag == f"{W}r":
                for node in child:
                    if isinstance(node.tag, str):
                        if node.tag == f"{W}drawing" or node.tag.endswith("}pict"):
                            for box in node.iter(f"{W}txbxContent"):
                                text = self.block_text(box)
                                if text.strip():
                                    out.append(f" [text box: {text.strip()}] ")
                            continue
                        if node.tag == f"{W}fldChar" or node.tag == f"{W}instrText":
                            continue
                        self.run_text(node, out)
            elif tag == f"{W}ins":
                inner: list[str] = []
                self.inline(child, inner)
                if "".join(inner):
                    out.append("{+" + "".join(inner) + "+}")
            elif tag == f"{W}del":
                inner = []
                self.inline(child, inner)
                if "".join(inner):
                    out.append("{-" + "".join(inner) + "-}")
            elif tag == f"{W}commentRangeStart":
                out.append(f"\ue000c{child.get(f'{W}id')}:")
            elif tag == f"{W}commentRangeEnd":
                out.append("\ue001")
            elif tag in (f"{W}hyperlink", f"{W}smartTag", f"{W}fldSimple", f"{W}customXml", f"{W}moveTo"):
                self.inline(child, out)
            elif tag == f"{W}sdt":
                content = child.find(f"{W}sdtContent")
                if content is not None:
                    self.inline(content, out)
            elif tag.endswith("}oMath") or tag.endswith("}oMathPara"):
                out.append("".join(t.text or "" for t in child.iter("{http://schemas.openxmlformats.org/officeDocument/2006/math}t")))
            elif tag.endswith("}AlternateContent"):
                choice = child.find("{http://schemas.openxmlformats.org/markup-compatibility/2006}Choice")
                if choice is not None:
                    self.inline(choice, out)

    def paragraph(self, p) -> str:
        out: list[str] = []
        self.inline(p, out)
        text = "".join(out)
        if not text.strip():
            return ""
        ppr = p.find(f"{W}pPr")
        style_id = None
        level = None
        if ppr is not None:
            st = ppr.find(f"{W}pStyle")
            style_id = st.get(f"{W}val") if st is not None else None
            lvl = ppr.find(f"{W}outlineLvl")
            level = int(lvl.get(f"{W}val")) if lvl is not None else None
            num = ppr.find(f"{W}numPr")
        else:
            num = None
        name, style_level = self.styles.get(style_id, ("", None))
        if num is None:
            num = self.style_num.get(style_id)
        level = level if level is not None else style_level
        if name.lower() == "title":
            return "# " + text.strip()
        if level is not None and level < 6:
            return "#" * min(6, level + 1) + " " + text.strip()
        if num is not None:
            ilvl = num.find(f"{W}ilvl")
            num_id = num.find(f"{W}numId")
            depth = int(ilvl.get(f"{W}val")) if ilvl is not None else 0
            nid = num_id.get(f"{W}val") if num_id is not None else "0"
            if nid != "0":
                if depth in self.numbered.get(nid, set()):
                    key = (nid, depth)
                    self.counters[key] = self.counters.get(key, 0) + 1
                    for deeper in [k for k in self.counters if k[0] == nid and k[1] > depth]:
                        del self.counters[deeper]
                    marker = f"{self.counters[key]}."
                else:
                    marker = "-"
                return "  " * depth + f"{marker} {text.strip()}"
        return text

    def table(self, tbl) -> str:
        rows = []
        for tr in tbl.findall(f"{W}tr"):
            cells = []
            for tc in tr.findall(f"{W}tc"):
                vmerge = tc.find(f"{W}tcPr/{W}vMerge")
                text = self.block_text(tc, joiner=" / ")
                if vmerge is not None and vmerge.get(f"{W}val") not in ("restart",):
                    text = text or "〃"
                cells.append(text)
                span = tc.find(f"{W}tcPr/{W}gridSpan")
                if span is not None:
                    cells.extend([""] * (int(span.get(f"{W}val", "1")) - 1))
            rows.append(cells)
        nested = any(True for _ in tbl.iter(f"{W}tbl") if _ is not tbl)
        return _md_table(rows) + ("\n[This table holds nested tables, flattened into their cells.]" if nested else "")

    def block_text(self, parent, joiner: str = "\n") -> str:
        return joiner.join(x for x in self.blocks(parent) if x.strip())

    def blocks(self, parent) -> list[str]:
        out = []
        for child in parent:
            if not isinstance(child.tag, str):
                continue
            if child.tag == f"{W}p":
                text = self.paragraph(child)
                if text.strip():
                    out.append(text)
            elif child.tag == f"{W}tbl":
                out.append(self.table(child))
            elif child.tag == f"{W}sdt":
                content = child.find(f"{W}sdtContent")
                if content is not None:
                    out.extend(self.blocks(content))
            elif child.tag in (f"{W}customXml", f"{W}ins", f"{W}moveTo"):
                out.extend(self.blocks(child))
        return out


def read_docx(blob: bytes) -> str:
    archive = _archive(blob)
    word = _Word(archive)
    document = _xml(archive, "word/document.xml")
    if document is None:
        raise ValueError("Not a Word document")
    body = document.find(f"{W}body")
    sections: list[str] = []
    revisions = any(True for _ in body.iter(f"{W}ins", f"{W}del"))
    parts = word.blocks(body)
    note = _visual_note(archive, "word")
    if note:
        sections.append(note)
    if revisions:
        sections.append("[This document has tracked changes: insertions are marked {+…+} and deletions {-…-}.]")
    sections.append("\n\n".join(parts))

    names = [n for n in archive.namelist() if n.startswith("word/") and n.count("/") == 1]
    for kind in ("header", "footer"):
        texts = []
        for name in sorted(n for n in names if n.startswith(f"word/{kind}") and n.endswith(".xml")):
            root = _xml(archive, name)
            text = word.block_text(root) if root is not None else ""
            if text.strip() and text not in texts:
                texts.append(text)
        if texts:
            sections.append(f"## Page {kind}s\n" + "\n---\n".join(texts))
    for kind, part in (("Footnotes", "word/footnotes.xml"), ("Endnotes", "word/endnotes.xml")):
        root = _xml(archive, part)
        if root is None:
            continue
        notes = []
        for note in root:
            if not isinstance(note.tag, str) or note.get(f"{W}type") in (
                    "separator", "continuationSeparator", "continuationNotice"):
                continue
            text = word.block_text(note, joiner=" ")
            if text.strip():
                notes.append(f"[^{note.get(f'{W}id')}]: {text.strip()}")
        if notes:
            sections.append(f"## {kind}\n" + "\n".join(notes))
    comments = _xml(archive, "word/comments.xml")
    if comments is not None:
        text = "\n\n".join(sections)
        found = []
        for comment in comments.iter(f"{W}comment"):
            cid = comment.get(f"{W}id")
            start = text.find(f"\ue000c{cid}:")
            anchor = ""
            if start >= 0:
                end = text.find("\ue001", start)
                anchor = text[start + len(f"\ue000c{cid}:"):end if end > 0 else start + 200]
            body_text = word.block_text(comment, joiner=" ")
            found.append(f"- [comment {cid}] {comment.get(f'{W}author') or 'unknown'}"
                         + (f" on “{' '.join(anchor.split())[:160]}”" if anchor.strip() else "")
                         + f": {body_text.strip()}")
        if found:
            sections.append("## Comments\n" + "\n".join(found))
    text = "\n\n".join(s for s in sections if s.strip())
    # The anchors only located each comment's text; the body reads without them.
    return re.sub("\ue000c\\d+:", "", text).replace("\ue001", "")


# ── PowerPoint ──────────────────────────────────────────────────────────────

def _chart_text(archive, name: str) -> str:
    root = _xml(archive, name)
    if root is None:
        return ""
    title = " ".join(t.text or "" for t in root.iterfind(f".//{C}title//{A}t")).strip()
    lines = [f"[chart{': ' + title if title else ''}]"]
    for ser in root.iter(f"{C}ser"):
        series = " ".join(v.text or "" for v in ser.iterfind(f"{C}tx//{C}v")).strip()
        cats = [v.text or "" for v in ser.iterfind(f"{C}cat//{C}pt/{C}v")]
        vals = [v.text or "" for v in ser.iterfind(f"{C}val//{C}pt/{C}v")]
        pairs = ", ".join(f"{c}: {v}" for c, v in zip(cats, vals)) if cats else ", ".join(vals)
        lines.append(f"  {series or 'series'} — {pairs[:600]}")
    return "\n".join(lines)


def read_pptx(blob: bytes) -> str:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.util import Emu

    archive = _archive(blob)
    deck = Presentation(io.BytesIO(blob))
    slides_out = []

    def shapes_in_order(shapes):
        return sorted(shapes, key=lambda s: (int(s.top or 0) // int(Emu(200000)), int(s.left or 0)))

    def walk(shapes, lines, slide_part):
        for shape in shapes_in_order(shapes):
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes, lines, slide_part)
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                lines.append(_md_table(rows))
                continue
            if getattr(shape, "has_chart", False) and shape.has_chart:
                part = shape.chart.part.partname.lstrip("/")
                lines.append(_chart_text(archive, part))
                continue
            if shape.has_text_frame:
                is_title = shape.is_placeholder and shape.placeholder_format.type is not None and \
                    "TITLE" in str(shape.placeholder_format.type)
                for para in shape.text_frame.paragraphs:
                    text = "".join(r.text for r in para.runs).strip()
                    if not text:
                        continue
                    if is_title and "SUBTITLE" not in str(shape.placeholder_format.type):
                        lines.append(f"### {text}")
                    else:
                        lines.append("  " * para.level + ("- " if para.level or len(shape.text_frame.paragraphs) > 1 else "") + text)
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                desc = shape._element.xpath("./p:nvPicPr/p:cNvPr/@descr")
                lines.append(f"[picture{': ' + desc[0] if desc and desc[0] else ''}]")
            elif shape.shape_type == MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT:
                lines.append("[picture: embedded object, usually an equation or a table]")

    for number, slide in enumerate(deck.slides, 1):
        lines: list[str] = []
        walk(slide.shapes, lines, slide.part)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip() if slide.notes_slide.notes_text_frame else ""
            if notes:
                lines.append(f"Speaker notes: {notes}")
        hidden = slide._element.get("show") == "0"
        slides_out.append(f"## Slide {number}{' (hidden)' if hidden else ''}\n" + "\n".join(lines))
    return "\n\n".join(slides_out)


# ── Excel ───────────────────────────────────────────────────────────────────

def read_xlsx(blob: bytes) -> str:
    from openpyxl import load_workbook

    formulas = load_workbook(io.BytesIO(blob), read_only=False, data_only=False, keep_links=False)
    values = load_workbook(io.BytesIO(blob), read_only=False, data_only=True, keep_links=False)
    out = []
    cells = 0
    for sheet in formulas.worksheets:
        shown = values[sheet.title]
        head = f"## Sheet '{sheet.title}'" + (f" ({sheet.sheet_state})" if sheet.sheet_state != "visible" else "")
        lines = [head]
        if sheet.merged_cells.ranges:
            lines.append("Merged: " + ", ".join(str(r) for r in list(sheet.merged_cells.ranges)[:60]))
        for name, table in sheet.tables.items():
            lines.append(f"Table '{name}': {table.ref}")
        for row in sheet.iter_rows():
            parts = []
            for cell in row:
                if cell.value is None:
                    continue
                cells += 1
                if cells > MAX_CELLS:
                    out.append("\n".join(lines))
                    out.append(f"[Stopped after {MAX_CELLS:,} cells.]")
                    return "\n\n".join(out)
                if cell.data_type == "f" or (isinstance(cell.value, str) and cell.value.startswith("=")):
                    cached = shown[cell.coordinate].value
                    parts.append(f"{cell.coordinate}: {cell.value} → {cached if cached is not None else '(not calculated)'}")
                else:
                    value = cell.value
                    if hasattr(value, "isoformat"):
                        value = value.isoformat()
                    parts.append(f"{cell.coordinate}: {value}")
            if parts:
                lines.append(" | ".join(parts))
        out.append("\n".join(lines))
    return "\n\n".join(out)


def read_office(blob: bytes, kind: str) -> str:
    return {"docx": read_docx, "pptx": read_pptx, "xlsx": read_xlsx}[kind](blob)
