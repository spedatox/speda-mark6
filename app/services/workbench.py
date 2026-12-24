"""Optimus's own hands in an office folder: read, edit, run, look at the diff, commit.

File access happens on the host while no container runs in the folder: the desk lock is
held, and links are refused because an earlier command could have planted one. Commands
run in a throwaway Cell on the same folder, with the image, limits and network an Autobot
gets and no credential. A commit is refused until Optimus has been shown the exact
version it would publish, so nothing reaches GitHub that he did not look at.
"""
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

from app.database import write_session
from app.models.coding_job import CodingJob
from app.models.coordination import CoordinationRun
from app.services.coding_jobs import _EMPTY_TREE
from app.services.coordination_budget import CoordinationError

log = logging.getLogger(__name__)
_READ_CHARS, _DIFF_CHARS, _OUTPUT_CHARS = 48_000, 60_000, 24_000
_MAX_FILE = 4 * 1024 * 1024


async def extend_turn(context, settings):
    """A hands-on turn runs builds and tests: give it time and steps beyond a chat reply's."""
    seconds = settings.optimus_hands_minutes * 60
    context.extra["hands_on_steps"] = settings.optimus_hands_steps
    async with write_session(context.coordination.sessions) as db:
        run = await db.get(CoordinationRun, context.run_id)
        if run is not None and run.deadline > 0:  # zero already means no overall limit
            run.deadline = max(run.deadline, time.time() + seconds)
    if context.effective_policy is not None:
        context.effective_policy = replace(context.effective_policy,
                                           deadline=max(context.effective_policy.deadline, time.monotonic() + seconds))


def locate(folder, path, *, missing_ok=False):
    """A path inside the folder, reached through no link."""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts or str(path or "").startswith("/") or any(":" in p for p in parts) or "\0" in str(path):
        raise CoordinationError("path", "Use a path relative to the repository folder.", 422)
    target = Path(folder)
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise CoordinationError("path", f"{path} goes through a link; use the real path.", 422)
    if not missing_ok and not target.exists():
        raise CoordinationError("not_found", f"{path} does not exist.", 404)
    return target


def _tail(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    head = limit // 4
    return f"{text[:head]}\n[... {len(text) - limit} characters left out ...]\n{text[head - limit:]}"


def _load(target, path):
    if not target.is_file():
        raise CoordinationError("path", f"{path} is not a file.", 422)
    if target.stat().st_size > _MAX_FILE:
        raise CoordinationError("too_large", f"{path} is larger than 4 MB; read it with a command.", 413)
    try:
        return target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise CoordinationError("binary", f"{path} is not UTF-8 text.", 422) from None


def _store(folder, target, text):
    from forge.cell.docker_cell import CELL_UID
    created = [p for p in (target, *target.parents) if not p.exists() and Path(folder) in p.parents]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))
    if getattr(os, "geteuid", lambda: 1)() == 0:
        for item in created:  # commands in the Cell must be able to change what Optimus wrote
            os.chown(item, CELL_UID, -1, follow_symlinks=False)


class Workbench:
    def __init__(self, jobs):
        self.jobs, self.settings = jobs, jobs.settings
        self._seen = {}  # job id -> (tree, paths whose diff Optimus was shown)

    @asynccontextmanager
    async def _hands(self, context, job_id):
        job = await self.jobs._owned(context.user_id, job_id)
        desk = await self.jobs._desk_of(job)
        async with self.jobs.desk_lock(desk):
            job = await self.jobs._owned(context.user_id, job_id)  # the lock may have been waited for
            desk = await self.jobs._desk_of(job)
            yield job, desk, await self.jobs.folder(job, desk)

    async def _touched(self, job, context):
        if job.status != "open" or job.room_id != context.room_id:
            await self.jobs._settle(job.id, status="open", detail="", room_id=context.room_id)

    async def read(self, context, job_id, path="", offset=1, limit=1500):
        async with self._hands(context, job_id) as (_, _, folder):
            target = locate(folder, path)
            if target.is_dir():
                rows = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name))
                return {"path": path or ".", "entries": [p.name + ("/" if p.is_dir() else "") for p in rows][:1000],
                        "total": len(rows)}
            lines = (await asyncio.to_thread(_load, target, path)).splitlines()
        shown, used = [], 0
        for number, line in enumerate(lines[offset - 1:offset - 1 + limit], offset):
            row = f"{number}\t{line[:4000]}"
            used += len(row) + 1
            if used > _READ_CHARS and shown:
                break
            shown.append(row)
        return {"path": path, "content": "\n".join(shown), "total_lines": len(lines),
                **({"next_offset": offset + len(shown)} if offset - 1 + len(shown) < len(lines) else {})}

    async def write(self, context, job_id, path, content):
        async with self._hands(context, job_id) as (job, _, folder):
            target = locate(folder, path, missing_ok=True)
            if target == folder or target.is_dir():
                raise CoordinationError("path", f"{path} is a folder.", 422)
            existed = target.exists()
            await asyncio.to_thread(_store, folder, target, content)
            await self._touched(job, context)
        return {"path": path, "result": "replaced" if existed else "created", "lines": len(content.splitlines())}

    async def edit(self, context, job_id, path, old, new, replace_all=False):
        async with self._hands(context, job_id) as (job, _, folder):
            target = locate(folder, path)
            text = await asyncio.to_thread(_load, target, path)
            if "\r\n" in text and "\r\n" not in old:
                old, new = old.replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")
            count = text.count(old)
            if old == new or not count or (count > 1 and not replace_all):
                raise CoordinationError("edit", (
                    "old_text and new_text are the same." if old == new else
                    f"old_text is not in {path}; read the file and copy it exactly." if not count else
                    f"old_text appears {count} times in {path}; include more surrounding lines or set replace_all."), 422)
            at = text[:text.index(old)].count("\n")
            text = text.replace(old, new)
            await asyncio.to_thread(_store, folder, target, text)
            await self._touched(job, context)
        lines = text.splitlines()
        around = range(max(0, at - 3), min(len(lines), at + new.count("\n") + 4))
        return {"path": path, "replaced": count, "now": "\n".join(f"{i + 1}\t{lines[i][:400]}" for i in list(around)[:80])}

    def cell(self, folder, desk):
        from app.services.projects import cell_image_for
        from forge.cell.base import CellPolicy
        from forge.cell.docker_cell import DockerCell
        settings = self.settings
        image = cell_image_for(settings, "coder")
        if not image:
            raise CoordinationError("cell_image", "No coding container image is configured.", 503)
        return DockerCell(f"desk-{desk.id[:12]}", image, CellPolicy(
            allow_network=settings.optimus_office_cell_network, cpus=settings.optimus_office_cell_cpus,
            memory_mb=settings.optimus_office_cell_memory_mb, pids_limit=settings.optimus_office_cell_pids,
            default_timeout_s=120, max_timeout_s=settings.optimus_office_command_seconds), workspace_mount=folder)

    async def run(self, context, job_id, command, timeout=120):
        async with self._hands(context, job_id) as (job, desk, folder):
            cell = self.cell(folder, desk)
            # A command the old process left behind would still be writing here.
            if not await self.jobs.remove_cells(f"forge-cell-desk-{desk.id[:12]}-") and self.jobs.docker_present():
                raise CoordinationError("cell_busy", "An earlier command in this folder may still be running.", 409)
            await self._touched(job, context)
            started = time.monotonic()
            try:
                result = await cell.run(command, timeout=min(timeout, self.settings.optimus_office_command_seconds))
            except CoordinationError:
                raise
            except Exception as exc:  # noqa: BLE001 - a container that cannot start is a result to report
                raise CoordinationError("cell", f"The container could not run this: {str(exc)[:600]}", 503) from exc
            finally:
                try:
                    await asyncio.shield(cell.close())
                except Exception:  # noqa: BLE001 - the next command removes it, or refuses to start beside it
                    log.warning("workbench_cell_cleanup_failed", extra={"job_id": job.id}, exc_info=True)
        return {"exit_code": result.exit_code, "timed_out": result.timed_out, "seconds": round(time.monotonic() - started, 1),
                "stdout": _tail(result.stdout, _OUTPUT_CHARS), "stderr": _tail(result.stderr, _OUTPUT_CHARS // 3)}

    async def _version(self, job, folder, message, anchor):
        """(commit, tree, changed paths) of the folder as it stands; commit is None when nothing changed."""
        commit = await self.jobs.candidate(job, folder, message, anchor)
        if commit is None:
            return None, None, []
        git, parent = self.jobs.github.mirrors.run, job.head_commit or job.base_commit or _EMPTY_TREE
        _, tree, _ = await git(job.repository, ["rev-parse", commit + "^{tree}"])
        _, names, _ = await git(job.repository, ["diff", "--no-renames", "--name-only", "-z", parent, commit],
                                maximum=16 * 1024 * 1024)
        return commit, tree.decode().strip(), [n.decode("utf-8", "replace") for n in names.split(b"\0") if n]

    async def diff(self, context, job_id, paths=()):
        async with self._hands(context, job_id) as (job, _, folder):
            commit, tree, changed = await self._version(job, folder, "Check", f"refs/optimus/check/{job.id}")
            if commit is None:
                self._seen.pop(job.id, None)
                if job.status == "open":
                    await self.jobs._settle(job.id, status="published" if job.head_commit else "no_changes", detail="")
                return {"changed": 0, "detail": "The folder matches the last commit; there is nothing to publish."}
            await self._touched(job, context)
            wanted = [p for p in changed if not paths or any(p == q or p.startswith(q.rstrip("/") + "/") for q in paths)]
            parent = job.head_commit or job.base_commit or _EMPTY_TREE
            code, out, err = await self.jobs.github.mirrors.run(job.repository, [
                "--literal-pathspecs", "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", parent, commit,
                "--", *(wanted if paths else [])], maximum=64 * 1024 * 1024)
            stat = await self.jobs.stat(job, commit)
        if code != 0:
            raise CoordinationError("git", "The diff could not be read: " + err[-300:], 500)
        # A content line always starts with a space, + or -, so this only splits at file headers.
        text = out.decode("utf-8", "replace")
        blocks = ["diff --git " + b for b in ("\n" + text).split("\ndiff --git ")[1:]]
        seen_tree, seen = self._seen.get(job.id, (None, set()))
        seen = set(seen) if seen_tree == tree else set()
        # What he has not seen comes first, so a repeated call walks through a large change.
        order = sorted(zip(wanted, blocks), key=lambda item: item[0] in seen) if not paths else list(zip(wanted, blocks))
        shown, used = [], 0
        for path, block in order:
            block = _tail(block, _DIFF_CHARS // 2)
            if shown and used + len(block) > _DIFF_CHARS:
                break
            shown.append(block)
            used += len(block)
            seen.add(path)
        self._seen[job.id] = (tree, seen)
        left = [p for p in changed if p not in seen]
        return {"changed": len(changed), "stat": stat[-6000:], "diff": "\n".join(shown),
                "not_shown_yet": left[:200], "ready_to_commit": not left}

    async def commit(self, context, job_id, message):
        async with self._hands(context, job_id) as (job, _, folder):
            commit, tree, changed = await self._version(job, folder, message, f"refs/optimus/jobs/{job.id}")
            if commit is None:
                raise CoordinationError("nothing_to_commit", "The folder matches the last commit; there is nothing to publish.", 409)
            seen_tree, seen = self._seen.get(job.id, (None, set()))
            unseen = [p for p in changed if seen_tree != tree or p not in seen]
            if unseen:
                raise CoordinationError("unseen_changes", "Look at this version with repo_work diff before you commit it"
                                        + ("; the folder changed since you last did." if seen_tree and seen_tree != tree else ".")
                                        + " Not seen: " + ", ".join(unseen[:20]), 409)
            await self.jobs._settle(job.id, status="publishing", pending_commit=commit, detail="", room_id=context.room_id)
            # Once recorded the commit is published even if this turn is stopped.
            result = await asyncio.shield(asyncio.create_task(self.jobs.publish(job.id)))
        self._seen.pop(job.id, None)
        watched = result["status"] == "published" and self.settings.optimus_ci_watch_enabled
        return {"job": result, "files": len(changed), **({"next": "CI on this commit is being watched and its result comes to "
                "this chat by itself. Do not call the work green before that, and do not poll."} if watched else {})}
