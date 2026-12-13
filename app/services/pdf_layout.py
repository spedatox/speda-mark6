# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Layout-aware reading of PDF pages: columns, headings and tables.

Plain text extraction reads a two-column page across the columns and turns a
table into a run of words. For the pages the agent asks about, Docling in the
sandbox recovers reading order and table structure as Markdown. When the
sandbox or Docling is unavailable, ruled tables are recovered locally with
pdfplumber and given alongside the page text.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging

from app.services.document_render import sandbox_job

logger = logging.getLogger(__name__)

MAX_LAYOUT_PAGES = 5
LAYOUT_TIMEOUT = 240
LAYOUT_OUTPUT_BYTES = 400_000


def _md_table(rows) -> str:
    rows = [[" ".join((cell or "").split()).replace("|", "\\|") for cell in row] for row in rows if row]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return "\n".join(["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
                     + ["| " + " | ".join(r) + " |" for r in rows[1:]])


def local_layout(blob: bytes, first: int, last: int) -> str:
    import pdfplumber
    out = []
    with pdfplumber.open(io.BytesIO(blob)) as pdf:
        for number in range(first, min(last, len(pdf.pages)) + 1):
            page = pdf.pages[number - 1]
            tables = page.find_tables()
            text = page.filter(lambda obj: not any(
                t.bbox[0] <= obj.get("x0", -1) <= t.bbox[2] and t.bbox[1] <= obj.get("top", -1) <= t.bbox[3]
                for t in tables)).extract_text(layout=False) or ""
            part = [f"## Page {number}", text.strip()]
            part += [_md_table(t.extract()) for t in tables]
            out.append("\n\n".join(p for p in part if p))
    return "\n\n".join(out)


async def read_layout(blob: bytes, first: int, last: int, *, ocr: bool = False) -> dict:
    """Markdown for pages first..last (at most MAX_LAYOUT_PAGES), and which engine produced it."""
    last = min(last, first + MAX_LAYOUT_PAGES - 1)
    command = (f"if [ -x /opt/docling/bin/python ]; then /opt/docling/bin/python /opt/studio/pdf_layout.py "
               f"document.pdf {first} {last}{' ocr' if ocr else ''}; else echo '{{\"engine\": null}}'; fi")
    done = await sandbox_job({"document.pdf": blob}, command, timeout=LAYOUT_TIMEOUT,
                             output_bytes=LAYOUT_OUTPUT_BYTES)
    if done is not None:
        result, _ = done
        try:
            lines = [line for line in str(result.get("stdout", "")).splitlines() if line.startswith("{")]
            parsed = json.loads(lines[-1]) if lines else {}
        except ValueError:
            parsed = {}
        if result.get("exit_code") == 0 and parsed.get("engine") and parsed.get("markdown", "").strip():
            return {"engine": "docling", "first_page": first, "last_page": last, "markdown": parsed["markdown"]}
        if result.get("exit_code") != 0:
            logger.warning("pdf_layout_failed", extra={"stderr": str(result.get("stderr", ""))[-400:]})
    markdown = await asyncio.to_thread(local_layout, blob, first, last)
    return {"engine": "tables_only", "first_page": first, "last_page": last, "markdown": markdown,
            "note": "Tables were recovered from ruled lines; multi-column reading order may be approximate."}
