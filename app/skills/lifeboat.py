"""Orion's handle on the Lifeboat Protocol."""
import asyncio
import json

from app.services import lifeboat, server_images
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
        "volumes, databases or project work. For a request to clean up or prune Docker images, use action=images: it lists "
        "every image as obsolete, ask or keep, with the reason, and names configured images that are missing. "
        "action=remove_images then deletes exactly the images you name and refuses any that is in use, needed by jobs that "
        "start on demand, or a service's previous version. The owner's request to clean up covers the obsolete ones; an "
        "`ask` image needs their yes to that image. Never use `docker image prune -a` or `docker system prune -a`: they "
        "delete the images of jobs that are not running at that second. For bail: with the owner in the conversation, propose it with the numbers and run it "
        "once they agree. Without them the host allows it only when it is critical. It does nothing for memory pressure: "
        "find the container using the memory instead. Returns JSON with before and after readings and what each step freed.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["assess", "bail", "images", "remove_images"], "default": "assess"},
        "hot_spots": {"type": "boolean", "description": "assess only: list the largest directories."},
        "names": {"type": "array", "items": {"type": "string", "minLength": 1, "maxLength": 300}, "maxItems": 100,
                  "description": "remove_images only: image names exactly as action=images returned them."}},
        "additionalProperties": False}

    async def execute(self, args, context):
        if context.user_id != 1:
            return json.dumps({"status": "denied", "reason": "Owner conversations only."})
        present = context.triggered_by == "user" or bool(context.extra.get("owner_collaboration"))
        if args.get("action", "assess") == "assess" and not args.get("hot_spots"):
            return json.dumps(await lifeboat.assess())
        if args.get("action") == "images":
            return json.dumps(await server_images.inventory())
        if args.get("action") == "remove_images":
            if not present:
                return json.dumps({"status": "denied", "reason": "Removing images needs the owner in the conversation."})
            if not args.get("names"):
                return json.dumps({"status": "error", "reason": "Name the images to remove, as action=images lists them."})
            return json.dumps(await server_images.remove(args["names"]))
        if args.get("action") == "bail":
            request = {"action": "reclaim", "autonomous": not present}
        else:
            request = {"action": "diagnostics", "diagnostic": "hot_spots"}
        waits = getattr(context.coordination, "operation_waits", None)
        if waits:
            return await waits.submit(request, context)
        return json.dumps(await host_operation(request, context))
