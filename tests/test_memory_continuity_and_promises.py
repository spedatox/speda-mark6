"""The roots behind chat 2467: stale recall, wrong clocks, silent tool deaths, empty promises."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.core.registry import CapabilityRegistry
from app.services.memory_runtime import MemoryRuntime
from app.services.owner_time import owner_iso
from app.services.promise_guard import enforcement_note, turn_actions, unbacked_promises
from app.skills.base import Skill
from tests.test_history_lookup import seed


def test_stored_utc_reads_in_the_owners_zone_with_its_offset():
    # 00:04 UTC is 03:04 in Istanbul — the night the agent got wrong.
    assert owner_iso(datetime(2026, 12, 11, 0, 4), "Europe/Istanbul") == "2026-12-11T03:04+03:00"
    assert owner_iso("2026-12-11T00:04:00", "Europe/Istanbul") == "2026-12-11T03:04+03:00"
    assert owner_iso(None, "Europe/Istanbul") == ""


async def test_latest_conversation_arrives_by_recency_whatever_the_new_message_says(memory):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    _, old, _ = await seed(memory, "hey bud", stamp=now - timedelta(days=40))
    _, snow, _ = await seed(memory, "Classes are cancelled tomorrow because of snow.", stamp=now - timedelta(hours=9))
    _, night, _ = await seed(memory, "I won't wake up at 07:45.", stamp=now - timedelta(hours=8))
    runtime = MemoryRuntime(memory.store)
    context = memory.context("hey bud")
    rows, coverage, _ = await runtime._recent(context, "hey bud", 5)
    tail = [row["message_id"] for row in rows if row.get("continuity") == "latest_conversation"]
    assert tail == [snow, night]  # in conversation order, oldest first
    assert old not in tail
    assert coverage == "recent_episodes"
    assert rows[0]["recorded_at"].endswith("+03:00")


class FakeAuditor:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def create_message(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.answer)])


async def test_a_promise_with_no_action_behind_it_goes_back_to_the_agent(memory):
    context = memory.context()
    auditor = FakeAuditor(json.dumps({"unbacked": [{"quote": "I'll treat last night as today-after-midnight",
                                                    "kind": "standing_change", "needs": "save a memory record"}]}))
    found = await unbacked_promises(auditor, context, "Noted — I'll treat last night as today-after-midnight.", [])
    assert found and found[0]["kind"] == "standing_change"
    assert auditor.calls[0]["role"] == "background" and auditor.calls[0]["tools"] == []
    note = enforcement_note(found)
    assert "today-after-midnight" in note and "tool" in note
    assert "create nothing" in note and "ask" in note  # volunteered check-ins become a question


async def test_the_audit_never_blocks_a_reply(memory):
    class Broken:
        async def create_message(self, **kwargs):
            raise TimeoutError

    assert await unbacked_promises(Broken(), memory.context(), "I'll remind you tomorrow.", []) == []
    assert await unbacked_promises(FakeAuditor("not json"), memory.context(), "Done.", []) == []
    assert await unbacked_promises(object(), memory.context(), "Done.", []) == []


def test_turn_actions_pair_each_call_with_its_result():
    messages = [
        {"role": "user", "content": "earlier turn"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "calendar_delete_event",
                                           "input": {"event_id": "x"}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "Deleted."}]},
    ]
    assert turn_actions(messages, 1) == [{"tool": "calendar_delete_event", "input": '{"event_id": "x"}',
                                          "result": "Deleted."}]
    assert turn_actions(messages, 3) == []


async def test_a_crashing_tool_answers_the_agent_instead_of_ending_the_turn(memory):
    class Crashes(Skill):
        name, read_only = "save_thing", False
        description = "Saves a thing. Test double. Use it in tests. Returns nothing useful."
        input_schema = {"type": "object"}

        async def execute(self, args, context):
            raise KeyError("lat")

    registry = CapabilityRegistry(memory.sessions)
    await registry.register_skill(Crashes())
    result = json.loads(await registry.execute("save_thing", {}, memory.context()))
    assert result["status"] == "tool_error" and "KeyError" in result["error"]
    assert result["outcome"].startswith("unknown")
