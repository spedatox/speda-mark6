# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alive-recall Phase 2: the always-on, cached L0 owner model."""
import asyncio
import hashlib

from app.config import Settings
from app.core.orchestrator import AgentOrchestrator
from app.services.anthropic_client import _cache_prefix
from app.services.llm_protocol import request_body
from app.services.memory_runtime import MemoryRuntime, packet_json
from app.services.owner_model import OwnerModel

CORE = "The owner studies computer engineering in Ankara and keeps Fridays free of meetings."
PERSON = "Ilayda is the owner's sister; she lives in Izmir and works as an architect."
PROJECT = "Speda is the owner's personal assistant project; the backend runs on Contabo."


async def _seed_all(memory):
    core_id, _ = await memory.seed(CORE, kind="core", title="Owner", key="iacon:core-1", aliases=())
    person_id, _ = await memory.seed(PERSON, kind="person", title="Ilayda", key="iacon:person-1")
    await memory.seed(PROJECT, kind="project", title="Speda", key="iacon:project-1", aliases=("SPEDA",))
    return core_id, person_id


async def test_owner_model_holds_identity_people_and_projects_byte_stable(memory):
    await _seed_all(memory)
    model = OwnerModel(memory.store)
    first = await model.get(memory.context("hi"))
    assert CORE in first.text and "Ilayda (İlayda)" in first.text and "Speda (SPEDA)" in first.text
    assert first.text.index("## Identity") < first.text.index("## People") < first.text.index("## Projects")
    assert all(f"[{handle}]" in first.text for handle in first.handles)
    model.cache.clear()  # a rebuild from the same epoch gives the same bytes
    assert (await model.get(memory.context("other turn"))).text == first.text


async def test_owner_model_drops_a_revoked_fact_at_once(memory):
    _, person_id = await _seed_all(memory)
    model = OwnerModel(memory.store)
    assert PERSON in (await model.get(memory.context())).text
    await memory.store.revoke(memory.context(), person_id)
    after = await model.get(memory.context())
    assert PERSON not in after.text and CORE in after.text


async def test_owner_model_stays_within_its_budget(memory):
    await _seed_all(memory)
    small = Settings(memory_owner_model_budget_bytes=len(CORE) + 420)
    block = await OwnerModel(memory.store, settings=small).get(memory.context())
    assert len(block.text.encode()) <= small.memory_owner_model_budget_bytes
    assert block.omitted >= 1 and CORE in block.text


async def test_owner_model_can_be_turned_off(memory):
    await _seed_all(memory)
    runtime = MemoryRuntime(memory.store, settings=Settings(memory_owner_model_enabled=False))
    ctx = memory.context("what is my schedule")
    packet = await runtime.prepare(ctx)
    assert ctx.extra["owner_model"] is None
    assert CORE in packet_json(packet)  # turn recall still carries core facts itself


async def test_owner_model_is_additive_to_turn_recall(memory):
    await _seed_all(memory)
    runtime = MemoryRuntime(memory.store)
    ctx = memory.context("what is my schedule")
    packet = await runtime.prepare(ctx)
    assert CORE in ctx.extra["owner_model"].text
    assert CORE in packet_json(packet)  # full evidence stays in turn recall until Phase 4 dedup


async def test_owner_model_survives_a_stalled_turn_recall(memory):
    await _seed_all(memory)
    runtime = MemoryRuntime(memory.store)
    runtime.prepare_timeout = 0.4

    async def stalled(*args, **kwargs):
        await asyncio.sleep(5)
    memory.store.read = stalled
    ctx = memory.context("anything new?")
    await runtime.prepare(ctx)
    assert CORE in ctx.extra["owner_model"].text and PERSON in ctx.extra["owner_model"].text


async def test_owner_model_snapshot_for_the_editors(memory):
    await _seed_all(memory)
    snap = await OwnerModel(memory.store).snapshot(1, "Europe/Istanbul")
    assert snap["enabled"] and snap["available"] and snap["bytes"] > 0
    assert {(i["kind"], i["stable_key"]) for i in snap["items"]} == {
        ("core", "iacon:core-1"), ("person", "iacon:person-1"), ("project", "iacon:project-1")}


def test_owner_model_gets_its_own_cached_segment(memory):
    stable, owner, turn = "stable instructions", "\n<owner_model>\nfacts\n</owner_model>\n", "\nclock"
    ctx = memory.context("plan my week")
    ctx.extra["prompt_stable"] = {"chars": len(stable), "owner_chars": len(owner),
                                  "sha256": hashlib.sha256((stable + owner).encode()).hexdigest()}
    live = stable + owner + turn
    system, wire = AgentOrchestrator._cacheable_prompt(ctx, live, live, ctx.conversation_history)
    assert system.segments == ({"type": "text", "text": stable, "cache": True},
                               {"type": "text", "text": owner.strip("\n"), "cache": True})
    assert "clock" in wire[-1]["content"][-1]["text"]


class _Policy:
    spec = type("Spec", (), {"protocol": "anthropic", "ref": "anthropic:claude", "vision": True})()
    wire = {}


def _marks(body):
    return (sum("cache_control" in b for b in body["system"])
            + sum("cache_control" in b for m in body["messages"] for b in m["content"])
            + sum("cache_control" in t for t in body.get("tools", [])))


def test_breakpoints_never_exceed_anthropics_limit():
    history = [{"role": "user", "content": "first"},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "x", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]},
               {"role": "assistant", "content": [{"type": "text", "text": "reply"}]},
               {"role": "user", "content": "now"},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "u", "name": "x", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u", "content": "ok"}]}]
    tools = [{"name": "x", "description": "d", "input_schema": {"type": "object"}}]
    for cached in (1, 2, 3):
        system = [{"type": "text", "text": f"segment {i}", "cache": True} for i in range(cached)]
        body = _cache_prefix(request_body(_Policy(), system, history, tools, 1000))
        assert _marks(body) <= 4
        assert "cache_control" not in body["tools"][-1]  # the system marks already cover the tools
        assert "cache_control" in body["system"][-1]  # the latest stable segment is always marked
    plain = _cache_prefix({"system": "text", "tools": [dict(tools[0])], "messages": []})
    assert "cache_control" in plain["tools"][-1]
