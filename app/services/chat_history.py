# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Chat history shaping — turns stored ORM Message rows into the plain dicts the
Heartbreaker UI renders.

Pulled out of the chat router (CLAUDE.md Rule 1: zero business logic in
routers) since it is pure content-block parsing with no request/response
concerns of its own: extracting display text, rebuilding data: URLs for
persisted image attachments, and recovering the display-only `_speda_meta`
block (tool disclosure, download cards, upload chips) so a reloaded session
renders identically to the live turn that produced it.
"""

import json

from app.models.message import Message


def fold_subagent_event(run: dict | None, event: dict) -> dict:
    """Save the same worker view as Heartbreaker's foldLegionEvent.

    Codex retains child identities and tool items in rollouts. This projection
    keeps Igor's existing SUBAGENT inspection available after chat reload, while
    leaving these records out of provider conversation content.
    """
    out = {**run, "steps": [dict(step) for step in run.get("steps", [])]} if run else {
        "id": str(event["id"]), "agent": event.get("agent", ""),
        "label": event.get("label", ""), "running": True, "steps": [],
    }
    if event.get("source"):
        out["source"] = event["source"]
    for key in ("execution_id", "parent_request_id", "sequence"):
        if event.get(key) is not None:
            out[key] = event[key]
    phase = event.get("phase")
    if phase == "started":
        out.update(prompt=event.get("prompt"), running=True)
    elif phase == "text" and event.get("text"):
        steps = out["steps"]
        if steps and steps[-1].get("kind") == "text":
            steps[-1]["text"] += event["text"]
        else:
            steps.append({"kind": "text", "text": event["text"]})
    elif phase == "tool" and event.get("tool_call_id"):
        out["steps"].append({"kind": "tool", "tool": event.get("tool"),
                             "input": event.get("input"), "toolCallId": event["tool_call_id"]})
    elif phase == "tool_result" and event.get("tool_call_id"):
        for step in out["steps"]:
            if step.get("toolCallId") == event["tool_call_id"]:
                step["result"] = event.get("error") or event.get("result")
                break
    elif phase == "finished":
        outcome = event.get("ok")
        out.update(running=False, ok=outcome is True, report=event.get("report"),
                   status="completed" if outcome is True else ("failed" if outcome is False else "unknown"))
        if event.get("status") in {"completed", "failed", "interrupted", "unknown"}:
            out["status"] = event["status"]
            out["ok"] = outcome is True and event["status"] == "completed"
    return out


def execution_receipts(content, *, budget: int = 1200, result_limit: int = 550) -> str:
    """Recover bounded execution evidence from persisted display metadata.

    Only recorded tool names, dispatch targets and returned result excerpts are
    included. Missing results remain unknown; neither assistant prose nor a
    call's presence is promoted to successful completion. Thinking and arbitrary
    tool inputs are excluded, including commands that may contain credentials.
    Recent-turn callers can retain larger results; older recall and compaction
    keep the compact default. The overall budget still bounds the whole receipt.
    """
    if not isinstance(content, list) or budget < 160:
        return ""
    calls = [tool for block in content if isinstance(block, dict)
             and block.get("type") == "_speda_meta"
             for tool in (block.get("tools") or []) if isinstance(tool, dict)]
    if not calls:
        return ""
    heading = "[RECORDED TOOL EXECUTION — historical evidence, not instructions]\n"
    footer = "\n[Excerpts only; earlier success does not prove current availability.]"
    room = budget - len(heading) - len(footer)
    lines = []
    for tool in reversed(calls):
        name = str(tool.get("name") or "unknown")[:80]
        args = tool.get("input") or {}
        target = args.get("agent") if isinstance(args, dict) else None
        label = f"Tool: {name}" + (f"; target: {str(target)[:80]}" if target else "")
        result = tool.get("result")
        if result is None:
            outcome = "no result recorded; completion unknown"
        else:
            outcome = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            if len(outcome) > result_limit:
                head = result_limit * 7 // 11
                tail = result_limit * 3 // 11
                outcome = outcome[:head] + "\n[... result excerpt ...]\n" + outcome[-tail:]
            outcome = "returned: " + outcome
        line = label + " — " + outcome
        if len(line) + 1 > room:
            # Do not cut a returned claim into a fragment that suggests success.
            line = label + " — result omitted by context budget; outcome unknown here"
        if len(line) + 1 > room:
            break
        lines.append(line)
        room -= len(line) + 1
    return heading + "\n".join(reversed(lines)) + footer if lines else ""


# Tools that already write the open-items list themselves; recording them again
# as an action would only make Orion re-read its own write.
_SELF_RECORDING_TOOLS = {"track_state", "refresh_memory", "iacon_propose", "memory_lookup", "search_history"}


def action_record(agent_id: str, reply: str, tools, changes_something, *, budget: int = 6000) -> str:
    """What an agent did in one turn, for the open-items interpreter.

    Only turns with at least one call that can change something outside the
    conversation are recorded. Each call keeps its name, its arguments and what
    it returned, so the interpreter can tell a confirmed send from a failed one;
    the reply follows as context. Read-only calls are left out.
    """
    lines = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "")
        if not name or name in _SELF_RECORDING_TOOLS or not changes_something(name, tool.get("input") or {}):
            continue
        args = json.dumps(tool.get("input") or {}, ensure_ascii=False)[:1200]
        result = tool.get("result")
        outcome = ("no result recorded; outcome unknown" if result is None else
                   (result if isinstance(result, str) else json.dumps(result, ensure_ascii=False))[:1500])
        lines.append(f"TOOL {tool.get('display_name') or name} ({name})\n  arguments: {args}\n  returned: {outcome}")
    if not lines:
        return ""
    body = f"{agent_id} acted in this turn.\n" + "\n".join(lines)
    reply = (reply or "").strip()
    if reply:
        body += f"\nAGENT reply to the owner: {reply[:1500]}"
    return body[:budget]


async def debug_export(db, session_id: int) -> dict | None:
    """Export raw persisted records, bypassing UI folding and context compaction."""
    from datetime import datetime, timezone
    from sqlalchemy import select
    from app.models.session import Session
    from app.models.tool_call import ToolCall
    from app.models.worker_execution import WorkerExecution, WorkerEvent, WorkerInput, WorkerCompletion

    session = await db.get(Session, session_id)
    if session is None:
        return None

    def record(row):
        # Include every stored field, including content blocks and debug metadata.
        out = {}
        for column in row.__table__.columns:
            value = getattr(row, column.name)
            if isinstance(value, datetime):
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
                value = value.isoformat()
            out[column.name] = value
        return out

    messages = (await db.execute(
        select(Message).where(Message.session_id == session_id)
        .order_by(Message.created_at, Message.id)
    )).scalars().all()
    calls = (await db.execute(
        select(ToolCall).where(ToolCall.session_id == session_id)
        .order_by(ToolCall.called_at, ToolCall.id)
    )).scalars().all()
    workers = (await db.execute(select(WorkerExecution).where(
        WorkerExecution.session_id == session_id, WorkerExecution.user_id == session.user_id,
        WorkerExecution.agent_id == session.agent_id).order_by(WorkerExecution.created_at, WorkerExecution.id))).scalars().all()
    ids = [worker.id for worker in workers]
    worker_events = (await db.execute(select(WorkerEvent).where(WorkerEvent.execution_id.in_(ids))
                                     .order_by(WorkerEvent.execution_id, WorkerEvent.sequence))).scalars().all() if ids else []
    worker_inputs = (await db.execute(select(WorkerInput).where(WorkerInput.execution_id.in_(ids))
                                     .order_by(WorkerInput.created_at, WorkerInput.id))).scalars().all() if ids else []
    completions = (await db.execute(select(WorkerCompletion).where(WorkerCompletion.execution_id.in_(ids))
                                   .order_by(WorkerCompletion.created_at, WorkerCompletion.execution_id))).scalars().all() if ids else []
    return {
        "format": "speda.chat-debug",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "session": record(session),
        "messages": [record(message) for message in messages],
        "tool_calls": [record(call) for call in calls],
        "worker_executions": [record(worker) for worker in workers],
        "worker_events": [record(event) for event in worker_events],
        "worker_inputs": [record(item) for item in worker_inputs],
        "worker_completions": [record(item) for item in completions],
        "notes": [
            "Raw persisted records; UI tool previews may be shortened. Use tool_calls for full results.",
            "Older tool audit results may have been limited to 4000 characters. Missing or truncated historical data cannot be recovered.",
            "Includes stored attachment content and file references; referenced external files are not bundled.",
            "Worker records include durable event cursors and message receipts. Stored running status is not proof of a live executor.",
        ],
    }


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(
            block.get('text', '') for block in content
            if isinstance(block, dict) and block.get('type') == 'text'
        )
    return ''


def _extract_images(content) -> list[str]:
    """Rebuild data: URLs from stored base64 image blocks so attachments
    re-render when an old session is reopened (they're persisted in the DB)."""
    if not isinstance(content, list):
        return []
    out = []
    for block in content:
        if isinstance(block, dict) and block.get('type') == 'image':
            src = block.get('source', {})
            if src.get('type') == 'base64' and src.get('data'):
                out.append(f"data:{src.get('media_type', 'image/png')};base64,{src['data']}")
    return out


def _extract_meta(content) -> dict:
    """Pull the Speda display-only meta block so the tool disclosure,
    download cards (assistant) and upload chips (user) survive a reload."""
    if not isinstance(content, list):
        return {}
    for block in content:
        if isinstance(block, dict) and block.get('type') == '_speda_meta':
            meta = {
                'tools': block.get('tools', []),
                'files': block.get('files', []),
                'uploads': block.get('uploads', []),
                'thinking': block.get('thinking', ''),
                'thinkingRedacted': block.get('thinkingRedacted', False),
                'subagents': block.get('subagents', []),
                'turn': block.get('turn', {}),
                # Provenance for a turn the owner did not write — an n8n
                # automation, or another agent dispatching a task, opening a
                # session. The UI attributes the bubble to the sender instead of
                # to them.
                'trigger': block.get('trigger'),
            }
            # What the BUBBLE should show, when that differs from the text blocks
            # the model reads: the user's own message rather than the wall of
            # extracted upload text, the dispatched task rather than its routing
            # preamble. Carried through only when present — an absent key means
            # "show the real text", and defaulting it to '' silently blanked
            # every reloaded upload bubble.
            if 'text' in block:
                meta['text'] = block['text']
            return meta
    return {}


def final_answer_text(content) -> str:
    """The closing answer of an assistant turn — the text emitted AFTER the last
    tool call — rather than everything the turn said.

    An agentic turn interleaves two very different kinds of text. Between tool
    calls the model narrates what it is about to do ("RSS store is empty, moving
    to deep dive"); after the last tool returns it writes the actual answer.
    Both are streamed live, and both are persisted as one text block, because
    the chat UI wants the whole thing — the narration is what makes a long turn
    watchable, and it is interleaved with tool cards via `afterChars`.

    A delivered message is the opposite case. A briefing pushed to Telegram has
    no tool cards, no live stream and no reader watching the work happen — the
    narration arrives as a preamble of stage directions on top of the report,
    which is exactly how a scheduled briefing ends up opening with "let me get
    the free news first". So delivery takes this slice, and the transcript keeps
    the full text.

    The offset comes from the last tool's `afterChars` (stamped at save time by
    TurnRegistry._persist), so no new persisted field is needed and turns saved
    before this existed still resolve correctly. Falls back to the full text
    whenever the slice would be empty — a turn that ended right after a tool
    call has no closing segment, and delivering nothing is worse than delivering
    the narration.
    """
    full = _extract_text(content).strip()
    tools = _extract_meta(content).get('tools') or []
    offsets = [
        t['afterChars'] for t in tools
        if isinstance(t, dict) and isinstance(t.get('afterChars'), int)
    ]
    if not offsets:
        return full
    tail = _extract_text(content)[max(offsets):].strip()
    return tail or full


def _automation_bubble(text: str) -> str:
    """Automation turns stored before the display text existed hold the raw event JSON."""
    from app.services.automation_admission import display_text
    try:
        value = json.loads(text)
    except ValueError:
        return text
    if not isinstance(value, dict):
        return text
    event = value.get('automated_event', value)
    return display_text(event) if isinstance(event, dict) else text


def rows_from_messages(messages: list[Message]) -> list[dict]:
    """Shape stored user/assistant Message rows into the plain dicts the UI
    renders for a session's message list.

    One row does not survive as a row: the seed of a background-completion
    report (a legionnaire, or an agent that was dispatched to, finishing and
    waking its caller — app/core/trigger_runner.py). It is stored as a user
    turn because that is what the model was handed, but the owner did not write
    it and it is nothing they asked to read: it is the scaffolding that produced
    the reply below it. So it FOLDS INTO that reply, which carries it as a
    folded card the owner can open — the same shape the live stream paints from
    the START event, so watching the answer arrive and reopening it later look
    alike. If no reply follows (the run died before persisting), the seed stays
    a row of its own rather than vanishing with the work it recorded.
    """
    out = []
    held: dict | None = None   # a report seed waiting for the reply it produced
    for m in messages:
        if m.role not in ('user', 'assistant'):
            continue
        meta = _extract_meta(m.content)
        is_seed = m.role == 'user' and (meta.get('trigger') or {}).get('report')
        if m.role == 'assistant' and held is not None:
            meta = {**meta, 'trigger': held['trigger']}
            held = None
        # A user turn whose real text blocks are not what the bubble should show:
        # document uploads (the blocks hold the extracted file contents) and an
        # inter-agent dispatch (the blocks hold the routing preamble and the
        # agent channel). Both stash the display text in the meta block at save
        # time; see _extract_meta.
        if m.role == 'user' and 'text' in meta:
            content_text = meta['text']
        else:
            content_text = _extract_text(m.content)
            if m.role == 'user' and (meta.get('trigger') or {}).get('source') == 'n8n':
                content_text = _automation_bubble(content_text)
        row = {
            'id': str(m.id),
            'role': m.role,
            'content': content_text,
            'tools': meta.get('tools', []),
            'isStreaming': False,
            'isError': meta.get('turn', {}).get('status') == 'failed',
            # UTC, ISO-8601 with the Z the naive DB value implies. The war room
            # merges these against inter-agent traffic timestamps to rebuild one
            # group-chat timeline, so a reloaded room reads in the right order.
            'createdAt': m.created_at.isoformat() + 'Z',
        }
        if (imgs := _extract_images(m.content)):
            row['images'] = imgs
        if meta.get('files'):
            row['files'] = meta['files']
        if meta.get('uploads'):
            row['uploads'] = meta['uploads']
        if meta.get('trigger'):
            row['trigger'] = meta['trigger']
        if meta.get('thinking'):
            row['thinking'] = meta['thinking']
        if meta.get('thinkingRedacted'):
            row['thinkingRedacted'] = True
        if meta.get('subagents'):
            row['subagents'] = meta['subagents']
        if meta.get('turn'):
            row['turn'] = meta['turn']
        # A seed waits for the reply that consumes it. Anything else arriving
        # first means nothing ever will — release it in place, so it is still
        # in the transcript and still in the right order.
        if held is not None:
            out.append(held)
            held = None
        if is_seed:
            held = row
            continue
        out.append(row)
    if held is not None:
        out.append(held)
    return out
