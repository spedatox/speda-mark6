# SPDX-License-Identifier: AGPL-3.0-or-later
"""A persona's own SSH keys, kept by the backend and lent to its sandbox commands.

The scratch sandbox is shared by every persona and runs everything as root, so a
private key written there is everyone's. Keys live here instead, under
`$SPEDA_DATA_DIR/agent-ssh/<agent>/`, owner-only. The model only ever sees public
keys and fingerprints. `run_command` hands the private keys to the sandbox with
each of that persona's commands; the sandbox loads them into a throwaway ssh-agent
for that one command and never writes them to disk.
"""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

_NAME = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
_AGENT = re.compile(r'[a-z0-9_-]{1,40}')
MAX_KEYS = 20


class SSHKeyError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code, self.detail = code, detail


def _fingerprint(public):
    import base64
    import hashlib
    blob = base64.b64decode(public.split()[1])
    return 'SHA256:' + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip('=')


def _write_private(path, data):
    """Create `path` owner-only and never replace an existing file."""
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(data)


class SSHKeyring:
    def __init__(self, root=None):
        if root is None:
            from app.config import _DATA_DIR
            root = _DATA_DIR / 'agent-ssh'
        self.root = Path(root)

    def _folder(self, agent, create=False):
        if not _AGENT.fullmatch(agent or ''):
            raise SSHKeyError('ssh_agent', 'Unknown persona.')
        folder = self.root / agent
        if create:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            folder.mkdir(exist_ok=True, mode=0o700)
            os.chmod(folder, 0o700)
        return folder

    @staticmethod
    def _name(name):
        name = (name or '').strip()
        if not _NAME.fullmatch(name):
            raise SSHKeyError('ssh_key_name', 'Name a key with 1-64 lowercase letters, digits, dots, dashes or '
                              'underscores, starting with a letter or digit (for example "areltarim-prod").')
        return name

    def _store(self, agent, name, private_pem, public, comment, origin):
        folder = self._folder(agent, create=True)
        name = self._name(name)
        if (folder / name).exists():
            raise SSHKeyError('ssh_key_exists', f'You already have a key named {name}; pick another name or '
                              'remove that one first.')
        if len(self.names(agent)) >= MAX_KEYS:
            raise SSHKeyError('ssh_key_limit', f'You already keep {MAX_KEYS} keys; remove one you no longer use.')
        _write_private(folder / name, private_pem)
        record = {'name': name, 'type': public.split()[0], 'public_key': public, 'fingerprint': _fingerprint(public),
                  'comment': comment, 'origin': origin, 'created_at': datetime.now(timezone.utc).isoformat()}
        (folder / f'{name}.json').write_text(json.dumps(record), encoding='utf-8')
        return record

    def generate(self, agent, name, comment=''):
        comment = (comment or f'{agent}@speda').strip()[:120]
        key = ed25519.Ed25519PrivateKey.generate()
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                    serialization.NoEncryption())
        public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                               serialization.PublicFormat.OpenSSH).decode()
        return self._store(agent, name, private, f'{public} {comment}', comment, 'generated')

    def adopt(self, agent, name, private_pem, comment=''):
        """Keep an existing unencrypted private key (OpenSSH or PEM) the persona already uses."""
        try:
            key = serialization.load_ssh_private_key(private_pem, password=None)
        except (ValueError, TypeError, AttributeError):
            try:
                key = serialization.load_pem_private_key(private_pem, password=None)
            except (ValueError, TypeError, AttributeError):
                raise SSHKeyError('ssh_key_invalid', 'That file is not an unencrypted SSH private key.') from None
        try:
            private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                        serialization.NoEncryption())
            public = key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                   serialization.PublicFormat.OpenSSH).decode()
        except (ValueError, TypeError):
            raise SSHKeyError('ssh_key_invalid', 'That key type cannot be used for SSH.') from None
        comment = (comment or f'{agent}@speda').strip()[:120]
        return self._store(agent, name, private, f'{public} {comment}', comment, 'imported')

    def names(self, agent):
        folder = self._folder(agent)
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.glob('*.json') if (folder / p.stem).is_file())

    def describe(self, agent, name=None):
        folder = self._folder(agent)
        wanted = [self._name(name)] if name else self.names(agent)
        records = []
        for key in wanted:
            meta = folder / f'{key}.json'
            if not meta.is_file() or not (folder / key).is_file():
                raise SSHKeyError('ssh_key_missing', f'You have no key named {key}.')
            records.append(json.loads(meta.read_text(encoding='utf-8')))
        return records

    def remove(self, agent, name):
        folder = self._folder(agent)
        name = self._name(name)
        if not (folder / name).is_file():
            raise SSHKeyError('ssh_key_missing', f'You have no key named {name}.')
        record = self.describe(agent, name)[0]
        (folder / name).unlink()
        (folder / f'{name}.json').unlink(missing_ok=True)
        return record

    def private_keys(self, agent):
        """Every private key the persona keeps, for one sandbox command. Never shown to a model."""
        try:
            folder = self._folder(agent)
        except SSHKeyError:
            return []
        return [(folder / name).read_text(encoding='utf-8') for name in self.names(agent)]


keyring = SSHKeyring()
