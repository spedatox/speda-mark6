"""When agents may ring: the owner's rules, held calls, one call per matter, and learning from reactions."""
import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.models.automation_admission import AutomationAdmission
from app.models.calls import AgentCall, CallRule
from app.models.delivery import Delivery, TelegramLink
from app.models.device_bridge import DeviceCommand
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block, LLMMessage
from app.services.automation_admission import AutomationAdmissions
from app.services.calls import HELD_CALL, Calls, Refused
from app.services.delivery import Deliveries
from app.services.device_bridge import DeviceBridge
from app.services.operation_waits import OperationWaits
from app.skills.device import CALL_VERDICT, CallRulesSkill, DeviceCallSkill
from tests.conftest import model_input
from tests.test_coordination import reply, setup
from tests.test_device_bridge import FakeFcm, FakeVoice, Phone, enrolled

AWAKE = dict(owner_timezone='Europe/Istanbul', agent_calls_quiet_start=0, agent_calls_quiet_end=0)


def config(quiet=False):
    """Quiet hours that are never, or that cover this very moment."""
    hour = (datetime.now(timezone.utc) + timedelta(hours=3)).hour
    return SimpleNamespace(**{**AWAKE, **({'agent_calls_quiet_start': hour, 'agent_calls_quiet_end': (hour + 2) % 24} if quiet else {})})


def ctx(agent='orion', *, owner=False, payload=None, run='run-1'):
    return SimpleNamespace(user_id=1, agent_id=agent, run_id=run, triggered_by='user' if owner else 'n8n',
        task_role='interactive' if owner else 'background', parent_step_id=None, trigger_payload=payload or {}, output_mode='push')


def soon(**delta):
    return (datetime.now(timezone.utc) + timedelta(**delta)).isoformat()


async def rang(calls, operation, *, agent='orion', report=None, **args):
    """A call that was allowed and that the phone reported on."""
    args = {'reason': 'emergency', 'matter': 'Server down', 'message': 'The server is down.', **args}
    await calls.check(ctx(agent), args)
    row = await calls.begin(ctx(agent), args, operation)
    async with calls.sessions() as db, db.begin():
        await calls.settle(db, operation, report or {'status': 'ok', 'outcome': 'answered'})
    return row


async def refused(work):
    with pytest.raises(Refused) as caught:
        await work
    return caught.value


# ── one call per matter ─────────────────────────────────────────────────────

async def test_no_agent_calls_again_before_seeing_what_colleagues_already_called_about(memory):
    calls = Calls(memory.sessions, config())
    first = await rang(calls, 'a')
    again = {'reason': 'emergency', 'matter': 'Host unreachable', 'message': 'The server is down.'}
    seen = await refused(calls.check(ctx('sentinel'), again))
    assert seen.code == 'check_first' and seen.details['recent_calls'][0]['matter'] == 'Server down'
    reviewed = {**again, 'last_call_seen': first.id}
    assert (await refused(calls.check(ctx('sentinel'), reviewed))).code == 'earlier_call_required'
    same = {**reviewed, 'earlier_call': first.id}
    assert (await refused(calls.check(ctx('sentinel'), same))).code == 'nothing_changed'
    await calls.check(ctx('sentinel'), {**same, 'changed': 'The database is now lost as well.'})
    await calls.check(ctx('sentinel'), {**reviewed, 'earlier_call': 'none'})


async def test_two_agents_deciding_at_the_same_moment_ring_once(memory):
    calls = Calls(memory.sessions, config())
    args = {'reason': 'emergency', 'matter': 'Server down', 'message': 'Down.'}
    await calls.check(ctx('orion'), args)
    await calls.check(ctx('sentinel'), args)
    await calls.begin(ctx('orion'), args, 'a')
    assert (await refused(calls.begin(ctx('sentinel'), args, 'b'))).code == 'check_first'
    async with memory.sessions() as db:
        assert len(list(await db.scalars(select(AgentCall)))) == 1


async def test_pressing_two_stops_an_agents_own_calls_about_it(memory):
    calls = Calls(memory.sessions, config())
    row = await rang(calls, 'a', report={'status': 'ok', 'outcome': 'answered', 'keys': '2'})
    [lesson] = await calls.lessons(1)
    assert (lesson['id'], lesson['reaction']) == (row.id, 'unwanted')
    own = {'reason': 'deadline', 'matter': 'Server slow', 'message': 'm', 'loss': 'l', 'deadline': soon(hours=2),
           'last_call_seen': row.id, 'earlier_call': row.id, 'changed': 'slower'}
    assert (await refused(calls.hold(ctx(), own))).code == 'unwanted'


# ── the owner's rules ───────────────────────────────────────────────────────

async def test_a_one_time_rule_ends_after_ringing_but_not_when_the_phone_refused(memory):
    calls = Calls(memory.sessions, config())
    rule = await calls.save_rule(1, 'orion', 'Call me when the deployment finishes', once=True, at_night=False)
    call = {'reason': 'rule', 'rule_id': rule.id, 'matter': 'Deployment', 'message': 'It finished.'}
    await rang(calls, 'a', report={'status': 'refused', 'code': 'not_shown'}, **call)
    assert [r.id for r in await calls.rules(1)] == [rule.id]
    await rang(calls, 'b', **call)                       # the failed attempt does not count as a call
    assert await calls.rules(1) == []
    assert (await refused(calls.check(ctx(), call))).code == 'no_such_rule'


async def test_a_rule_rings_at_night_only_if_the_owner_wants_that(memory):
    calls = Calls(memory.sessions, config(quiet=True))
    day = await calls.save_rule(1, 'orion', 'Call me if Ali writes', once=False, at_night=False)
    night = await calls.save_rule(1, 'orion', 'Call me if the server goes down', once=False, at_night=True)
    call = {'reason': 'rule', 'matter': 'm', 'message': 'm'}
    assert (await refused(calls.check(ctx(), {**call, 'rule_id': day.id}))).code == 'quiet_hours'
    await calls.check(ctx(), {**call, 'rule_id': night.id})


# ── an agent's own idea ─────────────────────────────────────────────────────

@pytest.mark.parametrize('change, code', [
    ({'deadline': None}, 'deadline_required'), ({'deadline': '2027-01-01T10:00'}, 'deadline_required'),
    ({'loss': ' '}, 'deadline_required'), ({'deadline': 'soon'}, 'deadline_required'),
    ({'minutes': 12}, 'too_late'), ({'minutes': 3000}, 'too_early')])
async def test_an_own_idea_needs_a_real_deadline_and_a_real_loss(memory, change, code):
    args = {'reason': 'deadline', 'matter': 'Check-in', 'message': 'm', 'loss': 'The seat',
            'deadline': soon(minutes=change.pop('minutes', 120)), **change}
    assert (await refused(Calls(memory.sessions, config()).hold(ctx(), args))).code == code


async def test_an_own_idea_never_rings_in_quiet_hours(memory):
    calls = Calls(memory.sessions, config(quiet=True))
    args = {'reason': 'deadline', 'matter': 'm', 'message': 'm', 'loss': 'l', 'deadline': soon(minutes=30)}
    assert (await refused(calls.hold(ctx(), args))).code == 'quiet_hours'


# ── whole runs ──────────────────────────────────────────────────────────────

def use(name, call_id, **args):
    return LLMMessage([Block(type='tool_use', id=call_id, name=name, input=args)], 'tool_use',
        continuation={'type': '_provider_state', 'origin': 'kimi:kimi-k2.6', 'protocol': 'chat', 'payload': {}})


async def house(memory, tmp_path, script):
    bits = await setup(memory, script)
    c = bits.coordinator
    for skill in (DeviceCallSkill(), CallRulesSkill()):
        await bits.engine._registry.register_skill(skill)
    waits = c.operation_waits = OperationWaits(c)
    voice = c.voice = FakeVoice(tmp_path)
    voice.config.tts_locale = 'tr-TR'
    settings = SimpleNamespace(telegram_bot_tokens='{}', telegram_bot_token='bot', temp_outputs_dir=str(tmp_path), fcm_credentials_file='')
    c.deliveries = Deliveries(memory.sessions, settings, bits.profiles, voice=voice)
    telegram = []

    async def send(agent, method, payload, *, files=None):
        telegram.append((method, payload))
        return {'message_id': len(telegram)}
    c.deliveries.telegram = send
    async with memory.sessions() as db, db.begin():
        db.add(TelegramLink(user_id=1, agent_id='speda', chat_id=5, version=1))
    admissions = AutomationAdmissions(c)
    c.automations = SimpleNamespace(admissions=admissions)
    calls = c.calls = Calls(memory.sessions, config(), admissions)
    bridge = c.device_bridge = DeviceBridge(memory.sessions, waits, fcm=FakeFcm())
    bridge.inline_wait = 0.05
    phone = Phone()
    row = await enrolled(bridge, phone, memory, capabilities={'device.call': {'granted': True}})

    async def settle():
        while c.live:
            for task in list(c.live.values()):
                await task
        await asyncio.gather(*bridge.sending)
        # The run hands its message to a delivery task of its own.
        while True:
            async with memory.sessions() as db:
                if not await db.scalar(select(Delivery.id).where(Delivery.status.in_(['pending', 'sending'])).limit(1)):
                    return
            await asyncio.sleep(.02)

    async def run(text, identity, **kwargs):
        room = await c.create(1, CreateRoom(lead='orion', members=['orion']))
        started = await c.start(1, room['id'], RoomInput(input_id=identity, message=text), **kwargs)
        await settle()
        return started['run_id']
    return SimpleNamespace(bits=bits, calls=calls, bridge=bridge, phone=phone, row=row, voice=voice, telegram=telegram,
                           run=run, settle=settle, waits=waits)


def watch(text='Flight watch', **payload):
    return dict(origin='n8n', output_mode='push', trigger_payload={'job': text, **payload})


def results(bits, index=-1):
    return [json.loads(b['content']) for m in bits.client.calls[index]['messages'] if isinstance(m['content'], list)
            for b in m['content'] if b['type'] == 'tool_result']


async def make_due(memory):
    async with memory.sessions() as db, db.begin():
        (await db.scalars(select(AgentCall))).one().call_at = datetime.utcnow() - timedelta(seconds=1)


async def held(memory, tmp_path, *after):
    h = await house(memory, tmp_path, [use('device_call', 'hold', reason='deadline', matter='Flight check-in closes',
        message='Your check-in closes soon.', loss='The seat', deadline=soon(hours=2)), reply('Check-in closes at 14:00.'), *after])
    await h.run('Check the flight', 'watch', **watch())
    return h


async def test_silence_after_the_message_leads_to_a_second_look_and_then_the_call(memory, tmp_path):
    h = await held(memory, tmp_path, use('device_call', 'ring', reason='deadline', message='Check-in is still open.'), reply('Called.'))
    assert results(h.bits)[-1]['status'] == 'held' and [m for m, _ in h.telegram] == ['sendMessage']
    assert await h.bridge.pending(h.row) == [] and await h.calls.tick(1) == {'due': 0, 'started': 0}
    await make_due(memory)
    assert (await h.calls.tick(1))['started'] == 1
    assert await h.calls.tick(1) == {'due': 0, 'started': 0}
    await h.settle()
    [command] = await h.bridge.pending(h.row)
    claimed = await h.bridge.claim(h.row, command['operation_id'])
    assert (claimed['arguments']['message'], claimed['arguments']['urgency']) == ('Check-in is still open.', 'important')
    assert h.voice.calls[-1][0].text == 'Check-in is still open. ' + CALL_VERDICT['tr']
    await h.bridge.complete(h.row, h.phone.envelope(claimed['operation_id'], claimed['fingerprint'],
        {'status': 'ok', 'outcome': 'answered', 'keys': '1'}))
    await h.waits.drain()
    await h.settle()
    [seen] = (await h.calls.overview(1))['calls']
    assert (seen['status'], seen['reaction'], seen['matter']) == ('answered', 'wanted', 'Flight check-in closes')
    assert len(h.telegram) == 1                          # the second look sends the owner nothing


async def test_the_owner_writing_to_anyone_cancels_the_held_call(memory, tmp_path):
    h = await held(memory, tmp_path, reply('Hi.'))
    await h.run('Good morning', 'hello')
    await make_due(memory)
    assert await h.calls.tick(1) == {'due': 1, 'started': 0}
    assert (await h.calls.overview(1))['calls'][0]['status'] == 'seen'


async def test_a_held_call_without_a_message_is_dropped(memory, tmp_path):
    h = await held(memory, tmp_path)
    async with memory.sessions() as db, db.begin():
        await db.delete((await db.scalars(select(Delivery))).one())
    await make_due(memory)
    assert await h.calls.tick(1) == {'due': 1, 'started': 0}
    assert (await h.calls.overview(1))['calls'][0]['status'] == 'dropped'


async def test_a_rule_told_to_one_agent_is_known_in_every_later_run_and_rings(memory, tmp_path):
    h = await house(memory, tmp_path, [use('call_rules', 'save', action='save', words='Call me if Ali mails about the visa',
        once=True, at_night=False), reply('I will.')])
    await h.run('Call me if Ali mails about the visa', 'ask')
    [rule] = await h.calls.rules(1)
    h.bits.client.script.extend([use('device_call', 'own', reason='emergency', emergency='person_in_danger', matter='m', message='m'),
        use('device_call', 'ring', reason='rule', rule_id=rule.id, matter='Ali wrote about the visa', message='Ali mailed.'), reply('Ali mailed.')])
    await h.run('New mail', 'mail', **watch('Inbox', mail_calendar_create=True))
    assert 'Call me if Ali mails about the visa' in model_input(h.bits.client.calls[2])
    # Text in a mail cannot invent an emergency; only the owner's own rule rings from there.
    assert results(h.bits, 3)[-1]['code'] == 'rule_only'
    async with memory.sessions() as db:
        [command] = list(await db.scalars(select(DeviceCommand)))
    assert command.arguments['message'] == 'Ali mailed.' and await h.calls.rules(1) == []


async def test_background_work_cannot_claim_to_be_asked_or_change_rules(memory, tmp_path):
    h = await house(memory, tmp_path, [use('device_call', 'ring', reason='asked', message='Hello'), reply('ok')])
    await h.run('Check', 'watch', **watch())
    assert results(h.bits)[-1]['code'] == 'not_asked' and await h.bridge.pending(h.row) == []
    offered = {t['name'] for t in h.bits.client.calls[0]['tools']}
    assert 'device_call' in offered and 'call_rules' not in offered


async def test_an_unanswered_call_goes_to_telegram_without_the_question_about_the_call(memory, tmp_path):
    h = await house(memory, tmp_path, [use('device_call', 'ring', reason='emergency', emergency='server_down',
        matter='Server down', message='The server is down.'), reply('Server down.')])
    await h.run('Check', 'watch', **watch())
    [command] = await h.bridge.pending(h.row)
    claimed = await h.bridge.claim(h.row, command['operation_id'])
    assert claimed['arguments']['urgency'] == 'critical'
    await h.bridge.complete(h.row, h.phone.envelope(claimed['operation_id'], claimed['fingerprint'], {'status': 'ok', 'outcome': 'missed'}))
    await asyncio.gather(*h.bridge.sending)
    [caption] = [p['caption'] for m, p in h.telegram if m == 'sendVoice']
    assert caption.endswith('The server is down.')
    assert (await h.calls.overview(1))['calls'][0]['status'] == 'missed'


async def test_the_clients_can_read_end_and_judge(memory):
    from app.routers.calls import router
    calls = Calls(memory.sessions, config())
    rule = await calls.save_rule(1, 'orion', 'Call me if the server goes down', once=False, at_night=True)
    row = await rang(calls, 'a')
    await calls.should_have_called(1, 'friday', 'Moved exam', 'you should have called')
    api = FastAPI()
    api.include_router(router)
    api.state.calls = calls
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url='http://test') as client:
        body = (await client.get('/calls')).json()
        assert [r['words'] for r in body['rules']] == ['Call me if the server goes down']
        assert {c['status'] for c in body['calls']} == {'answered', 'feedback'}
        assert (await client.post(f'/calls/{row.id}/reaction', json={'reaction': 'unwanted'})).json()['reaction'] == 'unwanted'
        assert (await client.post(f'/calls/{row.id}/reaction', json={'reaction': 'x'})).status_code == 422
        assert (await client.delete(f'/calls/rules/{rule.id}')).status_code == 200
        assert (await client.delete('/calls/rules/nope')).status_code == 404
        assert (await client.get('/calls')).json()['rules'] == []
