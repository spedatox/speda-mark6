# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
The browser — two tools over the Playwright sidecar (packages/browser).

`browser` is the agent's own Chrome. The conversation has a window whose tabs
stay open between calls, so the agent works the way a person does: open a page,
look, click, look again. Each result is the page as it now is, with a ref on
every element.

`browse_page` reads one address once, in a tab of its own. It is the plan B
beneath every other way this system reads the web: fetch, Tavily, Exa and the
news reader take what a server says over HTTP, which is nothing on a JavaScript
page and a challenge page on a fussy site. It is read-only, so several can run
at once and research workers may use it.

Neither has a login step, a session to manage, or a word to say about being
signed in. A portal's login form is answered from the owner's saved credentials
the moment it is on screen, below the level of anything the model sees.

Rule 11 applies with force: these overlap with fetch and run_command, and the
description is the only thing between the model and a browser render of a
static JSON endpoint.
"""

import base64
import logging

from app.core.context import AgentContext
from app.services import browser as browser_svc
from app.skills.base import Skill

logger = logging.getLogger(__name__)


def _portal_hint() -> str:
    """The configured portals, so the model knows which sites it can get into."""
    try:
        rows = browser_svc.portal_catalogue()
    except Exception:  # noqa: BLE001
        return ""
    return (f"\n\nThe owner's saved portals (their login forms are filled in for you):\n{rows}"
            if rows else "")


def _normalize(url: str) -> str:
    url = (url or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _with_picture(text: str, result: dict):
    """The tool result: plain text, or text plus the page's picture when the
    model asked to see it (a list of content blocks the provider layer carries
    to every vision model)."""
    shot = result.get("screenshot_jpeg")
    if not shot:
        return text
    return [{"type": "text", "text": text},
            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": shot}}]


_SCREENSHOT_ARG = {
    "type": "boolean",
    "description": (
        "Also return a picture of the final page for YOU to look at — for layouts, charts, "
        "canvas apps, or when the text alone doesn't explain what you are seeing. Costs "
        "tokens; leave false for ordinary reading. (A 'screenshot' step instead sends a "
        "picture to the owner as a file.)"
    ),
    "default": False,
}


async def _deliver_files(result: dict, context: AgentContext) -> list[str]:
    """Pull every file the site handed over (and any screenshot) across and
    register it as a download card for the owner."""
    from app.core.files import register_file

    lines = []
    for item in result.get("downloads") or []:
        path = await browser_svc.pull_artifact(item.get("token", ""), item.get("name", ""))
        if path:
            meta = register_file(context, str(path), title=item.get("name"))
            lines.append(f"Downloaded **{meta['title']}** ({meta['kind']}) — delivered to the "
                         f"owner as a file. Do not paste a link to it.")
        else:
            lines.append(f"The site sent a file ({item.get('name')}) but it could not be "
                         f"retrieved from the browser container.")
    return lines


class BrowsePageSkill(Skill):
    name = "browse_page"
    deferred = True
    search_keywords = (
        "browse open page website url render javascript headless chrome playwright "
        "scrape fetch read site portal login logged in blocked 403 empty page spa "
        "tavily exa search failed insufficient couldn't access cannot read paywall "
        "cookie wall challenge captcha page bot blocked truncated stub pdf document "
        "image photo photograph picture scan source thumbnail görsel fotoğraf "
        "web sayfa aç tarayıcı giriş erişemedim okuyamadım engellendi"
    )
    read_only = True          # Rule 9 — a render is a read; parallel is safe
    requires_network = True

    @property
    def description(self) -> str:  # type: ignore[override]
        return (
            "Opens one URL in a real Chromium browser, returns its readable text, links and "
            "images, and closes it. Use it when a plain fetch failed, came back empty or "
            "truncated, when the content only exists after JavaScript runs (dashboards, SPAs, "
            "most university and news sites), when a site refused a plain HTTP client, or to "
            "read a page on one of the owner's portals whose address you know. Do NOT use it "
            "first for ordinary articles or APIs — fetch and the search tools are far faster — "
            "but it IS the fallback, so reach for it rather than telling the owner a page can't "
            "be accessed. To click, search, fill a form or walk through menus, use `browser` "
            "instead: this tool's tab is gone when it returns. A URL that serves a file (a PDF, "
            "a transcript) is delivered to the owner as a download. Content inside iframes is "
            "included under an 'embedded frame' heading. Returns title, URL, text (truncated), "
            "links, and image addresses (the page's own lead image first)."
            + _portal_hint()
        )

    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The full URL to open, including https://."},
            "wait_for": {
                "type": "string",
                "description": (
                    "Optional element to wait for before reading — a selector like "
                    "'table.grades' — when the interesting part loads after the rest."
                ),
            },
            "screenshot": _SCREENSHOT_ARG,
        },
        "required": ["url"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        url = _normalize(args.get("url"))
        if not url:
            return "No URL given."
        portal, refusal = browser_svc.portal_for(url, context.agent_id)
        if refusal:
            return refusal
        try:
            page = await browser_svc.browse(url, portal=portal, agent_id=context.agent_id,
                                            screenshot=bool(args.get("screenshot")),
                                            wait_for=args.get("wait_for") or None)
        except browser_svc.BrowserUnavailable as e:
            return str(e)
        if page.get("error"):
            return f"The browser could not load that page: {page['error']}"

        logger.info("browse_page", extra={
            "request_id": context.request_id, "url": page.get("url"),
            "portal": (portal or {}).get("name", ""), "chars": len(page.get("text") or ""),
            "login": (page.get("login") or {}).get("ok"),
        })
        parts = [browser_svc.login_note(page, portal), *(await _deliver_files(page, context)),
                 browser_svc.format_page(page)]
        return _with_picture("\n\n".join(p for p in parts if p), page)


_ACTIONS = ["goto", "click", "double_click", "click_at", "fill", "type", "select", "check",
            "uncheck", "press", "hover", "drag", "scroll", "read", "snapshot", "wait", "wait_for",
            "back", "forward", "reload", "new_tab", "switch_tab", "close_tab", "upload_file",
            "screenshot", "evaluate", "resize"]


class BrowserSkill(Skill):
    name = "browser"
    deferred = True
    search_keywords = (
        "browser chrome open website go to page click type fill form button submit navigate "
        "interact menu search box download portal student automation grades transcript "
        "multi-step drag drop tab tabs dialog alert confirm prompt evaluate javascript upload "
        "file resize viewport network console debug screenshot control "
        "tarayıcı siteye gir aç tıkla doldur form indir sekme sürükle dosya yükle not listesi"
    )
    read_only = False
    memoize = False           # the same click twice is two clicks
    requires_network = True

    @property
    def description(self) -> str:  # type: ignore[override]
        return (
            "Your own Chrome. It has one window for this conversation, and the window stays open: "
            "every call continues on the page exactly as the last call left it, so never repeat "
            "earlier steps. Use it to work a site the way a person does — open it, look, click "
            "through menus, search, fill in forms, switch tabs, get files. Do NOT use it to "
            "merely read an article or an API (fetch, browse_page). Each result shows the page as "
            "an element tree with refs; act on an element by its ref, e.g. "
            "{\"action\":\"click\",\"target\":\"e12\"}. Refs come from the newest result; "
            "after a page changes, use the new ones. Send one action when you need to see what "
            "happens, or several when you already know them (fill, fill, click). Actions run in "
            "order and stop at the first failure. Send an empty list to look at the page again. "
            "On the owner's saved portals, just open the page you need and carry on: login "
            "forms are filled in for you. There is no login step, so never look for one, never "
            "type or ask for a password, and don't comment on being signed in; talk about it only "
            "if a result says a login failed. Unless the owner asked for exactly that, check with "
            "him before an action that submits, sends, buys or deletes something for real. "
            "Actions: goto (target = URL), click, double_click, click_at (value 'x,y' from a "
            "screenshot, for canvases and maps), fill, type (real keystrokes, for autocomplete "
            "and date pickers), select, check, uncheck, press (value = key), hover, drag (value = "
            "destination ref), scroll, read (the plain text of the page or of a ref; value = "
            "offset to continue from), snapshot (target = a ref, to see inside one part of a big "
            "page), wait (ms), wait_for, back, forward, reload, new_tab, switch_tab, close_tab, "
            "upload_file (value = the name of a file already produced or received here), "
            "screenshot (sends the owner a picture as a file; to look yourself, set "
            "screenshot=true), evaluate (JavaScript), resize. Files the site hands over are "
            "delivered to the owner. Returns the page as it now is, plus tabs, dialogs, and why "
            "an action failed."
            + _portal_hint()
        )

    input_schema = {
        "type": "object",
        "properties": {
            "actions": {
                "type": "array",
                "description": "What to do, in order. At most 40. Empty = look at the current page.",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": _ACTIONS},
                        "target": {
                            "type": "string",
                            "description": (
                                "The element's ref from the newest result (e12), or a Playwright "
                                "selector such as text=Not Listesi. The URL for goto and new_tab."
                            ),
                        },
                        "value": {
                            "type": "string",
                            "description": (
                                "Text for fill/type, option for select, key for press, "
                                "destination ref for drag, 'x,y' for click_at, pixels for scroll, "
                                "offset for read, ms for wait, tab index for switch_tab/close_tab, "
                                "filename for upload_file, JS for evaluate, '390x844' for resize, "
                                "'full' for a full-page screenshot. Never a password."
                            ),
                        },
                    },
                    "required": ["action"],
                },
            },
            "screenshot": _SCREENSHOT_ARG,
            "dialog_policy": {
                "type": "string",
                "enum": ["dismiss", "accept"],
                "description": (
                    "How to answer an alert/confirm/prompt that these actions raise. Default "
                    "'dismiss' — never silently confirms something destructive."
                ),
            },
            "dialog_text": {"type": "string", "description": "Text for a prompt() when accepting."},
            "include_network": {
                "type": "boolean",
                "description": "Add recent network requests — for a click that silently did nothing.",
                "default": False,
            },
        },
        "required": ["actions"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        actions = args.get("actions") or []
        if not isinstance(actions, list) or not all(isinstance(a, dict) for a in actions):
            return "actions must be a list of {action, target, value} objects."

        files: dict[str, str] = {}
        sent = []
        for action in (dict(a) for a in actions):
            kind = (action.get("action") or "").lower()
            if kind in ("goto", "new_tab") and (action.get("target") or action.get("value")):
                action["target"] = _normalize(action.get("target") or action.get("value"))
                _, refusal = browser_svc.portal_for(action["target"], context.agent_id)
                if refusal:
                    return refusal
            if kind == "upload_file":
                name = str(action.get("value") or "").strip()
                data = _known_file(name)
                if isinstance(data, str):
                    return data
                files[name] = base64.b64encode(data).decode()
            sent.append(action)

        try:
            result = await browser_svc.drive(
                context.agent_id, str(context.session_id or context.request_id), sent,
                files=files or None,
                dialog_policy=args.get("dialog_policy") or None,
                dialog_text=args.get("dialog_text") or None,
                screenshot=bool(args.get("screenshot")),
                include_network=bool(args.get("include_network")),
            )
        except browser_svc.BrowserUnavailable as e:
            return str(e)
        if result.get("error"):
            return f"The browser could not do that: {result['error']}"

        logger.info("browser", extra={
            "request_id": context.request_id, "url": result.get("url"), "actions": len(sent),
            "failed": bool(result.get("failed")), "login": (result.get("login") or {}).get("ok"),
        })
        lines = [*(await _deliver_files(result, context)),
                 browser_svc.format_window(result, requested=len(sent))]
        return _with_picture("\n\n".join(p for p in lines if p), result)


def _known_file(name: str) -> bytes | str:
    """The bytes of a file Igor already has, or a sentence saying why not. A
    known filename is the model's only handle on an upload, never a path."""
    from app.core.files import safe_output_path

    path = safe_output_path(name) if name else None
    if not path or not path.exists():
        return (f"upload_file names '{name}', but no such file is known to me. It has "
                f"to be something already generated or downloaded, not a path.")
    try:
        data = path.read_bytes()
    except OSError as e:
        return f"Could not read '{name}' to upload it: {e}"
    if len(data) > 15 * 1024 * 1024:
        return f"'{name}' is over the 15MB upload cap."
    return data


BROWSER_SKILLS = (BrowsePageSkill, BrowserSkill)


def browser_available() -> bool:
    """Whether to register the tier at all: an unconfigured browser advertising
    tools it cannot run costs the model a turn, every turn."""
    return browser_svc.configured()
