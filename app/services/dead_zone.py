"""DEAD ZONE PROTOCOL: keep working, honestly, when the server has no internet.

While it is active, tools that need the internet disappear and every agent is told why, so a
local model is not left calling web search into a void. Local memory, files and records stay.

`dead_zone_mode`: auto probes, on forces it, off disables it. The probe never delays a turn: a
turn reads the last verdict and a stale one is refreshed behind it. Offline is declared only
when two independent hosts both fail twice in a row, so one provider's outage is not mistaken
for a lost connection.
"""
import asyncio
import logging
import time

import httpx

from app.config import settings

logger = logging.getLogger(__name__)
PROBES = ("https://api.anthropic.com", "https://www.cloudflare.com")
FRESH_SECONDS = 60

NOTICE = ("DEAD ZONE PROTOCOL IS ACTIVE: this server has no internet connection right now. Tools that need the "
          "internet, and background workers, are withdrawn. Work from memory, local records and files. Say plainly "
          "what cannot be done until the connection returns, and never present remembered facts as freshly checked.")


async def _reachable(client, url) -> bool:
    try:
        await client.head(url)  # Any HTTP answer at all proves the connection.
        return True
    except httpx.HTTPError:
        return False


class DeadZone:
    def __init__(self, transport=None):
        self.transport = transport
        self.offline, self.misses, self.checked, self.task = False, 0, None, None

    async def probe(self):
        async with httpx.AsyncClient(timeout=4, transport=self.transport, trust_env=False) as client:
            online = any(await asyncio.gather(*(_reachable(client, url) for url in PROBES)))
        self.misses = 0 if online else self.misses + 1
        was, self.offline = self.offline, self.misses >= 2
        # A first miss is confirmed on the next turn rather than a minute later.
        self.checked = None if self.misses == 1 else time.monotonic()
        if was != self.offline:
            logger.warning("dead_zone_engaged" if self.offline else "dead_zone_lifted")

    def active(self) -> bool:
        mode = settings.dead_zone_mode
        if mode == "on":
            return True
        if mode == "off" or not settings.external_integrations_enabled:
            return False
        stale = self.checked is None or time.monotonic() - self.checked > FRESH_SECONDS
        if stale and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self.probe())
        return self.offline
