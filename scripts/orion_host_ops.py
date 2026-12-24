"""Host-owned System Ops broker. Install outside the application container."""

import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import socket
import socketserver
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4
from contextlib import closing

ROOT = Path("/opt/speda-operations/orion-host-ops")
SOCKET = ROOT / "socket/broker.sock"
DEPLOY = Path("/opt/speda-operations/cicd/deployments")
SCRIPT = "/usr/local/libexec/speda-orion-host-ops"
DOCKER = "/usr/bin/docker"
LIMIT = 128 * 1024
SERVICES = {
    "app": "speda-renovated-app-1", "n8n": "speda-n8n-1", "caddy": "speda-caddy-1",
    "sandbox": "speda-sandbox-1", "browser": "speda-browser-1",
    "playwright-mcp": "speda-playwright-mcp-1", "hisar": "speda-hisar-1",
}
HOST_COMMANDS = {"exec", "read_file", "write_file"}
DIAGNOSTICS = {
    "load": ["/usr/bin/uptime"],
    "storage": ["/usr/bin/df", "-h", "-x", "tmpfs", "-x", "devtmpfs"],
    "listeners": ["/usr/bin/ss", "-lntup"],
    "failed_units": ["/usr/bin/systemctl", "--failed", "--no-legend", "--plain", "--no-pager"],
    "timezone": ["/usr/bin/timedatectl", "show", "--property=Timezone", "--value"],
    "ssh_root_password_logins": [
        "/usr/bin/journalctl", "--no-pager", "--output=short-iso", "--since=24 hours ago",
        "--lines=20", "--identifier=sshd", "--identifier=sshd-session",
        "--grep=Accepted password for root ",
    ],
    # Lifeboat: what is filling the root filesystem, directories over 1 GB, never crossing a mount.
    "hot_spots": ["/usr/bin/du", "-x", "-h", "--max-depth=3", "--threshold=1G", "/"],
}
DIAGNOSTIC_SECONDS = {"hot_spots": 300}
ACTIONS = HOST_COMMANDS | {"diagnostics", "service_logs", "restart_service", "security_response", "block_source",
                           "lockdown_engage", "lockdown_lift", "reclaim", "octavius_restore"}
IPTABLES = {4: "/usr/sbin/iptables", 6: "/usr/sbin/ip6tables"}
BLOCK_CHAIN = "SPEDA-BANS"
BLOCK_LIMIT = 512
BLOCK_SECONDS = 86400
ID = re.compile(r"[a-f0-9]{32}")
IPTABLES_RESTORE = {4: "/usr/sbin/iptables-restore", 6: "/usr/sbin/ip6tables-restore"}
LOCKDOWN_CHAIN = "SPEDA-LOCKDOWN"
LOCKDOWN_HOOKS = ("INPUT", "DOCKER-USER")
LOCKDOWN_TIMER = "speda-lockdown-lift"
LOCKDOWN_MINUTES = (15, 7 * 1440)
APP_PORT = 8000
RECLAIM_CRITICAL = 95.0
OUTPUTS = Path("/tmp/speda_outputs")
POSTGRES = "speda-postgres"
SHA256 = re.compile(r"[a-f0-9]{64}")
DATABASE = re.compile(r"[a-z][a-z0-9_]{0,30}")

# Run inside the live application container. The API credential stays there.
APP_RESTART = """
import json,sys,urllib.error,urllib.request
from app.config import settings
base=f'http://127.0.0.1:{settings.http_port}'
def request(path, body=None):
    req=urllib.request.Request(base+path, data=None if body is None else json.dumps(body).encode(),
        headers={'X-API-Key':settings.speda_api_key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=5) as reply:
        return json.load(reply)
try:
    if sys.argv[1]=='ready':
        print(json.dumps(request('/health/ready')))
    else:
        cfg=request('/config')
        body=request('/config/restart',{'expected_revision':cfg['revision'],'request_id':sys.argv[1]})
        print(json.dumps({'status':body['status'],'instance_id':body['instance_id']}))
except urllib.error.HTTPError as exc:
    try: code=json.load(exc).get('code')
    except ValueError: code=None
    print(json.dumps({'status':code if code in ('restart_busy','config_conflict') else 'request_failed'}))
"""


def result(status, **fields):
    return {"status": status, **fields}


def run(argv, timeout, payload=None):
    """Drain both streams without storing unbounded output."""
    deadline = None if timeout is None else time.monotonic() + timeout
    with tempfile.TemporaryFile() as input_file, selectors.DefaultSelector() as selector:
        if payload is not None:
            input_file.write(json.dumps(payload, ensure_ascii=False).encode() + b"\n")
            input_file.seek(0)
        with subprocess.Popen(argv, stdin=input_file, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True) as process:
            output = {"stdout": bytearray(), "stderr": bytearray()}
            for key in output:
                selector.register(getattr(process, key), selectors.EVENT_READ, key)
            truncated = False
            try:
                while selector.get_map():
                    remaining = None if deadline is None else deadline - time.monotonic()
                    if remaining is not None and remaining <= 0:
                        raise TimeoutError
                    for key, _ in selector.select(remaining):
                        data = os.read(key.fd, 4096)
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        buffer = output[key.data]
                        capacity = max(0, 8000 - len(buffer))
                        buffer.extend(data[:capacity])
                        truncated |= len(data) > capacity
                remaining = None if deadline is None else max(0.1, deadline - time.monotonic())
                code = process.wait(timeout=remaining)
            except (TimeoutError, subprocess.TimeoutExpired):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                return result("timeout", exit_code=process.returncode, truncated=truncated,
                    **{k:v.decode("utf-8", "replace") for k,v in output.items()})
            return result("ok" if code == 0 else "failed", exit_code=code,
                          truncated=truncated, **{k: v.decode("utf-8", "replace") for k, v in output.items()})


def worker():
    request = json.loads(sys.stdin.buffer.readline(LIMIT + 1))
    action = request["action"]
    if action == "exec":
        os.execv("/bin/bash", ["bash", "--noprofile", "--norc", "-c", request["command"]])
    path = Path(request["path"])
    if not path.is_absolute():
        raise ValueError("Use an absolute path on the host.")
    if action == "read_file":
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
            sys.stdout.buffer.write(stream.read(8001))
        return
    target = path.resolve()
    try:
        existing = target.stat()
    except FileNotFoundError:
        existing = None
    if existing is not None and not stat.S_ISREG(existing.st_mode):
        raise ValueError("write_file requires a regular file.")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(request["content"].encode())
            stream.flush()
            if existing is not None:
                os.fchown(stream.fileno(), existing.st_uid, existing.st_gid)
                os.fchmod(stream.fileno(), stat.S_IMODE(existing.st_mode))
            os.fsync(stream.fileno())
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    print(f"Saved {target}.")


def host_command(request):
    seconds = request.get("timeout")
    unit = "speda-orion-command-" + request["operation_id"]
    argv = ["/usr/bin/systemd-run", "--pipe", "--wait", "--collect", "--quiet", "--service-type=exec",
            f"--unit={unit}", "--uid=root", "--gid=root", "--working-directory=/root",
            "--setenv=HOME=/root", "--setenv=LANG=C.UTF-8", "--property=UMask=0077",
            "--property=TasksMax=infinity"]
    if seconds is not None:
        argv.extend([f"--property=RuntimeMaxSec={seconds}s", "--property=TimeoutStopSec=2s"])
    reply = run([*argv, "/usr/bin/python3", SCRIPT, "worker"],
                None if seconds is None else seconds + 8, request)
    if reply["status"] == "timeout":
        run(["/usr/bin/systemctl", "stop", unit], 8)
    return reply


def service_logs(service):
    if service == "orion-spark":
        return run(["/usr/bin/journalctl", "--unit=orion-spark.service", "-n", "30", "--no-pager"], 10)
    return run([DOCKER, "logs", "--tail", "30", "--timestamps", SERVICES[service]], 10)


def app_restart(identity):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        call = run([DOCKER, "exec", SERVICES["app"], "python", "-c", APP_RESTART, "orion-" + identity], 12)
        if call["status"] != "ok":
            return result("unknown", reason="The backend restart request could not be confirmed.")
        receipt = json.loads(call["stdout"])
        if receipt["status"] == "restarting":
            break
        if receipt["status"] == "already_restarted":
            return result("ok", service="app", instance_id=receipt["instance_id"])
        if receipt["status"] not in {"restart_busy", "config_conflict"}:
            return result("failed", reason="The backend declined the restart.")
        time.sleep(3)
    else:
        return result("busy", reason="The backend still had active work. No restart was admitted.")
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        call = run([DOCKER, "exec", SERVICES["app"], "python", "-c", APP_RESTART, "ready"], 12)
        if call["status"] == "ok":
            ready = json.loads(call["stdout"])
            if ready.get("status") == "ready" and ready["instance_id"] != receipt["instance_id"]:
                return result("ok", service="app", instance_id=ready["instance_id"])
        time.sleep(3)
    return result("unknown", reason="Restart was accepted. A new ready instance has not been confirmed.")


def restart(identity, service):
    with (DEPLOY / "deployment.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return result("busy", reason="A deployment or maintenance operation holds the lock.")
        if (DEPLOY / "orion-spark.inhibit").exists():
            return result("busy", reason="Production maintenance is in progress.")
        if service == "app":
            return app_restart(identity)
        if service == "orion-spark":
            stopped = run(["/usr/bin/systemctl", "restart", "orion-spark.service"], 40)
            if stopped["status"] == "ok":
                return run(["/usr/bin/systemctl", "is-active", "orion-spark.service"], 10)
            return stopped
        name = SERVICES[service]
        restarted = run([DOCKER, "restart", "--time", "20", name], 40)
        if restarted["status"] != "ok":
            return restarted
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            state = run([DOCKER, "inspect", "--format", "{{json .State}}", name], 8)
            if state["status"] == "ok":
                container = json.loads(state["stdout"])
                if container["Running"] and container.get("Health", {}).get("Status", "none") in {"healthy", "none"}:
                    return result("ok", service=service, state="running",
                                  health=container.get("Health", {}).get("Status"))
            time.sleep(2)
        return result("unknown", reason="Container restart was requested. Its ready state was not confirmed.")


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":")).encode()).hexdigest()


def security_policy():
    policy_path = ROOT / 'security-policy.json'
    metadata = policy_path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022 or metadata.st_size > 4096:
        raise ValueError('Automatic protection policy must be a root-owned private regular file.')
    policy = json.loads(policy_path.read_text())
    if not isinstance(policy, dict):
        raise ValueError('Invalid automatic protection policy.')
    return policy


def protection_ports():
    policy = security_policy()
    ports = policy.get('unused_udp_ports', [])
    if not isinstance(ports, list) or len(ports) > 16 or any(type(p) is not int or not 1 <= p <= 65535 for p in ports):
        raise ValueError('Invalid bounded unused-port policy.')
    return sorted(set(ports))


def maintenance_conflict(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 'Deployment or maintenance is in progress; no rules changed.'
    if (DEPLOY / 'orion-spark.inhibit').exists():
        return 'Production maintenance is in progress; no rules changed.'
    return None


def security_response(identity):
    """Enforce the root-owned list of explicitly unused UDP ports.

    The automatic path accepts no model-selected commands, SSH changes,
    service shutdowns or global firewall enablement.
    """
    protections = []
    with (DEPLOY / 'deployment.lock').open('a') as lock:
        if conflict := maintenance_conflict(lock):
            return result('busy', reason=conflict)
        try:
            ports = protection_ports()
        except (OSError, ValueError):
            return result('denied', reason='A valid root-owned automatic protection policy is required.')
        firewall = run(['/usr/sbin/ufw', 'status', 'verbose'], 5)
        if firewall['status'] != 'ok' or not re.search(r'^Status: active$', firewall.get('stdout', ''), re.M):
            return result('failed', reason='Host firewall is not confirmed active. No global firewall changes were made.')
        for port in ports:
            sockets = run(['/usr/bin/ss', '-H', '-lun', f'sport = :{port}'], 5)
            if sockets['status'] != 'ok' or sockets.get('stdout', '').strip():
                protections.append({'port':port, 'state':'skipped', 'reason':'A listener exists or could not be ruled out.'})
                continue
            denied = re.search(rf'^{port}/udp\s+DENY IN\b', firewall.get('stdout', ''), re.M)
            changed = False
            if not denied:
                backup = ROOT / 'security-rollback' / identity
                backup.mkdir(mode=0o700, parents=True, exist_ok=True)
                for filename in ('user.rules', 'user6.rules'):
                    target = backup / filename
                    if not target.exists():
                        shutil.copy2('/etc/ufw/' + filename, target)
                effect = run(['/usr/sbin/ufw', 'insert', '1', 'deny', 'in', 'proto', 'udp',
                    'to', 'any', 'port', str(port), 'comment', 'speda-auto-unused-udp'], 8)
                if effect['status'] != 'ok':
                    protections.append({'port':port, 'state':'unconfirmed', 'backup':str(backup)})
                    continue
                changed = True
                firewall = run(['/usr/sbin/ufw', 'status', 'verbose'], 5)
                denied = re.search(rf'^{port}/udp\s+DENY IN\b', firewall.get('stdout', ''), re.M)
            protections.append({'port':port, 'state':'blocked' if denied else 'unconfirmed', 'changed':changed})
        health = run([DOCKER, 'ps', '--format', '{{.Names}} {{.Status}}'], 5)
    return result('ok', protections=protections, services=health.get('stdout', '')[:2500],
        limitation='Host rules cannot prevent upstream link saturation. Provider mitigation must be verified separately.')


def source_address(value):
    """A canonical address string, so the broker never acts on an alias of what was admitted."""
    if not isinstance(value, str) or len(value) > 45 or '%' in value:
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    address = getattr(address, 'ipv4_mapped', None) or address
    return address if str(address) == value else None


def block_policy():
    policy = security_policy()
    allowed = policy.get('never_block', [])
    seconds = policy.get('block_seconds', BLOCK_SECONDS)
    if (not isinstance(allowed, list) or len(allowed) > 64 or any(not isinstance(n, str) for n in allowed)
            or type(seconds) is not int or not 3600 <= seconds <= 7 * 86400):
        raise ValueError('Invalid source-block policy.')
    return [ipaddress.ip_network(network, strict=False) for network in allowed], seconds


def ssh_peer(address):
    """True when the address holds a live SSH session; None when that cannot be ruled out."""
    sessions = run(['/usr/bin/ss', '-Htnp', 'state', 'established'], 5)
    if sessions['status'] != 'ok' or sessions.get('truncated'):
        return None
    for line in sessions.get('stdout', '').splitlines():
        # The peer precedes the users:(...) process column; the State column varies by ss version.
        fields = line.split()
        if len(fields) < 3 or '"sshd' not in fields[-1]:
            continue
        peer = fields[-2].rpartition(':')[0].strip('[]')
        if source_address(peer) == address or source_address(peer.removeprefix('::ffff:')) == address:
            return True
    return False


def recent_login(address):
    """True when the address logged in over SSH in the last week; None when unknown."""
    found = run(['/usr/bin/journalctl', '--no-pager', '--quiet', '--output=cat', '--since=7 days ago',
                 '--identifier=sshd', '--identifier=sshd-session', '--lines=1',
                 f'--grep=^Accepted [^ ]+ for [^ ]+ from {re.escape(str(address))} port '], 10)
    if found['status'] == 'ok' and found.get('stdout', '').strip():
        return True
    # journalctl --grep exits 1 for a successful query with no matches.
    if found['status'] == 'failed' and found.get('exit_code') == 1 and not found.get('stderr', '').strip():
        return False
    return None


def iptables(binary, *argv):
    return run([binary, '-w', '5', *argv], 10)['status'] == 'ok'


def block_chain(binary):
    """Create SPEDA-BANS and hook it ahead of UFW and Docker-published ports."""
    if not iptables(binary, '-n', '-L', BLOCK_CHAIN) and not iptables(binary, '-N', BLOCK_CHAIN):
        return None
    hooked = []
    for parent in ('INPUT', 'DOCKER-USER'):
        if parent == 'DOCKER-USER' and not iptables(binary, '-n', '-L', parent):
            continue
        if not iptables(binary, '-C', parent, '-j', BLOCK_CHAIN) and not iptables(binary, '-I', parent, '1', '-j', BLOCK_CHAIN):
            return None
        hooked.append(parent)
    return hooked


def block_source(identity, value):
    """Drop one public source that crossed a watchdog brute-force threshold, for a bounded time.

    Never blocks private or reserved addresses, the owner's allowlist, a live SSH
    peer, or a source with a successful SSH login in the last week. Rules live in
    a dedicated chain outside UFW and expire by a transient timer; a reboot
    clears both, so a mistaken block cannot outlive the host's uptime.
    """
    address = source_address(value)
    if address is None:
        return result('denied', reason='Invalid source address.')
    if not address.is_global:
        return result('skipped', address=value, reason='The address is not public; it was not blocked.')
    try:
        allowed, seconds = block_policy()
    except (OSError, ValueError, TypeError):
        return result('denied', address=value, reason='A valid root-owned automatic protection policy is required.')
    if any(address in network for network in allowed):
        return result('skipped', address=value, reason='The address is on the never-block list.')
    peer, login = ssh_peer(address), recent_login(address)
    if peer or login:
        return result('skipped', address=value, owner_risk=True,
            reason='It has a live SSH session.' if peer else 'It logged in over SSH successfully in the last 7 days.')
    if peer is None or login is None:
        return result('failed', address=value, reason='Owner SSH access from this address could not be ruled out.')
    binary = IPTABLES[address.version]
    with (DEPLOY / 'deployment.lock').open('a') as lock:
        if conflict := maintenance_conflict(lock):
            return result('busy', address=value, reason=conflict)
        hooked = block_chain(binary)
        if not hooked:
            return result('failed', address=value, reason='The host block chain could not be installed.')
        rule = ('-s', str(address), '-j', 'DROP')
        changed = not iptables(binary, '-C', BLOCK_CHAIN, *rule)
        if changed:
            listing = run([binary, '-w', '5', '-S', BLOCK_CHAIN], 10)
            if listing['status'] != 'ok' or len(listing.get('stdout', '').splitlines()) > BLOCK_LIMIT:
                return result('failed', address=value, reason='The host block list is full; no rule added.')
            if not iptables(binary, '-I', BLOCK_CHAIN, '1', *rule):
                return result('failed', address=value, reason='The firewall rejected the block rule.')
        if not iptables(binary, '-C', BLOCK_CHAIN, *rule):
            return result('unconfirmed', address=value, reason='The block rule could not be verified.')
        expiry = run(['/usr/bin/systemd-run', '--quiet', '--collect', f'--on-active={seconds}s',
                      f'--unit=speda-unblock-{identity}', '/usr/bin/python3', SCRIPT, 'unblock', str(address)], 10)
        if expiry['status'] != 'ok':
            if changed:
                iptables(binary, '-D', BLOCK_CHAIN, *rule)
            return result('failed', address=value, reason='The block could not be given an expiry, so it was removed.')
    return result('ok', address=value, state='blocked', changed=changed, chains=hooked,
                  until=int(time.time()) + seconds)


def unblock(value):
    address = source_address(value)
    if address is None:
        raise SystemExit('Invalid source address.')
    binary = IPTABLES[address.version]
    rule = ('-s', str(address), '-j', 'DROP')
    for _ in range(16):
        if not iptables(binary, '-C', BLOCK_CHAIN, *rule) or not iptables(binary, '-D', BLOCK_CHAIN, *rule):
            break


# ── Lockdown: inbound containment that always ends ───────────────────────────

def lockdown_file():
    return ROOT / 'lockdown.json'


def lockdown_state():
    try:
        state = json.loads(lockdown_file().read_text())
        return state if isinstance(state, dict) and type(state.get('until')) is int else None
    except (OSError, ValueError):
        return None


def write_private(path, value):
    """Replace a root-only JSON file in one step, so a crash never leaves half of it."""
    temporary = path.with_suffix('.tmp')
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def sealed_ports():
    """The port sshd really listens on, 22, and the app's raw port. None when sshd cannot be asked."""
    found = run(['/usr/sbin/sshd', '-T'], 10)
    ports = {int(value) for value in re.findall(r'^port (\d+)$', found.get('stdout', ''), re.M)}
    return sorted(ports | {22, APP_PORT}) if found['status'] == 'ok' and ports else None


def docker_subnets():
    """Subnets the proxy and the containers talk from. None when Docker cannot be asked."""
    listed = run([DOCKER, 'network', 'ls', '-q'], 10)
    names = listed.get('stdout', '').split()
    if listed['status'] != 'ok' or not names:
        return None
    detail = run([DOCKER, 'network', 'inspect', '--format', '{{range .IPAM.Config}}{{.Subnet}} {{end}}', *names], 15)
    if detail['status'] != 'ok' or detail.get('truncated'):
        return None
    return sorted({ipaddress.ip_network(value, strict=False) for value in detail['stdout'].split()}, key=str)


def ip_families():
    """IPv4 always; IPv6 unless the kernel has none."""
    return [4, 6] if run([IPTABLES[6], '-w', '5', '-S', 'INPUT'], 10)['status'] == 'ok' else [4]


def load_lockdown_chain(version, ports, subnets):
    """Build the whole chain in one kernel transaction: it never exists without its exemptions."""
    rules = ['*filter', f':{LOCKDOWN_CHAIN} - [0:0]', f'-A {LOCKDOWN_CHAIN} -i lo -j RETURN']
    rules += [f'-A {LOCKDOWN_CHAIN} -s {net} -j RETURN' for net in subnets if net.version == version]
    rules += [f'-A {LOCKDOWN_CHAIN} -p tcp --dport {port} -j DROP' for port in ports]
    with tempfile.NamedTemporaryFile('w', suffix='.rules', delete=False) as stream:
        stream.write('\n'.join([*rules, 'COMMIT', '']))
    try:
        return run([IPTABLES_RESTORE[version], '-w', '5', '--noflush', stream.name], 15)['status'] == 'ok'
    finally:
        Path(stream.name).unlink(missing_ok=True)


def install_lockdown(ports, subnets):
    """True only when every address family and every path is sealed."""
    for version in ip_families():
        binary = IPTABLES[version]
        if not load_lockdown_chain(version, ports, subnets):
            return False
        for hook in LOCKDOWN_HOOKS:
            if hook == 'DOCKER-USER' and not iptables(binary, '-n', '-L', hook):
                continue
            if not iptables(binary, '-C', hook, '-j', LOCKDOWN_CHAIN) and not iptables(
                    binary, '-I', hook, '1', '-j', LOCKDOWN_CHAIN):
                return False
    return all(lockdown_rules(ports).values())


def remove_lockdown_rules():
    """Unhook and delete the chain everywhere. One failed delete never stops the rest."""
    clear = True
    for version in ip_families():
        binary = IPTABLES[version]
        for hook in LOCKDOWN_HOOKS:
            for _ in range(16):
                if not iptables(binary, '-C', hook, '-j', LOCKDOWN_CHAIN):
                    break
                iptables(binary, '-D', hook, '-j', LOCKDOWN_CHAIN)
            clear &= not iptables(binary, '-C', hook, '-j', LOCKDOWN_CHAIN)
        iptables(binary, '-F', LOCKDOWN_CHAIN)
        iptables(binary, '-X', LOCKDOWN_CHAIN)
    return clear


def lockdown_rules(ports=None):
    """What the kernel enforces right now, per port. A port is sealed only if every family drops it."""
    state = lockdown_state() or {}
    ports = ports or state.get('ports') or sorted({22, APP_PORT})
    sealed = {port: True for port in ports}
    for version in ip_families():
        binary = IPTABLES[version]
        listed = run([binary, '-w', '5', '-S', LOCKDOWN_CHAIN], 10)
        chain = listed.get('stdout', '')
        if listed['status'] != 'ok':  # Usually no such chain. Clients poll this, so stop here.
            sealed = dict.fromkeys(ports, False)
            break
        hooked = {hook: iptables(binary, '-C', hook, '-j', LOCKDOWN_CHAIN) for hook in LOCKDOWN_HOOKS}
        docker = iptables(binary, '-n', '-L', 'DOCKER-USER')
        for port in ports:
            sealed[port] &= (f'--dport {port} -j DROP' in chain and hooked['INPUT'] and (hooked['DOCKER-USER'] or not docker))
    return {('app raw port' if port == APP_PORT else 'host SSH') + f' ({port})': on for port, on in sealed.items()}


def lockdown_status():
    """Read-only. The saved intent and the live rules are separate, so drift between them is visible."""
    state = lockdown_state()
    return result('ok', engaged=state is not None, until=state['until'] if state else None,
                  engaged_at=state.get('engaged_at') if state else None, rules=lockdown_rules())


def schedule_lift(seconds):
    run(['/usr/bin/systemctl', 'stop', LOCKDOWN_TIMER + '.timer'], 10)
    return run(['/usr/bin/systemd-run', '--quiet', '--collect', f'--on-active={seconds}s', '--timer-property=AccuracySec=1s',
                f'--unit={LOCKDOWN_TIMER}', '/usr/bin/python3', SCRIPT, 'lockdown-expire'], 10)['status'] == 'ok'


def lockdown_engage(minutes):
    """Seal inbound SSH and the raw app port, for a bounded time.

    HTTPS stays open and the app reaches this broker over a local socket, so the
    owner can always lift it from the app. The timer on this host lifts it even if
    the app is dead. The timer exists before the first rule does, and anything
    short of a complete seal is taken down again.
    """
    with (DEPLOY / 'deployment.lock').open('a') as lock:
        if conflict := maintenance_conflict(lock):
            return result('busy', reason=conflict)
        ports, subnets = sealed_ports(), docker_subnets()
        if ports is None or subnets is None:
            return result('failed', reason=('The SSH port' if ports is None else 'The container networks')
                          + ' could not be read, so nothing was sealed.')
        previous, now = lockdown_state(), int(time.time())
        until = now + minutes * 60
        if not schedule_lift(minutes * 60):
            if previous:
                schedule_lift(max(1, previous['until'] - now))
            return result('failed', reason='The automatic stand-down could not be scheduled, so nothing new was sealed.')
        write_private(lockdown_file(), {'until': until, 'engaged_at': previous['engaged_at'] if previous else now,
                                        'ports': ports})
        if not install_lockdown(ports, subnets):
            lifted = lockdown_lift()
            return result('failed', reason='The firewall did not accept every rule. '
                          + ('Everything was taken down again; the host is NOT sealed.' if lifted['status'] == 'ok'
                             else 'Some rules may remain; stand down again.'))
    return result('ok', engaged=True, until=until, extended=previous is not None, rules=lockdown_rules(ports))


def lockdown_lift():
    """The way out: no lock, no condition, safe to repeat."""
    clear = remove_lockdown_rules()
    run(['/usr/bin/systemctl', 'stop', LOCKDOWN_TIMER + '.timer'], 10)
    if not clear:
        return result('failed', reason='The firewall still holds a containment rule.', rules=lockdown_rules())
    was = lockdown_state() is not None
    lockdown_file().unlink(missing_ok=True)
    return result('ok', engaged=False, changed=was, rules=lockdown_rules())


def lockdown_expire():
    state = lockdown_state()
    if state and state['until'] > time.time() + 5:
        return
    # This runs inside the timer's own unit, so that name cannot be scheduled again: retry here.
    for _ in range(120):
        if lockdown_lift()['status'] == 'ok':
            return
        time.sleep(30)


def lockdown_resume():
    """Kernel rules and timers do not survive a reboot. Restore an unexpired lockdown, or finish an expired one."""
    state = lockdown_state()
    if state is None:
        return
    remaining = state['until'] - int(time.time())
    ports, subnets = state.get('ports') or sealed_ports(), docker_subnets()
    if remaining <= 0 or not ports or subnets is None or not schedule_lift(remaining) or not install_lockdown(ports, subnets):
        lockdown_lift()


# ── Lifeboat: reclaim what is already garbage ────────────────────────────────

def disk_use():
    fs = os.statvfs('/')
    return {'disk_pct': round(100 * (1 - fs.f_bavail / fs.f_blocks), 1), 'free_bytes': fs.f_bavail * fs.f_frsize,
            'inode_pct': round(100 * (1 - fs.f_favail / fs.f_files), 1) if fs.f_files else 0.0}


def reclaim_threshold():
    try:
        value = security_policy().get('reclaim_critical_percent', RECLAIM_CRITICAL)
    except (OSError, ValueError):
        return RECLAIM_CRITICAL
    return float(value) if type(value) in (int, float) and 80 <= value <= 99 else RECLAIM_CRITICAL


def expired_outputs(now):
    """Delete generated files past their 24-hour contract. Never follows a link out of the folder."""
    removed = 0
    if OUTPUTS.is_symlink() or not OUTPUTS.is_dir():
        return removed
    for folder, _, names in os.walk(OUTPUTS, followlinks=False):
        for name in names:
            path = Path(folder) / name
            try:
                details = path.lstat()
                if stat.S_ISREG(details.st_mode) and now - details.st_mtime > 86400:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    return removed


def reclaim(autonomous):
    """Tier 1. Unattended only when this host reads itself as critical, whatever the caller claims.

    Compose services are never removed, even stopped: those belong to something
    the owner runs. Volumes, tagged images, databases and project work are never touched.
    """
    before = disk_use()
    if autonomous and max(before['disk_pct'], before['inode_pct']) < reclaim_threshold():
        return result('denied', reason='The host is not critical, so reclamation needs the owner.', before=before)
    steps = []
    with (DEPLOY / 'deployment.lock').open('a') as lock:
        if conflict := maintenance_conflict(lock):
            return result('busy', reason=conflict)
        for label, argv in (
                ('docker build cache', [DOCKER, 'builder', 'prune', '-af']),
                ('stopped one-off containers', [DOCKER, 'container', 'prune', '-f', '--filter', 'until=24h',
                                                '--filter', 'label!=com.docker.compose.project']),
                ('dangling images', [DOCKER, 'image', 'prune', '-f']),
                ('journal over 100 MB', ['/usr/bin/journalctl', '--vacuum-size=100M'])):
            free = disk_use()['free_bytes']
            done = run(argv, 600)
            steps.append({'step': label, 'ok': done['status'] == 'ok',
                          'freed_mb': round(max(0, disk_use()['free_bytes'] - free) / 1048576, 1)})
        free = disk_use()['free_bytes']
        count = expired_outputs(time.time())
        steps.append({'step': 'generated files over 24 hours old', 'ok': True, 'removed': count,
                      'freed_mb': round(max(0, disk_use()['free_bytes'] - free) / 1048576, 1)})
    after = disk_use()
    return result('ok' if any(step['ok'] for step in steps[:-1]) else 'failed', before=before, after=after, steps=steps,
                  freed_gb=round(max(0, after['free_bytes'] - before['free_bytes']) / 1024 ** 3, 2))


# ── Octavius: restore beside the live database, then swap names ──────────────

# Runs in the application container, which holds the database credential and the reviewed schema.
RESTORE_MIGRATION = """
import asyncio, json, sys
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from app.config import settings
from scripts.migrate_native_rest import migrate
async def main():
    engine = create_async_engine(make_url(settings.database_url).set(database=sys.argv[1]))
    try:
        plan = await migrate(engine)
        if not plan['unsupported_columns']:
            plan = await migrate(engine, apply=True)
        print(json.dumps({'unsupported': plan['unsupported_columns'][:20], 'added': len(plan['add_columns'])}))
    finally:
        await engine.dispose()
asyncio.run(main())
"""


class RestoreError(Exception):
    pass


def progress(identity, phase, **fields):
    """Visible through operation_status while the application is down. Not a completion, so no event."""
    with closing(sqlite3.connect(ROOT / 'receipts.sqlite3', timeout=30)) as db, db:
        db.execute('UPDATE operations SET reply=? WHERE id=?', (json.dumps(result('running', phase=phase, **fields)), identity))


def must(reply, reason):
    if reply['status'] != 'ok':
        raise RestoreError(f"{reason} {reply.get('stderr', '')[-300:]}".strip())
    return reply.get('stdout', '').strip()


def psql(statement, database='postgres'):
    return run([DOCKER, 'exec', POSTGRES, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-1', '-U', 'postgres',
                '-d', database, '-c', statement], 180)


def restore_dump(dump, database, owner):
    with dump.open('rb') as stream:
        done = subprocess.run([DOCKER, 'exec', '-i', POSTGRES, 'pg_restore', '--exit-on-error', '--single-transaction',
                               '--no-owner', '--no-privileges', f'--role={owner}', '-U', 'postgres', '-d', database],
                              stdin=stream, capture_output=True, timeout=3600)
    return result('ok' if done.returncode == 0 else 'failed', stderr=done.stderr.decode(errors='replace')[-2000:])


def staged_dump(path):
    """The host path of a dump the application staged, proven through the container's own mounts."""
    wanted = Path(path)
    if wanted.name != 'restore.dump' or not ID.fullmatch(wanted.parent.name) or '..' in wanted.parts:
        raise RestoreError('The staged backup path is not a restore job.')
    mounts = json.loads(must(run([DOCKER, 'inspect', '--format', '{{json .Mounts}}', SERVICES['app']], 10),
                             'The application container could not be inspected.'))
    for mount in sorted(mounts, key=lambda row: -len(row['Destination'])):
        if mount.get('Type') == 'bind' and wanted.is_relative_to(mount['Destination']):
            host = Path(mount['Source']) / wanted.relative_to(mount['Destination'])
            if host.is_file() and not host.is_symlink():
                return host
            break
    raise RestoreError('The host could not find the staged backup.')


def app_ready(seconds=240):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = run([DOCKER, 'inspect', '--format', '{{json .State}}', SERVICES['app']], 8)
        if state['status'] == 'ok':
            current = json.loads(state['stdout'])
            if current['Running'] and current.get('Health', {}).get('Status', 'none') in {'healthy', 'none'}:
                return True
        time.sleep(2)
    return False


def stop_app():
    must(run([DOCKER, 'stop', '--time', '60', SERVICES['app']], 90), 'The application did not stop.')
    if must(run([DOCKER, 'inspect', '--format', '{{.State.Running}}', SERVICES['app']], 8), 'The application state is unknown.') != 'false':
        raise RestoreError('The application is still running, so the database was not replaced.')


def swap_names(live, aside, incoming):
    """Both renames in one transaction: there is never a moment with no live database."""
    names = f"('{live}','{incoming}')"
    must(psql(f'SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN {names} AND pid <> pg_backend_pid()'),
         'Open database connections could not be closed.')
    must(psql(f'ALTER DATABASE "{live}" RENAME TO "{aside}"; ALTER DATABASE "{incoming}" RENAME TO "{live}"'),
         'The databases could not be swapped.')


def octavius_restore(identity, path, digest, database):
    """Restore a backup without ever overwriting the current database.

    The backup is rebuilt, upgraded to the running schema and checked under its own
    name while the application is still up. Only then does the application stop, for
    the time two renames take. The previous database is kept whole; if the restored
    one does not come up healthy, the names are swapped back.
    """
    tag = identity[:12]
    incoming, aside, failed = f'{database}_restore_{tag}', f'{database}_before_{tag}', f'{database}_failed_{tag}'
    dump, created, swapped, stopped, spark, settled = None, False, False, False, False, True
    inhibit = DEPLOY / 'orion-spark.inhibit'
    with (DEPLOY / 'deployment.lock').open('a') as lock:
        if conflict := maintenance_conflict(lock):
            return result('busy', phase='failed', reason=conflict.replace('no rules changed', 'nothing was restored'))
        inhibit.touch()
        try:
            progress(identity, 'verifying')
            dump = staged_dump(path)
            checksum = hashlib.sha256()
            with dump.open('rb') as stream:
                while block := stream.read(1024 * 1024):
                    checksum.update(block)
            if checksum.hexdigest() != digest:
                raise RestoreError('The staged backup changed after it was verified.')
            owner, size = must(psql("SELECT pg_get_userbyid(datdba) || ' ' || pg_database_size(datname) "
                                    f"FROM pg_database WHERE datname='{database}'"), 'The live database could not be read.').split()
            if not DATABASE.fullmatch(owner):
                raise RestoreError('The database owner has an unexpected name.')
            if shutil.disk_usage(ROOT).free < 2 * int(size) + 2 * 1024 ** 3:
                raise RestoreError('There is not enough free disk to hold both databases. Nothing was changed.')
            progress(identity, 'rebuilding')
            must(run([DOCKER, 'exec', POSTGRES, 'createdb', '-U', 'postgres', '-O', owner, '-T', 'template0', incoming], 60),
                 'A separate database could not be created.')
            created = True
            must(restore_dump(dump, incoming, owner), 'The backup did not restore.')
            upgraded = json.loads(must(run([DOCKER, 'exec', SERVICES['app'], 'python', '-c', RESTORE_MIGRATION, incoming], 300),
                                       'The backup could not be upgraded to the running version.').splitlines()[-1])
            if upgraded['unsupported']:
                raise RestoreError('This backup is too old for the running version: ' + ', '.join(upgraded['unsupported']))
            rows = must(psql("SELECT (SELECT count(*) FROM users) || ' ' || (SELECT count(*) FROM messages)", incoming),
                        'The restored database is missing its core tables.').split()
            if rows[0] == '0':
                raise RestoreError('The backup holds no owner account.')
            must(psql('ANALYZE', incoming), 'The restored database could not be analysed.')
            spark = run(['/usr/bin/systemctl', 'is-active', 'orion-spark.service'], 5)['status'] == 'ok'
            if spark:
                must(run(['/usr/bin/systemctl', 'stop', 'orion-spark.service'], 40), 'The watchdog could not be paused.')
            progress(identity, 'stopping')
            stopped = True
            stop_app()
            progress(identity, 'installing')
            swap_names(database, aside, incoming)
            swapped, created = True, False
            progress(identity, 'restarting', rollback_path=aside)
            must(run([DOCKER, 'start', SERVICES['app']], 60), 'The application did not start.')
            if not app_ready():
                raise RestoreError('The application did not become healthy on the restored database.')
            reply = result('ok', phase='complete', rollback_path=aside, messages=int(rows[1]), columns_added=upgraded['added'])
        except (RestoreError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            reason = str(error)[:600] or type(error).__name__
            try:
                if swapped:
                    stop_app()
                    swap_names(database, failed, aside)
                if stopped:
                    must(run([DOCKER, 'start', SERVICES['app']], 60), 'The application did not start.')
                    if not app_ready():
                        raise RestoreError('The original application did not become healthy.')
                reply = result('failed', phase='failed', reason=reason, rolled_back=swapped,
                               **({'failed_copy': failed} if swapped else {}))
            except (RestoreError, OSError, ValueError, KeyError, subprocess.SubprocessError) as recovery:
                settled = False
                reply = result('failed', phase='recovery_required', reason=f'{reason} Rollback: {str(recovery)[:300]}',
                               rollback_path=aside if swapped else database)
            if created:
                # Only the copy this job made; the live database was never touched.
                run([DOCKER, 'exec', POSTGRES, 'dropdb', '-U', 'postgres', '--if-exists', incoming], 60)
        finally:
            if dump is not None:
                dump.unlink(missing_ok=True)
            if settled:
                inhibit.unlink(missing_ok=True)
                if spark:
                    run(['/usr/bin/systemctl', 'start', 'orion-spark.service'], 40)
    return reply


def save(identity, reply):
    with closing(sqlite3.connect(ROOT / "receipts.sqlite3", timeout=30)) as db, db:
        row = db.execute("SELECT fingerprint FROM operations WHERE id=?", (identity,)).fetchone()
        db.execute("UPDATE operations SET reply=? WHERE id=?", (json.dumps(reply), identity))
        if row and reply['status'] not in {'started', 'scheduled', 'running'}:
            version = db.execute("SELECT COUNT(*) FROM event_outbox WHERE json_extract(payload, '$.operation_id')=?", (identity,)).fetchone()[0] + 1
            event = dict(schema_version=1, executor='orion-host-v1', executor_instance=socket.gethostname(),
                event_id=uuid4().hex, operation_id=identity, fingerprint=row[0], state_version=version,
                result=reply, result_hash=canonical_hash(reply))
            db.execute("INSERT INTO event_outbox(event_id, payload) VALUES (?, ?)",
                       (event['event_id'], json.dumps(event)))


def supervised_operation(identity):
    with closing(sqlite3.connect(ROOT / "receipts.sqlite3", timeout=30)) as db, db:
        row = db.execute("SELECT request, launched FROM operation_workers WHERE id=?", (identity,)).fetchone()
        if not row or row[1]:
            return  # Never rerun an admitted worker after uncertain execution.
        db.execute("UPDATE operation_workers SET launched=1 WHERE id=?", (identity,))
        request = json.loads(row[0])
    try:
        action = request['action']
        if action in HOST_COMMANDS:
            reply = host_command(request)
        elif action == 'restart_service':
            reply = restart(identity, request['service'])
        elif action == 'service_logs':
            reply = service_logs(request['service'])
        elif action == 'security_response':
            reply = security_response(identity)
        elif action == 'block_source':
            reply = block_source(identity, request['address'])
        elif action == 'lockdown_engage':
            reply = lockdown_engage(request['minutes'])
        elif action == 'lockdown_lift':
            reply = lockdown_lift()
        elif action == 'reclaim':
            reply = reclaim(request.get('autonomous', True))
        elif action == 'octavius_restore':
            reply = octavius_restore(identity, request['path'], request['sha256'], request['database'])
        else:
            reply = run(DIAGNOSTICS[request['diagnostic']], DIAGNOSTIC_SECONDS.get(request['diagnostic'], 10))
    except Exception:
        reply = result('unknown', reason='Worker result requires reconciliation.')
    save(identity, reply)


def launch_operation(request):
    identity = request['operation_id']
    unit = 'speda-orion-result-' + identity
    launch = run(['/usr/bin/systemd-run', '--quiet', '--service-type=exec',
        '--unit=' + unit, '--uid=root', '--gid=root', '--property=UMask=0077',
        '/usr/bin/python3', SCRIPT, 'operation', identity], 10)
    if launch['status'] != 'ok':
        state = run(['/usr/bin/systemctl', 'is-active', unit], 5)
        if state['status'] == 'ok':
            return
        if operation_status(identity)['status'] not in {'started', 'scheduled', 'running'}:
            return
        save(identity, result('unknown', reason='Worker launch could not be established; do not replay.'))


class EventHandler(socketserver.StreamRequestHandler):
    def handle(self):
        _, uid, _ = struct.unpack('3i', self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0:
            return
        self.request.settimeout(15)
        try:
            subscription = json.loads(self.rfile.readline(LIMIT + 1))
            if subscription.get('schema_version') != 1 or type(subscription.get('after')) is not int:
                return
            after = subscription['after']
            while True:
                with closing(sqlite3.connect(ROOT / 'receipts.sqlite3', timeout=30)) as db:
                    rows = db.execute('SELECT sequence, payload FROM event_outbox WHERE sequence>? ORDER BY sequence LIMIT 100', (after,)).fetchall()
                for sequence, payload in rows:
                    event = {**json.loads(payload), 'sequence':sequence}
                    self.wfile.write(json.dumps(event).encode()+b'\n')
                    self.wfile.flush()
                    ack = json.loads(self.rfile.readline(LIMIT + 1))
                    if ack.get('ack') != sequence:
                        return
                    after = sequence
                    with closing(sqlite3.connect(ROOT / 'receipts.sqlite3', timeout=30)) as db, db:
                        db.execute('INSERT OR REPLACE INTO event_ack VALUES (1, ?)', (after,))
                if not rows:
                    self.wfile.write(b'{"type":"heartbeat"}\n')
                    self.wfile.flush()
                    time.sleep(1)
        except (OSError, ValueError, sqlite3.Error):
            return


class EventServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve_events():
    path = ROOT / 'socket/events.sock'
    path.unlink(missing_ok=True)
    with EventServer(str(path), EventHandler) as server:
        path.chmod(0o600)
        server.serve_forever()


def operation_status(identity):
    with closing(sqlite3.connect(ROOT / "receipts.sqlite3")) as db:
        row = db.execute("SELECT reply FROM operations WHERE id=?", (identity,)).fetchone()
    return json.loads(row[0]) if row else result("unavailable", reason="Operation not found.")


def admit(request):
    identity = request.get("operation_id")
    action = request.get("action")
    if action == "lockdown_status":  # A read: clients poll it, so it leaves no receipt.
        return lockdown_status()
    if not isinstance(identity, str) or not ID.fullmatch(identity):
        return result("denied", reason="Invalid operation ID.")
    if action == "operation_status":
        return operation_status(identity)
    if action not in ACTIONS:
        return result("denied", reason="Unsupported operation.")
    service = request.get("service")
    if action in {"service_logs", "restart_service"} and service not in {*SERVICES, "orion-spark"}:
        return result("denied", reason="Service is outside the maintenance scope.")
    diagnostic = request.get("diagnostic")
    if action == "diagnostics" and diagnostic not in DIAGNOSTICS:
        return result("denied", reason="Unknown host diagnostic.")
    if action == "block_source" and source_address(request.get("address")) is None:
        return result("denied", reason="Invalid source address.")
    minutes = request.get("minutes")
    if action == "lockdown_engage" and (type(minutes) is not int or not LOCKDOWN_MINUTES[0] <= minutes <= LOCKDOWN_MINUTES[1]):
        return result("denied", reason="Lockdown lasts between 15 minutes and 7 days.")
    if action == "reclaim" and type(request.get("autonomous", True)) is not bool:
        return result("denied", reason="Invalid reclamation request.")
    if action == "octavius_restore" and not (SHA256.fullmatch(str(request.get("sha256")))
                                             and DATABASE.fullmatch(str(request.get("database")))):
        return result("denied", reason="Invalid restore request.")
    if "timeout" in request and (type(request["timeout"]) is not int or request["timeout"] < 1):
        return result("denied", reason="Timeout must be a positive number of seconds.")
    for key in ("command", "path", "content"):
        if key in request and (not isinstance(request[key], str) or "\x00" in request[key]):
            return result("denied", reason=f"Invalid {key}.")
    required = {"exec": ("command",), "read_file": ("path",), "write_file": ("path", "content"),
                "octavius_restore": ("path",)}
    if any(key not in request for key in required.get(action, ())):
        return result("denied", reason="Missing operation arguments.")
    fingerprint = canonical_hash(request)
    initial = result("scheduled") if action == "restart_service" else result("started")
    with closing(sqlite3.connect(ROOT / "receipts.sqlite3")) as db, db:
        row = db.execute("SELECT fingerprint, reply FROM operations WHERE id=?", (identity,)).fetchone()
        if row:
            return json.loads(row[1]) if row[0] == fingerprint else result("denied", reason="Operation ID was reused.")
        db.execute("INSERT INTO operations VALUES (?, ?, ?)", (identity, fingerprint, json.dumps(initial)))
        db.execute("INSERT INTO operation_workers(id, request, launched) VALUES (?, ?, 0)", (identity, json.dumps(request)))
    print(json.dumps({"operation_id": identity, "action": action, "service": service}), flush=True)
    launch_operation(request)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        reply = operation_status(identity)
        if reply['status'] not in {'started', 'scheduled', 'running'}:
            return reply
        time.sleep(.05)
    return operation_status(identity)



class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        _, uid, _ = struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0:
            return
        self.request.settimeout(5)
        try:
            line = self.rfile.readline(LIMIT + 1)
            if len(line) > LIMIT:
                self.wfile.write(json.dumps(result("denied", reason="Host request exceeds 128 KiB.")).encode() + b"\n")
                return
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError
            reply = admit(request)
        except (OSError, ValueError, TypeError, sqlite3.Error):
            reply = result("unknown", reason="The host broker did not confirm the request.")
        self.wfile.write(json.dumps(reply).encode() + b"\n")


def initialize_receipts():
    with closing(sqlite3.connect(ROOT / "receipts.sqlite3")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, reply TEXT NOT NULL)")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS operation_workers(id TEXT PRIMARY KEY, request TEXT NOT NULL, launched INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS event_outbox(sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS event_ack(id INTEGER PRIMARY KEY, sequence INTEGER NOT NULL)")


def serve():
    os.umask(0o077)
    initialize_receipts()
    # Inspect durable evidence. A missing unit cannot prove that an effect never ran.
    with closing(sqlite3.connect(ROOT / 'receipts.sqlite3')) as db:
        unfinished = db.execute("SELECT id FROM operations WHERE json_extract(reply, '$.status') IN ('started','scheduled','running')").fetchall()
    for (identity,) in unfinished:
        state = run(['/usr/bin/systemctl', 'is-active', 'speda-orion-result-' + identity], 5)
        if state['status'] != 'ok':
            save(identity, result('unknown', reason='No live worker or terminal receipt; reconciliation required.'))
    try:
        lockdown_resume()
    except Exception as error:  # The broker is the way out of a lockdown, so it must start regardless.
        print(json.dumps({"lockdown_resume": type(error).__name__}), flush=True)
    threading.Thread(target=serve_events, daemon=True).start()
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET), Handler) as server:
        SOCKET.chmod(0o600)
        server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        worker()
    elif len(sys.argv) == 3 and sys.argv[1] == "operation" and ID.fullmatch(sys.argv[2]):
        supervised_operation(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "unblock":
        unblock(sys.argv[2])
    elif sys.argv[1:] == ["lockdown-expire"]:
        lockdown_expire()
    elif sys.argv[1:] == ["serve"]:
        serve()
    else:
        raise SystemExit("Expected serve or worker.")
