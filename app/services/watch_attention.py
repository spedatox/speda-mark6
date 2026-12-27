"""Interpret a proposal from a scoped mail watch before committing a delivery."""
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.automation import AttentionItem, Automation
from app.services.coordination_budget import digest, insert_for
from app.services.open_loops import THREAD_TAG


logger = logging.getLogger(__name__)


_BARE_ITEM = re.compile(r'(?<=[\[,])(\s*)([A-Za-z0-9_][A-Za-z0-9_.:\-]*)(?=\s*[,\]])')


def _quote_bare_array_items(fragment):
    """Quote unquoted identifier tokens that stand alone as array items. JSON literals and
    plain numbers are valid and left as they are."""
    def quote(match):
        token = match.group(2)
        if token in {"true", "false", "null"}:
            return match.group(0)
        try:
            float(token)
            return match.group(0)
        except ValueError:
            return f'{match.group(1)}"{token}"'
    return _BARE_ITEM.sub(quote, fragment)


def final_split(text):
    """(reply, decision): the last JSON object carrying a disposition, and the owner-facing reply
    written before it. The prompt asks the agent to *end* with the object, so reasoning or a code
    fence may precede it."""
    text = str(text or "")
    decoder = json.JSONDecoder()
    position = text.rfind("{")
    while position >= 0:
        try:
            value, _ = decoder.raw_decode(text, position)
        except ValueError:
            # Models sometimes leave a message id unquoted ("source_ids":[1a27b2...]); that slip
            # must not drop a real alert. Only the syntax is repaired, never the meaning.
            try:
                value, _ = decoder.raw_decode(_quote_bare_array_items(text[position:]))
            except ValueError:
                value = None
        if isinstance(value, dict) and "disposition" in value:
            reply = re.sub(r"```[A-Za-z]*\s*$", "", text[:position].rstrip()).strip()
            return reply, value
        position = text.rfind("{", 0, position)
    return "", None


def final_object(text):
    return final_split(text)[1]


def is_attention_watch(payload):
    return (payload.get("type") == "mail_watch" and payload.get("attention_only") is True
            and payload.get("mail_calendar_create") is False and bool(payload.get("automation_key")))


async def delivery_block(db, owner, trigger, admitted, *, now=None):
    now = now or datetime.now(timezone.utc)
    watch = await db.scalar(select(Automation).where(Automation.user_id == owner,
        Automation.public_key == trigger["automation_key"]).with_for_update())
    if (not watch or watch.deleted_at or not watch.desired_active or not watch.active
            or watch.content_version != trigger.get("automation_revision") or not watch.spec.get("attention_only")):
        return "watch_changed"
    expiry = watch.spec.get("expires_at")
    if expiry and datetime.fromisoformat(expiry) <= now:
        return "expired"
    snooze = watch.spec.get("attention_snoozed_until")
    if snooze and datetime.fromisoformat(snooze) > now:
        return "snoozed"
    if admitted.tzinfo is None:
        admitted = admitted.replace(tzinfo=timezone.utc)
    if now - admitted > timedelta(minutes=10):
        return "expired"
    hour = now.astimezone(ZoneInfo(watch.timezone)).hour
    lower, upper = watch.spec.get("attention_quiet", [0, 0])
    quiet = lower <= hour < upper if lower <= upper else hour >= lower or hour < upper
    return "quiet_hours" if quiet else None


async def disposition(db, run, proposal, *, now=None, agent=None):
    block = await delivery_block(db, run.user_id, run.policy["trigger_payload"], run.created_at, now=now)
    if block:
        return "", block
    reply, candidate = final_split(proposal)
    if candidate is None:
        # The proposal is written from the owner's mail: log its shape, never its text.
        logger.warning("attention_invalid_disposition", extra={"run_id": getattr(run, "id", None),
                                                               "length": len(str(proposal or "")),
                                                               "has_object": "{" in str(proposal or "")})
        return "", "invalid_disposition"
    if candidate.get("disposition") == "silent":
        return "", "silent"
    notice = candidate.get("notice")
    kind = candidate.get("disposition")
    if kind not in {"notify", "ask", "digest"} or not isinstance(notice, str) or not notice.strip():
        return "", "invalid_disposition"
    trigger = run.policy["trigger_payload"]
    data = trigger.get("event_data", {})
    observed = {m.get("id") for m in data.get("messages", []) if isinstance(m, dict)}
    sources = candidate.get("source_ids", [])
    sources = list(dict.fromkeys(s for s in sources if isinstance(s, str) and s in observed))         if isinstance(sources, list) else []
    if not sources and observed:
        # The agent often cites mail it found itself while checking history. That is evidence,
        # not a reason to drop an alert the batch triggered: attribute it to the batch instead.
        sources = sorted(s for s in observed if isinstance(s, str) and s)
    sources = sources[:16]
    if not sources and kind != "notify":
        return "", "missing_sources"
    if trigger.get("attention_shadow") is True:
        return "", {"ask": "would_ask", "digest": "would_digest", "notify": "would_notify"}[kind]
    notice = notice.strip()[:700]
    if sources:
        watch = await db.scalar(select(Automation).where(Automation.public_key == trigger["automation_key"],
                                                          Automation.user_id == run.user_id))
        key = digest([watch.agent_id, watch.connection_binding, sorted(set(sources))])
        stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(tzinfo=None)
        inserted = await db.execute(insert_for(db, AttentionItem).values(
            user_id=run.user_id, key=key, watch_id=watch.id, revision=watch.content_version,
            # A stored item may be folded into a later briefing; keep it free of the thread tag.
            # The agent that asked hears the answer; briefing notes stay with the watch's own agent.
            agent_id=agent if agent and kind == "ask" else watch.agent_id, state=kind, text=THREAD_TAG.sub("", notice), expires_at=stamp + timedelta(days=2),
            created_at=stamp).on_conflict_do_nothing())
        if not inserted.rowcount:
            return "", "duplicate"
    if kind == "digest":
        return "", kind
    # The owner reads the reply the agent wrote in its own voice, from memory and context.
    # The notice is the one-line record kept for briefings; it is the message only when
    # the agent wrote nothing else.
    message = reply[:4000].strip() if reply else ""
    tag = THREAD_TAG.match(notice)
    if message and tag and not THREAD_TAG.match(message):
        message = tag.group(0) + message
    return (message or notice), kind


async def active_items(db, owner, agent, state, cutoff, *, lock=False):
    stmt = (select(AttentionItem).join(Automation, Automation.id == AttentionItem.watch_id)
            .where(AttentionItem.user_id == owner, AttentionItem.agent_id == agent,
                   AttentionItem.state == state, AttentionItem.created_at <= cutoff,
                   AttentionItem.expires_at > datetime.utcnow(), Automation.active.is_(True),
                   Automation.desired_active.is_(True), Automation.deleted_at.is_(None),
                   Automation.content_version == AttentionItem.revision)
            .order_by(AttentionItem.created_at.desc()).limit(4))
    if lock:
        stmt = stmt.with_for_update(skip_locked=True)
    # A saved definition can expire or be snoozed without changing an item.
    rows = list(await db.scalars(stmt))
    eligible = []
    now = datetime.now(timezone.utc)
    for item in rows:
        watch = await db.get(Automation, item.watch_id)
        expiry = watch.spec.get("expires_at")
        snooze = watch.spec.get("attention_snoozed_until")
        if (expiry and datetime.fromisoformat(expiry) <= now) or (snooze and datetime.fromisoformat(snooze) > now):
            continue
        eligible.append(item)
    return eligible
