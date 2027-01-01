"""Incremental Orion work. Each source slice and review has its own durable receipt."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from time import monotonic
from uuid import uuid4
from sqlalchemy import and_, case, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.database import write_session
from app.models.iacon import IaconWork, IaconCall, IaconFollowup, IaconSourceRetirement
from app.models.memory_serving import MemoryChange
from app.schemas.iacon import Command
from app.services.iacon_budget import BudgetDenied
from app.services.iacon_catalogue import Conflict
from app.services.iacon_repair import SAME_ENTITY_JUDGE, MemoryRepair, close_open_item, item_view, open_rows, past_due
from app.services.memory_store import bump_epoch, digest, fold
from app.services.owner_time import owner_iso


logger = logging.getLogger(__name__)

# Each unit's own time limit. A maintenance call takes ~5 s (p99 ~17 s on prod);
# the old limit was whatever was left of the 30 s run, so late units got 0-4 s.
JOB_SECONDS = 90
# A transcript slice the update pass reads in one call (UTF-16 chars).
RECONCILE_CHUNK = 40000
INTERPRET_OPEN = 30
# A transcript slice that outruns JOB_SECONDS is split in half rather than retried as is;
# below this size it retries like any other transient failure.
RECONCILE_MIN_SPLIT = 8000
# Transient failures retry with backoff (2, 4, 8, 16, 32 min) before parking.
MAX_ATTEMPTS = 6

# What belongs on the owner's open-items list is a judgment about meaning, so the model makes it.
LIFECYCLE_JUDGE = (
    "You decide whether something an assistant wants to put on its owner's list of open items really is one. "
    "An open item is something in the owner's life that will be over at some point, with an end the assistant "
    "could recognise: a thing lost, a task or message pending, something planned or booked, waiting on someone, "
    "an exam period, a trip, an incident being fixed, a promise someone made. These are NOT open items: a "
    "lasting fact about the owner or another person (roles, relationships, identity, possessions, where he "
    "lives); a preference, rule or standing instruction for how to treat him; something that already happened "
    "and is over; and the assistant's own bookkeeping (records waiting to be filed or corrected, a correction "
    "to pass on, a message it did not understand, a reference it could not resolve). Reply with JSON only: "
    '{"open_item": true or false, "file_as": "person|organization|place|project|course|fact|preference|'
    'event|internal|none", "reason": "<one sentence>"}. file_as says where a non-item belongs: "internal" '
    'for the assistant\'s own bookkeeping, "none" when it is an open item.'
)
REMEMBER_CATEGORIES = {"person", "organization", "place", "project", "course", "fact", "preference", "event"}
RECLASSIFY_JUDGE = (
    "You are putting an owner's list of open items in order. Nothing is deleted: every piece of knowledge "
    "must end up in its right place. For each entry choose a verdict. \"keep\": a real open item in the "
    "owner's life that will be over at some point (pending, waiting, planned, booked, lost, an incident being "
    "fixed, a promise). \"refile\": not an open item but lasting knowledge parked here. \"bookkeeping\": the "
    "assistant's own housekeeping rather than something in his life (records waiting to be filed or corrected, "
    "a correction queued for another agent, a message it did not understand, a reference it could not "
    "resolve). Whatever the verdict, list in records every piece of lasting knowledge the entry contains, so "
    "it is filed where it belongs: a fact about the owner (a role, relationship, possession, where he lives), "
    "a person, organization, place, project or course, a preference, rule or standing instruction for how to "
    "treat him, or a finished event. A correction batch carries the corrections themselves: file them. A kept "
    "item that also states lasting facts keeps its open part and files the facts. An entry with no lasting "
    "knowledge has no records. File only what would still be worth knowing about the owner's life six months "
    "from now. Never file: the owner himself or his name as a person or fact (he is the subject of every "
    "record already); the assistant or any of its own agents (the payload lists their names) as a person, "
    "organization or project; a message the assistant did not understand, a reference it could not resolve, "
    "or anything else about the assistant's own conversations, tools, records or errors, as any record, "
    "event included. Categories are strict: a person is a human being other than the owner, by name; a "
    "preference is how the owner likes things done or a standing rule for treating him, never a plan, task, "
    "schedule or intention (those are open items or nothing); an event is something that happened in his "
    "life, not in a chat. A correction of a spelling or detail is filed as the corrected fact about whom or "
    "what it concerns, titled by that person or thing. Use only what the entry says, never add facts, and "
    "use absolute dates. Where "
    "entries repeat or correct one another, file the latest correct version once, under the same title, and "
    "give the older entries no records for it. Reply with JSON only: "
    '{"items": [{"record_id": "...", "verdict": "keep|refile|bookkeeping", "records": [{"category": '
    '"person|organization|place|project|course|fact|preference|event", "title": "short stable name", '
    '"text": "the knowledge, complete"}], "reason": "<one sentence>"}]}'
)


def _retry(attempts: int):
    """Back off a transient failure; park it only after MAX_ATTEMPTS tries."""
    if attempts >= MAX_ATTEMPTS:
        return "held", datetime.now(timezone.utc)
    return "pending", datetime.now(timezone.utc) + timedelta(minutes=2 ** max(1, attempts))


def _halves(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split [start, end) of text near its middle, on a line boundary when there is one."""
    middle = (start + end) // 2
    cut = text.rfind("\n", start + (end - start) // 4, middle + (end - start) // 4)
    cut = cut + 1 if cut > start else middle
    return [(start, cut), (cut, end)]


def _state_key(title: str) -> str:
    folded = fold(title)
    words = "".join(ch if ch.isalnum() else " " for ch in folded).split()
    return "_".join(words)[:80] or digest(title)

def _parse_json_response(text: str):
    """Parse the first JSON value in an Orion response.

    Models wrap the answer in fences, lead with a sentence, or trail a remark.
    None of that changes the answer, so read the first complete JSON array or
    object wherever it starts and ignore the rest. An empty reply is "nothing
    to record", not a broken contract.
    """
    cleaned = text.strip()
    if not cleaned:
        return []
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char in "[{":
            try:
                return decoder.raw_decode(cleaned, index)[0]
            except json.JSONDecodeError:
                continue
    raise ValueError("Response contains no JSON value")


def _align_evidence_spans(candidate: dict, source_id: int, source_text: str, slice_start: int, slice_end: int) -> None:
    """Point each quote at a real span of the slice, and quote that span exactly.

    Offsets from a model are often wrong and its copy of a quote can differ in
    whitespace. The stored quote is always the source's own text: an exact
    match wins; otherwise the same words with any whitespace between them.
    With several occurrences, the one nearest the model's offset is used. A
    quote whose words are not in the slice is left alone so validation rejects it.
    """
    import re
    evidence = candidate.get("evidence")
    if not isinstance(evidence, list):
        return
    slice_text = source_text[slice_start:slice_end]
    for item in evidence:
        if not isinstance(item, dict):
            continue
        item["source_id"] = source_id
        quote = item.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            continue
        start = item.get("start")
        end = item.get("end")
        if (isinstance(start, int) and isinstance(end, int)
                and slice_start <= start < end <= slice_end
                and source_text[start:end] == quote):
            continue
        spans = []
        pos = slice_text.find(quote)
        while pos != -1:
            spans.append((pos, pos + len(quote)))
            pos = slice_text.find(quote, pos + 1)
        if not spans:
            words = quote.split()
            if words:
                pattern = r"\s+".join(re.escape(word) for word in words)
                spans = [(m.start(), m.end()) for m in re.finditer(pattern, slice_text)]
        if not spans:
            continue
        hint = (start - slice_start) if isinstance(start, int) else 0
        first, last = min(spans, key=lambda span: abs(span[0] - hint))
        item["start"], item["end"] = slice_start + first, slice_start + last
        item["quote"] = slice_text[first:last]


class Orion:
    def __init__(self, catalogue, budget, model_policy, prompts, *, enabled=True):
        self.catalogue, self.sessions = catalogue, catalogue.sessions
        self.budget, self.model_policy, self.prompts = budget, model_policy, prompts
        self.enabled = enabled
        self.lock = asyncio.Lock()
        self.library_indexer = None
        # Set at startup from the capability registry: (tool name, args) -> True when the call can change something.
        self.changes_something = None
        from app.services.iacon_dreaming import OrionDreamer
        self.dreamer = OrionDreamer(catalogue, budget, model_policy)

    async def dream(self, user_id: int, *, timezone_name: str = "UTC", use_llm: bool = True, force: bool = False) -> dict:
        """Run an incremental Orion Dreaming consolidation cycle for user_id."""
        return await self.dreamer.dream_user(user_id, timezone_name=timezone_name, use_llm=use_llm, force=force)

    async def enqueue(self, *, user_id, kind, unique_key, payload, db=None, retry=False):
        if db is None:
            async with self.sessions() as own, own.begin():
                return await self.enqueue(user_id=user_id, kind=kind, unique_key=unique_key, payload=payload,
                                          db=own, retry=retry)
        insert = sqlite_insert if db.bind.dialect.name == "sqlite" else pg_insert
        key = kind + ":" + unique_key
        result = await db.execute(insert(IaconWork).values(id=uuid4().hex, user_id=user_id,
            work_key=key, kind=kind, payload=payload, status="pending", attempts=0,
            available_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc)
        ).on_conflict_do_nothing(index_elements=["user_id", "work_key"]))
        if result.rowcount and kind == "review" and payload.get("command", {}).get("kind") == "state":
            await bump_epoch(db, user_id)
        if not result.rowcount:
            prior = (await db.execute(select(IaconWork).where(IaconWork.user_id == user_id,
                IaconWork.work_key == key))).scalar_one()
            if prior.payload != payload:
                raise Conflict("Work key was reused for a different payload")
            if retry and kind == "library_index":
                now = datetime.now(timezone.utc)
                changed = await db.execute(update(IaconWork).where(
                    IaconWork.id == prior.id, IaconWork.status.in_(("held", "quarantined", "done")),
                ).values(status="pending", error=None, result=None, claim=None, available_at=now, updated_at=now))
                if changed.rowcount:
                    from app.models.library import LibraryIndexGeneration
                    await db.execute(update(LibraryIndexGeneration).where(
                        LibraryIndexGeneration.id == unique_key,
                        LibraryIndexGeneration.status.not_in(("ready_keyword", "ready_ocr")),
                    ).values(status="pending", progress={"stage": "queued"}, failure_details=None))
                    return key
        return key if result.rowcount else None

    async def intake(self, user_id, priority_source):
        async with write_session(self.sessions) as db:
            sources = (await db.execute(select(MemoryChange).where(MemoryChange.user_id == user_id,
                MemoryChange.source_role.in_(("owner", "action")), MemoryChange.revoked.is_(False),
                MemoryChange.id.not_in(select(IaconSourceRetirement.source_id).where(
                    IaconSourceRetirement.user_id == user_id)),
                MemoryChange.outcome.in_(["pending", "iacon_pending"])
            ).order_by(case((priority_source, 0), else_=1), MemoryChange.id).limit(32))).scalars().all()
            for source in sources:
                start = source.capture_offset
                await self.enqueue(user_id=user_id, kind="interpret", unique_key=f"{source.id}:{start}",
                    payload={"source_id": source.id, "start": start, "end": min(start + 6000, len(source.content))}, db=db)
                source.outcome = "iacon_queued"

    async def propose(self, context, command):
        # Evidence, ownership and version checks in Catalogue.apply are the gate; no second model reviews it.
        if command.kind == "document":
            raise ValueError("Use the owner's native document writer")
        applied = await self.catalogue.apply(context.user_id, command, actor="agent")
        return {"status": "applied", "record_id": applied["id"], "version": applied["version"]}

    async def declare_state(self, context, args: dict):
        """Open, update or close a tracked item on an agent's own account.

        The agent states what happened and on what basis (the owner said so, or
        a tool result showed it). That account is stored as an immutable action
        source and the state is written to the catalogue at once, so the next
        turn of any agent sees it. A record_id targets a specific open item.
        """
        from datetime import date
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        from app.models.iacon import IaconRecord
        from app.schemas.iacon import State
        from app.services.memory_store import capture_source, fold
        from app.services.memory_runtime import classify_state_phase

        title = str(args.get("title") or "").strip()[:256]
        summary = str(args.get("summary") or "").strip()[:4000]
        record_id = str(args.get("record_id") or "").strip() or None
        if not summary or not (title or record_id):
            raise ValueError("summary and either title or record_id are required")
        status = str(args.get("status") or "active").strip()
        salience = str(args.get("salience") or "normal").strip()
        basis = str(args.get("basis") or "owner_statement").strip()
        if basis not in {"owner_statement", "tool_result", "tool_observation"}:
            raise ValueError("basis must be 'owner_statement' or 'tool_result'")
        evidence_note = str(args.get("evidence_note") or "").strip()[:1000]
        ends_when = str(args.get("ends_when") or "").strip()[:500]
        try:
            today = datetime.now(ZoneInfo(context.timezone)).date()
        except (ValueError, ZoneInfoNotFoundError):
            today = datetime.now(timezone.utc).date()

        async with self.sessions() as db:
            existing = None
            if record_id:
                existing = await db.get(IaconRecord, record_id)
                if (not existing or existing.user_id != context.user_id or existing.kind != "state"
                        or existing.status != "accepted"):
                    raise ValueError("record_id is not an open tracked item; list them with action='list'")
            elif title:
                folded = fold(title)
                for row in (await db.execute(select(IaconRecord).where(
                        IaconRecord.user_id == context.user_id, IaconRecord.kind == "state",
                        IaconRecord.status == "accepted",
                        IaconRecord.payload["closed_on"].as_string().is_(None)).limit(200))).scalars():
                    if fold(row.title) == folded:
                        existing = row
                        break
        prior = existing.payload if existing else {}
        title = title or existing.title
        ends_when = ends_when or prior.get("ends_when") or ""
        if not existing:
            if not ends_when:
                raise ValueError("ends_when is required: say what will end this item. Something with no "
                                 "end is not an open item; file a fact, person or rule with remember")
            await self._admit_open_item(context, title, summary, ends_when)

        def day(key):
            value = args.get(key) or prior.get(key)
            return date.fromisoformat(str(value)[:10]) if value else None

        starts_on, ends_on = day("starts_on"), day("ends_on")
        if starts_on and ends_on and ends_on < starts_on:
            raise ValueError("ends_on cannot precede starts_on")
        terminal = status in {"completed", "cancelled", "superseded"}
        if args.get("review_on"):
            review_on = max(today, date.fromisoformat(args["review_on"][:10]))
        elif ends_on and ends_on >= today:
            review_on = ends_on
        elif starts_on and starts_on > today:
            review_on = min(starts_on, today + timedelta(days=3))
        else:
            review_on = today + timedelta(days=3)
        question = (str(args.get("question") or "").strip()[:500] or prior.get("question")
                    or f"Is '{title}' still open?")
        state_payload = State(summary=summary, status=status, review_on=review_on, verified_on=today,
                              starts_on=starts_on, ends_on=ends_on, closed_on=today if terminal else None,
                              question=question, salience=salience,
                              ends_when=ends_when).model_dump(mode="json")
        phase, _ = classify_state_phase(state_payload, today)

        agent = getattr(context, "agent_id", None) or "agent"
        account = (f"{agent} {'closed' if terminal else 'updated' if existing else 'opened'} tracked item "
                   f"'{title}' as {status} on {today.isoformat()}. Basis: "
                   + ("the owner said so" if basis == "owner_statement" else "a tool result showed it")
                   + f". {summary}" + (f" Evidence: {evidence_note}" if evidence_note else ""))
        async with write_session(self.sessions) as db:
            source = await capture_source(db, user_id=context.user_id,
                source_key=f"agent-state:{context.request_id}:{uuid4().hex}", content=account,
                source_role="action", session_id=getattr(context, "session_id", None) or None,
                provenance={"agent_id": agent, "request_id": context.request_id, "basis": basis})
            # The agent already recorded this; the interpreter need not read it again.
            source.outcome = "iacon_interpreted"
        command = Command(
            command_id=f"agent:{context.request_id}:{uuid4().hex[:12]}",
            record_id=existing.id if existing else None,
            expected_version=existing.version if existing else 0,
            kind="state", title=title, payload=state_payload,
            evidence=[{"source_id": source.id, "start": 0, "end": len(account), "quote": account}],
        )
        record = await self.catalogue.apply(context.user_id, command, actor="agent")
        await self._settle_observed(context.user_id, command)
        return {"status": "closed" if terminal else "updated" if existing else "opened",
                "record_id": record["id"], "version": record["version"], "title": title,
                "state": status, "phase": phase, "review_on": state_payload["review_on"]}

    async def reclassify_open_items(self, user_id, timezone_name, *, apply=False, limit=400, batch=15,
                                    only=None):
        """Put the open-items list in order: every piece of knowledge goes to its right place.

        Real open items stay open. Lasting knowledge an item carries is filed as its
        own record under the item's evidence; an item that was only knowledge or the
        assistant's own bookkeeping is then closed as superseded, with its history
        kept. Nothing is deleted. A dry run (the default) only reports the plan.
        `only` limits the pass to the named open items.
        """
        from zoneinfo import ZoneInfo
        from app.models.iacon import IaconRecord
        from app.services.model_judge import ask_json
        today = datetime.now(ZoneInfo(timezone_name)).date()
        async with self.sessions() as db:
            rows = (await db.execute(select(IaconRecord).where(
                IaconRecord.user_id == user_id, IaconRecord.kind == "state",
                IaconRecord.status == "accepted", IaconRecord.payload["closed_on"].as_string().is_(None),
                *([IaconRecord.id.in_(only)] if only else []),
            ).order_by(IaconRecord.updated_at.desc()).limit(limit))).scalars().all()
        report = {"apply": apply, "examined": len(rows), "keep": 0, "refile": 0, "bookkeeping": 0,
                  "records": 0, "unjudged": [], "failed": 0, "items": []}
        client = getattr(self.budget, "client", None)
        # The same model as Orion's memory maintenance, which is metered and routed for this work.
        _, maintenance = await self.budget.policy(user_id)
        from app.profiles.registry import ProfileRegistry
        assistant_names = sorted({p.name for p in ProfileRegistry().profiles.values()})
        for start in range(0, len(rows), batch):
            chunk = rows[start:start + batch]
            verdict = await ask_json(client, system=RECLASSIFY_JUDGE, user_id=user_id, agent_id="orion",
                purpose="open_item_cleanup", max_tokens=8000, timeout=180, model=maintenance.model,
                payload={"today": today.isoformat(), "assistant_agents": assistant_names, "items": [{"record_id": r.id, "title": r.title,
                    "summary": r.payload.get("summary", ""), "status": r.payload.get("status"),
                    **({"ends_when": r.payload["ends_when"]} if r.payload.get("ends_when") else {})}
                    for r in chunk]})
            judged = {str(i.get("record_id")): i for i in (verdict or {}).get("items", []) if isinstance(i, dict)}
            for row in chunk:
                item = judged.get(row.id) or {}
                choice = str(item.get("verdict") or "")
                if choice not in {"keep", "refile", "bookkeeping"}:
                    report["unjudged"].append({"record_id": row.id, "title": row.title})
                    continue
                records = [{"category": r["category"], "title": str(r.get("title") or row.title).strip()[:256],
                            "text": str(r["text"]).strip()}
                           for r in item.get("records") or [] if isinstance(r, dict)
                           and r.get("category") in REMEMBER_CATEGORIES and str(r.get("text") or "").strip()][:8]
                entry = {"record_id": row.id, "title": row.title, "verdict": choice,
                         "reason": str(item.get("reason") or "")[:300], "records": records}
                if apply and (records or choice != "keep"):
                    try:
                        entry["outcome"] = await self._reposition_open_item(user_id, row, entry, today)
                    except (ValueError, Conflict) as exc:
                        entry["outcome"] = {"status": "failed", "reason": str(exc)[:300]}
                        report["failed"] += 1
                        report["items"].append(entry)
                        continue
                report[choice] += 1
                report["records"] += len(records)
                if records or choice != "keep":
                    report["items"].append(entry)
        logger.info("open_item_cleanup", extra={"apply": apply, "examined": report["examined"],
            "keep": report["keep"], "refile": report["refile"], "bookkeeping": report["bookkeeping"],
            "records": report["records"], "unjudged": len(report["unjudged"]), "failed": report["failed"]})
        return report

    async def _file_cleanup_record(self, user_id, row, index, record, mode, evidence):
        """File one piece of an item's knowledge under the item's own evidence, once."""
        from app.models.iacon import IaconRecord
        category, title, text = record["category"], record["title"], record["text"]
        entity = category in {"person", "organization", "place", "project", "course"}
        kind = {"event": "episode", "preference": "preference"}.get(category, "entity" if entity else "claim")
        folded = fold(title)
        twin = await self.same_entity(user_id, category, title, text) if entity else None
        async with self.sessions() as db:
            same = [r for r in (await db.execute(select(IaconRecord).where(
                IaconRecord.user_id == user_id, IaconRecord.status == "accepted",
                IaconRecord.kind.in_(("entity", "claim", "preference", "episode"))).limit(5000))).scalars()
                if fold(r.title) == folded or r.id == twin]
        if any(r.kind == kind and r.kind != "entity" for r in same):
            return {"status": "already_filed", "record_id": next(r.id for r in same if r.kind == kind)}
        known = next((r for r in same if r.kind == "entity"), None)
        links = []
        if known is not None:
            # Never overwrite a known entity from a summary; attach the knowledge to it.
            kind, payload = "claim", {"text": text[:8000], "mode": mode, "scope": "personal"}
            links = [{"target_id": known.id, "relation": "about"}]
        elif entity:
            payload = {"entity_type": category, "aliases": [], "description": text[:4000]}
        elif kind == "episode":
            payload = {"description": text[:8000]}
        elif kind == "preference":
            payload = {"text": text[:8000], "mode": mode}
        else:
            payload = {"text": text[:8000], "mode": mode, "scope": "standing"}
        filed = await self.catalogue.apply(user_id, Command(
            command_id=f"cleanup:{row.id}:{row.version}:{index}", kind=kind, title=title, payload=payload,
            evidence=evidence, links=links), actor="orion")
        return {"status": "filed", "record_id": filed["id"], "kind": filed["kind"]}

    async def _reposition_open_item(self, user_id, row, entry, today):
        """File the item's knowledge first; close it only if it was never an open item."""
        from app.services.memory_store import capture_source
        source_ids = {e["source_id"] for e in row.evidence}
        async with self.sessions() as db:
            sources = (await db.execute(select(MemoryChange).where(
                MemoryChange.user_id == user_id, MemoryChange.id.in_(source_ids),
                MemoryChange.revoked.is_(False)))).scalars().all()
            retired = (await db.execute(select(IaconSourceRetirement.source_id).where(
                IaconSourceRetirement.user_id == user_id,
                IaconSourceRetirement.source_id.in_(source_ids)).limit(1))).scalar_one_or_none()
        # An agent's account of what the owner said is relayed speech, not his own words.
        mode = "owner_report" if {s.source_role for s in sources} == {"owner"} else "reported_speech"
        evidence = row.evidence
        if (len(sources) < len(source_ids) or retired is not None
                or any(not s.provenance.get("eligible_for_context", True) for s in sources)):
            # States imported from the summer memory files cite the raw file, which is kept out of
            # context so it never competes with the typed state. Only the state may stand on it;
            # what is filed from the state cites the state's own current account instead.
            account = (f"Open item '{row.title}' (version {row.version}) reads: "
                       f"{row.payload.get('summary', '')}").strip()
            async with write_session(self.sessions) as db:
                own = await capture_source(db, user_id=user_id, source_key=f"cleanup-item:{row.id}:{row.version}",
                    content=account, source_role="action",
                    provenance={"agent_id": "orion", "basis": "cleanup", "open_item": row.id})
                own.outcome = "iacon_interpreted"
            evidence = [{"source_id": own.id, "start": 0, "end": len(account), "quote": account}]
            mode = "reported_speech"
        filed = [await self._file_cleanup_record(user_id, row, i, record, mode, evidence)
                 for i, record in enumerate(entry["records"])]
        if entry["verdict"] == "keep":
            return {"status": "kept", "filed": filed}
        where = ", ".join(f"{f.get('kind', 'record')} {f['record_id']}" for f in filed)
        account = (f"orion closed open item '{row.title}' on {today.isoformat()} while putting open items in "
                   "order: " + (f"its knowledge is filed as {where}. " if filed else "") +
                   ("it was lasting knowledge, not an open item. " if entry["verdict"] == "refile" else
                    "it was the assistant's own bookkeeping, not an open item in the owner's life. ")
                   + entry["reason"])
        await close_open_item(self.catalogue, user_id, row, account=account, status="superseded",
                              today=today, key="cleanup")
        return {"status": "closed", "filed": filed}

    async def _admit_open_item(self, context, title, summary, ends_when):
        """Refuse lasting knowledge and the assistant's own bookkeeping as open items.

        The model judges meaning. With no answer the item is admitted: losing a
        real open item costs more than one misfiled entry the cleanup can move.
        """
        from app.services.model_judge import ask_json
        client = getattr(context, "llm", None) or getattr(self.budget, "client", None)
        verdict = await ask_json(client, system=LIFECYCLE_JUDGE, user_id=context.user_id,
            agent_id=getattr(context, "agent_id", None) or "speda", request_id=context.request_id,
            purpose="open_item_admission", max_tokens=200,
            payload={"title": title, "summary": summary, "ends_when": ends_when})
        if not verdict or verdict.get("open_item") is not False:
            return
        file_as = str(verdict.get("file_as") or "")
        reason = str(verdict.get("reason") or "")[:300]
        if file_as in REMEMBER_CATEGORIES:
            raise ValueError(f"Not an open item: {reason} It is lasting knowledge; file it with remember "
                             f"as category '{file_as}'.")
        raise ValueError(f"Not an open item in the owner's life: {reason} If it is a fact or a correction, "
                         "file it now with remember; if you did not understand him, ask him in your reply.")

    async def same_entity(self, user_id, category, title, text, *, context=None) -> str | None:
        """The entity already on file that this new one really is, judged by meaning.

        "MIS 243", "MIS243" and "Accounting MIS 243" are one course. With no answer
        the entity is treated as new: a duplicate can be merged, lost knowledge cannot.
        """
        from app.models.iacon import IaconRecord
        from app.services.model_judge import ask_json
        async with self.sessions() as db:
            rows = (await db.execute(select(IaconRecord).where(
                IaconRecord.user_id == user_id, IaconRecord.kind == "entity",
                IaconRecord.status == "accepted").order_by(IaconRecord.updated_at.desc()).limit(600))).scalars().all()
        if not rows:
            return None
        verdict = await ask_json(getattr(context, "llm", None) or getattr(self.budget, "client", None),
            system=SAME_ENTITY_JUDGE, user_id=user_id, agent_id=getattr(context, "agent_id", None) or "orion",
            request_id=getattr(context, "request_id", None), purpose="same_entity", max_tokens=300,
            payload={"proposed": {"type": category, "title": title, "about": text[:600]},
                     "on_file": [{"record_id": r.id, "type": r.payload.get("entity_type"), "title": r.title,
                                  "aliases": r.payload.get("aliases") or [],
                                  "about": str(r.payload.get("description") or "")[:160]} for r in rows]})
        match = (verdict or {}).get("same_as")
        return match if match in {r.id for r in rows} else None

    def repair(self, user_id) -> MemoryRepair:
        """The owner-run repair pass, asked through Orion's own maintenance model."""
        from app.services.model_judge import ask_json

        async def ask(system, payload, max_tokens):
            _, maintenance = await self.budget.policy(user_id)
            return await ask_json(getattr(self.budget, "client", None), system=system, payload=payload,
                user_id=user_id, agent_id="orion", purpose="memory_repair", max_tokens=max_tokens,
                timeout=240, model=maintenance.model)
        return MemoryRepair(self.catalogue, ask)

    async def _close_stale(self, context, job):
        """Close open items whose own date is gone and that are plainly over. Doubt keeps them open."""
        from zoneinfo import ZoneInfo
        today = datetime.now(ZoneInfo(context.timezone)).date()
        rows = [r for r in await open_rows(self.sessions, context.user_id) if past_due(r, today)][:40]
        if not rows:
            return {"status": "nothing_due"}
        _, maintenance = await self.budget.policy(context.user_id)
        policy = await self.model_policy.resolve(model=maintenance.model, user_id=context.user_id,
                                                 agent_id="orion", role="background")
        payload = {"today": today.isoformat(), "items": [item_view(r) for r in rows],
                   "all_open_items": [{"record_id": r["record_id"], "title": r["title"]}
                                      for r in await self.open_states(context.user_id)]}
        response = await self.budget.call(context, job.id, policy=policy, system=self.prompts("stale"),
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}], max_tokens=6000)
        if response.stop_reason != "end_turn":
            raise ValueError("Truncated response; no automatic repair loop")
        value = _parse_json_response("\n".join(b.text for b in response.content if b.type == "text"))
        by_id, closed = {r.id: r for r in rows}, []
        for item in (value.get("items") or []) if isinstance(value, dict) else []:
            # Duplicates are left to the update pass: this one only answers "is it over".
            if not isinstance(item, dict) or item.get("verdict") != "close" or item.get("same_as"):
                continue
            row = by_id.pop(item.get("record_id"), None)
            if row is None:
                continue
            status = item.get("status") if item.get("status") in {"completed", "cancelled"} else "superseded"
            reason = str(item.get("reason") or "")[:500]
            try:
                await close_open_item(self.catalogue, context.user_id, row, status=status, today=today, key="stale",
                    account=f"orion closed open item '{row.title}' on {today.isoformat()} because its date "
                            f"has passed. {reason}")
                closed.append({"id": row.id, "title": row.title, "reason": reason})
            except (ValueError, Conflict) as exc:
                logger.info("stale_item_not_closed", extra={"record_id": row.id, "reason": str(exc)[:200]})
        return {"status": "reviewed", "examined": len(rows), "closed": closed}

    async def owner_evidence(self, context, quote: str) -> dict:
        """Bind the owner's own words from this conversation to an exact source span.

        Owner messages are stored as sources the moment they arrive, long before
        the index can find them. The agent supplies the words; this finds which
        of the owner's recent messages in this conversation holds them and
        returns the span, so a fresh message is citable in the same turn.
        """
        quote = str(quote or "").strip()
        if not quote:
            raise ValueError("owner_words is required: quote the owner's own words from this conversation")
        scope = []
        if getattr(context, "session_id", None):
            scope.append(MemoryChange.session_id == context.session_id)
        if source_id := getattr(context, "memory_source_id", None):
            scope.append(MemoryChange.id == source_id)
        if run_id := getattr(context, "run_id", None):
            scope.append(MemoryChange.provenance["run_id"].as_string() == run_id)
        if not scope:
            raise ValueError("No owner message in this conversation to quote")
        async with self.sessions() as db:
            sources = (await db.execute(select(MemoryChange).where(
                MemoryChange.user_id == context.user_id, MemoryChange.source_role == "owner",
                MemoryChange.revoked.is_(False), or_(*scope),
            ).order_by(MemoryChange.id.desc()).limit(60))).scalars().all()
        for source in sources:
            candidate = {"evidence": [{"quote": quote}]}
            _align_evidence_spans(candidate, source.id, source.content, 0, len(source.content))
            item = candidate["evidence"][0]
            if "start" in item and source.content[item["start"]:item["end"]] == item["quote"]:
                return item
        raise ValueError("Those words are not in the owner's messages in this conversation; "
                         "quote what he actually wrote, word for word")

    async def remember(self, context, args: dict):
        """File one piece of owner knowledge in its own Iacon category.

        People, organisations, places, projects and courses are entities; a
        standing fact is a claim; what the owner wants or forbids is a
        preference; something that happened is an episode. Open items with a
        lifecycle stay with declare_state. Evidence is the owner's own words
        from this conversation, or an agent's account of a tool result.
        """
        from datetime import date
        from app.models.iacon import IaconRecord
        from app.services.memory_store import capture_source, fold

        category = str(args.get("category") or "").strip()
        kind = {"person": "entity", "organization": "entity", "place": "entity", "project": "entity",
                "course": "entity", "fact": "claim", "preference": "preference", "event": "episode",
                "pattern": "pattern"}.get(category)
        if not kind:
            raise ValueError("category must be person, organization, place, project, course, fact, "
                             "preference, event or pattern; open items go to track_state")
        title = str(args.get("title") or "").strip()[:256]
        text = str(args.get("text") or "").strip()
        record_id = str(args.get("record_id") or "").strip() or None
        if not text or not (title or record_id):
            raise ValueError("text and either title or record_id are required")
        basis = str(args.get("basis") or "owner_statement").strip()
        if basis not in {"owner_statement", "tool_result"}:
            raise ValueError("basis must be 'owner_statement' or 'tool_result'")
        if kind == "preference" and basis != "owner_statement":
            raise ValueError("A preference is what the owner said; quote his words")
        about = [str(r).strip() for r in (args.get("about") or []) if str(r).strip()][:16]
        supports = list(dict.fromkeys(str(r).strip() for r in (args.get("supports") or []) if str(r).strip()))[:16]
        if kind == "pattern":
            # A pattern is the agent's induction over records, never something the owner said.
            basis = "inference"
            if len(supports) < 3:
                raise ValueError("A pattern needs at least three supporting record_ids in supports: "
                                 "one event is a fact, two a coincidence, a pattern survives the third")
            if args.get("confidence") not in {"low", "medium", "high"} or not str(args.get("countermeasure") or "").strip():
                raise ValueError("A pattern needs confidence (low, medium or high) and a countermeasure")

        twin = (await self.same_entity(context.user_id, category, title, text, context=context)
                if kind == "entity" and not record_id and not args.get("distinct") else None)
        async with self.sessions() as db:
            existing = None
            if record_id:
                existing = await db.get(IaconRecord, record_id)
                if (not existing or existing.user_id != context.user_id or existing.status != "accepted"
                        or existing.kind != kind):
                    raise ValueError(f"record_id is not an active {category} record; find it with memory_lookup")
            elif kind == "entity" and not args.get("distinct"):
                folded = fold(title)
                for row in (await db.execute(select(IaconRecord).where(
                        IaconRecord.user_id == context.user_id, IaconRecord.kind == "entity",
                        IaconRecord.status == "accepted").limit(2000))).scalars():
                    if fold(row.title) == folded or row.id == twin:
                        # A match is not proof of the same person; the agent decides.
                        raise ValueError(json.dumps({
                            "reason": "This looks like an entity already on file. If it is the same one, "
                                      "pass its record_id with the full text, old and new together; if it "
                                      "really is another one, give it a distinguishing title and pass "
                                      "distinct=true.",
                            "record_id": row.id, "title": row.title,
                            "description": str(row.payload.get("description") or "")[:400]},
                            ensure_ascii=False))
        title = title or existing.title
        prior = existing.payload if existing else {}

        def day(key):
            value = args.get(key)
            return date.fromisoformat(str(value)[:10]) if value else prior.get(key)

        if kind == "entity":
            aliases = list(dict.fromkeys([*(prior.get("aliases") or []),
                *(str(a).strip()[:128] for a in (args.get("aliases") or []) if str(a).strip())]))[:32]
            payload = {"entity_type": category, "aliases": aliases, "description": text[:4000]}
        elif kind == "episode":
            payload = {"description": text[:8000], "occurred_on": day("occurred_on"),
                       "occurred_until": day("occurred_until"),
                       "time_wording": str(args.get("time_wording") or prior.get("time_wording") or "")[:256]}
        elif kind == "pattern":
            payload = {"text": text[:2000], "confidence": args["confidence"],
                       "countermeasure": str(args["countermeasure"]).strip()[:1000]}
        else:
            payload = {"text": text[:8000],
                       "mode": "owner_report" if basis == "owner_statement" else "tool_observation",
                       "valid_from": day("valid_from"), "valid_until": day("valid_until")}
            if kind == "claim":
                # A fact about the owner himself stands in every agent's context; one about
                # someone else is linked to them and found through recall.
                payload["scope"] = prior.get("scope") or ("personal" if about else "standing")

        if basis == "owner_statement":
            evidence = [await self.owner_evidence(context, args.get("owner_words"))]
        else:
            note = str(args.get("evidence_note") or "").strip()[:1000]
            if basis == "inference":
                note = note or "induced from records " + ", ".join(supports)
            elif not note:
                raise ValueError("evidence_note is required for tool_result: which tool, and what it returned")
            agent = getattr(context, "agent_id", None) or "agent"
            origin = "by induction over earlier records" if basis == "inference" else "from a tool result"
            account = f"{agent} recorded {category} '{title}' {origin}. {text} Evidence: {note}"
            async with write_session(self.sessions) as db:
                source = await capture_source(db, user_id=context.user_id,
                    source_key=f"agent-memory:{context.request_id}:{uuid4().hex}", content=account,
                    source_role="action", session_id=getattr(context, "session_id", None) or None,
                    provenance={"agent_id": agent, "request_id": context.request_id, "basis": basis})
                source.outcome = "iacon_interpreted"
            evidence = [{"source_id": source.id, "start": 0, "end": len(account), "quote": account}]

        command = Command(
            command_id=f"remember:{context.request_id}:{uuid4().hex[:12]}",
            record_id=existing.id if existing else None,
            expected_version=existing.version if existing else 0,
            kind=kind, title=title, payload=payload, evidence=evidence,
            links=[*({"target_id": r, "relation": "about"} for r in about if r != (record_id or "")),
                   *({"target_id": r, "relation": "supports"} for r in supports if r != (record_id or ""))],
        )
        record = await self.catalogue.apply(context.user_id, command, actor="agent")
        return {"status": "corrected" if existing else "saved", "record_id": record["id"],
                "version": record["version"], "category": category, "title": title}

    async def day_transcript(self, user_id, day, tz):
        """One local day of conversation across every agent, as OWNER / AGENT / TOOL lines."""
        from zoneinfo import ZoneInfo
        from app.models.message import Message
        from app.models.session import Session
        from app.services.memory_store import source_text
        zone = ZoneInfo(tz)
        start = datetime.combine(day, datetime.min.time(), zone).astimezone(timezone.utc).replace(tzinfo=None)
        end = start + timedelta(days=1)
        changes = self.changes_something or (lambda name, args: True)
        async with self.sessions() as db:
            rows = (await db.execute(select(Message, Session.agent_id, Session.triggered_by).join(
                Session, Session.id == Message.session_id).where(
                Session.user_id == user_id, Message.created_at >= start, Message.created_at < end,
            ).order_by(Message.created_at, Message.id))).all()
        lines = []
        for message, session_agent, triggered_by in rows:
            content = message.content if isinstance(message.content, list) else []
            clock = message.created_at.replace(tzinfo=timezone.utc).astimezone(zone).strftime("%H:%M")
            text = source_text(message.content).strip()
            if message.role == "user":
                # Automated triggers are events, not the owner speaking.
                if text and triggered_by == "user":
                    lines.append(f"[{clock}] OWNER to {session_agent}: {text[:3000]}")
                continue
            if message.role != "assistant":
                continue
            speaker = next((b.get("agent_id") for b in content if isinstance(b, dict)
                            and b.get("type") == "_speaker" and b.get("agent_id")), session_agent)
            for tool in (t for b in content if isinstance(b, dict) and b.get("type") == "_speda_meta"
                         for t in (b.get("tools") or []) if isinstance(t, dict)):
                name = str(tool.get("name") or "")
                if not name or not changes(name, tool.get("input") or {}):
                    continue
                result = tool.get("result")
                outcome = "no result recorded" if result is None else (
                    result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))
                lines.append(f"[{clock}] TOOL {speaker} {name} "
                             f"{json.dumps(tool.get('input') or {}, ensure_ascii=False)[:600]} -> {outcome[:800]}")
            if text:
                lines.append(f"[{clock}] AGENT {speaker}: {text[:2500]}")
        return "\n".join(lines)

    async def queue_reconcile(self, user_id, tz, *, days=1):
        """Queue the memory update pass over the last `days` local days."""
        from zoneinfo import ZoneInfo
        from app.services.memory_store import capture_source
        today = datetime.now(ZoneInfo(tz)).date()
        queued = 0
        for offset in range(days - 1, -1, -1):
            day = today - timedelta(days=offset)
            transcript = await self.day_transcript(user_id, day, tz)
            # Chunks break on line boundaries so no quote straddles two passes.
            chunks, current = [], ""
            for line in transcript.splitlines(keepends=True):
                if current and len(current) + len(line) > RECONCILE_CHUNK:
                    chunks.append(current)
                    current = ""
                current += line[:RECONCILE_CHUNK]
            if current.strip():
                chunks.append(current)
            async with write_session(self.sessions) as db:
                for index, chunk in enumerate(chunks):
                    source = await capture_source(db, user_id=user_id,
                        source_key=f"transcript:{day.isoformat()}:{digest(chunk)[:24]}", content=chunk,
                        source_role="transcript", provenance={"day": day.isoformat(), "part": index + 1,
                                                              "parts": len(chunks)})
                    if await self.enqueue(user_id=user_id, kind="reconcile", unique_key=str(source.id),
                            payload={"source_id": source.id, "start": 0, "end": len(chunk)}, db=db):
                        queued += 1
        # After the day is read, items whose own date is gone are checked, once a day.
        if any(past_due(r, today) for r in await open_rows(self.sessions, user_id)):
            await self.enqueue(user_id=user_id, kind="stale_items", unique_key=today.isoformat(), payload={})
        return {"status": "queued", "passes": queued, "days": days}

    async def replay_failed(self, user_id, *, paid_per_hour=8):
        """Send every parked or rejected-on-parse interpretation through again.

        Units with a saved answer re-parse it at no cost and are due at once.
        Units whose answer never arrived need a new call, so they are spread
        out at `paid_per_hour` to leave the daily allowance for live messages.
        """
        now = datetime.now(timezone.utc)
        async with write_session(self.sessions) as db:
            jobs = (await db.execute(select(IaconWork).where(
                IaconWork.user_id == user_id, IaconWork.kind.in_(("interpret", "review")),
                IaconWork.status.in_(("held", "quarantined")),
            ).order_by(IaconWork.updated_at, IaconWork.id))).scalars().all()
            saved = set((await db.execute(select(IaconCall.work_id).where(
                IaconCall.user_id == user_id, IaconCall.work_id.in_([j.id for j in jobs]),
                IaconCall.status == "complete"))).scalars())
            paid = 0
            for job in jobs:
                due = now
                if job.kind == "interpret" and job.id not in saved:
                    due = now + timedelta(minutes=60 * paid / max(1, paid_per_hour))
                    paid += 1
                job.status, job.error, job.result, job.claim = "pending", None, None, None
                job.attempts, job.available_at, job.updated_at = 0, due, now
        return {"status": "requeued", "units": len(jobs), "new_calls": paid,
                "last_due": (now + timedelta(minutes=60 * max(0, paid - 1) / max(1, paid_per_hour))).isoformat()}

    async def resolve(self, user_id, job_id, body):
        async with self.sessions() as db, db.begin():
            job = (await db.execute(select(IaconWork).where(IaconWork.id == job_id,
                IaconWork.user_id == user_id))).scalar_one_or_none()
            if not job or job.status != body.expected_status:
                raise Conflict("Work status changed or job not found")
            if body.action == "resume_saved":
                calls = (await db.execute(select(IaconCall).where(IaconCall.user_id == user_id,
                    IaconCall.work_id == job_id))).scalars().all()
                if any(c.status != "complete" or not c.response for c in calls):
                    raise ValueError("Unknown provider outcomes cannot be redispatched; reconcile or discard")
                if job.status == "quarantined":
                    raise ValueError("Invalid contracts require a new corrected proposal, not a retry")
            result = await db.execute(update(IaconWork).where(IaconWork.id == job_id,
                IaconWork.status == body.expected_status).values(
                    status="discarded" if body.action == "discard" else "pending", claim=None,
                    available_at=datetime.now(timezone.utc), error=None))
            if result.rowcount != 1:
                raise Conflict("Work changed during resolution")
            return {"status": "discarded" if body.action == "discard" else "pending"}

    async def drain(self, context, *, limit=None, library_only=False):
        if (not self.enabled and not library_only) or self.lock.locked():
            return {"status": "disabled_or_busy", "processed": 0}
        if not library_only:
            store = getattr(self.catalogue, "store", None)
            sem = getattr(store, "semantic", None)
            if sem is not None and sem.enabled:
                try:
                    await store.archive.backfill(context.user_id)
                    await sem.backfill_user(context.user_id, unit_batch=128, source_batch=128, max_rounds=6)
                except Exception:
                    logger.exception("iacon_semantic_backfill_failed", extra={"user_id": context.user_id})
        _, policy = await self.budget.policy(context.user_id)
        if policy.paused:
            return {"status": "paused", "processed": 0}
        # Process this turn's owner input and answers to state questions before historical intake.
        priority = [MemoryChange.provenance["state_binding"]["id"].as_string().is_not(None)]
        if source_id := getattr(context, "memory_source_id", None):
            priority.append(MemoryChange.id == source_id)
        if run_id := getattr(context, "run_id", None):
            priority.append(MemoryChange.provenance["run_id"].as_string() == run_id)
        priority_source = or_(*priority)
        outcomes = []
        async with self.lock:
            if not library_only:
                await self.intake(context.user_id, priority_source)
            scope = (IaconWork.kind.in_(("library_index", "library_embed")),) if library_only else ()
            deadline = monotonic() + policy.run_seconds
            for _ in range(min(limit or policy.units_per_run, policy.units_per_run)):
                # The run budget decides whether to START another unit; a started
                # unit keeps its own full time limit (see JOB_SECONDS).
                if monotonic() >= deadline:
                    break
                now = datetime.now(timezone.utc)
                claim = uuid4().hex
                async with self.sessions() as db, db.begin():
                    # Expired leases resume exact saved responses; unknown calls remain held.
                    await db.execute(update(IaconWork).where(IaconWork.user_id == context.user_id,
                        IaconWork.status == "running", IaconWork.available_at < now, *scope
                    ).values(status="pending", claim=None))
                    command = IaconWork.payload["command"]
                    state_review = and_(IaconWork.kind == "review", command["kind"].as_string() == "state")
                    urgent_review = and_(state_review,
                        command["payload"]["status"].as_string() == "active",
                        command["payload"]["salience"].as_string() == "high")
                    input_source = case((IaconWork.kind == "interpret", IaconWork.payload["source_id"].as_integer()))
                    current_intake = select(MemoryChange.id).where(
                        MemoryChange.user_id == context.user_id, priority_source,
                        MemoryChange.id == input_source).exists()
                    job = (await db.execute(select(IaconWork).where(IaconWork.user_id == context.user_id,
                        IaconWork.status == "pending", IaconWork.available_at <= now, *scope
                    ).order_by(case((urgent_review, 0), (current_intake, 1), (state_review, 2),
                                    (IaconWork.kind.in_(["library_index", "library_embed", "refresh"]), 3), else_=4),
                               IaconWork.available_at, IaconWork.id).limit(1))).scalar_one_or_none()
                    if not job:
                        break
                    taken = await db.execute(update(IaconWork).where(IaconWork.id == job.id,
                        IaconWork.status == "pending").values(status="running", claim=claim,
                        attempts=IaconWork.attempts + 1, available_at=now + timedelta(minutes=5)))
                    if taken.rowcount != 1:
                        continue
                retry_at = datetime.now(timezone.utc)
                halves = []
                try:
                    async with asyncio.timeout(JOB_SECONDS):
                        result = await self._run(context, job)
                    status, error = "done", None
                except BudgetDenied as exc:
                    # Budget denial is resumable without calls.
                    status, result, error = "pending", {"code": exc.code}, str(exc)
                    if exc.code == "reconciling":
                        status, retry_at = _retry(job.attempts)
                except Conflict as exc:
                    # A queued proposal against an older version is stale for good;
                    # anything else re-reads the record on its next try.
                    status, retry_at = ("quarantined", retry_at) if job.kind == "review" else _retry(job.attempts)
                    result, error = None, str(exc)[:256]
                except TimeoutError as exc:
                    # Interpretation only writes after a complete answer, so a lost
                    # answer is safe to ask for again. Embeddings are checkpointed.
                    status, retry_at = (("pending", retry_at) if job.kind == "library_embed"
                                        else _retry(job.attempts))
                    result, error = None, type(exc).__name__
                    span = job.payload.get("end", 0) - job.payload.get("start", 0)
                    if job.kind == "reconcile" and span > RECONCILE_MIN_SPLIT:
                        # The same slice times out the same way every time: halve it.
                        async with self.sessions() as db:
                            source = await db.get(MemoryChange, job.payload["source_id"])
                        if source:
                            halves = _halves(source.content, job.payload["start"], job.payload["end"])
                            status, retry_at = "done", datetime.now(timezone.utc)
                            result = {"status": "split", "parts": [list(h) for h in halves]}
                except (ValueError, KeyError) as exc:
                    status, result, error = "quarantined", None, str(exc)[:256]
                except Exception as exc:
                    status, retry_at = _retry(job.attempts)
                    result, error = None, type(exc).__name__
                async with self.sessions() as db, db.begin():
                    await db.execute(update(IaconWork).where(IaconWork.id == job.id, IaconWork.claim == claim
                    ).values(status=status, result=result, error=error, claim=None,
                             available_at=retry_at, updated_at=datetime.now(timezone.utc)))
                    for part_start, part_end in halves:
                        await self.enqueue(user_id=job.user_id, kind="reconcile",
                            unique_key=f"{job.payload['source_id']}:{part_start}-{part_end}",
                            payload={"source_id": job.payload["source_id"], "start": part_start, "end": part_end},
                            db=db)
                    if job.kind != "library_index" and (
                        status in {"held", "quarantined"} or (result or {}).get("status") == "rejected"
                    ):
                        source_ids = ([job.payload["source_id"]] if "source_id" in job.payload else
                                      [e["source_id"] for e in job.payload.get("command", {}).get("evidence", [])])
                        sources = (await db.execute(select(MemoryChange).where(
                            MemoryChange.user_id == context.user_id, MemoryChange.id.in_(source_ids)))).scalars()
                        for source in sources:
                            binding = source.provenance.get("state_binding")
                            if binding:
                                await db.execute(update(IaconFollowup).where(IaconFollowup.user_id == context.user_id,
                                    IaconFollowup.state_id == binding["id"], IaconFollowup.state_version == binding["version"],
                                    IaconFollowup.status == "reply_pending").values(status="needs_review"))
                outcomes.append({"id": job.id, "status": status, "reason": error})
                if status == "pending" and retry_at <= datetime.now(timezone.utc):
                    break
        return {"processed": len(outcomes), "outcomes": outcomes}

    async def maintenance_health(self, owner):
        version, settings = await self.budget.policy(owner)
        view = {"maintenance_revision": version, "status": "ready"}
        try:
            route = await self.model_policy.resolve(model=settings.model, user_id=owner,
                                                    agent_id="orion", role="background")
            view.update(model=route.spec.ref, model_policy_revision=route.revision)
            self.budget.rate(settings, route.spec.ref)
            client = self.budget.client
            if hasattr(client, "configured") and not client.configured(route.spec.ref):
                raise BudgetDenied("Maintenance provider is not configured", code="provider_unconfigured")
        except BudgetDenied as exc:
            view.update(status=exc.code, reason=str(exc))
        except ValueError:
            view.update(status="invalid_model_policy", reason="The maintenance route could not be resolved")
        async with self.sessions() as db:
            from sqlalchemy import func
            waiting, oldest = (await db.execute(select(func.count(), func.min(IaconWork.available_at)).where(
                IaconWork.user_id == owner, IaconWork.kind == "interpret", IaconWork.status == "pending"))).one()
            last = await db.scalar(select(func.max(IaconWork.updated_at)).where(
                IaconWork.user_id == owner, IaconWork.kind == "interpret", IaconWork.status == "done"))
        return {**view, "waiting_interpretation": waiting, "oldest_pending_at": oldest, "last_interpreted_at": last}

    async def _run(self, context, job):
        if job.kind == "refresh":
            await self.catalogue.refresh(context.user_id, job.payload["record_id"])
            return {"status": "refreshed"}
        if job.kind == "dream_cycle":
            return await self.dreamer.dream_user(
                context.user_id,
                timezone_name=getattr(context, "timezone", "UTC") or "UTC",
                use_llm=bool(job.payload.get("use_llm", True)),
                force=bool(job.payload.get("force", False)),
            )
        if job.kind == "dream_rebuild":
            return await self.dreamer.rebuild_narrative(
                context.user_id,
                job.payload["narrative_slug"],
                timezone_name=getattr(context, "timezone", "UTC") or "UTC",
                use_llm=bool(job.payload.get("use_llm", True)),
            )
        if job.kind == "library_index" and self.library_indexer:
            if job.payload.get("source_id") != self.library_indexer.source_id:
                raise ValueError("Library work belongs to another source")
            if job.payload.get("extractor_fingerprint") != self.library_indexer.fingerprint:
                return {"status": "superseded_extractor"}
            await self.library_indexer.index_revision(job.payload["document_id"], job.payload["revision_id"])
            return {"status": "indexed"}
        if job.kind == "library_embed" and self.library_indexer:
            indexer = self.library_indexer
            if job.payload.get("source_id") != indexer.source_id or job.user_id != indexer.owner_user_id:
                raise ValueError("Library work belongs to another source")
            if (indexer.embedder is None or job.payload.get("embedding_fingerprint") != indexer.embedder.fingerprint
                    or job.payload.get("extractor_fingerprint") != indexer.fingerprint):
                return {"status": "superseded_embedding"}
            await indexer.embed_revision(job.payload["document_id"], job.payload["revision_id"])
            return {"status": "embedded"}
        if job.kind == "review":
            # Proposals queued before the review gate was removed: the catalogue's
            # evidence, ownership and version checks are the gate now.
            command = Command.model_validate(job.payload["command"])
            if command.kind == "document":
                raise ValueError("Orion cannot rewrite native documents")
            applied = await self.catalogue.apply(context.user_id, command, actor="orion")
            await self._settle_observed(context.user_id, command)
            return applied
        if job.kind == "stale_items":
            return await self._close_stale(context, job)
        if job.kind not in {"interpret", "reconcile"}:
            raise ValueError("Unknown maintenance unit; no automatic retries")
        async with self.sessions() as db:
            source = await db.get(MemoryChange, job.payload["source_id"])
            if not source or source.user_id != context.user_id or source.revoked:
                raise ValueError("Source withdrawn")
            if await db.get(IaconSourceRetirement, (context.user_id, source.id)):
                raise ValueError("Source superseded")
        start, end = job.payload["start"], job.payload["end"]
        passage = source.content[start:end]
        if job.kind == "reconcile":
            open_states = await self.open_states(context.user_id)
        else:
            # A single message only needs the open items it could touch, not the whole list.
            open_states = await self.open_states(context.user_id, limit=INTERPRET_OPEN,
                                                 related_to=passage)
        if job.kind == "reconcile":
            data = {"source_id": source.id, "offset": start, "transcript": passage,
                    "day": source.provenance.get("day"), "open_states": open_states,
                    "timezone": context.timezone}
        else:
            binding = source.provenance.get("state_binding")
            if binding:
                bound = await self.catalogue.get(context.user_id, binding["id"])
                if bound["version"] != binding["version"]:
                    raise Conflict("Late Telegram reply requires review against the newer state")
                if bound["evidence_status"] != "active" or not bound["evidence_scope"]["eligible_for_context"]:
                    raise Conflict("Bound state evidence has been withdrawn")
                hints = [bound]
            else:
                hints = await self.catalogue.interpretation_context(context.user_id, passage, limit=8)
            data = {"source_id": source.id, "offset": start, "source_role": source.source_role,
                "source": passage,
                "prior_context_only": source.provenance.get("prior_context"),
                "state_binding": binding, "existing_records": hints, "open_states": open_states,
                "recorded_at": owner_iso(source.created_at, context.timezone), "timezone": context.timezone}
        _, maintenance = await self.budget.policy(context.user_id)
        policy = await self.model_policy.resolve(model=maintenance.model, user_id=context.user_id,
                                                 agent_id="orion", role="background")
        response = await self.budget.call(context, job.id, policy=policy,
            system=self.prompts(job.kind), messages=[{"role": "user", "content": json.dumps(data, ensure_ascii=False)}],
            max_tokens=8192 if job.kind == "reconcile" else 4096)
        if response.stop_reason != "end_turn":
            raise ValueError("Truncated response; no automatic repair loop")
        value = _parse_json_response("\n".join(b.text for b in response.content if b.type == "text"))
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            raise ValueError("Invalid interpretation contract")
        limit = 24 if job.kind == "reconcile" else 6
        applied, skipped = [], []
        for index, candidate in enumerate(value[:limit]):
            # One unusable proposal never costs the others: skip it and keep going.
            try:
                if not isinstance(candidate, dict):
                    raise ValueError("Proposal is not an object")
                _align_evidence_spans(candidate, source.id, source.content, start, end)
                await self._repair_target(context.user_id, candidate)
                command = Command.model_validate({**candidate, "command_id": f"orion:{job.id}:{index}"})
                if any(e.source_id != source.id or e.start < start or e.end > end for e in command.evidence):
                    raise ValueError("Evidence is outside this source slice")
                if command.kind == "document":
                    raise ValueError("Orion cannot rewrite native documents")
                record = await self.catalogue.apply(context.user_id, command, actor="orion")
                await self._settle_observed(context.user_id, command)
                applied.append({"id": record["id"], "kind": command.kind, "title": command.title,
                                "version": record["version"]})
            except (ValueError, KeyError, Conflict) as exc:
                skipped.append({"index": index, "reason": str(exc)[:200]})
        if skipped:
            logger.info("iacon_proposals_skipped", extra={"work_id": job.id, "skipped": skipped})
        async with self.sessions() as db, db.begin():
            await db.execute(update(MemoryChange).where(MemoryChange.id == source.id,
                MemoryChange.capture_offset == start).values(capture_offset=end,
                    outcome="iacon_pending" if end < len(source.content) else "iacon_interpreted"))
        return {"proposals": len(value), "applied": applied, "skipped": skipped}

    async def _repair_target(self, user_id, candidate):
        """Bind a proposal to the record it names at that record's current version.

        A record_id that names no record of this kind is dropped, so the
        proposal creates a new record instead of failing.
        """
        from app.models.iacon import IaconRecord
        from app.schemas.iacon import is_record_id
        record_id = candidate.get("record_id")
        row = None
        if record_id and is_record_id(str(record_id)):
            async with self.sessions() as db:
                row = await db.get(IaconRecord, record_id)
        if row and row.user_id == user_id and row.kind == candidate.get("kind") and row.status == "accepted":
            candidate["expected_version"] = row.version
        else:
            candidate["record_id"], candidate["expected_version"] = None, 0

    async def _settle_observed(self, user_id, command):
        """A canonical state write replaces the working-memory note of the same title."""
        if command.kind != "state":
            return
        slug = _state_key(command.title)
        if slug:
            async with write_session(self.sessions) as db:
                await db.execute(update(IaconWork).where(
                    IaconWork.user_id == user_id,
                    IaconWork.kind == "observed_state",
                    IaconWork.work_key == f"observed_state:{slug}",
                    IaconWork.status == "observed",
                ).values(status="done", updated_at=datetime.now(timezone.utc)))

    async def open_states(self, user_id, limit=250, related_to=None):
        """Open tracked items, newest first, so a write can close the right one.

        With related_to, items closest in meaning to that passage come first, and
        the rest of the limit is filled with the most recently touched items.
        """
        from app.models.iacon import IaconRecord
        open_items = select(IaconRecord).where(
            IaconRecord.user_id == user_id, IaconRecord.kind == "state",
            IaconRecord.status == "accepted",
            IaconRecord.payload["closed_on"].as_string().is_(None))
        related = []
        if related_to and related_to.strip():
            related = await self.catalogue.related_ids(user_id, related_to, limit=limit * 4)
        async with self.sessions() as db:
            matched = {r.id: r for r in (await db.execute(open_items.where(
                IaconRecord.id.in_(related)))).scalars()} if related else {}
            recent = (await db.execute(open_items.order_by(
                IaconRecord.updated_at.desc()).limit(limit))).scalars().all()
        chosen = {r.id: r for r in [*(matched[i] for i in related if i in matched), *recent]}
        rows = list(chosen.values())[:limit]
        return [{"record_id": r.id, "expected_version": r.version, "title": r.title,
                 "status": r.payload.get("status"), "summary": str(r.payload.get("summary", ""))[:220],
                 "starts_on": r.payload.get("starts_on"), "ends_on": r.payload.get("ends_on"),
                 "verified_on": r.payload.get("verified_on"), "updated_at": r.updated_at.isoformat(),
                 **({"ends_when": r.payload["ends_when"]} if r.payload.get("ends_when") else {})}
                for r in rows]
