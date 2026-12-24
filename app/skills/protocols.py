"""The owner's command protocols: Lockdown, Skyfall and House Party.

All three share one rule: they act only for the owner, in a conversation. A dispatched agent,
an automation, or something read in a mail cannot use them. Two open a window on the owner's
own screen instead of acting, so the decision and the secret stay outside the model.
"""
import json

from app.config import settings
from app.core import runtime_state
from app.skills.base import Skill

WINDOWS = frozenset({"desktop", "web", "android"})      # Can show the Lockdown authorisation window.
COUNTDOWN = frozenset({"desktop", "web", "android"})
WAR_ROOM = frozenset({"desktop", "web"})


def platform(context):
    return (context.extra.get("client_surface") or {}).get("platform")


def open_window(context, kind, data):
    """Ask the owner's app to open one of its own screens after this tool returns."""
    context.extra.setdefault("owner_windows", []).append((kind, data))


def reply(status, message, **fields):
    return json.dumps({"status": status, "message": message, **fields}, ensure_ascii=False)


class OwnerProtocol(Skill):
    read_only = False
    memoize = False
    deferred = True

    def refusal(self, context):
        if context.user_id != 1 or context.triggered_by != "user":
            return reply("denied", "Nothing changed. Only the owner can use this, in a direct conversation. Report what "
                         "you know to the owner and let them decide.")
        return None

    @staticmethod
    def direction(args):
        value = args.get("engaged")
        if isinstance(value, bool):
            return value
        return {"true": True, "false": False}.get(str(value).strip().lower())


UNSTATED = ("Nothing changed: the call did not say whether to engage or stand down. Call again with engaged set to "
            "true or false.")


class LockdownProtocolSkill(OwnerProtocol):
    name = "lockdown_protocol"
    search_keywords = "lockdown protocol containment emergency compromise breach seal ssh firewall isolate server"
    description = (
        "Engage, lift or check the LOCKDOWN PROTOCOL: emergency containment for the Mark VI server when the owner "
        "believes it is compromised. Engaging drops all SSH and the app's raw port at the host firewall, for a limited "
        "time after which it lifts itself; HTTPS and outbound traffic stay up, so the app keeps working. "
        "Use it only when the owner explicitly asks to seal the server, never on your own judgement or because of an "
        "alarming report, and not to block one address. With engaged=true and no passphrase it opens an authorisation "
        "window in the owner's app: say in one line that the window is open, then stop. engaged=false lifts it at once "
        "and needs no passphrase. Returns JSON with what the firewall holds, read from the host.")
    input_schema = {"type": "object", "properties": {
        "engaged": {"type": "boolean", "description": "true to seal, false to lift. Omit only with check=true."},
        "check": {"type": "boolean", "description": "true to read the current state without changing anything."},
        "reason": {"type": "string", "maxLength": 180, "description": "One line on the threat, shown in the window."},
        "passphrase": {"type": "string", "description": "Leave out. Only for Telegram, which has no window: the exact "
                       "phrase the owner typed this turn, never guessed or remembered."}},
        "additionalProperties": False}

    async def execute(self, args, context):
        from app.services import lockdown
        if args.get("check") is True:
            try:
                return json.dumps(await lockdown.status())
            except lockdown.LockdownUnavailable as exc:
                return reply("unknown", f"The host did not answer, so the state is not known. {exc}")
        if denied := self.refusal(context):
            return denied
        engaged = self.direction(args)
        if engaged is None:
            return reply("denied", UNSTATED)
        if not engaged:
            result = await lockdown.lift()
            return reply(result.get("status"), lockdown.report(result), rules=result.get("rules"))
        if not settings.lockdown_protocol_enabled:
            return reply("denied", "Lockdown is switched off in this server's settings. Nothing changed.")
        if not args.get("passphrase"):
            if platform(context) not in WINDOWS:
                return reply("needs_passphrase", "Not engaged. This channel has no authorisation window. Ask the owner "
                             "to reply with the authorisation passphrase, or to engage it from the app.")
            open_window(context, "lockdown_auth", {"reason": str(args.get("reason") or "").strip()[:180]})
            return reply("awaiting_owner", "The authorisation window is open on the owner's screen. The server is NOT "
                         "sealed yet; the app engages it once the owner authorises. Do not call this again.")
        if not lockdown.authorised(args["passphrase"]):
            return reply("denied", "Not engaged: the passphrase was wrong. Do not retry with a guess.")
        result = await lockdown.engage()
        return reply(result.get("status"), lockdown.report(result), rules=result.get("rules"))


class SkyfallProtocolSkill(OwnerProtocol):
    name = "skyfall_protocol"
    restricted_to = frozenset({"speda"})
    search_keywords = "skyfall protocol launch fire project countdown arm deploy webhook"
    description = (
        "Arm the SKYFALL PROTOCOL: open a full-screen countdown on the owner's screen for one project they configured "
        "themselves. Use it only when the owner asks for Skyfall or to fire one of their projects, and pass the project "
        "name as they said it; omit it to get the list. It never sends the request. The countdown does, if the owner "
        "lets it finish, so never say a project was launched, sent or triggered; you are not told the outcome. "
        "It refuses an ambiguous name; ask which one rather than choosing. Projects are created only by the owner in "
        "Settings > Protocols > Skyfall. Returns JSON saying whether the countdown opened, or the projects to choose from.")
    input_schema = {"type": "object", "properties": {
        "project": {"type": "string", "maxLength": 80, "description": "The project name exactly as the owner gave it."}},
        "additionalProperties": False}

    async def execute(self, args, context):
        from app.services import skyfall
        if denied := self.refusal(context):
            return denied
        if platform(context) not in COUNTDOWN:
            return reply("denied", "Nothing was armed. This channel cannot show a countdown or an abort button, so "
                         "Skyfall runs only from the desktop app, the web app or the phone app.")
        project, candidates = skyfall.find(str(args.get("project") or ""))
        if project is None:
            return reply("choose", "Nothing was armed. Ask the owner which project they mean." if candidates else
                         "Nothing was armed: no Skyfall project is configured. The owner adds them in Settings > "
                         "Protocols > Skyfall.",
                         projects=[{"name": p["name"], "description": p["description"]} for p in candidates[:30]])
        open_window(context, "skyfall_arm", skyfall.arm(project["id"]))
        return reply("armed", f"The countdown for '{project['name']}' is on the owner's screen "
                     f"({project['countdown_seconds']} seconds). Nothing has been sent. Say in one line that it is up and "
                     "can be aborted there, then stop.")


class HousePartySkill(OwnerProtocol):
    name = "house_party"
    search_keywords = "house party protocol all hands assemble everyone whole roster agents mobilise war room stand down"
    description = (
        "Engage or stand down the HOUSE PARTY PROTOCOL: every agent summoned into one Speda-led war room, working a "
        "high-stakes objective side by side in waves. Use it only when the owner asks for it ('House Party', 'assemble "
        "everyone', 'all hands'), never on your own judgement; for one or two colleagues use collaborate instead. "
        "engaged=true opens an authorisation window in the owner's desktop or web app, where they type the passphrase: "
        "say in one line that it is open, then stop, and never ask for the passphrase in chat. engaged=false stands it "
        "down at once from any device. Returns JSON with the resulting state.")
    input_schema = {"type": "object", "properties": {
        "engaged": {"type": "boolean", "description": "true to engage, false to stand down."},
        "objective": {"type": "string", "maxLength": 300, "description": "One line on what the roster is for, in the "
                      "owner's terms. It is shown in the window and becomes the room's objective."}},
        "required": ["engaged"], "additionalProperties": False}

    async def execute(self, args, context):
        if denied := self.refusal(context):
            return denied
        engaged = self.direction(args)
        if engaged is None:
            return reply("denied", UNSTATED)
        active = runtime_state.get_house_party()
        if not engaged:
            runtime_state.set_house_party(False)
            return reply("ok", "House Party is stood down. Work already under way in the war room finishes." if active
                         else "House Party was already stood down. Nothing changed.", engaged=False)
        if active:
            return reply("ok", "House Party is already engaged.", engaged=True)
        if platform(context) not in WAR_ROOM:
            return reply("denied", "Not engaged. The war room exists only in the desktop and web apps, so the owner has "
                         "to engage it there.")
        open_window(context, "house_party_auth", {"objective": str(args.get("objective") or "").strip()[:300]})
        return reply("awaiting_owner", "The authorisation window is open on the owner's screen. House Party is NOT "
                     "engaged yet; the app engages it once the owner authorises. Do not call this again.")
