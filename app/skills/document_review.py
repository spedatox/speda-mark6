# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared review-then-deliver flow for skills that change the owner's file.

A changed file is rendered and its pages handed back to the agent with a
review token; nothing is delivered until the agent calls again with that
token, which binds delivery to exactly the change whose pages it looked at.
When the sandbox cannot render, the file is delivered at once and the result
says the pages were not visually checked.
"""

import asyncio
import hashlib
import json
import re
import uuid
from pathlib import Path

from app.config import settings
from app.services.document_render import render_pages

HOW_TO_REVIEW = (
    "Nothing has been delivered yet. Look at every page: each change in the right place, nothing "
    "overflowing its line, box or cell, nothing pushed onto another page, checkboxes where they belong. "
    "If something is wrong, change the request and call again without 'reviewed'. If the pages are right, "
    "call again with exactly the same arguments plus reviewed set to review_token to deliver the file."
)


def review_token(original: bytes, payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(original + b"\0" + canonical.encode("utf-8")).hexdigest()[:24]


def safe_stem(name: str) -> str:
    return re.sub(r"[^\w\-]", "_", Path(name).stem)[:60].strip("_") or "document"


async def deliver(context, name: str, data: bytes, label: str) -> dict:
    suffix = Path(name).suffix.lower() or ".bin"
    Path(settings.temp_outputs_dir).mkdir(parents=True, exist_ok=True)
    path = Path(settings.temp_outputs_dir) / f"{uuid.uuid4().hex[:8]}_{safe_stem(name)}_{label}{suffix}"
    await asyncio.to_thread(path.write_bytes, data)
    from app.core.files import register_file
    return register_file(context, str(path), title=f"{Path(name).stem} ({label})")


async def review_or_deliver(context, *, name: str, original: bytes, data: bytes, token: str,
                            reviewed: str | None, summary: dict, label: str,
                            pages_may_change: bool = False, delivered: dict):
    """Return the review (text + page pictures) or the delivered result."""
    suffix = Path(name).suffix.lower()
    if reviewed is not None and reviewed != token:
        return json.dumps({"status": "review_mismatch", "message": (
            "These arguments are not the ones whose pages you reviewed. Call again without 'reviewed' to "
            "see the pages for them.")})
    if reviewed is None:
        changed, before = await asyncio.gather(render_pages(data, suffix), render_pages(original, suffix, max_pages=0))
        if changed is not None:
            body = {"status": "review", "review_token": token, **summary,
                    "pages": {"original": before.page_count if before else None, "changed": changed.page_count},
                    "how_to_review": HOW_TO_REVIEW}
            if before and before.page_count != changed.page_count and not pages_may_change:
                body["page_count_changed"] = ("The changed document has a different number of pages than the "
                                              "original; find what pushed content over.")
            return [{"type": "text", "text": json.dumps(body, ensure_ascii=False)},
                    *changed.blocks("Changed document")]
    meta = await deliver(context, name, data, label)
    out = {**delivered, "file": meta["name"]}
    out.setdefault("verified", [])
    if reviewed is not None:
        out["verified"] = [*out["verified"], "pages reviewed by you"]
    else:
        out["not_checked"] = ("The pages could not be rendered, so the layout was not visually checked. "
                              "Tell the owner if any value is long enough to overflow its place.")
    return json.dumps(out, ensure_ascii=False)


async def first_pages(blob: bytes, name: str, text: str, label: str = "Original document", max_pages: int = 4):
    pages = await render_pages(blob, Path(name).suffix.lower(), max_pages=max_pages)
    if pages is None:
        return text
    return [{"type": "text", "text": text}, *pages.blocks(label)]
