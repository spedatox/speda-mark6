"""SPEDA Go device bridge: phones as durable executors behind suspended tool turns.

Design: docs/architecture/device/BRIDGE_DESIGN.md. OperationWaits owns receipts,
bindings and resumption. This module owns enrollment, request signatures, the
command queue, claims, wake-ups and each enrollment's `DeviceExecutor`.

Claiming is the only path to execution. A command nobody claimed before its
deadline is a definite "did not run"; a claimed command that falls silent past
its lease is an unknown outcome, held for reconciliation and never re-sent.
"""
import asyncio
import base64
import binascii
import hashlib
import logging
import time
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.database import write_session
from app.models.device_bridge import DeviceCommand, DeviceEnrollment
from app.models.operation_wait import ExecutorCursor, OperationBinding
from app.schemas.llm import ProviderError
from app.services.calls import Calls

logger = logging.getLogger(__name__)

EXECUTOR_PREFIX = 'speda-go:'
SIGNATURE_WINDOW = 300.0
# A claimed command may run this long past its deadline before silence means "unknown".
CLAIM_GRACE = 60.0
MAX_POLL_WAIT = 25.0


class BridgeError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def executor_name(enrollment_id):
    return EXECUTOR_PREFIX + enrollment_id


def signing_payload(enrollment_id, method, path, timestamp, body):
    return '\n'.join([enrollment_id, method.upper(), path, str(timestamp), hashlib.sha256(body).hexdigest()]).encode()


def load_public_key(encoded):
    try:
        key = serialization.load_der_public_key(base64.b64decode(encoded, validate=True))
    except (ValueError, binascii.Error, TypeError) as exc:
        raise BridgeError('bad_public_key', 'The public key is not a base64 DER SubjectPublicKeyInfo.') from exc
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise BridgeError('bad_public_key', 'The device key must be an EC P-256 key.')
    return key


def verify_signature(public_key, enrollment_id, method, path, timestamp, body, signature, *, now=None):
    try:
        stamp = float(timestamp)
    except (TypeError, ValueError):
        raise BridgeError('bad_signature', 'Missing or malformed device timestamp.', 401) from None
    if abs((now or time.time()) - stamp) > SIGNATURE_WINDOW:
        raise BridgeError('stale_signature', 'Device clock is outside the accepted window.', 401)
    try:
        raw = base64.b64decode(signature or '', validate=True)
        load_public_key(public_key).verify(raw, signing_payload(enrollment_id, method, path, timestamp, body),
            ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError, binascii.Error, BridgeError):
        raise BridgeError('bad_signature', 'The device signature does not verify.', 401) from None


def call_speech_scope(operation_id):
    """Names one call's recording, so its Telegram copy finds it instead of paying for another."""
    return 'call:' + operation_id


def phone_state(state, reply):
    """waiting, done, declined, unanswered, missed, not_reached, withdrawn, timed_out, unknown or failed."""
    code = reply.get('code')
    if code == 'owner_declined' or reply.get('outcome') == 'declined':
        return 'declined'
    if code == 'not_confirmed':
        return 'unanswered'
    if reply.get('outcome') in {'missed', 'busy'}:
        return 'missed'
    if code in {'not_claimed', 'not_dispatched'}:
        return 'not_reached'
    return {'waiting': 'waiting', 'succeeded': 'done', 'cancelled': 'withdrawn', 'timed_out': 'timed_out',
            'reconciling': 'unknown'}.get(state, 'failed')


class DeviceExecutor:
    """One enrollment's executor. Its operations are queued commands the phone claims."""

    waiting_text = 'Waiting for the phone.'
    pending_text = 'The phone has not reported back yet. The command stays queued and will not run twice.'

    def __init__(self, bridge, enrollment_id):
        self.bridge, self.enrollment_id = bridge, enrollment_id
        self.executor = executor_name(enrollment_id)

    def identity(self, args, context):
        return hashlib.sha256(f'{context.request_id}:{context.tool_call_id}'.encode()).hexdigest()[:32]

    def is_inspection(self, args):
        return False

    def presentation(self, state, reply=None):
        """`phone` names what happened, so each client can say it in the owner's language."""
        return {'phone': phone_state(state, reply or {})}

    async def dispatch(self, args, context):
        return await self.bridge.dispatch(self, args, context)

    async def status(self, binding):
        return await self.bridge.status(self, binding)


class DeviceBridge:
    inline_wait = 6.0
    maintenance_interval = 5.0

    def __init__(self, sessions, waits, *, fcm=None, devices=None):
        self.sessions, self.waits = sessions, waits
        self.executors = {}
        self.manifests = {}          # enrollment_id → (user_id, enabled, capabilities, last_seen)
        self.finished = {}           # (executor, operation_id) → asyncio.Event
        self.queued = {}             # enrollment_id → asyncio.Event
        self.task = None
        self.sending = set()         # in-flight deliveries of unanswered calls
        self._fcm, self._devices = fcm, devices

    # ── lifecycle ────────────────────────────────────────────────────────────

    async def load(self):
        """Register every non-revoked enrollment, and revoked ones that still own live bindings."""
        async with self.sessions() as db:
            rows = list(await db.scalars(select(DeviceEnrollment)))
            live = set(await db.scalars(select(OperationBinding.executor).where(
                OperationBinding.executor.like(EXECUTOR_PREFIX + '%'),
                OperationBinding.state.in_(['prepared', 'accepted', 'running']))))
        for row in rows:
            if not row.revoked or executor_name(row.id) in live:
                self._register(row)

    def _register(self, row):
        executor = self.executors.get(row.id) or DeviceExecutor(self, row.id)
        self.executors[row.id] = executor
        self.waits.register(executor)
        self._cache(row)
        return executor

    def _cache(self, row):
        self.manifests[row.id] = (row.user_id, bool(row.enabled and not row.revoked),
            dict((row.manifest or {}).get('capabilities') or {}), row.last_seen)

    def start(self):
        self.task = asyncio.create_task(self._maintain())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _maintain(self):
        # Device completions arrive over HTTP, so expiry, lapsed claims and
        # ready continuations need their own heartbeat when no host broker runs.
        while True:
            try:
                await self.waits.reconcile_waiting()
                await self.waits.drain()
            except Exception:  # noqa: BLE001 — the loop must outlive one bad row
                logger.warning('device_bridge_maintenance_failed', exc_info=True)
            await asyncio.sleep(self.maintenance_interval)

    # ── what agents may be offered ──────────────────────────────────────────

    def capable(self, user_id, capability):
        """Enabled enrollments whose latest manifest grants `capability`, most recently seen first."""
        found = [(seen, eid) for eid, (owner, enabled, caps, seen) in self.manifests.items()
                 if owner == user_id and enabled and (caps.get(capability) or {}).get('granted') is True]
        return [eid for _, eid in sorted(found, reverse=True)]

    # ── enrollment (owner API key; phone proves key possession) ─────────────

    async def enroll(self, user_id, body, raw, timestamp, signature):
        key = body.get('public_key') or ''
        load_public_key(key)
        # The phone signs the enrollment with the key it registers, against the id it proposes.
        proposed = body.get('enrollment_id') or ''
        if not (isinstance(proposed, str) and len(proposed) == 32 and all(c in '0123456789abcdef' for c in proposed)):
            raise BridgeError('bad_enrollment', 'enrollment_id must be 32 lowercase hex characters.')
        verify_signature(key, proposed, 'POST', '/device-bridge/enroll', timestamp, raw, signature)
        enrollment_id = proposed
        device_id = str(body.get('device_id') or '')[:64]
        if not device_id:
            raise BridgeError('bad_enrollment', 'device_id is required.')
        async with write_session(self.sessions) as db:
            if await db.get(DeviceEnrollment, enrollment_id) is not None:
                raise BridgeError('enrollment_exists', 'This enrollment id is already registered.', 409)
            row = DeviceEnrollment(id=enrollment_id, user_id=user_id, device_id=device_id,
                label=str(body.get('label') or '')[:120], public_key=key,
                app_version=str(body.get('app_version') or '')[:64])
            db.add(row)
        self._register(row)
        return self.describe(row)

    async def set_enabled(self, user_id, enrollment_id, enabled):
        async with write_session(self.sessions) as db:
            row = await self._owned(db, user_id, enrollment_id)
            if row.revoked:
                raise BridgeError('revoked', 'This enrollment was revoked; enroll the phone again.', 409)
            if enabled and not await self._push_identity(db, row.device_id):
                raise BridgeError('push_required',
                    'This phone has no push registration. The bridge needs push to reach the phone in seconds; '
                    'open SPEDA Go with push enabled, then try again.', 409)
            row.enabled = bool(enabled)
            self._cache(row)
            return self.describe(row)

    async def revoke(self, user_id, enrollment_id):
        async with write_session(self.sessions) as db:
            row = await self._owned(db, user_id, enrollment_id)
            row.enabled, row.revoked = False, True
            self._cache(row)
            return self.describe(row)

    async def enrollments(self, user_id):
        async with self.sessions() as db:
            rows = list(await db.scalars(select(DeviceEnrollment).where(
                DeviceEnrollment.user_id == user_id).order_by(DeviceEnrollment.enrolled_at.desc())))
            out = []
            for row in rows:
                item = self.describe(row)
                item['push'] = await self._push_identity(db, row.device_id)
                # A command whose outcome is held is `unknown`: the owner has to look at the phone.
                item['open_commands'] = [
                    {'operation_id': c.operation_id, 'tool': c.tool,
                     'status': 'unknown' if state == 'reconciling' else c.status}
                    for c, state in await db.execute(select(DeviceCommand, OperationBinding.state).outerjoin(
                        OperationBinding, (OperationBinding.executor == DeviceCommand.executor)
                        & (OperationBinding.operation_id == DeviceCommand.operation_id)).where(
                        DeviceCommand.enrollment_id == row.id,
                        DeviceCommand.status.in_(['queued', 'claimed'])).order_by(DeviceCommand.id))]
                out.append(item)
            return out

    async def resolve(self, user_id, enrollment_id, operation_id):
        """The owner has checked the phone, so stop listing an unknown command.

        This acknowledges; it does not claim an outcome, resume the held turn or re-send anything.
        """
        async with write_session(self.sessions) as db:
            row = await self._owned(db, user_id, enrollment_id)
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == executor_name(row.id),
                DeviceCommand.operation_id == operation_id).with_for_update())).one_or_none()
            if command is None:
                raise BridgeError('not_found', 'No such command for this device.', 404)
            state = await db.scalar(select(OperationBinding.state).where(
                OperationBinding.executor == command.executor,
                OperationBinding.operation_id == operation_id))
            if command.status == 'resolved':
                return {'operation_id': operation_id, 'status': 'resolved'}
            if command.status != 'claimed' or state != 'reconciling':
                raise BridgeError('not_unknown', 'Only a command with an unknown outcome can be marked checked.', 409)
            command.status = 'resolved'
            return {'operation_id': operation_id, 'status': 'resolved'}

    @staticmethod
    def describe(row):
        return {'id': row.id, 'device_id': row.device_id, 'label': row.label, 'enabled': row.enabled,
                'revoked': row.revoked, 'manifest_version': row.manifest_version,
                'capabilities': (row.manifest or {}).get('capabilities') or {}, 'app_version': row.app_version,
                'last_seen': row.last_seen.isoformat() if row.last_seen else None}

    async def _owned(self, db, user_id, enrollment_id):
        row = await db.get(DeviceEnrollment, enrollment_id)
        if row is None or row.user_id != user_id:
            raise BridgeError('not_found', 'No such device enrollment.', 404)
        return row

    async def _push_identity(self, db, device_id):
        from app.models.academic import Device
        device = (await db.scalars(select(Device).where(Device.device_id == device_id,
            Device.active.is_(True)))).one_or_none()
        return bool(device and (device.fid or device.token))

    # ── signed phone requests ───────────────────────────────────────────────

    async def authenticate(self, enrollment_id, method, path, timestamp, body, signature):
        """Verify a signed request and return the live enrollment. Revoked keys never authenticate."""
        async with write_session(self.sessions) as db:
            row = await db.get(DeviceEnrollment, enrollment_id or '')
            if row is None or row.revoked:
                raise BridgeError('unknown_device', 'Unknown or revoked device enrollment.', 401)
            verify_signature(row.public_key, row.id, method, path, timestamp, body, signature)
            row.last_seen = datetime.utcnow()
            self._cache(row)
            return row

    async def set_manifest(self, row, body):
        version, capabilities = body.get('manifest_version'), body.get('capabilities')
        if not isinstance(version, int) or not isinstance(capabilities, dict):
            raise BridgeError('bad_manifest', 'manifest_version (int) and capabilities (object) are required.')
        async with write_session(self.sessions) as db:
            current = await db.get(DeviceEnrollment, row.id)
            if version <= current.manifest_version:
                return self.describe(current)
            current.manifest = {'capabilities': capabilities}
            current.manifest_version = version
            if body.get('app_version'):
                current.app_version = str(body['app_version'])[:64]
            self._cache(current)
            return self.describe(current)

    async def pending(self, row, wait=0.0):
        """Queued commands for this phone; optionally long-poll until one is queued."""
        signal = self.queued.setdefault(row.id, asyncio.Event())
        # Cleared before reading, so a command queued after the read still wakes this poll.
        signal.clear()
        commands = await self._queued(row.id)
        if commands or wait <= 0:
            return commands
        try:
            async with asyncio.timeout(min(wait, MAX_POLL_WAIT)):
                await signal.wait()
        except TimeoutError:
            return []
        return await self._queued(row.id)

    async def _queued(self, enrollment_id):
        now = time.time()
        async with self.sessions() as db:
            rows = await db.scalars(select(DeviceCommand).where(DeviceCommand.enrollment_id == enrollment_id,
                DeviceCommand.status == 'queued', DeviceCommand.deadline > now).order_by(DeviceCommand.id))
            return [{'operation_id': c.operation_id, 'tool': c.tool, 'deadline': c.deadline} for c in rows]

    async def claim(self, row, operation_id):
        """Atomically take a queued command. Only a successful claim may lead to execution."""
        now = time.time()
        async with write_session(self.sessions) as db:
            enrollment = await db.get(DeviceEnrollment, row.id)
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == executor_name(row.id),
                DeviceCommand.operation_id == operation_id).with_for_update())).one_or_none()
            if command is None:
                raise BridgeError('not_found', 'No such command for this device.', 404)
            if not enrollment.enabled:
                raise BridgeError('bridge_disabled', 'The owner has disabled the bridge on this phone.', 409)
            if command.status != 'queued':
                raise BridgeError('not_claimable', f'Command is {command.status}.', 409)
            binding = (await db.scalars(select(OperationBinding).where(
                OperationBinding.executor == command.executor,
                OperationBinding.operation_id == command.operation_id))).one_or_none()
            if command.deadline <= now or binding is None or binding.state not in {'prepared', 'running'}:
                raise BridgeError('not_claimable', 'Command expired or was withdrawn.', 409)
            command.status, command.claimed_at = 'claimed', datetime.utcnow()
            command.lease_until = command.deadline + CLAIM_GRACE
            return {'operation_id': command.operation_id, 'fingerprint': command.fingerprint,
                    'executor': command.executor, 'tool': command.tool, 'arguments': command.arguments,
                    'deadline': command.deadline, 'lease_until': command.lease_until}

    async def complete(self, row, event):
        """Accept a signed completion envelope through the shared inbox."""
        if event.get('executor') != executor_name(row.id):
            raise BridgeError('wrong_executor', 'The envelope names a different executor.', 403)
        try:
            sequence = await self.waits.accept(event)
        except ValueError as exc:
            raise BridgeError('rejected_event', str(exc), 409) from None
        async with write_session(self.sessions) as db:
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == event['executor'],
                DeviceCommand.operation_id == event.get('operation_id')))).one_or_none()
            if command is not None and command.status in {'queued', 'claimed'}:
                command.status = 'finished'
            # Saved before the phone's report is acknowledged, so a crash here is repaired by its resend.
            unanswered = await self._leave_message(db, command, event.get('result') or {})
            if command is not None and command.tool == 'device_call':
                await Calls.settle(db, command.operation_id, event.get('result') or {'status': 'failed'})
        if unanswered:
            self._deliver(row.user_id)
        signal = self.finished.get((event['executor'], event.get('operation_id')))
        if signal:
            signal.set()
        return {'ack': sequence}

    async def recording(self, row, operation_id):
        """The spoken message of a call this phone has claimed."""
        async with self.sessions() as db:
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == executor_name(row.id),
                DeviceCommand.operation_id == operation_id))).one_or_none()
        if command is None or command.tool != 'device_call' or command.status != 'claimed':
            raise BridgeError('not_found', 'No recording for this command.', 404)
        folder = Path(self.waits.c.voice.config.temp_outputs_dir).resolve()
        path = (folder / str(command.arguments.get('clip') or '')).resolve()
        if path.parent != folder or path.suffix != '.mp3' or not path.is_file():
            raise BridgeError('recording_missing', 'The recording is no longer available.', 404)
        return path

    async def _leave_message(self, db, command, result):
        """Queue an unanswered call's recording for Telegram. Idempotent per call; True when one is due."""
        deliveries = getattr(getattr(self.waits, 'c', None), 'deliveries', None)
        if deliveries is None or command is None or command.tool != 'device_call' or result.get('outcome') == 'answered':
            return False
        a = command.arguments
        return await deliveries.enqueue_missed_call(db, command.user_id, a['agent'], command.operation_id,
            caller=a['caller'], text=a['message'], locale=a.get('locale'),
            speech_scope=None if a.get('asks_verdict') else call_speech_scope(command.operation_id))

    def _deliver(self, user_id):
        # Best effort now; n8n drains whatever is still pending.
        task = asyncio.create_task(self.waits.c.deliveries.drain(user_id))
        self.sending.add(task)
        task.add_done_callback(self._delivered)

    def _delivered(self, task):
        self.sending.discard(task)
        if not task.cancelled() and task.exception():
            logger.warning('missed_call_delivery_failed', exc_info=task.exception())

    async def cursor(self, row):
        async with self.sessions() as db:
            cursor = await db.get(ExecutorCursor, executor_name(row.id))
            return {'executor': executor_name(row.id), 'sequence': cursor.sequence if cursor else 0}

    # ── executor callbacks ──────────────────────────────────────────────────

    async def dispatch(self, executor, args, context):
        tool, arguments = args.get('tool'), args.get('arguments') or {}
        identity = executor.identity(args, context)
        timeout = float(args.get('timeout') or 60)
        key = (executor.executor, identity)
        self.finished[key] = signal = asyncio.Event()
        try:
            async with write_session(self.sessions) as db:
                enrollment = await db.get(DeviceEnrollment, executor.enrollment_id)
                if enrollment is None or not enrollment.enabled or enrollment.revoked:
                    if tool == 'device_call':
                        await Calls.settle(db, identity, {'status': 'denied'})
                    return {'status': 'denied', 'code': 'bridge_disabled',
                            'message': 'The device bridge is off for this phone.'}
                binding = (await db.scalars(select(OperationBinding).where(
                    OperationBinding.executor == executor.executor,
                    OperationBinding.operation_id == identity))).one()
                if (await db.scalars(select(DeviceCommand.id).where(DeviceCommand.executor == executor.executor,
                        DeviceCommand.operation_id == identity))).first() is None:
                    db.add(DeviceCommand(executor=executor.executor, operation_id=identity,
                        enrollment_id=enrollment.id, user_id=enrollment.user_id, tool=tool, arguments=arguments,
                        fingerprint=binding.fingerprint, deadline=binding.deadline or time.time() + timeout))
                device_id = enrollment.device_id
            self.queued.setdefault(executor.enrollment_id, asyncio.Event()).set()
            woke, detail = await self.wake(device_id, timeout)
            if not woke:
                await self._record_wake(executor.executor, identity, detail, context)
            try:
                async with asyncio.timeout(self.inline_wait):
                    await signal.wait()
            except TimeoutError:
                pass
            return {'status': 'accepted'}
        finally:
            self.finished.pop(key, None)

    async def wake(self, device_id, ttl):
        """Data-only FCM wake with no command content. Never raises."""
        try:
            if self._devices is None:
                from app.services import academic as devices
            else:
                devices = self._devices
            fcm = self._fcm
            if fcm is None:
                from app.services import fcm
            async with self.sessions() as db:
                device = next((d for d in await devices.active_devices(db, platform='phone')
                               if d.device_id == device_id), None)
            if device is None:
                return False, 'no push registration for this phone'
            return await fcm.send_data_message(fid=device.fid, data={'type': 'device_command_ready'},
                priority='high', ttl_seconds=max(30, int(ttl)), token=device.token)
        except Exception as exc:  # noqa: BLE001 — a dead push channel must not fail the turn
            logger.warning('device_wake_failed', extra={'error': str(exc)[:200]})
            return False, f'{type(exc).__name__}: {str(exc)[:120]}'

    async def _record_wake(self, executor, identity, detail, context):
        async with write_session(self.sessions) as db:
            command = (await db.scalars(select(DeviceCommand).where(DeviceCommand.executor == executor,
                DeviceCommand.operation_id == identity))).one_or_none()
            if command is not None:
                command.wake = f'failed: {detail}'[:160]
            coordinator = getattr(self.waits, 'c', None)
            if coordinator is None or not (context.room_id and context.run_id and context.step_id):
                return
            from app.models.coordination import AgentStep
            step = await db.get(AgentStep, context.step_id)
            room = await coordinator.owned_room(db, context.user_id, context.room_id, lock=True)
            await coordinator.event(db, room, 'progress', context.agent_id,
                {'text': f'Push to the phone failed ({detail[:120]}). The command stays queued until the phone checks in or its deadline passes.',
                 'mode': step.mode if step else 'respond', 'phone': 'push_failed'}, context.run_id, context.step_id)

    async def status(self, executor, binding):
        """Saved state for reconciliation. Never re-sends; only settles what is certain."""
        from app.models.coordination import CoordinationRun
        now, unanswered = time.time(), False
        async with write_session(self.sessions) as db:
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == executor.executor,
                DeviceCommand.operation_id == binding.operation_id).with_for_update())).one_or_none()
            lapsed = command is not None and (command.status == 'queued' and now > command.deadline
                                              or command.status == 'claimed' and now > command.lease_until)
            if lapsed:
                run = await db.get(CoordinationRun, binding.run_id)
                if run is None or not run.cancelled:
                    unanswered = await self._leave_message(db, command, {})
                if command.tool == 'device_call':
                    await Calls.settle(db, command.operation_id, None,
                        silent='unknown' if command.status == 'claimed' else 'not_reached')
        if unanswered:
            self._deliver(binding.user_id)
        async with write_session(self.sessions) as db:
            command = (await db.scalars(select(DeviceCommand).where(
                DeviceCommand.executor == executor.executor,
                DeviceCommand.operation_id == binding.operation_id).with_for_update())).one_or_none()
            if command is None:
                # Never queued, so never claimable: definite once the deadline passes.
                if binding.deadline and now > binding.deadline:
                    return {'status': 'cancelled', 'code': 'not_dispatched'}
                return {'status': 'accepted'}
            if command.status == 'queued':
                run = await db.get(CoordinationRun, binding.run_id)
                if run is not None and run.cancelled:
                    command.status = 'withdrawn'
                    if command.tool == 'device_call':
                        await Calls.settle(db, command.operation_id, {'status': 'cancelled'})
                    return {'status': 'cancelled', 'code': 'withdrawn'}
                if now > command.deadline:
                    command.status = 'expired'
                    return {'status': 'cancelled', 'code': 'not_claimed',
                            'message': 'The phone did not pick up the command before its deadline. Nothing ran.'}
                return {'status': 'accepted'}
            if command.status == 'claimed' and now > command.lease_until:
                return {'status': 'unknown', 'code': 'claim_lapsed',
                        'message': 'The phone took the command but did not report back. It may or may not have run.'}
            return {'status': 'accepted'}

    def executor(self, enrollment_id):
        executor = self.executors.get(enrollment_id)
        if executor is None:
            raise ProviderError('device_unavailable', 'That phone is not enrolled in the device bridge')
        return executor
