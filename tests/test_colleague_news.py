import json
from types import SimpleNamespace

from sqlalchemy import select

from app.models.automation_admission import AutomationAdmission
from app.models.coordination import CoordinationRun
from app.schemas.coordination import CreateRoom, RoomInput
from app.schemas.llm import Block, LLMMessage
from app.services.automation_admission import AutomationAdmissions
from app.skills.colleague_news import TellColleagueSkill
from tests.conftest import model_input
from tests.test_coordination import reply, setup


def tell(agent, call_id='news'):
    return LLMMessage([Block(type='tool_use', id=call_id, name='tell_colleague', input={
        'agent_id': agent, 'news': 'MIS 231 final moved from 14 January 11:00 to 15 January 09:00, room 217.',
        'source': 'Finals sheet, last updated 26.12.2026'})], 'tool_use')


async def fixture(memory, script):
    bits = await setup(memory, script)
    bits.coordinator.automations = SimpleNamespace(admissions=AutomationAdmissions(bits.coordinator))
    await bits.engine._registry.register_skill(TellColleagueSkill())
    sent = []

    class Outbox:
        async def enqueue_run(self, db, run, room, step, text):
            if run.policy['output_mode'] == 'push': sent.append((step.agent_id, text))
        async def drain(self, owner): pass
    bits.coordinator.deliveries = Outbox()
    return bits, sent


async def nightly(bits):
    room = await bits.coordinator.create(1, CreateRoom(lead='friday'))
    run = await bits.coordinator.start(1, room['id'], RoomInput(input_id='nightly', message='Check the finals sheet'),
        origin='n8n', output_mode='push', trigger_payload={'job': 'Finals watcher'})
    while bits.coordinator.live:
        for task in list(bits.coordinator.live.values()): await task
    return run


async def test_a_change_found_at_night_reaches_the_colleague_and_the_owner_hears_once(memory):
    bits, sent = await fixture(memory, [])

    class ByAgent(list):
        """The two agents may interleave, so each call is answered by who is asking."""
        def pop(self, index=0):
            system = model_input(bits.client.calls[-1])
            if 'You are Ultron' in system: return reply('Updated the MIS 231 row.')
            friday = [c for c in bits.client.calls if 'You are Ultron' not in model_input(c)]
            return tell('ultron') if len(friday) == 1 else reply('MIS 231 moved to 15 January.')
    bits.client.script = ByAgent()
    await nightly(bits)
    assert sent == [('friday', 'MIS 231 moved to 15 January.')]
    ultron = [c for c in bits.client.calls if 'You are Ultron' in model_input(c)]
    assert len(ultron) == 1 and '15 January 09:00' in json.dumps(ultron[0]['messages'], ensure_ascii=False)
    names = lambda call: {t['name'] for t in call['tools']}
    assert 'tell_colleague' not in names(ultron[0])  # news is passed on once, never round in circles
    assert 'tell_colleague' in names(bits.client.calls[0])
    assert 'One Team, One Truth' in model_input(bits.client.calls[0])
    async with memory.sessions() as db:
        admission = (await db.scalars(select(AutomationAdmission))).one()
        runs = (await db.scalars(select(CoordinationRun))).all()
    assert admission.agent_id == 'ultron' and admission.output_mode == 'silent'
    assert len(runs) == 2 and {r.status for r in runs} == {'succeeded'}


async def test_unknown_colleagues_and_oneself_are_refused(memory):
    bits, sent = await fixture(memory, [tell('nobody', 'a'), tell('friday', 'b'), reply('Kept it myself.')])
    await nightly(bits)
    async with memory.sessions() as db:
        assert not (await db.scalars(select(AutomationAdmission))).all()
    assert sent == [('friday', 'Kept it myself.')]


async def test_runs_steered_by_outside_text_reach_only_the_agents_own_records(memory):
    from app.skills.base import Skill
    from app.skills.iacon import RememberSkill
    bits, _ = await fixture(memory, [])

    class Send(Skill):
        name, description, input_schema = 'send_something', 'Sends to the outside.', {'type': 'object', 'properties': {}}
        read_only = False
        async def execute(self, args, context): return 'sent'
    registry = bits.engine._registry
    await registry.register_skill(Send())
    registry._skills['remember'] = skill = RememberSkill.__new__(RememberSkill)
    skill.orion = object()

    def offered(payload):
        context = SimpleNamespace(agent_id='ultron', task_role='background', triggered_by='n8n', trigger_payload=payload,
            coordination=bits.coordinator, extra={}, allowed_tools=None, effective_policy=None, user_id=1, room_id='r', run_id='x')
        return {t['name'] for t in registry.list_tools(context, include_deferred=True)}
    mail = offered({'type': 'mail_watch', 'mail_calendar_create': False})
    assert {'remember', 'tell_colleague'} <= mail and not {'send_something', 'collaborate'} & mail
    news = offered({'type': 'colleague_news'})
    assert 'remember' in news and not {'send_something', 'collaborate', 'tell_colleague'} & news
    assert 'send_something' in offered({'job': 'briefing'})
