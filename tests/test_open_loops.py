import base64
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.coordination import Room
from app.models.mail_watch import MailSeen
from app.models.message import Message
from app.models.open_loop import MailTriage, OpenLoop
from app.models.session import Session
from app.schemas.mail import MailScanRequest
from app.services.coordination_budget import CoordinationError
from app.services.mail_watch import MailWatches, criteria
from app.services.open_loops import OpenLoops, parse_json
from tests.test_automations import build
from tests.test_coordination import reply


async def inbox_watcher(memory):
    bits, manager, admissions = await build(memory, [reply('Inbox handled')])
    async def token(): return 'fixture-mail-token'
    client = SimpleNamespace(_connected=True, active=True, allowed_agents={'sentinel'}, allowed_tools=None)
    registry = SimpleNamespace(_mcp_clients={'google_gmail': client, 'microsoft_outlook': client})
    loops = OpenLoops(memory.sessions, client=None)
    service = MailWatches(bits.coordinator, SimpleNamespace(tokens={'google': SimpleNamespace(get=token)}), registry, loops)
    bits.coordinator.mail_watches, bits.coordinator.open_loops = service, loops
    created = await manager.create(1, {'request_id': 'inbox-watch', 'agent_id': 'sentinel', 'spec': {
        'name': 'Inbox', 'kind': 'mail_watch', 'inbox': True, 'instruction': 'Tell me what matters'}})
    await manager.sync(1, created['id'])
    row, _ = await manager.snapshot(1, created['id'])
    return bits, manager, service, loops, row, MailScanRequest(automation_key=row.public_key, automation_revision=1)


def gmail_message(identity, thread, sender, subject, body):
    return {'id': identity, 'threadId': thread, 'snippet': body[:40], 'payload': {'mimeType': 'text/plain', 'headers': [
        {'name': 'From', 'value': sender}, {'name': 'Subject', 'value': subject}],
        'body': {'data': base64.urlsafe_b64encode(body.encode()).decode()}}}


async def add_loop(memory, **values):
    now = datetime.utcnow()
    async with memory.sessions() as db, db.begin():
        loop = OpenLoop(user_id=1, source=values.pop('source', 'conversation'), source_key=values.pop('key', 'conv:x'),
                        agent_id='sentinel', expires_at=now + timedelta(days=10), created_at=now, updated_at=now, **values)
        db.add(loop)
        await db.flush()
        return loop.id


def test_inbox_needs_no_sender_rule_and_parse_json_tolerates_fences():
    assert criteria({'inbox': True}) == ('', '')
    with pytest.raises(CoordinationError):
        criteria({})
    assert parse_json('```json\n{"open": []}\n```') == {'open': []}


async def test_inbox_spec_forces_attention_and_rejects_sender_rules(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    assert row.spec['attention_only'] is True and row.spec['inbox'] is True
    with pytest.raises(CoordinationError, match='remove the sender'):
        manager.prepare({'name': 'x', 'kind': 'mail_watch', 'inbox': True, 'domain': 'example.org',
                         'instruction': 'y'}, 'UTC')
    await bits.coordinator.shutdown()


async def test_inbox_scan_triages_whole_inbox_and_records_sent_threads(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    lid = await add_loop(memory, title='Stanley replacement lid', waiting_on='Stanley support',
                         detail='Owner calls it Doomlid', session_id=None, key='conv:lid')
    queries, asked = [], []

    async def get(provider, path, token, **kwargs):
        params = kwargs.get('params', {})
        if path == '/messages':
            queries.append(params['q'])
            if 'in:sent' in params['q']:
                return {'messages': [{'id': 'sent1'}]}
            return {'messages': [{'id': 'm1'}, {'id': 'm2'}, {'id': 'm3'}]}
        if path == '/messages/sent1':
            return {'id': 'sent1', 'threadId': 'thread-registrar', 'snippet': 'Could you confirm my transcript?',
                    'payload': {'headers': [{'name': 'Subject', 'value': 'Transcript request'},
                                            {'name': 'To', 'value': 'registrar@uni.example'}]}}
        return {'m1': gmail_message('m1', 'thread-a', 'Stanley <care@stanley.example>', 'Your replacement has shipped', 'Tracking 123'),
                'm2': gmail_message('m2', 'thread-b', 'Shop <deals@shop.example>', 'Weekend sale', '50% off'),
                'm3': gmail_message('m3', 'thread-registrar', 'Registrar <registrar@uni.example>', 'Re: Transcript request', 'Attached')}[path.rsplit('/', 1)[1]]

    async def ask(owner, agent, system, content, *, seconds, max_tokens):
        asked.append(content)
        return {'decisions': [{'id': 'm1', 'relevant': True, 'loop_id': lid, 'reason': 'Updates the lid replacement'},
                              {'id': 'm2', 'relevant': False, 'loop_id': None, 'reason': 'Marketing'}]}

    service.get, loops._ask = get, ask
    # The sent thread is recorded during this scan, so its reply is judged by the model the first time.
    observed = await service.scan(1, 'google', body)
    inbox_query = next(q for q in queries if 'in:inbox' in q)
    assert 'from:' not in inbox_query and '-category:promotions' in inbox_query
    kept = {m['id']: m for m in observed['messages']}
    assert set(kept) == {'m1', 'm3'}  # m3 was not judged, so it reaches the full run rather than being lost
    assert kept['m1']['open_loop']['title'] == 'Stanley replacement lid'
    assert 'Doomlid' in asked[0]  # the owner's own name for the loop reaches the triage model
    async with memory.sessions() as db:
        assert set(await db.scalars(select(MailSeen.message_id))) == {'m2'}
        triage = {t.message_id: t for t in await db.scalars(select(MailTriage))}
        sent = await db.scalar(select(OpenLoop).where(OpenLoop.source == 'sent_mail'))
    assert triage['m2'].relevant is False and triage['m1'].loop_id == lid
    assert sent.thread_id == 'thread-registrar' and sent.waiting_on == 'registrar@uni.example'
    await bits.coordinator.shutdown()


async def test_reply_on_awaited_thread_skips_the_model(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    await add_loop(memory, title='Transcript request', source='sent_mail', key='thread:t', thread_id='thread-t')

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            return {'messages': [] if 'in:sent' in kwargs['params']['q'] else [{'id': 'r1'}]}
        return gmail_message('r1', 'thread-t', 'Registrar <r@uni.example>', 'Re: Transcript', 'Here it is')

    async def ask(*args, **kwargs):
        raise AssertionError('thread replies need no model call')

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    assert observed['count'] == 1 and observed['messages'][0]['open_loop']['title'] == 'Transcript request'
    await bits.coordinator.shutdown()


async def test_triage_failure_leaves_mail_unseen_for_the_next_poll(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            return {'messages': [] if 'in:sent' in kwargs['params']['q'] else [{'id': 'x1'}]}
        return gmail_message('x1', 'thread-x', 'A <a@b.example>', 'Hello', 'Body')

    async def ask(*args, **kwargs):
        raise TimeoutError

    service.get, loops._ask = get, ask
    with pytest.raises(CoordinationError, match='nothing was marked seen'):
        await service.scan(1, 'google', body)
    async with memory.sessions() as db:
        assert await db.scalar(select(MailSeen.message_id)) is None
    await bits.coordinator.shutdown()


async def test_conversation_loops_open_dedupe_and_resolve(memory):
    loops = OpenLoops(memory.sessions, client=None)
    async with memory.sessions() as db, db.begin():
        session = Session(user_id=1, agent_id='speda', triggered_by='user', model_used='x', title='Doomlid')
        db.add(session)
        await db.flush()
        db.add_all([Message(session_id=session.id, role='user', content='I emailed Stanley about Doomlid, the cracked lid'),
                    Message(session_id=session.id, role='assistant', content=[{'type': 'text', 'text': 'Let us see if they replace it.'}])])
    seen = []

    async def ask(owner, agent, system, content, **kwargs):
        seen.append(content)
        return {'open': [{'title': 'Stanley replacement lid', 'waiting_on': 'Stanley', 'detail': 'Doomlid',
                          'cues': ['stanley', 'lid'], 'days': 60}], 'resolve': []}

    loops._ask = ask
    await loops.observe(1, session.id, 'speda')
    await loops.observe(1, session.id, 'speda')
    async with memory.sessions() as db:
        rows = list(await db.scalars(select(OpenLoop)))
    assert len(rows) == 1 and rows[0].session_id == session.id and rows[0].agent_id == 'speda'
    assert 'Doomlid' in seen[0]

    async def resolve(owner, agent, system, content, **kwargs):
        return {'open': [], 'resolve': [rows[0].id, 9999]}

    loops._ask = resolve
    await loops.observe(1, session.id, 'speda')
    async with memory.sessions() as db:
        assert (await db.get(OpenLoop, rows[0].id)).state == 'resolved'


async def test_notice_is_posted_into_the_loop_conversation(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    async with memory.sessions() as db, db.begin():
        session = Session(user_id=1, agent_id='speda', triggered_by='user', model_used='x', title='Doomlid')
        db.add(session)
        await db.flush()
        db.add(Room(id='a' * 32, user_id=1, session_id=session.id, title='Doomlid', lead='speda', members=['speda']))
    lid = await add_loop(memory, title='Stanley replacement lid', session_id=session.id, key='conv:lid2')
    trigger = {'inbox': True, 'event_data': {'messages': [
        {'id': 'm1', 'open_loop': {'id': lid, 'session_id': session.id, 'title': 'Stanley replacement lid'}}]}}
    async with memory.sessions() as db, db.begin():
        posted = await loops.post_into_loops(bits.coordinator, db, 1, trigger, 'Doomlid II has shipped.', 'speda', 'step1', 1)
    assert posted == ['a' * 32]
    async with memory.sessions() as db:
        message = await db.scalar(select(Message).where(Message.session_id == session.id))
        assert message.content[0]['text'] == 'Doomlid II has shipped.'
        assert (await db.get(OpenLoop, lid)).last_mail_at is not None
    await bits.coordinator.shutdown()


def test_thread_tag_is_only_honoured_for_offered_conversations():
    from app.services.open_loops import split_thread, thread_candidates
    assert split_thread('[[thread:42]] Shipped.', {42}) == (42, 'Shipped.')
    assert split_thread('[[thread:7]] Shipped.', {42}) == (None, 'Shipped.')  # never a room it was not offered
    assert split_thread('No tag here', {42}) == (None, 'No tag here')
    context = SimpleNamespace(extra={'open_loops': [{'session_id': 5, 'title': 'Lid', 'agent': 'speda'},
                                                    {'session_id': None, 'title': 'Mail', 'agent': 'speda'}]},
                              memory_packet=SimpleNamespace(recent_conversation=[
                                  {'session_id': 9, 'session_title': 'Bursa trip', 'agent_id': 'ultron'}]))
    assert [t['session_id'] for t in thread_candidates(context)] == [5, 9]


async def test_inbox_run_posts_the_alive_notice_into_the_loop_conversation(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    async with memory.sessions() as db, db.begin():
        session = Session(user_id=1, agent_id='speda', triggered_by='user', model_used='x', title='Doomlid')
        db.add(session)
        await db.flush()
        db.add(Room(id='b' * 32, user_id=1, session_id=session.id, title='Doomlid', lead='speda', members=['speda']))
    lid = await add_loop(memory, title='Stanley replacement lid', session_id=session.id, key='conv:lid3')

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            return {'messages': [] if 'in:sent' in kwargs['params']['q'] else [{'id': 'm1'}]}
        return gmail_message('m1', 'thread-a', 'Stanley <care@stanley.example>', 'Your replacement shipped', 'Tracking 123')

    async def ask(*args, **kwargs):
        return {'decisions': [{'id': 'm1', 'relevant': True, 'loop_id': lid, 'reason': 'Lid update'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    bits.client.script = [reply('{"disposition":"notify","notice":"[[thread:999]] Doomlid II is on its way.",'
                                '"source_ids":["m1"]}')]
    from app.schemas.trigger import TriggerRequest
    accepted = await bits.coordinator.automations.admissions.start(1, 'sentinel', TriggerRequest(payload={
        'automation_key': row.public_key, 'automation_revision': 1, 'data': {'fingerprint': observed['fingerprint']}},
        output_mode='push', idempotency_key='inbox-firing'))
    await bits.coordinator.live[accepted['run_id']]
    from app.models.coordination import RoomEvent
    async with memory.sessions() as db:
        texts = [m.content[0]['text'] for m in await db.scalars(select(Message).where(Message.session_id == session.id))]
        events = [(e.kind, e.payload) for e in await db.scalars(select(RoomEvent).where(RoomEvent.kind.in_(
            ['attention_disposition', 'run_stopped'])))]
    assert texts == ['Doomlid II is on its way.'], events  # tag removed, posted where the lid was discussed
    await bits.coordinator.shutdown()


def test_disposition_is_read_from_the_end_of_reasoning_or_a_fence():
    from app.services.watch_attention import final_object
    text = ('I checked the calendar {no conflicts}.\n```json\n{"disposition": "notify", "notice": "Lid shipped", '
            '"source_ids": ["m1"], "meta": {"x": 1}}\n```')
    assert final_object(text)["notice"] == "Lid shipped"
    assert final_object('{"disposition":"silent"}') == {"disposition": "silent"}
    assert final_object('No JSON at all') is None
