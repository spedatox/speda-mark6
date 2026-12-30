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
import shutil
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


def pem(value):
    """A PEM key as pasted: real line breaks, escaped \\n, or one line whose breaks a form field stripped."""
    text = str(value or '').strip().replace('\\n', '\n').replace('\r', '')
    match = re.fullmatch(r'(-----BEGIN [A-Z ]+-----)(.*?)(-----END [A-Z ]+-----)', text, re.S)
    if not match:
        return text
    body = re.sub(r'\s', '', match.group(2))
    return '\n'.join([match.group(1), *(body[i:i + 64] for i in range(0, len(body), 64)), match.group(3)]) + '\n'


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
        self._installations, self._tokens, self._allowed = {}, {}, None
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
        key = pem(self.settings.optimus_github_app_private_key.get_secret_value())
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

    async def allowed(self):
        """Accounts whose installations Optimus uses: the App's owner, his organization and his account.

        A public App can be installed by anyone; an installation elsewhere never becomes part of his workspace.
        """
        if self._allowed is None:
            response = await self._app_call('GET', '/app')
            if response.status_code >= 300:
                raise GitHubAccessError('app_auth', f'GitHub rejected the Optimus App ({response.status_code}).', response.status_code)
            owner = str((response.json().get('owner') or {}).get('login', ''))
            self._allowed = {a.strip().lower() for a in (owner, self.settings.optimus_github_org,
                                                         self.settings.optimus_github_account) if a and a.strip()}
        return self._allowed

    async def _installation(self, owner):
        if owner in self._installations:
            return self._installations[owner]
        if owner not in await self.allowed():
            return None
        response = await self._app_call('GET', f'/users/{owner}/installation')
        if response.status_code == 404:
            response = await self._app_call('GET', f'/orgs/{owner}/installation')
        if response.status_code == 404:
            return None
        if response.status_code >= 300:
            raise GitHubAccessError('app_auth', f'GitHub rejected the Optimus App ({response.status_code}).', response.status_code)
        self._installations[owner] = response.json()['id']
        return self._installations[owner]

    async def _mint(self, installation, repository=None):
        body = {'repositories': [repository.split('/')[1]]} if repository else {}
        response = await self._app_call('POST', f'/app/installations/{installation}/access_tokens', json=body)
        if response.status_code >= 300:
            return None, response.status_code
        data = response.json()
        from datetime import datetime
        expires = datetime.fromisoformat(data['expires_at'].replace('Z', '+00:00')).timestamp()
        return (data['token'], expires), response.status_code

    async def installation_credentials(self):
        """One credential per account the App is installed on, for listing what it reaches."""
        response = await self._app_call('GET', '/app/installations', params={'per_page': 100})
        if response.status_code >= 300:
            raise GitHubAccessError('app_auth', f'GitHub rejected the Optimus App ({response.status_code}).', response.status_code)
        credentials, allowed = [], await self.allowed()
        async with self._lock:
            for item in response.json():
                owner = str((item.get('account') or {}).get('login', '')).lower()
                if owner not in allowed:
                    continue
                self._installations[owner] = item['id']
                key = (owner, None)
                cached = self._tokens.get(key)
                if not (cached and cached[1] - 300 > self.clock()):
                    cached, _ = await self._mint(item['id'])
                    if cached is None:
                        continue
                    self._tokens[key] = cached
                credentials.append(Credential(cached[0], 'app'))
        return credentials

    async def credential(self, repository=None, owner=None):
        """The credential for `repository`, or for an account's whole installation (`owner`) when None."""
        if self.app_configured:
            owner = ((repository or '').split('/')[0] or owner or self.settings.optimus_github_account or '').lower()
            if owner:
                async with self._lock:
                    key = (owner, repository)
                    cached = self._tokens.get(key)
                    if cached and cached[1] - 300 > self.clock():
                        return Credential(cached[0], 'app')
                    installation = await self._installation(owner)
                    if installation is not None:
                        minted, status = await self._mint(installation, repository)
                        if minted is not None:
                            self._tokens[key] = minted
                            return Credential(minted[0], 'app')
                        if status != 422:  # 422: repository outside the installation
                            raise GitHubAccessError('app_auth', f'GitHub refused an Optimus App token ({status}).', status)
        if self.fallback_token:
            return Credential(self.fallback_token, 'token')
        return Credential('', 'anonymous')


class GitHubAPI:
    """Bounded read-only REST calls with the broker's credential."""

    def __init__(self, broker, *, transport=None, maximum=4 * 1024 * 1024):
        self.broker, self.transport, self.maximum = broker, transport, maximum

    async def get(self, path, repository=None, *, params=None, raw=False, credential=None):
        credential = credential or await self.broker.credential(repository)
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


    async def send(self, method, path, repository, body=None, *, credential=None):
        """One GitHub write. A transport failure is reported as unknown: the caller reconciles before retrying."""
        credential = credential or await self.broker.credential(repository)
        if not credential.token:
            raise GitHubAccessError('unconfigured', 'No Optimus GitHub credential is configured for writes.')
        headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28',
                   'Authorization': 'Bearer ' + credential.token}
        async with httpx.AsyncClient(timeout=30, trust_env=False, follow_redirects=False,
                                     transport=self.transport) as client:
            try:
                response = await client.request(method, API + path, headers=headers, json=body)
            except httpx.HTTPError as exc:
                raise GitHubAccessError('unknown', 'GitHub did not confirm the write; check before repeating it.') from exc
        if response.status_code >= 300:
            raise GitHubAccessError('github', self.broker.redact(f'GitHub returned {response.status_code}: {response.text[:400]}'),
                                    response.status_code)
        return response.json() if response.content else {}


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

    async def run(self, repository, args, *, token='', timeout=60, maximum=2 * 1024 * 1024,
                  input=None, cwd=None, env_extra=None):
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(self.root),
               'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull,
               'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C',
               **{k: os.environ[k] for k in ('SYSTEMROOT',) if k in os.environ}}  # Windows sockets need it
        env.update(env_extra or {})
        helper = []
        if token:
            env[_TOKEN_ENV] = token
            helper = ['-c', 'credential.helper=' + _HELPER]
        try:
            process = await asyncio.create_subprocess_exec(
                self.git, '--git-dir', str(self.path(repository)), *_HARDEN, *helper, *args,
                stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd)
        except FileNotFoundError as exc:
            raise GitHubAccessError('git_missing', 'git is not installed on the backend host.') from exc
        try:
            out, err = await asyncio.wait_for(process.communicate(input), timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            raise GitHubAccessError('timeout', f'git {args[0]} took longer than {timeout}s and was stopped.')
        return process.returncode, out[:maximum], self.broker.redact(err.decode('utf-8', 'replace')[-2000:])

    def lock(self, repository):
        """One writer per mirror: fetches, exports and commits never interleave."""
        return self._locks.setdefault(repository.lower(), asyncio.Lock())

    async def ensure(self, repository, refresh=False):
        """Fetch the mirror when it is new, stale or `refresh` is asked. Returns the fetch age in seconds."""
        async with self.lock(repository):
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


    async def commit(self, repository, ref):
        """The full SHA of a branch, tag, commit or pull/<number> in the mirror, or None."""
        candidates = ([f'refs/pull/{ref[5:]}/head'] if re.fullmatch(r'pull/\d+', ref)
                      else [ref, 'refs/heads/' + ref, 'refs/tags/' + ref])
        for candidate in candidates:
            code, out, _ = await self.run(repository, ['rev-parse', '--verify', '--quiet', '--end-of-options',
                                                       candidate + '^{commit}'])
            if code == 0 and out.strip():
                return out.decode().strip()
        return None

    async def entries(self, repository, commit):
        """{path: (mode, object)} for every entry of a commit's tree."""
        code, out, err = await self.run(repository, ['ls-tree', '-r', '-z', '--full-tree', commit], maximum=64 * 1024 * 1024)
        if code != 0:
            raise GitHubAccessError('git', 'Could not list the commit tree: ' + err.strip()[-300:])
        rows = {}
        for record in out.split(b'\0'):
            if record:
                meta, path = record.split(b'\t', 1)
                mode, _, sha = meta.decode().split()
                rows[path.decode('utf-8', 'surrogateescape')] = (mode, sha)
        return rows

    async def export(self, repository, commit, target):
        """Write the regular files of `commit` into a new folder `target`. Links and submodules are left out."""
        target = Path(target)
        if target.is_dir() and target.with_name(target.name + '.complete').exists():
            return
        staging = target.with_name(target.name + '.staging')
        if staging.exists():
            await asyncio.to_thread(shutil.rmtree, staging)
        staging.mkdir(parents=True)
        index = staging.with_name(staging.name + '.index')
        try:
            env = {'GIT_INDEX_FILE': str(index)}
            for args in (['read-tree', commit], ['--work-tree', str(staging), '-c', 'core.symlinks=false',
                                                  'checkout-index', '--all', '--force']):
                code, _, err = await self.run(repository, args, env_extra=env, cwd=str(staging), timeout=300)
                if code != 0:
                    raise GitHubAccessError('git', 'Could not export the commit: ' + err.strip()[-300:])
            for path, (mode, _) in (await self.entries(repository, commit)).items():
                if mode == '120000':  # written as a plain file without core.symlinks
                    (staging / path).unlink(missing_ok=True)
        finally:
            index.unlink(missing_ok=True)
        if target.exists():
            await asyncio.to_thread(shutil.rmtree, target)
        staging.rename(target)
        target.with_name(target.name + '.complete').touch()

    async def history(self, repository, commit, git_dir, *, exclude=(), depth=50):
        """Build a `.git` at `git_dir` whose HEAD and index are `commit`, with its recent history.

        `git_dir` is a new path the caller owns: git only runs there, never in a folder a worker controlled.
        """
        git_dir = Path(git_dir)
        git_dir.parent.mkdir(parents=True, exist_ok=True)

        async def git(*args, **options):
            code, out, err = await self.run(repository, ['--git-dir', str(git_dir), *args], timeout=300, **options)
            if code != 0:
                raise GitHubAccessError('git', 'Could not prepare the folder\'s history: ' + err.strip()[-300:])
            return out

        await git('init', '--quiet')
        for key, value in (('core.bare', 'false'), ('core.autocrlf', 'false')):
            await git('config', key, value)
        await git('fetch', '--quiet', '--no-tags', '--no-write-fetch-head', f'--depth={depth}',
                  self.path(repository).resolve().as_uri(), commit)
        await git('update-ref', '--no-deref', 'HEAD', commit)
        await git('read-tree', commit)
        # Links and submodules are left out of an exported folder; they are not deletions.
        absent = [p for p, (mode, _) in (await self.entries(repository, commit)).items() if mode in ('120000', '160000')]
        if absent:
            await git('--work-tree', str(git_dir.parent), 'update-index', '--skip-worktree', '-z', '--stdin',
                      cwd=str(git_dir.parent), input=b''.join(p.encode('utf-8', 'surrogateescape') + b'\0' for p in absent))
        (git_dir / 'info').mkdir(exist_ok=True)
        (git_dir / 'info' / 'exclude').write_text(''.join(f'{p}\n' for p in exclude), encoding='utf-8')

    async def commit_folder(self, repository, parent, folder, *, message, name, email, include, anchor):
        """Commit `folder` on top of `parent` without running git inside it.

        Only paths `include` accepts are taken from the folder; every other entry of
        the parent tree (links, submodules, excluded paths) is carried over unchanged.
        Returns the new commit, or None when the folder matches the parent.
        """
        folder = Path(folder)
        base = await self.entries(repository, parent) if parent else {}
        files = await asyncio.to_thread(_files, folder, include)
        if any('\n' in path for path in files):
            raise GitHubAccessError('path', 'A file name contains a line break and cannot be committed.')
        # Honour the folder's .gitignore files, as a checkout would: build output and caches stay
        # local. git only reads them as patterns; an ignored path keeps its parent-tree entry.
        if files:
            code, out, err = await self.run(repository, ['--work-tree', str(folder), 'check-ignore', '--no-index', '-z', '--stdin'],
                                            input=b'\0'.join(p.encode('utf-8', 'surrogateescape') for p in sorted(files)) + b'\0',
                                            cwd=str(folder), timeout=300, maximum=64 * 1024 * 1024)
            if code not in (0, 1):
                raise GitHubAccessError('git', f'Could not read the folder\'s ignore rules (git exit {code}): ' + err.strip()[-300:])
            ignored = {p.decode('utf-8', 'surrogateescape') for p in out.split(b'\0') if p}
            if ignored:
                files = {p: x for p, x in files.items() if p not in ignored}
                include = (lambda rule: lambda p: rule(p) and p not in ignored)(include)
        entries = {path: value for path, value in base.items()
                   if not (value[0] in ('100644', '100755') and include(path))}
        if files:
            ordered = sorted(files)
            code, out, err = await self.run(repository, ['--work-tree', str(folder), 'hash-object', '-w', '--stdin-paths'],
                                            input=('\n'.join(ordered) + '\n').encode(), cwd=str(folder), timeout=300)
            hashes = out.decode().split()
            if code != 0 or len(hashes) != len(ordered):
                raise GitHubAccessError('git', 'Could not store the changed files: ' + err.strip()[-300:])
            for path, sha in zip(ordered, hashes):
                entries[path] = ('100755' if files[path] else '100644', sha)
        index = folder.with_name(folder.name + '.commit-index')
        index.unlink(missing_ok=True)
        try:
            env = {'GIT_INDEX_FILE': str(index)}
            listing = ''.join(f'{mode} {sha}\t{path}\n' for path, (mode, sha) in sorted(entries.items()))
            code, _, err = await self.run(repository, ['update-index', '--add', '--index-info'],
                                          input=listing.encode('utf-8', 'surrogateescape'), env_extra=env, timeout=300)
            if code == 0:
                code, tree, err = await self.run(repository, ['write-tree'], env_extra=env)
            if code != 0:
                raise GitHubAccessError('git', 'Could not build the commit tree: ' + err.strip()[-300:])
        finally:
            index.unlink(missing_ok=True)
        if parent:
            _, parent_tree, _ = await self.run(repository, ['rev-parse', parent + '^{tree}'])
            if tree.strip() == parent_tree.strip():
                return None
        elif not entries:
            return None  # an empty folder on an empty repository: nothing to start history with
        identity = {'GIT_AUTHOR_NAME': name, 'GIT_AUTHOR_EMAIL': email,
                    'GIT_COMMITTER_NAME': name, 'GIT_COMMITTER_EMAIL': email}
        code, commit, err = await self.run(repository, ['commit-tree', tree.decode().strip(),
                                                        *(['-p', parent] if parent else []), '-F', '-'],
                                           input=message.encode(), env_extra=identity)
        if code != 0:
            raise GitHubAccessError('git', 'Could not create the commit: ' + err.strip()[-300:])
        commit = commit.decode().strip()
        # Anchor it outside the fetched namespaces so pruning never loses an unpushed commit.
        await self.run(repository, ['update-ref', anchor, commit])
        return commit

    async def push(self, repository, commit, branch):
        """Fast-forward `branch` on GitHub to `commit`. Never forces and never touches another branch."""
        credential = await self.broker.credential(repository)
        code, out, err = await self.run(repository, ['push', '--porcelain', self.remote.format(repository),
                                                     f'{commit}:refs/heads/{branch}'], token=credential.token, timeout=300)
        if code != 0:
            text = (out.decode('utf-8', 'replace') + err).strip()
            rejected = 'non-fast-forward' in text or 'fetch first' in text or '[rejected]' in text
            raise GitHubAccessError('push_rejected' if rejected else 'push',
                                    f'Push of {branch} failed: ' + self.broker.redact(text)[-500:])


def _files(folder, include):
    """{relative path: executable} for the regular files under `folder` that `include` accepts."""
    rows = {}
    for directory, folders, names in os.walk(folder, followlinks=False):
        folders[:] = sorted(d for d in folders if not os.path.islink(os.path.join(directory, d)))
        for name in names:
            full = os.path.join(directory, name)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            path = os.path.relpath(full, folder).replace(os.sep, '/')
            if include(path):
                rows[path] = bool(os.stat(full).st_mode & 0o100)
    return rows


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

    async def repositories(self):
        """Repositories the credential reaches, as GitHub returns them."""
        source = self.broker.describe()
        if source == 'anonymous':
            raise GitHubAccessError('unconfigured', 'No Optimus GitHub credential is configured, so there is no repository list.')
        if source == 'app':
            rows = []
            for credential in await self.broker.installation_credentials():
                data, _ = await self.api.get('/installation/repositories', params={'per_page': 100}, credential=credential)
                rows.extend(data.get('repositories', []))
            return rows, 'app'
        data, used = await self.api.get('/user/repos', params={'per_page': 100, 'sort': 'pushed',
                                                              'affiliation': 'owner,collaborator,organization_member'})
        return data, used

    @property
    def home(self):
        """The account Optimus owns repositories under: his organization, else his own account."""
        return (self.settings.optimus_github_org.strip() or self.settings.optimus_github_account.strip()).lower()

    def mine(self, repository):
        owner = repository.split('/')[0].lower()
        return bool(owner) and owner in {self.settings.optimus_github_org.strip().lower(),
                                         self.settings.optimus_github_account.strip().lower()}

    async def create_repository(self, name, description=''):
        """A new private repository of Optimus's own, empty, ready for its first push."""
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}', name or '') or name.endswith('.git'):
            raise GitHubAccessError('repository', 'A repository name uses letters, digits, dot, dash or underscore.')
        org = self.settings.optimus_github_org.strip()
        home = self.home
        if not home:
            raise GitHubAccessError('unconfigured', 'Set the Optimus GitHub organization (or account) before creating repositories.')
        credential = await self.broker.credential(owner=home)
        if not credential.token:
            raise GitHubAccessError('unconfigured', 'No Optimus GitHub credential can create repositories.')
        body = {'name': name, 'description': str(description or '')[:350], 'private': True,
                'auto_init': False, 'has_wiki': False}
        try:
            return await self.api.send('POST', f'/orgs/{org}/repos' if org else '/user/repos', None, body,
                                       credential=credential)
        except GitHubAccessError as exc:
            if exc.status == 422:  # usually: the name already exists there
                data, _ = await self.api.get(f'/repos/{home}/{name}', f'{home}/{name}')
                return {**data, 'existing': True}
            if exc.status in (403, 404):
                raise GitHubAccessError('create_denied', (f'GitHub refused to create {home}/{name}. Install the Optimus App '
                                        f'on {home} with Administration write access.'), exc.status) from exc
            raise

    async def resolve(self, name):
        """GitHub's record for `owner/name`, or for a bare name that exactly one reachable repository has."""
        text = str(name or '').strip()
        if '/' not in text.removeprefix('https://github.com/'):
            rows, _ = await self.repositories()
            matches = [r['full_name'] for r in rows if r['full_name'].split('/')[1].lower() == text.lower()]
            if len(matches) != 1:
                known = ', '.join(sorted(r['full_name'] for r in rows)[:30])
                raise GitHubAccessError('repository', (f'{text} matches {len(matches)} repositories' + (f': {", ".join(matches)}' if matches else '')
                                                       + f'. Give owner/name. Reachable: {known}.'))
            text = matches[0]
        repository = repository_name(text)
        data, _ = await self.api.get('/repos/' + repository, repository)
        return data
