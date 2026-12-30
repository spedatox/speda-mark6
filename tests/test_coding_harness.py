"""What went wrong in Optimus's first own fix (chat 2651, 2026-12-30), each kept from happening again.

A stale git in the folder showed one changed file while the commit undid 13 published ones; an unrelated
bug went onto an old job's pull request; a build could not outlast its container; a phone call cost the turn
its step allowance; and a green report hid both a merge and that no check had touched the changed code.
"""
import asyncio
import subprocess

import httpx
import pytest
from sqlalchemy import select
from types import SimpleNamespace

from app.models.coding_job import CodingGate, CodingJob
from app.schemas.coordination import CreateRoom
from app.services.coordination_budget import CoordinationError
from app.services.github_access import GitHubAPI
from tests.test_coding_jobs import git, settle, show, upstream  # noqa: F401
from tests.test_coding_loop import check, ci_api, loop, watched
from tests.test_coordination import reply


async def opened(memory, tmp_path, upstream, steps=()):
    bits = await loop(memory, tmp_path, upstream, list(steps))
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    ctx = SimpleNamespace(user_id=1, agent_id='optimus', room_id=room['id'], run_id=None, triggered_by='user')
    jobs = bits.coordinator.coding
    job = (await jobs.start(ctx, 'widgets', 'Greet', ['ok'], by='self'))['job_id']
    async with memory.sessions() as db:
        row = await db.get(CodingJob, job)
        desk = await jobs._desk_of(row)
    folder = await jobs.folder(row, desk)
    return SimpleNamespace(bits=bits, ctx=ctx, jobs=jobs, bench=jobs.bench, job=job, folder=folder)


async def publish(o, path, text, message='Change the greeting', **options):
    await o.bench.write(o.ctx, o.job, path, text)
    await o.bench.diff(o.ctx, o.job)
    return await o.bench.commit(o.ctx, o.job, message, **options)


class ShellCell:
    """Runs the command on the folder itself; `gate` holds it like a long build."""
    def __init__(self, folder, gate=None):
        self.folder, self.gate, self.closed = folder, gate, False

    async def run(self, command, timeout=None, on_output=None):
        from forge.cell.base import CommandResult
        if self.gate:
            on_output('stdout', 'compiling\n')
            await self.gate.wait()
            return CommandResult('BUILD SUCCESSFUL', '', 0)
        done = subprocess.run(['git', '-c', 'safe.directory=*', *command.split()[1:]], cwd=self.folder, capture_output=True, text=True)
        return CommandResult(done.stdout, done.stderr, done.returncode)

    async def close(self):
        self.closed = True


async def test_git_in_the_folder_tells_the_same_story_as_the_commit(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream)
    o.bench.cell = lambda folder, desk: ShellCell(folder)

    async def run(command):
        return (await o.bench.run(o.ctx, o.job, command))['stdout'].strip()
    assert await run('git status --porcelain') == ''
    assert await run('git rev-parse HEAD') == git(upstream, 'rev-parse', 'main').stdout.strip()
    await publish(o, 'app.py', 'print("published")\n')
    assert await run('git status --porcelain') == ''  # HEAD moved with the published commit
    assert await run('git log -1 --format=%s') == 'Change the greeting'
    # Undoing local edits goes back to the published work, never to what was there before the job.
    await o.bench.write(o.ctx, o.job, 'app.py', 'print("scratch")\n')
    assert await run('git status --porcelain') == 'M app.py'
    await run('git checkout -- app.py')
    assert (o.folder / 'app.py').read_text(encoding='utf-8') == 'print("published")\n'
    # A local commit does not hide a change from the next look.
    await o.bench.write(o.ctx, o.job, 'app.py', 'print("hidden")\n')
    await run('git -c user.name=w -c user.email=w@w commit -qam local')
    assert await run('git status --porcelain') == 'M app.py'


async def test_a_new_job_does_not_inherit_the_old_folder_history(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream)
    await publish(o, 'app.py', 'print("first job")\n')
    await o.jobs.start(o.ctx, 'widgets', 'Another problem', ['ok'], by='self')
    head = (o.folder / '.git' / 'HEAD').read_text().strip()
    assert head == git(upstream, 'rev-parse', 'main').stdout.strip()


async def test_a_commit_that_undoes_published_work_is_refused_until_it_is_meant(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream)
    before = (o.folder / 'app.py').read_text(encoding='utf-8')
    await publish(o, 'app.py', 'print("published")\n')
    await o.bench.write(o.ctx, o.job, 'app.py', before)
    await o.bench.write(o.ctx, o.job, 'other.txt', 'unrelated\n')
    assert (await o.bench.diff(o.ctx, o.job))['undoes_published_work'] == ['app.py']
    with pytest.raises(CoordinationError) as refused:
        await o.bench.commit(o.ctx, o.job, 'An unrelated fix')
    assert refused.value.code == 'undoes_published_work'
    result = await o.bench.commit(o.ctx, o.job, 'Take the greeting back', undo_published=True)
    assert show(upstream, result['job']['publishes_to'], 'app.py') == before


async def test_a_different_problem_does_not_land_on_a_published_job(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream)
    assert (await o.jobs.proceed(o.ctx, o.job, '', [], by='self'))['status'] == 'open'  # nothing published yet
    await publish(o, 'app.py', 'print("published")\n')
    with pytest.raises(CoordinationError) as asked:
        await o.jobs.proceed(o.ctx, o.job, 'Fix image uploads', [], by='self')
    assert asked.value.code == 'same_change' and 'Greet' in str(asked.value)
    assert (await o.jobs.proceed(o.ctx, o.job, 'Louder', [], by='self', same_change=True))['status'] == 'open'


async def test_a_finished_pull_request_takes_no_more_commits(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [reply('ok'), reply('ok')], [check('tests', 'success')])
    await ci.push('print("one")\n')
    await asyncio.wait_for(ci.quiet(), 30)
    access = ci.bits.coordinator.github
    access.api = GitHubAPI(access.broker, transport=merged(ci))
    with pytest.raises(CoordinationError) as refused:
        await ci.push('print("two")\n')
    assert refused.value.code == 'pull_request_finished'


def merged(ci):
    base = ci_api(ci.bits.calls, ci.state).handler

    def handler(request):
        if request.url.path.endswith('/pulls/5'):
            return httpx.Response(200, json={'number': 5, 'state': 'closed', 'merged': True})
        if request.url.path.endswith('/actions/workflows'):
            return httpx.Response(200, json={'workflows': [
                {'id': 9, 'name': 'android', 'path': '.github/workflows/android.yml', 'state': 'active'}]})
        return base(request)
    return httpx.MockTransport(handler)


async def test_a_green_report_says_what_was_not_checked_and_that_it_is_merged(memory, tmp_path, upstream):
    ci = await watched(memory, tmp_path, upstream, [reply('Done.')], [check('tests', None, 'in_progress')])
    await ci.push('print("one")\n')
    access = ci.bits.coordinator.github
    access.api = GitHubAPI(access.broker, transport=merged(ci))
    ci.state['runs'] = [check('tests', 'success'), check('release', 'skipped')]
    await asyncio.wait_for(ci.quiet(), 30)
    told = str(ci.bits.client.calls[-1]['messages'])
    assert 'Checks: tests.' in told and 'Skipped: release.' in told
    assert 'did not run on this commit: android (.github/workflows/android.yml)' in told
    assert 'app.py' in told and 'already merged' in told


async def test_a_long_command_runs_in_the_background_and_reports_back(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream, [reply('The build passed.')])
    gate, cells = asyncio.Event(), []
    o.bench.cell = lambda folder, desk, seconds=None: cells.append(ShellCell(folder, gate)) or cells[-1]
    started = await o.bench.start_command(o.ctx, o.job, './gradlew build')
    assert started['status'] == 'running' and started['limit_seconds'] == 3600
    await asyncio.sleep(.05)
    assert (await o.bench.output(o.ctx, o.job))['stdout'] == 'compiling\n'
    with pytest.raises(CoordinationError) as held:
        await o.bench.write(o.ctx, o.job, 'app.py', 'x')
    assert held.value.code == 'command_running'
    gate.set()
    await settle(o.bits)
    told = str(o.bits.client.calls[-1]['messages'])
    assert 'Command report' in told and 'exit code 0' in told and 'BUILD SUCCESSFUL' in told and cells[0].closed
    await o.bench.write(o.ctx, o.job, 'app.py', 'x\n')  # free again


async def test_a_background_command_can_be_stopped_and_a_restart_reports_it(memory, tmp_path, upstream):
    o = await opened(memory, tmp_path, upstream, [reply('It was cut off.')])
    cells = []
    o.bench.cell = lambda folder, desk, seconds=None: cells.append(ShellCell(folder, asyncio.Event())) or cells[-1]
    await o.bench.start_command(o.ctx, o.job, 'sleep 999')
    await asyncio.sleep(.05)
    stopped = await o.bench.stop(o.ctx, o.job)
    assert stopped['state'] == 'stopped' and stopped['stdout'] == 'compiling\n' and cells[0].closed
    assert not o.bits.client.calls  # he ended it himself: no report
    await o.bench.start_command(o.ctx, o.job, 'sleep 999')
    await asyncio.sleep(.05)
    [task] = [t for t in o.jobs._driving.values() if not t.done()]
    task.cancel()  # the process goes down
    await asyncio.gather(task, return_exceptions=True)
    o.jobs._driving.clear()
    await o.jobs.recover()
    await settle(o.bits)
    assert 'cut off by a restart' in str(o.bits.client.calls[-1]['messages'])
    async with memory.sessions() as db:
        gates = (await db.execute(select(CodingGate).order_by(CodingGate.created_at))).scalars().all()
    assert [g.status for g in gates] == ['stopped', 'interrupted'] and all(g.reported for g in gates)
