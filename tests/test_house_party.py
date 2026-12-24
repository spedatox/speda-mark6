"""House Party on the Coordinator: the whole roster, side by side, in the owner's war room only."""
import asyncio
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest

from app.core import runtime_state
from app.models.coordination import CoordinationRun, Room
from app.schemas.client_compat import ClientChat
from app.services.client_compat import ClientCompatibility
from tests.conftest import model_input
from tests.test_coordination import ScriptedClient, reply, setup, tool
from tests.test_heartbreaker_rooms import completed, frames


@pytest.fixture(autouse=True)
def ui_state(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime_state, "_STATE_FILE", tmp_path / "ui-state.json")
    monkeypatch.setattr(runtime_state, "_cache", None)


class Roster(ScriptedClient):
    """The lead asks every colleague at once. Colleague calls meet at a barrier to prove they overlap."""

    def __init__(self, colleagues, together, fail=None):
        super().__init__([])
        self.lead = [tool(*({"action": "address", "agent_id": a, "message": f"Your part, {a}."} for a in colleagues)),
                     reply("Everyone, take your part."), reply("Here is the conclusion.")]
        self.active = self.peak = 0
        self.together, self.fail, self.full = together, fail, asyncio.Event()

    @asynccontextmanager
    async def stream_message(self, **args):
        asked = str(args["messages"][-1]["content"])
        if "Your part, " not in asked or "peer_replies" in asked:
            self.script = [self.lead.pop(0)]
            async with super().stream_message(**args) as stream:
                yield stream
            return
        self.active += 1
        self.peak = max(self.peak, self.active)
        if self.active >= self.together:
            self.full.set()
        await asyncio.wait_for(self.full.wait(), 20)
        await asyncio.sleep(.05)
        self.active -= 1
        broken = self.fail and f"Your part, {self.fail}." in asked
        self.script = [RuntimeError("provider down") if broken else reply("My findings.")]
        async with super().stream_message(**args) as stream:
            yield stream


def use(bits, client):
    bits.client = bits.engine._client = bits.budget.client = client
    async def judge(**_):
        raise RuntimeError("No background judge in this test")
    client.create_message = judge


async def test_engaged_war_room_mobilises_everyone_side_by_side_and_returns_once(memory):
    bits = await setup(memory, [])
    colleagues = [a for a in bits.profiles.profiles if a != "speda"]
    client = Roster(colleagues, 4)
    use(bits, client)
    runtime_state.set_house_party(True, "Win the launch")
    adapter = ClientCompatibility(bits.coordinator)
    turn = await completed(bits, adapter, "warroom", message="Get us ready")
    run = await bits.coordinator.inspect_run(1, turn["run_id"])
    assert run["status"] == "succeeded"
    assert client.peak == 4  # Half of the eight call slots, so their workers still have room.
    spoken = [f["data"]["speaker"] for f in await frames(adapter, turn["request_id"])
              if f["type"] == "room_event" and f["data"]["kind"] == "message"]
    assert spoken[0] == spoken[-1] == "speda" and sorted(spoken[1:-1]) == sorted(colleagues)
    assert not client.lead
    first, colleague = model_input(client.calls[0]), next(
        model_input(c) for c in client.calls if "Your part, " in str(c["messages"][-1]["content"]))
    assert "mission commander" in first and "Win the launch" in first
    assert "on station" in colleague and "mission commander" not in colleague
    async with memory.sessions() as db:
        saved = await db.get(CoordinationRun, turn["run_id"])
        # The effort grows. The owner's money and token settings do not.
        assert saved.limits["run"]["contributions"] == 32
        assert saved.limits["run"]["microdollars"] == bits.spending.run.microdollars
        assert saved.limits["run"]["tokens"] == bits.spending.run.tokens
    await bits.coordinator.shutdown()


async def test_first_round_summons_dismissed_colleagues_and_later_rounds_respect_a_dismissal(memory):
    bits = await setup(memory, [reply("Ready."), reply("Assembled."), reply("Continuing.")])
    adapter = ClientCompatibility(bits.coordinator)
    turn = await completed(bits, adapter, "warroom", message="Hello")
    async def members():
        mapping, _ = await adapter.resolve(1, turn["request_id"])
        async with memory.sessions() as db:
            return (await db.get(Room, mapping.room_id)).members
    async def dismiss():
        mapping, _ = await adapter.resolve(1, turn["request_id"])
        async with memory.sessions() as db, db.begin():
            room = await db.get(Room, mapping.room_id)
            room.members = [m for m in room.members if m != "atomix"]
    await dismiss()
    runtime_state.set_house_party(True)
    await completed(bits, adapter, "warroom", message="Assemble", session_id=turn["session_id"])
    assert "atomix" in await members()
    await dismiss()
    await completed(bits, adapter, "warroom", message="Go on", session_id=turn["session_id"])
    assert "atomix" not in await members()
    await bits.coordinator.shutdown()


@pytest.mark.parametrize("agent,engaged", [("speda", True), ("warroom", False)])
async def test_ordinary_rooms_and_a_stood_down_war_room_are_unchanged(memory, agent, engaged):
    bits = await setup(memory, [reply("Hello.")])
    runtime_state.set_house_party(engaged)
    turn = await completed(bits, ClientCompatibility(bits.coordinator), agent, message="Hello")
    async with memory.sessions() as db:
        run = await db.get(CoordinationRun, turn["run_id"])
        assert "house_party" not in run.policy and run.limits["run"]["contributions"] == 6
    assert "HOUSE PARTY" not in model_input(bits.client.calls[0])
    await bits.coordinator.shutdown()


async def test_one_failed_speaker_does_not_discard_the_others(memory):
    bits = await setup(memory, [])
    client = Roster(["ultron", "atomix", "orion"], 3, fail="atomix")
    use(bits, client)
    runtime_state.set_house_party(True)
    adapter = ClientCompatibility(bits.coordinator)
    turn = await completed(bits, adapter, "warroom", message="Go")
    assert (await bits.coordinator.inspect_run(1, turn["run_id"]))["status"] not in {"succeeded", "running"}
    spoken = {f["data"]["speaker"] for f in await frames(adapter, turn["request_id"])
              if f["type"] == "room_event" and f["data"]["kind"] == "message"}
    assert {"ultron", "orion"} <= spoken
    await bits.coordinator.shutdown()


async def test_stopping_the_run_stops_every_speaker(memory):
    bits = await setup(memory, [])
    client = Roster(["ultron", "atomix", "orion"], 99)
    use(bits, client)
    runtime_state.set_house_party(True)
    adapter = ClientCompatibility(bits.coordinator)
    turn = await adapter.start(1, "warroom", ClientChat(message="Go", request_id=str(uuid4())))
    task = bits.coordinator.live[turn["run_id"]]
    async with asyncio.timeout(20):
        while client.active < 3:
            await asyncio.sleep(.05)
    await bits.coordinator.cancel(1, turn["run_id"])
    await asyncio.wait([task], timeout=20)
    assert task.done() and not bits.coordinator.replies
    await bits.coordinator.shutdown()
