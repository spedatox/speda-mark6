# SPDX-License-Identifier: AGPL-3.0-or-later
"""Optimus's own SSH keys: generated and kept by the backend, used by every run_command of his."""
import json
from pathlib import PurePosixPath

from app.skills.base import Skill


class SSHKeySkill(Skill):
    name = 'ssh_key'
    read_only = False
    memoize = False
    deferred = True
    restricted_to = frozenset({'optimus'})
    search_keywords = 'ssh key keypair generate public key deploy server login authorized_keys git ssh'
    description = (
        'Keep your own SSH keys: generate an ed25519 keypair, list your keys with their public keys and fingerprints, '
        'show one, remove one, or import an existing unencrypted private key from a sandbox file. '
        'The backend keeps the private keys outside the shared sandbox and loads every key you keep into an ssh-agent '
        'for each run_command of yours, so ssh, scp, rsync and git over SSH just work there with no -i flag; give the '
        "public key to the owner or a server's authorized_keys. "
        'Never print, copy or write a private key into the sandbox yourself, and do not use this for GitHub pushes '
        '(the backend publishes with its own credential). '
        'Returns public keys and fingerprints only; private keys are never returned.')
    input_schema = {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['generate', 'list', 'show', 'remove', 'import']},
        'name': {'type': 'string', 'maxLength': 64,
                 'description': 'Short key name such as "areltarim-prod"; required except for list.'},
        'comment': {'type': 'string', 'maxLength': 120,
                    'description': 'Comment appended to the public key; defaults to optimus@speda.'},
        'path': {'type': 'string', 'maxLength': 1000,
                 'description': 'import: the private key file, relative to the sandbox workspace.'},
    }, 'required': ['action'], 'additionalProperties': False}

    async def execute(self, args, context):
        from app.services.ssh_keys import SSHKeyError, keyring
        if context.task_role == 'worker':
            return json.dumps({'status': 'rejected', 'detail': 'Workers cannot manage SSH keys.'})
        action, agent, name = args['action'], context.agent_id, args.get('name')
        try:
            if action == 'list':
                keys = keyring.describe(agent)
                return json.dumps({'status': 'ok', 'keys': keys, 'note': (
                    'Every key here is loaded into the ssh-agent of each run_command you run.' if keys else
                    'You keep no SSH keys yet; generate one.')})
            if not name:
                return json.dumps({'status': 'rejected', 'detail': 'Name the key.'})
            if action == 'generate':
                key = keyring.generate(agent, name, args.get('comment', ''))
                return json.dumps({'status': 'generated', 'key': key, 'next': (
                    'Add public_key to the server account\'s ~/.ssh/authorized_keys (or ask the owner to). '
                    'Your run_command calls already carry it.')})
            if action == 'show':
                return json.dumps({'status': 'ok', 'key': keyring.describe(agent, name)[0]})
            if action == 'remove':
                return json.dumps({'status': 'removed', 'key': keyring.remove(agent, name),
                                   'detail': 'The private key is deleted and no longer loaded into your commands.'})
            return await self._import(args, agent, name, keyring)
        except SSHKeyError as exc:
            return json.dumps({'status': 'error', 'code': exc.code, 'detail': exc.detail})

    @staticmethod
    async def _import(args, agent, name, keyring):
        from app.config import settings
        from app.services.remote_tools import request_bytes
        raw = args.get('path') or ''
        path = PurePosixPath(raw)
        if not raw or path.is_absolute() or '..' in path.parts or '\\' in raw or ':' in raw:
            return json.dumps({'status': 'rejected', 'detail': 'Give the key file relative to the sandbox workspace.'})
        if not settings.sandbox_url:
            return json.dumps({'status': 'unconfigured'})
        from app.schemas.llm import ProviderError
        try:
            status, body = await request_bytes('GET', settings.sandbox_url.rstrip('/') + '/file',
                                               params={'path': str(path)}, maximum=64 * 1024)
        except ProviderError:
            return json.dumps({'status': 'unavailable', 'detail': 'The sandbox could not be reached.'})
        if status >= 300:
            return json.dumps({'status': 'unavailable', 'http_status': status})
        key = keyring.adopt(agent, name, body, args.get('comment', ''))
        return json.dumps({'status': 'imported', 'key': key, 'next': (
            f'The backend keeps it now. Delete the sandbox copy (rm {path} and its .pub) so no other '
            'persona can read it; your run_command calls carry the key from here on.')})
