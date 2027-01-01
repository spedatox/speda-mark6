"""Owner-authenticated Iacon control surface; n8n remains the sole scheduler."""
import asyncio
import hmac
from uuid import uuid4
from fastapi import APIRouter, Body, HTTPException, Request, Query
from sqlalchemy import select
from app.core.context import AgentContext
from app.models.iacon import IaconWork, IaconFollowup
from app.schemas.iacon import Command, PolicyUpdate, SourceIntake, WorkResolution, FollowupResolution
from app.services.iacon_catalogue import Conflict

router = APIRouter(prefix="/iacon", tags=["iacon"])


def context():
    from app.config import settings
    return AgentContext(user_id=1, session_id=0, request_id=uuid4().hex, triggered_by="n8n",
        trigger_payload={}, output_mode="silent", model="", system_prompt="", conversation_history=[],
        db=None, timezone=settings.owner_timezone, agent_id="orion", task_role="background")


def scheduler(request: Request):
    from app.config import settings
    if not settings.n8n_secret or not hmac.compare_digest(request.headers.get("X-N8N-Secret", ""), settings.n8n_secret):
        raise HTTPException(401, "Invalid scheduler secret")


@router.post("/sources")
async def source(request: Request, body: SourceIntake):
    try:
        return await request.app.state.iacon.intake_source(1, key=body.key, content=body.text)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/work/{job_id}/resolve")
async def resolve_work(request: Request, job_id: str, body: WorkResolution):
    try:
        return await request.app.state.orion.resolve(1, job_id, body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/followups/{identity}/resolve")
async def resolve_followup(request: Request, identity: str, body: FollowupResolution):
    try:
        return await request.app.state.iacon_telegram.resolve(1, identity, body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/records")
async def records(request: Request, kind: str | None = None, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
    return await request.app.state.iacon.list(1, kind=kind, offset=offset, limit=limit)


@router.get("/records/{record_id}")
async def record(request: Request, record_id: str, history: bool = False):
    try:
        return await request.app.state.iacon.get(1, record_id, history=history)
    except KeyError as exc:
        raise HTTPException(404, "Record not found") from exc


@router.post("/records")
async def write(request: Request, body: Command):
    try:
        return await request.app.state.iacon.apply(1, body)
    except ValueError as exc:
        raise HTTPException(409 if isinstance(exc, Conflict) else 422, str(exc)) from exc


@router.get("/maintenance")
async def maintenance_status(request: Request):
    result = await request.app.state.iacon_budget.status(1)
    result["health"] = await request.app.state.orion.maintenance_health(1)
    async with request.app.state.iacon.sessions() as db:
        jobs = (await db.execute(select(IaconWork).where(IaconWork.user_id == 1,
            IaconWork.status != "done").order_by(IaconWork.updated_at.desc()).limit(100))).scalars()
        result["work"] = [{"id": j.id, "kind": j.kind, "status": j.status, "error": j.error,
                           "attempts": j.attempts} for j in jobs]
        items = (await db.execute(select(IaconFollowup).where(IaconFollowup.user_id == 1,
            IaconFollowup.status.notin_(["superseded", "answered"])).order_by(IaconFollowup.due_at).limit(100))).scalars()
        result["followups"] = [{"id": f.id, "state_id": f.state_id, "version": f.state_version,
                                "status": f.status, "due_at": f.due_at} for f in items]
    return result


@router.put("/maintenance")
async def policy(request: Request, body: PolicyUpdate):
    try:
        return await request.app.state.iacon_budget.save(1, body.expected_version, body.policy)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/drain")
async def drain(request: Request):
    scheduler(request)
    ctx = context()
    work = await request.app.state.orion.drain(ctx)
    followup = await request.app.state.iacon_telegram.send_due(ctx)
    return {"maintenance": work, "followup": followup}


@router.post("/reconcile")
async def reconcile(request: Request, days: int = 1):
    """Memory update pass: re-read the day's conversations and bring open items up to date.

    n8n calls this once a day; agents queue the same pass on demand with refresh_memory.
    """
    scheduler(request)
    ctx = context()
    queued = await request.app.state.orion.queue_reconcile(1, ctx.timezone, days=max(1, min(14, days)))
    work = await request.app.state.orion.drain(ctx)
    return {"reconcile": queued, "maintenance": work}


@router.post("/open-items/cleanup")
async def open_items_cleanup(request: Request, apply: bool = False, limit: int = Query(400, ge=1, le=2000),
                             only: list[str] = Query(default=[])):
    """One cleanup pass over open items: keep, refile into memory, or close as bookkeeping.

    A dry run unless apply=true; `only` (repeatable) limits it to the named open items.
    Owner-run on demand; nothing schedules it.
    """
    return await request.app.state.orion.reclassify_open_items(1, context().timezone, apply=apply, limit=limit,
                                                             only=only or None)


@router.post("/repair/plan")
async def repair_plan(request: Request):
    """Judge the whole memory and return what should change. Changes no record."""
    return await request.app.state.orion.repair(1).plan(1, context().timezone)


@router.post("/repair/apply")
async def repair_apply(request: Request, plan: dict = Body(...)):
    """Carry out a plan the owner has read. Records that changed since it was made are skipped."""
    return await request.app.state.orion.repair(1).apply(1, context().timezone, plan)


@router.post("/work/replay")
async def replay(request: Request):
    """Requeue interpretations that were parked or failed to parse, then drain."""
    scheduler(request)
    ctx = context()
    requeued = await request.app.state.orion.replay_failed(1)
    work = await request.app.state.orion.drain(ctx)
    return {"replay": requeued, "maintenance": work}


@router.post("/telegram/update")
async def telegram_update(request: Request):
    # n8n forwards Telegram updates with BOTH API and scheduler credentials.
    scheduler(request)
    if len(await request.body()) > 32768:
        raise HTTPException(413, "Update too large")
    try:
        return await request.app.state.iacon_telegram.receive(context(), await request.json())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/hall-of-records/sync")
async def sync(request: Request, full: bool = False):
    scheduler(request)
    _, policy = await request.app.state.iacon_budget.policy(1)
    if policy.paused:
        return {"status": "paused"}
    try:
        async with asyncio.timeout(policy.run_seconds):
            return await request.app.state.library.indexer.reconcile(full=full)
    except TimeoutError:
        return {"status": "time_limit", "detail": "Committed event cursor retained; resume next run"}


@router.get("/hall-of-records/sources/{citation_id}")
async def citation(request: Request, citation_id: str):
    async with asyncio.timeout(3):
        return await request.app.state.library.citation_source(citation_id)


@router.get("/narratives")
async def narratives(request: Request):
    return await request.app.state.iacon.list_narratives(1)


@router.delete("/records/{record_id}")
async def delete_record(request: Request, record_id: str, retire_sources: bool = True):
    try:
        return await request.app.state.iacon.delete_record(1, record_id, actor="owner", retire_sources=retire_sources)
    except KeyError as exc:
        raise HTTPException(404, "Record not found") from exc


@router.post("/dream")
async def dream(request: Request, force: bool = False, use_llm: bool = True, backfill: bool = False):
    """n8n-scheduled Orion Dreaming consolidation endpoint (n8n remains the sole scheduler)."""
    scheduler(request)
    _, policy = await request.app.state.iacon_budget.policy(1)
    if policy.paused:
        return {"status": "paused"}
    ctx = context()
    try:
        async with asyncio.timeout(max(30, policy.run_seconds)):
            bf = await request.app.state.iacon.backfill_links_and_aliases(1) if backfill else None
            dream_res = await request.app.state.orion.dream(
                1, timezone_name=ctx.timezone, use_llm=use_llm, force=force,
            )
            return {"status": "ok", "dream": dream_res, **({"backfill": bf} if bf else {})}
    except TimeoutError:
        return {"status": "time_limit", "detail": "Incremental dreaming checkpoint preserved; resume next run"}


@router.post("/backfill")
async def backfill(request: Request, use_llm: bool = False):
    """n8n/operator historical backfill: migrate legacy links/aliases and consolidate narratives."""
    scheduler(request)
    _, policy = await request.app.state.iacon_budget.policy(1)
    if policy.paused:
        return {"status": "paused"}
    ctx = context()
    bf = await request.app.state.iacon.backfill_links_and_aliases(1)
    dream_res = await request.app.state.orion.dream(1, timezone_name=ctx.timezone, use_llm=use_llm, force=False)
    return {"status": "ok", "backfill": bf, "dream": dream_res}
