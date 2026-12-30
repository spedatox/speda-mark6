from sqlalchemy import select
from app.models.message import Message
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block
from app.services.final_message import final_answer, take_thread
from tests.test_coordination import reply, setup, tool


def after(*offsets):
    return [{'id': str(i), 'afterChars': offset} for i, offset in enumerate(offsets)]


def test_only_the_answer_after_the_work_is_sent():
    notes = 'Let me check HQ.Filing it now.'
    text = notes + '[[thread:125]] You have homework due tomorrow.'
    thread, clean, tools = take_thread(text, after(16, len(notes)), {125})
    assert thread == 125 and '[[' not in clean
    assert final_answer(clean, tools) == 'You have homework due tomorrow.'
    # A tag in the middle of the notes must not shift where the answer starts.
    early = 'Checking.[[thread:9]] Still going.'
    thread, clean, tools = take_thread(early + 'Done.', after(len(early)), set())
    assert thread is None and final_answer(clean, tools) == 'Done.'


def test_a_turn_that_ends_on_a_tool_still_sends_its_message():
    text = 'Looking.The exam moved to Monday.'
    assert final_answer(text, after(8, len(text))) == 'The exam moved to Monday.'
    assert final_answer('Plain answer.', []) == 'Plain answer.'
    assert final_answer('', after(0)) == ''


async def test_a_mail_notice_keeps_its_beginning_after_working_notes(memory):
    from app.schemas.trigger import TriggerRequest
    from tests.test_open_loops import gmail_message, inbox_watcher
    bits, _, service, loops, row, body = await inbox_watcher(memory)

    async def get(provider, path, token, **kwargs):
        if path == '/messages':
            return {'messages': [] if 'in:sent' in kwargs['params']['q'] else [{'id': 'm1'}]}
        return gmail_message('m1', 'thread-a', 'BT <bt@uni.example>', 'New password', 'Log in once')

    async def ask(*args, **kwargs):
        return {'decisions': [{'id': 'm1', 'relevant': True, 'loop_id': None, 'reason': 'Account access'}]}

    service.get, loops._ask = get, ask
    observed = await service.scan(1, 'google', body)
    notice = 'BT answered: there is a temporary password for the club account.\n\nLog in once and set your own.'
    step = tool({'action': 'list'})
    step.content.insert(0, Block(type='text', text='Let me check what is still open first.'))
    bits.client.script = [step, reply(notice + '\n{"disposition":"notify","notice":"New password","source_ids":["m1"]}')]
    sent = []

    class Outbox:
        async def enqueue_run(self, db, run, room, step, text): sent.append(text)
        async def drain(self, owner): pass
    bits.coordinator.deliveries = Outbox()
    run = await bits.coordinator.automations.admissions.start(1, 'sentinel', TriggerRequest(payload={
        'automation_key': row.public_key, 'automation_revision': 1, 'data': {'fingerprint': observed['fingerprint']}},
        output_mode='push', idempotency_key='notes-then-notice'))
    await bits.coordinator.live[run['run_id']]
    async with memory.sessions() as db:
        saved = (await db.scalars(select(Message).where(Message.role == 'assistant'))).all()[-1]
    assert sent == [notice] and saved.content[0]['text'] == notice
    await bits.coordinator.shutdown()


async def test_a_push_carries_the_answer_and_the_chat_keeps_the_notes(memory):
    step = tool({'action': 'list'})
    step.content.insert(0, Block(type='text', text='Let me check first.'))
    bits = await setup(memory, [step, reply('[[thread:77]] Homework is due tomorrow.')])
    sent = []

    class Outbox:
        async def enqueue_run(self, db, run, room, step, text): sent.append(text)
        async def drain(self, owner): pass
    bits.coordinator.deliveries = Outbox()
    room = await bits.coordinator.create(1, CreateRoom(lead='speda'))
    run = await bits.coordinator.start(1, room['id'], RoomInput(input_id='push', message='go'),
                                       origin='n8n', output_mode='push', trigger_payload={'job': 'x'})
    await bits.coordinator.live[run['run_id']]
    assert sent == ['Homework is due tomorrow.']
    async with memory.sessions() as db:
        saved = (await db.scalars(select(Message).where(Message.role == 'assistant'))).all()[-1]
    assert saved.content[0]['text'] == 'Let me check first.Homework is due tomorrow.'


async def test_a_reply_that_continues_its_own_chat_is_saved_once(memory, monkeypatch):
    from app.models.coordination import Room, RoomEvent
    from app.services import open_loops
    bits = await setup(memory, [])
    bits.coordinator.open_loops = open_loops.OpenLoops(memory.sessions, bits.client)
    here, other = [await bits.coordinator.create(1, CreateRoom(lead='speda')) for _ in range(2)]
    async with memory.sessions() as db:
        home, away = [(await db.get(Room, room['id'])).session_id for room in (here, other)]
    monkeypatch.setattr(open_loops, 'thread_candidates', lambda context: [
        {'session_id': sid, 'about': 'CI', 'agent': 'speda'} for sid in (home, away)])

    async def saved(thread, key):
        bits.client.script = [reply(f'[[thread:{thread}]] {key} is green.')]
        run = await bits.coordinator.start(1, here['id'], RoomInput(input_id=key, message='report'),
                                           origin='n8n', trigger_payload={'job': 'x'})
        await bits.coordinator.live[run['run_id']]
        async with memory.sessions() as db:
            rows = [m.session_id for m in await db.scalars(select(Message).where(Message.role == 'assistant'))
                    if m.content[0]['text'] == f'{key} is green.']
            events = [e.room_id for e in await db.scalars(select(RoomEvent).where(RoomEvent.kind == 'message'))
                      if e.payload['text'] == f'{key} is green.']
        return rows, events
    assert await saved(home, 'first') == ([home], [here['id']])
    rows, events = await saved(away, 'second')  # another conversation still gets its copy
    assert sorted(rows) == sorted([home, away]) and sorted(events) == sorted([here['id'], other['id']])
    await bits.coordinator.shutdown()
