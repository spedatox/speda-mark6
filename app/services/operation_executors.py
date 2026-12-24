"""External executors behind suspended tool turns.

`OperationWaits` owns receipts, bindings, waiters, continuations and the
completion inbox for every executor. An executor only knows how to dispatch an
operation, how to read an operation's saved state for reconciliation, and how
its completion events arrive. Executor identity is the `executor` string
stored on `OperationBinding`, `ExecutorInbox` and `ExecutorCursor`.
"""
import asyncio
import json
import logging
from typing import Protocol

from sqlalchemy.exc import SQLAlchemyError


class OperationExecutor(Protocol):
    executor: str
    waiting_text: str
    pending_text: str

    def identity(self, args, context) -> str: ...
    def is_inspection(self, args) -> bool: ...
    async def dispatch(self, args, context) -> dict: ...
    async def status(self, binding) -> dict: ...
    def presentation(self, state, reply=None) -> dict: ...   # extra payload for the clients' waiting display


class HostExecutor:
    """Orion's root host broker, reached over the mounted Unix sockets."""

    executor = 'orion-host-v1'
    waiting_text = 'The next server check is running.'
    pending_text = 'The server command is still pending. I’m checking its saved receipt so it can continue without running twice.'

    @property
    def configured(self):
        # The directory mount is the configuration boundary. A configured
        # broker may temporarily lose either socket and still needs recovery;
        # an isolated schema rehearsal has no host integration at all.
        from pathlib import Path
        from app.services.host_operations import SOCKET_PATH
        return Path(SOCKET_PATH).parent.is_dir()

    def identity(self, args, context):
        from app.services.host_operations import operation_identity
        return operation_identity(args, context)

    def is_inspection(self, args):
        return args.get('action') == 'operation_status'

    def presentation(self, state, reply=None):
        return {}

    async def dispatch(self, args, context):
        # Resolved at call time: tests and the broker client replace it in place.
        from app.services import host_operations
        return await host_operations.host_operation(args, context)

    async def status(self, binding):
        from app.core.context import AgentContext
        context = AgentContext(user_id=binding.user_id, session_id=0, request_id=binding.step_id,
            triggered_by='agent', trigger_payload={}, output_mode='silent', model='', system_prompt='',
            conversation_history=[], db=None, agent_id='orion')
        try:
            async with asyncio.timeout(4):
                return await self.dispatch({'action':'operation_status', 'operation_id':binding.operation_id}, context)
        except (TimeoutError, OSError):
            return {'status':'unavailable'}

    async def listen(self, waits):
        """Stream completions from the host broker, acknowledging each sequence."""
        from app.services.host_operations import EVENT_SOCKET_PATH
        from app.models.operation_wait import ExecutorCursor
        while True:
            writer = None
            try:
                await waits.reconcile_waiting()
                await waits.drain()
                async with waits.sessions() as db:
                    cursor = await db.get(ExecutorCursor, self.executor)
                    after = cursor.sequence if cursor else 0
                reader, writer = await asyncio.open_unix_connection(EVENT_SOCKET_PATH, limit=512*1024)
                writer.write(json.dumps({'schema_version':1, 'after':after}).encode()+b'\n')
                await writer.drain()
                while True:
                    async with asyncio.timeout(5):
                        line = await reader.readline()
                    if not line:
                        break
                    event = json.loads(line)
                    if event.get('type') != 'heartbeat':
                        sequence = await waits.accept(event)
                        writer.write(json.dumps({'ack':sequence}).encode()+b'\n')
                        await writer.drain()
                    await waits.drain()
                    await waits.reconcile_waiting()
            except (OSError, TimeoutError, ValueError, NotImplementedError, SQLAlchemyError):
                logging.getLogger('app.services.operation_waits').debug('operation_event_transport_retry', exc_info=True)
                await asyncio.sleep(1)
            finally:
                if writer:
                    writer.close()
