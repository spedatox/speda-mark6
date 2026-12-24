# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alive-recall Phase 1: configurable memory, cacheable prompt layout, degrade instead of blank."""
import asyncio
import hashlib

from app.config import Settings, settings
from app.config_schema import catalog
from app.core.orchestrator import AgentOrchestrator
from app.core.surface import with_turn_context
from app.schemas.memory_runtime import MemoryBudget
from app.services.llm_protocol import request_body
from app.services.memory_runtime import MemoryRuntime, packet_json

CORE = "The owner studies computer engineering in Ankara and his family home is in Bursa."


async def _slow(*args, **kwargs):
    await asyncio.sleep(5)


# These exercise the turn packet's own fallback; with the owner model on, core facts
# travel in the owner model instead (see test_alive_recall_phase2).
PACKET_ONLY = Settings(memory_owner_model_enabled=False)


async def test_standing_context_survives_a_timed_out_read(memory):
    await memory.seed(CORE, kind="core", title="Owner", key="core:owner", aliases=())
    runtime = MemoryRuntime(memory.store, settings=PACKET_ONLY)
    first = await runtime.prepare(memory.context("what should I cook tonight"))
    assert CORE in packet_json(first)

    runtime.prepare_timeout = 0.4
    memory.store.read = _slow
    degraded = await runtime.prepare(memory.context("anything new?"))
    assert degraded.status == "degraded"
    assert degraded.coverage == "standing_only"
    assert CORE in packet_json(degraded)
    assert "standing context only" in packet_json(degraded)


async def test_standing_context_is_withheld_once_memory_changed(memory):
    source_id, _ = await memory.seed(CORE, kind="core", title="Owner", key="core:owner", aliases=())
    runtime = MemoryRuntime(memory.store, settings=PACKET_ONLY)
    await runtime.prepare(memory.context("hello"))
    await memory.store.revoke(memory.context(), source_id)

    runtime.prepare_timeout = 0.4
    memory.store.read = _slow
    packet = await runtime.prepare(memory.context("hello again"))
    assert packet.status == "deadline"
    assert CORE not in packet_json(packet)


async def test_standing_context_respects_the_setting(memory):
    await memory.seed(CORE, kind="core", title="Owner", key="core:owner", aliases=())
    runtime = MemoryRuntime(memory.store, settings=Settings(memory_standing_fallback_enabled=False,
                                                                memory_owner_model_enabled=False))
    await runtime.prepare(memory.context("hello"))
    runtime.prepare_timeout = 0.4
    memory.store.read = _slow
    packet = await runtime.prepare(memory.context("hello again"))
    assert packet.status == "deadline"
    assert not packet.blocks


def test_memory_limits_come_from_settings(memory):
    configured = Settings(memory_prepare_deadline_ms=900, memory_lookup_deadline_ms=1500,
                          memory_turn_deadline_ms=20000, memory_lookup_batches_per_turn=3,
                          memory_semantic_threshold=0.3)
    runtime = MemoryRuntime(memory.store, settings=configured)
    assert (runtime.prepare_timeout, runtime.lookup_timeout, runtime.turn_seconds) == (0.9, 1.5, 20.0)
    assert runtime.lookup_batches == 3 and runtime.semantic_threshold == 0.3
    budget = MemoryBudget()
    assert (budget.automatic_limit, budget.lookup_limit, budget.turn_limit) == (
        settings.memory_automatic_budget_bytes, settings.memory_lookup_budget_bytes, settings.memory_turn_budget_bytes)


def test_every_memory_and_cache_setting_reaches_the_client_catalog():
    groups = {group["id"]: {field["key"] for field in group["fields"]} for group in catalog()}
    memory_keys = {key for key in Settings.model_fields if key.startswith("memory_")}
    assert memory_keys <= groups["memory"]
    assert {"llm_prompt_caching_enabled", "llm_turn_context_in_message"} <= groups["providers"]


def test_turn_context_rides_with_the_current_owner_message():
    history = [{"role": "user", "content": "earlier question"},
               {"role": "assistant", "content": [{"type": "text", "text": "earlier answer"}]},
               {"role": "user", "content": "plan my week"},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "calendar", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "busy"}]}]
    carried = with_turn_context(history, "\nCurrent date and time: Monday")
    assert carried[:2] == history[:2] and carried[3:] == history[3:]
    assert carried[2]["content"][0] == {"type": "text", "text": "plan my week"}
    assert "<turn_context>" in carried[2]["content"][1]["text"]
    assert history[2]["content"] == "plan my week"
    assert with_turn_context([{"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t", "content": "x"}]}], "clock") is None


class _Policy:
    def __init__(self, protocol, ref):
        self.spec = type("Spec", (), {"protocol": protocol, "ref": ref, "vision": True})()
        self.wire = {}


def _history():
    return [{"role": "user", "content": "first"},
            {"role": "assistant", "content": [{"type": "text", "text": "reply"}]},
            {"role": "user", "content": [{"type": "text", "text": "now"}, {"type": "text", "text": "<turn_context>x"}]}]


def test_anthropic_marks_stable_prefix_and_history_breakpoints():
    system = [{"type": "text", "text": "instructions", "cache": True}, {"type": "text", "text": "step note"}]
    body = request_body(_Policy("anthropic", "anthropic:claude"), system, _history(), [], 1000)
    assert body["system"][0] == {"type": "text", "text": "instructions", "cache_control": {"type": "ephemeral"}}
    assert "cache_control" not in body["system"][1]
    assert body["messages"][1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert body["messages"][2]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in body["messages"][0]["content"][-1]
    marks = sum("cache_control" in block for block in body["system"]) + sum(
        "cache_control" in block for message in body["messages"] for block in message["content"])
    assert marks <= 4


def test_other_providers_receive_plain_text_prefix():
    system = [{"type": "text", "text": "instructions", "cache": True}]
    body = request_body(_Policy("chat", "deepseek:chat"), system, _history(), [], 1000)
    assert body["messages"][0] == {"role": "system", "content": "instructions"}
    assert "cache_control" not in str(body)


def _context(memory, prompt, stable):
    ctx = memory.context("plan my week")
    ctx.extra["prompt_stable"] = {"chars": len(stable), "sha256": hashlib.sha256(stable.encode()).hexdigest()}
    return ctx


def test_cacheable_prompt_splits_on_a_verified_boundary(memory):
    stable, turn = "stable instructions", "\nCurrent date and time: Monday"
    ctx = _context(memory, stable + turn, stable)
    system, wire = AgentOrchestrator._cacheable_prompt(ctx, stable + turn, stable + turn + "\nstep", ctx.conversation_history)
    assert system.segments == ({"type": "text", "text": stable, "cache": True},)
    assert "Current date and time: Monday" in wire[-1]["content"][-2]["text"]
    assert "step" in wire[-1]["content"][-1]["text"]
    assert ctx.conversation_history[-1]["content"] == "plan my week"


def test_step_guidance_leaves_everything_before_it_byte_identical(memory):
    """A tool loop only extends the request, so each step can reuse the one before it."""
    stable, turn = "stable instructions", "\nCurrent date and time: Monday"
    ctx = _context(memory, stable + turn, stable)
    messages, sent = list(ctx.conversation_history), []
    for step in range(3):
        extra = f"\n<executive_decision>{step}</executive_decision>" if step else ""
        system, wire = AgentOrchestrator._cacheable_prompt(ctx, stable + turn, stable + turn + extra, messages)
        body = request_body(_Policy("chat", "zai:glm"), system, wire, [], 1000)["messages"]
        assert ("<executive_decision>" in str(body[-1])) == bool(step)
        sent.append([m for m in body if "<step_guidance>" not in str(m)])
        messages = [*messages, {"role": "assistant", "content": [
            {"type": "tool_use", "id": f"t{step}", "name": "calendar", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{step}", "content": "busy"}]}]
    assert sent[1][:len(sent[0])] == sent[0] and sent[2][:len(sent[1])] == sent[1]


def test_anthropic_never_marks_step_guidance_cacheable():
    from app.core.surface import with_step_guidance
    history = [*_history(), {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "a", "input": {}}]},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]}]
    body = request_body(_Policy("anthropic", "anthropic:claude"), "instructions",
                        with_step_guidance(history, "step"), [], 1000)
    result, note = body["messages"][-1]["content"]
    # A list system prompt is what turns history marks on; a plain one leaves them off.
    assert "cache_control" not in note and "cache_control" not in result
    body = request_body(_Policy("anthropic", "anthropic:claude"), [{"type": "text", "text": "instructions", "cache": True}],
                        with_step_guidance(history, "step"), [], 1000)
    result, note = body["messages"][-1]["content"]
    assert result["cache_control"] == {"type": "ephemeral"} and "cache_control" not in note


def test_cacheable_prompt_falls_back_when_the_prefix_changed(memory):
    ctx = _context(memory, "", "stable instructions")
    prompt = "other instructions\nclock"
    system, _ = AgentOrchestrator._cacheable_prompt(ctx, prompt, prompt, ctx.conversation_history)
    assert system == prompt
