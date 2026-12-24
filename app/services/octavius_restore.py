"""OCTAVIUS restore: bring back one Drive backup without risking the database in use.

Two halves. This one runs in the app: it downloads the chosen backup, checks it against the
hash recorded when it was made, unpacks it and hands the file to the host broker. The broker
(scripts/orion_host_ops.py) rebuilds it beside the live database, and only then stops the app
and swaps the two names. The previous database is kept under its own name, and is put back if
the app does not come up healthy.

A job is a small file under the data directory, so its progress survives the restart it causes.
"""
import asyncio
import gzip
import hashlib
import json
import logging
import re
import shutil
import time
from pathlib import Path

import httpx

from app.config import _DATA_DIR
from app.services.host_operations import broker_request
from app.services.octavius import CHUNK, DRIVE, Stage, _drive_failure, _run

logger = logging.getLogger(__name__)
JOB = re.compile(r"[a-f0-9]{32}")
IDLE = {"job_id": "", "phase": "idle", "name": "", "error": "", "rolled_back": False, "rollback_path": ""}
FINISHED = frozenset({"idle", "complete", "failed", "recovery_required"})
HOST_PHASES = {"verifying": "preparing", "rebuilding": "preparing", "stopping": "stopping",
               "installing": "installing", "restarting": "restarting"}


class OctaviusRestore:
    def __init__(self, protocol, root: Path | None = None):
        self.protocol, self.root = protocol, root or _DATA_DIR / "restore"
        self.live = {}

    def _path(self, job_id):
        return self.root / job_id / "job.json"

    def _load(self, job_id):
        try:
            return json.loads(self._path(job_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self, job):
        path = self._path(job["job_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(job), encoding="utf-8")
        temporary.replace(path)
        return job

    def _latest(self):
        jobs = [job for path in self.root.glob("*/job.json") if (job := self._load(path.parent.name))]
        return max(jobs, key=lambda job: job["created"], default=None)

    async def status(self, job_id="") -> dict:
        job = self._load(job_id) if JOB.fullmatch(job_id or "") else None if job_id else self._latest()
        if job is None:
            return dict(IDLE)
        if job["phase"] in FINISHED:
            return self.view(job)
        if not job.get("submitted"):
            if job["job_id"] not in self.live:
                job.update(phase="failed", error="The app restarted while preparing the backup. Nothing was changed.")
                self._discard(job)
                self._save(job)
            return self.view(job)
        reply = await broker_request({"action": "operation_status", "operation_id": job["job_id"]})
        return self.view(self._merge(job, reply))

    def _merge(self, job, reply):
        status = reply.get("status")
        if status in {"started", "scheduled", "running"}:
            job["phase"] = HOST_PHASES.get(reply.get("phase"), "queued")
        elif status == "ok":
            job.update(phase="complete", rollback_path=reply.get("rollback_path", ""))
        elif status in {"failed", "denied", "busy"}:
            job.update(phase=reply.get("phase", "failed"), error=reply.get("reason", "The host refused the restore."),
                       rolled_back=bool(reply.get("rolled_back")), rollback_path=reply.get("rollback_path", ""))
        elif status == "unavailable" and reply.get("reason") == "Operation not found.":
            job.update(phase="failed", error="The host never received this restore. Nothing was changed.")
        elif status == "unknown" and "terminal receipt" in str(reply.get("reason", "")):
            job.update(phase="recovery_required", error="The host lost track of this restore. Orion must check which "
                       "database is live before anything else is changed.")
        else:
            return job  # The host cannot be asked right now; keep the last known phase.
        if job["phase"] in FINISHED:
            self._discard(job)
        return self._save(job)

    @staticmethod
    def view(job):
        return {"ok": job["phase"] not in {"failed", "recovery_required"}, **{key: job.get(key, IDLE[key]) for key in IDLE}}

    def _discard(self, job):
        for name in ("backup.gz", "restore.dump"):
            (self.root / job["job_id"] / name).unlink(missing_ok=True)

    async def start(self, file_id, job_id) -> dict:
        """Begin one restore. The same job ID returns the job it already names."""
        if existing := self._load(job_id):
            return await self.status(existing["job_id"])
        refused = lambda error: {"ok": False, **IDLE, "job_id": job_id, "phase": "failed", "error": error}
        if self.protocol.engine != "postgres":
            return refused("Restore runs on the server's PostgreSQL database. This is a local SQLite installation.")
        latest = await self.status()
        if latest["phase"] not in FINISHED or self.live:
            return refused("Another restore is still running.")
        if latest["phase"] == "recovery_required":
            return refused("The last restore needs to be checked on the server before another one starts.")
        job = self._save({**IDLE, "job_id": job_id, "phase": "preparing", "file_id": file_id, "created": time.time()})
        self.live[job_id] = asyncio.create_task(self._prepare(job))
        self.live[job_id].add_done_callback(lambda _: self.live.pop(job_id, None))
        return self.view(job)

    async def _prepare(self, job):
        try:
            entry = next((e for e in await self.protocol.backups() if e["id"] == job["file_id"]), None)
            if entry is None:
                raise Stage("download", "That backup is no longer in Drive.")
            job["name"] = entry["name"]
            self._save(job)
            if not entry["name"].startswith("octavius-postgres-"):
                raise Stage("download", "That backup is not a PostgreSQL backup.")
            if not entry["sha256"]:
                raise Stage("integrity", "That backup has no recorded hash, so it cannot be verified.")
            folder = self.root / job["job_id"]
            if shutil.disk_usage(folder).free < entry["bytes"] * 8 + 2 * 1024 ** 3:
                raise Stage("download", "There is not enough free disk to unpack this backup.")
            packed, dump = folder / "backup.gz", folder / "restore.dump"
            await self._download(entry, packed)
            digest = await asyncio.to_thread(self._unpack, packed, dump)
            packed.unlink(missing_ok=True)
            listing = await _run("pg_restore", "--list", str(dump), timeout=300)
            if "TABLE DATA" not in listing:
                raise Stage("integrity", "The backup holds no table data.")
            job["submitted"] = True   # Written first: after this line the host may already have acted.
            self._save(job)
            reply = await broker_request({"action": "octavius_restore", "operation_id": job["job_id"], "path": str(dump),
                                          "sha256": digest, "database": self.protocol.url.database})
            self._merge(job, reply)
        except Stage as failure:
            self._fail(job, failure.error)
        except httpx.HTTPError as exc:
            self._fail(job, f"The download from Drive failed ({type(exc).__name__}).")
        except (OSError, EOFError, RuntimeError, ValueError) as exc:
            logger.exception("octavius_restore_prepare_failed")
            self._fail(job, f"The backup could not be prepared: {str(exc)[:300] or type(exc).__name__}")

    def _fail(self, job, error):
        if job.get("submitted"):
            return
        self._discard(job)
        self._save({**job, "phase": "failed", "error": error + " Nothing was changed."})

    async def _download(self, entry, target):
        token = await self.protocol._token()
        digest = hashlib.sha256()
        async with self.protocol._client() as client:
            async with client.stream("GET", f"{DRIVE}/files/{entry['id']}", params={"alt": "media"},
                                     headers={"Authorization": f"Bearer {token}"}) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise _drive_failure(response, "download", "Drive refused the download")
                with target.open("wb") as out:
                    async for block in response.aiter_raw(CHUNK):
                        digest.update(block)
                        out.write(block)
        if digest.hexdigest() != entry["sha256"]:
            raise Stage("integrity", "The downloaded backup does not match the hash recorded when it was made.")

    @staticmethod
    def _unpack(packed, dump):
        digest = hashlib.sha256()
        with gzip.open(packed, "rb") as source, dump.open("wb") as out:
            while block := source.read(CHUNK):
                digest.update(block)
                out.write(block)
        return digest.hexdigest()
