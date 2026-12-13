"""Orion's handle on the Doormat Protocol (domain moves and the Spare Key)."""
import json

from app.services.doormat import DoormatProtocol, Refusal
from app.skills.base import Skill

ACTIONS = ["status", "stage", "cutover", "retire", "abort", "spare_key_open", "spare_key_use", "spare_key_return"]


class DoormatProtocolSkill(Skill):
    name = "doormat_protocol"
    read_only = False
    memoize = False
    restricted_to = frozenset({"orion"})
    search_keywords = ("doormat domain move migrate hostname caddy dns oauth redirect telegram webhook expired parked "
                       "lost domain spare key sslip registration expiry")
    description = (
        "Keep the Mark VI server reachable through a domain move or a lost domain. "
        "action=status reports the phase, whether each hostname really reaches this server (instance id, not just "
        "HTTP 200), the domain's registration expiry, Telegram webhooks, a level with reasons, and the owner's "
        "checklist. Move: action=stage (domain exactly as the owner typed it; optional peers like ['hisar','n8n'] "
        "and peer_base) returns Caddy host steps for the app and its peer sites; action=cutover repoints every OAuth "
        "redirect on the old domain and every Telegram webhook; action=retire returns host steps that make the new "
        "domain the only one, peers included; action=abort undoes stage or cutover, restoring each webhook exactly. "
        "Spare Key, for a lost, parked or expired domain: action=spare_key_open (address = the server's public IP) "
        "serves everything on <name>.<ip>.sslip.io; action=spare_key_use moves Telegram there once it serves; "
        "action=spare_key_return brings Telegram home once the domain reaches this server again. "
        "Use it only with the owner in the conversation; one phase per go-ahead, never cutover before the owner "
        "confirms the checklist, never retire before he confirms the new address works everywhere. Returns JSON "
        "with host_steps to run verbatim with system_ops and what to do next, or a refusal that explains why."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ACTIONS, "default": "status"},
            "domain": {"type": "string", "description": "The new hostname, verbatim from the owner. Stage only."},
            "force": {"type": "boolean", "description": "Stage only, and only when a proxy such as Cloudflare is in front."},
            "peers": {"type": "array", "items": {"type": "string"},
                      "description": "Stage only: peer site labels that move with the domain, e.g. ['hisar','n8n']."},
            "peer_base": {"type": "string", "description": "Stage only: the peers' new base domain when it is not "
                                                           "the new hostname minus its first label."},
            "address": {"type": "string", "description": "spare_key_open only: the server's public IP address."},
        },
        "additionalProperties": False,
    }

    async def execute(self, args, context):
        action = args.get("action", "status")
        if action not in ACTIONS:
            return json.dumps({"ok": False, "refused": f"Unknown action '{action}'."})
        protocol = DoormatProtocol()
        if action == "status":
            return json.dumps(await protocol.status())
        if getattr(context, "user_id", None) != 1 or context.triggered_by != "user":
            return json.dumps({"status": "denied", "reason": "Domain changes need the owner in the conversation."})
        try:
            if action == "stage":
                result = await protocol.stage(args.get("domain", ""), bool(args.get("force")),
                                              args.get("peers") or [], args.get("peer_base", ""))
            elif action == "spare_key_open":
                result = await protocol.spare_key_open(args.get("address", ""))
            else:
                result = await getattr(protocol, action)()
        except Refusal as refusal:
            return json.dumps({"ok": False, "refused": str(refusal)})
        return json.dumps(result)
