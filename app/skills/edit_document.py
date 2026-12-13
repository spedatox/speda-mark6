# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""edit_document: change wording in the owner's Word file in place, as tracked changes."""

import asyncio
import json
import logging

from app.services.ooxml.docx_edit import edit, outline
from app.services.ooxml.docx_fill import DOCX_MIME, FillPlanError
from app.services.ooxml.package import OoxmlPackage, PackageError
from app.services.room_attachments import Attachments
from app.skills.base import Skill
from app.skills.document_review import first_pages, review_or_deliver, review_token

logger = logging.getLogger(__name__)

_HOW_TO_EDIT = (
    "Paragraphs are listed with ids. Call edit_document again with this id and edits=[…], each one of: "
    "{op:'replace_text', paragraph, find, replace} for an exact passage that occurs once in that paragraph; "
    "{op:'replace_paragraph', paragraph, text}; {op:'insert_after', paragraph, text} (each line becomes a "
    "paragraph in the same style); {op:'delete_paragraph', paragraph}; {op:'replace_all', find, replace} for "
    "every occurrence. Quote 'find' exactly as listed. Edits are tracked changes by default so the owner can "
    "accept or reject each one in Word; pass track_changes=false only when the owner wants a clean file. "
    "Use next_offset or query to see more of a long document."
)


class EditDocumentSkill(Skill):
    name = "edit_document"
    read_only = False
    memoize = False
    deferred = True
    search_keywords = "edit change revise rewrite clause paragraph word docx tracked changes replace wording contract"
    description = (
        "Changes wording in the owner's own Word (.docx) file in place, such as rewriting a clause, replacing "
        "a date or name everywhere, adding or deleting paragraphs, and delivers the same file with only those "
        "paragraphs changed, as Word tracked changes by default. "
        "Use it when the owner asks to change, correct or update the text of a document they shared: call it "
        "with the attachment id to list paragraphs (optionally a query to find the right ones by meaning), "
        "then with edits, then once more with the review token after looking at the changed pages. "
        "Do NOT use it to fill blanks or form fields (use fill_document), and never use generate_document to "
        "recreate an owner's file. "
        "Returns the paragraph list, the changed pages for review, or the delivered file with proof that "
        "nothing outside the edited paragraphs changed."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string", "pattern": r"^(?:[a-f0-9]{32}|project:[1-9][0-9]{0,9})$"},
            "offset": {"type": "integer", "minimum": 0, "description": "Paragraph index to list from."},
            "query": {"type": "string", "minLength": 1, "maxLength": 200,
                      "description": "Find the paragraphs closest in meaning to this."},
            "edits": {
                "type": "array", "minItems": 1, "maxItems": 300,
                "items": {
                    "type": "object",
                    "properties": {
                        "op": {"type": "string", "enum": ["replace_text", "replace_paragraph", "insert_after",
                                                          "delete_paragraph", "replace_all"]},
                        "paragraph": {"type": "string", "pattern": r"^p[1-9][0-9]{0,5}$"},
                        "find": {"type": "string"},
                        "replace": {"type": "string"},
                        "text": {"type": "string"},
                    },
                    "required": ["op"],
                    "additionalProperties": False,
                },
            },
            "track_changes": {"type": "boolean", "default": True},
            "reviewed": {"type": "string", "pattern": r"^[a-f0-9]{24}$"},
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
            return json.dumps({"status": "unsupported", "message": "Only Word .docx files can be edited in place."})
        edits = args.get("edits")
        try:
            if edits is None:
                return await self._list(name, blob, args)
            track = bool(args.get("track_changes", True))
            result = await asyncio.to_thread(edit, blob, edits, track_changes=track,
                                             author=context.extra.get("doc_author") or "Speda")
        except FillPlanError as exc:
            return json.dumps({"status": "invalid_edits", "errors": exc.errors,
                               "message": "Nothing was changed. Correct these and send all edits again."},
                              ensure_ascii=False)
        except PackageError as exc:
            return json.dumps({"status": "unreadable", "message": str(exc)})
        logger.info("edit_document_applied", extra={"request_id": context.request_id, "edits": len(edits),
                                                    "verified": result.verification["ok"]})
        if not result.verification["ok"]:
            return json.dumps({"status": "verification_failed", "problems": result.verification["problems"],
                               "message": "The edited file was not delivered. Tell the owner plainly."},
                              ensure_ascii=False)
        summary = {"edits": result.applied, "replace_all_counts": result.replaced_counts,
                   "tracked_changes": track, "verified": result.verification["checks"]}
        token = review_token(blob, {"edits": edits, "track": track})
        return await review_or_deliver(
            context, name=name, original=blob, data=result.data, token=token, reviewed=args.get("reviewed"),
            summary=summary, label="edited", pages_may_change=True,
            delivered={"status": "edited", **summary, "message": (
                "The edited file is delivered to the owner as a download. Do not paste a path or a link and do "
                "not sign it. Say what you changed.")})

    async def _list(self, name, blob, args):
        if args.get("query"):
            from app.services.passage_search import rank
            from app.services.ooxml.docx_edit import paragraphs
            paras = await asyncio.to_thread(lambda: paragraphs(OoxmlPackage(blob)))
            best = await rank(args["query"], [(p.id, p.text) for p in paras], limit=12)
            chosen = {key for key, _, _ in best}
            return json.dumps({"status": "paragraphs", "document": name, "paragraph_count": len(paras),
                               "ranking": "by meaning; closest first",
                               "paragraphs": [p.public() for key in [k for k, _, _ in best]
                                              for p in paras if p.id == key and key in chosen],
                               "how_to_edit": _HOW_TO_EDIT}, ensure_ascii=False)
        listed = await asyncio.to_thread(outline, blob, name, args.get("offset", 0))
        text = json.dumps({"status": "paragraphs", **listed, "how_to_edit": _HOW_TO_EDIT}, ensure_ascii=False)
        if args.get("offset", 0) == 0:
            return await first_pages(blob, name, text)
        return text
