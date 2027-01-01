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


LISTED_IN_FULL = 12


class TrackStateSkill(Skill):
    name = "track_state"
    own_records = True
    read_only = False
    description = (
        "Keep the owner's list of open items true: things lost, pending, planned, waiting on someone, or "
        "in progress — a missing item, a draft awaiting approval, an email to send, a booking, a trip, an "
        "exam period, a promise someone made. Use action='open' the moment one starts, with ends_when saying "
        "what will end it, 'update' when it "
        "changes, and 'close' (status completed or cancelled) the moment it ends — including when YOU end "
        "it with a tool, e.g. right after a send, booking or calendar write succeeds, or when the owner "
        "says it is found, done or no longer needed. Before asking the owner about an item or closing one, find "
        "it with action='list' and a query naming it: the closest items come back in full. action='list' "
        "without a query is a short index of every open item (record_id, title, status, end date), for "
        "reviewing the whole list; add record_id to read one item in full. Pass the record_id to update "
        "or close so the right item changes. Do not use it for one-off facts or preferences with no "
        "lifecycle (people, roles, standing rules, corrections) or for your own bookkeeping; file those with "
        "remember, and an opening without an end is refused. Never close an "
        "item because time passed or the owner went quiet. Returns the "
        "record_id, version and resulting state, or the open list for action='list'."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", "open", "update", "close"],
                       "description": "list open items, open a new one, update one, or close one."},
            "record_id": {"type": "string", "description": "The item to update or close, from action='list'. "
                                                           "With action='list', the one item to read in full."},
            "query": {"type": "string", "description": "For action='list': what the item is about, in plain words, "
                                                       "e.g. 'the lost earbuds case'."},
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
            "ends_when": {"type": "string",
                          "description": "Required to open: the event, answer or date that will end this item, "
                                         "e.g. 'the owner says the case is found' or 'the exam on 2026-12-20 is over'."},
        },
        "required": ["action"],
    }

    def __init__(self, orion):
        self.orion = orion

    def available(self, context):
        return self.orion is not None and context.task_role != "worker" and context.agent_id in TRACKING_AGENTS

    async def _list(self, args, context):
        """Full detail for the items asked about; otherwise a short index of all of them.

        The answer stays in the prompt for the rest of the turn and is paid for at every
        step. Full detail of every item was about 30k tokens.
        """
        query, record_id = str(args.get("query") or "").strip(), args.get("record_id")
        if query and not record_id:
            items = await self.orion.open_states(context.user_id, limit=LISTED_IN_FULL, related_to=query)
            return {"open_items": [{k: v for k, v in item.items() if v is not None} for item in items],
                    "note": "Closest in meaning first, then the most recently touched. If the item is not here, "
                            "list without a query to see every open item."}
        items = await self.orion.open_states(context.user_id)
        if record_id:
            return {"open_items": [item for item in items if item["record_id"] == record_id]}
        return {"open_items": [{k: item[k] for k in ("record_id", "title", "status", "ends_on") if item.get(k)}
                               for item in items],
                "note": "Short index. For summaries and dates, list again with a query or a record_id."}

    async def execute(self, args, context):
        action = args.get("action") or "open"
        try:
            if action == "list":
                return json.dumps(await self._list(args, context), ensure_ascii=False)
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


class RememberSkill(Skill):
    name = "remember"
    own_records = True
    read_only = False
    description = (
        "File one piece of knowledge about the owner's world in its proper place in memory: a person, "
        "organization, place, project or course he deals with; a standing fact (who he is, what roles he "
        "holds, how things are); a preference, rule or prohibition he stated; an event that happened; or a "
        "pattern he repeats, once at least three records you can cite show it, with a confidence and the "
        "countermeasure you will apply before it happens again. "
        "Use it the moment the owner tells you or corrects one of these, including in this very turn: put "
        "his own words, copied exactly from his message in this conversation, in owner_words, and the tool "
        "finds the message itself, so you do not need a source ID and it works before indexing catches up. "
        "To correct an existing record, pass its record_id from memory_lookup with the full corrected text. "
        "Do NOT use it for open items with a lifecycle (pending, waiting, planned, lost, in progress); those "
        "belong in track_state. Do not use it for passing chatter or for your own guesses. Returns the "
        "record_id and version, or the reason it was refused (for a name that already exists, the existing "
        "record so you can decide whether it is the same one)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "category": {"type": "string",
                         "enum": ["person", "organization", "place", "project", "course",
                                  "fact", "preference", "event", "pattern"],
                         "description": "What kind of knowledge this is. A standing rule for how to treat "
                                        "him is a preference; a role he holds is a fact; something he does "
                                        "again and again is a pattern."},
            "title": {"type": "string", "description": "Short stable name, e.g. 'Sümeyye Tarakçı' or "
                                                      "'Owner is president of Siberay'."},
            "text": {"type": "string", "description": "The knowledge itself, complete and with absolute "
                                                     "dates. On a correction, the full corrected text."},
            "owner_words": {"type": "string",
                            "description": "For basis owner_statement: the owner's own words that support "
                                           "this, copied exactly from his message in this conversation."},
            "basis": {"type": "string", "enum": ["owner_statement", "tool_result"],
                      "default": "owner_statement",
                      "description": "owner_statement when he said it; tool_result when a tool showed it."},
            "evidence_note": {"type": "string",
                              "description": "For tool_result: which tool, and what it returned."},
            "record_id": {"type": "string", "description": "The existing record to correct, from memory_lookup."},
            "aliases": {"type": "array", "items": {"type": "string"},
                        "description": "Other names or spellings, for people, places and organizations."},
            "about": {"type": "array", "items": {"type": "string"},
                      "description": "record_ids of the people, places or projects this is about."},
            "distinct": {"type": "boolean", "description": "Only after a new entity was refused as already on "
                                                            "file and you are sure this is a different one."},
            "occurred_on": {"type": "string", "description": "For an event: the date (YYYY-MM-DD)."},
            "occurred_until": {"type": "string", "description": "For an event: the last day, if several."},
            "time_wording": {"type": "string", "description": "For an event: how he described when, if vague."},
            "valid_from": {"type": "string", "description": "For a fact: since when it holds (YYYY-MM-DD)."},
            "valid_until": {"type": "string", "description": "For a fact: until when it holds (YYYY-MM-DD)."},
            "supports": {"type": "array", "items": {"type": "string"},
                         "description": "For a pattern: at least three record_ids of the events or facts it is "
                                        "induced from."},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"],
                           "description": "For a pattern: high is the way things go, medium likely, low a "
                                          "hypothesis you are watching."},
            "countermeasure": {"type": "string",
                               "description": "For a pattern: what you will do, before it fires, to design around it."},
        },
        "required": ["category", "text"],
    }

    def __init__(self, orion):
        self.orion = orion

    def available(self, context):
        return self.orion is not None and context.task_role != "worker" and context.agent_id in TRACKING_AGENTS

    async def execute(self, args, context):
        try:
            return json.dumps(await self.orion.remember(context, args), ensure_ascii=False)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "reason": str(exc)[:1000]}, ensure_ascii=False)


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
