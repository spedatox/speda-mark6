import asyncio
import json
import logging
import subprocess
import time
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import security_watchdog as watchdog
from app.core.orchestrator import AgentOrchestrator
from app.models.delivery import TelegramLink, TelegramOwner
from app.schemas.llm import Block, LLMMessage
from app.services.damage_control import DamageControl
from app.services.incident_journal import JournalView
from app.skills.system_ops import SystemOpsSkill


def test_ssh_uses_peer_and_does_not_double_count_invalid_user(monkeypatch):
    output = [
        "Invalid user probe from 192.0.2.5 port 2244 from 203.0.113.2 port 34022",
        "Failed password for invalid user probe from 192.0.2.5 port 2244 ssh2: fake from 203.0.113.2 port 34022 ssh2",
        "Failed publickey for root from 2001:db8::4 port 3312 ssh2: ED25519 SHA256:private",
    ]
    stdout = b"\n".join(json.dumps({"MESSAGE": line}).encode() for line in output)
    monkeypatch.setattr(watchdog.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, stdout, b""))
    assert watchdog.ssh_counts("ssh.service", 100) == (Counter({"203.0.113.2": 1, "2001:db8::4": 1}), False)
    monkeypatch.setattr(watchdog.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1, b"", b""))
    assert watchdog.ssh_counts("ssh.service", 100) == (Counter(), False)
    monkeypatch.setattr(watchdog.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1, b"", b"denied"))
    with pytest.raises(subprocess.CalledProcessError):
        watchdog.ssh_counts("ssh.service", 100)


def test_http_rotation_and_distributed_burst(tmp_path):
    now = int(time.time())

    def event(ts, address, status):
        return json.dumps({"ts": ts, "request": {"remote_ip": address,
                          "client_ip": "192.0.2.222", "uri": "/?token=secret"}, "status": status}) + "\n"

    path = tmp_path / "access.log"
    rotated = tmp_path / "access-2026-11-12-size.log"
    rotated.write_text(event(now - 90, "192.0.2.1", 401) + event(now - 30, "192.0.2.2", 401))
    path.write_text(event(now - 3, "192.0.2.3", 401) + event(now - 2, "192.0.2.2", 200) + '{"partial":')
    http, denied, clipped = watchdog.http_counts(path, now)
    assert http == Counter({"192.0.2.2": 2, "192.0.2.3": 1})
    assert denied == Counter({"192.0.2.2": 1, "192.0.2.3": 1})
    assert not clipped
    distributed = watchdog.burst("http_brute_force", denied, now, per_ip=2, total=2)
    assert distributed.count == 2 and distributed.address is None
    per_ip = watchdog.burst("http_flood", http, now, per_ip=2, total=10)
    assert per_ip.address == "192.0.2.2" and "secret" not in json.dumps(per_ip.facts())


def test_ingress_requires_consecutive_samples_and_handles_counter_reset():
    ingress = watchdog.Ingress()
    limits = {"ingress_bps": 1000, "ingress_pps": 50}
    assert ingress.observe((10, 2, 0, 0), 100, limits) == []
    assert ingress.observe((20, 2, 4000, 700), 110, limits) == []
    observations = ingress.observe((30, 2, 8000, 1400), 120, limits)
    assert [(row.signal, row.count) for row in observations] == [("ingress_bps", 3200), ("ingress_pps", 70)]
    assert ingress.observe((40, 2, 0, 0), 130, limits) == []
    assert ingress.observe((50, 2, 4000, 700), 140, limits) == []
    assert ingress.observe((60, 3, 8000, 1400), 150, limits) == []


def test_one_slow_read_is_not_reported_but_a_lasting_gap_is():
    gaps = watchdog.Gaps(grace=300)
    gap = lambda now: watchdog.Observation("ssh_visibility", now, 1, 1, 60)
    attack = watchdog.Observation("ssh_brute_force", 1000, 30, 12, 60, "203.0.113.9")
    # A cold-cache journal read outlasts its timeout once, then recovers: nothing is reported.
    assert gaps.sustained([gap(1000), attack, None], 1000) == [attack]
    assert gaps.sustained([], 1010) == []
    # The next gap starts its own clock and is reported only once it has lasted the grace period.
    assert gaps.sustained([gap(2000)], 2000) == []
    assert gaps.sustained([gap(2290)], 2290) == []
    assert [o.signal for o in gaps.sustained([gap(2300)], 2300)] == ["ssh_visibility"]


@pytest.mark.parametrize("provider_available", [True, False])
async def test_outbox_replay_orion_assessment_and_owner_warning(tmp_path, memory, provider_available):
    inbox = tmp_path / "security-inbox"
    inbox.mkdir()
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    cooldown = tmp_path / "cooldown.json"
    now = int(time.time())
    observation = watchdog.Observation("http_flood", now, 3001, 3000, 60)
    watchdog.Outbox(inbox, cooldown, 900).publish(observation)
    file, = inbox.glob("*.json")
    raw = file.read_bytes()
    identity = file.stem
    protocol.import_security_incidents()
    assert not file.exists()
    # Simulate replay after a journal commit without an inbox acknowledgement.
    file.write_bytes(raw)
    protocol.import_security_incidents()
    watchdog.Outbox(inbox, cooldown, 900).publish(observation)
    assert not list(inbox.glob("*.json"))
    with protocol.journal.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 1

    async with memory.sessions() as db, db.begin():
        db.add(TelegramOwner(user_id=1, sender_id=99))
        db.add(TelegramLink(user_id=1, agent_id="speda", chat_id=99))
    telegram = AsyncMock(return_value={"message_id": 5})
    model = AsyncMock(return_value=LLMMessage([Block(type="text", text="Orion assessment.")], "end_turn"))
    if not provider_available:
        model.side_effect = RuntimeError("provider offline")
    analyse = AgentOrchestrator(None, SimpleNamespace(create_message=model), None).analyse_incident
    deliveries = SimpleNamespace(sessions=memory.sessions, config=SimpleNamespace(telegram_owner_id=99),
                                 telegram=telegram, token=lambda _: "test")
    file.write_bytes(raw)
    task = asyncio.create_task(protocol.run(analyse, deliveries))
    try:
        async with asyncio.timeout(3):
            while True:
                with protocol.journal.connect() as db:
                    saved = db.execute('SELECT status,analysis FROM incidents WHERE id=?', (identity,)).fetchone()
                expected_calls = 2 if provider_available else 1
                if saved['status'] == 'sent' and saved['analysis'] is not None and telegram.await_count == expected_calls:
                    break
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert not file.exists()
    assert model.await_args.kwargs["agent_id"] == "orion"
    assert model.await_args.kwargs["tools"] == []
    agent, method, payload = telegram.await_args_list[0].args
    assert (agent, method, payload["chat_id"]) == ("speda", "sendMessage", 99)
    assert "Possible HTTP flood" in payload["text"] and identity in payload["text"]
    assert sum(call.args[1] == 'sendMessage' for call in telegram.await_args_list) == 1
    if provider_available:
        edit = telegram.await_args_list[1].args
        assert edit[1] == 'editMessageText' and edit[2]['message_id'] == 5
        assert 'Orion assessment.' in edit[2]['text']
    detail = JournalView(protocol.journal).detail(identity)
    assert detail["delivery_state"] == "sent" and detail["severity"] == "critical"
    assert detail["assessment"] == ("Orion assessment." if provider_available else None)
    result = await SystemOpsSkill(protocol.journal).execute(
        {"action": "security_incidents"}, memory.context(agent_id="orion"))
    assert json.loads(result)["incidents"][0]["id"] == identity


async def test_inbox_rejects_freeform_fields(tmp_path):
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    protocol.security_inbox.mkdir()
    path = protocol.security_inbox / ("a" * 32 + ".json")
    path.write_text(json.dumps({"signal": "http_flood", "observed_at": int(time.time()), "count": 20,
                                "threshold": 10, "seconds": 60, "command": "injected"}))
    protocol.import_security_incidents()
    assert protocol.journal.next() is None
    assert not path.exists()


async def test_watchdog_replaces_per_request_api_key_incidents_only_when_enabled(tmp_path):
    path = tmp_path / "incidents.sqlite3"
    disabled = DamageControl(path)
    rejected = logging.LogRecord("app.middleware.auth", logging.WARNING, __file__, 1, "auth_rejected", (), None)
    disabled.handle(rejected)
    row = disabled.journal.next()
    assert row is not None
    disabled.journal.transition(row["id"], "pending", "sent")

    disabled.security_inbox.mkdir()
    enabled = DamageControl(path)
    enabled.handle(logging.LogRecord("app.middleware.auth", logging.WARNING, __file__, 1, "auth_rejected", (), None))
    assert enabled.journal.next() is None


def test_brute_force_names_every_source_with_its_own_cooldown(tmp_path):
    now = int(time.time())
    counts = Counter({"203.0.113.1": 30, "203.0.113.2": 13, "203.0.113.3": 2})
    named = watchdog.offenders("ssh_brute_force", counts, now, per_ip=12, total=40)
    assert [(item.address, item.count) for item in named] == [("203.0.113.1", 30), ("203.0.113.2", 13)]
    leaderless = watchdog.offenders("ssh_brute_force", Counter({f"203.0.113.{i}": 5 for i in range(10)}), now, 12, 40)
    assert [(item.address, item.count) for item in leaderless] == [(None, 50)]
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    outbox = watchdog.Outbox(inbox, tmp_path / "cooldown.json", 900)
    for item in named + named:
        outbox.publish(item)
    assert len(list(inbox.glob("*.json"))) == 2


async def run_attacks(tmp_path, memory, attacks, reply):
    """Publish brute-force observations, let damage control contain them, and return what reached Telegram."""
    protocol = DamageControl(tmp_path / "incidents.sqlite3")
    protocol.security_inbox.mkdir()
    outbox = watchdog.Outbox(protocol.security_inbox, tmp_path / "cooldown.json", 900)
    for address, count in attacks:
        outbox.publish(watchdog.Observation("ssh_brute_force", int(time.time()), count, 12, 60, address))
    protocol.import_security_incidents()
    async with memory.sessions() as db, db.begin():
        db.add(TelegramOwner(user_id=1, sender_id=99))
        db.add(TelegramLink(user_id=1, agent_id="speda", chat_id=99))
    blocked = []
    async def responder(facts):
        from app.services.security_response import block_report
        blocked.append(facts["source_ip"])
        return block_report(facts, reply)
    model = AsyncMock(side_effect=AssertionError("Containment needs no model"))
    orchestrator = AgentOrchestrator(None, SimpleNamespace(create_message=model), None)
    orchestrator.security_response = responder
    deliveries = SimpleNamespace(sessions=memory.sessions, config=SimpleNamespace(telegram_owner_id=99),
                                 telegram=AsyncMock(return_value={"message_id": 5}), token=lambda _: "test")
    task = asyncio.create_task(protocol.run(orchestrator.analyse_incident, deliveries))
    try:
        async with asyncio.timeout(3):
            while True:
                with protocol.journal.connect() as db:
                    open_rows = db.execute("SELECT COUNT(*) FROM incidents WHERE status IN "
                                           "('pending','analysing','ready','sending')").fetchone()[0]
                if len(blocked) == len(attacks) and not open_rows:
                    break
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return protocol, deliveries, [call.args[2]["text"] for call in deliveries.telegram.await_args_list]


OK_BLOCK = {"status": "ok", "changed": True, "until": 1_800_000_000}


async def test_an_ordinary_blocked_attack_waits_for_orions_daily_report(tmp_path, memory):
    protocol, deliveries, pages = await run_attacks(tmp_path, memory, [("203.0.113.9", 40)], OK_BLOCK)
    assert pages == []  # blocked and ordinary: no page now
    with protocol.journal.connect() as db:
        row = db.execute("SELECT status, analysis FROM incidents").fetchone()
    assert row["status"] == "held" and row["analysis"].startswith("Blocked 203.0.113.9 at the host firewall until")

    voice = AsyncMock(return_value=LLMMessage([Block(type="text", text="A quiet watch, mostly.")], "end_turn"))
    orchestrator = AgentOrchestrator(None, SimpleNamespace(create_message=voice), None)
    assert await protocol.send_digest(orchestrator.write_security_digest, deliveries) == {"sent": True, "blocked": 1}
    text = deliveries.telegram.await_args.args[2]["text"]
    assert text == "Orion · Daily security report\nA quiet watch, mostly."
    sent = json.loads(voice.await_args.kwargs["messages"][0]["content"])
    assert sent[0]["source_ip"] == "203.0.113.9" and sent[0]["outcome"].startswith("Blocked 203.0.113.9")
    assert voice.await_args.kwargs["agent_id"] == "orion" and voice.await_args.kwargs["tools"] == []
    # Reported once: the next day's report has nothing to repeat.
    assert await protocol.send_digest(orchestrator.write_security_digest, deliveries) == {"sent": False, "blocked": 0}


async def test_the_daily_report_still_arrives_in_plain_facts_without_a_model(tmp_path, memory):
    protocol, deliveries, _ = await run_attacks(tmp_path, memory, [("203.0.113.9", 40)], OK_BLOCK)
    async def offline(records):
        raise RuntimeError("provider offline")
    assert (await protocol.send_digest(offline, deliveries))["sent"] is True
    text = deliveries.telegram.await_args.args[2]["text"]
    assert "plain facts" in text and "- Blocked 203.0.113.9 at the host firewall" in text


async def test_a_failed_daily_send_keeps_the_blocks_for_the_next_report(tmp_path, memory):
    protocol, deliveries, _ = await run_attacks(tmp_path, memory, [("203.0.113.9", 40)], OK_BLOCK)
    deliveries.telegram.side_effect = RuntimeError("telegram down")
    async def write(records):
        return "report"
    with pytest.raises(RuntimeError):
        await protocol.send_digest(write, deliveries)
    with protocol.journal.connect() as db:
        assert db.execute("SELECT status FROM incidents").fetchone()[0] == "held"


@pytest.mark.parametrize("attacks, reply, reason", [
    ([("203.0.113.9", 400)], OK_BLOCK, "one source at ten times its threshold"),
    ([("203.0.113.9", 40)], {"status": "failed", "reason": "The firewall rejected the block rule."}, "not blocked"),
    ([(f"203.0.113.{i}", 40) for i in range(1, 6)], OK_BLOCK, "a surge of sources within the hour"),
])
async def test_huge_unblocked_or_surging_attacks_page_at_once(tmp_path, memory, attacks, reply, reason):
    _, _, pages = await run_attacks(tmp_path, memory, attacks, reply)
    assert pages, reason
    assert all(page.startswith("Mark VI Security Watchdog\n") for page in pages)
