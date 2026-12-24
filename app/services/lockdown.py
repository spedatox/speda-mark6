"""LOCKDOWN PROTOCOL: seal the server's inbound side when the owner believes it is compromised.

The host broker does the work (scripts/orion_host_ops.py): it drops new and existing SSH and
the raw app port for IPv4 and IPv6, on the host's own path and Docker's. HTTPS and everything
outbound stay up. The app reaches the broker over a local socket, so sealing SSH can never cut
off the way to lift it, and a timer on the host lifts it even if the app is down.

State is read from the host every time. A flag kept here could say "sealed" about a firewall
that is open, which is the one mistake this protocol must not make.
"""
import hmac
from uuid import uuid4

from app.config import settings
from app.services.host_operations import broker_request, completed_operation


class LockdownUnavailable(Exception):
    """The host could not be asked. This is not evidence that containment is off."""


def authorised(passphrase) -> bool:
    expected, supplied = settings.house_party_passphrase.strip(), str(passphrase or "").strip()
    return bool(expected and supplied) and hmac.compare_digest(supplied.encode(), expected.encode())


async def status() -> dict:
    reply = await broker_request({"action": "lockdown_status"})
    if reply.get("status") == "ok":
        return {"engaged": reply["engaged"], "enabled": settings.lockdown_protocol_enabled, "until": reply.get("until"),
                "rules": reply["rules"], "report": None}
    if reply.get("status") == "denied" or reply.get("missing"):
        # A broker that predates this protocol, or a machine with no broker at all: nothing here can seal anything.
        return {"engaged": False, "enabled": False, "until": None, "rules": {},
                "report": "The host maintenance service on this server does not support Lockdown."}
    raise LockdownUnavailable(reply.get("reason", "The host did not answer."))


async def engage(hours: float | None = None) -> dict:
    minutes = round((hours or settings.lockdown_hours) * 60)
    return await completed_operation({"action": "lockdown_engage", "minutes": minutes}, uuid4().hex)


async def lift() -> dict:
    return await completed_operation({"action": "lockdown_lift"}, uuid4().hex)


def report(reply: dict) -> str:
    """One plain sentence about what the firewall holds now."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if reply.get("status") == "ok" and reply.get("engaged"):
        until = datetime.fromtimestamp(reply["until"], ZoneInfo(settings.owner_timezone)).strftime("%d %b %H:%M")
        sealed = ", ".join(name for name, on in reply["rules"].items() if on)
        return (f"Lockdown is active until {until}. Sealed: {sealed}. The app's HTTPS address and outbound traffic stay "
                "open. Deployments over SSH will fail until it is lifted.")
    if reply.get("status") == "ok":
        return ("Lockdown lifted. SSH is accepting connections again." if reply.get("changed")
                else "Lockdown was already off. Nothing changed.")
    if reply.get("status") in {"unknown", "started", "running", "unavailable"}:
        return "The host has not confirmed the change. Check the Lockdown status before trusting either state."
    return str(reply.get("reason") or "The host refused the change.")
