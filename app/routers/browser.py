# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Web portals — the owner's saved logins, and the browser that uses them.

Sits under /connections/… because that is what it is: a connection, the same
kind of thing as the Notion token or the Google refresh token, just to a site
that never published an API. The Settings panel that drives it lives in
packages/heartbreaker (PortalsPanel.tsx).

Rule 1 — no logic here. The vault is app/core/runtime_state.py, the browser is
app/services/browser.py, and this file only validates a name and routes.

Saving only stores the login unless `test` is left on; both clients turn it off
and offer a Test button instead.
"""

import datetime
import logging
import re

from fastapi import APIRouter, Request

from app.core.runtime_state import (
    delete_portal,
    get_portal,
    get_portals,
    mask_portal,
    save_portal,
)
from app.services import browser as browser_svc

logger = logging.getLogger(__name__)
router = APIRouter(tags=["portals"])

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")


async def _clear(*records: dict) -> bool:
    """Take a portal out of the agents' browsers. The vault edit has already
    happened, so an unreachable browser is reported, never raised."""
    try:
        return bool((await browser_svc.forget_portal(*records)).get("ok"))
    except browser_svc.BrowserUnavailable as e:
        logger.warning("portal_forget_failed", extra={"error": str(e)[:200]})
        return False


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


@router.get("/connections/portals")
async def list_portals(request: Request):
    """Every saved portal with its password masked, plus whether the browser
    that would use them is actually up."""
    status = await browser_svc.health()
    rows = []
    for record in get_portals():
        row = mask_portal(record)
        # Whether a site still honours its cookies is known only by opening it,
        # so no claim is made. Older clients expect the key.
        row["session"] = False
        rows.append(row)
    agents = [p['agent_id'] for p in request.app.state.profiles.roster()]
    return {"portals": rows, "browser": status, "agents": agents}


@router.post("/connections/portals")
async def save(request: Request, body: dict):
    """Add or update a portal, then try the login.

    Body: {name, label, login_url, home_url, username, password, selectors:{},
           extra_fields:{}, success_selector, success_url_contains,
           allowed_agents:[], note, enabled, test: bool}
    """
    name = (body.get("name") or "").strip().lower()
    if not _NAME_RE.match(name):
        return {"error": "Name must be 2–41 characters: lowercase letters, digits, "
                         "'_' or '-', starting with a letter or digit."}
    login_url = (body.get("login_url") or "").strip()
    if not login_url.startswith(("http://", "https://")):
        return {"error": "The login URL must be the full https:// address of the sign-in page."}

    existing = get_portal(name)
    record = {
        "name": name,
        "label": (body.get("label") or "").strip()[:120] or name,
        "login_url": login_url,
        "home_url": (body.get("home_url") or "").strip(),
        "username": (body.get("username") or "").strip(),
        "password": body.get("password") or "",
        "selectors": {k: v for k, v in (body.get("selectors") or {}).items() if v},
        "extra_fields": {k: v for k, v in (body.get("extra_fields") or {}).items() if v},
        "success_selector": (body.get("success_selector") or "").strip(),
        "success_url_contains": (body.get("success_url_contains") or "").strip(),
        # Empty means every agent. A student portal is fine wide open; a bank is
        # not, and the owner is the only one who knows which this is.
        "allowed_agents": [a for a in (body.get("allowed_agents") or []) if a],
        "note": (body.get("note") or "")[:200],
        "enabled": bool(body.get("enabled", True)),
        "added_at": existing.get("added_at") or _now(),
    }
    stored = save_portal(record)
    # A changed account, address or audience must not live on in a browser that
    # is still holding the old one's cookies.
    if existing and any(existing.get(k) != stored.get(k) for k in (
            "username", "password", "login_url", "home_url", "allowed_agents", "enabled")):
        await _clear(existing, stored)

    if not stored.get("enabled", True):
        return {"portal": mask_portal(stored), "ok": False,
                "message": "Saved, but left switched off."}
    if body.get("test") is False:
        return {"portal": mask_portal(stored), "ok": None, "message": "Saved."}

    try:
        result = await browser_svc.test_login(name)
    except browser_svc.BrowserUnavailable as e:
        return {"portal": mask_portal(get_portal(name)), "ok": False,
                "message": f"Saved, but the browser is unreachable: {e}"}
    return {
        "portal": mask_portal(get_portal(name)),
        "ok": bool(result.get("ok")),
        "message": result.get("message", ""),
        "landed_on": result.get("title") or result.get("url", ""),
    }


@router.post("/connections/portals/{name}/login")
async def login_now(name: str):
    """Sign in on demand — the 'Test' button, and the fix after a password change."""
    if not get_portal(name):
        return {"error": f"No portal called '{name}'."}
    try:
        result = await browser_svc.test_login(name)
    except browser_svc.BrowserUnavailable as e:
        return {"ok": False, "message": str(e)}
    return {
        "ok": bool(result.get("ok")),
        "already": False,
        "message": result.get("message", ""),
        "landed_on": result.get("title") or result.get("url", ""),
        "portal": mask_portal(get_portal(name)),
    }


@router.post("/connections/portals/{name}/forget")
async def forget(name: str):
    """Clear this portal's cookies and open tabs from every agent's browser and
    keep the credentials, so its next visit starts at the login form."""
    portal = get_portal(name)
    if not portal:
        return {"error": f"No portal called '{name}'."}
    cleared = await _clear(portal)
    return {"ok": cleared, "cleared": cleared}


@router.delete("/connections/portals/{name}")
async def remove(name: str):
    """Forget a portal entirely: the credentials, and whatever the agents'
    browsers still hold for its site."""
    portal = get_portal(name)
    deleted = delete_portal(name)
    return {"deleted": deleted, "session_cleared": await _clear(portal) if portal else True}
