# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""fill_document: complete the owner's own Word file in place.

The skill owns inspection, application, verification and rendering as code.
Deciding what each blank means, what goes in it, and whether the rendered
pages look right is the agent's own turn:

1. ``id`` alone returns the fill map, with the first pages as pictures.
2. ``id`` + ``plan`` fills a copy, verifies it, renders it and returns the
   pages for review together with a review token. Nothing is delivered.
3. ``id`` + the same ``plan`` + ``reviewed`` (that token) delivers the file.

The token binds delivery to exactly the plan whose pages were reviewed. When
the sandbox cannot render, step 2 delivers at once and says the pages were not
visually checked.
"""

import asyncio
import hashlib
import json
import logging
import re
import uuid
from pathlib import Path

from app.config import settings
from app.services.document_render import render_pages
from app.services.ooxml.docx_fill import DOCX_MIME, FillPlanError, fill, fill_map
from app.services.ooxml.package import PackageError
from app.services.room_attachments import Attachments
from app.skills.base import Skill

logger = logging.getLogger(__name__)

_HOW_TO_FILL = (
    "Each slot is a place in the owner's file where a value can go; 'text' shows it in context as ⟦…⟧, and "
    "the page pictures show the form itself. Decide what every slot asks for, then call fill_document again "
    "with this id and plan=[{slot, value}]. Values: a string for text slots, true/false for checkbox, one "
    "of 'options' for choice (free text only where free_text_allowed), and for table_rows a list of rows, "
    "each a list of strings in 'columns' order (extra rows are added). Leave a slot out to keep it blank. "
    "Take values only from what the owner said or what memory holds, written in the document's own "
    "language and format. Ask the owner for anything you do not know before filling; never invent "
    "personal, legal or financial details. Signature lines and office-use fields stay blank unless the "
    "owner says otherwise. Use track_changes=true for contracts and anything the owner will want to "
    "review change by change."
)

_HOW_TO_REVIEW = (
    "Nothing has been delivered yet. Look at every filled page: each value in the right place, nothing "
    "overflowing its line, box or cell, nothing pushed onto another page, checkboxes where they belong. "
    "If something is wrong, change the plan (a shorter value, a different slot) and call again without "
    "'reviewed'. If the pages are right, call fill_document again with the same id, the same plan and "
    "track_changes, and reviewed set to review_token, to deliver the file."
)


def _safe_stem(name: str) -> str:
    return re.sub(r"[^\w\-]", "_", Path(name).stem)[:60].strip("_") or "document"


def review_token(blob: bytes, plan: list, track_changes: bool) -> str:
    canonical = json.dumps({"plan": plan, "track": track_changes}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob + b"\0" + canonical.encode("utf-8")).hexdigest()[:24]


class FillDocumentSkill(Skill):
    name = "fill_document"
    read_only = False
    memoize = False
    deferred = True
    search_keywords = "fill form complete blanks word docx template application contract checkbox fill in"
    description = (
        "Fills the owner's own Word (.docx) file in place, such as a form, application, contract template "
        "or report with blanks, and delivers the same file back with only the blanks changed: its "
        "layout, fonts, letterhead, numbering and tables are kept exactly. "
        "Use it whenever the owner wants a document they shared completed or filled in: call it with just "
        "the attachment id to get the fill map of every blank (content controls, form fields, checkboxes, "
        "underscore lines, empty table cells, empty table rows) and pictures of the pages, then with a plan "
        "of values to see the filled pages, then once more with the review token to deliver. "
        "Do NOT use generate_document to fill or recreate an owner's file; use edit_document to change "
        "existing wording rather than blanks; PDF forms, spreadsheets and slides are not supported yet. "
        "Returns the fill map, the filled pages for review, or the delivered file with what was filled, "
        "what stayed blank, and proof that nothing outside the blanks changed."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": r"^(?:[a-f0-9]{32}|project:[1-9][0-9]{0,9})$",
                   "description": "The shared document's id, as given with the attachment."},
            "plan": {
                "type": "array", "minItems": 1, "maxItems": 600,
                "description": "Values to write, from the fill map. Omit to get the fill map.",
                "items": {
                    "type": "object",
                    "properties": {
                        "slot": {"type": "string", "pattern": r"^s[1-9][0-9]{0,4}$"},
                        "value": {"description": "String, true/false for a checkbox, or rows for table_rows.",
                                  "anyOf": [{"type": "string"}, {"type": "boolean"},
                                            {"type": "array", "items": {"type": "array",
                                                                        "items": {"type": "string"}}}]},
                    },
                    "required": ["slot", "value"],
                    "additionalProperties": False,
                },
            },
            "track_changes": {"type": "boolean", "default": False,
                              "description": "Write each value as a Word tracked change the owner can accept or reject."},
            "reviewed": {"type": "string", "pattern": r"^[a-f0-9]{24}$",
                         "description": "The review_token from looking at the filled pages; delivers the file."},
        },
        "required": ["id"],
        "additionalProperties": False,
    }

    def available(self, context):
        return bool(context.coordination and context.room_id and context.run_id
                    and context.task_role == "interactive")

    async def execute(self, args: dict, context):
        source = await Attachments(context.coordination).shared_original(context, args["id"])
        if source is None:
            return json.dumps({"status": "unavailable", "message": "Document is unavailable in this turn."})
        name, mime, blob = source
        if mime != DOCX_MIME and not name.lower().endswith(".docx"):
            return json.dumps({"status": "unsupported", "message": (
                "Only Word .docx files can be filled in place so far. Tell the owner that filling PDF forms, "
                "spreadsheets and slides is not available yet; do not recreate the file instead.")})
        plan = args.get("plan")
        track = bool(args.get("track_changes", False))
        if plan is None:
            return await self._map(name, blob)
        try:
            result = await asyncio.to_thread(fill, blob, plan, track_changes=track,
                                             author=context.extra.get("doc_author") or "Speda")
        except FillPlanError as exc:
            return json.dumps({"status": "invalid_plan", "errors": exc.errors,
                               "message": "Nothing was written. Correct these entries and send the whole plan again."},
                              ensure_ascii=False)
        except PackageError as exc:
            return json.dumps({"status": "unreadable", "message": str(exc)})

        logger.info("fill_document_applied", extra={"request_id": context.request_id,
                                                    "slots": len(result.filled), "tracked": track,
                                                    "verified": result.verification["ok"]})
        if not result.verification["ok"]:
            return json.dumps({"status": "verification_failed", "problems": result.verification["problems"],
                               "message": ("The filled file was not delivered because it failed verification. "
                                           "Tell the owner plainly; do not recreate the document.")},
                              ensure_ascii=False)

        token = review_token(blob, plan, track)
        reviewed = args.get("reviewed")
        if reviewed is not None and reviewed != token:
            return json.dumps({"status": "review_mismatch", "message": (
                "This plan is not the one whose pages you reviewed. Call again without 'reviewed' to see "
                "the pages for this plan.")})
        if reviewed is None:
            filled_pages, original_pages = await asyncio.gather(
                render_pages(result.data, ".docx"), render_pages(blob, ".docx", max_pages=0))
            if filled_pages is not None:
                summary = {"status": "review", "review_token": token, "filled": result.filled,
                           "left_blank": result.remaining, "verified": result.verification["checks"],
                           "pages": {"original": original_pages.page_count if original_pages else None,
                                     "filled": filled_pages.page_count},
                           "how_to_review": _HOW_TO_REVIEW}
                if original_pages and original_pages.page_count != filled_pages.page_count \
                        and not any(item["kind"] == "table_rows" for item in result.filled):
                    summary["page_count_changed"] = ("The filled document has a different number of pages "
                                                     "than the original; find what pushed content over.")
                return [{"type": "text", "text": json.dumps(summary, ensure_ascii=False)},
                        *filled_pages.blocks("Filled document")]
        return await self._deliver(context, name, result, track, visually_checked=reviewed is not None)

    async def _map(self, name: str, blob: bytes):
        try:
            mapped = await asyncio.to_thread(fill_map, blob, name)
        except PackageError as exc:
            return json.dumps({"status": "unreadable", "message": str(exc)})
        text = json.dumps({"status": "fill_map", **mapped, "how_to_fill": _HOW_TO_FILL}, ensure_ascii=False)
        pages = await render_pages(blob, ".docx", max_pages=4)
        if pages is None:
            return text
        return [{"type": "text", "text": text}, *pages.blocks("Original document")]

    async def _deliver(self, context, name: str, result, track: bool, *, visually_checked: bool) -> str:
        Path(settings.temp_outputs_dir).mkdir(parents=True, exist_ok=True)
        path = Path(settings.temp_outputs_dir) / f"{uuid.uuid4().hex[:8]}_{_safe_stem(name)}_filled.docx"
        await asyncio.to_thread(path.write_bytes, result.data)
        from app.core.files import register_file
        meta = register_file(context, str(path), title=f"{Path(name).stem} (filled)")
        out = {
            "status": "filled",
            "file": meta["name"],
            "filled": result.filled,
            "left_blank": result.remaining,
            "tracked_changes": track,
            "verified": result.verification["checks"] + (["pages reviewed by you"] if visually_checked else []),
            "message": ("The filled file is delivered to the owner as a download. Do not paste a path or a link, "
                        "and do not sign it: it is the owner's document. Say what you filled, what you left "
                        "blank and why."),
        }
        if track:
            out["note"] = "Checkbox changes are not tracked revisions; every written value is."
        if not visually_checked:
            out["not_checked"] = ("The pages could not be rendered, so the layout was not visually checked. "
                                  "Tell the owner if any value is long enough to overflow its blank.")
        return json.dumps(out, ensure_ascii=False)
