# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
The browser desk — Igor's half of the Playwright sidecar (packages/browser).

Rule 1 keeps routers logic-free and Rule 5 keeps the orchestrator ignorant of
what a tool is, so everything between "a skill wants a page" and "a container
rendered one" lives here.

The browser is stateless. Every call opens a fresh browser, goes to the URL,
logs in if the page turns out to be a login form, does what it was asked, and
closes. Nothing is kept between calls: no sessions, no tabs, no cookie jars,
and so no "am I still signed in?" guess to get wrong.

Credentials: this module picks the portal and hands its record to the sidecar
inside the one call that needs it. It only does that for a URL on the portal's
own host (or when a skill names the portal outright, for single sign-on), so a
password never travels to a site it doesn't belong to. No caller passes a
password in, and none gets one back.
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.config import settings
from app.core.runtime_state import get_portal, get_portals, record_portal_login

logger = logging.getLogger(__name__)

# A fresh browser, a possible login (captcha included) and a replayed path of
# steps — this has to outlast the sidecar's own 45s navigation timeout several
# times over, or a slow portal reads as "the browser is down".
_TIMEOUT = 180.0
_LOGIN_TIMEOUT = 90.0


class BrowserUnavailable(RuntimeError):
    """The sidecar is not configured or did not answer. Skills turn this into a
    sentence for the model rather than a traceback."""


def configured() -> bool:
    return bool(settings.browser_url)


def _headers() -> dict:
    return {"X-Browser-Token": settings.browser_token} if settings.browser_token else {}


async def _post(path: str, payload: dict, timeout: float = _TIMEOUT) -> dict:
    if not configured():
        raise BrowserUnavailable(
            "The browser isn't configured (BROWSER_URL unset), so pages can't be rendered."
        )
    url = f"{settings.browser_url.rstrip('/')}{path}"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload, headers=_headers())
    except Exception as e:  # noqa: BLE001
        raise BrowserUnavailable(f"The browser service didn't answer: {e}") from e
    if resp.status_code == 401:
        raise BrowserUnavailable(
            "The browser service rejected our token — BROWSER_TOKEN differs between "
            "the app and the browser container."
        )
    if resp.status_code >= 400:
        raise BrowserUnavailable(f"Browser service error {resp.status_code}: {resp.text[:300]}")
    return resp.json()


async def health() -> dict:
    """Liveness for the Settings panel. Never raises — an unreachable browser
    is a status on a page whose whole job is showing status."""
    if not configured():
        return {"status": "off", "reason": "BROWSER_URL not set"}
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{settings.browser_url.rstrip('/')}/health",
                                    headers=_headers())
        resp.raise_for_status()
        return resp.json()
    except Exception as e:  # noqa: BLE001
        return {"status": "down", "reason": str(e)[:200]}


# ── Portals ──────────────────────────────────────────────────────────────────


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def portal_names() -> list[str]:
    return [p["name"] for p in get_portals() if p.get("enabled", True) and p.get("name")]


def portal_catalogue() -> str:
    """One line per portal for a tool description: name, label, host, note.
    Never a username, never a password."""
    rows = []
    for portal in get_portals():
        if not portal.get("enabled", True):
            continue
        label = portal.get("label") or portal.get("name")
        host = _host(portal.get("home_url") or portal.get("login_url") or "")
        note = portal.get("note") or ""
        rows.append(f"- {portal['name']} — {label}{f' ({host})' if host else ''}"
                    f"{(' · ' + note) if note else ''}")
    return "\n".join(rows)


def portal_allows(portal: dict, agent_id: str) -> bool:
    """Empty allowed_agents means every agent — right for a library catalogue,
    wrong for a bank. The owner decides per portal."""
    allowed = portal.get("allowed_agents") or []
    return not allowed or agent_id in allowed


def portal_for(url: str, agent_id: str, name: str | None = None) -> tuple[dict | None, str | None]:
    """Which saved portal's credentials may go with this URL.

    Named explicitly (single sign-on, where the login form lives on another
    host): that portal. Otherwise the enabled portal whose login or home URL is
    on the URL's own host, by exact hostname. Returns (record, None), (None,
    None) for the public web, or (None, reason) when the caller may not use it.
    """
    if name:
        record = get_portal(name.strip().lower())
        if not record:
            return None, (f"No portal called '{name}'. Known portals: "
                          f"{', '.join(portal_names()) or '(none configured)'}. "
                          f"The owner adds them in Settings → Connections → Web portals.")
    else:
        host = _host(url)
        record = next((p for p in get_portals() if p.get("enabled", True) and host and host in {
            _host(p.get("login_url") or ""), _host(p.get("home_url") or "")}), None)
        if record is None:
            return None, None
    if not record.get("enabled", True):
        return None, f"The '{record['name']}' portal is switched off in Settings."
    if not portal_allows(record, agent_id):
        return None, (f"The '{record['name']}' portal is not shared with {agent_id}. "
                      f"The owner restricted it to: {', '.join(record.get('allowed_agents') or [])}.")
    return record, None


def login_spec(portal: dict) -> dict:
    return {
        "username": portal.get("username") or "",
        "password": portal.get("password") or "",
        "selectors": portal.get("selectors") or {},
        "extra_fields": portal.get("extra_fields") or {},
        "success_selector": portal.get("success_selector") or "",
        "success_url_contains": portal.get("success_url_contains") or "",
    }


# ── The one call ─────────────────────────────────────────────────────────────


async def browse(
    url: str,
    *,
    steps: list[dict] | None = None,
    portal: dict | None = None,
    aria: bool = False,
    screenshot: bool = False,
    wait_for: str | None = None,
    wait_ms: int = 0,
    files: dict[str, str] | None = None,
    dialog_policy: str | None = None,
    dialog_text: str | None = None,
    include_network: bool = False,
) -> dict:
    """Open `url` fresh, log in if a login form appears (and `portal` was
    given), run `steps`, return the page. `files` is `{filename: base64}` of
    bytes the skill already verified — never a path the model invented."""
    result = await _post("/browse", {
        "url": url, "steps": steps or [],
        "login": login_spec(portal) if portal else None,
        "aria": aria, "screenshot": screenshot, "wait_for": wait_for, "wait_ms": wait_ms,
        "files": files or None, "dialog_policy": dialog_policy or None,
        "dialog_text": dialog_text or None, "include_network": include_network,
    })
    login = result.get("login") or {}
    if portal and "ok" in login and "message" in login:
        record_portal_login(portal["name"], bool(login.get("ok")), login.get("message", ""),
                            landed_url=result.get("url") or "")
        logger.info("portal_login", extra={"portal": portal["name"], "ok": bool(login.get("ok"))})
    return result


async def render(url: str, *, wait_for: str | None = None, wait_ms: int = 0,
                 aria: bool = False) -> dict:
    """A public page, read once. For callers that only want text."""
    return await browse(url, wait_for=wait_for, wait_ms=wait_ms, aria=aria)


async def test_login(name: str) -> dict:
    """The Settings panel's "Test": open the login page fresh and sign in."""
    portal = get_portal(name)
    if not portal:
        raise BrowserUnavailable(f"No portal called '{name}'. Known portals: "
                                 f"{', '.join(portal_names()) or '(none configured)'}.")
    if not portal.get("enabled", True):
        raise BrowserUnavailable(f"The '{name}' portal is switched off in Settings.")
    if not portal.get("login_url"):
        raise BrowserUnavailable(f"The '{name}' portal has no login URL configured.")
    result = await _post("/login", {"login_url": portal["login_url"], **login_spec(portal)},
                         timeout=_LOGIN_TIMEOUT)
    record_portal_login(name, bool(result.get("ok")), result.get("message", ""),
                        landed_url=result.get("url") or "")
    logger.info("portal_login_test", extra={"portal": name, "ok": bool(result.get("ok"))})
    return result


# ── What the model sees ──────────────────────────────────────────────────────


_MIN_IMAGE_SIDE = 200


def format_page(page: dict, *, include_links: bool = True, include_aria: bool = False,
                limit: int | None = None) -> str:
    """A rendered page as text a model can reason over.

    Links are listed separately because the follow-up is almost always "open
    the third one", and an href buried in a paragraph is not addressable.
    """
    limit = limit or settings.browser_max_chars
    parts: list[str] = []
    title = page.get("title") or ""
    parts.append(f"# {title}\n{page.get('url', '')}" if title else page.get("url", ""))

    text = (page.get("text") or "").strip()
    if not text:
        parts.append("(The page rendered but has no readable text — it may be a "
                     "PDF viewer, or an app that draws to canvas.)")
    else:
        parts.append(text[:limit] + ("\n…(truncated)" if len(text) > limit else ""))

    if include_aria and page.get("aria"):
        parts.append("## Elements\n"
                     "Target one in a step by its ref, e.g. {\"action\": \"click\", "
                     "\"target\": \"e12\"}. Refs belong to this exact path: replay the same "
                     "steps and they still line up.\n" + page["aria"][:6000])

    if include_links and page.get("links"):
        seen, rows = set(), []
        for link in page["links"]:
            href = link.get("href") or ""
            label = (link.get("text") or "").strip()
            if not label or href in seen:
                continue
            seen.add(href)
            rows.append(f"- {label} → {href}")
            if len(rows) >= 40:
                break
        if rows:
            parts.append("## Links\n" + "\n".join(rows))

    # Pictures, addressable for the same reason links are: an agent asked to
    # put a face on a dossier needs a real address, not an invented one.
    if page.get("images") and settings.browser_max_images > 0:
        shots = []
        for img in page["images"]:
            if len(shots) >= settings.browser_max_images:
                break
            src = (img or {}).get("src")
            if not src:
                continue
            alt = (img.get("alt") or "").strip()
            w, h = img.get("w") or 0, img.get("h") or 0
            # Icons, buttons and logos took every slot on real pages (a
            # search engine's 150px close icon, a site's nav tiles). Nothing
            # that small is worth showing as research evidence.
            if w and h and min(w, h) < _MIN_IMAGE_SIDE:
                continue
            size = f" [{w}x{h}]" if w and h else ""
            shots.append(f"- {alt or '(no description)'}{size} → {src}")
        if shots:
            parts.append(
                "## Images\n"
                "Real addresses from this page, usable in an `image` fence with "
                "this page as its Source. The first is the page's own lead image.\n"
                + "\n".join(shots)
            )
    return "\n\n".join(p for p in parts if p)


def login_note(result: dict, portal: dict | None) -> str:
    """One line on what the login did, or nothing if there was no login form."""
    login = result.get("login") or {}
    if not login.get("required"):
        return ""
    label = (portal or {}).get("label") or (portal or {}).get("name") or ""
    if login.get("ok"):
        return f"Signed in to {label} on the way (the page showed a login form)."
    if not portal:
        return ("This page is a login form, and no saved portal covers this site. If it "
                "is one of the owner's accounts, they add it in Settings → Connections → "
                "Web portals; otherwise it needs a login you don't have.")
    return (f"The page showed a login form and signing in to {label} failed: "
            f"{login.get('message')}. Steps: {'; '.join(login.get('steps') or [])}. "
            f"That is not proof the password is wrong — a captcha that read wrong or a "
            f"form that changed shape fail the same way; one retry is reasonable before "
            f"telling the owner.")


# ── Artifacts ────────────────────────────────────────────────────────────────


async def pull_artifact(token: str, filename: str) -> Path | None:
    """Copy a captured download or screenshot out of the sidecar into the
    outputs directory, where register_file() turns it into a download card.
    The browser container is not reachable from the client, and a link the
    owner cannot open is not a delivery."""
    if not configured():
        return None
    safe = re.sub(r"[^\w.\-]", "_", filename or "download")[:80] or "download"
    dest = Path(settings.temp_outputs_dir)
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / f"{uuid.uuid4().hex[:8]}_{safe}"
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(f"{settings.browser_url.rstrip('/')}/artifact",
                                    params={"token": token}, headers=_headers())
            resp.raise_for_status()
            target.write_bytes(resp.content)
    except Exception as e:  # noqa: BLE001
        logger.warning("browser_artifact_pull_failed", extra={"token": token, "error": str(e)})
        return None
    return target
