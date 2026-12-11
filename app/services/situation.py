"""The owner's current situation, read before an agent says anything.

A good assistant glances at the calendar and how the owner has been sleeping before
answering, instead of asking. This module runs a small fixed set of read-only
situational reads through the registry's normal authorization path, so an agent only
sees what it is already allowed to read. Results are cached briefly per owner, and a
read that is slow or unavailable is simply left out.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import logging
from time import monotonic
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TTL_SECONDS = 600
READ_SECONDS = 4.0
MAX_CHARS = 2500


def _reads(now):
    start = now.astimezone(timezone.utc).replace(microsecond=0)
    return (
        ("calendar_list_events", "calendar for the next 36 hours (plans, not proof of attendance)",
         {"time_min": start.isoformat().replace("+00:00", "Z"),
          "time_max": (start + timedelta(hours=36)).isoformat().replace("+00:00", "Z"), "max_results": 15}),
        ("health_data", "last 7 days of sleep, steps and exercise",
         {"metrics": ["sleep_session", "steps", "exercise_session"], "range": "7d", "granularity": "daily"}),
    )


class Situation:
    def __init__(self, registry):
        self.registry = registry
        self.cache: dict[tuple, tuple[float, str]] = {}

    def _authorized(self, context, original):
        names = getattr(self.registry, "_mcp_original_names", {})
        for tool in self.registry.list_tools(context, include_deferred=True):
            name = tool["name"]
            if name == original or names.get(name) == original:
                return name
        return None

    async def _read(self, context, original, args):
        # Per agent: a cached read must never reach an agent that is not authorized for it.
        key = (context.user_id, getattr(context, "agent_id", ""), original)
        name = self._authorized(context, original)  # checked on every turn, cached or not
        if not name:
            return None
        hit = self.cache.get(key)
        if hit and monotonic() - hit[0] < TTL_SECONDS:
            return hit[1]
        try:
            async with asyncio.timeout(READ_SECONDS):
                text = str(await self.registry.execute(name, args, context))
        except Exception as exc:
            logger.info("situation_read_skipped", extra={"request_id": context.request_id, "tool": original,
                                                         "reason": getattr(exc, "code", type(exc).__name__)})
            return None
        text = text[:MAX_CHARS]
        self.cache[key] = (monotonic(), text)
        return text

    async def _whereabouts(self, context):
        """Where the live location puts the owner among their saved places, if it was shared."""
        skill = getattr(self.registry, "_skills", {}).get("known_places")
        if skill is None or not self._authorized(context, "known_places"):
            return None
        try:
            async with asyncio.timeout(READ_SECONDS):
                packet = await skill.context_data(context)
        except Exception as exc:
            logger.info("situation_read_skipped", extra={"request_id": context.request_id, "tool": "known_places",
                                                         "reason": getattr(exc, "code", type(exc).__name__)})
            return None
        if not packet:
            return None
        lines = [packet.get("owner_location", "")]
        if packet.get("device_area_label"):
            lines.append(f"Device area: {packet['device_area_label']}")
        if packet.get("accuracy_m") is not None:
            lines.append(f"Accuracy: ~{packet['accuracy_m']} m")
        return "\n".join(line for line in lines if line)

    async def snapshot(self, context) -> str:
        """A compact <now> block, or "" when nothing could be read."""
        try:
            zone = ZoneInfo(context.timezone)
        except Exception:
            zone = timezone.utc
        now = datetime.now(zone)
        reads = _reads(now)
        where, *results = await asyncio.gather(self._whereabouts(context),
                                               *(self._read(context, original, args) for original, _, args in reads))
        parts = [f"Local time: {now.strftime('%A %Y-%m-%d %H:%M')} ({context.timezone})"]
        if where:
            # Evidence of where the owner is comes first; the calendar only says what was planned.
            parts.append(f"## where the owner is right now (live location)\n{where}")
        for (original, label, _), text in zip(reads, results):
            if text:
                parts.append(f"## {label}\n{text}")
        if len(parts) == 1:
            return ""
        return "\n".join(parts)
