"""Optimus's GitHub read access: one credential broker, the REST API, and local mirrors.

Credentials stay in this process. The broker prefers a GitHub App installation token
(minted per repository, cached until shortly before it expires), falls back to the
configured fine-grained token, and otherwise reads public repositories anonymously.
No token is ever returned to a caller outside this module's HTTP and git calls, and
every error string passes through `redact` before it leaves.

Mirrors are bare repositories this service creates and owns under a state directory.
Nothing a model writes ever reaches them, but git still runs with a minimal
environment, no global or system config, hooks disabled and the credential passed
only through a helper that reads it from the subprocess environment.
"""
import asyncio
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

API = 'https://api.github.com'
REPOSITORY = re.compile(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}')
_TOKEN_ENV = 'SPEDA_GITHUB_READ_TOKEN'
_HELPER = '!f() { echo username=x-access-token; echo "password=$%s"; }; f' % _TOKEN_ENV
_HARDEN = ['-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', '-c', 'core.pager=cat',
           '-c', 'core.gitProxy=', '-c', 'protocol.ext.allow=never', '-c', 'credential.helper=']


class GitHubAccessError(Exception):
    """A readable failure for the model; `code` is stable for callers and tests."""

    def __init__(self, code, detail, status=None):
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


@dataclass(frozen=True)
class Credential:
    token: str
    source: str  # 'app' | 'token' | 'anonymous'


def repository_name(value):
    """Canonical `owner/name` from a name, an https URL or an ssh remote, or an error."""
    text = str(value or '').strip()
    text = re.sub(r'^(?:https?://github\.com/|git@github\.com:)', '', text, flags=re.I)
    text = text.removesuffix('/').removesuffix('.git')
    if not REPOSITORY.fullmatch(text) or '..' in text:
        raise GitHubAccessError('repository', 'Give the repository as owner/name, for example spedatox/speda-mark6.')
    return text


class GitHubBroker:
    """Mints the credential for one repository. App first, then the token, then anonymous."""

    def __init__(self, settings, *, transport=None, clock=time.time):
        self.settings, self.transport, self.clock = settings, transport, clock
        self._installations, self._tokens = {}, {}
        self._lock = asyncio.Lock()

    @property
    def app_configured(self):
        return bool(self.settings.optimus_github_app_id.strip()
                    and self.settings.optimus_github_app_private_key.get_secret_value().strip())

    @property
    def fallback_token(self):
        return self.settings.optimus_github_workspace_token.get_secret_value().strip()

    def describe(self):
        return 'app' if self.app_configured else 'token' if self.fallback_token else 'anonymous'

    def redact(self, text):
        text = str(text)
        for secret in [self.fallback_token, *(t for t, _ in self._tokens.values())]:
            if secret:
                text = text.replace(secret, '[redacted]')
        return re.sub(r'\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}', '[redacted]', text)

    def _app_jwt(self):
        try:
            import jwt
        except ImportError as exc:  # pragma: no cover - pinned through the lockfile
            raise GitHubAccessError('app_setup', 'GitHub App signing is unavailable in this build.') from exc
        key = self.settings.optimus_github_app_private_key.get_secret_value().strip().replace('\\n', '\n')
        now = int(self.clock())
        try:
            return jwt.encode({'iat': now - 60, 'exp': now + 540, 'iss': self.settings.optimus_github_app_id.strip()},
                              key, algorithm='RS256')
        except Exception as exc:  # noqa: BLE001 - a malformed key is setup, never a crash
            raise GitHubAccessError('app_setup', 'The Optimus GitHub App private key could not sign a request.') from exc

    async def _app_call(self, method, path, **kwargs):
        headers = {'Authorization': 'Bearer ' + self._app_jwt(), 'Accept': 'application/vnd.github+json',
                   'X-GitHub-Api-Version': '2022-11-28'}
        async with httpx.AsyncClient(timeout=30, trust_env=False, transport=self.transport) as client:
            try:
                response = await client.request(method, API + path, headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                raise GitHubAccessError('unreachable', 'GitHub could not be reached.') from exc
        return response

    async def _installation(self, owner):
        if owner in self._installations:
            return self._installations[owner]
        response = await self._app_call('GET', f'/users/{owner}/installation')
        if response.status_code == 404:
            response = await self._app_call('GET', f'/orgs/{owner}/installation')
        if response.status_code == 404:
            return None
        if response.status_code >= 300:
            raise GitHubAccessError('app_auth', f'GitHub rejected the Optimus App ({response.status_code}).', response.status_code)
        self._installations[owner] = response.json()['id']
        return self._installations[owner]

    async def credential(self, repository=None):
        """The credential to read `repository` (or to list repositories when None)."""
        if self.app_configured:
            owner = (repository or self.settings.optimus_github_account or '').split('/')[0].lower()
            if owner:
                async with self._lock:
                    key = (owner, repository)
                    cached = self._tokens.get(key)
                    if cached and cached[1] - 300 > self.clock():
                        return Credential(cached[0], 'app')
                    installation = await self._installation(owner)
                    if installation is not None:
                        body = {'repositories': [repository.split('/')[1]]} if repository else {}
                        response = await self._app_call('POST', f'/app/installations/{installation}/access_tokens', json=body)
                        if response.status_code < 300:
                            data = response.json()
                            from datetime import datetime
                            expires = datetime.fromisoformat(data['expires_at'].replace('Z', '+00:00')).timestamp()
                            self._tokens[key] = (data['token'], expires)
                            return Credential(data['token'], 'app')
                        if response.status_code != 422:  # 422: repository outside the installation
                            raise GitHubAccessError('app_auth', f'GitHub refused an Optimus App token ({response.status_code}).', response.status_code)
        if self.fallback_token:
            return Credential(self.fallback_token, 'token')
        return Credential('', 'anonymous')


class GitHubAPI:
    """Bounded read-only REST calls with the broker's credential."""

    def __init__(self, broker, *, transport=None, maximum=4 * 1024 * 1024):
        self.broker, self.transport, self.maximum = broker, transport, maximum

    async def get(self, path, repository=None, *, params=None, raw=False):
        credential = await self.broker.credential(repository)
        headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
        if credential.token:
            headers['Authorization'] = 'Bearer ' + credential.token
        async with httpx.AsyncClient(timeout=30, trust_env=False, follow_redirects=False,
                                     transport=self.transport) as client:
            try:
                response = await client.get(API + path, headers=headers, params=params)
                if response.status_code in {301, 302, 303, 307, 308} and response.headers.get('location'):
                    # Log archives redirect to signed storage URLs. Follow without the
                    # GitHub credential: the signature is the authorization there.
                    response = await client.get(response.headers['location'])
            except httpx.HTTPError as exc:
                raise GitHubAccessError('unreachable', 'GitHub could not be reached; nothing was changed.') from exc
        if response.status_code in {401, 403, 404}:
            limited = response.headers.get('x-ratelimit-remaining') == '0'
            if limited:
                raise GitHubAccessError('rate_limited', 'GitHub rate limit reached; try again after it resets.', response.status_code)
            hint = '' if credential.token else ' No Optimus GitHub credential is configured, so only public repositories are readable.'
            raise GitHubAccessError('not_found', f'GitHub returned {response.status_code}: not found or no access for this credential.{hint}', response.status_code)
        if response.status_code >= 300:
            raise GitHubAccessError('github', self.broker.redact(f'GitHub returned {response.status_code}: {response.text[:300]}'), response.status_code)
        if raw:  # job logs: the tail is what matters
            return response.content[-self.maximum:], credential.source
        try:
            return response.json(), credential.source
        except ValueError as exc:
            raise GitHubAccessError('github', 'GitHub returned a malformed response.') from exc


class RepoMirrors:
    """Bare mirrors fetched host-side; every read is a local git call against one of them."""

    def __init__(self, broker, root, *, fetch_interval=60, git='git', remote='https://github.com/{}.git'):
        # `remote` is fixed here and only ever formatted with a validated owner/name.
        self.broker, self.root, self.fetch_interval, self.git = broker, Path(root), fetch_interval, git
        self.remote = remote
        self._locks, self._fetched = {}, {}

    def path(self, repository):
        owner, name = repository.lower().split('/')
        return self.root / owner / (name + '.git')

    async def run(self, repository, args, *, token='', timeout=60, maximum=2 * 1024 * 1024):
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(self.root),
               'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
               'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C',
               **{k: os.environ[k] for k in ('SYSTEMROOT',) if k in os.environ}}  # Windows sockets need it
        helper = []
        if token:
            env[_TOKEN_ENV] = token
            helper = ['-c', 'credential.helper=' + _HELPER]
        try:
            process = await asyncio.create_subprocess_exec(
                self.git, '--git-dir', str(self.path(repository)), *_HARDEN, *helper, *args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
        except FileNotFoundError as exc:
            raise GitHubAccessError('git_missing', 'git is not installed on the backend host.') from exc
        try:
            out, err = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise GitHubAccessError('timeout', f'git {args[0]} took longer than {timeout}s and was stopped.')
        return process.returncode, out[:maximum], self.broker.redact(err.decode('utf-8', 'replace')[-2000:])

    async def ensure(self, repository, refresh=False):
        """Fetch the mirror when it is new, stale or `refresh` is asked. Returns the fetch age in seconds."""
        lock = self._locks.setdefault(repository.lower(), asyncio.Lock())
        async with lock:
            age = time.monotonic() - self._fetched.get(repository.lower(), float('-inf'))
            if not refresh and age < self.fetch_interval:
                return int(age)
            path = self.path(repository)
            if not (path / 'HEAD').exists():
                path.mkdir(parents=True, exist_ok=True)
                process = await asyncio.create_subprocess_exec(
                    self.git, 'init', '--bare', '--quiet', str(path),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
                    env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'GIT_CONFIG_GLOBAL': os.devnull,
                         'GIT_CONFIG_SYSTEM': os.devnull, 'HOME': str(self.root)})
                await process.communicate()
            credential = await self.broker.credential(repository)
            url = self.remote.format(repository)
            code, _, err = await self.run(repository, [
                'fetch', '--prune', '--quiet', '--no-write-fetch-head', url,
                '+refs/heads/*:refs/heads/*', '+refs/tags/*:refs/tags/*', '+refs/pull/*/head:refs/pull/*/head'],
                token=credential.token, timeout=600)
            if code != 0:
                _, refs, _ = await self.run(repository, ['for-each-ref', '--count=1', '--format=%(refname)'])
                if not refs.strip():
                    lowered = err.lower()
                    denied = any(word in lowered for word in ('not found', 'authentication', 'could not read', '403'))
                    detail = 'not found or no access for this credential' if denied else err.strip()[-300:]
                    raise GitHubAccessError('fetch', f'Could not fetch {repository}: {detail}')
                # A stale mirror is still evidence; the caller reports it instead of failing the read.
                return -1
            code, out, _ = await self.run(repository, ['ls-remote', '--symref', url, 'HEAD'], token=credential.token)
            head = re.search(rb'^ref: (refs/heads/\S+)\tHEAD', out, re.M)
            if code == 0 and head:
                await self.run(repository, ['symbolic-ref', 'HEAD', head.group(1).decode()])
            self._fetched[repository.lower()] = time.monotonic()
            return 0


class GitHubAccess:
    """The one object the skills see: broker, API and mirrors together."""

    def __init__(self, settings, *, transport=None, git='git'):
        self.settings = settings
        self.broker = GitHubBroker(settings, transport=transport)
        self.api = GitHubAPI(self.broker, transport=transport)
        root = settings.optimus_github_mirror_root.strip() or (
            str(Path(settings.project_state_root) / 'github-mirrors') if settings.project_state_root
            else str(Path(settings.temp_outputs_dir).parent / 'speda-github-mirrors'))
        self.mirrors = RepoMirrors(self.broker, root, fetch_interval=settings.optimus_github_mirror_fetch_seconds, git=git)
