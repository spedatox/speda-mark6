import json
from app.skills.base import Skill
from app.schemas.iacon import Command


class IaconProposeSkill(Skill):
    name = "iacon_propose"
    read_only = False
    description = ("Propose an evidence-backed addition or correction to Iacon's structured catalogue. "
        "Use exact source IDs and character spans from owner evidence; updates require the current record version. "
        "For an ongoing serious incident, propose an active state with high salience so future chats can track it. "
        "Update an existing state when the owner confirms a change or recovery. "
        "Do not rewrite native documents; for open items prefer track_state. "
        "The write is checked against its evidence, ownership and current version and applied at once; "
        "returns the record ID and new version, or the reason it was refused.")
    input_schema = Command.model_json_schema()

    def __init__(self, orion):
        self.orion = orion

    def available(self, context):
        # Automatic intake handles ordinary conversations. Keep the large write
        # contract out of the answering model's everyday input-token bill.
        return context.agent_id == "orion"

    async def execute(self, args, context):
        try:
            return json.dumps(await self.orion.propose(context, Command.model_validate(args)))
        except ValueError as exc:
            return json.dumps({"status": "rejected", "reason": str(exc)[:500]})


# Every persona keeps the open-items list true for what happens in its own domain.
TRACKING_AGENTS = {"speda", "ultron", "optimus", "friday", "atomix", "scourge", "sentinel", "orion"}


class TrackStateSkill(Skill):
    name = "track_state"
    read_only = False
    description = (
        "Keep the owner's list of open items true: things lost, pending, planned, waiting on someone, or "
        "in progress — a missing item, a draft awaiting approval, an email to send, a booking, a trip, an "
        "exam period, a promise someone made. Use action='open' the moment one starts, 'update' when it "
        "changes, and 'close' (status completed or cancelled) the moment it ends — including when YOU end "
        "it with a tool, e.g. right after a send, booking or calendar write succeeds, or when the owner "
        "says it is found, done or no longer needed. Use action='list' to see every open item with its "
        "record_id before asking the owner about one or before closing one; pass that record_id to update "
        "or close so the right item changes. Do not use it for one-off facts or preferences with no "
        "lifecycle, and never close an item because time passed or the owner went quiet. Returns the "
        "record_id, version and resulting state, or the open list for action='list'."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "open", "update", "close"],
                       "description": "list open items, open a new one, update one, or close one."},
            "record_id": {"type": "string", "description": "The item to update or close, from action='list'."},
            "title": {"type": "string", "description": "Short stable name, e.g. 'earbuds case missing'."},
            "summary": {"type": "string", "description": "Where it stands now and what happened, with dates."},
            "status": {"type": "string", "enum": ["planned", "active", "waiting", "completed", "cancelled"],
                       "description": "Defaults: open/update -> active, close -> completed."},
            "basis": {"type": "string", "enum": ["owner_statement", "tool_result"],
                      "description": "owner_statement when the owner said it; tool_result when a tool showed it."},
            "evidence_note": {"type": "string",
                              "description": "For tool_result: which tool and what it returned (e.g. message id)."},
            "starts_on": {"type": "string", "description": "Optional start date (YYYY-MM-DD)."},
            "ends_on": {"type": "string", "description": "Optional end date (YYYY-MM-DD). Omit if unknown."},
            "review_on": {"type": "string", "description": "Optional date to check on it again (YYYY-MM-DD)."},
            "salience": {"type": "string", "enum": ["high", "normal", "low"], "default": "normal"},
            "question": {"type": "string", "description": "The one question that would settle it."},
        },
        "required": ["action"],
    }

    def __init__(self, orion):
        self.orion = orion

    def available(self, context):
        return self.orion is not None and context.task_role != "worker" and context.agent_id in TRACKING_AGENTS

    async def execute(self, args, context):
        action = args.get("action") or "open"
        try:
            if action == "list":
                return json.dumps({"open_items": await self.orion.open_states(context.user_id)}, ensure_ascii=False)
            args = dict(args)
            if action == "close":
                args["status"] = args.get("status") if args.get("status") in {"completed", "cancelled"} else "completed"
            elif args.get("status") in {"completed", "cancelled"}:
                action = "close"
            if action in {"update", "close"} and not (args.get("record_id") or args.get("title")):
                raise ValueError("Pass the record_id from action='list'")
            return json.dumps(await self.orion.declare_state(context, args), ensure_ascii=False)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "reason": str(exc)[:500]})


class RefreshMemorySkill(Skill):
    name = "refresh_memory"
    read_only = False
    description = (
        "Run the memory update pass now: Orion re-reads today's conversations with every agent, including "
        "what each agent actually did with its tools, and brings the open-items list up to date — closing "
        "what was finished or found, opening what was left pending, and merging duplicates. Use it when the "
        "owner asks you to update or refresh your memory, or says memory is out of date. Do not use it for "
        "a single item you can fix yourself with track_state. It is queued in the background and returns "
        "at once with how many passes were queued; changes appear within a few minutes."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "days": {"type": "integer", "minimum": 1, "maximum": 7, "default": 1,
                     "description": "How many recent days to re-read (default today only)."},
        },
    }

    def __init__(self, orion):
        self.orion = orion

    def available(self, context):
        return self.orion is not None and context.task_role != "worker" and context.agent_id in TRACKING_AGENTS

    async def execute(self, args, context):
        days = max(1, min(7, int(args.get("days") or 1)))
        return json.dumps(await self.orion.queue_reconcile(context.user_id, context.timezone, days=days))
