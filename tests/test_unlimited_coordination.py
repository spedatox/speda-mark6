import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from sqlalchemy import select

from app.schemas.coordination import CreateRoom, RoomInput, SpendingPolicy
from app.services.coordination_budget import call_deadline, run_expired, run_seconds, run_timeout
from tests.test_coordination import setup, reply


async def test_zero_seconds_run_finishes_without_aggregate_deadline(memory):
    bits = await setup(memory, [reply("Finished the assigned work.")])
    version, policy = await bits.budget.policy(1)
    policy.run.seconds = 0
    await bits.budget.save(1, version, policy)
    room = await bits.coordinator.create(1, CreateRoom(lead="scourge"))
    started = await bits.coordinator.start(
        1, room["id"], RoomInput(input_id="unlimited", message="Finish the mission")
    )
    await bits.coordinator.live[started["run_id"]]
    result = await bits.coordinator.inspect_run(1, started["run_id"])
    assert result["status"] == "succeeded"
    assert result["deadline"] == 0
    assert len(bits.client.calls) == 1
    await bits.coordinator.shutdown()


def test_zero_deadline_disables_only_aggregate_timer():
    run = SimpleNamespace(deadline=0)
    assert SpendingPolicy(run={"seconds": 0}).run.seconds == 0
    assert not run_expired(run)
    assert run_timeout(run) is None
    assert call_deadline(run) > 0


def test_a_time_limit_cuts_replies_only_while_limits_are_enforced():
    assert run_seconds(SpendingPolicy(enforce_limits=False, run={"seconds": 300})) == 0
    assert run_seconds(SpendingPolicy(enforce_limits=True, run={"seconds": 300})) == 300


async def test_the_next_turn_knows_what_a_cut_off_turn_did(memory):
    from app.models.coordination import AgentStep, RoomEvent
    bits = await setup(memory, [reply("Chapter 7 is already filed.")])
    room = await bits.coordinator.create(1, CreateRoom(lead="ultron"))
    answer, reached = bits.client.stream_message, asyncio.Event()

    @asynccontextmanager
    async def hang(**_):
        reached.set()
        await asyncio.Event().wait()
        yield
    bits.client.stream_message = hang
    started = await bits.coordinator.start(1, room["id"], RoomInput(input_id="one", message="Build all chapters"))
    task = bits.coordinator.live[started["run_id"]]
    await asyncio.wait_for(reached.wait(), 20)
    await bits.coordinator.cancel(1, started["run_id"])
    await asyncio.gather(task, return_exceptions=True)
    bits.client.stream_message = answer
    async with memory.sessions() as db, db.begin():
        step = (await db.execute(select(AgentStep).where(AgentStep.run_id == started["run_id"]))).scalar_one()
        for number, (kind, payload) in enumerate([  # what the turn had already said and done
                ("delta", {"text": "Three more chapters to forge."}),
                ("tool", {"data": {"id": "c1", "name": "hq_create", "input": {"title": "Ch 7"}}}),
                ("tool_result", {"data": {"id": "c1", "result": '{"status": "created"}'}})], 9000):
            db.add(RoomEvent(room_id=room["id"], sequence=number, run_id=step.run_id, step_id=step.id,
                             speaker="ultron", kind=kind, payload=payload))
    again = await bits.coordinator.start(1, room["id"], RoomInput(input_id="two", message="What happened?"))
    if task := bits.coordinator.live.get(again["run_id"]):
        await task
    sent = str(bits.client.calls[-1]["messages"])
    assert "unfinished_turn" in sent and "Three more chapters" in sent and "hq_create" in sent
    await bits.coordinator.shutdown()
