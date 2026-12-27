"""Read authorized original messages by semantic relevance or explicit archive coordinates."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.models.client_compat import ClientSession, HiddenMessage
from app.models.coordination import AgentStep, Room, RoomEvent
from app.models.iacon import IaconSourceRetirement
from app.models.memory_serving import MemoryChange
from app.models.message import Message
from app.models.session import Session
from app.services.archive_semantic import PASSAGE_SIZE, message_text
from app.services.owner_time import owner_iso


async def search_archive(
    db, context, query, *, index=None, after=None, before=None, limit=6, cursor=None,
    continuity=False, reference_ids=(), deadline=None, peer_agent=None, since=None,
):
    """Rank text by vector similarity. Date ranges and reference IDs constrain scope."""
    query = query.strip()
    if not (query or after or before or reference_ids or since):
        return {"status": "needs_query", "detail": "Supply a topic or an owner-local date range."}
    if after and before and date.fromisoformat(after) > date.fromisoformat(before):
        return {"status": "invalid_date", "detail": "The date range is reversed."}

    agents = {context.agent_id}
    if context.coordination:
        agents.add(context.coordination.profiles.require(context.agent_id).stable_id)
    if context.agent_id == "speda":
        agents.add("warroom")
    if continuity and query:
        words = query.split()
        # The current persona is already a scope filter. On a direct address,
        # rank the remaining message without repeating that scope in the query.
        if len(words) > 1 and words[-1].strip("@,.:;!?()").casefold() in agents:
            query = " ".join(words[:-1])
    retired = select(IaconSourceRetirement.source_id).where(IaconSourceRetirement.user_id == context.user_id)
    # Two lookups, not one OR: each has an index, the OR reads every source.
    sources_of_messages = select(MemoryChange.message_id).where(
        MemoryChange.user_id == context.user_id, MemoryChange.message_id.is_not(None))
    withdrawn = sources_of_messages.where(MemoryChange.revoked.is_(True))
    superseded = sources_of_messages.where(MemoryChange.id.in_(retired))
    event_message_id = RoomEvent.payload["message_id"].as_integer()
    input_event = None
    if context.run_id:
        input_event = await db.scalar(select(RoomEvent).where(
            RoomEvent.run_id == context.run_id, RoomEvent.room_id == context.room_id,
            RoomEvent.kind.in_(("user_message", "automation_input")),
        ).order_by(RoomEvent.sequence).limit(1))
        if input_event is None or not isinstance(input_event.payload.get("message_id"), int):
            return {"status": "unavailable", "detail": "Original run input boundary is unavailable."}
    consult_messages = select(event_message_id).join(Room, Room.id == RoomEvent.room_id).where(
        Room.user_id == context.user_id, RoomEvent.kind == "consult_result", event_message_id.is_not(None),
    )

    query_scope = select(Message, Session).join(Session, Message.session_id == Session.id).outerjoin(ClientSession)
    query_scope = query_scope.where(
        Session.user_id == context.user_id,
        Message.role.in_(("user", "assistant")),
        ClientSession.hidden.is_(None) | ClientSession.hidden.is_(False),
        Message.id.not_in(select(HiddenMessage.message_id)),
        Message.id.not_in(withdrawn),
        Message.id.not_in(superseded),
        Message.id.not_in(consult_messages),
    )
    if continuity or context.run_id or context.project_id is not None:
        query_scope = query_scope.outerjoin(Room, Room.session_id == Session.id).where(
            Room.project_id == context.project_id,
        )
    if continuity:
        query_scope = query_scope.where(Session.id != context.session_id, Session.triggered_by == "user")
    if input_event is not None:
        query_scope = query_scope.where(Message.id < input_event.payload["message_id"])
    elif context.memory_source_id:
        source = await db.get(MemoryChange, context.memory_source_id)
        if source and source.user_id == context.user_id and source.message_id:
            query_scope = query_scope.where(Message.id < source.message_id)
    if cursor is not None:
        query_scope = query_scope.where(Message.id < cursor)
    if peer_agent and peer_agent not in agents:
        peer = await _authorized_peer(db, context, input_event, peer_agent)
        if peer is None:
            return {"status": "success", "coverage": "private_conversation_withheld", "results": []}
        agents = {peer.agent_id, peer.stable_id}
        membership = select(RoomEvent.room_id).where(RoomEvent.kind == "membership")
        query_scope = query_scope.where(Room.lead == peer.agent_id, func.json_array_length(Room.members) == 1,
            Room.members[0].as_string() == peer.agent_id, Room.id.not_in(membership))
    query_scope = query_scope.where(Session.agent_id.in_(agents))
    local_zone = ZoneInfo(context.timezone)
    for value, lower in ((after, True), (before, False)):
        if value:
            day = date.fromisoformat(value) + timedelta(days=0 if lower else 1)
            bound = datetime.combine(day, time.min, local_zone).astimezone(timezone.utc)
            query_scope = query_scope.where(Message.created_at >= bound if lower else Message.created_at < bound)

    if since is not None:
        query_scope = query_scope.where(Message.created_at >= since.astimezone(timezone.utc).replace(tzinfo=None))
    semantic = bool(query and not reference_ids)
    if semantic:
        from app.config import settings
        minimum = (settings.memory_continuity_semantic_threshold if continuity
                   else settings.memory_archive_semantic_threshold)
        ranking = await index.rank(db, context.user_id, query_scope, query, limit=limit * 3, deadline=deadline,
                                   min_similarity=minimum) if index else None
        if ranking is None:
            return {"status": "unavailable", "coverage": "semantic_unavailable", "results": []}
        spans, pending = ranking
        if not spans and continuity:
            # A brief follow-up can omit its subject. Use the recent owner's
            # own words as query context and rank again in the same scope.
            now = datetime.fromisoformat(context.prompt_datetime) if context.prompt_datetime else datetime.now(timezone.utc)
            if now.tzinfo is None:
                now = now.replace(tzinfo=local_zone)
            latest = await db.scalar(query_scope.with_only_columns(Message.content).where(
                Message.role == "user", Message.created_at >= now.astimezone(timezone.utc) - timedelta(days=3),
            ).order_by(Message.id.desc()).limit(1))
            anchor = message_text(latest).strip()
            if anchor:
                expanded = await index.rank(db, context.user_id, query_scope, f"{query}\n{anchor[:1000]}",
                                            limit=limit * 3, deadline=deadline, min_similarity=minimum)
                if expanded is not None:
                    spans, pending = expanded
        rows = (await db.execute(query_scope.where(Message.id.in_(spans)))).all() if spans else []
        by_id = {message.id: (message, session) for message, session in rows}
        ordered_rows = [by_id[identity] for identity in spans if identity in by_id]
    elif reference_ids:
        refs = {message_id: (start, length) for message_id, start, length in reference_ids[:max(4, limit)]}
        rows = (await db.execute(query_scope.where(Message.id.in_(refs)))).all()
        by_id = {message.id: (message, session) for message, session in rows}
        ordered_rows = [by_id[identity] for identity in refs if identity in by_id]
    else:
        ordered_rows = (await db.execute(query_scope.order_by(Message.id.desc()).limit(limit * 3 + 1))).all()

    ids = [message.id for message, _ in ordered_rows]
    sources = {}
    for message_id, source_id in await db.execute(select(MemoryChange.message_id, MemoryChange.id).where(
        MemoryChange.user_id == context.user_id, MemoryChange.message_id.in_(ids),
    ).order_by(MemoryChange.id)):
        sources.setdefault(message_id, source_id)
    origins = dict((await db.execute(select(event_message_id, RoomEvent.kind).join(Room, Room.id == RoomEvent.room_id)
        .where(Room.user_id == context.user_id, event_message_id.in_(ids),
               RoomEvent.kind.in_(("user_message", "automation_input"))))).all())
    speaker_steps = {block["step_id"] for message, _ in ordered_rows for block in _blocks(message)
                     if block.get("type") == "_speaker" and isinstance(block.get("step_id"), str)}
    private_steps = set(await db.scalars(select(AgentStep.id).where(
        AgentStep.id.in_(speaker_steps), AgentStep.mode == "consult",
    ))) if speaker_steps else set()

    results = []
    for message, session in ordered_rows:
        blocks = _blocks(message)
        speaker = next((block for block in blocks if block.get("type") == "_speaker"), {})
        if speaker.get("step_id") in private_steps or ((continuity or peer_agent) and speaker and speaker.get("agent_id") not in agents):
            continue
        automated = origins.get(message.id) == "automation_input" or any(
            block.get("type") == "_speda_meta" and isinstance(block.get("trigger"), dict)
            and block["trigger"].get("source") == "n8n" for block in blocks
        )
        if continuity and automated:
            continue
        text = message_text(message.content)
        start, length = refs[message.id] if reference_ids else (spans.get(message.id, 0) if semantic else 0, PASSAGE_SIZE)
        excerpt = text[start:start + length]
        if not excerpt.strip():
            continue
        if automated:
            attribution = "automated_input_not_owner_assertion"
        elif message.role == "assistant":
            attribution = "assistant_statement_not_owner_assertion"
        elif origins.get(message.id) == "user_message" or session.triggered_by == "user":
            attribution = "owner_statement"
        else:
            attribution = "unknown_origin_not_owner_assertion"
        results.append({
            "message_id": message.id, "reference": f"message:{message.id}", "source_id": sources.get(message.id),
            "session_id": session.id, "session_title": session.title, "agent_id": speaker.get("agent_id") or session.agent_id,
            "role": message.role, "attribution": attribution, "recorded_at": owner_iso(message.created_at, context.timezone),
            "text": excerpt, "offset_in_plain_text": start, "partial_message": start > 0 or start + len(excerpt) < len(text),
        })
        if len(results) > limit:
            break

    if semantic:
        return {"status": "partial" if pending else "success", "coverage": "index_pending" if pending else "semantic",
                "results": results[:limit], "has_more": False, "next_before_message_id": None}
    more = not reference_ids and len(results) > limit
    results = results[:limit]
    return {"status": "partial" if more else "success", "coverage": "authorized_archive", "results": results,
            "has_more": more, "next_before_message_id": results[-1]["message_id"] if more else None}


def _blocks(message):
    if not isinstance(message.content, list):
        return []
    return [block for block in message.content if isinstance(block, dict)]


async def _authorized_peer(db, context, input_event, requested):
    if (input_event is None or input_event.kind != "user_message" or input_event.speaker != "owner"
            or context.project_id is not None or context.parent_step_id or context.task_role != "interactive"
            or context.triggered_by != "user" or context.coordination is None):
        return None
    room = await db.get(Room, context.room_id)
    if not room or room.user_id != context.user_id or room.lead != context.agent_id or room.members != [context.agent_id]:
        return None
    try:
        peer = context.coordination.profiles.require(requested)
    except (KeyError, ValueError):
        return None
    text = str(input_event.payload.get("text") or "").casefold()
    named = "".join(character if character.isalnum() or character == "_" else " " for character in text).split()
    if not {requested.casefold(), peer.agent_id.casefold(), peer.stable_id.casefold()}.intersection(named):
        return None
    return peer
