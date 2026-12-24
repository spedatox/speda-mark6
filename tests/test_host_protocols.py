"""The root broker's protocol actions: lockdown, reclamation and database restore."""
import hashlib
import json
import re
import time
from types import SimpleNamespace

import pytest

from tests.test_host_operation_outbox import broker

ID = 'a' * 32
SUBNET = '172.18.0.0/16'


class Kernel:
    """An in-memory firewall that answers the exact commands the broker runs."""

    def __init__(self, *, reject_v6=False, timer=True):
        self.chains = {v: {'INPUT': ['-j SPEDA-BANS'], 'DOCKER-USER': []} for v in (4, 6)}
        self.reject_v6, self.timer, self.calls, self.undeletable = reject_v6, timer, [], False

    def __call__(self, argv, timeout=None, payload=None):
        self.calls.append(argv)
        ok = lambda out='': {'status': 'ok', 'stdout': out, 'stderr': '', 'truncated': False}
        no = {'status': 'failed', 'stdout': '', 'stderr': 'refused'}
        tool = argv[0].rsplit('/', 1)[-1]
        if tool == 'sshd':
            return ok('port 2222\npermitrootlogin prohibit-password\n')
        if argv[1:3] == ['network', 'ls']:
            return ok('net1\n')
        if argv[1:3] == ['network', 'inspect']:
            return ok(SUBNET + ' \n')
        if tool == 'systemd-run':
            return ok() if self.timer else no
        if tool == 'systemctl':
            return ok()
        version = 6 if tool.startswith('ip6') else 4
        chains = self.chains[version]
        if tool.endswith('restore'):
            if version == 6 and self.reject_v6:
                return no
            text = open(argv[-1]).read()
            name = re.search(r'^:(\S+) -', text, re.M).group(1)
            chains[name] = [line.split(' ', 2)[2] for line in text.splitlines() if line.startswith('-A')]
            return ok()
        args = [a for a in argv[1:] if a not in {'-w', '5', '-n'}]
        verb, chain = args[0], args[1]
        if verb in {'-S', '-L'}:
            return ok('\n'.join(f'-A {chain} {rule}' for rule in chains[chain])) if chain in chains else no
        if chain not in chains:
            return no
        if verb == '-F':
            chains[chain] = []
            return ok()
        if verb == '-X':
            del chains[chain]
            return ok()
        rule = ' '.join(args[3:] if verb == '-I' else args[2:])
        if verb == '-C':
            return ok() if rule in chains[chain] else no
        if verb == '-I':
            chains[chain].insert(0, rule)
            return ok()
        if verb == '-D':
            if self.undeletable or rule not in chains[chain]:
                return no
            chains[chain].remove(rule)
            return ok()
        raise AssertionError(argv)

    @property
    def sealed(self):
        return [v for v in (4, 6) if any('SPEDA-LOCKDOWN' in name for name in self.chains[v])
                or any('SPEDA-LOCKDOWN' in rule for rules in self.chains[v].values() for rule in rules)]


@pytest.fixture
def host(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    module.DEPLOY = tmp_path
    return module


def test_lockdown_seals_both_families_with_the_timer_armed_first(host):
    host.run = kernel = Kernel()
    reply = host.lockdown_engage(60)
    assert reply['status'] == 'ok' and reply['rules'] == {
        'host SSH (22)': True, 'host SSH (2222)': True, 'app raw port (8000)': True}
    timer = next(i for i, call in enumerate(kernel.calls) if 'systemd-run' in call[0])
    first_rule = next(i for i, call in enumerate(kernel.calls) if call[0].endswith('restore'))
    assert timer < first_rule
    for version in (4, 6):
        chain = kernel.chains[version]['SPEDA-LOCKDOWN']
        assert chain[0] == '-i lo -j RETURN'
        assert not any('--dport 443' in rule or '--dport 80 ' in rule for rule in chain)
        assert kernel.chains[version]['INPUT'] == ['-j SPEDA-LOCKDOWN', '-j SPEDA-BANS']
        assert kernel.chains[version]['DOCKER-USER'] == ['-j SPEDA-LOCKDOWN']
    assert f'-s {SUBNET} -j RETURN' in kernel.chains[4]['SPEDA-LOCKDOWN']
    status = host.admit({'action': 'lockdown_status'})
    assert status['engaged'] and status['until'] == reply['until'] and all(status['rules'].values())


def test_lockdown_lifts_completely_even_during_maintenance_and_can_repeat(host, tmp_path):
    host.run = kernel = Kernel()
    host.lockdown_engage(60)
    (tmp_path / 'orion-spark.inhibit').touch()
    assert host.lockdown_engage(60)['status'] == 'busy'
    assert host.lockdown_lift() | {'rules': None} == {'status': 'ok', 'engaged': False, 'changed': True, 'rules': None}
    assert not kernel.sealed and kernel.chains[4]['INPUT'] == ['-j SPEDA-BANS']
    assert host.lockdown_lift()['changed'] is False
    assert host.lockdown_status()['engaged'] is False


def test_a_partial_seal_is_taken_down_and_reported_as_not_sealed(host):
    host.run = kernel = Kernel(reject_v6=True)
    reply = host.lockdown_engage(60)
    assert reply['status'] == 'failed' and 'NOT sealed' in reply['reason']
    assert not kernel.sealed and not host.lockdown_status()['engaged']


def test_lockdown_never_starts_without_its_automatic_end(host):
    host.run = kernel = Kernel(timer=False)
    assert host.lockdown_engage(60)['status'] == 'failed'
    assert not kernel.sealed and host.lockdown_state() is None


def test_a_rule_that_will_not_go_is_reported_and_stays_visible(host):
    host.run = kernel = Kernel()
    host.lockdown_engage(60)
    kernel.undeletable = True
    assert host.lockdown_lift()['status'] == 'failed'
    assert host.lockdown_status()['engaged'] is True


def test_reboot_restores_an_unexpired_lockdown_and_ends_an_expired_one(host):
    host.run = Kernel()
    host.lockdown_engage(60)
    host.run = rebooted = Kernel()
    host.lockdown_resume()
    assert rebooted.sealed == [4, 6]
    host.write_private(host.lockdown_file(), {'until': int(time.time()) - 1, 'ports': [22]})
    host.lockdown_expire()
    assert not rebooted.sealed and host.lockdown_state() is None


def test_an_extended_lockdown_ignores_the_earlier_timer(host):
    host.run = kernel = Kernel()
    host.lockdown_engage(15)
    assert host.lockdown_engage(120)['extended'] is True
    host.lockdown_expire()
    assert kernel.sealed == [4, 6]


@pytest.mark.parametrize('request_', [
    {'action': 'lockdown_engage'}, {'action': 'lockdown_engage', 'minutes': 5}, {'action': 'lockdown_engage', 'minutes': True},
    {'action': 'lockdown_engage', 'minutes': 999999}, {'action': 'reclaim', 'autonomous': 'no'},
    {'action': 'octavius_restore', 'path': '/data/x', 'sha256': 'nope', 'database': 'speda'},
    {'action': 'octavius_restore', 'path': '/data/x', 'sha256': 'a' * 64, 'database': 'speda"; drop'},
])
def test_malformed_protocol_requests_are_denied_before_a_receipt_exists(host, request_):
    host.launch_operation = lambda _: pytest.fail('launched')
    assert host.admit({**request_, 'operation_id': ID})['status'] == 'denied'
    assert host.operation_status(ID)['status'] != 'started'


def disk(pct):
    return {'disk_pct': pct, 'free_bytes': 10 ** 9, 'inode_pct': 1.0}


def test_unattended_reclamation_needs_a_critical_host_and_spares_compose_services(host, tmp_path, monkeypatch):
    calls = []
    host.run = lambda argv, timeout=None, payload=None: calls.append(argv) or {'status': 'ok', 'stdout': ''}
    monkeypatch.setattr(host, 'disk_use', lambda: disk(60.0))
    assert host.reclaim(True)['status'] == 'denied' and not calls
    outputs = host.OUTPUTS = tmp_path / 'outputs'
    outputs.mkdir()
    old, fresh = outputs / 'old.pdf', outputs / 'fresh.pdf'
    old.write_text('x')
    fresh.write_text('x')
    import os
    os.utime(old, (time.time() - 90000,) * 2)
    assert host.reclaim(False)['status'] == 'ok'
    assert fresh.exists() and not old.exists()
    flat = [' '.join(call) for call in calls]
    assert not any('volume' in call or 'image prune -a' in call or 'system prune' in call for call in flat)
    assert 'label!=com.docker.compose.project' in next(call for call in flat if 'container prune' in call)
    monkeypatch.setattr(host, 'disk_use', lambda: disk(97.0))
    assert host.reclaim(True)['status'] == 'ok'


class Server:
    """Docker, PostgreSQL and the app, reduced to the state a restore can damage."""

    def __init__(self, mount, *, healthy=True, unsupported=(), dead_after_swap=False):
        self.databases, self.running, self.events = {'speda': 'live'}, True, []
        self.mount, self.healthy, self.unsupported = mount, healthy, list(unsupported)

    def __call__(self, argv, timeout=None, payload=None):
        ok = lambda out='': {'status': 'ok', 'stdout': out, 'stderr': ''}
        text = ' '.join(argv)
        if 'json .Mounts' in text:
            return ok(json.dumps([{'Type': 'bind', 'Source': str(self.mount), 'Destination': '/state'}]))
        if '.State.Running' in text:
            return ok('true' if self.running else 'false')
        if 'json .State' in text:
            good = self.healthy or self.databases['speda'] == 'live'
            return ok(json.dumps({'Running': self.running, 'Health': {'Status': 'healthy' if good else 'unhealthy'}}))
        if argv[1] in {'start', 'stop'} and 'docker' in argv[0]:
            self.running = argv[1] == 'start'
            self.events.append(argv[1])
            return ok()
        if 'createdb' in argv:
            self.databases[argv[-1]] = 'backup'
            return ok()
        if 'dropdb' in argv:
            assert self.databases.pop(argv[-1], 'backup') != 'live'
            return ok()
        if 'python' in argv:
            return ok(json.dumps({'unsupported': self.unsupported, 'added': 2}))
        if 'psql' in argv:
            if 'pg_database_size' in argv[-1]:
                return ok('speda 1000')
            if 'messages' in argv[-1]:
                return ok('1 42')
            for before, after in re.findall(r'ALTER DATABASE "(\S+)" RENAME TO "(\S+)"', argv[-1]):
                assert not self.running, 'renamed under a running application'
                self.databases[after] = self.databases.pop(before)
            return ok()
        return {'status': 'failed', 'stdout': '', 'stderr': ''}   # watchdog not running


def restore(host, tmp_path, monkeypatch, **options):
    job = tmp_path / 'state' / 'restore' / ID
    job.mkdir(parents=True)
    dump = job / 'restore.dump'
    dump.write_bytes(b'PGDMP backup')
    host.run = server = Server(tmp_path / 'state', **options)
    monkeypatch.setattr(host, 'restore_dump', lambda *a: {'status': 'ok', 'stdout': ''})
    monkeypatch.setattr(host.shutil, 'disk_usage', lambda _: SimpleNamespace(free=10 ** 13))
    monkeypatch.setattr(host, 'app_ready', lambda: server.healthy or server.databases['speda'] == 'live')
    return server, dump, hashlib.sha256(b'PGDMP backup').hexdigest()


def test_restore_keeps_the_previous_database_and_only_stops_the_app_to_swap(host, tmp_path, monkeypatch):
    server, dump, digest = restore(host, tmp_path, monkeypatch)
    reply = host.octavius_restore(ID, f'/state/restore/{ID}/restore.dump', digest, 'speda')
    assert reply['status'] == 'ok' and reply['messages'] == 42
    assert server.databases == {'speda': 'backup', reply['rollback_path']: 'live'}
    assert server.events == ['stop', 'start'] and server.running
    assert not dump.exists() and not (tmp_path / 'orion-spark.inhibit').exists()


def test_an_unhealthy_restore_puts_the_original_database_back(host, tmp_path, monkeypatch):
    server, _, digest = restore(host, tmp_path, monkeypatch, healthy=False)
    reply = host.octavius_restore(ID, f'/state/restore/{ID}/restore.dump', digest, 'speda')
    assert reply['phase'] == 'failed' and reply['rolled_back'] is True
    assert server.databases['speda'] == 'live' and server.running


@pytest.mark.parametrize('tamper', ['hash', 'schema', 'path'])
def test_a_rejected_backup_never_touches_the_running_app(host, tmp_path, monkeypatch, tamper):
    server, _, digest = restore(host, tmp_path, monkeypatch, unsupported=['users.gone'] if tamper == 'schema' else ())
    path = '/etc/passwd' if tamper == 'path' else f'/state/restore/{ID}/restore.dump'
    reply = host.octavius_restore(ID, path, 'b' * 64 if tamper == 'hash' else digest, 'speda')
    assert reply['phase'] == 'failed' and not reply['rolled_back']
    assert server.databases == {'speda': 'live'} and server.events == []
