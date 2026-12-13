"""Settings > Protocols endpoints for the retained host protocols (Octavius, Lifeboat)."""
import asyncio

from fastapi import APIRouter, HTTPException, Request

from app.services.lifeboat import scan
from app.services.octavius import OctaviusProtocol, Stage, nightly

router = APIRouter(tags=["protocols"])

RESTORE_UNAVAILABLE = ("Restore from the app is not available on this deployment yet. "
                       "Download the backup and restore it on the host with pg_restore; "
                       "see docs/PROTOCOLS.md.")


@router.get("/admin/octavius")
async def octavius_status():
    return await OctaviusProtocol().status()


@router.post("/admin/octavius/backup")
async def octavius_backup():
    # Called by the owner's button and by n8n's nightly schedule.
    return await OctaviusProtocol().backup(reason="http")


@router.post("/admin/octavius/nightly")
async def octavius_nightly(request: Request):
    """n8n's nightly backup: no message when it verifies; Orion reports a failure to the owner."""
    from app.services.n8n import validate_n8n_secret
    validate_n8n_secret(request)
    return await nightly(OctaviusProtocol(), request.app.state.automation_admissions)


@router.get("/admin/octavius/backups")
async def octavius_backups():
    try:
        return await OctaviusProtocol().backups()
    except Stage as failure:
        raise HTTPException(status_code=503, detail=failure.error) from None


@router.post("/admin/octavius/restore")
async def octavius_restore():
    return {"ok": False, "phase": "failed", "error": RESTORE_UNAVAILABLE}


@router.get("/host/doormat")
async def doormat_status():
    from app.services.doormat import DoormatProtocol
    return await DoormatProtocol().status()


@router.get("/host/doormat/scan")
async def doormat_scan():
    # The n8n watch polls this daily and wakes Orion only when the level changes
    # (the domain stops reaching this server, nears expiry, or a move stalls).
    from app.services.doormat import DoormatProtocol
    return await DoormatProtocol().scan()


@router.get("/host/lifeboat")
async def lifeboat_status():
    return await asyncio.to_thread(scan)


@router.get("/host/lifeboat/scan")
async def lifeboat_scan():
    # The n8n watch polls this and wakes Orion only when the level changes.
    return await asyncio.to_thread(scan)
