"""The Lifeboat and Doormat watches that n8n polls. Silent until something changes.

A watch wakes Orion on an edge: things got worse, got better, recovered, or have stayed bad for
a day. The new level is recorded only once Orion has really been given the message, so a failed
hand-over is retried on the next poll instead of being lost. A first reading that is already
bad is reported too.

For a critically full disk the garbage is cleared first and reported after, because a disk that
fills at four in the morning does not wait for an answer.

Orion Spark, Orion's extension on the host, reports here when its own cleanup leaves the disk under
its free-space target. Obsolete images go at once, and Orion tells the owner as his own work.
"""
import asyncio
import json
import logging
import time
from uuid import uuid4

from app.config import _DATA_DIR, settings
from app.services.coordination_budget import CoordinationError
from app.services.host_operations import completed_operation

logger = logging.getLogger(__name__)
RANK = {"healthy": 0, "watch": 1, "unknown": 1, "critical": 2}
REMIND_SECONDS = 24 * 3600
CONFIRM_SECONDS = 20

LIFEBOAT = {
    "recovered": "The server's resources are back to normal. Tell the owner in one line with the numbers. Do nothing else.",
    "improved": "Pressure on the server eased but is not gone. Tell the owner in one line with the numbers and what remains.",
    "reminder": "The server has been under pressure for a day. Remind the owner briefly with the numbers and the recommendation.",
    "worse": ("The server crossed into resource pressure. Tell the owner the numbers and what you propose, then wait for "
              "their answer before clearing anything."),
    "critical": ("The server is critically short of resources. If `reclaimed` is present, garbage was already cleared "
                 "automatically: say so plainly, with what it freed and what is still pressed. If pressure remains, look at "
                 "lifeboat_protocol(action=assess, hot_spots=true) and give the owner the breakdown and a decision to make. "
                 "Do not delete anything else yourself."),
    "unknown": "The server's resources could not be read, so this watch is blind. Tell the owner in one line and find out why.",
}
STORAGE = {
    "cleaned": ("Spark, your own watchdog on the host, found the disk under its free-space target, and you cleared obsolete "
                "Docker images. `cleared.removed` is what went and `readings` is the disk now. Tell the owner in one or two "
                "lines, as your own work. Ask for nothing."),
    "short": ("Spark, your own watchdog on the host, found the disk under its free-space target. What is safe to clear is "
              "already cleared: `spark_actions` and `cleared` say what. It was not enough. Find what fills the disk with "
              "lifeboat_protocol(action=assess, hot_spots=true), then tell the owner briefly what you cleared, what takes the "
              "space, and the one decision you need. Offer `cleared.ask` images by name and size. Delete nothing else yourself."),
}
DOORMAT = {
    "recovered": "The domain is healthy again. Tell the owner in one line.",
    "improved": "The domain problem eased but is not gone. Tell the owner in one line what remains.",
    "reminder": "The domain problem below has been open for a day. Remind the owner briefly with the reasons and the next step.",
    "worse": "The domain needs attention. Tell the owner the reasons and the next step. Change nothing without them.",
    "critical": ("The server's domain is failing or about to. Check doormat_protocol(action=status), then tell the owner "
                 "what is broken, since when, and whether you propose the Spare Key. Change nothing without them."),
}


def edge(saved, level, now) -> str:
    """Why this reading is worth a message, or an empty string."""
    previous = saved.get("level", "healthy")
    if level == previous:
        return "reminder" if level != "healthy" and now - saved.get("told_at", 0) >= REMIND_SECONDS else ""
    if level == "healthy":
        return "recovered"
    if level in {"unknown", "critical"}:
        return level
    return "worse" if RANK[level] > RANK[previous] else "improved"


class HostWatch:
    def __init__(self, admissions, path=None):
        self.admissions, self.path = admissions, path or _DATA_DIR / "host_watch.json"
        self.lock = asyncio.Lock()

    def _load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, state):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(self.path)

    async def _deliver(self, state, name, owner):
        """Hand the pending message to Orion; its level counts as told only if that succeeds."""
        from app.schemas.trigger import TriggerRequest
        pending = state[name]["pending"]
        try:
            await self.admissions.start(owner, "orion", TriggerRequest(
                payload=pending["payload"], output_mode="push", idempotency_key=pending["key"]))
        except CoordinationError as exc:
            logger.error("host_watch_unreported", extra={"watch": name, "code": exc.code})
            return False
        state[name] = {"level": pending["payload"]["level"], "told_at": time.time()}
        self._save(state)
        return True

    async def run(self, name, scan, instructions, *, prepare=None, owner=1) -> dict:
        async with self.lock:
            state = self._load()
            state.setdefault(name, {})
            if state[name].get("pending") and not await self._deliver(state, name, owner):
                return {"level": state[name]["pending"]["payload"]["level"], "reported": False}
            report = await scan()
            reason = edge(state[name], report["level"], time.time())
            if reason in {"worse", "critical", "unknown"}:
                # One bad reading can be a blip. Look twice before waking anyone.
                await asyncio.sleep(CONFIRM_SECONDS)
                report = await scan()
                reason = edge(state[name], report["level"], time.time())
            if not reason:
                return {"level": report["level"], "reported": False}
            extra = await prepare(report) if prepare else {}
            payload = {"type": f"{name}_watch", "job": f"{name.capitalize()} Protocol", "reason": reason,
                       "previous_level": state[name].get("level", "healthy"), **report, **extra,
                       "instruction": instructions.get(reason, instructions["critical"])}
            state[name]["pending"] = {"key": f"{name}-watch-{uuid4().hex}", "payload": payload}
            self._save(state)
            return {"level": report["level"], "reason": reason, "reported": await self._deliver(state, name, owner)}

    async def lifeboat(self):
        from app.services.lifeboat import read, scan
        async with self.lock:
            # Images already cleared for Spark are reported even if the disk has room again.
            state = self._load()
            if state.get("storage", {}).get("pending"):
                await self._deliver(state, "storage", 1)

        async def prepare(report):
            disk = {report["by_resource"].get("disk"), report["by_resource"].get("inodes")}
            if "critical" not in disk or not settings.lifeboat_auto_reclaim:
                return {}
            # The host checks for itself that it is critical before it clears anything unattended.
            cleared = await completed_operation({"action": "reclaim", "autonomous": True}, uuid4().hex, seconds=240)
            return {"reclaimed": cleared, "after": await asyncio.to_thread(scan)}
        return await self.run("lifeboat", read, LIFEBOAT, prepare=prepare)

    async def storage(self, free, target, actions, *, owner=1) -> dict:
        """A shortage Spark could not clear. `handled` is true once nothing is left for Spark to tell the owner."""
        from app.services import server_images
        from app.services.lifeboat import scan
        async with self.lock:
            state = self._load()
            state.setdefault("storage", {})
            if state["storage"].get("pending") and not await self._deliver(state, "storage", owner):
                return {"handled": False, "removed": 0}
            cleared = await server_images.clear_obsolete() if settings.lifeboat_auto_reclaim else {"removed": []}
            now = await asyncio.to_thread(scan)
            used = now["readings"].get("disk_pct")
            level = "healthy" if used is not None and 100 - used >= target else "short"
            count, saved = len(cleared["removed"]), state["storage"]
            known = saved.get("level") == "short" and time.time() - saved.get("told_at", 0) < REMIND_SECONDS
            if not count and (level == "healthy" or known):
                return {"handled": True, "removed": 0}
            state["storage"]["pending"] = {"key": f"storage-watch-{uuid4().hex}", "payload": {
                "type": "storage_watch", "job": "Orion Spark", "level": level, "free_percent_found": round(free, 1),
                "target_free_percent": target, "readings": now["readings"], "spark_actions": actions, "cleared": cleared,
                "instruction": STORAGE["cleaned" if level == "healthy" else "short"]}}
            self._save(state)
            return {"handled": await self._deliver(state, "storage", owner), "removed": count}

    async def doormat(self):
        from app.services.doormat import DoormatProtocol
        return await self.run("doormat", DoormatProtocol().scan, DOORMAT)
