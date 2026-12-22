import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo
import httpx
import pytest
from sqlalchemy import select
from app.models.delivery import TelegramLink, TelegramOwner
from app.models.iacon import IaconCall, IaconFollowup, IaconRecord, IaconWork
from app.models.memory_serving import MemoryChange
from app.schemas.iacon import Command, MaintenancePolicy
from app.schemas.llm import EffectivePolicy, ModelSpec, ThinkingRequest, Block, LLMMessage
from app.services.iacon_catalogue import Catalogue, Conflict
from app.services.iacon_budget import MaintenanceBudget, BudgetDenied
from app.services.iacon_worker import Orion
from app.services.iacon_telegram import TelegramFollowups
from app.services.memory_runtime import MemoryRuntime, packet_json
from app.services.memory_store import capture_source
from app.profiles.registry import ProfileRegistry
from app.services.coordination_budget import CoordinationError
from app.services.telegram_gateway import TelegramGateway
from tests.conftest import model_input


def effective():
    return EffectivePolicy(spec=ModelSpec(ref="kimi:test", protocol="chat"), requested=ThinkingRequest(),
        wire={}, source="test", revision=1, show_thinking=False, deadline=monotonic()+100,
        fallbacks=("openai:other",))


async def command(memory, text="I prefer tea", **changes):
    async with memory.sessions() as db, db.begin():
        source = await capture_source(db, user_id=1, source_key=f"test:{uuid4()}", content=text)
        sid = source.id
    values = dict(command_id=uuid4().hex, kind="preference", title="Drinks",
        payload={"text": text}, evidence=[{"source_id": sid, "start": 0, "end": len(text), "quote": text}])
    values.update(changes)
    return Command(**values)


async def test_atomic_correction_history_idempotency_and_foreground(memory):
    catalogue = Catalogue(memory.store)
    first = await command(memory)
    saved = await catalogue.apply(1, first)
    assert await catalogue.apply(1, first) == saved
    update = await command(memory, "I now prefer coffee", record_id=saved["id"], expected_version=1)
    corrected = await catalogue.apply(1, update)
    assert corrected["version"] == 2
    with pytest.raises(Conflict):
        await catalogue.apply(1, update.model_copy(update={"command_id": "stale"}))
    record = await catalogue.get(1, saved["id"], history=True)
    assert len(record["revisions"]) == 2
    packet = await MemoryRuntime(memory.store).prepare(memory.context("Drinks coffee"))
    assert any('coffee' in b and 'canonical_record' in b for b in packet.blocks)
    async with memory.sessions() as db:
        original = await db.get(MemoryChange, first.evidence[0].source_id)
        assert original.content == "I prefer tea" and not original.revoked


async def test_owner_scope_quote_authority_and_dependency_revocation(memory):
    catalogue = Catalogue(memory.store)
    c = await command(memory)
    with pytest.raises(ValueError):
        await catalogue.apply(2, c)
    row = await catalogue.apply(1, c)
    await memory.store.revoke(memory.context(), c.evidence[0].source_id)
    packet = await MemoryRuntime(memory.store).prepare(memory.context("tea Drinks"))
    assert not any(row["id"] in b for b in packet.blocks)
    sid, _ = await memory.seed("Quoted opinion", role="quoted", publish=False)
    c = Command(command_id="quoted", kind="claim", title="Opinion", payload={"text": "Quoted opinion"},
        evidence=[{"source_id": sid, "start": 0, "end": 14, "quote": "Quoted opinion"}])
    with pytest.raises(ValueError, match="Owner reports"):
        await catalogue.apply(1, c)


class FakeClient:
    def __init__(self, outputs=None, fail=False):
        self.calls = []
        self.outputs = outputs or ['[]']
        self.fail = fail

    async def create_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise TimeoutError()
        raw = self.outputs.pop(0)
        return LLMMessage(content=[Block(type="text", text=raw)], stop_reason="end_turn", usage={"input_tokens": 10})


async def funded(memory, client, **changes):
    budget = MaintenanceBudget(memory.sessions, client)
    limits = dict(daily_calls=20, daily_tokens=500000, daily_microdollars=500000,
                  prices={"kimi:test": 1})
    limits.update(changes)
    await budget.save(1, 0, MaintenancePolicy(**limits))
    return budget


async def test_daily_figures_record_usage_and_never_refuse(memory):
    client = FakeClient(["[]"])
    budget = MaintenanceBudget(memory.sessions, client)
    # No saved policy, no rate: memory upkeep still runs.
    await budget.call(memory.context(), "unpriced", policy=effective(), system="test", messages=[])
    assert len(client.calls) == 1
    budget = await funded(memory, client, daily_calls=1, daily_tokens=1, daily_microdollars=1)
    results = await asyncio.gather(*(budget.reserve(memory.context(), f"job:{i}", effective(), 100)
                                     for i in range(3)), return_exceptions=True)
    assert all(isinstance(r, str) for r in results)
    status = await budget.status(1)
    assert status["reservations"][0]["calls"] == 4


async def test_paid_receipt_replay_pause_and_unknown_outcome(memory):
    client = FakeClient(["[]", "[]"])
    budget = await funded(memory, client)
    for _ in range(2):
        await budget.call(memory.context(), "one", policy=effective(), system="test", messages=[])
    assert len(client.calls) == 1 and client.calls[0]["policy"].fallbacks == ()
    client.fail = True
    with pytest.raises(TimeoutError):
        await budget.call(memory.context(), "unknown", policy=effective(), system="test", messages=[])
    # An answer that never arrived is asked for again; maintenance calls only read.
    client.fail = False
    await budget.call(memory.context(), "unknown", policy=effective(), system="test", messages=[])
    assert len(client.calls) == 3
    await budget.call(memory.context(), "unknown", policy=effective(), system="test", messages=[])
    assert len(client.calls) == 3
    version, policy = await budget.policy(1)
    await budget.save(1, version, policy.model_copy(update={"paused": True}))
    restarted = MaintenanceBudget(memory.sessions, client)
    with pytest.raises(BudgetDenied):
        await restarted.call(memory.context(), "after_restart", policy=effective(), system="test", messages=[])
    assert len(client.calls) == 3
    assert {c["route"]["model"] for c in (await restarted.status(1))["calls"]} == {"kimi:test"}


async def test_worker_applies_without_review_and_invalid_output_never_retried(memory):
    c = await command(memory)
    client = FakeClient(["Here is what I found:\n" + json.dumps([c.model_dump(mode="json")]) + "\nDone."])
    budget = await funded(memory, client)
    class Policy:
        async def resolve(self, **kwargs):
            return effective()
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, budget, Policy(), lambda stage: stage)
    result = await worker.drain(memory.context())
    assert result["processed"] == 1 and result["outcomes"][0]["status"] == "done"
    assert len(await catalogue.list(1)) == 1
    assert len(client.calls) == 1
    await worker.drain(memory.context())
    assert len(client.calls) == 1
    await command(memory, "New experience")
    client.outputs = ["{broken json"]
    assert (await worker.drain(memory.context()))["outcomes"][0]["status"] == "quarantined"
    await worker.drain(memory.context())
    assert len(client.calls) == 2


async def state_setup(memory, transport):
    today = datetime.now(timezone.utc).date()
    c = await command(memory, "I am waiting for my application result", kind="state", title="Application",
        payload={"summary": "Waiting for application result", "status": "waiting", "review_on": str(today),
                 "verified_on": str(today), "question": "Did the application result arrive?"})
    catalogue = Catalogue(memory.store)
    saved = await catalogue.apply(1, c)
    async with memory.sessions() as db, db.begin():
        source = await db.get(MemoryChange, c.evidence[0].source_id)
        source.outcome = "iacon_interpreted"
    budget = await funded(memory, FakeClient(), telegram_enabled=True, quiet_start=0, quiet_end=0)
    config = SimpleNamespace(iacon_telegram_token="test-token", iacon_telegram_chat_id=123, iacon_telegram_owner_id=456)
    telegram = TelegramFollowups(catalogue, budget, config, transport=httpx.MockTransport(transport))
    return catalogue, saved, telegram


async def test_current_incident_has_priority_and_older_states_remain_retrievable(memory):
    ctx = memory.context("What are my sisters' names?")
    today = datetime.now(ZoneInfo(ctx.timezone)).date()
    yesterday = today - timedelta(days=1)
    catalogue = Catalogue(memory.store)

    async def save(title, salience, status, verified, review, **dates):
        draft = await command(memory, title, kind="state", title=title,
            payload={"summary": title, "status": status, "salience": salience, "question": "Is this still current?",
                     "verified_on": str(verified), "review_on": str(review), **dates})
        return await catalogue.apply(1, draft)

    old = await save("Photography classes", "normal", "active", yesterday, yesterday)
    overdue = await save("Unresolved urgent outage", "high", "active", yesterday, yesterday)
    incident = await save("Current server incident", "high", "active", today, today + timedelta(days=1))
    waiting = await save("Insurance paperwork", "high", "waiting", today, today + timedelta(days=1))
    await save("Upcoming trip", "high", "planned", today, today + timedelta(days=1),
               starts_on=str(today + timedelta(days=4)))
    runtime = MemoryRuntime(memory.store, prepare_timeout=2)
    packet = await runtime.prepare(ctx)
    states = json.loads(packet_json(packet))["current_states"]
    assert [row["record_id"] for row in states] == [incident["id"], overdue["id"], waiting["id"]]
    assert [row["freshness"] for row in states] == ["confirmed", "review_due", "confirmed"]
    assert packet.token_upper_bound <= ctx.memory_budget.automatic_limit
    lookup = await runtime.lookup(memory.context(), "photography classes")
    assert old["id"] in packet_json(lookup) and "current status unverified" in packet_json(lookup)
    from app.schemas.coordination import CreateRoom
    from tests.test_coordination import setup, reply, send

    bits = await setup(memory, [reply("Hello"), reply("Here is the schedule")])
    bits.engine._memory_runtime = runtime
    try:
        room = await bits.coordinator.create(1, CreateRoom())
        assert (await send(bits, room, "Hello"))["status"] == "succeeded"
        assert (await send(bits, room, "Show my calendar", input_id="two"))["status"] == "succeeded"
        for call in bits.client.calls:
            raw = model_input(call).split("<remembered_context>\n", 1)[1].split("\n</remembered_context>", 1)[0]
            assert json.loads(raw)["current_states"][0]["record_id"] == incident["id"]
    finally:
        await bits.coordinator.shutdown()
    await memory.store.revoke(ctx, incident["evidence"][0]["source_id"])
    after = await runtime.prepare(memory.context("Hello"))
    assert [row["record_id"] for row in json.loads(packet_json(after))["current_states"]] == [overdue["id"], waiting["id"]]


async def test_orion_interprets_current_incident_and_applies_it_ahead_of_older_work(memory):
    ctx = memory.context()
    today = datetime.now(ZoneInfo(ctx.timezone)).date()
    routine = await command(memory)
    incident = await command(memory, "The server outage is ongoing", kind="state", title="Server outage",
        payload={"summary": "The server outage is ongoing", "status": "active", "salience": "high",
                 "verified_on": str(today), "review_on": str(today), "question": "Is the outage resolved?"})
    ctx.memory_source_id = incident.evidence[0].source_id
    client = FakeClient([json.dumps([incident.model_dump(mode="json")])])
    budget = await funded(memory, client)

    class Policy:
        async def resolve(self, **kwargs):
            return effective()

    catalogue = Catalogue(memory.store)
    orion = Orion(catalogue, budget, Policy(), lambda stage: stage)
    # The routine message waits; this turn's incident is interpreted and applied first.
    assert (await orion.drain(ctx, limit=1))["processed"] == 1
    assert [row["title"] for row in await catalogue.list(1)] == ["Server outage"]
    assert len(client.calls) == 1


async def test_native_orion_telegram_prioritizes_and_closes_exact_state(memory):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    now = datetime.now(timezone.utc)
    catalogue = Catalogue(memory.store)
    old_date = today - timedelta(days=3)
    old = await command(memory, "Old routine review", kind="state", title="Old routine review",
        payload={"summary": "Old routine review", "status": "waiting", "verified_on": str(old_date),
                 "review_on": str(old_date), "question": "Is the old review current?"})
    await catalogue.apply(1, old)
    incident = await command(memory, "Active server incident", kind="state", title="Active server incident",
        payload={"summary": "Active server incident", "status": "active", "salience": "high",
                 "verified_on": str(old_date), "review_on": str(old_date + timedelta(days=1)),
                 "question": "Is the incident ongoing?"})
    saved = await catalogue.apply(1, incident)
    async with memory.sessions() as db, db.begin():
        db.add(TelegramOwner(user_id=1, sender_id=456))
        db.add(TelegramLink(user_id=1, agent_id="orion", chat_id=456))

    outbound = []

    class NativeDelivery:
        def token(self, agent):
            return "fixture" if agent == "orion" else ""

        async def telegram(self, agent, method, payload):
            outbound.append((agent, method, payload))
            return {"message_id": 80}

    deliveries = NativeDelivery()
    budget = await funded(memory, FakeClient(), telegram_enabled=True, quiet_start=0, quiet_end=0)
    config = SimpleNamespace(iacon_telegram_token="", iacon_telegram_chat_id=0, iacon_telegram_owner_id=0,
        telegram_owner_id=0, owner_timezone="Europe/Istanbul")
    followups = TelegramFollowups(catalogue, budget, config, deliveries=deliveries)
    gateway = TelegramGateway(SimpleNamespace(sessions=memory.sessions, profiles=ProfileRegistry()),
        deliveries, config, iacon_followups=followups)
    try:
        sent = await followups.send_due(memory.context(), now=now)
        assert sent["status"] == "sent"
        assert outbound[0][:2] == ("orion", "sendMessage")
        assert outbound[0][2]["chat_id"] == 456
        assert "Is the incident ongoing?" in outbound[0][2]["text"]
        event = {"update_id": 12, "callback_query": {"id": "click", "from": {"id": 999},
            "message": {"message_id": 80, "chat": {"id": 456, "type": "private"}},
            "data": f'ia:{sent["id"]}:done'}}
        with pytest.raises(CoordinationError, match="linked Orion owner"):
            await gateway.receive(1, "orion", event)
        event["callback_query"]["from"]["id"] = 456
        event["callback_query"]["message"]["message_id"] = 81
        # The owner's own press on a message it does not fit is acknowledged, never left spinning.
        refused = await gateway.receive(1, "orion", event)
        assert refused["accepted"] is False
        assert [m for _, m, _ in outbound[-2:]] == ["answerCallbackQuery", "editMessageReplyMarkup"]
        event["update_id"] = 14
        event["callback_query"]["message"] = {"message_id": 80, "chat": {"id": 456, "type": "private"},
            "text": outbound[0][2]["text"], "reply_markup": outbound[0][2]["reply_markup"]}
        written = {"update_id": 13, "message": {"from": {"id": 456},
            "chat": {"id": 456, "type": "private"}, "text": "It is still ongoing.",
            "reply_to_message": {"message_id": 80, "from": {"is_bot": True},
                                 "text": outbound[0][2]["text"]}}}
        # A written reply is a conversation with Orion, not a silent catalogue entry.
        assert not followups.matches_native(written)
        result = await gateway.receive(1, "orion", event)
        assert result["id"] == saved["id"] and result["payload"]["status"] == "completed"
        assert [m for _, m, _ in outbound[-2:]] == ["answerCallbackQuery", "editMessageText"]
        assert outbound[-1][2]["text"].endswith("→ Completed")
        assert (await gateway.receive(1, "orion", event)) == result
        assert (await catalogue.get(1, saved["id"]))["version"] == 2
        packet = await MemoryRuntime(memory.store, prepare_timeout=2).prepare(memory.context("Hello"))
        assert all(state["record_id"] != saved["id"] for state in json.loads(packet_json(packet))["current_states"])
    finally:
        await followups.close()


async def test_telegram_silence_duplicate_completion_and_late_reply(memory):
    sent = []
    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 80}})
    catalogue, state, telegram = await state_setup(memory, handler)
    try:
        first = await telegram.send_due(memory.context())
        assert first["status"] == "sent"
        assert (await telegram.send_due(memory.context()))["status"] == "cooldown"
        assert (await catalogue.get(1, state["id"]))["payload"]["status"] == "waiting"
        event = {"update_id": 1, "callback_query": {"from": {"id": 456},
            "message": {"message_id": 80, "chat": {"id": 123}}, "data": f'ia:{first["id"]}:done'}}
        result = await telegram.receive(memory.context(), event)
        assert result["payload"]["status"] == "completed"
        assert await telegram.receive(memory.context(), event) == result
        event["update_id"] = 2
        assert (await telegram.receive(memory.context(), event))["status"] == "stale_reply"
        assert len(sent) == 1
    finally:
        await telegram.close()


async def test_unknown_delivery_never_resends_and_free_reply_is_not_completion(memory):
    def handler(request):
        raise httpx.ReadTimeout("unknown")
    catalogue, state, telegram = await state_setup(memory, handler)
    try:
        delivery = await telegram.send_due(memory.context())
        assert delivery["status"] == "delivery_unknown"
        assert (await telegram.send_due(memory.context(), now=datetime.now(timezone.utc)+timedelta(days=2)))["status"] == "nothing_due"
        event = {"update_id": 10, "message": {"from": {"id": 456}, "chat": {"id": 123},
            "text": "No, the result has not arrived.", "reply_to_message": {"text": f'[Iacon:{delivery["id"]}]'}}}
        assert (await telegram.receive(memory.context(), event))["status"] == "pending_review"
        assert (await catalogue.get(1, state["id"]))["payload"]["status"] == "waiting"
        event["message"]["from"]["id"] = 999
        with pytest.raises(ValueError):
            await telegram.receive(memory.context(), event)
    finally:
        await telegram.close()


async def test_lost_answer_retries_with_backoff_then_replay_reuses_saved_answer(memory):
    c = await command(memory)
    client = FakeClient(fail=True)
    budget = await funded(memory, client)
    class Policy:
        async def resolve(self, **kwargs):
            return effective()
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, budget, Policy(), lambda stage: stage)
    result = await worker.drain(memory.context())
    # A timeout is retried later, not parked forever.
    assert result["outcomes"][0]["status"] == "pending"
    async with memory.sessions() as db, db.begin():
        job = (await db.execute(select(IaconWork).where(IaconWork.kind == "interpret"))).scalar_one()
        assert job.available_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
        job.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    client.fail = False
    client.outputs = [json.dumps([c.model_dump(mode="json")])]
    result = await worker.drain(memory.context())
    assert result["outcomes"][0]["status"] == "done"
    assert len(await catalogue.list(1)) == 1 and len(client.calls) == 2
    async with memory.sessions() as db, db.begin():
        job = (await db.execute(select(IaconWork).where(IaconWork.kind == "interpret"))).scalar_one()
        job.status = "quarantined"
    assert (await worker.replay_failed(1))["units"] == 1
    await worker.drain(memory.context())
    # The saved answer is re-read; nothing new is paid for.
    assert len(client.calls) == 2


async def test_open_items_list_is_a_short_index_with_detail_on_request(memory):
    from app.skills.iacon import LISTED_IN_FULL, TrackStateSkill
    worker = Orion(Catalogue(memory.store), await funded(memory, FakeClient()), None, lambda stage: stage)
    ctx, ids = replace(memory.context(), agent_id="speda"), []
    for number in range(LISTED_IN_FULL + 3):
        opened = await worker.declare_state(ctx, {"title": f"Errand {number}", "status": "waiting",
            "summary": f"Long background for errand {number}.", "basis": "owner_statement",
            "ends_when": f"errand {number} is done"})
        ids.append(opened["record_id"])
    track = TrackStateSkill(worker)

    async def listed(**args):
        return json.loads(await track.execute({"action": "list", **args}, ctx))["open_items"]
    index = await listed()
    assert {item["record_id"] for item in index} == set(ids)  # nothing is hidden, only shortened
    assert all(item["title"] and item["status"] == "waiting" and "summary" not in item for item in index)
    one, = await listed(record_id=ids[0])
    assert one["summary"] == "Long background for errand 0." and one["ends_when"] == "errand 0 is done"
    found = await listed(query="errand 3")
    assert len(found) == LISTED_IN_FULL and all(item["summary"] for item in found)


async def test_track_state_opens_and_closes_from_a_tool_result(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda")
    opened = await worker.declare_state(ctx, {"title": "Follow-up email to Enes", "status": "waiting",
        "summary": "Draft shown to the owner; waiting for approval to send.", "basis": "owner_statement",
        "ends_when": "the email is sent or the owner drops it"})
    assert opened["status"] == "opened"
    assert [s["record_id"] for s in await worker.open_states(1)] == [opened["record_id"]]
    closed = await worker.declare_state(ctx, {"record_id": opened["record_id"], "status": "completed",
        "summary": "Sent to Enes after the owner approved it.", "basis": "tool_result",
        "evidence_note": "gmail_send returned message id 18c2"})
    assert closed["status"] == "closed" and closed["version"] == 2
    assert await worker.open_states(1) == []
    record = await catalogue.get(1, opened["record_id"])
    assert record["payload"]["closed_on"] and record["payload"]["status"] == "completed"
    async with memory.sessions() as db:
        source = await db.get(MemoryChange, record["evidence"][0]["source_id"])
        assert source.source_role == "action" and "gmail_send" in source.content


async def owner_said(memory, text):
    async with memory.sessions() as db, db.begin():
        source = await capture_source(db, user_id=1, source_key=f"message:test:{uuid4()}", content=text)
        return source.id


async def test_remember_files_a_fresh_owner_correction_in_its_own_category(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    message = "no. TDV IS a ngo. And My third presidency is GENÇ İHH University Departmant media president."
    ctx = replace(memory.context(), agent_id="speda", memory_source_id=await owner_said(memory, message))
    saved = await worker.remember(ctx, {"category": "fact", "title": "Owner is media president of Genç İHH",
        "text": "The owner is Media President of the Genç İHH University Department (an NGO), stated 2026-12-12.",
        # The model's copy differs in whitespace; the stored quote is the message's own text.
        "owner_words": "My third presidency is GENÇ İHH University  Departmant media president"})
    assert saved["status"] == "saved" and saved["category"] == "fact"
    record = await catalogue.get(1, saved["record_id"])
    assert record["kind"] == "claim" and record["payload"]["mode"] == "owner_report"
    evidence = record["evidence"][0]
    assert evidence["source_id"] == ctx.memory_source_id
    assert message[evidence["start"]:evidence["end"]] == evidence["quote"]
    assert await worker.open_states(1) == []  # a fact is not an open item

    with pytest.raises(ValueError, match="not in the owner's messages"):
        await worker.remember(ctx, {"category": "fact", "title": "Married", "text": "He is married.",
                                    "owner_words": "I am married"})
    # Another conversation's message is not this turn's evidence.
    elsewhere = await owner_said(memory, "I hate tea")
    assert elsewhere != ctx.memory_source_id
    with pytest.raises(ValueError, match="not in the owner's messages"):
        await worker.remember(ctx, {"category": "preference", "title": "Tea", "text": "Hates tea.",
                                    "owner_words": "I hate tea"})


async def test_remember_asks_before_merging_a_known_name_and_corrects_by_record_id(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    first = "Sümeyye Tarakçı is my sister's mother-in-law"
    ctx = replace(memory.context(), agent_id="speda", memory_source_id=await owner_said(memory, first))
    person = await worker.remember(ctx, {"category": "person", "title": "Sümeyye Tarakçı",
        "text": "The owner's sister's mother-in-law.", "owner_words": first})
    with pytest.raises(ValueError) as refused:
        await worker.remember(ctx, {"category": "person", "title": "sümeyye tarakçı",
            "text": "Founding member of Siberay.", "owner_words": first})
    assert json.loads(str(refused.value))["record_id"] == person["record_id"]
    second = "Tarakçı is spelled with ç, people write Tarakci"
    ctx = replace(ctx, memory_source_id=await owner_said(memory, second))
    corrected = await worker.remember(ctx, {"category": "person", "record_id": person["record_id"],
        "text": "The owner's sister's mother-in-law; not the Sümeyye on the Siberay roster.",
        "aliases": ["Sümeyye Tarakci"], "owner_words": "people write Tarakci"})
    assert corrected["status"] == "corrected" and corrected["version"] == 2
    record = await catalogue.get(1, person["record_id"])
    assert record["payload"]["entity_type"] == "person" and "Sümeyye Tarakci" in record["payload"]["aliases"]


async def test_remember_from_a_tool_result_never_invents_a_preference(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda")
    with pytest.raises(ValueError, match="preference is what the owner said"):
        await worker.remember(ctx, {"category": "preference", "title": "Early meetings",
            "text": "Prefers early meetings.", "basis": "tool_result", "evidence_note": "calendar"})
    with pytest.raises(ValueError, match="open items go to track_state"):
        await worker.remember(ctx, {"category": "state", "title": "x", "text": "y"})
    event = await worker.remember(ctx, {"category": "event", "title": "İHH talk attended",
        "text": "Attended Dr. Zahir Elbek's talk at Genç İHH.", "occurred_on": "2026-12-12",
        "basis": "tool_result", "evidence_note": "calendar_list returned event 9b46 at 13:45"})
    record = await catalogue.get(1, event["record_id"])
    assert record["kind"] == "episode" and record["payload"]["occurred_on"] == "2026-12-12"
    async with memory.sessions() as db:
        source = await db.get(MemoryChange, record["evidence"][0]["source_id"])
        assert source.source_role == "action" and "calendar_list" in source.content


def judge(*replies):
    return FakeClient([json.dumps(r) if isinstance(r, dict) else r for r in replies])


async def test_an_open_item_needs_an_end_and_lasting_knowledge_is_turned_away(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda")
    with pytest.raises(ValueError, match="ends_when is required"):
        await worker.declare_state(ctx, {"title": "Presidencies", "summary": "Siberay and TDV."})
    ctx.llm = judge({"open_item": False, "file_as": "fact", "reason": "A role he holds has no end."})
    with pytest.raises(ValueError, match="remember as category 'fact'"):
        await worker.declare_state(ctx, {"title": "Owner's presidencies", "summary": "Siberay and TDV.",
                                         "ends_when": "all three are recorded"})
    ctx.llm = judge({"open_item": False, "file_as": "internal", "reason": "Its own filing queue."})
    with pytest.raises(ValueError, match="Not an open item in the owner's life"):
        await worker.declare_state(ctx, {"title": "Corrections pending indexing", "summary": "Blocked.",
                                         "ends_when": "the message is indexed"})
    assert await worker.open_states(1) == []
    # No answer from the judge never costs the owner a real open item.
    ctx.llm = judge("not json")
    opened = await worker.declare_state(ctx, {"title": "Earbuds case missing", "summary": "Lost at the dorm.",
                                              "ends_when": "the owner finds or replaces it"})
    assert opened["status"] == "opened"
    assert (await worker.open_states(1))[0]["ends_when"] == "the owner finds or replaces it"


async def test_patterns_need_three_records_and_reach_the_owner_model_with_their_countermeasure(memory):
    from app.services.owner_model import OwnerModel
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda")
    note = {"basis": "tool_result", "evidence_note": "calendar_list showed the deadline passed"}
    misses = [(await worker.remember(ctx, {"category": "event", "title": f"Missed deadline {n}",
        "text": f"Submitted assignment {n} after its deadline.", **note}))["record_id"] for n in range(3)]
    with pytest.raises(ValueError, match="three supporting"):
        await worker.remember(ctx, {"category": "pattern", "title": "Late submissions", "text": "x",
            "confidence": "high", "countermeasure": "y", "supports": misses[:2]})
    pattern = await worker.remember(ctx, {"category": "pattern", "title": "Submits at the last minute",
        "text": "He starts assignments the night before they are due.", "confidence": "medium",
        "countermeasure": "Put a first-draft checkpoint two days before every deadline.", "supports": misses})
    record = await catalogue.get(1, pattern["record_id"])
    assert record["kind"] == "pattern" and len([l for l in record["links"] if l["relation"] == "supports"]) == 3
    message = "I am unmarried, I have no girlfriend"
    ctx = replace(ctx, memory_source_id=await owner_said(memory, message))
    await worker.remember(ctx, {"category": "fact", "title": "Relationship status",
        "text": "The owner is unmarried and has no girlfriend (2026-12-12).", "owner_words": message})
    block = await OwnerModel(memory.store).get(memory.context())
    assert "## Patterns he repeats" in block.text
    assert "first-draft checkpoint two days before every deadline" in block.text
    standing = block.text.split("## Identity")[1].split("##")[0]
    assert "unmarried" in standing


async def test_cleanup_positions_every_piece_of_knowledge_and_deletes_nothing(memory):
    catalogue = Catalogue(memory.store)
    client = FakeClient()
    worker = Orion(catalogue, await funded(memory, client), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda", llm=judge(*["{}"] * 5))
    async def item(title, summary):
        return (await worker.declare_state(ctx, {"title": title, "summary": summary, "ends_when": "x"}))["record_id"]
    real = await item("Earbuds case missing", "Lost at the dorm.")
    mixed = await item("Gaziantep return date unknown", "Trip was TDV president duty; return day unknown.")
    fact = await item("Owner facts: no car, no PS5", "Owner said he has no car and no PS5.")
    batch = await item("Iacon corrections pending", "Unmarried; Siberay is a student club, not an NGO.")
    junk = await item("'sure' — antecedent unresolved", "Could not tell what 'sure' referred to.")
    def rec(category, title, text):
        return {"category": category, "title": title, "text": text}
    client.outputs = [json.dumps({"items": [
        {"record_id": real, "verdict": "keep", "records": [], "reason": "Lost item."},
        {"record_id": mixed, "verdict": "keep", "reason": "Return date still open.",
         "records": [rec("fact", "Owner is TDV president", "The owner is TDV dorm community president.")]},
        {"record_id": fact, "verdict": "refile", "reason": "Lasting fact.",
         "records": [rec("fact", "Owner has no car and no PS5", "The owner owns no car and no PS5.")]},
        {"record_id": batch, "verdict": "bookkeeping", "reason": "Its own correction queue.",
         "records": [rec("fact", "Relationship status", "The owner is unmarried."),
                     rec("organization", "Siberay", "A student club, not an NGO; the owner is its president."),
                     rec("fact", "Owner is TDV president", "The owner is TDV dorm community president.")]},
        {"record_id": junk, "verdict": "bookkeeping", "records": [], "reason": "Unresolved reference."},
    ]})] * 2
    dry = await worker.reclassify_open_items(1, "Europe/Istanbul")
    assert (dry["keep"], dry["refile"], dry["bookkeeping"], dry["records"]) == (2, 1, 2, 5)
    assert len(await worker.open_states(1)) == 5  # a dry run changes nothing
    done = await worker.reclassify_open_items(1, "Europe/Istanbul", apply=True)
    assert done["failed"] == 0 and not done["unjudged"]
    assert {s["record_id"] for s in await worker.open_states(1)} == {real, mixed}
    outcomes = {i["record_id"]: i["outcome"] for i in done["items"]}
    assert outcomes[mixed]["status"] == "kept"
    # The same fact named in two items is filed once.
    tdv = [outcomes[batch]["filed"][2]["status"], outcomes[mixed]["filed"][0]["status"]]
    assert sorted(tdv) == ["already_filed", "filed"]
    assert outcomes[batch]["filed"][2]["record_id"] == outcomes[mixed]["filed"][0]["record_id"]
    siberay = await catalogue.get(1, outcomes[batch]["filed"][1]["record_id"])
    assert siberay["kind"] == "entity" and siberay["payload"]["entity_type"] == "organization"
    for closed_id in (fact, batch, junk):  # closed with its history, never deleted
        closed = await catalogue.get(1, closed_id, history=True)
        assert closed["payload"]["status"] == "superseded" and len(closed["revisions"]) == 2
    assert "bookkeeping" in (await catalogue.get(1, junk))["payload"]["summary"]


async def test_cleanup_files_summer_imports_under_the_items_own_account(memory):
    from app.models.iacon import IaconRecord
    catalogue = Catalogue(memory.store)
    client = FakeClient()
    worker = Orion(catalogue, await funded(memory, client), None, lambda stage: stage)
    ctx = replace(memory.context(), agent_id="speda", llm=judge(*["{}"] * 2))
    legacy = (await worker.declare_state(ctx, {"title": "superior-spider-man-mentality",
        "summary": "Owner adopts the Superior Spider-Man mentality: do it better, alone if needed.",
        "ends_when": "x"}))["record_id"]
    other = (await worker.declare_state(ctx, {"title": "Earbuds case missing", "summary": "Lost.",
                                              "ends_when": "found"}))["record_id"]
    # A summer import cites its raw markdown, which is kept out of context.
    async with memory.store.sessions() as db:
        row = await db.get(IaconRecord, legacy)
        source = await db.get(MemoryChange, row.evidence[0]["source_id"])
        source.provenance = {**source.provenance, "eligible_for_context": False}
        await db.commit()
    client.outputs = [json.dumps({"items": [{"record_id": legacy, "verdict": "refile", "reason": "A stance.",
        "records": [{"category": "preference", "title": "Superior Spider-Man mentality",
                     "text": "He wants things done better, alone if needed."}]}]})]
    done = await worker.reclassify_open_items(1, "Europe/Istanbul", apply=True, only=[legacy])
    assert done["examined"] == 1 and done["failed"] == 0
    filed = done["items"][0]["outcome"]["filed"][0]
    assert filed["status"] == "filed"
    record = await catalogue.get(1, filed["record_id"])
    async with memory.store.sessions() as db:
        cited = await db.get(MemoryChange, record["evidence"][0]["source_id"])
    assert cited.source_key.startswith("cleanup-item:") and "Superior Spider-Man" in cited.content
    assert [s["record_id"] for s in await worker.open_states(1)] == [other]


def test_remember_is_offered_to_answering_agents_not_workers():
    from app.skills.iacon import RememberSkill
    skill = RememberSkill(object())
    assert skill.available(SimpleNamespace(task_role="interactive", agent_id="speda"))
    assert not skill.available(SimpleNamespace(task_role="worker", agent_id="speda"))
    assert "remember" in ProfileRegistry().profiles["speda"].tools


def test_action_record_keeps_only_calls_that_change_something():
    from app.services.chat_history import action_record
    tools = [{"name": "gmail_search", "input": {"q": "x"}, "result": "3 messages"},
             {"name": "gmail_send", "input": {"to": "enes@example.org"}, "result": "sent id 18c2"},
             {"name": "track_state", "input": {"action": "close"}, "result": "{}"}]
    record = action_record("speda", "Sent, sir.", tools, lambda name, args: name != "gmail_search")
    assert "gmail_send" in record and "sent id 18c2" in record and "Sent, sir." in record
    assert "gmail_search" not in record and "track_state" not in record
    assert action_record("speda", "Here you go.", tools[:1], lambda name, args: False) == ""


def test_lenient_json_reads_the_first_value():
    from app.services.iacon_worker import _parse_json_response
    assert _parse_json_response("") == []
    assert _parse_json_response("```json\n[1]\n```") == [1]
    assert _parse_json_response("Sure: [1, 2] hope that helps") == [1, 2]
    assert _parse_json_response('[{"a": 1}]\n[{"b": 2}]') == [{"a": 1}]
    with pytest.raises(ValueError):
        _parse_json_response("nothing to add")


async def test_links_conflicts_and_native_detail_share_bounded_lookup(memory):
    from app.skills.memory_lookup import MemoryLookupSkill
    catalogue = Catalogue(memory.store)
    person = await catalogue.apply(1, await command(memory, "Nora is my colleague", kind="entity", title="Nora",
        payload={"entity_type": "person"}))
    event = await catalogue.apply(1, await command(memory, "We met Tuesday", kind="episode", title="Meeting",
        payload={"description": "We met Tuesday", "time_wording": "Tuesday"},
        links=[{"target_id": person["id"], "relation": "participant"}]))
    packet = await MemoryRuntime(memory.store).prepare(memory.context("Nora Tuesday"))
    assert any(event["id"] in b for b in packet.blocks)
    for text in ["I prefer tea", "I prefer coffee"]:
        await catalogue.apply(1, await command(memory, text, kind="claim", payload={"text": text, "conflict_group": "drinks"}))
    rows = await catalogue.list(1, kind="claim")
    await catalogue.refresh(1, rows[0]["id"])
    packet = await MemoryRuntime(memory.store).prepare(memory.context("Drinks coffee"))
    assert any('unresolved_conflicts' in b and rows[1]["id"] in b for b in packet.blocks)
    doc = await catalogue.apply(1, await command(memory, "# Native ledger", kind="document", title="Ledger",
        payload={"content": "# Native ledger\n\n" + "| original row | 42 |\n" * 1000}))
    context = memory.context()
    skill = MemoryLookupSkill(MemoryRuntime(memory.store), catalogue=catalogue)
    detail = json.loads(await skill.execute({"query": "ledger", "record_id": doc["id"]}, context))
    assert detail["next_offset"] and "original row" in detail["text"]
    assert context.memory_budget.used <= context.memory_budget.lookup_limit


async def test_invalid_thinking_request_rejected_before_cost_admission(memory):
    client = FakeClient()
    budget = await funded(memory, client)
    policy = replace(effective(), wire={"thinking": {"type": "enabled", "budget_tokens": 9000}})
    with pytest.raises(ValueError, match="Thinking budget"):
        await budget.call(memory.context(), "bad-thinking", policy=policy, system="test", messages=[], max_tokens=1024)
    assert not client.calls and not (await budget.status(1))["reservations"]


def test_write_contract_is_explicit_but_not_in_everyday_answer_context(memory):
    from app.skills.iacon import IaconProposeSkill
    from jsonschema import Draft202012Validator
    skill = IaconProposeSkill(None)
    assert not skill.available(memory.context())
    assert skill.available(memory.context(agent_id="orion"))
    schema = Command.model_json_schema()
    Draft202012Validator.check_schema(schema)
    branches = schema["properties"]["payload"]["oneOf"]
    state = next(b for b in branches if b["title"] == "State")
    assert {"review_on", "verified_on", "question", "status"}.issubset(state["required"])


async def test_planning_states_survive_competing_incidents_and_keep_dates(memory):
    ctx = memory.context("What should I study next week?")
    today = datetime.now(ZoneInfo(ctx.timezone)).date()
    monday = today + timedelta(days=7 - today.weekday())
    sunday = monday + timedelta(days=6)
    catalogue = Catalogue(memory.store)

    async def save(title, salience="normal", **dates):
        draft = await command(memory, title, kind="state", title=title, payload={
            "summary": title, "status": "planned", "salience": salience, "question": "Still current?",
            "verified_on": str(today), "review_on": str(sunday + timedelta(days=3)), **dates})
        await catalogue.apply(1, draft)

    for index in range(9):
        await save(f"Server incident {index}", "high")
    for title in ("Midterm week", "Family trip", "Vacation"):
        await save(title, starts_on=str(monday), ends_on=str(sunday))
    await save("Expired exam week", ends_on=str(today - timedelta(days=1)))
    await save("Later exam week", starts_on=str(sunday + timedelta(days=1)))
    runtime = MemoryRuntime(memory.store, prepare_timeout=2)
    for question, first in ((ctx.conversation_history[0]["content"], "Midterm week"),
                            ("Gelecek hafta seyahat planım nedir?", "Family trip"),
                            ("What about my vacation next week?", "Vacation")):
        result = json.loads(packet_json(await runtime.prepare(memory.context(question))))
        states = result["current_states"]
        assert first in {s["title"] for s in states}
        assert {s["title"] for s in states} == {"Midterm week", "Family trip", "Vacation"}
        assert all(s["starts_on"] == str(monday) and s["ends_on"] == str(sunday)
                   and s["timing"] == "upcoming" for s in states)


async def test_orion_strips_markdown_json_fences_and_aligns_verbatim_quote_offsets(memory):
    from app.services.iacon_worker import _parse_json_response, _align_evidence_spans

    # 1. Markdown-fenced JSON arrays/objects parse cleanly
    fenced = '```json\n[{"kind": "claim", "title": "Statistics I midterm score"}]\n```'
    assert _parse_json_response(fenced) == [{"kind": "claim", "title": "Statistics I midterm score"}]
    fenced_review = '```\n{"accept": true, "reason": "verbatim match"}\n```'
    assert _parse_json_response(fenced_review) == {"accept": True, "reason": "verbatim match"}

    # 2. Off-by-one offsets on a verbatim quote are deterministically aligned inside the slice
    source_text = "My accounting midterm result released: 100 out of 100!"
    candidate = {
        "kind": "claim",
        "evidence": [{"source_id": 42, "start": 35, "end": 55, "quote": "100 out of 100"}],
    }
    _align_evidence_spans(candidate, 42, source_text, 0, len(source_text))
    ev = candidate["evidence"][0]
    assert source_text[ev["start"]:ev["end"]] == "100 out of 100"

    # 3. Fabricated quote not present verbatim in the slice is NOT silently repaired
    fabricated = {
        "kind": "claim",
        "evidence": [{"source_id": 42, "start": 0, "end": 10, "quote": "95 out of 100"}],
    }
    _align_evidence_spans(fabricated, 42, source_text, 0, len(source_text))
    assert fabricated["evidence"][0]["start"] == 0 and fabricated["evidence"][0]["end"] == 10


def test_quotes_are_bound_to_real_spans_despite_whitespace_and_repeats():
    from app.services.iacon_worker import _align_evidence_spans
    text = "OWNER: ok send it\nAGENT: Sent.\nOWNER: ok send it\nTOOL gmail_send ->  id 18c2"
    near_second = {"evidence": [{"source_id": 9, "start": 30, "end": 31, "quote": "ok send it"}]}
    _align_evidence_spans(near_second, 9, text, 0, len(text))
    assert near_second["evidence"][0]["start"] == text.rindex("ok send it")
    spaced = {"evidence": [{"source_id": 9, "start": 0, "end": 1, "quote": "gmail_send -> id 18c2"}]}
    _align_evidence_spans(spaced, 9, text, 0, len(text))
    item = spaced["evidence"][0]
    assert text[item["start"]:item["end"]] == item["quote"] == "gmail_send ->  id 18c2"
    missing = {"evidence": [{"source_id": 9, "start": 0, "end": 3, "quote": "never said"}]}
    _align_evidence_spans(missing, 9, text, 0, len(text))
    assert missing["evidence"][0]["quote"] == "never said"


async def test_completed_call_is_charged_its_reported_usage(memory):
    client = FakeClient(["[]"])
    budget = await funded(memory, client)
    await budget.call(memory.context(), "settled", policy=effective(), system="x" * 4000, messages=[])
    status = await budget.status(1)
    reserved = status["calls"][0]["reserved_tokens"]
    assert reserved > 4000
    # FakeClient reports 10 input tokens: the allowance keeps only that.
    assert status["reservations"][0]["token_ceiling"] == 10
    assert status["reservations"][0]["calls"] == 1


async def test_a_transcript_slice_that_times_out_is_halved_not_retried(memory):
    text = "".join(f"line {i}: the owner said something worth remembering\n" for i in range(400))
    async with memory.sessions() as db, db.begin():
        source = await capture_source(db, user_id=1, source_key=f"transcript:{uuid4()}", content=text,
                                      source_role="transcript")
        sid = source.id
    budget = await funded(memory, FakeClient())
    class Policy:
        async def resolve(self, **kwargs):
            return effective()
    worker = Orion(Catalogue(memory.store), budget, Policy(), lambda stage: stage)
    await worker.enqueue(user_id=1, kind="reconcile", unique_key=str(sid),
                         payload={"source_id": sid, "start": 0, "end": len(text)})
    spans = []
    async def run(context, job):
        spans.append((job.payload["start"], job.payload["end"]))
        if job.payload["end"] - job.payload["start"] > 8000:
            raise TimeoutError()
        return {"status": "applied"}
    worker._run = run
    for _ in range(4):
        await worker.drain(memory.context())
    async with memory.sessions() as db:
        jobs = (await db.execute(select(IaconWork).where(IaconWork.kind == "reconcile"))).scalars().all()
    assert all(job.status == "done" for job in jobs)
    finished = sorted(s for s in spans if s[1] - s[0] <= 8000)
    # The pieces cover the whole transcript exactly once, each cut on a line boundary.
    assert finished[0][0] == 0 and finished[-1][1] == len(text)
    assert all(a[1] == b[0] for a, b in zip(finished, finished[1:]))
    assert all(text[end - 1] == "\n" for _, end in finished)


async def test_orion_writes_the_checkin_himself_and_holds_it_when_he_cannot(memory):
    today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
    catalogue = Catalogue(memory.store)
    old_date = today - timedelta(days=3)
    record = await command(memory, "Neighbour noise evidence gatherer", kind="state", title="neighbour-noise",
        payload={"summary": "Owner considering an evidence gatherer", "status": "waiting",
                 "verified_on": str(old_date), "review_on": str(old_date),
                 "question": "Is the owner proceeding with the gatherer?"})
    await catalogue.apply(1, record)
    async with memory.sessions() as db, db.begin():
        db.add(TelegramOwner(user_id=1, sender_id=456))
        db.add(TelegramLink(user_id=1, agent_id="orion", chat_id=456))
    outbound = []

    class NativeDelivery:
        def token(self, agent):
            return "fixture"

        async def telegram(self, agent, method, payload):
            outbound.append(payload)
            return {"message_id": 90}

    budget = await funded(memory, FakeClient(), telegram_enabled=True, quiet_start=0, quiet_end=0)
    config = SimpleNamespace(iacon_telegram_token="", iacon_telegram_chat_id=0, iacon_telegram_owner_id=0,
        telegram_owner_id=0, owner_timezone="Europe/Istanbul")
    followups = TelegramFollowups(catalogue, budget, config, deliveries=NativeDelivery())
    briefs = []

    async def cannot(context, work_id, brief):
        raise ValueError("model unreachable")

    async def writes(context, work_id, brief):
        briefs.append(brief)
        return "Three days ago you were weighing a noise recorder. Did you go ahead with it?"
    try:
        followups.compose = cannot
        assert (await followups.send_due(memory.context()))["status"] == "compose_failed"
        assert not outbound  # Nothing robotic goes out in its place.
        followups.compose = writes
        assert (await followups.send_due(memory.context()))["status"] == "sent"
        assert outbound[0]["text"] == "Three days ago you were weighing a noise recorder. Did you go ahead with it?"
        assert "[Iacon:" not in outbound[0]["text"]
        assert briefs[0]["review_question"] == "Is the owner proceeding with the gatherer?"
        assert briefs[0]["owner_words"]
    finally:
        await followups.close()
