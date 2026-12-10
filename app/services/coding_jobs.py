"""Optimus coding jobs: work on any reachable repository from any chat, publish as a branch and a PR.

A job is not tied to a selected project. It resolves the repository through Optimus's
own GitHub credential, exports the chosen commit from the local mirror into a
repository workspace, and assigns the work to an Autobot through the existing
project-task machinery (Cell isolation, budgets, receipts, steering).

When a round finishes, the backend commits the worker's folder on top of the job
branch inside the trusted mirror. Git never runs inside a folder the worker
controlled. It then fast-forwards `optimus/<slug>-<id>` on GitHub and opens or
updates one pull request. It never pushes to the default branch and never forces.
"""
import json
import logging
import re
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from app.database import write_session
from app.models.coding_job import CodingJob
from app.models.coordination import Project, ProjectTask
from app.services.coordination_budget import CoordinationError
from app.services.github_access import GitHubAccessError

log = logging.getLogger(__name__)
_EXCLUDED_DIRS = {".git", ".forge", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache"}
TERMINAL = {"succeeded", "failed", "cancelled"}


def included(path):
    """The paths a worker snapshot carries; everything else in the tree is preserved as it was."""
    parts = path.split("/")
    name = parts[-1]
    if any(part in _EXCLUDED_DIRS for part in parts):
        return False
    return not (name == ".env" or (name.startswith(".env.") and name != ".env.example"))


def slug(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    value = "-".join(words)[:40].strip("-")
    return value or "change"


class CodingJobs:
    def __init__(self, sessions, projects, github, settings):
        self.sessions, self.projects, self.github, self.settings = sessions, projects, github, settings

    # ── Owner-facing operations ──────────────────────────────────────────────

    async def start(self, context, repository, goal, acceptance, ref=None):
        from app.schemas.coordination import Delegate
        self.projects.configured()
        record = await self._resolve(repository)
        full, default = record["full_name"], record.get("default_branch") or "main"
        permissions = record.get("permissions")
        if isinstance(permissions, dict) and not permissions.get("push"):
            raise CoordinationError("coding_push_access", f"Optimus can read {full} but cannot push to it. "
                                    "Grant his GitHub account write access to that repository.", 403)
        mirrors = self.github.mirrors
        await self._github(mirrors.ensure(full, refresh=True))
        commit = await mirrors.commit(full, ref or default)
        if commit is None:
            raise CoordinationError("coding_ref", f"{ref or default} does not exist in {full}.", 404)
        folder = self.projects.state / "repositories" / full.lower() / commit
        async with mirrors.lock(full):
            await self._github(mirrors.export(full, commit, folder))
        project = await self._project(context.user_id, full, commit, folder)
        identity = uuid4().hex
        branch = f"optimus/{slug(goal)}-{identity[:8]}"
        async with write_session(self.sessions) as db:
            db.add(CodingJob(id=identity, user_id=context.user_id, agent_id=context.agent_id, repository=full,
                             default_branch=default, base_commit=commit, branch=branch, project_id=project.id,
                             goal=goal, acceptance=acceptance, status="queued", task_ids=[], room_id=context.room_id))
        task = self._instructions(full, commit, default, branch, goal)
        return await self._assign(context, identity, Delegate(role="autobot", task=task, acceptance=acceptance), project)

    async def proceed(self, context, job_id, instructions, acceptance):
        """Another round on the same branch, starting from the folder the last round left."""
        from app.schemas.coordination import Delegate
        job = await self._owned(context.user_id, job_id)
        if job.status in {"queued", "working", "publishing"}:
            raise CoordinationError("coding_busy", "This job's current round has not finished yet.", 409)
        async with self.sessions() as db:
            project = await db.get(Project, job.project_id)
        dependencies = job.task_ids[-1:] if job.task_ids else []
        task = (f"Continue coding job {job.id} on {job.repository} (branch {job.branch}). "
                f"The folder holds the previous round's result.\nNew instructions: {instructions}\n"
                "Make the change, run the relevant checks and report what you changed and verified. "
                "There is no git history here: the backend commits this folder and updates the pull request.")
        return await self._assign(context, job.id, Delegate(role="autobot", task=task, acceptance=acceptance,
                                                            dependencies=dependencies), project)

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
        return [self.view(job, tasks, full=bool(job_id)) for job in jobs]

    @staticmethod
    def view(job, tasks=None, full=False):
        tasks = tasks or {}
        rounds = [{"task_id": i, "status": tasks[i].status if i in tasks else "unknown",
                   **({"report": str((tasks[i].result or {}).get("report", ""))[:3000]} if full and i in tasks else {})}
                  for i in job.task_ids]
        return {"job_id": job.id, "repository": job.repository, "status": job.status, "branch": job.branch,
                "base": {"branch": job.default_branch, "commit": job.base_commit}, "head_commit": job.head_commit,
                "pull_request": job.pr_url, "goal": job.goal[:500], "detail": job.detail, "rounds": rounds,
                "updated_at": job.updated_at.isoformat() if job.updated_at else None}

    # ── Round completion: commit, push, pull request ─────────────────────────

    async def task_finished(self, task_id):
        """Publish a finished round. Safe to call again: a recorded commit is pushed, never re-created."""
        async with self.sessions() as db:
            task = await db.get(ProjectTask, task_id)
            # Jobs on the same commit share a workspace project; the round identifies the job.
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
        if job.pending_commit is None:
            name, email = self._identity()
            artifact = Path((task.result or {}).get("workspace", ""))
            if not artifact.is_dir():
                raise CoordinationError("coding_artifact", "The round's result folder is missing.")
            message = (f"{job.goal.strip().splitlines()[0][:72]}\n\n{job.goal.strip()[:4000]}\n\n"
                       f"Optimus coding job {job.id}, round {len(job.task_ids)}.")
            async with mirrors.lock(job.repository):
                commit = await mirrors.commit_folder(job.repository, job.head_commit or job.base_commit, artifact,
                    message=message, name=name, email=email, include=included, anchor=f"refs/optimus/jobs/{job.id}")
            if commit is None:
                status = "published" if job.head_commit else "no_changes"
                detail = "" if job.head_commit else "The worker's folder matches the base commit; nothing to publish."
                return await self._settle(job.id, status=status, detail=detail, published_task=task.id)
            job = await self._settle(job.id, pending_commit=commit, raw=True)
        async with mirrors.lock(job.repository):
            await mirrors.push(job.repository, job.pending_commit, job.branch)
        job = await self._settle(job.id, head_commit=job.pending_commit, pending_commit=None, published_task=task.id, raw=True)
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
        """After a restart, finish rounds whose task ended but whose publication did not."""
        async with self.sessions() as db:
            jobs = list((await db.execute(select(CodingJob).where(
                CodingJob.status.in_(["working", "publishing"])))).scalars())
        for job in jobs:
            if job.task_ids:
                try:
                    await self.task_finished(job.task_ids[-1])
                except Exception:  # noqa: BLE001 - one job never blocks the others
                    log.exception("coding_job_recover_failed", extra={"job_id": job.id})

    # ── Internals ────────────────────────────────────────────────────────────

    async def _assign(self, context, job_id, body, project):
        try:
            result = await self.projects.delegate(context, body, project=project)
        except Exception as exc:
            await self._settle(job_id, status="failed", detail=str(getattr(exc, "detail", exc))[:2000])
            raise
        async with write_session(self.sessions) as db:
            job = await db.get(CodingJob, job_id)
            if result["task_id"] not in job.task_ids:
                job.task_ids = [*job.task_ids, result["task_id"]]
            job.status, job.detail = "working", ""
        return {"job_id": job_id, "task_id": result["task_id"], "status": "working", "repository": job.repository,
                "branch": job.branch, "base_commit": job.base_commit,
                "next": "The worker runs in the background. When it finishes, the backend commits its folder to the "
                        "branch and opens or updates the pull request; check with coding_job status."}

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

    async def _project(self, owner, repository, commit, folder):
        import asyncio
        async with write_session(self.sessions) as db:
            project = await db.scalar(select(Project).where(Project.path == str(folder)))
            if project is not None:
                if project.user_id != owner:
                    raise CoordinationError("claimed_project", "Repository workspace belongs to another owner")
                return project
            registered = await asyncio.to_thread(self.projects.workshop.register, folder)
            project = Project(id=uuid4().hex, user_id=owner, name=f"{repository} @ {commit[:12]}",
                              host_id=self.settings.project_host_id, path=str(folder), legacy_id=registered["id"])
            db.add(project)
        return project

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
    def _instructions(repository, commit, default, branch, goal):
        return (f"Repository {repository}, commit {commit} (the tip of {default}), is in this folder without git history.\n"
                f"Goal: {goal}\n"
                "Read the root AGENTS.md and any closer AGENTS.md first. Reproduce the problem when there is one, "
                "make the change, run the relevant checks, and report what you changed and what you verified. "
                f"Do not try to commit or push: when you finish, the backend commits this folder to {branch} "
                "and opens or updates the pull request.")


def describe(result):
    return json.dumps(result, ensure_ascii=False, default=str)
