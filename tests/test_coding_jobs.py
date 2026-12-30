"""Optimus's office: persistent desk folders, background rounds, his own repositories and the owner's pull requests."""
import asyncio
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models.coding_job import CodingJob
from app.models.coordination import CoordinationRun, ProjectTask
from app.models.office import OfficeProject, OfficeRound
from app.schemas.coordination import CreateRoom
from app.schemas.llm import Block, LLMMessage
from app.services.coding_jobs import CodingJobs, included
from app.services.github_access import GitHubAccess, GitHubAccessError
from app.skills.github import CodingJobSkill
from forge.runtime import ExecutionResult
from tests.test_coordination import reply, send
from tests.test_projects import project_setup


def git(cwd, *args, check=True):
    return subprocess.run(['git', '-c', 'user.name=Owner', '-c', 'user.email=owner@example.com', *args],
                          cwd=cwd, check=check, capture_output=True, text=True)


@pytest.fixture
def upstream(tmp_path):
    """A bare 'GitHub' remote whose main branch has files, an excluded .env.local and a symlink entry."""
    remote = tmp_path / 'remotes' / 'acme' / 'widgets.git'
    remote.parent.mkdir(parents=True)
    git(tmp_path, 'init', '--bare', '-q', '-b', 'main', str(remote))
    git(tmp_path, 'init', '--bare', '-q', '-b', 'main', str(remote.parent / 'fresh.git'))  # empty, for 'new'
    seed = tmp_path / 'seed'
    seed.mkdir()
    git(seed, 'init', '-q', '-b', 'main')
    (seed / 'app.py').write_text('print("hello")\n', encoding='utf-8')
    (seed / 'old.txt').write_text('remove me\n', encoding='utf-8')
    (seed / '.env.local').write_text('SECRET=kept\n', encoding='utf-8')
    (seed / 'AGENTS.md').write_text('Run python -m pytest.\n', encoding='utf-8')
    git(seed, 'add', '.')
    target = subprocess.run(['git', 'hash-object', '-w', '--stdin'], cwd=seed, input='app.py', capture_output=True,
                            text=True, check=True).stdout.strip()
    git(seed, 'update-index', '--add', '--cacheinfo', f'120000,{target},link.py')
    git(seed, 'commit', '-q', '-m', 'base')
    git(seed, 'push', '-q', str(remote), 'HEAD:refs/heads/main')
    return remote


def tree(remote, ref):
    out = git(remote, 'ls-tree', '-r', ref).stdout
    return {line.split('\t')[1]: line.split()[0] for line in out.splitlines()}


def show(remote, ref, path):
    return git(remote, 'show', f'{ref}:{path}').stdout


def github_api(calls):
    def handler(request):
        calls.append((request.method, request.url.path, dict(request.url.params),
                      json.loads(request.content) if request.content else None))
        if request.url.path == '/repos/acme/widgets':
            return httpx.Response(200, json={'full_name': 'acme/widgets', 'default_branch': 'main',
                                             'permissions': {'pull': True, 'push': True}})
        if request.url.path == '/orgs/optimus-works/repos' and request.method == 'POST':
            return httpx.Response(201, json={'full_name': 'optimus-works/fresh', 'default_branch': 'main',
                                             'html_url': 'https://github.com/optimus-works/fresh'})
        if request.url.path == '/repos/optimus-works/fresh':
            return httpx.Response(200, json={'full_name': 'optimus-works/fresh', 'default_branch': 'main'})
        if request.url.path == '/user/repos':
            return httpx.Response(200, json=[{'full_name': 'acme/widgets'}, {'full_name': 'acme/other'}])
        if request.url.path == '/repos/acme/widgets/pulls' and request.method == 'GET':
            created = any(c[0] == 'POST' for c in calls)
            return httpx.Response(200, json=[{'number': 5, 'html_url': 'https://github.com/acme/widgets/pull/5'}] if created else [])
        if request.url.path == '/repos/acme/widgets/pulls' and request.method == 'POST':
            return httpx.Response(201, json={'number': 5, 'html_url': 'https://github.com/acme/widgets/pull/5'})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def coding_call(call_id, **args):
    if args.get('action') in {'start', 'new', 'continue'}:
        args.setdefault('by', 'autobot')
    return LLMMessage([Block(type='tool_use', id=call_id, name='coding_job', input=args)], 'tool_use')


async def coding_fixture(memory, tmp_path, upstream, script, executor):
    bits = await project_setup(memory, tmp_path, script, executor)
    settings = bits.projects.settings
    settings.optimus_github_account = 'optimus-mk3'
    settings.optimus_github_commit_email = '7+optimus-mk3@users.noreply.github.com'
    settings.optimus_github_workspace_token = SecretStr('github_pat_' + 'F' * 40)
    settings.optimus_github_mirror_root = str(tmp_path / 'mirrors')
    settings.optimus_ci_watch_enabled = False  # tests/test_coding_loop.py covers CI
    calls = []
    access = GitHubAccess(settings, transport=github_api(calls))
    # Each owner/name maps to its own bare repository; optimus-works is Optimus's own organization.
    access.mirrors.remote = str(tmp_path / 'remotes').replace('\\', '/') + '/{}.git'
    (tmp_path / 'remotes' / 'optimus-works').mkdir(exist_ok=True)
    fresh = tmp_path / 'remotes' / 'acme' / 'fresh.git'
    if fresh.exists():
        fresh.rename(tmp_path / 'remotes' / 'optimus-works' / 'fresh.git')
    bits.coordinator.github = access
    bits.coordinator.coding = CodingJobs(memory.sessions, bits.projects, access, settings)
    await bits.engine._registry.register_skill(CodingJobSkill())
    bits.calls = calls
    return bits


async def settle(bits):
    """Wait for background rounds and the report turns they start."""
    jobs = bits.coordinator.coding
    for _ in range(40):
        pending = [t for t in [*jobs._driving.values(), *bits.coordinator.live.values()] if not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


async def ship(bits, job, message='Greet the world\n\nIt was too shy.'):
    """Optimus checks the diff and commits it, as he does with repo_work."""
    context = type('C', (), {'user_id': 1, 'agent_id': 'optimus', 'room_id': job.room_id, 'run_id': None})()
    shown = await bits.coordinator.coding.bench.diff(context, job.id)
    assert shown['ready_to_commit'], shown
    return (await bits.coordinator.coding.bench.commit(context, job.id, message))['job']


async def only_job(memory):
    async with memory.sessions() as db:
        return (await db.execute(select(CodingJob).order_by(CodingJob.created_at))).scalars().all()


async def test_an_owner_repository_round_runs_in_the_office_and_opens_one_pull_request(memory, tmp_path, upstream):
    rounds = []

    async def executor(spec, **kwargs):
        folder = spec.workspace
        rounds.append(spec)
        assert folder == bits.projects.state / 'office' / 'acme' / 'widgets'
        assert spec.allow_network and spec.max_iterations == 200 and spec.timeout_s == 600 and spec.memory_mb == 2560
        if len(rounds) == 1:
            assert 'Repository acme/widgets' in spec.task
            # Its git stands on the commit the job started from, so git diff shows exactly this job's change.
            assert (folder / '.git' / 'HEAD').read_text().strip() == git(upstream, 'rev-parse', 'main').stdout.strip()
            (folder / 'app.py').write_text('print("hello, world")\n', encoding='utf-8')
            (folder / 'old.txt').unlink()
            (folder / 'tests').mkdir()
            (folder / 'tests' / 'test_app.py').write_text('def test_ok():\n    assert True\n', encoding='utf-8')
            (folder / '.gitignore').write_text('dist/\n', encoding='utf-8')
            (folder / 'dist').mkdir()
            (folder / 'dist' / 'bundle.js').write_text('built\n', encoding='utf-8')
            (folder / 'node_modules' / 'left-pad').mkdir(parents=True)
            (folder / 'node_modules' / 'left-pad' / 'index.js').write_text('module.exports = 1\n', encoding='utf-8')
            (folder / '.env').write_text('LOCAL=1\n', encoding='utf-8')
        else:
            # Same job, same folder: the last round's files and installed dependencies are still there.
            assert (folder / 'app.py').read_text(encoding='utf-8') == 'print("hello, world")\n'
            assert (folder / 'node_modules' / 'left-pad' / 'index.js').exists() and (folder / 'dist' / 'bundle.js').exists()
            (folder / 'app.py').write_text('print("hello, world!")\n', encoding='utf-8')
        return ExecutionResult(spec.job_id, 'succeeded', f'Round {len(rounds)} done; python -m pytest passed')

    start = coding_call('code1', action='start', repository='widgets', goal='Greet the world',
                        acceptance=['python -m pytest passes'])
    bits = await coding_fixture(memory, tmp_path, upstream,
                                [start, reply('Started; I will report back.'), reply('Round one is ready to check.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))  # no project selected
    result = await send(bits, room, message='Make widgets greet the world')
    assert result['status'] == 'succeeded', await bits.coordinator.events(1, room['id'])
    assert result['reserved']['calls'] == 2  # the chat did not wait for the round
    await settle(bits)

    [job] = await only_job(memory)
    # An Autobot's work waits in the folder: nothing reached GitHub on its own.
    assert job.status == 'open' and 'app.py' in job.detail and job.head_commit is None
    assert job.branch not in git(upstream, 'branch', '--list').stdout and not [c for c in bits.calls if c[0] == 'POST']
    await ship(bits, job)
    [job] = await only_job(memory)
    assert job.status == 'published' and job.repository == 'acme/widgets', job.detail
    assert job.pr_url == 'https://github.com/acme/widgets/pull/5' and job.branch.startswith('optimus/greet-the-world-')
    base = git(upstream, 'rev-parse', 'main').stdout.strip()
    assert job.base_commit == base  # the owner's default branch was never pushed to
    files = tree(upstream, job.branch)
    assert 'old.txt' not in files and 'tests/test_app.py' in files and '.gitignore' in files
    assert not any(p.startswith(('dist/', 'node_modules/')) or p == '.env' for p in files)  # local only
    assert files['link.py'] == '120000' and files['.env.local'] == '100644'  # carried over untouched
    assert show(upstream, job.branch, 'app.py') == 'print("hello, world")\n'
    assert git(upstream, 'log', '-1', '--format=%an <%ae>|%P', job.branch).stdout.strip() == \
        f'optimus-mk3 <7+optimus-mk3@users.noreply.github.com>|{base}'
    posts = [c for c in bits.calls if c[0] == 'POST']
    assert len(posts) == 1 and posts[0][3]['head'] == job.branch and posts[0][3]['base'] == 'main'
    assert posts[0][3]['title'] == 'Greet the world' and 'too shy' in posts[0][3]['body']  # his own words

    # The round had a run of its own, and its report came back to the chat as an office turn.
    async with memory.sessions() as db:
        office_round = await db.get(OfficeRound, job.task_ids[0])
        own_run = await db.get(CoordinationRun, office_round.run_id)
    assert office_round.reported and office_round.status == 'finished'
    assert own_run.status == 'succeeded' and own_run.policy['office']['job_id'] == job.id
    report_call = bits.client.calls[-1]
    assert 'Office report: round 1' in str(report_call['messages']) and 'nothing is published yet' in str(report_call['messages'])
    seen = str(report_call['system']) + str(report_call['messages'])  # per-turn context may ride in the message
    assert '<office>' in seen and '"repository": "acme/widgets"' in seen

    # A second round from another chat continues in place, on the same branch and pull request.
    first_head = job.head_commit
    bits.client.script.extend([coding_call('code2', action='continue', job_id=job.id, same_change=True,
                                           goal='Add an exclamation mark',
                                           acceptance=['python -m pytest passes']), reply('Continuing.'), reply('Done.')])
    other = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    assert (await send(bits, other, message='Add an exclamation mark'))['status'] == 'succeeded'
    await settle(bits)
    [job] = await only_job(memory)
    assert job.status == 'open' and len(job.task_ids) == 2
    assert (await ship(bits, job))['status'] == 'published'
    [job] = await only_job(memory)
    assert git(upstream, 'log', '-1', '--format=%P', job.branch).stdout.strip() == first_head
    assert show(upstream, job.branch, 'app.py') == 'print("hello, world!")\n'
    assert len([c for c in bits.calls if c[0] == 'POST']) == 1
    assert not bits.client.script


async def test_a_new_job_resets_tracked_files_but_keeps_installed_dependencies(memory, tmp_path, upstream):
    seen = []

    async def executor(spec, **kwargs):
        folder = spec.workspace
        seen.append({p.name for p in folder.iterdir()})
        if len(seen) == 1:
            (folder / 'app.py').write_text('print("job one")\n', encoding='utf-8')
            (folder / 'node_modules').mkdir()
            (folder / 'node_modules' / 'cache.js').write_text('x\n', encoding='utf-8')
            (folder / '.env').write_text('LOCAL=1\n', encoding='utf-8')
        else:
            assert (folder / 'app.py').read_text(encoding='utf-8') == 'print("hello")\n'  # back on main
            assert (folder / 'node_modules' / 'cache.js').exists() and (folder / '.env').exists()
        return ExecutionResult(spec.job_id, 'succeeded', 'ok')

    script = [coding_call('a', action='start', repository='acme/widgets', goal='Job one', acceptance=['ok']),
              reply('Started.'), reply('Reported.'),
              coding_call('b', action='start', repository='acme/widgets', goal='Job two', acceptance=['ok']),
              reply('Started.'), reply('Reported.')]
    bits = await coding_fixture(memory, tmp_path, upstream, script, executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Job one')
    await settle(bits)
    await ship(bits, (await only_job(memory))[0])
    await send(bits, room, message='Job two', input_id='two')
    await settle(bits)
    first, second = await only_job(memory)
    assert first.status == 'published' and second.status == 'no_changes', (first.detail, second.detail)
    async with memory.sessions() as db:
        desks = (await db.execute(select(OfficeProject))).scalars().all()
    assert len(desks) == 1 and desks[0].folder_job == second.id and desks[0].project_id == first.project_id


async def test_optimus_pushes_his_own_repositories_and_builds_new_ones_from_scratch(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        folder = spec.workspace
        if 'is empty' in spec.task:
            assert not any(folder.iterdir()) and 'Optimus reads your diff' in spec.task
            (folder / 'README.md').write_text('# Fresh\n', encoding='utf-8')
            (folder / 'main.py').write_text('print("fresh")\n', encoding='utf-8')
        else:
            (folder / 'app.py').write_text('print("mine now")\n', encoding='utf-8')
        return ExecutionResult(spec.job_id, 'succeeded', 'Built it')

    script = [coding_call('n', action='new', name='fresh', description='A fresh app', goal='Build a fresh app',
                          acceptance=['python main.py prints fresh']), reply('Building.'), reply('Fresh is live.')]
    bits = await coding_fixture(memory, tmp_path, upstream, script, executor)
    bits.projects.settings.optimus_github_org = 'optimus-works'
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Build yourself a fresh app')
    await settle(bits)
    await ship(bits, (await only_job(memory))[0])
    [job] = await only_job(memory)
    fresh = tmp_path / 'remotes' / 'optimus-works' / 'fresh.git'
    assert job.repository == 'optimus-works/fresh' and job.status == 'published' and job.base_commit == '', job.detail
    assert show(fresh, 'main', 'main.py') == 'print("fresh")\n'
    assert git(fresh, 'log', '-1', '--format=%P', 'main').stdout.strip() == ''  # its first commit
    assert job.pr_url is None and not [c for c in bits.calls if c[0] == 'POST' and c[1].endswith('/pulls')]
    create = next(c for c in bits.calls if c[1] == '/orgs/optimus-works/repos')
    assert create[3]['private'] is True and create[3]['name'] == 'fresh'
    async with memory.sessions() as db:
        desk = (await db.execute(select(OfficeProject))).scalar_one()
    assert desk.mine and desk.summary == 'A fresh app' and desk.folder_commit == job.head_commit


async def test_a_round_interrupted_by_a_restart_is_released_and_reported(memory, tmp_path, upstream):
    started = asyncio.Event()

    async def executor(spec, **kwargs):
        (spec.workspace / 'app.py').write_text('print("half done")\n', encoding='utf-8')
        started.set()
        await asyncio.Event().wait()  # still working when the backend stops

    script = [coding_call('a', action='start', repository='acme/widgets', goal='Long job', acceptance=['ok']),
              reply('Started.'), reply('The restart interrupted it; continuing next round.')]
    bits = await coding_fixture(memory, tmp_path, upstream, script, executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Long job')
    await started.wait()
    jobs = bits.coordinator.coding
    bits.coordinator.closing = True  # shutdown cancels the round mid-flight
    for task in list(jobs._driving.values()):
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    bits.coordinator.closing = False
    [job] = await only_job(memory)
    async with memory.sessions() as db:
        assert not (await db.get(OfficeRound, job.task_ids[0])).reported  # nobody can be told during shutdown
    await jobs.recover()
    await settle(bits)
    [job] = await only_job(memory)
    async with memory.sessions() as db:
        office_round = await db.get(OfficeRound, job.task_ids[0])
        task = await db.get(ProjectTask, job.task_ids[0])
    assert job.status == 'failed' and task.status == 'cancelled'
    assert office_round.status == 'interrupted' and office_round.reported
    # The folder keeps the partial work and is free for the next round.
    assert (bits.projects.state / 'office' / 'acme' / 'widgets' / 'app.py').read_text(encoding='utf-8') == 'print("half done")\n'
    assert (await asyncio.to_thread(bits.projects.workshop.run_status, f'source-{task.id}'))['status'] == 'cancelled'


async def test_optimus_cannot_chain_rounds_forever_on_his_own(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        return ExecutionResult(spec.job_id, 'succeeded', 'ok')

    bits = await coding_fixture(memory, tmp_path, upstream, [], executor)
    bits.projects.settings.optimus_office_max_rounds = 1
    job_id = 'a' * 32
    async with memory.sessions() as db, db.begin():
        db.add(CodingJob(id=job_id, user_id=1, agent_id='optimus', repository='acme/widgets', default_branch='main',
                         base_commit='', branch='optimus/x-aaaaaaaa', project_id=bits.project['id'], goal='x',
                         acceptance=['y'], status='published', task_ids=['b' * 32]))
    from app.services.coordination_budget import CoordinationError
    automated = type('C', (), {'user_id': 1, 'agent_id': 'optimus', 'room_id': None, 'triggered_by': 'n8n'})()
    with pytest.raises(CoordinationError, match='ask before running more'):
        await bits.coordinator.coding.proceed(automated, job_id, 'more', ['ok'])


async def test_a_worker_that_changes_nothing_publishes_nothing(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        return ExecutionResult(spec.job_id, 'succeeded', 'Nothing needed changing')

    start = coding_call('code1', action='start', repository='acme/widgets', goal='Check the greeting', acceptance=['ok'])
    bits = await coding_fixture(memory, tmp_path, upstream, [start, reply('Started.'), reply('Nothing to change.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Check widgets')
    await settle(bits)
    async with memory.sessions() as db:
        job = (await db.execute(select(CodingJob))).scalar_one()
    assert job.status == 'no_changes' and job.head_commit is None
    assert job.branch not in git(upstream, 'branch', '--list').stdout
    assert not [c for c in bits.calls if c[0] == 'POST']


async def test_a_moved_remote_branch_blocks_instead_of_forcing(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        (spec.workspace / 'app.py').write_text('print("changed")\n', encoding='utf-8')
        return ExecutionResult(spec.job_id, 'succeeded', 'Changed')

    start = coding_call('code1', action='start', repository='acme/widgets', goal='Change it', acceptance=['ok'])
    bits = await coding_fixture(memory, tmp_path, upstream, [start, reply('Started.'), reply('Done.')], executor)
    original = CodingJobs._publish

    async def publish_after_someone_pushed(self, job_id):
        async with memory.sessions() as db:
            branch = (await db.get(CodingJob, job_id)).branch
        git(upstream, 'branch', branch, 'main')  # the owner pushed something to the same branch name
        seed = tmp_path / 'seed'
        (seed / 'other.txt').write_text('owner\n', encoding='utf-8')
        git(seed, 'add', '.')
        git(seed, 'commit', '-q', '-m', 'owner change')
        git(seed, 'push', '-q', '-f', str(upstream), f'HEAD:refs/heads/{branch}')
        return await original(self, job_id)

    CodingJobs._publish = publish_after_someone_pushed
    try:
        room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
        await send(bits, room, message='Change widgets')
        await settle(bits)
        await ship(bits, (await only_job(memory))[0])
    finally:
        CodingJobs._publish = original
    async with memory.sessions() as db:
        job = (await db.execute(select(CodingJob))).scalar_one()
    assert job.status == 'blocked' and 'Push of' in job.detail and job.pending_commit
    assert show(upstream, job.branch, 'other.txt') == 'owner\n'  # their work was not overwritten


async def test_start_refuses_a_repository_optimus_cannot_push_and_ambiguous_names(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        raise AssertionError('no worker should start')

    bits = await coding_fixture(memory, tmp_path, upstream, [], executor)
    jobs = bits.coordinator.coding

    async def read_only_repo(name):
        return {'full_name': 'acme/widgets', 'default_branch': 'main', 'permissions': {'push': False}}

    bits.coordinator.github.resolve = read_only_repo
    from app.services.coordination_budget import CoordinationError
    with pytest.raises(CoordinationError, match='cannot push'):
        await jobs.start(type('C', (), {'user_id': 1, 'agent_id': 'optimus', 'room_id': None})(), 'widgets', 'x', ['y'])
    access = GitHubAccess(bits.projects.settings, transport=github_api([]))
    with pytest.raises(GitHubAccessError, match='matches 0 repositories'):
        await access.resolve('gadgets')
    assert (await access.resolve('Widgets'))['full_name'] == 'acme/widgets'


def test_included_matches_the_worker_snapshot_rules():
    assert included('app/main.py') and included('.env.example') and included('docs/.envrc')
    assert not included('.env') and not included('config/.env.local') and not included('web/node_modules/x.js')
    assert not included('.git/config') and not included('pkg/__pycache__/m.pyc')


def test_only_optimus_has_coding_job_and_it_is_explained():
    from app.integration import domain_tool_names
    assert 'coding_job' in domain_tool_names('optimus') and 'coding_job' not in domain_tool_names('speda')
    skill = CodingJobSkill()
    assert not skill.read_only and skill.description.count('. ') >= 3
    prompt = Path('app/profiles/characters/optimus.md').read_text(encoding='utf-8')
    assert 'coding_job' in prompt and 'selected or not' in prompt and 'action=\"new\"' in prompt
