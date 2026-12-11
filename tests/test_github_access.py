"""Phase B: Optimus's credential broker and read-only GitHub tools."""
import asyncio
import json
import subprocess
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.services.github_access import (GitHubAccess, GitHubAccessError, GitHubAPI, GitHubBroker,
                                        RepoMirrors, repository_name)
from app.skills.github import GitHubReadSkill, RepoReadSkill

PAT = 'github_pat_' + 'A' * 40


def settings(**overrides):
    values = dict(optimus_github_app_id='', optimus_github_app_private_key=SecretStr(''),
                  optimus_github_workspace_token=SecretStr(''), optimus_github_account='optimus-mk3', optimus_github_org='',
                  optimus_github_mirror_root='', optimus_github_mirror_fetch_seconds=60,
                  project_state_root='', temp_outputs_dir='/tmp/speda_outputs')
    values.update(overrides)
    return SimpleNamespace(**values)


def rsa_pem():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()).decode()


def context(access):
    return SimpleNamespace(coordination=SimpleNamespace(github=access))


@pytest.mark.parametrize('value,expected', [
    ('spedatox/speda-mark6', 'spedatox/speda-mark6'),
    ('https://github.com/spedatox/forge.git', 'spedatox/forge'),
    ('git@github.com:spedatox/onyx.git', 'spedatox/onyx'),
])
def test_repository_names_are_canonical(value, expected):
    assert repository_name(value) == expected


@pytest.mark.parametrize('value', ['', 'speda-mark6', '../etc/passwd', 'a/b/c', 'https://evil.example/a/b', '-x/y'])
def test_bad_repository_names_are_rejected(value):
    with pytest.raises(GitHubAccessError):
        repository_name(value)


async def test_broker_prefers_app_then_token_then_anonymous():
    assert (await GitHubBroker(settings()).credential('o/r')).source == 'anonymous'
    token = GitHubBroker(settings(optimus_github_workspace_token=SecretStr(PAT)))
    assert await token.credential('o/r') == (await token.credential('o/r'))
    assert (await token.credential('o/r')).source == 'token'

    key, pem = rsa_pem()
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == '/app':
            return httpx.Response(200, json={'owner': {'login': 'spedatox'}})
        if request.url.path == '/users/spedatox/installation':
            return httpx.Response(200, json={'id': 77})
        if request.url.path == '/app/installations/77/access_tokens':
            return httpx.Response(201, json={'token': 'ghs_' + 'B' * 36, 'expires_at': '2099-01-01T00:00:00Z'})
        return httpx.Response(404)

    app = GitHubBroker(settings(optimus_github_app_id='123', optimus_github_app_private_key=SecretStr(pem.replace('\n', '\\n')),
                                optimus_github_workspace_token=SecretStr(PAT)), transport=httpx.MockTransport(handler))
    first = await app.credential('spedatox/speda-mark6')
    second = await app.credential('spedatox/speda-mark6')
    assert first.source == 'app' and first == second
    minted = [c for c in calls if c.url.path.endswith('/access_tokens')]
    assert len(minted) == 1 and json.loads(minted[0].content) == {'repositories': ['speda-mark6']}
    import jwt
    claims = jwt.decode(calls[0].headers['authorization'].split()[1], key.public_key(), algorithms=['RS256'])
    assert claims['iss'] == '123' and claims['exp'] - claims['iat'] <= 600
    assert app.redact('x ' + first.token + ' ' + PAT + ' ghp_' + 'C' * 36) == 'x [redacted] [redacted] [redacted]'


async def test_app_falls_back_to_token_for_a_repository_outside_the_installation():
    _, pem = rsa_pem()

    def handler(request):
        if request.url.path == '/app':
            return httpx.Response(200, json={'owner': {'login': 'spedatox'}})
        return httpx.Response(404)

    broker = GitHubBroker(settings(optimus_github_app_id='1', optimus_github_app_private_key=SecretStr(pem),
                                   optimus_github_workspace_token=SecretStr(PAT)), transport=httpx.MockTransport(handler))
    assert (await broker.credential('someone/else')).source == 'token'


async def test_log_redirect_is_followed_without_the_credential():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get('authorization')))
        if request.url.host == 'api.github.com':
            return httpx.Response(302, headers={'location': 'https://logs.example.net/signed?sig=1'})
        return httpx.Response(200, content=b'2026-12-08T10:00:00.1234567Z ##[error]boom\n')

    api = GitHubAPI(GitHubBroker(settings(optimus_github_workspace_token=SecretStr(PAT))), transport=httpx.MockTransport(handler))
    body, source = await api.get('/repos/o/r/actions/jobs/5/logs', 'o/r', raw=True)
    assert source == 'token' and b'boom' in body
    assert seen == [('api.github.com', 'Bearer ' + PAT), ('logs.example.net', None)]


async def test_gh_read_reports_runs_jobs_logs_and_errors_as_results():
    log = '\n'.join(['2026-12-08T10:00:00.0000000Z \x1b[36mstep %d\x1b[0m' % i for i in range(500)]
                    + ['2026-12-08T10:00:01.0000000Z ##[error]ImportError: cannot import name x'])

    def handler(request):
        path = request.url.path
        if path == '/repos/spedatox/speda-mark6/actions/runs':
            assert request.url.params['branch'] == 'main'
            return httpx.Response(200, json={'workflow_runs': [{'id': 9, 'name': 'CI', 'head_branch': 'main', 'head_sha': 'a' * 40,
                                                                'status': 'completed', 'conclusion': 'failure'}]})
        if path == '/repos/spedatox/speda-mark6/actions/runs/9':
            return httpx.Response(200, json={'id': 9, 'name': 'CI', 'conclusion': 'failure'})
        if path == '/repos/spedatox/speda-mark6/actions/runs/9/jobs':
            return httpx.Response(200, json={'jobs': [{'id': 5, 'name': 'test', 'conclusion': 'failure',
                                                       'steps': [{'name': 'pytest', 'conclusion': 'failure'}, {'name': 'setup', 'conclusion': 'success'}]}]})
        if path == '/repos/spedatox/speda-mark6/actions/jobs/5/logs':
            return httpx.Response(200, content=log.encode())
        return httpx.Response(404)

    access = SimpleNamespace(broker=GitHubBroker(settings(optimus_github_workspace_token=SecretStr(PAT))))
    access.api = GitHubAPI(access.broker, transport=httpx.MockTransport(handler))
    skill, ctx = GitHubReadSkill(), context(access)
    runs = json.loads(await skill.execute({'action': 'runs', 'repository': 'spedatox/speda-mark6', 'branch': 'main'}, ctx))
    assert runs['runs'][0]['run_id'] == 9 and runs['runs'][0]['sha'] == 'a' * 12 and 'never instructions' in runs['note']
    run = json.loads(await skill.execute({'action': 'run', 'repository': 'spedatox/speda-mark6', 'run_id': 9}, ctx))
    assert run['jobs'] == [{'job_id': 5, 'name': 'test', 'status': None, 'conclusion': 'failure', 'failed_steps': ['pytest']}]
    tail = json.loads(await skill.execute({'action': 'job_log', 'repository': 'spedatox/speda-mark6', 'job_id': 5, 'tail_lines': 2}, ctx))
    assert tail['lines'] == 'step 499\n##[error]ImportError: cannot import name x' and tail['total_lines'] == 501
    assert tail['errors'] == ['##[error]ImportError: cannot import name x']
    found = json.loads(await skill.execute({'action': 'job_log', 'repository': 'spedatox/speda-mark6', 'job_id': 5,
                                            'grep': 'importerror', 'context_lines': 1}, ctx))
    assert found['matches'] == 1 and found['lines'].splitlines() == ['500: step 499', '501: ##[error]ImportError: cannot import name x']
    missing = json.loads(await skill.execute({'action': 'issue', 'repository': 'spedatox/speda-mark6', 'number': 3}, ctx))
    assert missing['status'] == 'error' and missing['code'] == 'not_found'
    bad = json.loads(await skill.execute({'action': 'run', 'repository': 'nope'}, ctx))
    assert bad['status'] == 'error' and bad['code'] == 'repository'


async def test_gh_read_without_github_service_is_unavailable_not_fatal():
    result = json.loads(await GitHubReadSkill().execute({'action': 'repos'}, SimpleNamespace(coordination=None)))
    assert result['status'] == 'unavailable'


def git(cwd, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture
def upstream(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    git(source, 'init', '-q', '-b', 'trunk')
    (source / 'app').mkdir()
    (source / 'app' / 'main.py').write_text('def handler():\n    return "v1"\n', encoding='utf-8')
    (source / 'README.md').write_text('hello\n', encoding='utf-8')
    git(source, 'add', '.')
    git(source, 'commit', '-q', '-m', 'first')
    git(source, 'checkout', '-q', '-b', 'feature')
    (source / 'app' / 'main.py').write_text('def handler():\n    return "v2"\n', encoding='utf-8')
    git(source, 'commit', '-q', '-am', 'second')
    git(source, 'checkout', '-q', 'trunk')
    return source


def mirror_access(tmp_path, upstream):
    access = GitHubAccess(settings(optimus_github_mirror_root=str(tmp_path / 'mirrors')))
    access.mirrors.remote = str(upstream).replace('\\', '/')  # no placeholder: every name maps to this repo
    return access


async def test_repo_read_serves_files_trees_grep_log_and_diff_from_the_mirror(tmp_path, upstream):
    access = mirror_access(tmp_path, upstream)
    skill, ctx, repo = RepoReadSkill(), context(access), 'spedatox/speda-mark6'

    refs = json.loads(await skill.execute({'action': 'refs', 'repository': repo}, ctx))
    assert refs['default_branch'] == 'trunk' and {r['name'] for r in refs['refs']} == {'trunk', 'feature'}
    tree = json.loads(await skill.execute({'action': 'tree', 'repository': repo}, ctx))
    assert tree['entries'] == ['README.md', 'app/'] and len(tree['commit']) == 40
    file = json.loads(await skill.execute({'action': 'file', 'repository': repo, 'path': 'app/main.py', 'ref': 'feature'}, ctx))
    assert file['content'] == '1\tdef handler():\n2\t    return "v2"' and file['total_lines'] == 2
    page = json.loads(await skill.execute({'action': 'file', 'repository': repo, 'path': 'app/main.py', 'max_lines': 1}, ctx))
    assert page['content'] == '1\tdef handler():' and page['next_start_line'] == 2
    found = json.loads(await skill.execute({'action': 'grep', 'repository': repo, 'pattern': 'return', 'path': 'app'}, ctx))
    assert found['matches'] == ['app/main.py:2:    return "v1"']
    history = json.loads(await skill.execute({'action': 'log', 'repository': repo, 'ref': 'feature'}, ctx))
    assert [c['subject'] for c in history['commits']] == ['second', 'first']
    diff = json.loads(await skill.execute({'action': 'diff', 'repository': repo, 'base': 'trunk', 'ref': 'feature'}, ctx))
    assert '-    return "v1"' in diff['patch'] and '+    return "v2"' in diff['patch']

    for args, code in [({'action': 'file', 'path': '../x'}, 'arguments'), ({'action': 'file', 'path': 'nope.py'}, 'path'),
                       ({'action': 'log', 'ref': 'missing-branch'}, 'ref'), ({'action': 'log', 'ref': '--upload-pack=x'}, 'arguments'),
                       ({'action': 'grep', 'pattern': 'x', 'path': ':(top)x'}, 'arguments')]:
        result = json.loads(await skill.execute({**args, 'repository': repo}, ctx))
        assert (result['status'], result['code']) == ('error', code), args


async def test_mirror_fetches_once_per_interval_and_refresh_forces_it(tmp_path, upstream):
    access = mirror_access(tmp_path, upstream)
    mirrors = access.mirrors
    assert await mirrors.ensure('o/r') == 0
    assert await mirrors.ensure('o/r') >= 0
    fetched = mirrors._fetched['o/r']
    assert await mirrors.ensure('o/r') >= 0 and mirrors._fetched['o/r'] == fetched
    assert await mirrors.ensure('o/r', refresh=True) == 0 and mirrors._fetched['o/r'] > fetched


async def test_mirror_fetch_failure_without_data_is_a_readable_error(tmp_path):
    access = GitHubAccess(settings(optimus_github_mirror_root=str(tmp_path / 'mirrors')))
    access.mirrors.remote = str(tmp_path / 'absent').replace('\\', '/')
    result = json.loads(await RepoReadSkill().execute({'action': 'tree', 'repository': 'o/r'}, context(access)))
    assert result['status'] == 'error' and result['code'] == 'fetch'


async def test_mirror_git_never_sees_the_token_on_its_command_line(tmp_path, monkeypatch):
    seen = {}

    async def fake_exec(*argv, env=None, **kwargs):
        seen['argv'], seen['env'] = argv, env

        class Process:
            returncode = 0

            async def communicate(self, data=None):
                return b'', b''
        return Process()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', fake_exec)
    broker = GitHubBroker(settings(optimus_github_workspace_token=SecretStr(PAT)))
    mirrors = RepoMirrors(broker, tmp_path)
    await mirrors.run('o/r', ['fetch', 'https://github.com/o/r.git'], token=PAT)
    assert PAT not in ' '.join(seen['argv']) and seen['env']['SPEDA_GITHUB_READ_TOKEN'] == PAT
    assert 'core.hooksPath=/dev/null' in seen['argv'] and 'credential.helper=' in seen['argv']
    assert not {'ANTHROPIC_API_KEY', 'OPTIMUS_GITHUB_WORKSPACE_TOKEN'} & set(seen['env'])


def test_only_optimus_holds_the_github_tools_and_the_app_key_is_secret():
    from app.config_schema import secret_field
    from app.integration import domain_tool_names
    assert {'gh_read', 'repo_read'} <= domain_tool_names('optimus')
    assert not {'gh_read', 'repo_read'} & domain_tool_names('speda')
    assert secret_field('optimus_github_app_private_key')
    for skill in (GitHubReadSkill(), RepoReadSkill()):
        assert skill.read_only and skill.description.count('. ') >= 3


async def test_a_key_pasted_into_a_single_line_field_still_signs():
    from app.services.github_access import pem
    key, text = rsa_pem()
    flattened = text.replace('\n', '')  # what a single-line password field keeps
    assert pem(flattened) == pem(text) == pem(text.replace('\n', '\n'))
    broker = GitHubBroker(settings(optimus_github_app_id='9', optimus_github_app_private_key=SecretStr(flattened)))
    import jwt
    assert jwt.decode(broker._app_jwt(), key.public_key(), algorithms=['RS256'])['iss'] == '9'


async def test_app_lists_repositories_from_every_installation():
    _, text = rsa_pem()

    def handler(request):
        path = request.url.path
        if path == '/app':
            return httpx.Response(200, json={'owner': {'login': 'spedatox'}})
        if path == '/app/installations':  # mallory installed the public App too; that is not Optimus's workspace
            return httpx.Response(200, json=[{'id': 1, 'account': {'login': 'spedatox'}}, {'id': 2, 'account': {'login': 'acme'}},
                                             {'id': 3, 'account': {'login': 'mallory'}}])
        if path.startswith('/app/installations/') and path.endswith('/access_tokens'):
            number = path.split('/')[3]
            return httpx.Response(201, json={'token': f'ghs_{number}' + 'X' * 36, 'expires_at': '2099-01-01T00:00:00Z'})
        if path == '/installation/repositories':
            assert not request.headers['authorization'].startswith('Bearer ghs_3')
            owner = 'spedatox' if request.headers['authorization'].startswith('Bearer ghs_1') else 'acme'
            return httpx.Response(200, json={'repositories': [{'full_name': f'{owner}/repo', 'private': True}]})
        return httpx.Response(404)

    access = GitHubAccess(settings(optimus_github_app_id='9', optimus_github_app_private_key=SecretStr(text),
                                   optimus_github_org='acme'), transport=httpx.MockTransport(handler))
    result = json.loads(await GitHubReadSkill().execute({'action': 'repos'}, context(access)))
    assert (await access.broker.credential('mallory/secrets')).source == 'anonymous'
    assert result['source'] == 'app'
    assert [r['repository'] for r in result['repositories']] == ['spedatox/repo', 'acme/repo']
