"""Orion's handle on the Doormat Protocol (domain moves)."""
import json

from app.services.doormat import DoormatProtocol, Refusal
from app.skills.base import Skill


class DoormatProtocolSkill(Skill):
    name = "doormat_protocol"
    read_only = False
    memoize = False
    restricted_to = frozenset({"orion"})
    search_keywords = "doormat domain move migrate hostname caddy dns oauth redirect telegram webhook"
    description = (
        "Move the Mark VI server to a new domain in phases so the old address keeps working until the new one is proven. "
        "action=stage (with domain exactly as the owner typed it) checks DNS and returns Caddy host steps to run with "
        "system_ops plus the owner's checklist; action=cutover repoints every OAuth redirect on the old domain (Google, Notion, Microsoft) and every "
        "Telegram webhook; action=retire returns the host steps that make the new domain the only one; action=abort "
        "undoes stage or cutover; action=status reports the phase, whether the new domain serves, and the checklist. "
        "Use it only when the owner is moving the domain and is in the conversation; never combine phases, never run "
        "cutover before the owner confirms the checklist, and never retire before he confirms the new address works "
        "everywhere. Returns JSON with host_steps to run verbatim and what to do next, or a refusal that explains why."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["status", "stage", "cutover", "retire", "abort"], "default": "status"},
            "domain": {"type": "string", "description": "The new hostname, verbatim from the owner. Stage only."},
            "force": {"type": "boolean", "description": "Stage only, and only when a proxy such as Cloudflare is in front."},
        },
        "additionalProperties": False,
    }

    async def execute(self, args, context):
        action = args.get("action", "status")
        protocol = DoormatProtocol()
        if action == "status":
            return json.dumps(await protocol.status())
        if getattr(context, "user_id", None) != 1 or context.triggered_by != "user":
            return json.dumps({"status": "denied", "reason": "Domain changes need the owner in the conversation."})
        try:
            if action == "stage":
                result = await protocol.stage(args.get("domain", ""), bool(args.get("force")))
            else:
                result = await getattr(protocol, action)()
        except Refusal as refusal:
            return json.dumps({"ok": False, "refused": str(refusal)})
        return json.dumps(result)
