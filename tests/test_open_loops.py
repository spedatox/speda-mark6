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

    async def ask(owner, agent, system, content, *, seconds, max_tokens, purpose, session_id=None):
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


async def test_reply_on_awaited_thread_arrives_without_the_model(memory):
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
    from app.services.open_loops import thread_candidates
    from app.services.final_message import take_thread
    assert take_thread('[[thread:42]] Shipped.', [], {42}) == (42, 'Shipped.', [])
    assert take_thread('[[thread:7]] Shipped.', [], {42}) == (None, 'Shipped.', [])  # never a room it was not offered
    assert take_thread('No tag here', [], {42}) == (None, 'No tag here', [])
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


async def test_kept_mail_carries_thread_and_sender_history_read_or_unread(memory):
    bits, manager, service, loops, row, body = await inbox_watcher(memory)

    def meta(identity, subject, date, at):
        return {'id': identity, 'snippet': subject + ' text', 'internalDate': str(at), 'payload': {'headers': [
            {'name': 'From', 'value': 'Prof <prof@uni.example>'}, {'name': 'Subject', 'value': subject},
            {'name': 'Date', 'value': date}]}}

    async def get(provider, path, token, **kwargs):
        q = kwargs.get('params', {}).get('q', '')
        if path == '/messages':
            if 'in:sent' in q:
                return {'messages': []}
            if q.startswith('from:prof@uni.example'):
                return {'messages': [{'id': 'new'}, {'id': 'old2'}]}
            return {'messages': [{'id': 'new'}]}
        if path == '/threads/t1':
            return {'messages': [meta('old1', 'Bonus announcement', 'Nov 11', 1), meta('new', 'Reminder', 'Dec 1', 3)]}
        if path == '/messages/old2':
            return meta('old2', 'Coursera assignment', 'Nov 5', 0)
        return gmail_message('new', 't1', 'Prof <prof@uni.example>', 'Reminder', 'Send the certificate')

    async def ask(*args, **kwargs):
        return {'decisions': [{'id': 'new', 'relevant': True, 'loop_id': None, 'reason': 'Course bonus'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    history = observed['messages'][0]['history']
    assert [h['subject'] for h in history] == ['Bonus announcement', 'Coursera assignment']  # newest first
    assert all('_at' not in h for h in history)
    await bits.coordinator.shutdown()


async def test_important_mail_schedules_a_follow_up_that_the_next_poll_fires(memory):
    from sqlalchemy import update as sql_update
    from app.models.open_loop import MailFollowUp
    from app.schemas.mail import MailSeenRequest
    from app.schemas.trigger import TriggerRequest
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    state = {'thread': []}

    async def get(provider, path, token, **kwargs):
        q = kwargs.get('params', {}).get('q', '')
        if path == '/messages':
            if 'in:sent' in q or q.startswith('from:'):
                return {'messages': []}
            return {'messages': [] if state.get('drained') else [{'id': 'cert'}]}
        if path.startswith('/threads/'):
            return {'messages': state['thread']}
        return gmail_message('cert', 'thread-cert', 'Prof <prof@uni.example>', 'Send your certificate', 'Email it to me')

    async def ask(*args, **kwargs):
        return {'decisions': [{'id': 'cert', 'relevant': True, 'loop_id': None, 'reason': 'Bonus points need the certificate'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    bits.client.script = [reply('Checked.\n{"disposition":"notify","notice":"Send Prof the certificate for the 10 points.",'
                                '"source_ids":["cert"],"follow_up":{"after_hours":48,"about":"Did Ahmet email the certificate?"}}')]
    accepted = await bits.coordinator.automations.admissions.start(1, 'sentinel', TriggerRequest(payload={
        'automation_key': row.public_key, 'automation_revision': 1, 'data': {'fingerprint': observed['fingerprint']}},
        output_mode='push', idempotency_key='cert-firing'))
    await bits.coordinator.live[accepted['run_id']]
    await service.acknowledge(1, 'google', MailSeenRequest(automation_key=row.public_key, automation_revision=1,
                                                           fingerprint=observed['fingerprint'], message_ids=['cert']))
    async with memory.sessions() as db:
        follow = await db.scalar(select(MailFollowUp))
    assert follow.state == 'pending' and follow.thread_id == 'thread-cert' and 'certificate' in follow.about

    state['drained'] = True
    assert (await service.scan(1, 'google', body))['count'] == 0  # not due yet
    async with memory.sessions() as db, db.begin():
        await db.execute(sql_update(MailFollowUp).values(due_at=datetime.utcnow() - timedelta(minutes=1)))
    state['thread'] = [{'id': 'mine', 'snippet': 'Attached is my certificate', 'internalDate': '9', 'payload': {
        'headers': [{'name': 'From', 'value': 'Ahmet <me@example>'}, {'name': 'Subject', 'value': 'Re: Send your certificate'}]}}]
    due = await service.scan(1, 'google', body)
    item = due['messages'][0]
    assert item['kind'] == 'follow_up' and item['history'][0]['snippet'] == 'Attached is my certificate'
    async with memory.sessions() as db:
        assert (await db.get(MailFollowUp, follow.id)).state == 'fired'
    await bits.coordinator.shutdown()


async def test_backfill_is_silent_and_records_what_is_still_open(memory):
    from app.models.open_loop import MailFollowUp
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    queries = []

    async def get(provider, path, token, **kwargs):
        q = kwargs.get('params', {}).get('q', '')
        if path == '/messages':
            queries.append(q)
            if 'in:sent' in q or q.startswith('from:'):
                return {'messages': []}
            return {'messages': [{'id': 'old1'}, {'id': 'old2'}]}
        if path.startswith('/threads/'):
            return {'messages': []}
        return {'old1': gmail_message('old1', 't1', 'Prof <p@uni.example>', 'Certificate for bonus', 'Email it to me'),
                'old2': gmail_message('old2', 't2', 'News <n@news.example>', 'Weekly digest', 'Stories')}[path.rsplit('/', 1)[1]]

    async def ask(owner, agent, system, content, **kwargs):
        if 'past_mail' in content:
            return {'loops': [{'source_id': 'old1', 'title': 'Stats I certificate bonus', 'waiting_on': 'Prof',
                               'detail': '10 points', 'cues': ['certificate'], 'days': 30}],
                    'follow_ups': [{'source_id': 'old1', 'after_hours': 12, 'about': 'Was the certificate sent?'}]}
        return {'decisions': [{'id': 'old1', 'relevant': True, 'loop_id': None, 'reason': 'Bonus'},
                              {'id': 'old2', 'relevant': False, 'loop_id': None, 'reason': 'Newsletter'}]}

    service.get, loops._ask = get, ask
    result = await service.backfill(1, row.public_key, days=30)
    assert result['triaged'] == 2 and result['relevant'] == 1 and result['loops'] == 1 and result['follow_ups'] == 1
    assert any('older_than:2d' in q for q in queries)  # the live poll owns the newest two days
    async with memory.sessions() as db:
        assert set(await db.scalars(select(MailSeen.message_id))) == {'old1', 'old2'}
        assert (await db.scalar(select(MailFollowUp))).thread_id == 't1'
    assert not bits.client.calls  # nothing was delivered
    again = await service.backfill(1, row.public_key, days=30)
    assert again['already_seen'] == 2 and again['triaged'] == 0
    await bits.coordinator.shutdown()


def test_disposition_survives_an_unquoted_message_id():
    from app.services.watch_attention import final_split
    text = ('Ticket acknowledged.\n{"disposition":"notify","notice":"NosyAPI ticket acknowledged",'
            '"source_ids":[1a27b27f19ddd933, "m2"],"follow_up":{"after_hours":24,"about":"Check the reply"},'
            '"n":[1, true, null]}')
    reply_text, decision = final_split(text)
    assert reply_text == 'Ticket acknowledged.'
    assert decision['source_ids'] == ['1a27b27f19ddd933', 'm2']
    assert decision['follow_up']['after_hours'] == 24 and decision['n'] == [1, True, None]
    assert final_split('{"disposition": nonsense}') == ('', None)


@pytest.mark.parametrize('proposal', ['{"disposition":"silent"}', 'I could not decide.'])
async def test_watch_run_that_delivers_nothing_hides_its_empty_chat(memory, proposal, caplog):
    from app.models.client_compat import ClientSession
    from app.models.coordination import CoordinationRun
    from app.schemas.trigger import TriggerRequest
    bits, manager, service, loops, row, body = await inbox_watcher(memory)

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            return {'messages': [] if 'in:sent' in kwargs['params']['q'] else [{'id': 'm1'}]}
        return gmail_message('m1', 'thread-a', 'Shop <news@shop.example>', 'Weekly deals', 'Private deal text')

    async def ask(*args, **kwargs):
        return {'decisions': [{'id': 'm1', 'relevant': True, 'loop_id': None, 'reason': 'Maybe relevant'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    bits.client.script = [reply(proposal + ' Private deal text')] if proposal.startswith('I') else [reply(proposal)]
    accepted = await bits.coordinator.automations.admissions.start(1, 'sentinel', TriggerRequest(payload={
        'automation_key': row.public_key, 'automation_revision': 1, 'data': {'fingerprint': observed['fingerprint']}},
        output_mode='push', idempotency_key='quiet-firing'))
    await bits.coordinator.live[accepted['run_id']]
    async with memory.sessions() as db:
        run = await db.get(CoordinationRun, accepted['run_id'])
        room = await db.get(Room, run.room_id)
        roles = [m.role for m in await db.scalars(select(Message).where(Message.session_id == room.session_id))]
        presentation = await db.get(ClientSession, room.session_id)
    assert 'assistant' not in roles
    assert presentation is not None and presentation.hidden is True
    # Mail text never reaches the log, not even in structured extras.
    assert not any('Private deal text' in str(vars(record)) for record in caplog.records)
    await bits.coordinator.shutdown()


async def test_one_malformed_answer_does_not_lose_the_rest_of_the_mail(memory):
    loops = OpenLoops(memory.sessions, client=None)
    sizes = []

    async def ask(owner, agent, system, content, **kwargs):
        ids = [i for i in ('m0', 'm1', 'm2', 'm3') if f'"{i}"' in content]
        sizes.append(len(ids))
        if 'm2' in ids:
            raise ValueError("Expecting ',' delimiter")
        return {'decisions': [{'id': i, 'relevant': False, 'loop_id': None, 'reason': 'Routine'} for i in ids]}

    loops._ask = ask
    decisions = await loops.triage(1, 'speda', 'UTC', [
        {'id': f'm{n}', 'thread_id': '', 'from': 'a@b.example', 'subject': 's', 'body': 'b'} for n in range(4)])
    assert sizes[0] == 4 and {i: d['relevant'] for i, d in decisions.items()} == {
        'm0': False, 'm1': False, 'm2': True, 'm3': False}
    assert decisions['m2']['basis'] == 'fallback'  # unjudged mail reaches the full run


async def test_mail_goes_to_the_agent_whose_jurisdiction_it_is(memory):
    from app.models.automation_admission import AutomationAdmission
    from app.schemas.mail import MailSeenRequest
    from app.schemas.trigger import TriggerRequest
    bits, manager, service, loops, row, body = await inbox_watcher(memory)
    await add_loop(memory, title='Transcript', source='sent_mail', key='thread:t', thread_id='thread-t')

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            q = kwargs['params']['q']
            return {'messages': [] if 'in:sent' in q or q.startswith('from:') else [{'id': 'bill'}, {'id': 'exam'}, {'id': 'reg'}]}
        if path.startswith('/threads/'):
            return {'messages': []}
        name = path.rsplit('/', 1)[1]
        return gmail_message(name, 'thread-t' if name == 'reg' else 'thread-' + name, 'A <a@b.example>', name + ' subject', name + ' body')

    async def ask(owner, agent, system, content, **kwargs):
        roles = {p['agent_id']: p['domain'] for p in bits.coordinator.profiles.roster()}
        assert roles['ultron'] in content and '"agent"' in system
        return {'decisions': [{'id': 'bill', 'relevant': True, 'loop_id': None, 'reason': 'Due', 'agent': 'nobody'},
                              {'id': 'exam', 'relevant': True, 'loop_id': None, 'reason': 'Exam', 'agent': 'ultron'},
                              {'id': 'reg', 'relevant': False, 'loop_id': None, 'reason': 'x', 'agent': 'ultron'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    assert observed['count'] == 3  # an awaited reply stays relevant whatever the model says; it only names the reader
    silent = '{"disposition":"silent"}'
    bits.client.script = [reply(silent), reply(silent)]
    event = TriggerRequest(payload={'automation_key': row.public_key, 'automation_revision': row.content_version,
        'data': {'fingerprint': observed['fingerprint']}}, output_mode='push', idempotency_key='shared-inbox')
    admissions = manager.admissions
    first = await admissions.start(1, 'sentinel', event)
    for task in list(bits.coordinator.live.values()):
        await task
    assert (await admissions.start(1, 'sentinel', event))['run_id'] == first['run_id']
    for call in bits.client.calls:
        prompt = str(call['system'])
        # The mailbox is read-only; the agent's own records are not, and it files before it writes.
        assert 'Work first, write second' in prompt and 'read-only watch' not in prompt
    async with memory.sessions() as db:
        shares = {a.agent_id: a for a in await db.scalars(select(AutomationAdmission))}
        assert len(list(await db.scalars(select(AutomationAdmission)))) == 2
    assert {n: sorted(m['id'] for m in a.payload['event_data']['messages']) for n, a in shares.items()} == {
        'ultron': ['exam', 'reg'], 'sentinel': ['bill']}
    ack = await service.acknowledge(1, 'google', MailSeenRequest(automation_key=row.public_key,
        automation_revision=row.content_version, fingerprint=observed['fingerprint'], message_ids=observed['message_ids']))
    assert ack['scope'] == 'local_watch_receipt'
    await bits.coordinator.shutdown()
