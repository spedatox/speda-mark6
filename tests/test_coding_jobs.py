"""Phase C: Optimus coding jobs from any chat, published as a branch and one pull request."""
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.models.coding_job import CodingJob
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
    remote = tmp_path / 'remote.git'
    git(tmp_path, 'init', '--bare', '-q', '-b', 'main', str(remote))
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
    return LLMMessage([Block(type='tool_use', id=call_id, name='coding_job', input=args)], 'tool_use')


async def coding_fixture(memory, tmp_path, upstream, script, executor):
    bits = await project_setup(memory, tmp_path, script, executor)
    settings = bits.projects.settings
    settings.optimus_github_account = 'optimus-mk3'
    settings.optimus_github_commit_email = '7+optimus-mk3@users.noreply.github.com'
    settings.optimus_github_workspace_token = SecretStr('github_pat_' + 'F' * 40)
    settings.optimus_github_mirror_root = str(tmp_path / 'mirrors')
    calls = []
    access = GitHubAccess(settings, transport=github_api(calls))
    access.mirrors.remote = str(upstream).replace('\\', '/')
    bits.coordinator.github = access
    bits.coordinator.coding = CodingJobs(memory.sessions, bits.projects, access, settings)
    await bits.engine._registry.register_skill(CodingJobSkill())
    bits.calls = calls
    return bits


async def test_a_chat_without_a_project_changes_a_repository_and_opens_one_pull_request(memory, tmp_path, upstream):
    rounds = []

    async def executor(spec, **kwargs):
        folder = spec.workspace
        rounds.append(sorted(p.name for p in folder.iterdir()))
        if len(rounds) == 1:
            assert 'Repository acme/widgets' in spec.task and not (folder / '.git').exists()
            (folder / 'app.py').write_text('print("hello, world")\n', encoding='utf-8')
            (folder / 'old.txt').unlink()
            (folder / 'tests').mkdir()
            (folder / 'tests' / 'test_app.py').write_text('def test_ok():\n    assert True\n', encoding='utf-8')
        else:
            assert (folder / 'app.py').read_text(encoding='utf-8') == 'print("hello, world")\n'
            (folder / 'app.py').write_text('print("hello, world!")\n', encoding='utf-8')
        return ExecutionResult(spec.job_id, 'succeeded', f'Round {len(rounds)} done; python -m pytest passed')

    start = coding_call('code1', action='start', repository='widgets', goal='Greet the world',
                        acceptance=['python -m pytest passes'])
    bits = await coding_fixture(memory, tmp_path, upstream, [start, reply('Started; I will report the PR.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))  # no project selected
    result = await send(bits, room, message='Make widgets greet the world')
    assert result['status'] == 'succeeded', await bits.coordinator.events(1, room['id'])

    async with memory.sessions() as db:
        job = (await db.execute(select(CodingJob))).scalar_one()
    assert job.status == 'published' and job.repository == 'acme/widgets', job.detail
    assert job.pr_url == 'https://github.com/acme/widgets/pull/5' and job.branch.startswith('optimus/greet-the-world-')
    base = git(upstream, 'rev-parse', 'main').stdout.strip()
    assert job.base_commit == base  # the default branch was never pushed to
    files = tree(upstream, job.branch)
    assert 'old.txt' not in files and 'tests/test_app.py' in files
    assert files['link.py'] == '120000' and files['.env.local'] == '100644'  # carried over untouched
    assert show(upstream, job.branch, 'app.py') == 'print("hello, world")\n'
    assert show(upstream, job.branch, '.env.local') == 'SECRET=kept\n'
    assert git(upstream, 'log', '-1', '--format=%an <%ae>|%P', job.branch).stdout.strip() == \
        f'optimus-mk3 <7+optimus-mk3@users.noreply.github.com>|{base}'
    posts = [c for c in bits.calls if c[0] == 'POST']
    assert len(posts) == 1 and posts[0][3]['head'] == job.branch and posts[0][3]['base'] == 'main'

    # A second round from another chat lands on the same branch and pull request.
    first_head = job.head_commit
    assert not bits.client.script  # the first chat's turns are all spent
    bits.client.script.extend([coding_call('code2', action='continue', job_id=job.id, goal='Add an exclamation mark',
                                           acceptance=['python -m pytest passes']), reply('Continuing.')])
    other = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    assert (await send(bits, other, message='Add an exclamation mark'))['status'] == 'succeeded'
    async with memory.sessions() as db:
        job = await db.get(CodingJob, job.id)
    assert job.status == 'published' and len(job.task_ids) == 2
    assert git(upstream, 'log', '-1', '--format=%P', job.branch).stdout.strip() == first_head
    assert show(upstream, job.branch, 'app.py') == 'print("hello, world!")\n'
    assert len([c for c in bits.calls if c[0] == 'POST']) == 1


async def test_a_worker_that_changes_nothing_publishes_nothing(memory, tmp_path, upstream):
    async def executor(spec, **kwargs):
        return ExecutionResult(spec.job_id, 'succeeded', 'Nothing needed changing')

    start = coding_call('code1', action='start', repository='acme/widgets', goal='Check the greeting', acceptance=['ok'])
    bits = await coding_fixture(memory, tmp_path, upstream, [start, reply('Started.'), reply('Nothing to change.')], executor)
    room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
    await send(bits, room, message='Check widgets')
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

    async def publish_after_someone_pushed(self, job_id, task):
        async with memory.sessions() as db:
            branch = (await db.get(CodingJob, job_id)).branch
        git(upstream, 'branch', branch, 'main')  # the owner pushed something to the same branch name
        seed = tmp_path / 'seed'
        (seed / 'other.txt').write_text('owner\n', encoding='utf-8')
        git(seed, 'add', '.')
        git(seed, 'commit', '-q', '-m', 'owner change')
        git(seed, 'push', '-q', '-f', str(upstream), f'HEAD:refs/heads/{branch}')
        return await original(self, job_id, task)

    CodingJobs._publish = publish_after_someone_pushed
    try:
        room = await bits.coordinator.create(1, CreateRoom(lead='optimus'))
        await send(bits, room, message='Change widgets')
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
    assert 'coding_job' in prompt and 'does not have to select a project' in prompt
