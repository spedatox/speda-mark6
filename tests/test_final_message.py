from sqlalchemy import select
from app.models.message import Message
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block
from app.services.final_message import final_answer, take_thread
from app.services.watch_attention import final_object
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


def test_a_mail_verdict_is_read_without_the_notes_before_it():
    verdict = 'Your exam is on Monday.\n{"disposition":"notify","notice":"Exam Monday"}'
    text = 'Let me file this first.' + verdict
    assert final_answer(text, after(23), final_object) == verdict
    assert final_answer(text + 'Filed.', after(23, len(text)), final_object) == verdict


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
