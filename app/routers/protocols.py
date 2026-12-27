"""Settings > Protocols endpoints: Octavius, Lifeboat, Doormat and Skyfall, plus n8n's watches."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.schemas.skyfall import (SkyfallAbortRequest, SkyfallArm, SkyfallFireRequest, SkyfallProject,
                                 SkyfallProjectWrite, SkyfallResult)
from app.schemas.trigger import SparkStorageReport
from app.services import lifeboat, skyfall
from app.services.n8n import validate_n8n_secret
from app.services.octavius import OctaviusProtocol, Stage, nightly

router = APIRouter(tags=["protocols"])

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
    validate_n8n_secret(request)
    return await nightly(OctaviusProtocol(), request.app.state.automation_admissions)


@router.get("/admin/octavius/backups")
async def octavius_backups():
    try:
        return await OctaviusProtocol().backups()
    except Stage as failure:
        raise HTTPException(status_code=503, detail=failure.error) from None


class RestoreRequest(BaseModel):
    file_id: str = Field(min_length=1, max_length=200)
    job_id: str = Field(pattern=r"^[a-f0-9]{32}$")


@router.post("/admin/octavius/restore")
async def octavius_restore(body: RestoreRequest, request: Request):
    return await request.app.state.octavius_restore.start(body.file_id, body.job_id)


@router.get("/admin/octavius/restore")
async def octavius_restore_status(request: Request, job_id: str = ""):
    """One job's progress, or the latest job's when no ID is given."""
    return await request.app.state.octavius_restore.status(job_id)


@router.get("/host/doormat")
async def doormat_status():
    from app.services.doormat import DoormatProtocol
    return await DoormatProtocol().status()


@router.get("/host/doormat/scan")
async def doormat_scan():
    from app.services.doormat import DoormatProtocol
    return await DoormatProtocol().scan()


@router.post("/host/doormat/watch")
async def doormat_watch(request: Request):
    """n8n's domain watch. It wakes Orion only when something changed."""
    validate_n8n_secret(request)
    return await request.app.state.host_watch.doormat()


@router.get("/host/lifeboat")
async def lifeboat_status():
    return await lifeboat.assess()


@router.get("/host/lifeboat/scan")
async def lifeboat_scan():
    return await lifeboat.read()


@router.post("/host/lifeboat/watch")
async def lifeboat_watch(request: Request):
    """n8n's resource watch. Clears garbage first when the disk is critical, then wakes Orion."""
    validate_n8n_secret(request)
    return await request.app.state.host_watch.lifeboat()


@router.post("/host/spark/storage")
async def spark_storage(body: SparkStorageReport, request: Request):
    """Orion Spark's hand-over from the host: Orion clears obsolete images and speaks to the owner."""
    return await request.app.state.host_watch.storage(body.free_percent, body.target_percent, body.actions)


# Skyfall. Projects are written only here, by the owner: there is no tool that reaches these.

@router.get("/protocols/skyfall/projects", response_model=list[SkyfallProject])
async def skyfall_projects():
    return skyfall.listing()


@router.put("/protocols/skyfall/projects", response_model=SkyfallProject)
async def skyfall_save(body: SkyfallProjectWrite):
    saved, reason = skyfall.save(body.model_dump())
    if reason:
        raise HTTPException(400, reason)
    return saved


@router.delete("/protocols/skyfall/projects/{project_id}")
async def skyfall_delete(project_id: str):
    return {"deleted": skyfall.remove(project_id)}


@router.post("/protocols/skyfall/arm/{project_id}", response_model=SkyfallArm)
async def skyfall_arm(project_id: str):
    """Open a countdown. Sends nothing."""
    armed = skyfall.arm(project_id)
    if armed is None:
        raise HTTPException(404, "No such Skyfall project.")
    return armed


@router.post("/protocols/skyfall/fire", response_model=SkyfallResult)
async def skyfall_fire(body: SkyfallFireRequest):
    """The countdown ended. A bad answer from the endpoint is still 200: it went out. 409 means nothing did."""
    try:
        return await skyfall.fire(body.project_id)
    except skyfall.NotFired as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/protocols/skyfall/abort")
async def skyfall_abort(body: SkyfallAbortRequest):
    return skyfall.abort(body.project_id, body.remaining_seconds)
