"""SPEDA Go device bridge HTTP surface. Design: docs/architecture/device/BRIDGE_DESIGN.md.

Every route sits behind X-API-Key (APIKeyMiddleware). Phone routes additionally
carry a Keystore signature over enrollment, method, path, timestamp and body:
X-Device-Enrollment, X-Device-Timestamp, X-Device-Signature (base64 DER ECDSA
P-256/SHA-256). A leaked API key alone cannot claim commands or report results.
Owner routes (list, enable, revoke) serve both Heartbreaker and SPEDA Go settings.
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from app.services.device_bridge import BridgeError

router = APIRouter(prefix='/device-bridge', tags=['device-bridge'])
OWNER = 1
MAX_BODY = 256 * 1024


def _bridge(request):
    bridge = getattr(request.app.state, 'device_bridge', None)
    if bridge is None:
        raise BridgeError('unavailable', 'The device bridge is not running.', 503)
    return bridge


async def _body(request):
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise BridgeError('too_large', 'Request body exceeds 256 KiB.', 413)
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        raise BridgeError('bad_json', 'Body is not JSON.') from None
    if not isinstance(parsed, dict):
        raise BridgeError('bad_json', 'Body must be a JSON object.')
    return raw, parsed


async def _device(request, raw=b''):
    h = request.headers
    return await _bridge(request).authenticate(h.get('X-Device-Enrollment'), request.method, request.url.path,
        h.get('X-Device-Timestamp'), raw, h.get('X-Device-Signature'))


def _fail(exc):
    return JSONResponse(status_code=exc.status, content={'code': exc.code, 'detail': exc.message})


# ── owner ────────────────────────────────────────────────────────────────────

@router.get('/enrollments')
async def list_enrollments(request: Request):
    try:
        return {'enrollments': await _bridge(request).enrollments(OWNER)}
    except BridgeError as exc:
        return _fail(exc)


@router.post('/enrollments/{enrollment_id}/enabled')
async def set_enabled(enrollment_id: str, request: Request):
    try:
        _, body = await _body(request)
        if not isinstance(body.get('enabled'), bool):
            raise BridgeError('bad_request', 'enabled (bool) is required.')
        return await _bridge(request).set_enabled(OWNER, enrollment_id, body['enabled'])
    except BridgeError as exc:
        return _fail(exc)


@router.delete('/enrollments/{enrollment_id}')
async def revoke(enrollment_id: str, request: Request):
    try:
        return await _bridge(request).revoke(OWNER, enrollment_id)
    except BridgeError as exc:
        return _fail(exc)


@router.post('/enrollments/{enrollment_id}/commands/{operation_id}/resolve')
async def resolve(enrollment_id: str, operation_id: str, request: Request):
    """The owner checked the phone for a command whose outcome is unknown."""
    try:
        return await _bridge(request).resolve(OWNER, enrollment_id, operation_id)
    except BridgeError as exc:
        return _fail(exc)


# ── phone ────────────────────────────────────────────────────────────────────

@router.post('/enroll')
async def enroll(request: Request):
    """Register a new Keystore key, signed by that key. Starts disabled until the owner enables it."""
    try:
        raw, body = await _body(request)
        h = request.headers
        return await _bridge(request).enroll(OWNER, body, raw, h.get('X-Device-Timestamp'), h.get('X-Device-Signature'))
    except BridgeError as exc:
        return _fail(exc)


@router.put('/manifest')
async def manifest(request: Request):
    try:
        raw, body = await _body(request)
        row = await _device(request, raw)
        return await _bridge(request).set_manifest(row, body)
    except BridgeError as exc:
        return _fail(exc)


@router.get('/state')
async def state(request: Request):
    """The server's acknowledged completion sequence, so the phone can resume its own."""
    try:
        row = await _device(request)
        bridge = _bridge(request)
        return {**await bridge.cursor(row), 'enrollment': bridge.describe(row)}
    except BridgeError as exc:
        return _fail(exc)


@router.get('/commands')
async def commands(request: Request, wait: float = 0):
    """Queued commands; `wait` long-polls up to 25 s while the app is in the foreground."""
    try:
        row = await _device(request)
        return {'commands': await _bridge(request).pending(row, wait)}
    except BridgeError as exc:
        return _fail(exc)


@router.get('/commands/{operation_id}/recording')
async def recording(operation_id: str, request: Request):
    """What the agent says on a call this phone has claimed."""
    try:
        row = await _device(request)
        path = await _bridge(request).recording(row, operation_id)
        return FileResponse(path, media_type='audio/mpeg', headers={'Cache-Control': 'no-store'})
    except BridgeError as exc:
        return _fail(exc)


@router.post('/commands/{operation_id}/claim')
async def claim(operation_id: str, request: Request):
    try:
        raw, _ = await _body(request)
        row = await _device(request, raw)
        return await _bridge(request).claim(row, operation_id)
    except BridgeError as exc:
        return _fail(exc)


@router.post('/events')
async def events(request: Request):
    try:
        raw, body = await _body(request)
        row = await _device(request, raw)
        return await _bridge(request).complete(row, body)
    except BridgeError as exc:
        return _fail(exc)
