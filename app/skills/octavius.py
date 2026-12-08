"""Orion's handle on the Octavius and Lifeboat protocols."""
import asyncio
import json

from app.services.lifeboat import scan
from app.services.octavius import OctaviusProtocol
from app.skills.base import Skill


class OctaviusProtocolSkill(Skill):
    name = "octavius_protocol"
    read_only = False
    memoize = False
    restricted_to = frozenset({"orion"})
    search_keywords = "octavius backup restore database drive lifeboat disk memory host resources"
    description = (
        "Take or check backups of SPEDA's database in the owner's Google Drive, and read host disk and memory pressure. "
        "action=backup dumps the live database, verifies the dump, compresses it, uploads it to Drive and confirms "
        "the stored size and hash; it only creates and is safe to run unasked before risky host work or when the "
        "newest backup is stale. action=status and action=list read what actually exists in Drive, and "
        "action=host_resources returns the Lifeboat disk, inode and memory readings with a healthy/watch/critical level. "
        "Do not use this to restore a backup or to free disk space: restore is a host job, and reclamation goes "
        "through system_ops with the owner's approval. Returns JSON; a failed backup names the stage it stopped at, "
        "and an 'integrity' failure is about the live database."
    )
    input_schema = {
        "type": "object",
        "properties": {"action": {"type": "string", "enum": ["status", "list", "backup", "host_resources"],
                                  "default": "status"}},
        "additionalProperties": False,
    }

    async def execute(self, args, context):
        action = args.get("action", "status")
        if action == "host_resources":
            return json.dumps(await asyncio.to_thread(scan))
        if getattr(context, "user_id", None) != 1:
            return json.dumps({"status": "denied", "reason": "Owner conversations only."})
        protocol = OctaviusProtocol()
        if action == "backup":
            return json.dumps(await protocol.backup(reason=f"agent:{context.request_id}"))
        if action == "list":
            try:
                return json.dumps(await protocol.backups())
            except Exception as exc:  # noqa: BLE001 - report Drive failures as data
                return json.dumps({"status": "error", "reason": getattr(exc, "error", type(exc).__name__)})
        return json.dumps(await protocol.status())
