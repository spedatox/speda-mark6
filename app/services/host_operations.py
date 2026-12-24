"""Client for the root-owned Orion maintenance socket mounted into the backend."""

import asyncio
import hashlib
import json
from pathlib import Path

EVENT_SOCKET_PATH = "/run/speda-orion-ops/events.sock"

SOCKET_PATH = "/run/speda-orion-ops/broker.sock"


def operation_identity(args, context):
    return args.get("operation_id") if args["action"] == "operation_status" else hashlib.sha256(
        f"{context.request_id}:{context.tool_call_id}".encode()).hexdigest()[:32]


async def host_operation(args, context):
    operation_id = operation_identity(args, context)
    return {**await broker_request({**args, "operation_id": operation_id}), "operation_id": operation_id}


async def completed_operation(args, operation_id, *, seconds=50):
    """Run one owner- or watch-requested host action and wait for its saved result.

    Returns the last known reply if it is still running at the deadline. The identity makes a
    repeated call read the same receipt instead of running the action twice.
    """
    reply = await broker_request({**args, "operation_id": operation_id})
    deadline = asyncio.get_running_loop().time() + seconds
    while (reply.get("status") in {"started", "scheduled", "running"}
           and asyncio.get_running_loop().time() < deadline):
        await asyncio.sleep(1)
        reply = await broker_request({"action": "operation_status", "operation_id": operation_id})
    return {**reply, "operation_id": operation_id}


async def broker_request(request):
    """One exchange with the root broker over its local socket."""
    payload = json.dumps(request, ensure_ascii=False).encode() + b"\n"
    if len(payload) > 128 * 1024:
        return {"status": "denied", "reason": "Host request exceeds 128 KiB."}
    connect = getattr(asyncio, "open_unix_connection", None)
    if connect is None:
        return {"status": "unavailable", "missing": True, "reason": "Host maintenance requires the server broker."}
    try:
        async with asyncio.timeout(2):
            reader, writer = await connect(SOCKET_PATH, limit=128 * 1024)
    except (OSError, TimeoutError, NotImplementedError):
        # No directory means no broker was ever installed here; otherwise it is down for the moment.
        return {"status": "unavailable", "reason": "The host maintenance broker is unavailable.",
                **({} if Path(SOCKET_PATH).parent.is_dir() else {"missing": True})}
    try:
        async with asyncio.timeout(58):
            writer.write(payload)
            await writer.drain()
            reply = json.loads(await reader.readline())
            if not isinstance(reply, dict):
                raise ValueError("Invalid host operation response")
    except (OSError, TimeoutError, ValueError):
        reply = {"status": "unknown", "reason": "Check the receipt before repeating this operation."}
    finally:
        writer.close()
    return {**reply, "source": "host"}
