"""Host-owned release driver: tested image, frozen backup, additive schema, code rollback.

Install with its SQLite helper on the production host. Private host configuration
selects the existing compose/data/state paths; CI supplies only an image and its
commit manifest. No dataset or credentials are imported from a runner.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from scripts.rehearse_sqlite import snapshot, verify


class DataPreservationFailure(RuntimeError):
    """Keep the write gate closed for explicit reconciliation of unexpected DDL effects."""


# Startup registers MCP servers and adapters; a cold start has taken over a minute.
READY_SECONDS = 240
# The app keeps serving while running work finishes, so this wait costs no downtime.
DRAIN_SECONDS = 300
# Rehearsals run beside the live app: under pressure they give way, and are killed first.
REHEARSAL_LIMITS = ['--cpu-shares', '256', '--oom-score-adj', '1000']
MAINTENANCE_BODY = 'SPEDA is updating. Please retry shortly.'


class PullUnavailable(RuntimeError):
    """The registry image could not be pulled; nothing on the host was changed."""


# Exit status that tells CI the host is untouched and the archive fallback may run.
PULL_UNAVAILABLE_EXIT = 75
UPLOAD_NAME = re.compile(r'speda-deploy-[a-f0-9]{40}-[0-9]+-[0-9]+')
REGISTRY_IMAGE = re.compile(r'ghcr\.io/[a-z0-9][a-z0-9._/-]*@sha256:[a-f0-9]{64}')


def verify_loaded_image(expected, actual, commit):
    """Docker stores can rewrite config IDs on load; verify content and runtime config."""
    keys = {'Env', 'Cmd', 'Entrypoint', 'User', 'WorkingDir', 'Labels', 'ExposedPorts',
            'Volumes', 'StopSignal', 'Healthcheck', 'ArgsEscaped'} | set(expected['config'])
    if (expected['rootfs']['diff_ids'] != actual['RootFS']['Layers']
            or expected['os'] != actual['Os'] or expected['architecture'] != actual['Architecture']
            or any((expected['config'].get(k) or None) != (actual['Config'].get(k) or None) for k in keys)
            or actual['Config'].get('Labels', {}).get('org.opencontainers.image.revision') != commit):
        raise ValueError('Loaded image content, runtime configuration or commit differs from CI archive')
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', actual['Id']):
        raise ValueError('Loaded image lacks a valid immutable local identity')
    return actual['Id']


def manifest(payload, upload_root=Path('/tmp')):
    payload = Path(payload)
    if not payload.is_absolute() or payload.is_symlink() or not UPLOAD_NAME.fullmatch(payload.name):
        raise ValueError('Use an absolute CI upload directory with commit/run/attempt identity')
    if payload.parent != upload_root:
        raise ValueError('Uploads must be direct children of /tmp')
    release, archive = payload / 'release.json', payload / 'image.tar.gz'
    if release.is_symlink() or not release.is_file() or archive.is_symlink():
        raise ValueError('Missing regular release files')
    value = json.loads(release.read_text())
    if not re.fullmatch(r'[a-f0-9]{40}', value.get('commit', '')) or not re.fullmatch(r'sha256:[a-f0-9]{64}', value.get('image_id', '')):
        raise ValueError('Invalid immutable release identity')
    if payload.name.split('-')[2] != value['commit']:
        raise ValueError('Upload name and commit disagree')
    if archive.exists():
        if not archive.is_file():
            raise ValueError('Missing regular release files')
        with archive.open('rb') as stream:
            checksum = hashlib.file_digest(stream, 'sha256').hexdigest()
        if value.get('archive_sha256') != checksum:
            raise ValueError('Uploaded image checksum mismatch')
        return {**value, 'source': 'archive'}
    # Registry release: a digest-pinned reference plus the image content CI tested.
    expected = value.get('expected')
    if (not REGISTRY_IMAGE.fullmatch(value.get('image', '')) or not isinstance(expected, dict)
            or not isinstance(expected.get('config'), dict) or not expected.get('rootfs', {}).get('diff_ids')):
        raise ValueError('Registry release lacks a digest-pinned image or its tested content')
    return {**value, 'source': 'registry'}


def image_env(text, image):
    lines = text.splitlines()
    if sum(line.startswith('SPEDA_IMAGE=') for line in lines) != 1:
        raise ValueError('Private deployment env must declare exactly one image')
    return '\n'.join('SPEDA_IMAGE=' + image if line.startswith('SPEDA_IMAGE=') else line for line in lines) + '\n'


def atomic(path, text):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.deploy-')
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def container_database_env(container):
    values = json.loads(subprocess.check_output([
        'docker', 'inspect', container, '--format', '{{json .Config.Env}}',
    ], timeout=20))
    return urlsplit(next(value.partition('=')[2] for value in values if value.startswith('DATABASE_URL=')))


def container_database(container):
    value = subprocess.check_output([
        'docker', 'exec', container, 'python', '-c',
        'from app.config import settings; print(settings.database_url)',
    ], text=True, timeout=20, stderr=subprocess.PIPE)
    return urlsplit(value.strip())


class Deployment:
    def __init__(self, config):
        self.config = config
        self.root = Path(config['operations_dir'])
        self.logdir = None
        self.sequence = 0
        self.compose = ['docker', 'compose', '--env-file', config['deploy_env'], '-p', config['compose_project']]
        for path in config['compose_files']:
            self.compose += ['-f', path]

    def run(self, argv, *, timeout=180):
        result = subprocess.run(argv, text=True, capture_output=True, timeout=timeout)
        self.sequence += 1
        if self.logdir:
            (self.logdir / f'command-{self.sequence}.log').write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(f'Deployment command {self.sequence} failed; inspect the private host evidence')
        return result.stdout.strip()

    def running(self, container):
        return self.run(['docker', 'inspect', container, '--format', '{{.State.Running}}']) == 'true'

    def load_image(self, upload, release):
        if release.get('source') == 'registry':
            return self.pull_image(release)
        self.run(['docker', 'image', 'load', '-i', str(upload / 'image.tar.gz')])
        with tarfile.open(upload / 'image.tar.gz', 'r:gz') as archive:
            entries = json.load(archive.extractfile('manifest.json'))
            if len(entries) != 1 or 'speda-renovated:ci' not in entries[0].get('RepoTags', []):
                raise ValueError('Expected one tagged production image in the CI archive')
            expected = json.load(archive.extractfile(entries[0]['Config']))
        actual = json.loads(self.run(['docker', 'image', 'inspect', 'speda-renovated:ci', '--format', '{{json .}}']))
        image = verify_loaded_image(expected, actual, release['commit'])
        return {**release, 'ci_image_id': release['image_id'], 'image_id': image,
                'archive_layers_and_runtime_config_verified': True}

    def pull_image(self, release):
        # Pulling by digest is content-addressed; layers and config are checked again below.
        try:
            self.run(['docker', 'pull', '--quiet', release['image']], timeout=900)
        except (RuntimeError, subprocess.TimeoutExpired) as failure:
            raise PullUnavailable('Registry image could not be pulled') from failure
        actual = json.loads(self.run(['docker', 'image', 'inspect', release['image'], '--format', '{{json .}}']))
        image = verify_loaded_image(release['expected'], actual, release['commit'])
        return {**{k: v for k, v in release.items() if k != 'expected'}, 'ci_image_id': release['image_id'],
                'image_id': image, 'registry_layers_and_runtime_config_verified': True}

    def idle(self):
        # All writers are gated before the final snapshot. Never cancel work to deploy.
        tables = {'coord_runs': ('status', ['queued', 'running', 'waiting_tasks', 'waiting_room', 'cancel_requested']),
                  'coord_project_tasks': ('status', ['staging', 'running', 'reconciling']),
                  'iacon_work': ('status', ['running']), 'global_spending_calls': ('status', ['started'])}
        with sqlite3.connect(Path(self.config['database']).as_uri() + '?mode=ro', uri=True) as db:
            existing = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            total = 0
            for table, (column, states) in tables.items():
                if table in existing:
                    total += db.execute(f'SELECT count(*) FROM "{table}" WHERE "{column}" IN ({",".join("?" for _ in states)})', states).fetchone()[0]
            return total == 0

    def check_backend(self):
        if container_database(self.config['app_container']).scheme != 'sqlite+aiosqlite':
            raise RuntimeError('The running database does not match the SQLite deployment configuration')

    def wait_idle(self, seconds=150):
        deadline = time.monotonic() + seconds
        while not self.idle():
            if time.monotonic() > deadline:
                raise RuntimeError('Active work did not drain; deployment deferred without cancelling it')
            time.sleep(3)

    def health(self, container, seconds=READY_SECONDS):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            result = subprocess.run(['docker', 'exec', container, 'python', '-c',
                "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health/ready',timeout=3)"], capture_output=True)
            if result.returncode == 0:
                return
            time.sleep(1)
        raise RuntimeError('Application readiness deadline exceeded')

    def proxy(self, path):
        self.run(['docker', 'cp', str(path), self.config['caddy_container'] + ':/tmp/renovated-deploy.json'])
        self.run(['docker', 'exec', self.config['caddy_container'], 'caddy', 'reload', '--config', '/tmp/renovated-deploy.json'])

    def gate(self):
        original = self.run(['docker', 'exec', self.config['caddy_container'], 'wget', '-qO-', 'http://127.0.0.1:2019/config/'])
        self.inherited_gate = MAINTENANCE_BODY in original
        if self.inherited_gate:
            # An earlier failed release left traffic closed; restore what it saved, never the gate itself.
            original = self.last_open_proxy()
        retained = self.logdir / 'proxy-original.json'; retained.write_text(original)
        config = json.loads(original); matched = []
        host = urlsplit(self.config['public_url']).hostname
        def visit(value):
            if isinstance(value, dict):
                if any(host in match.get('host', []) for match in value.get('match', [])):
                    value['handle'] = [{'handler': 'static_response', 'status_code': 503,
                        'body': MAINTENANCE_BODY, 'headers': {'Retry-After': ['30']}}]
                    matched.append(True)
                else:
                    for child in value.values(): visit(child)
            elif isinstance(value, list):
                for child in value: visit(child)
        visit(config)
        if len(matched) != 1:
            raise ValueError('Production proxy route was not uniquely identified')
        maintenance = self.logdir / 'proxy-maintenance.json'; maintenance.write_text(json.dumps(config))
        self.proxy(maintenance)
        return retained

    def last_open_proxy(self):
        saved = sorted(self.root.glob('*/proxy-original.json'), key=lambda path: path.stat().st_mtime, reverse=True)
        for path in saved:
            text = path.read_text()
            if MAINTENANCE_BODY not in text:
                return text
        raise RuntimeError('Traffic is gated and no earlier open proxy configuration was retained')

    def migration(self, image, data, backup):
        output = self.run(['docker', 'run', '--rm', '--network', 'none', '-e', 'SPEDA_DATA_DIR=/empty',
            '-v', str(data) + ':/data', '-v', str(backup.parent) + ':/backup:ro', image,
            'python', '-m', 'scripts.migrate_native_rest', '--database-url', 'sqlite+aiosqlite:////data/speda.db',
            '--apply', '--backup', '/backup/' + backup.name])
        result = json.loads(output)
        if result['unsupported_columns']:
            raise RuntimeError('Unreviewed schema differences')
        return result

    def rehearse(self, image, data):
        name = 'renovated-cd-check-' + uuid4().hex[:12]
        try:
            self.run(['docker', 'run', '-d', '--name', name, *REHEARSAL_LIMITS, '--network', 'none',
                '-e', 'SPEDA_DATA_DIR=/empty', '-e', 'DATABASE_URL=sqlite+aiosqlite:////data/speda.db',
                '-e', 'SPEDA_API_KEY=isolated-release-check', '-e', 'EXTERNAL_INTEGRATIONS_ENABLED=false',
                '-e', 'MEMORY_CAPTURE_ENABLED=false', '-v', str(data) + ':/data', image])
            self.health(name)
            self.run(['docker', 'exec', name, 'python', '-m', 'scripts.release_smoke'])
        finally:
            subprocess.run(['docker', 'rm', '-f', name], capture_output=True)

    def authenticated_check(self):
        settings = json.loads((Path(self.config['state_dir']) / 'configuration.json').read_text())['values']
        key = settings['speda_api_key']
        for path in ('/sessions?limit=1', '/models', '/config'):
            request = Request('http://127.0.0.1:8000' + path, headers={'X-API-Key': key})
            with urlopen(request, timeout=10) as response:
                if response.status != 200: raise RuntimeError('Authenticated application check failed')
        try:
            urlopen('http://127.0.0.1:8000/config', timeout=10)
        except HTTPError as error:
            if error.code == 401: return
        raise RuntimeError('Owner authentication boundary check failed')

    def deploy(self, upload):
        import fcntl
        value = manifest(upload)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (self.root / 'deployment.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.check_backend()
            return self.locked_deploy(Path(upload), value)

    def tidy(self, upload, release, old):
        """After a healthy release, drop what only this deploy needed: its upload and orphaned release images.

        The running and previous images stay for rollback; any image a container uses or a tag names stays.
        Cleanup never fails a release that is already live; Orion Spark sweeps whatever is left.
        """
        done = {'upload_removed': False, 'images_removed': 0}
        try:
            if upload.parent == Path('/tmp') and UPLOAD_NAME.fullmatch(upload.name) and not upload.is_symlink():
                shutil.rmtree(upload); done['upload_removed'] = True
            containers = self.run(['docker', 'ps', '--all', '--quiet', '--no-trunc']).split()
            keep = {release['image_id'], old}
            if containers:
                keep |= set(self.run(['docker', 'inspect', '--format', '{{.Image}}', *containers]).split())
            rows = [line.split('\t') for line in self.run(
                ['docker', 'image', 'ls', '--all', '--no-trunc', '--format', '{{.ID}}\t{{.Repository}}\t{{.Tag}}']
            ).splitlines() if line.count('\t') == 2]
            repository = str(release.get('image', '')).split('@')[0]
            keep |= {image for image, _, tag in rows if tag != '<none>'}
            for image in sorted({image for image, repo, _ in rows if repo in ('<none>', repository)} - keep):
                try:
                    self.run(['docker', 'image', 'rm', image]); done['images_removed'] += 1
                except RuntimeError:
                    pass
        except Exception:
            done['error'] = True
        return done

    def structure(self, database=None):
        """Every table, index and trigger definition; equal values mean no schema step is needed."""
        with sqlite3.connect(Path(database or self.config['database']).resolve().as_uri() + '?mode=ro', uri=True) as db:
            return sorted(map(list, db.execute('SELECT type, name, sql FROM sqlite_master')), key=repr)

    def rehearse_database(self, image, old):
        """Try the release on a restored copy while the app keeps serving. Never touches live data."""
        backup = self.logdir / 'before.db'
        snapshot_report = snapshot(self.config['database'], backup)
        scratch = self.logdir / 'rehearsal'
        scratch.mkdir()
        shutil.copy2(backup, scratch / 'speda.db')
        before = self.structure(scratch / 'speda.db')
        migration = self.migration(image, scratch, backup)
        self.rehearse(image, scratch)
        after = self.structure(scratch / 'speda.db')
        self.rehearse(old, scratch)
        if not verify(backup, scratch / 'speda.db')['preserved']:
            raise RuntimeError('Schema rehearsal altered existing rows')
        return {'snapshot': snapshot_report, 'migration': migration, 'before': before, 'changed': before != after}

    def migrate_database(self, image):
        """Back up the stopped database, apply the rehearsed schema change and check every row."""
        backup = self.logdir / 'before-final.db'
        report = snapshot(self.config['database'], backup)
        migration = self.migration(image, Path(self.config['database']).parent, backup)
        if not verify(backup, self.config['database'])['preserved']:
            raise DataPreservationFailure('Existing rows changed; writers remain stopped for reconciliation')
        return report, migration

    def locked_deploy(self, upload, release):
        app, n8n = self.config['app_container'], self.config['n8n_container']
        old = self.run(['docker', 'inspect', app, '--format', '{{.Image}}'])
        self.logdir = self.root / (release['commit'][:12] + '-' + time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()) + '-' + uuid4().hex[:8])
        self.logdir.mkdir(mode=0o700)
        proxy = None; stopped = False; changed = False; healthy = False
        spark = 'orion-spark.service'
        inhibit = self.root / 'orion-spark.inhibit'
        inherited_inhibit = inhibit.exists()
        spark_active = self.run(['systemctl', 'show', spark, '-p', 'ActiveState', '--value']) not in {'inactive', 'failed'}
        resume_spark = spark_active or (inherited_inhibit and self.run(
            ['systemctl', 'show', spark, '-p', 'UnitFileState', '--value']) == 'enabled')
        app_stop_requested = False
        try:
            inhibit.touch()
            if spark_active:
                self.run(['systemctl', 'stop', spark])
            release = self.load_image(upload, release)
            rehearsed = self.rehearse_database(release['image_id'], old)
            self.wait_idle(DRAIN_SECONDS)
            n8n_running = self.running(n8n)
            env_path = Path(self.config['deploy_env']); previous_env = env_path.read_text()
            (self.logdir / 'deploy.env').write_text(previous_env)
            proxy = self.logdir / 'proxy-original.json'
            closed_at = time.monotonic()
            self.gate()
            # A gate left by a failed release also left n8n stopped; bring it back with traffic.
            n8n_running = n8n_running or getattr(self, 'inherited_gate', False)
            if n8n_running: self.run(['docker', 'stop', '-t', '45', n8n])
            self.wait_idle()
            app_stop_requested = True
            self.run(['docker', 'stop', '-t', '60', app]); stopped = True
            shutil.copytree(self.config['state_dir'], self.logdir / 'state-before')
            snapshot_report, migration = rehearsed['snapshot'], rehearsed['migration']
            # The live structure is read again now that writers are stopped, in case it moved meanwhile.
            schema_step = rehearsed['changed'] or self.structure() != rehearsed['before']
            if schema_step:
                snapshot_report, migration = self.migrate_database(release['image_id'])
            atomic(env_path, image_env(previous_env, release['image_id'])); changed = True
            self.run(self.compose + ['up', '-d', '--no-deps', '--no-build', 'app'])
            self.health(app); self.check_backend(); self.authenticated_check()
            actual = self.run(['docker', 'inspect', app, '--format', '{{.Image}}'])
            if actual != release['image_id']: raise RuntimeError('Running image mismatch')
            healthy = True
            result = {**release, 'schema_step': schema_step,
                'closed_seconds': round(time.monotonic() - closed_at), 'previous_image_id': old, 'database_replaced': False,
                'database_backend': 'postgresql' if self.config.get('postgres') else 'sqlite',
                'private_config_retained': True, 'snapshot': snapshot_report, 'migration': migration,
                'rollback_compatibility_rehearsed': True, 'orion_spark_paused': spark_active,
                'deployed_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
            atomic(self.root / 'current.json', json.dumps(result, indent=2) + '\n')
            result['tidied'] = self.tidy(upload, release, old)
            (self.logdir / 'success.json').write_text(json.dumps(result, indent=2))
        except Exception as failure:
            if stopped and not isinstance(failure, DataPreservationFailure):
                # Keep the current DB and state, including any credential rotation.
                # Old-image compatibility was checked before applying live DDL.
                if changed:
                    atomic(env_path, previous_env)
                    self.run(self.compose + ['up', '-d', '--no-deps', '--no-build', 'app'])
                else:
                    self.run(['docker', 'start', app])
                self.health(app, READY_SECONDS * 2); healthy = True
            raise
        finally:
            if proxy and proxy.exists() and (healthy or not stopped):
                try:
                    if n8n_running: self.run(['docker', 'start', n8n])
                finally:
                    self.proxy(proxy)
            if healthy or (not app_stop_requested and not inherited_inhibit):
                inhibit.unlink(missing_ok=True)
                if resume_spark:
                    self.run(['systemctl', 'start', spark])
        with urlopen(self.config['public_url'].rstrip('/') + '/health/ready', timeout=20) as response:
            if response.status != 200: raise RuntimeError('Public readiness failed after release')
        print(json.dumps({'commit': release['commit'], 'image_id': release['image_id'],
            'deployed': True, 'data_and_private_configuration_retained': True, 'orion_spark_resumed': resume_spark}))
        return result


def main(argv=None, config_path=Path('/opt/speda-operations/cicd/config.json')):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('upload')
    args = parser.parse_args(argv)
    if os.geteuid() != 0: raise SystemExit('Use the installed host deployment command through sudo')
    # A lost SSH transport must not terminate a database/traffic transition.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    os.umask(0o077)
    config = json.loads(config_path.read_text())
    try:
        if config.get('postgres'):
            from scripts.deploy_postgres import PostgresDeployment
            PostgresDeployment(config).deploy(args.upload)
        else:
            Deployment(config).deploy(args.upload)
    except PullUnavailable as failure:
        print(json.dumps({'deployed': False, 'pull_unavailable': True, 'reason': str(failure)}))
        raise SystemExit(PULL_UNAVAILABLE_EXIT)


if __name__ == '__main__':
    # Run through the package module. deploy_postgres imports scripts.deploy_production; a
    # second copy executing as __main__ has its own PullUnavailable, which would let a failed
    # registry pull escape as a crash instead of the exit status that starts the archive fallback.
    from scripts.deploy_production import main as package_main
    package_main()
