"""Render stored instants the way an agent must read them: in the owner's zone, offset included.

Every timestamp column stores naive UTC. Shown to a model as a bare ISO string, a
03:04 Istanbul message reads as "00:04", and the agent then reasons about the
wrong night. Anything a model reads goes through here.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def owner_iso(value, tz: str | None) -> str:
    """'2026-12-11T03:04+03:00' for a stored UTC instant; '' for nothing."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        zone = ZoneInfo(tz or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return value.astimezone(zone).isoformat(timespec="minutes")
