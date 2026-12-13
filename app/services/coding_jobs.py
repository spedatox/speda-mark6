"""Optimus's office: a persistent folder per repository, and coding jobs that work in it from any chat.

Every repository Optimus works on has a desk in the office: one folder under
`<project state>/office/<owner>/<name>` that stays between jobs, so installed
dependencies, build caches and unfinished work are where he left them. The
desk also keeps what the project is and how to set it up and check it; that
index is in his prompt in every chat, so no project has to be selected.

A job is one goal on one repository. Each round of it runs an Autobot in a Cell
on the desk folder, in a run of its own: it is not bound to the chat that asked
for it, so a round can build for an hour and Optimus is told when it ends.

When a round finishes, the backend commits the folder on top of the job's line
inside the trusted mirror. Git never runs inside a folder the worker controlled.
On someone else's repository it fast-forwards `optimus/<slug>-<id>` and opens or
updates one pull request. On Optimus's own repositories (his organization) he
publishes straight to the default branch: those are his. It never forces.
"""
import asyncio
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from app.database import write_session
from app.models.coding_job import CodingJob
from app.models.coordination import CellReceipt, CoordinationRun, Project, ProjectTask
from app.models.office import OfficeProject, OfficeRound
from app.services.coordination_budget import CoordinationError, digest
from app.services.github_access import GitHubAccessError

log = logging.getLogger(__name__)
_EXCLUDED_DIRS = {".git", ".forge", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}
TERMINAL = {"succeeded", "failed", "cancelled"}
ACTIVE = {"queued", "working", "publishing"}
_POLICY_KEYS = ("revision", "document", "model", "thinking", "output_tokens", "shared_call_cap_exempt")


def included(path):
    """The paths that belong to the repository; everything else in the folder stays local."""
    parts = path.split("/")
    name = parts[-1]
    if any(part in _EXCLUDED_DIRS for part in parts):
        return False
    return not (name == ".env" or (name.startswith(".env.") and name != ".env.example"))


def slug(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    value = "-".join(words)[:40].strip("-")
    return value or "change"


def carry(old, new):
    """Move what is not part of the repository (dependencies, caches, local env files) from old into new.

    Links are never followed and never carried; a path the new tree already has is left as the tree has it.
    """
    old, new = Path(old), Path(new)
    for directory, folders, names in os.walk(old, followlinks=False):
        relative = Path(directory).relative_to(old)
        keep = []
        for name in folders:
            source = Path(directory) / name
            path = (relative / name).as_posix()
            if source.is_symlink():
                continue
            if name in _EXCLUDED_DIRS:
                destination = new / path
                if not destination.exists() and not destination.is_symlink():
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        source.rename(destination)
                    except OSError:
                        pass  # the new tree has a file where this cache lived; the cache is rebuilt
                continue
            keep.append(name)
        folders[:] = keep
        for name in names:
            source = Path(directory) / name
            path = (relative / name).as_posix()
            if source.is_symlink() or included(path):
                continue
            destination = new / path
            if destination.is_symlink() or destination.is_dir():
                continue
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                source.replace(destination)
            except OSError:
                pass


def rebuild(folder, staging):
    """Put `staging` in place of `folder`, keeping the folder's local-only entries."""
    folder, staging = Path(folder), Path(staging)
    if folder.is_dir():
        carry(folder, staging)
        retired = folder.with_name(folder.name + ".retired")
        if retired.exists():
            shutil.rmtree(retired)
        folder.rename(retired)
        staging.rename(folder)
        shutil.rmtree(retired)
    else:
        folder.parent.mkdir(parents=True, exist_ok=True)
        staging.rename(folder)


def hand_to_cell(folder):
    """Give the folder to the Cell user so commands inside it (installs, builds) can write anywhere in it."""
    chown = getattr(os, "chown", None)
    if chown is None or getattr(os, "geteuid", lambda: 1)() != 0:
        return
    from forge.cell.docker_cell import CELL_UID
    for directory, folders, names in os.walk(folder, followlinks=False):
        for name in [*folders, *names]:
            try:
                os.chown(os.path.join(directory, name), CELL_UID, -1, follow_symlinks=False)
            except OSError:
                pass
    try:
        os.chown(folder, CELL_UID, -1)
    except OSError:
        pass


class CodingJobs:
    def __init__(self, sessions, projects, github, settings):
        self.sessions, self.projects, self.github, self.settings = sessions, projects, github, settings
        self._desk_locks, self._driving = {}, {}

    @property
    def coordinator(self):
        return self.projects.coordinator

    @property
    def root(self):
        return self.projects.state / "office"

    # ── Owner-facing operations ──────────────────────────────────────────────

    async def start(self, context, repository, goal, acceptance, ref=None, *, summary=""):
        self.projects.configured()
        record = await self._resolve(repository)
        full, default = record["full_name"], record.get("default_branch") or "main"
        mine = self.github.mine(full)
        permissions = record.get("permissions")
        if not mine and isinstance(permissions, dict) and not permissions.get("push"):
            raise CoordinationError("coding_push_access", f"Optimus can read {full} but cannot push to it. "
                                    "Grant his GitHub account or App write access to that repository.", 403)
        mirrors = self.github.mirrors
        await self._github(mirrors.ensure(full, refresh=True))
        commit = await mirrors.commit(full, ref or default)
        if commit is None and (ref or not mine):
            raise CoordinationError("coding_ref", f"{ref or default} does not exist in {full}.", 404)
        desk = await self._desk(context.user_id, full, default, mine, summary or record.get("description") or "")
        identity = uuid4().hex
        async with write_session(self.sessions) as db:
            db.add(CodingJob(id=identity, user_id=context.user_id, agent_id=context.agent_id, repository=full,
                             default_branch=default, base_commit=commit or "", branch=f"optimus/{slug(goal)}-{identity[:8]}",
                             project_id=desk.project_id, goal=goal, acceptance=acceptance, status="queued",
                             task_ids=[], room_id=context.room_id))
        task = self._instructions(full, commit, default, goal, mine)
        return await self._round(context, identity, task, acceptance)

    async def create(self, context, name, description, goal, acceptance):
        """A new app of Optimus's own: a fresh repository in his organization, built in a new office folder."""
        self.projects.configured()
        record = await self._github(self.github.create_repository(name, description))
        return {**await self.start(context, record["full_name"], goal, acceptance, summary=description),
                "created": not record.get("existing"), "repository_url": record.get("html_url")}

    async def proceed(self, context, job_id, instructions, acceptance):
        """Another round on the same job, continuing from the folder the last round left."""
        job = await self._owned(context.user_id, job_id)
        if job.status in ACTIVE:
            raise CoordinationError("coding_busy", "This job's current round has not finished yet.", 409)
        limit = self.settings.optimus_office_max_rounds
        if context.triggered_by != "user" and len(job.task_ids) >= limit:
            raise CoordinationError("office_round_limit", f"Job {job.id} has run {len(job.task_ids)} rounds on its own. "
                                    "Tell the owner where it stands and ask before running more.", 429)
        task = (f"Continue coding job {job.id} on {job.repository}. The folder holds the work so far.\n"
                f"Original goal: {job.goal[:3000]}\nNew instructions: {instructions}\n"
                "Make the change, run the relevant checks and report what you changed and verified. "
                "Do not commit or push: the backend publishes this folder when you finish.")
        return await self._round(context, job.id, task, acceptance)

    async def note(self, owner, repository, summary=None, notes=None):
        """Optimus's own notes on a desk: what it is, how to set it up and check it, what is next."""
        record = await self._resolve(repository)
        async with write_session(self.sessions) as db:
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == owner,
                                                                OfficeProject.repository == record["full_name"]))
            if desk is None:
                raise CoordinationError("not_found", f"{record['full_name']} has no desk in the office yet; start a job on it first.", 404)
            if summary is not None:
                desk.summary = summary[:600]
            if notes:
                merged = {**(desk.notes or {}), **{k: str(v)[:1500] for k, v in notes.items() if v is not None}}
                desk.notes = {k: v for k, v in merged.items() if v}
                if len(json.dumps(desk.notes)) > 6000:
                    raise CoordinationError("office_notes", "Keep a desk's notes under 6000 characters; summarize older ones.", 422)
            return self._desk_view(desk)

    async def status(self, owner, job_id=None, limit=10):
        async with self.sessions() as db:
            if job_id:
                job = await db.get(CodingJob, job_id)
                if job is None or job.user_id != owner:
                    raise CoordinationError("not_found", "Coding job unavailable", 404)
                jobs = [job]
            else:
                jobs = list((await db.execute(select(CodingJob).where(CodingJob.user_id == owner)
                                              .order_by(CodingJob.created_at.desc()).limit(limit))).scalars())
            tasks = {t.id: t for t in (await db.execute(select(ProjectTask).where(
                ProjectTask.id.in_([i for j in jobs for i in j.task_ids])))).scalars()} if jobs else {}
            mine = {d.repository for d in (await db.execute(select(OfficeProject).where(
                OfficeProject.user_id == owner, OfficeProject.mine.is_(True)))).scalars()}
        return [self.view(job, tasks, full=bool(job_id), mine=job.repository in mine) for job in jobs]

    async def index(self, owner, limit=25):
        """The office as Optimus sees it in every chat: each desk, what it is, and its latest job."""
        async with self.sessions() as db:
            desks = list((await db.execute(select(OfficeProject).where(OfficeProject.user_id == owner)
                                           .order_by(OfficeProject.updated_at.desc()).limit(limit))).scalars())
            jobs = list((await db.execute(select(CodingJob).where(CodingJob.user_id == owner)
                                          .order_by(CodingJob.created_at.desc()).limit(60))).scalars())
        latest = {}
        for job in jobs:
            latest.setdefault(job.repository, job)
        return [{**self._desk_view(desk), **({"latest_job": {
            "job_id": j.id, "status": j.status, "goal": j.goal[:160], "rounds": len(j.task_ids),
            "pull_request": j.pr_url}} if (j := latest.get(desk.repository)) else {})} for desk in desks]

    def view(self, job, tasks=None, full=False, mine=False):
        tasks = tasks or {}
        rounds = [{"task_id": i, "status": tasks[i].status if i in tasks else "unknown",
                   **({"report": str((tasks[i].result or {}).get("report", ""))[:3000]} if full and i in tasks else {})}
                  for i in job.task_ids]
        return {"job_id": job.id, "repository": job.repository, "status": job.status,
                "publishes_to": job.default_branch if mine else job.branch,
                "base": {"branch": job.default_branch, "commit": job.base_commit or None}, "head_commit": job.head_commit,
                "pull_request": job.pr_url, "goal": job.goal[:500], "detail": job.detail, "rounds": rounds,
                "updated_at": job.updated_at.isoformat() if job.updated_at else None}

    @staticmethod
    def _desk_view(desk):
        return {"repository": desk.repository, "own": desk.mine, "default_branch": desk.default_branch,
                "summary": desk.summary, "notes": desk.notes or {}, "folder_commit": desk.folder_commit}

    # ── Rounds: a run of their own, in the desk folder ───────────────────────

    async def _round(self, context, job_id, text, acceptance):
        job = await self._owned(context.user_id, job_id)
        try:
            return await self._start_round(context, job, text, acceptance)
        except CoordinationError as exc:
            if not job.task_ids:  # a job whose first round never started is over, not stuck in queued
                await self._settle(job.id, status="failed", detail=str(getattr(exc, "detail", exc))[:2000])
            raise

    async def _start_round(self, context, job, text, acceptance):
        from app.services.projects import assign_callsign, worker_metadata
        job_id = job.id
        desk = await self._desk_of(job)
        async with self._desk_locks.setdefault(desk.id, asyncio.Lock()):
            async with self.sessions() as db:
                busy = await db.scalar(select(OfficeRound.job_id).join(CodingJob, CodingJob.id == OfficeRound.job_id).where(
                    CodingJob.user_id == job.user_id, CodingJob.repository == job.repository,
                    OfficeRound.status == "running").limit(1))
            if busy:
                raise CoordinationError("office_busy", f"A round of job {busy} is working in the {job.repository} folder; "
                                        "continue that job or wait for it to finish.", 409)
            try:
                await self._prepare(desk, job)
            except (GitHubAccessError, CoordinationError, OSError) as exc:
                raise CoordinationError("office_folder", "Could not prepare the office folder: "
                                        + str(getattr(exc, "detail", exc))[:500]) from exc
            settings = self.settings
            async with write_session(self.sessions) as db:
                room = await self.coordinator.owned_room(db, context.user_id, context.room_id, lock=True)
                chat = await db.get(CoordinationRun, context.run_id)
                if chat is None or chat.room_id != room.id:
                    raise CoordinationError("project_binding", "Coding jobs start from a live chat run in this room")
                if "autobot" not in chat.profiles.get(context.agent_id, {}).get("worker_roles", []):
                    raise CoordinationError("worker_authority", "This persona cannot assign Autobot work")
                job = await db.get(CodingJob, job_id)
                number = len(job.task_ids) + 1
                run_id, task_id = uuid4().hex, uuid4().hex
                steps = settings.optimus_office_round_steps
                limits = dict(chat.limits or {})
                run_limits = dict(limits.get("run") or {})
                # One round may take many model turns; the spending caps still meter it.
                run_limits.update(calls=max(int(run_limits.get("calls") or 0), steps * 2 + 10),
                                  tokens=max(int(run_limits.get("tokens") or 0), steps * 400_000),
                                  seconds=settings.optimus_office_round_minutes * 60)
                limits["run"] = run_limits
                db.add(CoordinationRun(
                    id=run_id, room_id=room.id, user_id=context.user_id, input_id=f"office-{task_id}",
                    input_hash=digest({"office_round": task_id}), status="running", profiles=chat.profiles,
                    policy={**{k: chat.policy.get(k) for k in _POLICY_KEYS}, "origin": "office",
                            "office": {"job_id": job.id, "steps": steps, "network": settings.optimus_office_cell_network,
                                       "command_seconds": settings.optimus_office_command_seconds}},
                    limits=limits, deadline=time.time() + settings.optimus_office_round_minutes * 60,
                    executor=self.coordinator.identity, lease_until=time.time() + 60))
                await db.flush()
                # Every round of a job is the same Autobot to the owner.
                previous = await db.get(ProjectTask, job.task_ids[-1]) if job.task_ids else None
                task = ProjectTask(id=task_id, project_id=desk.project_id, run_id=run_id,
                                   operation_id=f"office:{job.id}:{number}", parent_step=context.step_id or task_id,
                                   owner_agent=context.agent_id, role="autobot", task=text, acceptance=acceptance,
                                   dependencies=[], callsign=await assign_callsign(
                                       db, room.id, "autobot", prefer=previous.callsign if previous else None))
                db.add(task)
                db.add(OfficeRound(task_id=task_id, job_id=job.id, run_id=run_id, room_id=room.id, number=number))
                job.task_ids = [*job.task_ids, task_id]
                job.status, job.detail = "working", ""
                await db.flush()
                await self.coordinator.event(db, room, "project_queued", context.agent_id,
                    {**worker_metadata(task), "task": task.task, "acceptance": task.acceptance, "dependencies": [],
                     "project_id": desk.project_id, "office": {"repository": job.repository, "job_id": job.id,
                                                               "round": number}}, run_id, context.step_id)
        self._launch(task_id, run_id)
        return {"job_id": job.id, "task_id": task_id, "round": number, "status": "working", "callsign": task.callsign,
                "repository": job.repository, "publishes_to": job.default_branch if desk.mine else job.branch,
                "next": ("The round works in the background in its own run, up to "
                         f"{settings.optimus_office_round_minutes} minutes and {settings.optimus_office_round_steps} worker steps. "
                         "When it ends, the backend publishes the folder and you get its report in this chat.")}

    def _launch(self, task_id, run_id):
        if task_id in self._driving and not self._driving[task_id].done():
            return
        job = asyncio.create_task(self._drive(task_id, run_id))
        self._driving[task_id] = job
        job.add_done_callback(lambda done: self._driving.pop(task_id, None) if self._driving.get(task_id) is done else None)

    async def _drive(self, task_id, run_id):
        coordinator = self.coordinator
        heartbeat = asyncio.create_task(coordinator._heartbeat(run_id))
        try:
            await self.projects.run_task(task_id)
        except asyncio.CancelledError:
            if getattr(coordinator, "closing", False):
                raise  # shutdown: recovery reconciles and reports this round after the restart
            asyncio.current_task().uncancel()
        except Exception:  # noqa: BLE001 - the round's outcome is settled below either way
            log.exception("office_round_crashed", extra={"task_id": task_id})
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
        await self._finish(task_id)

    async def _finish(self, task_id):
        """Settle a round that ended: Cell, folder claim, publication, run, and Optimus's report."""
        if not await self._reconcile(task_id):
            return
        try:
            await self.task_finished(task_id)
        except Exception:  # noqa: BLE001
            log.exception("office_round_publish_crashed", extra={"task_id": task_id})
        async with write_session(self.sessions) as db:
            row = await db.get(OfficeRound, task_id)
            task = await db.get(ProjectTask, task_id)
            run = await db.get(CoordinationRun, row.run_id) if row else None
            if row is None:
                return
            if row.status == "running":
                row.status = "finished" if task and task.status == "succeeded" else "interrupted"
                row.finished_at = datetime.utcnow()
            if run is not None and run.status in {"running", "waiting_tasks", "reconciling"}:
                run.status = "succeeded" if task and task.status == "succeeded" else "failed"
                run.executor, run.lease_until = None, 0
        await self._report(task_id)

    async def _reconcile(self, task_id):
        """Make sure an unfinished round's Cell is gone, then release its folder. False when it may still run."""
        async with self.sessions() as db:
            task = await db.get(ProjectTask, task_id)
            receipt = await db.get(CellReceipt, task_id)
        if task is None or task.status in TERMINAL:
            return task is not None
        if receipt is not None and receipt.status != "closed" and not await self._remove_cell(receipt):
            log.error("office_cell_unconfirmed", extra={"task_id": task_id})
            return False
        try:
            await asyncio.to_thread(self.projects.workshop.finish, f"source-{task_id}", "cancelled",
                                    "Office round interrupted; its Cell is confirmed stopped.")
        except ValueError:
            pass  # no claim was taken, or it is already settled
        reason = str((task.result or {}).get("reason") or "The round was interrupted before it finished.")
        async with write_session(self.sessions) as db:
            row = await db.get(ProjectTask, task_id)
            row.status = "cancelled"
            row.result = {**(row.result or {}), "report": reason, "error": reason, "workspace": row.workspace}
        return True

    @staticmethod
    async def _remove_cell(receipt):
        docker = shutil.which("docker")
        if docker is None:
            return False
        exact = receipt.status != "provisioning"
        selector = f"name=^/?{re.escape(receipt.handle)}{'$' if exact else ''}"

        async def call(*args):
            process = await asyncio.create_subprocess_exec(docker, *args, stdout=asyncio.subprocess.PIPE,
                                                           stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(process.communicate(), 60)
            return process.returncode, out.decode().split()

        try:
            _, names = await call("ps", "-aq", "--filter", selector)
            for name in names:
                await call("rm", "-f", name)
            code, left = await call("ps", "-aq", "--filter", selector)
            return code == 0 and not left
        except (OSError, asyncio.TimeoutError):
            return False

    async def _report(self, task_id):
        """Tell Optimus, in the chat the round came from, how it ended: he decides what happens next."""
        from app.schemas.coordination import RoomInput
        async with self.sessions() as db:
            row = await db.get(OfficeRound, task_id)
            if row is None or row.reported or row.status == "running":
                return
            job = await db.get(CodingJob, row.job_id)
            task = await db.get(ProjectTask, task_id)
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == job.user_id,
                                                                OfficeProject.repository == job.repository))
        result = (task.result or {}) if task else {}
        if job.status == "published":
            published = (f"Published {job.head_commit[:12]} to {job.default_branch}." if desk and desk.mine
                         else f"Pull request: {job.pr_url} (branch {job.branch}, head {(job.head_commit or '')[:12]}).")
        elif job.status == "no_changes":
            published = "The folder matched the last published commit; nothing was published."
        else:
            published = f"Not published ({job.status}): {job.detail[:1500]}"
        limit = self.settings.optimus_office_max_rounds
        text = (f"Office report: round {row.number} of coding job {job.id} on {job.repository} ended "
                f"({task.status if task else 'unknown'}). {published}\n\nWorker report:\n"
                f"{str(result.get('report') or result.get('error') or 'No report.')[:6000]}\n\n"
                f"Goal of the job: {job.goal[:1500]}\n"
                "Check the result against the goal. If work remains, run the next round with coding_job continue "
                f"(job_id {job.id}) and precise instructions"
                + (f"; you have used {row.number} of the {limit} rounds you may chain on your own" if row.number else "")
                + ". If the goal is met or you need the owner, tell the owner briefly what was built, where it is, "
                  "and what is left. Keep the desk notes (coding_job note) current with how to set up and check it.")
        try:
            await self.coordinator.start(job.user_id, row.room_id, RoomInput(
                input_id=f"report-{task_id}", message=text[:32000], agent_id=job.agent_id), origin="n8n",
                output_mode="push", trigger_payload={"type": "office_round", "job": f"Office · {job.repository}",
                                                     "coding_job": job.id, "round": row.number})
        except CoordinationError as exc:
            log.warning("office_report_deferred %s: %s", exc.code, exc, extra={"task_id": task_id, "code": exc.code})
            return
        async with write_session(self.sessions) as db:
            (await db.get(OfficeRound, task_id)).reported = True

    # ── Round completion: commit, push, pull request ─────────────────────────

    async def task_finished(self, task_id):
        """Publish a finished round. Safe to call again: a recorded commit is pushed, never re-created."""
        async with self.sessions() as db:
            task = await db.get(ProjectTask, task_id)
            candidates = list((await db.execute(select(CodingJob).where(
                CodingJob.project_id == task.project_id,
                CodingJob.status.in_(["working", "publishing"])))).scalars()) if task else []
        job = next((j for j in candidates if j.task_ids and j.task_ids[-1] == task_id), None)
        if task is None or job is None or task.status not in TERMINAL:
            return None
        if task.status != "succeeded":
            report = (task.result or {}).get("error") or (task.result or {}).get("report") or "The worker did not finish."
            return await self._settle(job.id, status="failed", detail=str(report)[:2000])
        await self._settle(job.id, status="publishing")
        try:
            return await self._publish(job.id, task)
        except (GitHubAccessError, CoordinationError) as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            blocked = getattr(exc, "code", "") in {"push_rejected", "coding_identity"}
            log.warning("coding_job_publish_failed", extra={"job_id": job.id, "code": getattr(exc, "code", "")})
            return await self._settle(job.id, status="blocked" if blocked else "failed", detail=detail[:2000])

    async def _publish(self, job_id, task):
        mirrors = self.github.mirrors
        async with self.sessions() as db:
            job = await db.get(CodingJob, job_id)
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == job.user_id,
                                                                OfficeProject.repository == job.repository))
        mine = bool(desk and desk.mine)
        target = job.default_branch if mine else job.branch
        if job.pending_commit is None:
            name, email = self._identity()
            folder = Path((task.result or {}).get("workspace", ""))
            if not folder.is_dir():
                raise CoordinationError("coding_artifact", "The round's folder is missing.")
            message = (f"{job.goal.strip().splitlines()[0][:72]}\n\n{job.goal.strip()[:4000]}\n\n"
                       f"Optimus coding job {job.id}, round {len(job.task_ids)}.")
            async with mirrors.lock(job.repository):
                commit = await mirrors.commit_folder(job.repository, job.head_commit or job.base_commit or None, folder,
                    message=message, name=name, email=email, include=included, anchor=f"refs/optimus/jobs/{job.id}")
            if commit is None:
                status = "published" if job.head_commit else "no_changes"
                detail = "" if job.head_commit else "The folder matches the base commit; nothing to publish."
                return await self._settle(job.id, status=status, detail=detail, published_task=task.id)
            job = await self._settle(job.id, pending_commit=commit, raw=True)
        async with mirrors.lock(job.repository):
            await mirrors.push(job.repository, job.pending_commit, target)
        job = await self._settle(job.id, head_commit=job.pending_commit, pending_commit=None, published_task=task.id, raw=True)
        await self._moved(job, job.head_commit)
        if mine:
            return await self._settle(job.id, status="published", detail="")
        number, url = await self._pull_request(job, task)
        return await self._settle(job.id, status="published", pr_number=number, pr_url=url, detail="")

    async def _pull_request(self, job, task):
        api, owner = self.github.api, job.repository.split("/")[0]
        found, _ = await api.get(f"/repos/{job.repository}/pulls", job.repository,
                                 params={"head": f"{owner}:{job.branch}", "state": "all", "per_page": 5})
        if found:
            return found[0]["number"], found[0]["html_url"]
        report = str((task.result or {}).get("report", ""))[:6000]
        body = (f"{job.goal.strip()[:4000]}\n\n**Acceptance**\n" + "\n".join(f"- {item}" for item in job.acceptance)
                + f"\n\n**Worker report**\n{report}\n\n---\nOpened by Optimus (coding job `{job.id}`). "
                "Each commit is the folder his worker left after its own checks; review before merging.")
        try:
            created = await api.send("POST", f"/repos/{job.repository}/pulls", job.repository, {
                "title": job.goal.strip().splitlines()[0][:120], "head": job.branch, "base": job.default_branch,
                "body": body, "maintainer_can_modify": True})
        except GitHubAccessError as exc:
            if exc.code != "unknown":
                raise
            found, _ = await api.get(f"/repos/{job.repository}/pulls", job.repository,
                                     params={"head": f"{owner}:{job.branch}", "state": "all", "per_page": 5})
            if not found:
                raise
            created = found[0]
        return created["number"], created["html_url"]

    async def recover(self):
        """After a restart: settle rounds the old process left, publish what finished, report what ended."""
        async with self.sessions() as db:
            rounds = list((await db.execute(select(OfficeRound).where(
                (OfficeRound.status == "running") | OfficeRound.reported.is_(False)))).scalars())
            jobs = list((await db.execute(select(CodingJob).where(
                CodingJob.status.in_(["working", "publishing"])))).scalars())
        office_tasks = {r.task_id for r in rounds}
        for row in rounds:
            if row.task_id in self._driving:
                continue
            try:
                await self._finish(row.task_id)
            except Exception:  # noqa: BLE001 - one round never blocks the others
                log.exception("office_round_recover_failed", extra={"task_id": row.task_id})
        for job in jobs:
            if job.task_ids and job.task_ids[-1] not in office_tasks:
                try:
                    await self.task_finished(job.task_ids[-1])
                except Exception:  # noqa: BLE001
                    log.exception("coding_job_recover_failed", extra={"job_id": job.id})

    # ── The desk folder ──────────────────────────────────────────────────────

    async def _desk(self, owner, repository, default, mine, summary):
        async with write_session(self.sessions) as db:
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == owner,
                                                                OfficeProject.repository == repository))
            if desk is not None:
                desk.default_branch, desk.mine = default, mine
                if summary and not desk.summary:
                    desk.summary = summary[:600]
                return desk
            folder = self.root / repository.lower()
            folder.mkdir(parents=True, exist_ok=True)
            project = await db.scalar(select(Project).where(Project.path == str(folder)))
            if project is None:
                registered = await asyncio.to_thread(self.projects.workshop.register, folder)
                project = Project(id=uuid4().hex, user_id=owner, name=f"Office: {repository}",
                                  host_id=self.settings.project_host_id, path=str(folder), legacy_id=registered["id"])
                db.add(project)
                await db.flush()
            elif project.user_id != owner:
                raise CoordinationError("claimed_project", "That office folder belongs to another owner")
            desk = OfficeProject(id=uuid4().hex, user_id=owner, repository=repository, project_id=project.id,
                                 mine=mine, default_branch=default, summary=summary[:600], notes={})
            db.add(desk)
        return desk

    async def _desk_of(self, job):
        async with self.sessions() as db:
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == job.user_id,
                                                                OfficeProject.repository == job.repository))
        if desk is None:
            raise CoordinationError("not_found", f"{job.repository} has no office desk", 404)
        return desk

    async def _prepare(self, desk, job):
        """Point the desk folder at the job's line. A folder already on this job is used as it is."""
        async with self.sessions() as db:
            project = await db.get(Project, desk.project_id)
        folder = Path(project.path)
        if desk.folder_job == job.id and folder.is_dir():
            return
        mirrors, line = self.github.mirrors, job.head_commit or job.base_commit or None
        parked = None
        async with mirrors.lock(job.repository):
            if desk.folder_job and folder.is_dir():
                # Anything the previous line left unpublished is kept as a commit, never thrown away.
                name, email = self._identity()
                parked = await mirrors.commit_folder(job.repository, desk.folder_commit or None, folder,
                    message=f"Unpublished work from Optimus coding job {desk.folder_job}", name=name, email=email,
                    include=included, anchor=f"refs/optimus/parked/{desk.folder_job}")
            staging = folder.with_name(folder.name + ".next")
            for leftover in (staging, staging.with_name(staging.name + ".complete")):
                if leftover.is_dir():
                    await asyncio.to_thread(shutil.rmtree, leftover)
                elif leftover.exists():
                    leftover.unlink()
            if line:
                await mirrors.export(job.repository, line, staging)
                staging.with_name(staging.name + ".complete").unlink(missing_ok=True)
            else:
                staging.mkdir(parents=True)
            await asyncio.to_thread(rebuild, folder, staging)
        await asyncio.to_thread(hand_to_cell, folder)
        async with write_session(self.sessions) as db:
            row = await db.get(OfficeProject, desk.id)
            row.folder_job, row.folder_commit = job.id, line
            if parked:
                row.notes = {**(row.notes or {}), "parked": f"Unpublished work from job {desk.folder_job} is kept "
                                                            f"as commit {parked} (refs/optimus/parked/{desk.folder_job})."}

    async def _moved(self, job, commit):
        async with write_session(self.sessions) as db:
            desk = await db.scalar(select(OfficeProject).where(OfficeProject.user_id == job.user_id,
                                                                OfficeProject.repository == job.repository))
            if desk is not None and desk.folder_job == job.id:
                desk.folder_commit = commit

    # ── Internals ────────────────────────────────────────────────────────────

    async def _settle(self, job_id, *, raw=False, **values):
        async with write_session(self.sessions) as db:
            job = await db.get(CodingJob, job_id)
            for key, value in values.items():
                setattr(job, key, value)
        return job if raw else self.view(job)

    async def _owned(self, owner, job_id):
        async with self.sessions() as db:
            job = await db.get(CodingJob, job_id)
        if job is None or job.user_id != owner:
            raise CoordinationError("not_found", "Coding job unavailable", 404)
        return job

    async def _resolve(self, repository):
        return await self._github(self.github.resolve(repository))

    @staticmethod
    async def _github(awaitable):
        try:
            return await awaitable
        except GitHubAccessError as exc:
            raise CoordinationError("coding_" + exc.code, exc.detail, exc.status or 422) from exc

    def _identity(self):
        name = self.settings.optimus_github_account.strip()
        email = self.settings.optimus_github_commit_email.strip()
        if not name or not re.fullmatch(r"[A-Za-z0-9_.+-]+@users\.noreply\.github\.com", email):
            raise CoordinationError("coding_identity", "Configure the Optimus GitHub account and its noreply commit email.")
        return name, email

    @staticmethod
    def _instructions(repository, commit, default, goal, mine):
        where = (f"Repository {repository} is empty: build the project from scratch in this folder." if not commit else
                 f"Repository {repository}, commit {commit} (the tip of {default}), is in this folder without git history.")
        publish = (f"the backend commits this folder straight to {default}: this repository is yours." if mine else
                   "the backend commits this folder to a branch and opens or updates the pull request.")
        return (f"{where}\nGoal: {goal}\n"
                "Read the root AGENTS.md and any closer AGENTS.md first when they exist. You have internet access for "
                "package installs and documentation when the office allows it; never put secrets in files. "
                "Install dependencies, make the change, run the relevant checks, and report what you changed, what you "
                "verified, and the exact commands to set up and check the project. Keep a .gitignore for build output "
                f"and dependencies. Do not commit or push: when you finish, {publish}")


def describe(result):
    return json.dumps(result, ensure_ascii=False, default=str)
