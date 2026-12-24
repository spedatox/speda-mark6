"""A second executor shares OperationWaits with the host without sharing its state."""
import asyncio
import hashlib
import json

import pytest
from sqlalchemy import select

from app.models.operation_wait import ExecutorCursor, ExecutorInbox, OperationBinding
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block, LLMMessage
from app.services.coordination_budget import digest
from app.services.operation_waits import OperationWaits
from app.skills.base import Skill
from tests.test_coordination import setup, reply


class ProbeExecutor:
    executor = 'probe:device-one'
    waiting_text = 'Waiting for the probe.'
    pending_text = 'The probe has not answered yet.'

    def __init__(self, dispatch_reply=None, status_reply=None):
        self.dispatched = []
        self.status_calls = []
        self.dispatch_reply = dispatch_reply or {'status': 'accepted'}
        self.status_reply = status_reply or {'status': 'accepted'}

    def identity(self, args, context):
        return hashlib.sha256(f'{context.request_id}:{context.tool_call_id}'.encode()).hexdigest()[:32]

    def is_inspection(self, args):
        return False

    def presentation(self, state, reply=None):
        return {}

    async def dispatch(self, args, context):
        self.dispatched.append(args)
        return self.dispatch_reply

    async def status(self, binding):
        self.status_calls.append(binding.operation_id)
        return self.status_reply


class ProbeSkill(Skill):
    # Orion's frozen profile authorizes `system_ops`; the probe takes that slot so
    # the real registry authorization path runs without altering a profile.
    name = 'system_ops'
    resumable_operations = True
    memoize = False
    description = 'Test-only probe executed by an external device executor and resumed when it reports back.'
    input_schema = {'type': 'object', 'properties': {'what': {'type': 'string'}},
                    'required': ['what'], 'additionalProperties': False}

    def __init__(self, executor):
        self.executor = executor

    async def execute(self, args, context):
        return await context.coordination.operation_waits.submit(args, context, executor=self.executor)


async def start_probe(memory, monkeypatch, executor):
    request = LLMMessage([Block(type='tool_use', id='probe-one', name='system_ops', input={'what': 'battery'})],
        'tool_use', continuation={'type': '_provider_state', 'origin': 'kimi:kimi-k2.6', 'protocol': 'chat', 'payload': {}})
    bits = await setup(memory, [request, reply('Battery is fine.')])
    await bits.engine._registry.register_skill(ProbeSkill(executor))
    waits = bits.coordinator.operation_waits = OperationWaits(bits.coordinator, executors=[executor])
    async def host(*_):
        raise AssertionError('the host broker must not be contacted for a device operation')
    monkeypatch.setattr('app.services.host_operations.host_operation', host)
    room = await bits.coordinator.create(1, CreateRoom(lead='orion', members=['orion']))
    started = await bits.coordinator.start(1, room['id'], RoomInput(input_id='probe', message='How is the battery?'))
    await bits.coordinator.live[started['run_id']]
    await asyncio.sleep(0)
    async with memory.sessions() as db:
        binding = (await db.scalars(select(OperationBinding))).one()
    result = {'status': 'ok', 'battery': 81}
    event = dict(schema_version=1, executor=executor.executor, event_id='probe-event-one', sequence=1,
        operation_id=binding.operation_id, fingerprint=binding.fingerprint, state_version=1,
        result=result, result_hash=digest(result))
    return bits, waits, started['run_id'], binding, event


async def test_device_executor_suspends_and_resumes_under_its_own_cursor(memory, monkeypatch):
    executor = ProbeExecutor()
    bits, waits, run_id, binding, event = await start_probe(memory, monkeypatch, executor)
    assert binding.executor == executor.executor
    assert executor.dispatched == [{'what': 'battery'}]
    assert (await bits.coordinator.inspect_run(1, run_id))['status'] == 'waiting_operations'

    assert await waits.accept(event) == 1
    assert await waits.accept(event) == 1
    await waits.drain()
    await bits.coordinator.live[run_id]
    assert (await bits.coordinator.inspect_run(1, run_id))['status'] == 'succeeded'
    assert len(executor.dispatched) == 1
    pairs = [b for m in bits.client.calls[1]['messages'] if isinstance(m['content'], list)
             for b in m['content'] if b['type'] == 'tool_result']
    assert len(pairs) == 1 and json.loads(pairs[0]['content'])['battery'] == 81

    async with memory.sessions() as db:
        assert (await db.get(ExecutorCursor, executor.executor)).sequence == 1
        assert await db.get(ExecutorCursor, waits.host.executor) is None
        inbox = (await db.scalars(select(ExecutorInbox))).one()
        assert (inbox.executor, inbox.disposition) == (executor.executor, 'attached')


async def test_events_for_unregistered_or_foreign_executors_are_rejected(memory, monkeypatch):
    executor = ProbeExecutor()
    bits, waits, run_id, binding, event = await start_probe(memory, monkeypatch, executor)
    with pytest.raises(ValueError):
        await waits.accept({**event, 'executor': 'probe:someone-else'})
    # The host executor's cursor cannot complete a device binding: the operation
    # identity is scoped to the executor that admitted it.
    host_event = {**event, 'executor': waits.host.executor}
    await waits.accept(host_event)
    async with memory.sessions() as db:
        current = await db.get(OperationBinding, binding.id)
        assert current.state == 'running'
        inbox = (await db.scalars(select(ExecutorInbox))).one()
        assert (inbox.executor, inbox.disposition) == (waits.host.executor, 'unmapped')
    assert (await bits.coordinator.inspect_run(1, run_id))['status'] == 'waiting_operations'

    waits.unregister(executor.executor)
    with pytest.raises(ValueError):
        await waits.accept(event)
    waits.unregister(waits.host.executor)
    assert waits.host.executor in waits.executors


async def test_reconcile_reads_the_owning_executor_and_never_redispatches(memory, monkeypatch):
    executor = ProbeExecutor(status_reply={'status': 'ok', 'battery': 64})
    bits, waits, run_id, binding, _ = await start_probe(memory, monkeypatch, executor)
    await waits.reconcile_waiting()
    assert executor.status_calls == [binding.operation_id]
    assert len(executor.dispatched) == 1
    await waits.drain()
    await bits.coordinator.live[run_id]
    assert (await bits.coordinator.inspect_run(1, run_id))['status'] == 'succeeded'


async def test_unknown_device_outcome_is_held_not_redispatched(memory, monkeypatch):
    executor = ProbeExecutor()
    bits, waits, run_id, binding, event = await start_probe(memory, monkeypatch, executor)
    result = {'status': 'unknown'}
    await waits.accept({**event, 'result': result, 'result_hash': digest(result)})
    await waits.drain()
    async with memory.sessions() as db:
        assert (await db.get(OperationBinding, binding.id)).state == 'reconciling'
    assert len(executor.dispatched) == 1
    assert len(bits.client.calls) == 1


def test_duplicate_executor_registration_is_refused():
    class Coordinator:
        sessions = None
    waits = OperationWaits(Coordinator())
    waits.register(ProbeExecutor())
    with pytest.raises(ValueError):
        waits.register(ProbeExecutor())
    with pytest.raises(ValueError):
        waits.register(type('Fake', (ProbeExecutor,), {'executor': waits.host.executor})())
