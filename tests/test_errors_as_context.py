"""Turns never die on an error: the agent reads it and reports it to the owner."""
import json

from app.schemas.coordination import CreateRoom
from app.schemas.llm import Block, LLMMessage, ProviderError
from tests.test_coordination import reply, send, setup


async def breaks(args, context):
    raise ProviderError("tool_outcome_unknown", "An earlier tool execution has an unknown outcome")


def breaker_call():
    return LLMMessage([Block(type="tool_use", id="b1", name="collaborate",
                             input={"action": "address", "agent_id": "optimus", "message": "Save it"})], "tool_use")


def last_user_texts(call):
    content = call["messages"][-1]["content"]
    return json.dumps(content, ensure_ascii=False)


async def test_a_failing_tool_is_a_result_the_agent_answers_from(memory):
    bits = await setup(memory, [breaker_call(), reply("That change hit tool_outcome_unknown; I checked and nothing was saved.")])
    bits.engine._registry._skills["collaborate"].execute = breaks
    try:
        room = await bits.coordinator.create(1, CreateRoom())
        result = await send(bits, room, "Save it")
        # The step answers; the run stays "reconciling" only while the unknown call is unverified.
        assert result["steps"][0]["status"] == "succeeded"
        assert len(bits.client.calls) == 2
        sent = last_user_texts(bits.client.calls[1])
        assert "tool_error" in sent and "tool_outcome_unknown" in sent and "is_error" in sent
        assert "tool_outcome_unknown" in result["steps"][0]["result"]
    finally:
        await bits.coordinator.shutdown()


async def test_repeated_model_failure_becomes_a_tool_less_report(memory):
    failure = ProviderError("http_500", "upstream exploded")
    bits = await setup(memory, [failure, failure, reply("The model provider failed twice (http_500).")])
    try:
        room = await bits.coordinator.create(1, CreateRoom())
        result = await send(bits, room, "Plan my day")
        # The step answers; the run may stay "reconciling" only for the failed paid calls' accounting.
        assert result["steps"][0]["status"] == "succeeded"
        final = bits.client.calls[-1]
        assert final["tools"] == []
        assert "[Turn error" in last_user_texts(final) and "http_500" in last_user_texts(final)
        assert "http_500" in result["steps"][0]["result"]
    finally:
        await bits.coordinator.shutdown()


async def test_an_unreachable_model_still_leaves_the_owner_a_debuggable_answer(memory):
    failure = ProviderError("http_503", "provider unavailable")
    bits = await setup(memory, [failure, failure, failure])
    try:
        room = await bits.coordinator.create(1, CreateRoom())
        result = await send(bits, room, "hey")
        answer = result["steps"][0]["result"]
        assert "couldn't finish" in answer and "http_503" in answer and "provider unavailable" in answer
    finally:
        await bits.coordinator.shutdown()
