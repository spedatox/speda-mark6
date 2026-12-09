import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace


def broker(tmp_path, monkeypatch):
    # Receipt/worker tests are portable; actual systemd/socket integration needs Linux.
    if sys.platform == 'win32':
        monkeypatch.setitem(sys.modules, 'fcntl', SimpleNamespace(flock=lambda *args: None, LOCK_EX=1, LOCK_NB=2))
        import socketserver
        monkeypatch.setattr(socketserver, 'UnixStreamServer', socketserver.TCPServer, raising=False)
    spec = importlib.util.spec_from_file_location('host_broker_test', Path(__file__).parents[1] / 'scripts/orion_host_ops.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    module.initialize_receipts()
    return module


def admitted(module, identity='a'*32):
    request = {'operation_id':identity, 'action':'exec', 'command':'echo done'}
    with sqlite3.connect(module.ROOT / 'receipts.sqlite3') as db:
        db.execute('INSERT INTO operations VALUES (?, ?, ?)', (identity, module.canonical_hash(request), json.dumps({'status':'started'})))
        db.execute('INSERT INTO operation_workers VALUES (?, ?, 0)', (identity, json.dumps(request)))
    return identity


def test_automatic_protection_backs_up_blocks_and_verifies_only_unused_udp(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    module.DEPLOY = tmp_path
    module.protection_ports = lambda: [47584]
    calls, backups = [], []
    def run(argv, timeout):
        calls.append(argv)
        output = ''
        if argv[0].endswith('ufw') and 'status' in argv:
            output = 'Status: active\nDefault: deny (incoming)\n'
            if any('insert' in call for call in calls):
                output += '47584/udp                  DENY IN     Anywhere\n'
        return {'status':'ok','stdout':output}
    module.run = run
    monkeypatch.setattr(module.shutil, 'copy2', lambda source, target: backups.append((source, target)))
    response = module.security_response('b'*32)
    assert response['protections'] == [{'port':47584,'state':'blocked','changed':True}]
    assert len(backups) == 2
    mutations = [call for call in calls if 'insert' in call]
    assert len(mutations) == 1 and mutations[0][mutations[0].index('port')+1] == '47584'
    assert 'udp' in mutations[0] and not any('restart' in call for call in calls)


def test_automatic_protection_leaves_listeners_and_inactive_firewall_unchanged(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    module.DEPLOY = tmp_path
    module.protection_ports = lambda: [47584]
    calls = []
    def run(argv, timeout):
        calls.append(argv)
        return {'status':'ok','stdout':'Status: active\n' if argv[0].endswith('ufw') else 'listener'}
    module.run = run
    response = module.security_response('c'*32)
    assert response['protections'][0]['state'] == 'skipped'
    assert not any('insert' in call for call in calls)
    module.run = lambda *args: {'status':'ok','stdout':'Status: inactive\n'}
    assert module.security_response('d'*32)['status'] == 'failed'


def test_automatic_protection_requires_explicit_host_policy(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    module.DEPLOY = tmp_path
    module.run = lambda *args: (_ for _ in ()).throw(AssertionError('No implicit host policy'))
    assert module.security_response('e'*32)['status'] == 'denied'


def test_worker_persists_terminal_receipt_and_outbox_without_broker_thread(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    identity = admitted(module)
    effects = []
    def command(request):
        effects.append(request)
        return {'status':'ok', 'stdout':'done', 'exit_code':0}
    module.host_command = command
    module.supervised_operation(identity)
    module.supervised_operation(identity)
    assert len(effects) == 1
    with sqlite3.connect(tmp_path / 'receipts.sqlite3') as db:
        receipt = json.loads(db.execute('SELECT reply FROM operations').fetchone()[0])
        events = db.execute('SELECT payload FROM event_outbox').fetchall()
    assert receipt['stdout'] == 'done' and len(events) == 1
    event = json.loads(events[0][0])
    assert event['result'] == receipt
    assert event['result_hash'] == module.canonical_hash(receipt)


def test_lost_worker_evidence_never_reexecutes_command(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    identity = admitted(module)
    with sqlite3.connect(tmp_path / 'receipts.sqlite3') as db:
        db.execute('UPDATE operation_workers SET launched=1')
    def forbidden(_):
        raise AssertionError('Unknown side effect was replayed')
    module.host_command = forbidden
    module.supervised_operation(identity)
    assert module.operation_status(identity)['status'] == 'started'


def test_result_transaction_rolls_back_if_outbox_write_fails(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    identity = admitted(module)
    with sqlite3.connect(tmp_path / 'receipts.sqlite3') as db:
        db.execute("CREATE TRIGGER reject_event BEFORE INSERT ON event_outbox BEGIN SELECT RAISE(ABORT, 'disk fault'); END")
    import pytest
    with pytest.raises(sqlite3.IntegrityError):
        module.save(identity, {'status':'ok'})
    assert module.operation_status(identity)['status'] == 'started'


def test_event_protocol_replays_same_event_until_backend_commits(tmp_path, monkeypatch):
    import socket
    import struct
    import threading
    module = broker(tmp_path, monkeypatch)
    if not hasattr(socket, 'SO_PEERCRED'):
        monkeypatch.setattr(socket, 'SO_PEERCRED', 17, raising=False)
    identity = admitted(module)
    module.save(identity, {'status':'ok', 'stdout':'done'})
    class Peer:
        def __init__(self, sock): self.sock = sock
        def getsockopt(self, *_): return struct.pack('3i', 1, 0, 0)
        def __getattr__(self, name): return getattr(self.sock, name)
    def receive(after, acknowledge):
        backend, host = socket.socketpair()
        backend.settimeout(3)
        def handle():
            with host:
                module.EventHandler(Peer(host), None, None)
        thread = threading.Thread(target=handle, daemon=True)
        thread.start()
        with backend, backend.makefile('rwb', buffering=0) as stream:
            stream.write(json.dumps({'schema_version':1, 'after':after}).encode()+b'\n')
            event = json.loads(stream.readline())
            if acknowledge:
                stream.write(json.dumps({'ack':event['sequence']}).encode()+b'\n')
                stream.readline()  # heartbeat follows the committed acknowledgement
        thread.join(3)
        return event
    first = receive(0, False)
    replay = receive(0, True)
    assert first == replay
    with sqlite3.connect(tmp_path / 'receipts.sqlite3') as db:
        assert db.execute('SELECT sequence FROM event_ack').fetchone()[0] == first['sequence']


def firewall(module, tmp_path, *, sessions='', logins='', expiry='ok', policy=None):
    """A fake host: iptables state, sshd sessions and journal logins."""
    module.DEPLOY = tmp_path
    module.security_policy = lambda: policy or {}
    rules, chains, calls = set(), {'INPUT', 'DOCKER-USER'}, []
    def run(argv, timeout, payload=None):
        calls.append(argv)
        if argv[0].endswith('ss'):
            return {'status':'ok', 'stdout':sessions}
        if argv[0].endswith('journalctl'):
            return {'status':'ok', 'stdout':logins} if logins else {'status':'failed', 'exit_code':1, 'stdout':'', 'stderr':''}
        if argv[0].endswith('systemd-run'):
            return {'status':expiry}
        verb, *rest = argv[3:]
        if verb == '-L':
            return {'status':'ok' if rest[-1] in chains else 'failed'}
        if verb == '-N':
            chains.add(rest[0])
            return {'status':'ok'}
        if verb == '-S':
            return {'status':'ok', 'stdout':'\n'.join(['-N SPEDA-BANS', *map(str, rules)])}
        key = (rest[0], *rest[2:]) if verb == '-I' else tuple(rest)
        if verb == '-C':
            return {'status':'ok' if key in rules else 'failed'}
        if verb == '-I':
            rules.add(key)
        if verb == '-D':
            rules.discard(key)
        return {'status':'ok'}
    module.run = run
    return rules, calls


def test_brute_force_source_is_blocked_on_ssh_and_docker_paths_with_expiry(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    rules, calls = firewall(module, tmp_path)
    reply = module.block_source('f'*32, '45.33.32.156')
    assert reply['status'] == 'ok' and reply['changed'] and reply['chains'] == ['INPUT', 'DOCKER-USER']
    assert ('SPEDA-BANS', '-s', '45.33.32.156', '-j', 'DROP') in rules
    assert ('INPUT', '-j', 'SPEDA-BANS') in rules and ('DOCKER-USER', '-j', 'SPEDA-BANS') in rules
    timer, = [call for call in calls if call[0].endswith('systemd-run')]
    assert '--on-active=86400s' in timer and timer[-2:] == ['unblock', '45.33.32.156']
    module.unblock('45.33.32.156')
    assert ('SPEDA-BANS', '-s', '45.33.32.156', '-j', 'DROP') not in rules


def test_block_never_touches_owner_paths_and_rolls_back_without_expiry(tmp_path, monkeypatch):
    module = broker(tmp_path, monkeypatch)
    rules, _ = firewall(module, tmp_path, policy={'never_block':['198.51.100.0/24']})
    assert module.block_source('1'*32, '10.0.0.5')['status'] == 'skipped'
    assert module.block_source('2'*32, '198.51.100.7')['status'] == 'skipped'
    rules, _ = firewall(module, tmp_path, logins='Accepted publickey for root from 45.33.32.156 port 4 ssh2')
    assert module.block_source('3'*32, '45.33.32.156')['owner_risk'] is True
    sessions = 'ESTAB 0 0 192.0.2.1:22 [::ffff:45.33.32.156]:51000 users:(("sshd-session",pid=7,fd=4))'
    rules, _ = firewall(module, tmp_path, sessions=sessions)
    assert module.block_source('4'*32, '45.33.32.156')['owner_risk'] is True
    rules, _ = firewall(module, tmp_path, expiry='failed')
    assert module.block_source('5'*32, '45.33.32.156')['status'] == 'failed'
    assert not any(rule[0] == 'SPEDA-BANS' for rule in rules)
    assert not rules - {('INPUT', '-j', 'SPEDA-BANS'), ('DOCKER-USER', '-j', 'SPEDA-BANS')}
    assert module.admit({'operation_id':'6'*32, 'action':'block_source', 'address':'203.0.113.009'})['status'] == 'denied'
