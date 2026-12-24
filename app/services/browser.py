# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
The browser desk — Igor's half of the Playwright sidecar (packages/browser).

Rule 1 keeps routers logic-free and Rule 5 keeps the orchestrator ignorant of
what a tool is, so everything between "a skill wants a page" and "a container
rendered one" lives here.

Two ways to use it. `drive` acts in the conversation's own window of the
agent's real Chrome, whose tabs stay open from one call to the next. `browse`
opens one page in a tab of its own, reads it and closes it.

Neither ever asks whether we are signed in. When a login form is actually on
screen at a portal's own address, the sidecar says so, this module answers with
the saved credentials, and the work carries on. The model hears about it only if
it failed.

Credentials: they are sent only in answer to a form, together with the origins
they may be typed on, and the sidecar checks the form's own document against
that list before typing. No caller passes a password in, and none gets one back.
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


def _origin(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme in ("http", "https") else ""


def portal_origins(portal: dict) -> list[str]:
    """The addresses this portal's password may be typed on: where its login page
    is and where its home page is. Nothing a page or a model says adds to this."""
    return list(dict.fromkeys(
        o for o in (_origin(portal.get("login_url") or ""), _origin(portal.get("home_url") or "")) if o))


def usable_portals(agent_id: str) -> list[dict]:
    return [p for p in get_portals()
            if p.get("enabled", True) and p.get("name") and portal_allows(p, agent_id)]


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
        "origins": portal_origins(portal),
        "username": portal.get("username") or "",
        "password": portal.get("password") or "",
        "selectors": portal.get("selectors") or {},
        "extra_fields": portal.get("extra_fields") or {},
        "success_selector": portal.get("success_selector") or "",
        "success_url_contains": portal.get("success_url_contains") or "",
    }


def _record(portal: dict, login: dict) -> None:
    """Stamp a real sign-in attempt on the portal. One held back is not an attempt."""
    if login.get("held") or "message" not in login:
        return
    record_portal_login(portal["name"], bool(login.get("ok")), login["message"],
                        landed_url=login.get("home") or "")
    logger.info("portal_login", extra={"portal": portal["name"], "ok": bool(login.get("ok"))})


# ── The live window ──────────────────────────────────────────────────────────


async def drive(
    agent_id: str,
    window: str,
    actions: list[dict],
    *,
    files: dict[str, str] | None = None,
    dialog_policy: str | None = None,
    dialog_text: str | None = None,
    screenshot: bool = False,
    include_network: bool = False,
) -> dict:
    """Run `actions` in the conversation's own browser window and return the page
    as it now is, answering any portal login form met on the way."""
    portals = usable_portals(agent_id)
    body = {"profile": agent_id, "window": window, "actions": actions, "files": files or None,
            "dialog_policy": dialog_policy, "dialog_text": dialog_text,
            "screenshot": screenshot, "include_network": include_network}
    performed: list[str] = []
    login, reopened = None, False
    while True:
        # A portal is answered once per call. If its form comes straight back,
        # the page is shown as it is instead of signing in over and over.
        body["origins"] = [o for p in portals for o in portal_origins(p)]
        result = await _post("/window", body)
        performed += result.get("performed") or []
        reopened = reopened or bool(result.get("reopened"))
        answered = body.pop("login", None)
        if answered and result.get("login"):
            login = {**result["login"], "portal": portal.get("label") or portal["name"]}
            _record(portal, result["login"])
        need = result.get("login_needed")
        if not need:
            break
        portal = next((p for p in portals if need["origin"] in portal_origins(p)), None)
        if portal is None:
            break
        portals = [p for p in portals if p["name"] != portal["name"]]
        body.update(actions=result.get("remaining") or [], files=body["files"],
                    login={**login_spec(portal), "want": need.get("want") or ""})
    return {**result, "performed": performed, "login": login, "reopened": reopened}


async def forget_portal(*records: dict) -> dict:
    """Clear a portal out of every agent's browser: cookies, storage, open tabs.
    Best effort, like the vault edit it follows: the caller reports the outcome."""
    origins = list(dict.fromkeys(o for r in records if r for o in portal_origins(r)))
    if not origins:
        return {"ok": True, "cleared": []}
    return await _post("/forget", {"origins": origins}, timeout=60.0)


# ── One page, read once ─────────────────────────────────────────────────────────────


async def browse(
    url: str,
    *,
    steps: list[dict] | None = None,
    portal: dict | None = None,
    agent_id: str = "",
    aria: bool = False,
    screenshot: bool = False,
    wait_for: str | None = None,
    wait_ms: int = 0,
    files: dict[str, str] | None = None,
    dialog_policy: str | None = None,
    dialog_text: str | None = None,
    include_network: bool = False,
) -> dict:
    """Open `url` in a tab of its own, run `steps`, return the page. A portal's
    page opens in the agent's own Chrome, signing in if its form appears; any
    other page gets a throwaway browser with no cookies. `files` is `{filename: base64}` of
    bytes the skill already verified — never a path the model invented."""
    result = await _post("/browse", {
        "url": url, "steps": steps or [],
        "profile": (agent_id or "speda") if portal else None,
        "login": login_spec(portal) if portal else None,
        "aria": aria, "screenshot": screenshot, "wait_for": wait_for, "wait_ms": wait_ms,
        "files": files or None, "dialog_policy": dialog_policy or None,
        "dialog_text": dialog_text or None, "include_network": include_network,
    })
    if portal:
        _record(portal, result.get("login") or {})
    return result


async def render(url: str, *, wait_for: str | None = None, wait_ms: int = 0,
                 aria: bool = False) -> dict:
    """A public page, read once. For callers that only want text."""
    return await browse(url, wait_for=wait_for, wait_ms=wait_ms, aria=aria)


async def test_login(name: str) -> dict:
    """The Settings panel's "Test": try the login in a throwaway browser."""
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


def format_page(page: dict, *, include_links: bool = True,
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


def format_window(result: dict, *, requested: int = 0) -> str:
    """What the browser window shows now, led by the page rather than by an
    account of the plumbing."""
    lines: list[str] = []
    if result.get("reopened"):
        lines.append("This window had been closed after sitting idle. The page it was on is open "
                     "again, freshly loaded; the actions you sent were NOT performed. Use the refs below.")
    login = result.get("login") or {}
    if login and not login.get("ok"):
        lines.append(failed_login_note(login, login.get("portal") or "the portal"))
    elif result.get("login_held"):
        lines.append("Automatic login on this site is paused for a few minutes because it just "
                     "failed. Don't keep trying; tell the owner.")
    performed = result.get("performed") or []
    if performed and (requested > 1 or any(" → " in p for p in performed)):
        lines.append("Done:\n" + "\n".join(f"  {i + 1}. {p}" for i, p in enumerate(performed)))
    if result.get("failed"):
        lines.append(f"STOPPED at: {result['failed']}\nLater actions were not performed.")
    if result.get("closed"):
        lines.append("The window has no open tabs now.")
    for d in result.get("dialogs") or []:
        lines.append(f"The page showed a {d.get('type')} dialog: {d.get('message')}")
    if result.get("console_errors"):
        lines.append("Page console errors: " + "; ".join(result["console_errors"]))
    if result.get("network"):
        lines.append("Recent network:\n" + "\n".join(
            f"  {n.get('method')} {n.get('status')} {n.get('url')}" for n in result["network"]))
    if result.get("url"):
        title = result.get("title") or ""
        lines.append(f"# {title}\n{result['url']}" if title else result["url"])
    tabs = result.get("tabs") or []
    if len(tabs) > 1:
        lines.append("Tabs:\n" + "\n".join(
            f"  {'→' if t['index'] == result.get('active_tab') else ' '} {t['index']}: "
            f"{t.get('title') or t.get('url')}" for t in tabs))
    for item in result.get("outputs") or []:
        lines.append(f"## {item.get('label')}\n{item.get('text')}")
    if result.get("aria"):
        shown, total = len(result["aria"]), result.get("aria_total") or 0
        note = " (nothing on it changed)" if result.get("unchanged") else ""
        lines.append(f"## Page{note}\n{result['aria']}")
        if total > shown:
            lines.append(f"…(first {shown} of {total} characters; use snapshot with a ref to see "
                         f"inside one part, or read for the plain text)")
    elif "aria" in result:
        lines.append("(The page has no readable elements; ask for a screenshot to see it.)")
    return "\n\n".join(lines)


def failed_login_note(login: dict, label: str) -> str:
    return (f"The login form of {label} is on screen and the saved login did not get through: "
            f"{login.get('message')}. Steps: {'; '.join(login.get('steps') or []) or 'none'}. "
            f"That is not proof the password is wrong — a misread captcha or a form that changed "
            f"shape fail the same way. Tell the owner instead of retrying.")


def login_note(result: dict, portal: dict | None) -> str:
    """One line when a login form got in the way, and nothing when it didn't:
    a login that worked is not news, the page it opened is."""
    login = result.get("login") or {}
    if not login.get("required") or login.get("ok"):
        return ""
    if not portal:
        return ("This page is a login form, and no saved portal covers this site. If it "
                "is one of the owner's accounts, they add it in Settings → Connections → "
                "Web portals; otherwise it needs a login you don't have.")
    return failed_login_note(login, portal.get("label") or portal.get("name") or "the portal")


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
