"""Optimus keeps his own SSH keys: the backend holds them, every run_command of his carries them.

The sandbox is shared by every persona and runs as root, so a key generated there
(as one was on 2026-10-08) is readable by all of them. Keys live in the backend's
private state and reach the sandbox only inside a single command's ssh-agent.
"""
import importlib.util
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import httpx
import pytest

from app.config import settings
from app.services import remote_tools, ssh_keys
from app.services.ssh_keys import SSHKeyError, SSHKeyring
from app.skills.sandbox import RunCommandSkill
from app.skills.ssh_keys import SSHKeySkill

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def ring(tmp_path, monkeypatch):
    monkeypatch.setattr(ssh_keys.keyring, 'root', tmp_path / 'agent-ssh')
    return ssh_keys.keyring


def transport(monkeypatch, handler):
    original = httpx.AsyncClient
    monkeypatch.setattr(remote_tools.httpx, 'AsyncClient', lambda **kwargs: original(
        transport=httpx.MockTransport(handler), **kwargs))


def test_generated_key_is_owner_only_and_listed_without_its_private_half(tmp_path):
    ring = SSHKeyring(tmp_path)
    key = ring.generate('optimus', 'areltarim-prod')
    assert key['public_key'].startswith('ssh-ed25519 ') and key['public_key'].endswith(' optimus@speda')
    assert key['fingerprint'].startswith('SHA256:')
    private = tmp_path / 'optimus' / 'areltarim-prod'
    assert private.read_text().startswith('-----BEGIN OPENSSH PRIVATE KEY-----')
    if os.name != 'nt':
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
        assert stat.S_IMODE((tmp_path / 'optimus').stat().st_mode) == 0o700
    assert [k['name'] for k in ring.describe('optimus')] == ['areltarim-prod']
    assert 'PRIVATE' not in json.dumps(ring.describe('optimus'))
    assert ring.private_keys('optimus') == [private.read_text()]
    assert ring.private_keys('speda') == []


def test_names_are_bounded_and_never_overwritten(tmp_path):
    ring = SSHKeyring(tmp_path)
    ring.generate('optimus', 'deploy')
    before = (tmp_path / 'optimus' / 'deploy').read_bytes()
    with pytest.raises(SSHKeyError) as exists:
        ring.generate('optimus', 'deploy')
    assert exists.value.code == 'ssh_key_exists'
    assert (tmp_path / 'optimus' / 'deploy').read_bytes() == before
    for bad in ('../escape', 'Deploy', '', '.hidden', 'a/b'):
        with pytest.raises(SSHKeyError):
            ring.generate('optimus', bad)
    with pytest.raises(SSHKeyError):
        ring.generate('../x', 'deploy')
    removed = ring.remove('optimus', 'deploy')
    assert removed['name'] == 'deploy' and ring.describe('optimus') == []
    assert ring.private_keys('optimus') == []


def test_adopt_accepts_a_real_key_and_refuses_anything_else(tmp_path):
    source = SSHKeyring(tmp_path / 'source')
    source.generate('optimus', 'old')
    pem = (tmp_path / 'source' / 'optimus' / 'old').read_bytes()
    ring = SSHKeyring(tmp_path / 'ring')
    adopted = ring.adopt('optimus', 'old', pem)
    assert adopted['fingerprint'] == source.describe('optimus', 'old')[0]['fingerprint']
    assert adopted['origin'] == 'imported'
    with pytest.raises(SSHKeyError) as invalid:
        ring.adopt('optimus', 'junk', b'not a key')
    assert invalid.value.code == 'ssh_key_invalid'


def test_only_optimus_holds_the_tool():
    from app.integration import domain_tool_names
    from app.profiles.registry import ProfileRegistry
    assert 'ssh_key' in domain_tool_names('optimus')
    assert 'ssh_key' not in domain_tool_names('speda')
    registry = ProfileRegistry()
    assert 'ssh_key' in registry.require('optimus').tools
    for other in ('speda', 'friday', 'orion'):
        assert 'ssh_key' not in registry.require(other).tools


async def test_skill_never_returns_a_private_key(ring, memory):
    skill = SSHKeySkill()
    context = memory.context(agent_id='optimus')
    generated = json.loads(await skill.execute({'action': 'generate', 'name': 'vps'}, context))
    assert generated['status'] == 'generated' and generated['key']['public_key'].startswith('ssh-ed25519 ')
    listed = json.loads(await skill.execute({'action': 'list'}, context))
    assert [k['name'] for k in listed['keys']] == ['vps']
    for payload in (generated, listed, json.loads(await skill.execute({'action': 'show', 'name': 'vps'}, context))):
        assert 'PRIVATE KEY' not in json.dumps(payload)
    again = json.loads(await skill.execute({'action': 'generate', 'name': 'vps'}, context))
    assert again['status'] == 'error' and again['code'] == 'ssh_key_exists'
    worker = memory.context(agent_id='optimus', task_role='worker')
    assert json.loads(await skill.execute({'action': 'list'}, worker))['status'] == 'rejected'
    removed = json.loads(await skill.execute({'action': 'remove', 'name': 'vps'}, context))
    assert removed['status'] == 'removed' and ring.describe('optimus') == []


async def test_import_takes_a_key_out_of_the_shared_sandbox(ring, memory, tmp_path, monkeypatch):
    SSHKeyring(tmp_path / 'old').generate('optimus', 'legacy')
    pem = (tmp_path / 'old' / 'optimus' / 'legacy').read_bytes()
    monkeypatch.setattr(settings, 'sandbox_url', 'http://sandbox.fixture')
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=pem)
    transport(monkeypatch, handler)
    context = memory.context(agent_id='optimus')
    result = json.loads(await SSHKeySkill().execute(
        {'action': 'import', 'name': 'areltarim', 'path': '.ssh/areltarim-opt-cleanup-20261008'}, context))
    assert result['status'] == 'imported' and 'rm .ssh/areltarim-opt-cleanup-20261008' in result['next']
    assert seen[0].url.path == '/file' and seen[0].url.params['path'] == '.ssh/areltarim-opt-cleanup-20261008'
    assert result['key']['fingerprint'] == SSHKeyring(tmp_path / 'old').describe('optimus', 'legacy')[0]['fingerprint']
    assert len(ring.private_keys('optimus')) == 1
    refused = json.loads(await SSHKeySkill().execute(
        {'action': 'import', 'name': 'x', 'path': '../root/.ssh/id'}, context))
    assert refused['status'] == 'rejected' and len(seen) == 1


async def test_run_command_carries_optimus_keys_and_nobody_elses(ring, memory, monkeypatch):
    ring.generate('optimus', 'vps')
    monkeypatch.setattr(settings, 'sandbox_url', 'http://sandbox.fixture')
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        loaded = len(body.get('ssh_keys', []))
        return httpx.Response(200, json={'stdout': 'ok', 'stderr': '', 'exit_code': 0, 'timed_out': False,
                                         **({'ssh_agent': {'loaded': loaded}} if loaded else {})})
    transport(monkeypatch, handler)
    mine = json.loads(await RunCommandSkill().execute({'command': 'ssh host true'}, memory.context(agent_id='optimus')))
    assert bodies[-1]['ssh_keys'] == ring.private_keys('optimus')
    assert mine['ssh_keys_loaded'] == 1 and 'ssh_note' not in mine
    assert 'PRIVATE KEY' not in json.dumps(mine)
    theirs = json.loads(await RunCommandSkill().execute({'command': 'ls'}, memory.context(agent_id='speda')))
    assert 'ssh_keys' not in bodies[-1] and 'ssh_keys_loaded' not in theirs


async def test_an_old_sandbox_that_ignores_the_keys_is_reported(ring, memory, monkeypatch):
    ring.generate('optimus', 'vps')
    monkeypatch.setattr(settings, 'sandbox_url', 'http://sandbox.fixture')
    transport(monkeypatch, lambda request: httpx.Response(
        200, json={'stdout': '', 'stderr': 'Permission denied (publickey).', 'exit_code': 255, 'timed_out': False}))
    result = json.loads(await RunCommandSkill().execute({'command': 'ssh host true'}, memory.context(agent_id='optimus')))
    assert result['ssh_keys_loaded'] == 0 and 'updated sandbox image' in result['ssh_note']


def _sandbox_server():
    spec = importlib.util.spec_from_file_location('sandbox_server', ROOT / 'packages' / 'sandbox' / 'server.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_sandbox_without_keys_runs_as_before():
    server = _sandbox_server()
    result = server._run(f'"{sys.executable}" -c "print(42)"', 30, str(ROOT / 'packages' / 'sandbox'))
    assert result['stdout'].strip() == '42' and 'ssh_agent' not in result


@pytest.mark.skipif(os.name == 'nt' or not shutil.which('ssh-agent'), reason='needs OpenSSH on a POSIX host')
def test_sandbox_agent_holds_the_key_for_one_command_only(tmp_path):
    server = _sandbox_server()
    SSHKeyring(tmp_path / 'ring').generate('optimus', 'vps')
    key = (tmp_path / 'ring' / 'optimus' / 'vps').read_text()
    public = SSHKeyring(tmp_path / 'ring').describe('optimus', 'vps')[0]['public_key']
    workdir = tmp_path / 'workspace'
    result = server._run('ssh-add -L; echo "$SSH_AUTH_SOCK"', 30, str(workdir), [key])
    assert result['exit_code'] == 0, result
    assert result['ssh_agent'] == {'loaded': 1}
    listed, sock = result['stdout'].strip().splitlines()
    assert listed.split()[:2] == public.split()[:2]
    assert not os.path.exists(sock) and not os.path.exists(os.path.dirname(sock))
    assert not any(workdir.rglob('*'))  # nothing written to the shared workspace
    bad = server._run('true', 30, str(workdir), ['not a key'])
    assert bad['ssh_agent']['loaded'] == 0 and bad['ssh_agent']['error']
