"""Orion's handle on the Lifeboat Protocol."""
import asyncio
import json

from app.services import lifeboat
from app.services.host_operations import host_operation
from app.skills.base import Skill


class LifeboatProtocolSkill(Skill):
    name = "lifeboat_protocol"
    read_only = False
    memoize = False
    resumable_operations = True
    restricted_to = frozenset({"orion"})
    search_keywords = "lifeboat disk full space inodes memory swap host resources reclaim cleanup docker garbage"
    description = (
        "Read the Mark VI server's disk, inode and memory pressure, and clear garbage from it. action=assess returns the "
        "readings, a healthy/watch/critical level, what is pressed and how much Docker garbage could be cleared; add "
        "hot_spots=true for the directories filling the disk, which takes minutes, when clearing garbage was not enough. "
        "action=bail clears only what is already garbage: Docker build cache, one-off containers stopped for over a day, "
        "dangling images, logs beyond 100 MB and generated files past 24 hours. It never touches services, tagged images, "
        "volumes, databases or project work. With the owner in the conversation, propose it with the numbers and run it "
        "once they agree. Without them the host allows it only when it is critical. It does nothing for memory pressure: "
        "find the container using the memory instead. Returns JSON with before and after readings and what each step freed.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["assess", "bail"], "default": "assess"},
        "hot_spots": {"type": "boolean", "description": "assess only: list the largest directories."}},
        "additionalProperties": False}

    async def execute(self, args, context):
        if context.user_id != 1:
            return json.dumps({"status": "denied", "reason": "Owner conversations only."})
        if args.get("action", "assess") == "assess" and not args.get("hot_spots"):
            return json.dumps(await lifeboat.assess())
        if args.get("action") == "bail":
            present = context.triggered_by == "user" or bool(context.extra.get("owner_collaboration"))
            request = {"action": "reclaim", "autonomous": not present}
        else:
            request = {"action": "diagnostics", "diagnostic": "hot_spots"}
        waits = getattr(context.coordination, "operation_waits", None)
        if waits:
            return await waits.submit(request, context)
        return json.dumps(await host_operation(request, context))
