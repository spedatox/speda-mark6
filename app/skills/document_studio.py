# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The way documents are made: opens the sandbox document studio.

The studio used to be only a guide behind read_skill, named inside another
on-demand tool's description, so no chat ever opened it. As a tool it appears
by name in the domain index and is preloaded when a message is about a document.
"""

from app.config import settings
from app.core.context import AgentContext
from app.skills.base import Skill
from app.skills.read_skill import SKILL_DOCS_DIR

STUDIO_TOOLS = frozenset({"run_command", "review_sandbox_file", "deliver_file"})


class DocumentStudioSkill(Skill):
    name = "document_studio"
    read_only = True
    memoize = False
    deferred = True
    search_keywords = ("document pdf word docx powerpoint pptx excel xlsx slides deck presentation report proposal "
                       "cv letter exam worksheet portfolio workbook create make build generate belge sunum rapor")
    description = (
        "Opens the document studio, the default way to create any PDF, Word, PowerPoint or Excel file for the owner. "
        "Call it first whenever they ask for a document, before writing any script or calling generate_document. "
        "It loads the tools that build, look at and deliver the file, and says which library to use for each format: "
        "PDFs are designed in HTML and CSS, never drawn with ReportLab. "
        "Do not use it to fill in or edit a file the owner shared (fill_document, edit_document), or for something "
        "to show in the chat itself. "
        "Returns the studio's working instructions."
    )
    input_schema = {"type": "object", "properties": {}, "additionalProperties": False}

    def offered(self, context):
        return bool(settings.sandbox_url) and getattr(context, "task_role", None) != "worker"

    async def execute(self, args: dict, context: AgentContext) -> str:
        # Offering a schema grants nothing: listing and execution still check every authority.
        context.extra["loaded_tools"] = set(context.extra.get("loaded_tools", ())) | STUDIO_TOOLS
        return (SKILL_DOCS_DIR / "document-studio" / "SKILL.md").read_text(encoding="utf-8")
