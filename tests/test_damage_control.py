import asyncio
import json
import logging
import time
from contextlib import aclosing, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.core.orchestrator import AgentOrchestrator
from app.models.delivery import TelegramLink, TelegramOwner
from app.schemas.llm import Block, LLMMessage, ProviderError
from app.schemas.sse import SSEEvent, SSEEventType
from app.services.damage_control import DamageControl, IncidentJournal
from app.services.llm_client import LLMClient
from app.skills.damage_control import ReportIncidentSkill


async def test_automatic_terminal_capture_and_agent_report(tmp_path, memory):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    orchestrator = AgentOrchestrator(None, None, None)
    orchestrator.incidents = protocol
    context = memory.context(agent_id="ultron")

    async def stream(context):
        yield SSEEvent(type=SSEEventType.START, data={}, request_id=context.request_id, session_id=0)
        raise ProviderError("interrupted", "secret=not-in-the-incident")

    orchestrator._run = stream
    events = [event async for event in orchestrator.run(context)]
    # The owner gets a readable answer; the error travels with it.
    assert events[-1].type == SSEEventType.DONE and events[-1].data["error"]["code"] == "interrupted"
    terminal = protocol.journal.next()
    assert "secret" not in terminal["facts"]
    facts = json.loads(terminal["facts"])
    assert (facts["agent"], facts["code"], facts["ended_turn"]) == ("ultron", "interrupted", True)
    assert facts["diagnostic_message"] == "[redacted]" and facts["started_at"]
    protocol.journal.transition(terminal["id"], "pending", "sent")

    async with aclosing(orchestrator.run(context)) as events:
        assert (await anext(events)).type == SSEEventType.START
    assert protocol.journal.next() is None  # a stopped turn is not a fault

    result = await ReportIncidentSkill(protocol).execute(
        {"kind": "inconsistent_state", "impact": "blocked"}, context)
    assert protocol.journal.next()["id"] in result
    assert json.loads(protocol.journal.next()["facts"])["impact"] == "blocked"


async def test_journal_recovers_stopped_execution_and_never_resends_uncertain_send(tmp_path, memory):
    path = tmp_path / "incidents.sqlite3"
    protocol = DamageControl(path)
    active = protocol.begin(memory.context(agent_id="ratchet"))
    sending = protocol.capture({"event": "send_already_started"})
    protocol.journal.transition(sending, "pending", "sending")
    recovered = DamageControl(path)
    recovered.journal.recover()
    row = recovered.journal.next()
    assert row["id"] == active
    assert json.loads(row["facts"])["event"] == "backend_stopped_with_active_execution"
    with recovered.journal.connect() as db:
        assert db.execute("SELECT status FROM incidents WHERE id=?", (sending,)).fetchone()[0] == "unknown"


async def test_analysis_and_verified_owner_delivery(tmp_path, memory, monkeypatch):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    async with memory.sessions() as db, db.begin():
        db.add(TelegramOwner(user_id=1, sender_id=99))
        db.add(TelegramLink(user_id=1, agent_id="speda", chat_id=99))
    telegram = AsyncMock(return_value={"message_id": 321})
    deliveries = SimpleNamespace(sessions=memory.sessions, config=SimpleNamespace(telegram_owner_id=99),
                                 telegram=telegram, token=lambda _: "test")
    monkeypatch.setattr("app.services.damage_control.render_report",
                        lambda facts, analysis: b"%PDF-1.7 " + analysis.encode())
    calls = []

    @asynccontextmanager
    async def stream_message(*, model, system, messages, role, tools, max_tokens, usage):
        assert usage == {"purpose": "incident_report"}
        calls.append((model, role, tools, json.loads(messages[0]["content"])))
        message = LLMMessage([Block(type="text", text="Verified synthetic assessment.")], "end_turn")
        yield SimpleNamespace(get_final_message=AsyncMock(return_value=message))

    client = object.__new__(LLMClient)
    client.stream_message = stream_message
    analyse = AgentOrchestrator(None, client, None).analyse_incident
    identity = protocol.capture({"event": "test_event"})
    task = asyncio.create_task(protocol.run(analyse, deliveries))
    try:
        async with asyncio.timeout(3):
            while not telegram.called:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    model, role, tools, facts = calls[0]
    assert (model, role, tools, facts["event"]) == (None, "background", [], "test_event")
    assert telegram.await_args.args[2]["chat_id"] == 99
    assert telegram.await_args.kwargs["files"]["document"] == (
        f"damage-control-{identity}.pdf", b"%PDF-1.7 Verified synthetic assessment.", "application/pdf")
    with protocol.journal.connect() as db:
        assert tuple(db.execute("SELECT status, telegram_message_id FROM incidents").fetchone()) == ("sent", 321)


async def test_docker_replay_and_secret_bearing_log(tmp_path):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    protocol.journal.docker_cursor()
    event = {"Action": "die", "timeNano": time.time_ns(),
             "Actor": {"ID": "test", "Attributes": {"name": "speda-postgres", "exitCode": "137"}}}
    protocol.observe_container(event)
    protocol.observe_container(event)
    protocol.handle(logging.LogRecord("app.service", logging.ERROR, __file__, 1,
                                      "request contained token=%s", ("secret-value",), None))
    with protocol.journal.connect() as db:
        facts = [json.loads(row[0]) for row in db.execute("SELECT facts FROM incidents ORDER BY timestamp")]
    assert [f["event"] for f in facts] == ["service_unexpected_exit", "runtime_log"]
    assert "secret-value" not in json.dumps(facts)


async def test_disposable_release_cleanup_is_excluded_but_oom_is_reported(tmp_path):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    protocol.journal.docker_cursor()
    stamp = time.time_ns()
    service = "speda-pg-restore-123456789012"
    for sequence, (action, attributes) in enumerate((
        ("kill", {"signal": "9"}), ("die", {"exitCode": "137"}), ("oom", {}),
    )):
        protocol.observe_container({"Action": action, "timeNano": stamp + sequence,
                                    "Actor": {"ID": "fixture", "Attributes": {"name": service, **attributes}}})
    with protocol.journal.connect() as db:
        facts = [json.loads(row[0]) for row in db.execute("SELECT facts FROM incidents")]
    assert [item["event"] for item in facts] == ["service_out_of_memory"]


def test_diagnostic_details_keep_only_bounded_evidence():
    from app.services.incident_details import clean_message, log_details
    from app.services.damage_control import tool_error_details

    assert log_details("news_feed_failed", {
        "outlet": "Example", "url": "https://user:password@feed.test/news?token=secret",
        "error": "Client error '429 Too Many Requests'", "payload": "private",
    }) == {"outlet": "Example", "feed_host": "feed.test", "http_status": 429}
    assert clean_message("Bearer private-value at https://user:pw@api.test/x?secret=x") == "[redacted] at api.test"
    assert tool_error_details('{"status":"failed","detail":"Search exceeded deadline"}') == {
        "tool_status": "failed", "diagnostic_message": "Search exceeded deadline",
    }


async def test_journal_files_faults_and_leaves_warnings_and_refusals_in_the_log(tmp_path, memory):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    orchestrator = AgentOrchestrator(None, None, None)
    orchestrator.incidents = protocol
    context = memory.context(agent_id="speda")

    def record(level, **extra):
        entry = logging.LogRecord("app.news.collector", level, __file__, 1, "news_feed_failed", (), None)
        entry.__dict__.update(extra)
        protocol.handle(entry)

    record(logging.WARNING)
    orchestrator._file_tool_crash(context, "gmail_search", ProviderError("not_connected", "Sign in again"))
    orchestrator._file_tool_crash(context, "places", TimeoutError())
    assert protocol.journal.next() is None

    try:
        raise KeyError("Attempt to overwrite 'created' in LogRecord")
    except KeyError as exc:
        orchestrator._file_tool_crash(context, "save_place", exc)
    record(logging.WARNING, incident=True)
    record(logging.ERROR)
    with protocol.journal.connect() as db:
        facts = [json.loads(row[0]) for row in db.execute("SELECT facts FROM incidents ORDER BY rowid")]
    assert len(facts) == 3
    assert (facts[0]["tool"], facts[0]["exception"]) == ("save_place", "KeyError") and facts[0]["stack"]


def test_different_agent_reports_are_never_merged(tmp_path):
    from app.services.incident_journal import JournalView

    journal = IncidentJournal(tmp_path / "journal.sqlite3")
    base = {"event": "agent_observed_incident", "agent": "atomix", "kind": "tool_failure", "impact": "blocked"}
    for summary in ("The reminder was rejected", "The reminder was rejected", "The calendar lost an event"):
        journal.add({**base, "summary": summary}, "held_pending")
    listed = JournalView(journal).list(reviewed=False, severity=None, search="", limit=10, offset=0)["incidents"]
    assert sorted(row["occurrences"] for row in listed) == [1, 2]
