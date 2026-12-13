# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""fill_document: complete the owner's own file in place.

Word, PDF (interactive forms and flat pages), Excel and PowerPoint each have
a filler that owns inspection, application and verification as code. Deciding
what each blank means, what goes in it, and whether the rendered pages look
right is the agent's own turn:

1. ``id`` alone returns the fill map, with the first pages as pictures.
2. ``id`` + ``plan`` fills a copy, verifies it, renders it and returns the
   pages for review together with a review token. Nothing is delivered.
3. The same arguments + ``reviewed`` (that token) deliver the file.

When the sandbox cannot render, step 2 delivers at once and says the pages
were not visually checked.
"""

import asyncio
import json
import logging
from pathlib import Path

from app.services.ooxml.docx_fill import FillPlanError
from app.services.ooxml.package import PackageError
from app.services.room_attachments import Attachments
from app.skills.base import Skill
from app.skills.document_review import first_pages, review_or_deliver, review_token

logger = logging.getLogger(__name__)

_HOW_TO_FILL = (
    "Each slot is a place in the owner's file where a value can go; 'text' shows it in context as ⟦…⟧, and "
    "the page pictures show the document itself. Decide what every slot asks for, then call fill_document "
    "again with this id and plan=[{slot, value}]. Values: a string for text slots, true/false for checkbox, "
    "one of 'options' for choice and radio (free text only where free_text_allowed), numbers as JSON "
    "numbers and dates as YYYY-MM-DD in spreadsheet cells, and for table_rows a list of rows, each a list of "
    "values in 'columns' order (extra rows are added). Leave a slot out to keep it blank. Take values only "
    "from what the owner said or what memory holds, written in the document's own language and format. "
    "Ask the owner for anything you do not know before filling; never invent personal, legal or financial "
    "details. Signature lines and office-use fields stay blank unless the owner says otherwise. For Word "
    "files, use track_changes=true for contracts and anything the owner will want to review change by change."
)

_KINDS = {".docx": "docx", ".pdf": "pdf", ".xlsx": "xlsx", ".pptx": "pptx"}


def _kind(name: str, mime: str) -> str | None:
    by_mime = {"application/pdf": "pdf",
               "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
               "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx"}
    return by_mime.get(mime) or _KINDS.get(Path(name).suffix.lower())


def _filler(kind: str):
    if kind == "docx":
        from app.services.ooxml import docx_fill as module
    elif kind == "pdf":
        from app.services import pdf_fill as module
    elif kind == "xlsx":
        from app.services.ooxml import xlsx_fill as module
    else:
        from app.services.ooxml import pptx_fill as module
    return module


class FillDocumentSkill(Skill):
    name = "fill_document"
    read_only = False
    memoize = False
    deferred = True
    search_keywords = "fill form complete blanks word docx pdf form excel xlsx powerpoint template application checkbox"
    description = (
        "Fills the owner's own file in place (a Word form or template, a PDF form or a printed-style PDF, an "
        "Excel template, or a PowerPoint template) and delivers the same file back with only the blanks "
        "changed: layout, fonts, letterhead, charts and formulas are kept exactly. "
        "Use it whenever the owner wants a document they shared completed or filled in: call it with just the "
        "attachment id to get the fill map of every blank (form fields, content controls, checkboxes, "
        "underscore lines, empty table cells and rows, input cells) and pictures of the pages, then with a "
        "plan of values to see the filled pages, then once more with the review token to deliver. "
        "Do NOT use generate_document to fill or recreate an owner's file, and use edit_document rather than "
        "this to change existing wording in a Word file. "
        "Returns the fill map, the filled pages for review, or the delivered file with what was filled, what "
        "stayed blank, and proof that nothing outside the blanks changed."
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
                        "value": {"description": "String, number, true/false for a checkbox, or rows for table_rows.",
                                  "anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"},
                                            {"type": "array", "items": {"type": "array", "items": {
                                                "anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]}}}]},
                    },
                    "required": ["slot", "value"],
                    "additionalProperties": False,
                },
            },
            "track_changes": {"type": "boolean", "default": False,
                              "description": "Word only: write each value as a tracked change the owner can accept or reject."},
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
        kind = _kind(name, mime)
        if kind is None:
            return json.dumps({"status": "unsupported", "message": (
                "Only Word, PDF, Excel and PowerPoint files can be filled in place. Do not recreate the file.")})
        module = _filler(kind)
        plan = args.get("plan")
        track = bool(args.get("track_changes", False)) and kind == "docx"
        try:
            if plan is None:
                mapped = await asyncio.to_thread(module.fill_map, blob, name)
                text = json.dumps({"status": "fill_map", **mapped, "how_to_fill": _HOW_TO_FILL}, ensure_ascii=False)
                return await first_pages(blob, name, text)
            if kind == "docx":
                result = await asyncio.to_thread(module.fill, blob, plan, track_changes=track,
                                                 author=context.extra.get("doc_author") or "Speda")
            else:
                result = await asyncio.to_thread(module.fill, blob, plan)
        except FillPlanError as exc:
            return json.dumps({"status": "invalid_plan", "errors": exc.errors,
                               "message": "Nothing was written. Correct these entries and send the whole plan again."},
                              ensure_ascii=False)
        except (PackageError, ValueError) as exc:
            return json.dumps({"status": "unreadable", "message": str(exc)[:300]})
        except Exception as exc:  # a malformed file must not end the turn
            logger.warning("fill_document_failed", extra={"request_id": context.request_id,
                                                          "error": type(exc).__name__})
            return json.dumps({"status": "unreadable", "message": f"The file could not be processed ({type(exc).__name__})."})

        logger.info("fill_document_applied", extra={"request_id": context.request_id, "kind": kind,
                                                    "slots": len(result.filled), "tracked": track,
                                                    "verified": result.verification["ok"]})
        if not result.verification["ok"]:
            return json.dumps({"status": "verification_failed", "problems": result.verification["problems"],
                               "message": ("The filled file was not delivered because it failed verification. "
                                           "Tell the owner plainly; do not recreate the document.")},
                              ensure_ascii=False)
        summary = {"filled": result.filled, "left_blank": result.remaining, "verified": result.verification["checks"]}
        if result.verification.get("note"):
            summary["note"] = result.verification["note"]
        delivered = {"status": "filled", **summary, "tracked_changes": track, "message": (
            "The filled file is delivered to the owner as a download. Do not paste a path or a link, and do not "
            "sign it: it is the owner's document. Say what you filled, what you left blank and why.")}
        if track:
            delivered["tracked_note"] = "Checkbox changes are not tracked revisions; every written value is."
        return await review_or_deliver(
            context, name=name, original=blob, data=result.data,
            token=review_token(blob, {"plan": plan, "track": track}), reviewed=args.get("reviewed"),
            summary=summary, label="filled",
            pages_may_change=any(item["kind"] == "table_rows" for item in result.filled),
            delivered=delivered)
