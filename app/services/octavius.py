"""OCTAVIUS PROTOCOL: a verified copy of the database, stored in the owner's Google Drive.

Whether a backup exists is read from Drive, never from a local note, because a
local note would survive the very failures it is meant to catch.

A run stops at the first failing stage and names it:
  snapshot  - the database dump could not be taken
  integrity - the dump did not verify; this is about the LIVE database
  google    - no Google connection with Drive access
  upload    - Drive refused or dropped the upload
  confirm   - Drive's stored size or hash does not match what was sent

PostgreSQL is dumped with `pg_dump -Fc` and verified with `pg_restore --list`.
SQLite (local development) uses the online backup API and `PRAGMA integrity_check`.
runtime_state.json and the managed configuration hold credentials and are never
uploaded. Restore is in services/octavius_restore.py. See docs/PROTOCOLS.md.
"""

import asyncio
import gzip
import hashlib
import logging
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy.engine import make_url

from app.config import _DATA_DIR, settings
from app.services.google_auth import GoogleToken

logger = logging.getLogger(__name__)

DRIVE = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
PREFIX = "octavius-"
CHUNK = 8 * 1024 * 1024  # Drive requires multiples of 256 KiB for all but the last chunk.
LOCK_STALE_SECONDS = 3 * 3600


class Stage(Exception):
    def __init__(self, stage: str, error: str):
        super().__init__(error)
        self.stage, self.error = stage, error


def _mb(size: int) -> float:
    return round(size / 1_048_576, 1)


def _drive_failure(resp, stage: str, what: str) -> Stage:
    """A failed Drive call, with Google's own reason. A disabled API and a rejected token need
    different fixes from the owner, and "reconnect" fixes neither a disabled API nor a full Drive."""
    try:
        error = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        error = {}
    reasons = {str(d.get("reason", "")) for d in error.get("details") or [] if isinstance(d, dict)}
    reasons |= {str(e.get("reason", "")) for e in error.get("errors") or [] if isinstance(e, dict)}
    message = str(error.get("message", ""))[:300]
    if reasons & {"SERVICE_DISABLED", "accessNotConfigured"}:
        return Stage("google_api", "The Google Drive API is disabled in the Google Cloud project that owns "
                     "SPEDA's OAuth client. Enable it in that project (APIs & Services > Library > Google "
                     f"Drive API); reconnecting will not help. Google said: {message}")
    if resp.status_code == 401:
        return Stage("google", "Google rejected the stored token (401). Reconnect Google in Settings > Connections.")
    return Stage(stage, f"{what} ({resp.status_code})" + (f": {message}" if message else "."))


@contextmanager
def _exclusive(path: Path):
    """One backup at a time across processes. A lock older than three hours is abandoned."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - path.stat().st_mtime > LOCK_STALE_SECONDS:
            path.unlink(missing_ok=True)
    except FileNotFoundError:
        pass
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Stage("busy", "A backup is already running.") from None
    os.close(fd)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


async def _run(*argv: str, env: dict | None = None, timeout: float = 1800) -> str:
    proc = await asyncio.create_subprocess_exec(
        *argv, env={**os.environ, **(env or {})},
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"{argv[0]} timed out after {int(timeout)}s") from None
    if proc.returncode:
        raise RuntimeError(f"{argv[0]} exited {proc.returncode}: {err.decode(errors='replace')[-300:]}")
    return out.decode(errors="replace")


class OctaviusProtocol:
    """Backup, status and listing. Instances hold no state; Drive is the source of truth."""

    def __init__(self, token_provider=None, transport: httpx.AsyncBaseTransport | None = None,
                 database_url: str | None = None):
        self.tokens = token_provider or GoogleToken()
        self.transport = transport
        self.url = make_url(database_url or settings.database_url)

    @property
    def engine(self) -> str:
        return "postgres" if self.url.get_backend_name().startswith("postgres") else "sqlite"

    # ── Snapshot ──────────────────────────────────────────────────────────────

    async def snapshot(self, dest: Path) -> None:
        if self.engine == "postgres":
            env = {"PGHOST": self.url.host or "localhost", "PGPORT": str(self.url.port or 5432),
                   "PGUSER": self.url.username or "", "PGDATABASE": self.url.database or ""}
            if self.url.password:
                env["PGPASSWORD"] = self.url.password
            try:
                await _run("pg_dump", "--format=custom", "--no-owner", "--file", str(dest), env=env)
            except (OSError, RuntimeError) as exc:
                raise Stage("snapshot", str(exc)) from exc
            try:
                listing = await _run("pg_restore", "--list", str(dest), timeout=300)
            except (OSError, RuntimeError) as exc:
                raise Stage("integrity", f"The dump does not read back: {exc}") from exc
            if "TABLE DATA" not in listing:
                raise Stage("integrity", "The dump reads back with no table data.")
            return
        source = Path(self.url.database or "")
        if not source.is_file():
            raise Stage("snapshot", f"SQLite database not found at {source}")

        def copy():
            # A connection's own `with` only ends the transaction; an open handle keeps Windows from deleting the file.
            with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src, closing(sqlite3.connect(dest)) as out:
                src.backup(out)
            with closing(sqlite3.connect(dest)) as check:
                return check.execute("PRAGMA integrity_check").fetchone()[0]
        try:
            verdict = await asyncio.to_thread(copy)
        except sqlite3.Error as exc:
            raise Stage("snapshot", str(exc)) from exc
        if verdict != "ok":
            raise Stage("integrity", f"integrity_check: {verdict[:200]}")

    # ── Drive ─────────────────────────────────────────────────────────────────

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=120.0, transport=self.transport)

    async def _token(self) -> str:
        token = await self.tokens.get()
        if not token:
            raise Stage("google", "Google is not connected. Reconnect it in Settings > Connections.")
        return token

    async def _folder(self, client, token: str, create: bool) -> str | None:
        name = settings.octavius_drive_folder.replace("\\", "\\\\").replace("'", "\\'")
        resp = await client.get(f"{DRIVE}/files", headers={"Authorization": f"Bearer {token}"}, params={
            "q": f"name = '{name}' and mimeType = '{FOLDER_MIME}' and trashed = false",
            "fields": "files(id)", "spaces": "drive"})
        if resp.status_code != 200:
            raise _drive_failure(resp, "google", "Drive listing failed")
        if files := resp.json().get("files"):
            return files[0]["id"]
        if not create:
            return None
        resp = await client.post(f"{DRIVE}/files", headers={"Authorization": f"Bearer {token}"},
                                 json={"name": settings.octavius_drive_folder, "mimeType": FOLDER_MIME},
                                 params={"fields": "id"})
        if resp.status_code not in (200, 201):
            raise _drive_failure(resp, "upload", "Could not create the Drive folder")
        return resp.json()["id"]

    async def _list(self, client, token: str) -> list[dict]:
        folder = await self._folder(client, token, create=False)
        if folder is None:
            return []
        resp = await client.get(f"{DRIVE}/files", headers={"Authorization": f"Bearer {token}"}, params={
            "q": f"'{folder}' in parents and trashed = false and name contains '{PREFIX}'",
            "fields": "files(id,name,size,createdTime,appProperties)",
            "orderBy": "createdTime desc", "pageSize": 200, "spaces": "drive"})
        if resp.status_code != 200:
            raise _drive_failure(resp, "google", "Drive listing failed")
        entries = []
        for item in resp.json().get("files", []):
            size = int(item.get("size") or 0)
            entries.append({"id": item["id"], "name": item["name"], "bytes": size, "mb": _mb(size),
                            "created": item.get("createdTime", ""),
                            "sha256": (item.get("appProperties") or {}).get("sha256", "")})
        return entries

    async def _upload(self, client, token: str, path: Path, name: str, folder: str, digest: str) -> str:
        size = path.stat().st_size
        start = await client.post(UPLOAD, params={"uploadType": "resumable", "fields": "id"},
            headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "application/gzip",
                     "X-Upload-Content-Length": str(size)},
            json={"name": name, "parents": [folder],
                  "appProperties": {"sha256": digest, "engine": self.engine, "protocol": "octavius"}})
        session = start.headers.get("location")
        if start.status_code != 200 or not session:
            raise _drive_failure(start, "upload", "Drive refused the upload")
        sent = 0
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                end = sent + len(chunk) - 1
                headers = {"Content-Range": f"bytes {sent}-{end}/{size}" if chunk else f"bytes */{size}"}
                resp = await client.put(session, content=chunk, headers=headers)
                if resp.status_code in (200, 201):
                    return resp.json()["id"]
                if resp.status_code != 308:
                    raise Stage("upload", f"Drive rejected a chunk ({resp.status_code}).")
                # Drive reports what it holds; resume from there rather than from our own count.
                held = resp.headers.get("range", "")
                sent = int(held.rsplit("-", 1)[1]) + 1 if held else 0
                handle.seek(sent)
                if not chunk:
                    raise Stage("upload", "Drive did not finish the file.")

    async def _confirm(self, client, token: str, file_id: str, size: int, digest: str) -> None:
        resp = await client.get(f"{DRIVE}/files/{file_id}", headers={"Authorization": f"Bearer {token}"},
                                params={"fields": "size,appProperties"})
        if resp.status_code != 200:
            raise _drive_failure(resp, "confirm", "Drive would not confirm the upload")
        body = resp.json()
        if int(body.get("size") or -1) != size or (body.get("appProperties") or {}).get("sha256") != digest:
            raise Stage("confirm", "Drive holds a different size or hash than was uploaded.")

    async def _prune(self, client, token: str) -> int:
        keep = max(settings.octavius_keep, 1)
        retired = 0
        for entry in (await self._list(client, token))[keep:]:
            resp = await client.patch(f"{DRIVE}/files/{entry['id']}", json={"trashed": True},
                                      headers={"Authorization": f"Bearer {token}"})
            retired += resp.status_code == 200
        return retired

    # ── Public operations ─────────────────────────────────────────────────────

    async def backup(self, reason: str = "manual") -> dict:
        started = time.monotonic()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        suffix = "dump" if self.engine == "postgres" else "db"
        name = f"{PREFIX}{self.engine}-{stamp}.{suffix}.gz"
        try:
            with _exclusive(_DATA_DIR / "octavius.lock"), tempfile.TemporaryDirectory(prefix="octavius-") as work:
                raw, packed = Path(work) / f"snapshot.{suffix}", Path(work) / name
                await self.snapshot(raw)

                def pack():
                    digest = hashlib.sha256()
                    with raw.open("rb") as src, gzip.open(packed, "wb", compresslevel=6) as out:
                        shutil.copyfileobj(src, out, CHUNK)
                    with packed.open("rb") as done:
                        for block in iter(lambda: done.read(CHUNK), b""):
                            digest.update(block)
                    return digest.hexdigest()
                digest = await asyncio.to_thread(pack)
                size = packed.stat().st_size
                token = await self._token()
                async with self._client() as client:
                    folder = await self._folder(client, token, create=True)
                    file_id = await self._upload(client, token, packed, name, folder, digest)
                    await self._confirm(client, token, file_id, size, digest)
                    retired = await self._prune(client, token)
        except Stage as failure:
            logger.error("octavius_backup_failed", extra={"stage": failure.stage, "reason": reason})
            return {"ok": False, "stage": failure.stage, "error": failure.error}
        except httpx.HTTPError as exc:
            logger.error("octavius_backup_failed", extra={"stage": "upload", "reason": reason})
            return {"ok": False, "stage": "upload", "error": f"Drive request failed: {type(exc).__name__}"}
        logger.info("octavius_backup_complete", extra={"bytes": size, "reason": reason})
        return {"ok": True, "name": name, "id": file_id, "bytes": size, "mb": _mb(size), "sha256": digest,
                "engine": self.engine, "retired": retired, "seconds": round(time.monotonic() - started, 1)}

    async def backups(self) -> list[dict]:
        token = await self._token()
        async with self._client() as client:
            return await self._list(client, token)

    async def status(self) -> dict:
        state = {"enabled": True, "engine": self.engine, "count": 0, "latest": None,
                 "age_hours": None, "stale": True, "detail": ""}
        try:
            entries = await self.backups()
        except (Stage, httpx.HTTPError) as exc:
            state["detail"] = exc.error if isinstance(exc, Stage) else "Drive could not be reached."
            return state
        state["count"] = len(entries)
        if not entries:
            state["detail"] = "No backup exists in Drive."
            return state
        latest = entries[0]
        state["latest"] = latest
        try:
            created = datetime.fromisoformat(latest["created"].replace("Z", "+00:00"))
            state["age_hours"] = round((datetime.now(timezone.utc) - created).total_seconds() / 3600, 1)
            state["stale"] = state["age_hours"] > settings.octavius_stale_hours
        except ValueError:
            state["detail"] = "The newest backup has no readable creation time."
        if state["stale"] and not state["detail"]:
            state["detail"] = f"The newest backup is older than {settings.octavius_stale_hours} hours."
        return state


ORION_ON_FAILURE = ("Tonight's scheduled Octavius backup failed at the stage named above. Find out why with your "
                    "host tools, fix it if that is within your authority, and retry with octavius_protocol. Then "
                    "tell the owner briefly what broke, what you did, and whether a verified backup now exists.")


async def nightly(protocol: OctaviusProtocol, admissions, owner: int = 1) -> dict:
    """n8n's nightly backup. Silent when Drive confirms it; a failure goes to Orion, who tells the owner."""
    try:
        result = await protocol.backup(reason="schedule")
    except Exception as exc:  # anything backup() did not classify is still a failed night
        logger.exception("octavius_nightly_unexpected")
        result = {"ok": False, "stage": "unexpected", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    if result.get("ok"):
        return {"ok": True, **{key: result.get(key) for key in ("name", "mb", "retired", "seconds")}}
    from app.schemas.trigger import TriggerRequest
    from app.services.coordination_budget import CoordinationError
    payload = {"type": "octavius_failure", "job": "Octavius Protocol", "failed_stage": result.get("stage"),
               "error": str(result.get("error", ""))[:1500], "instruction": ORION_ON_FAILURE}
    night = datetime.now(timezone.utc).strftime("%Y%m%d")
    try:
        await admissions.start(owner, "orion", TriggerRequest(payload=payload, output_mode="push",
                                                              idempotency_key=f"octavius-failure-{night}"))
    except CoordinationError as exc:
        logger.error("octavius_failure_unreported", extra={"code": exc.code})
        return {"ok": False, "stage": result.get("stage"), "reported": False}
    return {"ok": False, "stage": result.get("stage"), "reported": True}
