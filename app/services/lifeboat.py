"""LIFEBOAT PROTOCOL: the read-only host resource watch.

Reads disk and inode use for the filesystem that holds the data directory, plus
host memory and swap from /proc/meminfo. The backend container shares the host
root filesystem and kernel, so these are the host's numbers. `assess` adds what
Docker could give back.

The level is the worst of disk, inodes and memory. Clearing garbage is a host
broker action (`reclaim`), reached through lifeboat_protocol or the watch.
"""

import asyncio
import os
import time
from pathlib import Path

import httpx

from app.config import _DATA_DIR, settings

LEVELS = ("healthy", "watch", "critical")
GB = 1024 ** 3


def _level(pct: float | None, watch: float, critical: float) -> str:
    if pct is None:
        return "healthy"
    return "critical" if pct >= critical else "watch" if pct >= watch else "healthy"


def _meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    values = {}
    for line in path.read_text().splitlines():
        key, _, rest = line.partition(":")
        if rest.strip().endswith("kB"):
            values[key] = int(rest.split()[0]) * 1024
    return values


def scan(target: Path | None = None, meminfo: Path = Path("/proc/meminfo")) -> dict:
    target = target or (_DATA_DIR if _DATA_DIR.exists() else Path("/"))
    readings: dict = {"filesystem": str(target)}
    detail = []
    try:
        fs = os.statvfs(target)
        total, free = fs.f_blocks * fs.f_frsize, fs.f_bavail * fs.f_frsize
        readings.update(disk_total_gb=round(total / GB, 1), disk_free_gb=round(free / GB, 1),
                        disk_pct=round(100 * (1 - free / total), 1) if total else None)
        if fs.f_files:
            readings["inode_pct"] = round(100 * (1 - fs.f_favail / fs.f_files), 1)
    except (AttributeError, OSError) as exc:
        detail.append(f"Disk could not be read: {type(exc).__name__}.")
    try:
        mem = _meminfo(meminfo)
        total, available = mem["MemTotal"], mem["MemAvailable"]
        readings.update(mem_total_gb=round(total / GB, 1), mem_available_gb=round(available / GB, 1),
                        mem_pct=round(100 * (1 - available / total), 1))
        if mem.get("SwapTotal"):
            readings["swap_pct"] = round(100 * (1 - mem.get("SwapFree", 0) / mem["SwapTotal"]), 1)
    except (OSError, KeyError, ValueError, ZeroDivisionError) as exc:
        detail.append(f"Memory could not be read: {type(exc).__name__}.")
    if "disk_pct" not in readings and "mem_pct" not in readings:
        return {"status": "error", "level": "unknown", "by_resource": {}, "pressed": [], "readings": readings,
                "summary": "The host could not be read.", "recommendation": "", "target_free_gb": 0,
                "detail": " ".join(detail)}

    by_resource = {
        "disk": _level(readings.get("disk_pct"), settings.lifeboat_disk_watch_pct, settings.lifeboat_disk_critical_pct),
        "inodes": _level(readings.get("inode_pct"), settings.lifeboat_disk_watch_pct, settings.lifeboat_disk_critical_pct),
        "memory": _level(readings.get("mem_pct"), settings.lifeboat_memory_watch_pct, settings.lifeboat_memory_critical_pct),
    }
    level = max(by_resource.values(), key=LEVELS.index)
    pressed = [name for name, value in by_resource.items() if value != "healthy"]
    target_free = 0.0
    if "disk_total_gb" in readings:
        target_free = round(max(0.0, readings["disk_total_gb"] * (1 - settings.lifeboat_disk_watch_pct / 100)
                                - readings["disk_free_gb"]), 1)
    parts = []
    if "disk_pct" in readings:
        parts.append(f"Disk {readings['disk_pct']}%, {readings['disk_free_gb']} GB free of {readings['disk_total_gb']} GB")
    if "inode_pct" in readings:
        parts.append(f"inodes {readings['inode_pct']}%")
    if "mem_pct" in readings:
        parts.append(f"memory {readings['mem_pct']}% ({readings['mem_available_gb']} GB available)")
    if "memory" in pressed and len(pressed) == 1:
        recommendation = "Memory pressure: find the container using the memory and restart that one. Disk reclamation will not help."
    elif level == "critical":
        recommendation = "Reclaim garbage now: Docker build cache, stopped containers, dangling images, journald over 100 MB, and outputs past 24 hours."
    elif level == "watch":
        recommendation = f"Plan a reclamation to free about {target_free} GB, with the owner's approval."
    else:
        recommendation = ""
    return {"status": "ok", "level": level, "by_resource": by_resource, "pressed": pressed, "readings": readings,
            "summary": "; ".join(parts) + ".", "recommendation": recommendation, "target_free_gb": target_free,
            "detail": " ".join(detail)}


async def read() -> dict:
    return await asyncio.to_thread(scan)


_docker = {"at": 0.0, "gb": None}


def _garbage(usage: dict) -> int:
    """Bytes a Lifeboat cleanup would free: what the host's reclaim action removes, and nothing else."""
    cache = sum(b.get("Size", 0) for b in usage.get("BuildCache") or [] if not b.get("InUse") and not b.get("Shared"))
    images = sum(max(0, i.get("Size", 0) - max(0, i.get("SharedSize", 0))) for i in usage.get("Images") or []
                 if i.get("Containers") == 0 and not i.get("RepoTags") and not i.get("RepoDigests"))
    stopped = sum(c.get("SizeRw") or 0 for c in usage.get("Containers") or [] if c.get("State") in {"exited", "dead", "created"}
                  and "com.docker.compose.project" not in (c.get("Labels") or {}))
    return cache + images + stopped


async def docker_reclaimable_gb() -> float | None:
    """None when Docker cannot be asked, never a false zero. The survey is slow, so it is kept ten minutes."""
    if _docker["gb"] is not None and time.monotonic() - _docker["at"] < 600:
        return _docker["gb"]
    try:
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
                                     base_url="http://docker", timeout=20, trust_env=False) as client:
            reply = await client.get("/system/df")
            reply.raise_for_status()
            _docker.update(at=time.monotonic(), gb=round(_garbage(reply.json()) / GB, 1))
            return _docker["gb"]
    except (httpx.HTTPError, OSError, ValueError, NotImplementedError):
        return None


async def assess() -> dict:
    report, reclaimable = await asyncio.gather(read(), docker_reclaimable_gb())
    if reclaimable is not None:
        report["readings"]["docker_reclaimable_gb"] = reclaimable
    return report
