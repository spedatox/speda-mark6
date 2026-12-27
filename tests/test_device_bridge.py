"""SPEDA Go device bridge: enrollment, claims, expiry and resumption, without a phone or FCM."""
import asyncio
import base64
import json
import secrets
import time
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from sqlalchemy import select

from app.models.academic import Device
from app.models.coordination import RoomEvent
from app.models.delivery import Delivery, TelegramLink
from app.models.device_bridge import DeviceCommand, DeviceEnrollment
from app.models.operation_wait import OperationBinding
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block, LLMMessage
from app.services.coordination_budget import digest
from app.services.device_bridge import BridgeError, DeviceBridge, executor_name, signing_payload
from app.services.operation_waits import OperationWaits
from app.skills.device import (CALL_LINES, DeviceAlarmSkill, DeviceCallSkill, DeviceMediaSkill, DeviceNotificationReplySkill,
    DeviceNotificationsSkill, DeviceOpenSkill,
    DeviceStatusSkill)
from app.services.calls import Calls, in_quiet_hours
from tests.test_coordination import setup, reply

PHONE = 'speda-go-google-pixel-8'


class Phone:
    """A test double for SPEDA Go's Keystore key and its signed requests."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.enrollment = secrets.token_hex(16)
        self.device_id = f'{PHONE}-{self.enrollment[:6]}'
        self.sequence = 0

    @property
    def public(self):
        return base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

    def sign(self, method, path, body=b'', timestamp=None, enrollment=None):
        timestamp = str(int(timestamp or time.time()))
        raw = self.key.sign(signing_payload(enrollment or self.enrollment, method, path, timestamp, body),
                            ec.ECDSA(hashes.SHA256()))
        return timestamp, base64.b64encode(raw).decode()

    def envelope(self, operation_id, fingerprint, result):
        self.sequence += 1
        return dict(schema_version=1, executor=executor_name(self.enrollment), event_id=secrets.token_hex(8),
            sequence=self.sequence, operation_id=operation_id, fingerprint=fingerprint, state_version=1,
            result=result, result_hash=digest(result))


class FakeFcm:
    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    async def send_data_message(self, **kwargs):
        self.sent.append(kwargs)
        return (True, 'sent') if self.ok else (False, 'UNREGISTERED')


async def enrolled(bridge, phone, memory, *, push=True, enable=True, capabilities=None):
    body = {'enrollment_id': phone.enrollment, 'device_id': phone.device_id, 'public_key': phone.public, 'label': 'Pixel'}
    raw = json.dumps(body).encode()
    await bridge.enroll(1, body, raw, *phone.sign('POST', '/device-bridge/enroll', raw))
    if push:
        async with memory.sessions() as db, db.begin():
            db.add(Device(device_id=phone.device_id, platform='phone', fid='fid-1', token='token-1'))
    row = await signed(bridge, phone, 'PUT', '/device-bridge/manifest')
    await bridge.set_manifest(row, {'manifest_version': 1,
        'capabilities': capabilities if capabilities is not None else {'device.status': {'granted': True}}})
    if enable:
        await bridge.set_enabled(1, phone.enrollment, True)
    return row


async def signed(bridge, phone, method, path, body=b''):
    stamp, signature = phone.sign(method, path, body)
    return await bridge.authenticate(phone.enrollment, method, path, stamp, body, signature)


async def start_status(memory, *, fcm=None, inline_wait=0.05, enable=True, answer=None):
    request = LLMMessage([Block(type='tool_use', id='status-one', name='device_status', input={})], 'tool_use',
        continuation={'type': '_provider_state', 'origin': 'kimi:kimi-k2.6', 'protocol': 'chat', 'payload': {}})
    bits = await setup(memory, [request, reply('Your phone is at 81%.')])
    await bits.engine._registry.register_skill(DeviceStatusSkill())
    waits = bits.coordinator.operation_waits = OperationWaits(bits.coordinator)
    fcm = fcm or FakeFcm()
    bridge = bits.coordinator.device_bridge = DeviceBridge(memory.sessions, waits, fcm=fcm)
    bridge.inline_wait = inline_wait
    phone = Phone()
    row = await enrolled(bridge, phone, memory, enable=enable)
    room = await bits.coordinator.create(1, CreateRoom(lead='orion', members=['orion']))
    helper = asyncio.create_task(answer(bridge, phone, row)) if answer else None
    started = await bits.coordinator.start(1, room['id'], RoomInput(input_id='status', message='Is my phone charging?'))
    await bits.coordinator.live[started['run_id']]
    if helper:
        await helper
    return SimpleNamespace(bits=bits, waits=waits, bridge=bridge, phone=phone, row=row, fcm=fcm,
                           run_id=started['run_id'], room=room)


async def binding_of(memory):
    async with memory.sessions() as db:
        return (await db.scalars(select(OperationBinding))).one()


async def command_of(memory):
    async with memory.sessions() as db:
        return (await db.scalars(select(DeviceCommand))).one()


async def phone_states(memory, run_id):
    """(event kind, `phone`) for every event that tells the clients about the phone."""
    async with memory.sessions() as db:
        rows = await db.scalars(select(RoomEvent).where(RoomEvent.run_id == run_id).order_by(RoomEvent.sequence))
        return [(e.kind, e.payload['phone']) for e in rows if 'phone' in e.payload]


def tool_result(bits):
    pairs = [b for m in bits.client.calls[-1]['messages'] if isinstance(m['content'], list)
             for b in m['content'] if b['type'] == 'tool_result']
    assert len(pairs) == 1
    return json.loads(pairs[0]['content'])


# ── enrollment ───────────────────────────────────────────────────────────────

async def test_enrollment_requires_key_possession_and_starts_disabled(memory):
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone, impostor = Phone(), Phone()
    body = {'enrollment_id': phone.enrollment, 'device_id': phone.device_id, 'public_key': phone.public}
    raw = json.dumps(body).encode()
    with pytest.raises(BridgeError) as forged:
        await bridge.enroll(1, body, raw, *impostor.sign('POST', '/device-bridge/enroll', raw, enrollment=phone.enrollment))
    assert forged.value.code == 'bad_signature'
    with pytest.raises(BridgeError) as stale:
        await bridge.enroll(1, body, raw, *phone.sign('POST', '/device-bridge/enroll', raw, timestamp=time.time() - 900))
    assert stale.value.code == 'stale_signature'
    described = await bridge.enroll(1, body, raw, *phone.sign('POST', '/device-bridge/enroll', raw))
    assert described['enabled'] is False and described['id'] == phone.enrollment
    assert bridge.capable(1, 'device.status') == []


async def test_enabling_requires_a_push_identity(memory):
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone = Phone()
    await enrolled(bridge, phone, memory, push=False, enable=False)
    with pytest.raises(BridgeError) as refused:
        await bridge.set_enabled(1, phone.enrollment, True)
    assert refused.value.code == 'push_required'
    async with memory.sessions() as db, db.begin():
        db.add(Device(device_id=phone.device_id, platform='phone', fid='fid-1', token=None))
    assert (await bridge.set_enabled(1, phone.enrollment, True))['enabled'] is True
    assert bridge.capable(1, 'device.status') == [phone.enrollment]
    assert bridge.capable(2, 'device.status') == []
    with pytest.raises(BridgeError):
        await bridge.set_enabled(2, phone.enrollment, False)


async def test_manifest_versions_only_move_forward_and_gate_the_tool(memory):
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone = Phone()
    row = await enrolled(bridge, phone, memory)
    await bridge.set_manifest(row, {'manifest_version': 2, 'capabilities': {'device.status': {'granted': False}}})
    assert bridge.capable(1, 'device.status') == []
    await bridge.set_manifest(row, {'manifest_version': 1, 'capabilities': {'device.status': {'granted': True}}})
    assert bridge.capable(1, 'device.status') == []
    skill = DeviceStatusSkill()
    context = SimpleNamespace(coordination=SimpleNamespace(device_bridge=bridge), room_id='r', user_id=1)
    assert skill.available(context) is False
    await bridge.set_manifest(row, {'manifest_version': 3, 'capabilities': {'device.status': {'granted': True}}})
    assert skill.available(context) is True


async def test_revoked_keys_never_authenticate(memory):
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone = Phone()
    await enrolled(bridge, phone, memory)
    await bridge.revoke(1, phone.enrollment)
    with pytest.raises(BridgeError) as rejected:
        await signed(bridge, phone, 'GET', '/device-bridge/commands')
    assert rejected.value.code == 'unknown_device'
    with pytest.raises(BridgeError):
        await bridge.set_enabled(1, phone.enrollment, True)


# ── command lifecycle ───────────────────────────────────────────────────────

async def test_status_suspends_then_resumes_from_the_phone_report(memory):
    t = await start_status(memory)
    assert (await t.bits.coordinator.inspect_run(1, t.run_id))['status'] == 'waiting_operations'
    assert t.fcm.sent[0]['data'] == {'type': 'device_command_ready'} and t.fcm.sent[0]['fid'] == 'fid-1'

    row = await signed(t.bridge, t.phone, 'GET', '/device-bridge/commands')
    queued = await t.bridge.pending(row)
    assert [c['tool'] for c in queued] == ['device_status']
    claimed = await t.bridge.claim(row, queued[0]['operation_id'])
    assert claimed['arguments'] == {} and claimed['executor'] == executor_name(t.phone.enrollment)
    with pytest.raises(BridgeError) as again:
        await t.bridge.claim(row, queued[0]['operation_id'])
    assert again.value.code == 'not_claimable'

    event = t.phone.envelope(claimed['operation_id'], claimed['fingerprint'], {'status': 'ok', 'battery': 81, 'charging': True})
    assert await t.bridge.complete(row, event) == {'ack': 1}
    assert await t.bridge.complete(row, event) == {'ack': 1}
    await t.waits.drain()
    await t.bits.coordinator.live[t.run_id]
    assert (await t.bits.coordinator.inspect_run(1, t.run_id))['status'] == 'succeeded'
    assert tool_result(t.bits)['battery'] == 81
    assert (await command_of(memory)).status == 'finished'
    assert await t.bridge.cursor(row) == {'executor': executor_name(t.phone.enrollment), 'sequence': 1}
    assert await phone_states(memory, t.run_id) == [('step_waiting', 'waiting'), ('operation_finished', 'done')]


async def test_a_decline_on_the_phone_is_shown_as_declined(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    row = await signed(t.bridge, t.phone, 'GET', '/device-bridge/commands')
    claimed = await t.bridge.claim(row, binding.operation_id)
    await t.bridge.complete(row, t.phone.envelope(claimed['operation_id'], claimed['fingerprint'],
        {'status': 'denied', 'code': 'owner_declined'}))
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'declined')


async def test_an_unanswered_approval_says_nothing_was_sent(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    row = await signed(t.bridge, t.phone, 'GET', '/device-bridge/commands')
    claimed = await t.bridge.claim(row, binding.operation_id)
    await t.bridge.complete(row, t.phone.envelope(claimed['operation_id'], claimed['fingerprint'],
        {'status': 'timeout', 'code': 'not_confirmed'}))
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'unanswered')


async def test_a_fast_phone_answers_inside_the_inline_wait_without_suspending(memory):
    async def answer(bridge, phone, row):
        # The foreground long-poll: woken by the queue signal, not by sleeping.
        queued = []
        while not queued:
            queued = await bridge.pending(row, wait=20)
        claimed = await bridge.claim(row, queued[0]['operation_id'])
        await bridge.complete(row, phone.envelope(claimed['operation_id'], claimed['fingerprint'],
                                                  {'status': 'ok', 'battery': 81}))
    t = await start_status(memory, inline_wait=20, answer=answer)
    state = await t.bits.coordinator.inspect_run(1, t.run_id)
    assert state['status'] == 'succeeded'
    assert tool_result(t.bits)['battery'] == 81
    async with memory.sessions() as db:
        kinds = [e.kind for e in await db.scalars(select(RoomEvent).where(RoomEvent.run_id == t.run_id))]
    assert 'step_waiting' not in kinds


async def test_unclaimed_command_expires_as_a_definite_no_op(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    async with memory.sessions() as db, db.begin():
        command = (await db.scalars(select(DeviceCommand))).one()
        command.deadline = time.time() - 1
    t.waits.last_reconcile = 0
    await t.waits.reconcile_waiting()
    assert (await command_of(memory)).status == 'expired'
    row = await signed(t.bridge, t.phone, 'POST', f'/device-bridge/commands/{binding.operation_id}/claim')
    with pytest.raises(BridgeError):
        await t.bridge.claim(row, binding.operation_id)
    await t.waits.drain()
    await t.bits.coordinator.live[t.run_id]
    result = tool_result(t.bits)
    assert (result['status'], result['code']) == ('cancelled', 'not_claimed')
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'not_reached')


async def test_a_lapsed_claim_is_unknown_and_held_never_resent(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    row = await signed(t.bridge, t.phone, 'POST', '/device-bridge/commands/x/claim')
    await t.bridge.claim(row, binding.operation_id)
    async with memory.sessions() as db, db.begin():
        command = (await db.scalars(select(DeviceCommand))).one()
        command.lease_until = time.time() - 1
    sent = len(t.fcm.sent)
    t.waits.last_reconcile = 0
    await t.waits.reconcile_waiting()
    await t.waits.drain()
    async with memory.sessions() as db:
        assert (await db.get(OperationBinding, binding.id)).state == 'reconciling'
    assert len(t.fcm.sent) == sent and len(t.bits.client.calls) == 1
    assert (await t.bridge.pending(row)) == []
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'unknown')

    # The owner sees it in settings, checks the phone and clears it. Nothing resumes or is re-sent.
    [listed] = (await t.bridge.enrollments(1))[0]['open_commands']
    assert listed == {'operation_id': binding.operation_id, 'tool': 'device_status', 'status': 'unknown'}
    for _ in range(2):
        assert (await t.bridge.resolve(1, t.phone.enrollment, binding.operation_id))['status'] == 'resolved'
    assert (await t.bridge.enrollments(1))[0]['open_commands'] == []
    await t.waits.drain()
    async with memory.sessions() as db:
        assert (await db.get(OperationBinding, binding.id)).state == 'reconciling'
    assert len(t.fcm.sent) == sent and len(t.bits.client.calls) == 1


async def test_only_an_unknown_command_can_be_marked_checked(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    for owner, operation, code in ((1, binding.operation_id, 'not_unknown'), (1, 'f' * 32, 'not_found'),
                                   (2, binding.operation_id, 'not_found')):
        with pytest.raises(BridgeError) as refused:
            await t.bridge.resolve(owner, t.phone.enrollment, operation)
        assert refused.value.code == code
    assert (await command_of(memory)).status == 'queued'


@pytest.mark.parametrize('skill,args,sent', [
    (DeviceAlarmSkill, {'action': 'set_alarm', 'time': '07:30', 'days': [1, 5], 'label': 'Gym', 'device': 'x'},
     {'action': 'set_alarm', 'time': '07:30', 'days': [1, 5], 'label': 'Gym'}),
    (DeviceMediaSkill, {'action': 'volume', 'percent': 0}, {'action': 'volume', 'percent': 0}),
    (DeviceOpenSkill, {'action': 'play', 'query': 'Sezen Aksu', 'app': ''}, {'action': 'play', 'query': 'Sezen Aksu'}),
])
async def test_phone_tools_send_only_their_own_arguments(skill, args, sent):
    assert skill().arguments(args) == sent
    assert skill.read_only is False


async def test_notification_tools_send_only_their_own_arguments_and_leave_time_to_approve():
    assert DeviceNotificationsSkill().arguments({'app': 'WhatsApp', 'limit': 5, 'device': 'x'}) == {'app': 'WhatsApp', 'limit': 5}
    assert DeviceNotificationsSkill.read_only is True
    reply = DeviceNotificationReplySkill()
    # Nothing an agent sends can claim the owner already approved.
    assert reply.arguments({'notification': 'a' * 12, 'message': 'Tamam', 'confirmed': True}) == {
        'notification': 'a' * 12, 'message': 'Tamam'}
    assert reply.input_schema['additionalProperties'] is False
    assert reply.read_only is False and reply.timeout == 600


async def test_disabled_bridge_refuses_claims_and_foreign_envelopes(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    other = Phone()
    other_row = await enrolled(t.bridge, other, memory)
    with pytest.raises(BridgeError) as foreign:
        await t.bridge.claim(other_row, binding.operation_id)
    assert foreign.value.code == 'not_found'
    with pytest.raises(BridgeError) as wrong:
        await t.bridge.complete(other_row, t.phone.envelope(binding.operation_id, binding.fingerprint, {'status': 'ok'}))
    assert wrong.value.code == 'wrong_executor'
    await t.bridge.set_enabled(1, t.phone.enrollment, False)
    row = await signed(t.bridge, t.phone, 'POST', '/device-bridge/commands/x/claim')
    with pytest.raises(BridgeError) as disabled:
        await t.bridge.claim(row, binding.operation_id)
    assert disabled.value.code == 'bridge_disabled'


async def test_failed_push_is_reported_in_the_turn(memory):
    t = await start_status(memory, fcm=FakeFcm(ok=False))
    assert (await command_of(memory)).wake.startswith('failed: UNREGISTERED')
    async with memory.sessions() as db:
        texts = [e.payload.get('text', '') for e in await db.scalars(select(RoomEvent).where(
            RoomEvent.run_id == t.run_id, RoomEvent.kind == 'progress'))]
    assert any('Push to the phone failed' in text for text in texts)


async def test_cancelled_run_withdraws_a_queued_command(memory):
    t = await start_status(memory)
    binding = await binding_of(memory)
    from app.models.coordination import CoordinationRun
    async with memory.sessions() as db, db.begin():
        (await db.get(CoordinationRun, binding.run_id)).cancelled = True
    t.waits.last_reconcile = 0
    await t.waits.reconcile_waiting()
    assert (await command_of(memory)).status == 'withdrawn'


async def test_long_poll_wakes_for_a_command_queued_after_it_started(memory):
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone = Phone()
    row = await enrolled(bridge, phone, memory)
    poll = asyncio.create_task(bridge.pending(row, wait=20))
    await asyncio.sleep(0.05)
    async with memory.sessions() as db, db.begin():
        db.add(DeviceCommand(executor=executor_name(phone.enrollment), operation_id='a' * 32,
            enrollment_id=phone.enrollment, user_id=1, tool='device_status', arguments={},
            fingerprint='f' * 64, deadline=time.time() + 60))
    bridge.queued[phone.enrollment].set()
    started = time.monotonic()
    assert [c['operation_id'] for c in await poll] == ['a' * 32]
    assert time.monotonic() - started < 5


# ── agent calls ─────────────────────────────────────────────────────────────

class FakeVoice:
    def __init__(self, folder, fail=False):
        self.config, self.calls, self.fail = SimpleNamespace(temp_outputs_dir=str(folder)), [], fail

    async def speak(self, owner, body, *, cache_scope=None):
        from app.services.coordination_budget import CoordinationError
        self.calls.append((body, cache_scope))
        if self.fail:
            raise CoordinationError('voice_unconfigured', 'no voice')
        path = __import__('pathlib').Path(self.config.temp_outputs_dir) / ('c' * 32 + '.mp3')
        path.write_bytes(b'ID3spoken')
        return {'path': str(path), 'spoken_text': body.text}


async def start_call(memory, tmp_path, *, fail=False, link=True, args=None):
    from app.services.delivery import Deliveries
    request = LLMMessage([Block(type='tool_use', id='call-one', name='device_call',
        input=args or {'reason': 'asked', 'message': 'Orion here. The server is down.'})], 'tool_use',
        continuation={'type': '_provider_state', 'origin': 'kimi:kimi-k2.6', 'protocol': 'chat', 'payload': {}})
    bits = await setup(memory, [request, reply('Done.')])
    await bits.engine._registry.register_skill(DeviceCallSkill())
    waits = bits.coordinator.operation_waits = OperationWaits(bits.coordinator)
    voice = bits.coordinator.voice = FakeVoice(tmp_path, fail)
    bits.coordinator.calls = Calls(memory.sessions, SimpleNamespace(owner_timezone='Europe/Istanbul',
        agent_calls_quiet_start=0, agent_calls_quiet_end=0))
    config = SimpleNamespace(telegram_bot_tokens='{}', telegram_bot_token='bot', temp_outputs_dir=str(tmp_path),
                             fcm_credentials_file='')
    deliveries = bits.coordinator.deliveries = Deliveries(memory.sessions, config, bits.profiles, voice=voice)
    telegram = []

    async def send(agent, method, payload, *, files=None):
        telegram.append((method, payload, files))
        return {'message_id': 7}
    deliveries.telegram = send
    if link:
        async with memory.sessions() as db, db.begin():
            db.add(TelegramLink(user_id=1, agent_id='speda', chat_id=5, version=1))
    bridge = bits.coordinator.device_bridge = DeviceBridge(memory.sessions, waits, fcm=FakeFcm())
    bridge.inline_wait = 0.05
    phone = Phone()
    row = await enrolled(bridge, phone, memory, capabilities={'device.call': {'granted': True}})
    room = await bits.coordinator.create(1, CreateRoom(lead='orion', members=['orion']))
    started = await bits.coordinator.start(1, room['id'], RoomInput(input_id='call', message='Call me if it breaks'))
    await bits.coordinator.live[started['run_id']]
    return SimpleNamespace(bits=bits, waits=waits, bridge=bridge, phone=phone, row=row, voice=voice,
                           telegram=telegram, run_id=started['run_id'])


async def report_call(t, claimed, **result):
    await t.bridge.complete(t.row, t.phone.envelope(claimed['operation_id'], claimed['fingerprint'], {'status': 'ok', **result}))
    await asyncio.gather(*t.bridge.sending)


async def test_an_answered_call_plays_the_agents_recording_and_reports_back(memory, tmp_path):
    t = await start_call(memory, tmp_path)
    [queued] = await t.bridge.pending(t.row)
    # The recording belongs to a claimed call only.
    with pytest.raises(BridgeError):
        await t.bridge.recording(t.row, queued['operation_id'])
    claimed = await t.bridge.claim(t.row, queued['operation_id'])
    a = claimed['arguments']
    assert (a['agent'], a['number'], a['urgency'], a['call_id']) == ('orion', CALL_LINES['orion'], 'important', claimed['operation_id'])
    assert a['caller'] and a['ring_before'] > time.time() + 200
    assert (await t.bridge.recording(t.row, claimed['operation_id'])).read_bytes() == b'ID3spoken'
    from app.routers.device_bridge import router
    api = FastAPI()
    api.include_router(router)
    api.state.device_bridge = t.bridge
    path = f"/device-bridge/commands/{claimed['operation_id']}/recording"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        assert (await client.get(path)).status_code == 401
        stamp, signature = t.phone.sign('GET', path)
        served = await client.get(path, headers={'X-Device-Enrollment': t.phone.enrollment,
            'X-Device-Timestamp': stamp, 'X-Device-Signature': signature})
        assert (served.status_code, served.content) == (200, b'ID3spoken')
    await report_call(t, claimed, outcome='answered', heard_all=True, keys='1', seconds=9)
    await t.waits.drain()
    await t.bits.coordinator.live[t.run_id]
    assert tool_result(t.bits)['keys'] == '1'
    assert t.telegram == [] and len(t.voice.calls) == 1
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'done')
    with pytest.raises(BridgeError):
        await t.bridge.recording(t.row, claimed['operation_id'])


@pytest.mark.parametrize('outcome', ['missed', 'declined'])
async def test_an_unanswered_call_becomes_one_telegram_voice_note(memory, tmp_path, outcome):
    t = await start_call(memory, tmp_path)
    claimed = await t.bridge.claim(t.row, (await t.bridge.pending(t.row))[0]['operation_id'])
    await report_call(t, claimed, outcome=outcome)
    [(method, payload, files)] = t.telegram
    assert method == 'sendVoice' and payload['chat_id'] == 5 and files['voice'][1] == b'ID3spoken'
    assert payload['caption'].endswith(': Orion here. The server is down.')
    # The note asks for the same recording as the call, so nothing is paid for twice.
    assert len({scope for _, scope in t.voice.calls}) == 1
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', outcome)
    # The phone resending its report must not send a second note.
    await t.bridge.complete(t.row, t.phone.envelope(claimed['operation_id'], claimed['fingerprint'], {'status': 'ok', 'outcome': outcome}))
    await asyncio.gather(*t.bridge.sending)
    assert len(t.telegram) == 1


async def test_a_phone_that_is_off_still_gets_the_voice_note(memory, tmp_path):
    t = await start_call(memory, tmp_path)
    async with memory.sessions() as db, db.begin():
        (await db.scalars(select(DeviceCommand))).one().deadline = time.time() - 1
    t.waits.last_reconcile = 0
    await t.waits.reconcile_waiting()
    await asyncio.gather(*t.bridge.sending)
    assert [m for m, _, _ in t.telegram] == ['sendVoice']
    assert (await phone_states(memory, t.run_id))[-1] == ('operation_finished', 'not_reached')


async def test_without_telegram_an_unanswered_call_is_only_reported(memory, tmp_path):
    t = await start_call(memory, tmp_path, link=False)
    claimed = await t.bridge.claim(t.row, (await t.bridge.pending(t.row))[0]['operation_id'])
    await report_call(t, claimed, outcome='missed')
    async with memory.sessions() as db:
        assert list(await db.scalars(select(Delivery))) == []


async def test_no_recording_means_no_ringing(memory, tmp_path):
    t = await start_call(memory, tmp_path, fail=True)
    assert tool_result(t.bits)['code'] == 'voice_unavailable'
    assert await t.bridge.pending(t.row) == []


def test_quiet_hours_cover_midnight():
    assert [in_quiet_hours(h, 23, 8) for h in (22, 23, 3, 7, 8)] == [False, True, True, True, False]
    assert not in_quiet_hours(3, 0, 0) and in_quiet_hours(13, 12, 14)
    from datetime import datetime, timezone
    config = SimpleNamespace(owner_timezone='Europe/Istanbul', agent_calls_quiet_start=23, agent_calls_quiet_end=8)
    night = datetime(2026, 1, 1, 21, tzinfo=timezone.utc)   # midnight in Istanbul
    assert Calls(None, config).quiet(night)
    assert not Calls(None, config).quiet(night.replace(hour=9))


def test_every_agent_has_its_own_fictional_line():
    from app.services.voice import DEFAULT_VOICES
    assert set(CALL_LINES) == set(DEFAULT_VOICES) and len(set(CALL_LINES.values())) == 8
    assert all(line.startswith('+120255501') and len(line) == 12 for line in CALL_LINES.values())


# ── HTTP surface ────────────────────────────────────────────────────────────

async def test_http_routes_require_a_valid_device_signature(memory):
    from app.routers.device_bridge import router
    bridge = DeviceBridge(memory.sessions, OperationWaits(SimpleNamespace(sessions=memory.sessions)), fcm=FakeFcm())
    phone = Phone()
    await enrolled(bridge, phone, memory)
    api = FastAPI()
    api.include_router(router)
    api.state.device_bridge = bridge
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        stamp, signature = phone.sign('GET', '/device-bridge/state')
        ok = await client.get('/device-bridge/state', headers={'X-Device-Enrollment': phone.enrollment,
            'X-Device-Timestamp': stamp, 'X-Device-Signature': signature})
        assert ok.status_code == 200 and ok.json()['sequence'] == 0
        replayed_elsewhere = await client.get('/device-bridge/commands', headers={'X-Device-Enrollment': phone.enrollment,
            'X-Device-Timestamp': stamp, 'X-Device-Signature': signature})
        assert replayed_elsewhere.status_code == 401
        listed = await client.get('/device-bridge/enrollments')
        assert listed.json()['enrollments'][0]['push'] is True
        toggled = await client.post(f'/device-bridge/enrollments/{phone.enrollment}/enabled', json={'enabled': False})
        assert toggled.status_code == 200 and toggled.json()['enabled'] is False
