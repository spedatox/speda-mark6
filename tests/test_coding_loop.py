"""Optimus's coding loop: his own hands, Autobots he checks, one commit gate, second opinions, and CI until green."""
import asyncio
import json
import re
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.models.coding_job import CodingGate
from app.models.coordination import CoordinationRun, ProjectTask
from app.schemas.coordination import CreateRoom
from app.schemas.llm import Block, LLMMessage
from app.services.coding_jobs import verdict_of
from app.services.coordination_budget import CoordinationError
from app.services.github_access import GitHubAPI
from app.services.workbench import locate
from app.skills.workbench import RepoWorkSkill
from forge.runtime import ExecutionResult
from tests.test_coding_jobs import coding_call, coding_fixture, git, github_api, only_job, settle, ship, show, upstream  # noqa: F401
from tests.test_coordination import reply, send


class Script(list):
    """A script whose steps may be built when they are reached, from what the model was shown."""
    def __init__(self, bits, steps):
        super().__init__(steps)
        self.bits = bits

    def pop(self, index=0):
        step = super().pop(index)
        return step(json.dumps(self.bits.client.calls[-1]['messages'], default=str)) if callable(step) else step


def work(call_id, **args):
    """A repo_work call on the job the conversation is about."""
    def build(messages):
        job = re.search(r'job_id\W+([a-f0-9]{32})', messages).group(1)
        return use(call_id, 'repo_work', job_id=job, **args)
    return build


async def loop(memory, tmp_path, upstream, steps, executor=None):
    bits = await coding_fixture(memory, tmp_path, upstream, [], executor)
    bits.client.script = Script(bits, steps)
    await bits.engine._registry.register_skill(RepoWorkSkill())

    async def no_cells(name): return True  # whatever Docker says on the machine running the tests
    bits.coordinator.coding.remove_cells = no_cells
    return bits


def me(job):
    return SimpleNamespace(user_id=1, agent_id='optimus', room_id=job.room_id, run_id=None, triggered_by='user')


class BenchCell:
    """Stands in for the container of repo_work run; commands act on the same folder."""
    def __init__(self, folder, log):
        self.folder, self.log = folder, log

    async def run(self, command, timeout=None):
        from forge.cell.base import CommandResult
        self.log.append((command, timeout))
        return CommandResult((self.folder / 'app.py').read_text(encoding='utf-8'), '', 0)

    async def close(self):
        self.log.append('closed')


def fixture_cells(monkeypatch):
    """The real Warden, Gate and Workshop; only the container boundary is a fixture."""
    import forge.gate.runner as runner
    from forge.cell.base import Cell, CommandResult
    cells = []

    class FixtureCell(Cell):
        def __init__(self, workspace, policy):
            self.workspace, self.policy, self.closed = workspace, policy, False

        async def start(self): pass
        async def run(self, command, **kwargs): return CommandResult('1 passed', '', 0)
        async def read(self, path): return (self.workspace / path).read_text(encoding='utf-8')
        async def write(self, path, content): (self.workspace / path).write_text(content, encoding='utf-8')
        async def reset(self): raise AssertionError('Unexpected reset')
        async def close(self): self.closed = True

    async def build(**kwargs):
        cells.append(FixtureCell(kwargs['workspace'], kwargs['policy']))
        return cells[-1]

    async def no_graph(self): return False
    monkeypatch.setattr(runner, 'build_cell', build)
    monkeypatch.setattr(runner.GraphSidecar, 'start', no_graph)
    return cells


def use(call_id, name, **args):
    return LLMMessage([Block(type='tool_use', id=call_id, name=name, input=args)], 'tool_use')


async def test_a_small_job_is_done_by_optimus_himself_in_one_turn(memory, tmp_path, upstream):
    ran = []
    bits = await loop(memory, tmp_path, upstream, [
        coding_call('go', action='start', by='self', repository='widgets', goal='Greet the world', acceptance=['it greets']),
        work('r', action='read', path='app.py'),
        work('e', action='edit', path='app.py', old_text='print("hello")', new_text='print("hello, world")'),
        work('early', action='commit', message='Too early to commit'),
        work('t', action='run', command='python app.py'),
        work('d', action='diff'),
        work('c', action='commit', message='Greet the world\n\nThe greeting left the world out.'),
        reply('Done: the pull request is up.')])
    bits.coordinator.coding.bench.cell = lambda folder, desk: BenchCell(folder, ran)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    result = await send(bits, room, message='Make widgets greet the world')
    assert result['status'] == 'succeeded', await bits.coordinator.events(1, room['id'])
    [job] = await only_job(memory)
    assert job.status == 'published' and job.task_ids == [], job.detail
    assert show(upstream, job.branch, 'app.py') == 'print("hello, world")\n'
    assert git(upstream, 'log', '-1', '--format=%s', job.branch).stdout.strip() == 'Greet the world'
    transcript = json.dumps(bits.client.calls[-1]['messages'], default=str)
    assert 'unseen_changes' in transcript and '+print(' in transcript  # the early commit was refused, then shown
    assert ran == [('python app.py', 120), 'closed']
    async with memory.sessions() as db:
        run = (await db.execute(select(CoordinationRun))).scalars().one()
        assert not (await db.execute(select(ProjectTask))).scalars().all()  # no worker was involved
    assert run.status == 'succeeded'


async def test_a_hands_on_turn_outlasts_the_chat_deadline(memory, tmp_path, upstream):
    import time
    from app.services.workbench import extend_turn
    bits = await loop(memory, tmp_path, upstream, [reply('Hi.')])
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room)
    async with memory.sessions() as db, db.begin():
        run = (await db.execute(select(CoordinationRun))).scalars().one()
        run.deadline = time.time() + 300
        run_id = run.id
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class Policy:
        deadline: float
    context = SimpleNamespace(coordination=bits.coordinator, run_id=run_id, extra={}, effective_policy=Policy(time.monotonic() + 5))
    await extend_turn(context, bits.projects.settings)
    async with memory.sessions() as db:
        assert (await db.get(CoordinationRun, run_id)).deadline > time.time() + 3500
    assert context.effective_policy.deadline > time.monotonic() + 3500 and context.extra['hands_on_steps'] == 150


async def test_the_folder_is_optimus_only_while_no_autobot_is_in_it_and_work_is_never_lost(memory, tmp_path, upstream):
    started, finish = asyncio.Event(), asyncio.Event()

    async def executor(spec, **kwargs):
        (spec.workspace / 'app.py').write_text('print("autobot")\n', encoding='utf-8')
        started.set()
        await finish.wait()
        return ExecutionResult(spec.job_id, 'succeeded', 'ok')

    bits = await loop(memory, tmp_path, upstream, [
        coding_call('a', action='start', repository='acme/widgets', goal='Job one', acceptance=['ok']), reply('Started.'),
        reply('I will check it.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Job one')
    await started.wait()
    jobs = bits.coordinator.coding
    [one] = await only_job(memory)
    with pytest.raises(CoordinationError, match='Autobot is working'):
        await jobs.bench.write(me(one), one.id, 'app.py', 'mine')
    finish.set()
    await settle(bits)
    # Another job takes the folder; job one's unpublished work comes back with job one.
    [one] = await only_job(memory)
    assert one.status == 'open'
    two = await jobs.start(me(one), 'acme/widgets', 'Job two', ['ok'], by='self')
    folder = bits.projects.state / 'office' / 'acme' / 'widgets'
    assert (folder / 'app.py').read_text(encoding='utf-8') == 'print("hello")\n'
    with pytest.raises(CoordinationError, match='another job'):
        await jobs.bench.read(me(one), one.id, 'app.py')
    await jobs.proceed(me(one), one.id, '', [], by='self')
    assert (folder / 'app.py').read_text(encoding='utf-8') == 'print("autobot")\n'
    assert (await ship(bits, one))['status'] == 'published'
    assert two['status'] == 'open'


async def test_a_changed_folder_has_to_be_looked_at_again(memory, tmp_path, upstream):
    bits = await loop(memory, tmp_path, upstream, [])
    jobs, bench = bits.coordinator.coding, bits.coordinator.coding.bench
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    ctx = SimpleNamespace(user_id=1, agent_id='optimus', room_id=room['id'], run_id=None, triggered_by='user')
    job = await jobs.start(ctx, 'widgets', 'Two edits', ['ok'], by='self')
    await bench.write(ctx, job['job_id'], 'src/new.py', 'A = 1\n')
    await bench.write(ctx, job['job_id'], 'big.txt', 'x' * 100 + '\n')
    partial = await bench.diff(ctx, job['job_id'], ['src'])
    assert '+A = 1' in partial['diff'] and partial['not_shown_yet'] == ['big.txt'] and not partial['ready_to_commit']
    with pytest.raises(CoordinationError, match='big.txt'):
        await bench.commit(ctx, job['job_id'], 'Not all of it seen')
    assert (await bench.diff(ctx, job['job_id']))['ready_to_commit']
    await bench.edit(ctx, job['job_id'], 'src/new.py', 'A = 1', 'A = 2')
    with pytest.raises(CoordinationError, match='changed since'):
        await bench.commit(ctx, job['job_id'], 'Changed after the look')
    with pytest.raises(CoordinationError, match='appears 100 times'):
        await bench.edit(ctx, job['job_id'], 'big.txt', 'x', 'y')
    await bench.diff(ctx, job['job_id'])
    done = await bench.commit(ctx, job['job_id'], 'Add the module')
    assert done['job']['status'] == 'published' and show(upstream, done['job']['publishes_to'], 'src/new.py') == 'A = 2\n'
    assert (await bench.diff(ctx, job['job_id']))['changed'] == 0


def test_hands_never_leave_the_folder(tmp_path):
    folder = tmp_path / 'repo'
    (folder / 'a').mkdir(parents=True)
    for bad in ('../x', 'a/../../x', '/etc/passwd', 'C:/x', 'a\\..\\..\\x'):
        with pytest.raises(CoordinationError):
            locate(folder, bad, missing_ok=True)
    try:
        (folder / 'link').symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip('this account cannot create links')
    with pytest.raises(CoordinationError, match='link'):
        locate(folder, 'link/x', missing_ok=True)


async def test_a_round_runs_through_the_real_worker_engine(memory, tmp_path, upstream, monkeypatch):
    """The office claims its folder and then runs the engine in it; the engine used to refuse that same folder."""
    from forge.runtime import execute
    cells = fixture_cells(monkeypatch)
    bits = await loop(memory, tmp_path, upstream, [
        coding_call('go', action='start', repository='acme/widgets', goal='Add a module', acceptance=['tests pass']),
        reply('Started.'),
        use('w1', 'write_file', path='new.py', content='VALUE = 1\n'),
        use('w2', 'run_command', command='python -m pytest'),
        reply('Added new.py; python -m pytest: 1 passed.'),
        work('d', action='diff'), work('c', action='commit', message='Add the module'), reply('It is up.')], execute)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Add a module to widgets')
    await settle(bits)
    [job] = await only_job(memory)
    assert job.status == 'published', job.detail  # checked and committed by Optimus in his report turn
    assert show(upstream, job.branch, 'new.py') == 'VALUE = 1\n'
    assert cells and all(c.closed for c in cells)
    policy = cells[0].policy
    assert policy.memory_mb == 2560 and policy.cpus == 2 and policy.pids_limit == 1024  # a real build fits
    claims = await asyncio.to_thread(bits.projects.workshop.run_status, f'source-{job.task_ids[0]}')
    assert claims['status'] == 'succeeded'


async def test_a_second_opinion_reports_back_and_publishes_nothing(memory, tmp_path, upstream):
    asked = []

    async def executor(spec, **kwargs):
        asked.append(spec)
        return ExecutionResult(spec.job_id, 'succeeded', 'Read it all.\n' + json.dumps({
            'verdict': 'request_changes', 'summary': 'It greets nobody.',
            'findings': [{'severity': 'blocking', 'file': 'app.py', 'line': 1, 'problem': 'The name is missing'}]}))

    bits = await loop(memory, tmp_path, upstream, [
        coding_call('go', action='start', by='self', repository='widgets', goal='Greet', acceptance=['ok']),
        work('w', action='write', path='app.py', content='print("hi")\n'),
        lambda seen: use('v', 'coding_job', action='review', job_id=re.search(r'job_id\W+([a-f0-9]{32})', seen).group(1)),
        reply('Asked for a second opinion.'), reply('I will fix the name.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Greet')
    await settle(bits)
    [job] = await only_job(memory)
    assert asked[0].role == 'reviewer' and not asked[0].allow_network and '+print("hi")' in asked[0].task
    report = str(bits.client.calls[-1]['messages'])
    assert 'asks for changes' in report and 'The name is missing' in report and 'app.py:1' in report
    assert job.status == 'open' and job.head_commit is None  # advice: only a commit publishes
    async with memory.sessions() as db:
        gate = (await db.execute(select(CodingGate))).scalars().one()
    assert gate.status == 'failed' and gate.reported


def ci_api(calls, state):
    """The GitHub fixture plus CI whose outcome the test sets."""
    base = github_api(calls).handler

    def handler(request):
        path = request.url.path
        if path.endswith('/check-runs'):
            runs = state['runs'] if state['base'] not in path else []
            return httpx.Response(200, json={'check_runs': runs})
        if path.endswith('/pulls/5'):
            return httpx.Response(200, json={'number': 5, 'mergeable': state.get('mergeable', True)})
        if path.endswith('/status'):
            return httpx.Response(200, json={'statuses': []})
        if path.endswith('/actions/runs'):
            return httpx.Response(200, json={'workflow_runs': []})
        if path.endswith('/logs'):
            return httpx.Response(200, content=b'collecting\n##[error]assert greeting == "hello"\nProcess completed\n')
        return base(request)
    return httpx.MockTransport(handler)


async def watched(memory, tmp_path, upstream, steps, runs):
    bits = await loop(memory, tmp_path, upstream, steps)
    settings = bits.projects.settings
    settings.optimus_ci_watch_enabled, settings.optimus_ci_poll_seconds, settings.optimus_ci_grace_seconds = True, .01, 0
    state = {'runs': runs, 'base': git(upstream, 'rev-parse', 'main').stdout.strip()}
    access = bits.coordinator.github
    access.api = GitHubAPI(access.broker, transport=ci_api(bits.calls, state))
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    ctx = SimpleNamespace(user_id=1, agent_id='optimus', room_id=room['id'], run_id=None, triggered_by='user')
    job = await bits.coordinator.coding.start(ctx, 'widgets', 'Greet', ['ok'], by='self')

    async def push(text):
        bench = bits.coordinator.coding.bench
        await bench.write(ctx, job['job_id'], 'app.py', text)
        await bench.diff(ctx, job['job_id'])
        return await bench.commit(ctx, job['job_id'], 'Change the greeting')

    async def quiet():
        for _ in range(20):
            await asyncio.gather(*list(bits.coordinator.coding._watching.values()), return_exceptions=True)
            await settle(bits)
            if not bits.coordinator.coding._watching:
                return
    return SimpleNamespace(bits=bits, state=state, push=push, quiet=quiet, job=job['job_id'])


def check(name, conclusion, status='completed'):
    return {'id': 77, 'name': name, 'status': status, 'conclusion': conclusion, 'app': {'slug': 'github-actions'},
            'html_url': 'https://github.com/acme/widgets/runs/77'}


async def test_red_ci_comes_back_with_its_log_and_the_fix_turns_it_green(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [reply('I see the cause.'), reply('All green.')], [check('tests', 'failure')])
    pushed = await ci.push('print("bye")\n')
    assert 'being watched' in pushed['next']
    await asyncio.wait_for(ci.quiet(), 30)
    told = str(ci.bits.client.calls[-1]['messages'])
    assert 'CI report' in told and 'assert greeting ==' in told and 'failure 1 in a row' in told and 'repo_work' in told
    ci.state['runs'] = [check('tests', None, 'in_progress')]
    await ci.push('print("hello!")\n')
    await asyncio.sleep(.1)
    assert len(ci.bits.client.calls) == 1  # still running: nobody is told anything
    ci.state['runs'] = [check('tests', 'success'), check('lint', 'skipped')]
    await asyncio.wait_for(ci.quiet(), 30)
    assert 'green' in str(ci.bits.client.calls[-1]['messages']) and not ci.bits.client.script
    async with memory.sessions() as db:
        gates = (await db.execute(select(CodingGate).order_by(CodingGate.created_at))).scalars().all()
    assert [g.status for g in gates] == ['failed', 'passed'] and all(g.reported for g in gates)
    assert len([c for c in ci.bits.calls if c[0] == 'POST']) == 1  # one pull request throughout


class Outbox:
    """The real decision on what is pushed; only the transport is a fixture."""
    def __init__(self, bits, sent):
        from app.services.delivery import Deliveries
        self.real, self.sent = Deliveries(bits.coordinator.sessions, bits.projects.settings, bits.profiles), sent

    async def enqueue_run(self, db, run, room, step, text):
        if run.policy.get('output_mode') == 'push' and not await self.real.more_to_come(db, run):
            self.sent.append(text)

    async def drain(self, owner): pass


async def test_the_owner_gets_one_short_message_when_the_job_is_finished(memory, tmp_path, upstream):
    def note(text, call_id, **args):
        def build(messages):
            step = work(call_id, **args)(messages)
            step.content.insert(0, Block(type='text', text=text))
            return step
        return build
    ci = await watched(memory, tmp_path, upstream, [
        note('Reading the log now.', 'r', action='read', path='app.py'),
        note('A small fix.', 'e', action='edit', path='app.py', old_text='print("bye")', new_text='print("hello!")'),
        note('Checking it.', 'd', action='diff'), note('Committing.', 'c', action='commit', message='Say hello'),
        reply('Fixed and committed.'),
        note('Looking once more.', 'r2', action='read', path='app.py'), reply('**Done.** The greeting works.')],
        [check('tests', 'failure')])
    sent = []
    ci.bits.coordinator.deliveries = Outbox(ci.bits, sent)
    await ci.push('print("bye")\n')
    while len(ci.bits.client.calls) < 5:
        await asyncio.sleep(.02)
    ci.state['runs'] = [check('tests', 'success')]
    await asyncio.wait_for(ci.quiet(), 60)
    assert not ci.bits.client.script
    assert sent == ['**Done.** The greeting works.']  # not the repair on the way, and none of the notes


async def test_ci_attempts_end_with_the_owner_and_a_restart_keeps_watching(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [reply('Telling the owner.')], [check('tests', None, 'queued')])
    ci.bits.projects.settings.optimus_ci_fix_attempts = 1
    await ci.push('print("bye")\n')
    jobs = ci.bits.coordinator.coding
    for task in list(jobs._watching.values()):  # the backend stops
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    ci.state['runs'] = [check('tests', 'failure')]
    await jobs.recover()
    await asyncio.wait_for(ci.quiet(), 30)
    assert 'Do not try again by yourself' in str(ci.bits.client.calls[-1]['messages'])


async def test_a_repository_without_ci_is_not_reported(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [], [])
    await ci.push('print("bye")\n')
    await asyncio.wait_for(ci.quiet(), 30)
    async with memory.sessions() as db:
        gate = (await db.execute(select(CodingGate))).scalars().one()
    assert gate.status == 'none' and gate.reported and not ci.bits.client.calls


async def test_a_conflicting_pull_request_is_reported_not_waited_for(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [reply('It conflicts with main.')], [])
    ci.state['mergeable'] = False
    await ci.push('print("bye")\n')
    await asyncio.wait_for(ci.quiet(), 30)
    assert 'conflicts with main' in str(ci.bits.client.calls[-1]['messages'])


def test_a_verdict_is_read_from_the_closing_object_only():
    assert verdict_of('Looks {fine} to me, approve') is None
    assert verdict_of('{"verdict": "maybe"}') is None
    got = verdict_of('Notes {"a": 1}\n```json\n{"verdict": "approve", "summary": "ok", "findings": []}\n```')
    assert got['verdict'] == 'approve' and got['summary'] == 'ok'
