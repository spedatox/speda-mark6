# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
The browser — two tools over the stateless Playwright sidecar (packages/browser).

Both work the same way: a fresh browser opens the URL; if the page is a login
form and one of the owner's saved portals covers that site, it signs in and
carries on; then it reads (browse_page) or runs steps (browser_act); then it
closes. There is no session to keep, resume, or lose, and no separate login
tool — logging in is simply what happens when a login form shows up.

`browse_page` is the plan B beneath every other way this system reads the web:
fetch, Tavily, Exa and the news reader take what a server says over HTTP, which
is nothing on a JavaScript page and a challenge page on a fussy site.

`browser_act` is for pages that need clicking. Because every call starts from
the URL, a multi-page path is sent whole, and going one step further means
re-sending the path plus the next step — the browser replays it. Elements are
targeted by the refs the previous result listed (e12), never by selectors the
model has to invent.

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
    return (f"\n\nThe owner's saved portals (signed into automatically on their own sites):\n{rows}"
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


_PORTAL_ARG = {
    "type": "string",
    "description": (
        "Optional, rarely needed. A saved portal's name, only when its login form lives on "
        "a different site than the URL (single sign-on). A portal's own site is matched "
        "automatically."
    ),
}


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
            "Opens a URL in a fresh, real Chromium browser and returns the page's readable "
            "text, its links, its images, and optionally its clickable elements. If the page "
            "turns out to be a login form and the site is one of the owner's saved portals, "
            "it signs in by itself (captcha included) and then reads the page you asked for "
            "— you never log in separately and never see a password. Use it when a plain "
            "fetch failed, came back empty or truncated, when the content only exists after "
            "JavaScript runs (dashboards, SPAs, most university and news sites), when a site "
            "refused a plain HTTP client, or for any page on the owner's portals. Do NOT use "
            "it first for ordinary articles or APIs — fetch and the search tools are far "
            "faster — but it IS the fallback, so reach for it rather than telling the owner "
            "a page can't be accessed. Each call is independent: nothing is remembered "
            "between calls. Many portals (ASP.NET WebForms ones, most Turkish university "
            "systems) give menu entries `href=\"#\"`, so their inner pages have no address; "
            "set interactive=true here, then reach them with browser_act by clicking the "
            "listed refs. A URL that serves a file (a PDF, a transcript) is captured and "
            "delivered to the owner as a download. Content inside iframes is included under "
            "an 'embedded frame' heading. Returns title, URL, text (truncated), links you "
            "can pass back as the next URL, image addresses (the page's own lead image "
            "first), and a note if it signed in or hit a login it could not pass."
            + _portal_hint()
        )

    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The full URL to open, including https://."},
            "interactive": {
                "type": "boolean",
                "description": (
                    "Also list the page's elements with refs (e12) for browser_act to click. "
                    "Costs tokens; leave false if you only want to read."
                ),
                "default": False,
            },
            "wait_for": {
                "type": "string",
                "description": (
                    "Optional element to wait for before reading — a ref or a selector like "
                    "'table.grades' — when the interesting part loads after the rest."
                ),
            },
            "screenshot": _SCREENSHOT_ARG,
            "portal": _PORTAL_ARG,
        },
        "required": ["url"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        url = _normalize(args.get("url"))
        if not url:
            return "No URL given."
        portal, refusal = browser_svc.portal_for(url, context.agent_id, args.get("portal") or None)
        if refusal:
            return refusal
        interactive = bool(args.get("interactive"))
        try:
            page = await browser_svc.browse(url, portal=portal, aria=interactive,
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
                 browser_svc.format_page(page, include_aria=interactive)]
        return _with_picture("\n\n".join(p for p in parts if p), page)


class BrowserActSkill(Skill):
    name = "browser_act"
    deferred = True
    search_keywords = (
        "click type fill form button submit navigate browser interact menu "
        "download portal automation login student grades transcript multi-step "
        "drag drop tab tabs dialog alert confirm prompt evaluate javascript upload "
        "file resize viewport network console debug screenshot "
        "tıkla doldur form indir sekme sürükle dosya yükle"
    )
    read_only = False
    requires_network = True

    @property
    def description(self) -> str:  # type: ignore[override]
        return (
            "Opens a URL in a fresh browser, signs in automatically if a login form appears "
            "on one of the owner's saved portals, performs a list of steps, and returns the "
            "page it ended on plus any file the site downloaded. Use it when reading is not "
            "enough: working through a portal's menus, submitting a search form, opening a "
            "grade or transcript page that has no address of its own, or getting a PDF the "
            "site only hands out after a click. Do NOT use it to read a page you could simply "
            "open (browse_page), and never to type a password — logins happen by themselves. "
            "EVERY CALL STARTS FRESH FROM `url`: nothing carries over between calls. So send "
            "the whole path each time; to go one step deeper, re-send the same steps plus the "
            "next one and the browser replays them. Target elements by the refs the last "
            "result listed under 'Elements' (e.g. {\"action\":\"click\",\"target\":\"e12\"}); "
            "a ref belongs to the exact path that produced it, so replaying that path makes it "
            "line up again. Playwright selectors (text=Not Listesi, #btnAra) also work. If a "
            "step fails, the result shows the page where it stopped with fresh refs. Menus "
            "often need a category clicked before its item appears (two clicks). Step "
            "vocabulary: goto, click, fill, type (real keystrokes, for autocomplete and date "
            "pickers), select, check, press, hover, drag (value = destination ref), scroll, "
            "resize ('390x844'), wait (ms), wait_for, back, screenshot, evaluate (runs JS; "
            "never use it to read a password field), upload_file (value = the filename of a "
            "file Igor already has), new_tab / switch_tab / close_tab (value = tab index). "
            "Dialogs are dismissed unless dialog_policy='accept'. Returns the steps performed, "
            "the step that failed and why, whether it signed in, the resulting page with its "
            "elements, open tabs, console errors, dialogs, and downloads, which are delivered "
            "to the owner as files."
            + _portal_hint()
        )

    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Where every call starts. Full URL."},
            "steps": {
                "type": "array",
                "description": "Up to 40 steps, in order, stopping at the first failure.",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["goto", "click", "fill", "type", "select", "check",
                                     "press", "hover", "drag", "scroll", "resize", "wait",
                                     "wait_for", "back", "screenshot", "evaluate",
                                     "upload_file", "new_tab", "switch_tab", "close_tab"],
                        },
                        "target": {
                            "type": "string",
                            "description": (
                                "The element's ref from the last result (e12), or a "
                                "Playwright selector. The URL for goto/new_tab."
                            ),
                        },
                        "value": {
                            "type": "string",
                            "description": (
                                "Text for fill/type, option for select, key for press, "
                                "destination ref for drag, '390x844' for resize, ms for wait, "
                                "JS for evaluate, filename for upload_file, tab index for "
                                "switch_tab/close_tab, 'full' for a full-page screenshot. "
                                "Never a password."
                            ),
                        },
                    },
                    "required": ["action"],
                },
            },
            "wait_for": {
                "type": "string",
                "description": "Optional element (ref or selector) to wait for after the last step.",
            },
            "dialog_policy": {
                "type": "string",
                "enum": ["dismiss", "accept"],
                "description": (
                    "How to answer an alert/confirm/prompt. Default 'dismiss' — never silently "
                    "confirms something destructive."
                ),
            },
            "dialog_text": {"type": "string", "description": "Text for a prompt() when accepting."},
            "include_network": {
                "type": "boolean",
                "description": "Add recent network requests — for a click that silently did nothing.",
                "default": False,
            },
            "screenshot": _SCREENSHOT_ARG,
            "portal": _PORTAL_ARG,
        },
        "required": ["url", "steps"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        url = _normalize(args.get("url"))
        if not url:
            return "No URL given — every browser_act call starts from a URL."
        steps = args.get("steps") or []
        if not isinstance(steps, list):
            return "steps must be a list."
        portal, refusal = browser_svc.portal_for(url, context.agent_id, args.get("portal") or None)
        if refusal:
            return refusal

        # upload_file names a file Igor already has; resolve and read it here so
        # the model's only handle on an upload is a known filename, never a path.
        files: dict[str, str] = {}
        for step in steps:
            if not isinstance(step, dict) or (step.get("action") or "").lower() != "upload_file":
                continue
            name = str(step.get("value") or "").strip()
            if not name or name in files:
                continue
            from app.core.files import safe_output_path

            path = safe_output_path(name)
            if not path or not path.exists():
                return (f"upload_file names '{name}', but no such file is known to me. It has "
                        f"to be something already generated or downloaded, not a path.")
            try:
                data = path.read_bytes()
            except OSError as e:
                return f"Could not read '{name}' to upload it: {e}"
            if len(data) > 15 * 1024 * 1024:
                return f"'{name}' is over the 15MB upload cap."
            files[name] = base64.b64encode(data).decode()

        try:
            result = await browser_svc.browse(
                url, steps=steps, portal=portal, aria=True,
                wait_for=args.get("wait_for") or None, files=files or None,
                dialog_policy=args.get("dialog_policy") or None,
                dialog_text=args.get("dialog_text") or None,
                include_network=bool(args.get("include_network")),
                screenshot=bool(args.get("screenshot")),
            )
        except browser_svc.BrowserUnavailable as e:
            return str(e)
        if result.get("error"):
            return f"The browser could not load that page: {result['error']}"

        lines = [browser_svc.login_note(result, portal)]
        if result.get("performed"):
            lines.append("Performed:\n" + "\n".join(f"  {i+1}. {s}"
                                                    for i, s in enumerate(result["performed"])))
        if result.get("failed"):
            lines.append(f"STOPPED at: {result['failed']}\nThe page below is where it stopped; "
                         f"its elements carry fresh refs for this same path.")
        tabs = result.get("tabs") or []
        if len(tabs) > 1:
            lines.append(f"{len(tabs)} tabs open (active: {result.get('active_tab')}):\n"
                         + "\n".join(f"  {t['index']}: {t.get('title') or t.get('url')}"
                                     for t in tabs))
        if result.get("dialogs"):
            lines.append("Dialog(s) seen: " + "; ".join(
                f"{d.get('type')}: {d.get('message')}" for d in result["dialogs"]))
        if result.get("console_errors"):
            lines.append("Page console errors: " + "; ".join(result["console_errors"]))
        if result.get("network"):
            lines.append("Recent network:\n" + "\n".join(
                f"  {n.get('method')} {n.get('status')} {n.get('url')}" for n in result["network"]))
        lines.extend(await _deliver_files(result, context))

        logger.info("browser_act", extra={
            "request_id": context.request_id, "url": url, "steps": len(steps),
            "failed": bool(result.get("failed")), "login": (result.get("login") or {}).get("ok"),
        })
        lines.append(browser_svc.format_page(result, include_aria=True))
        return _with_picture("\n\n".join(p for p in lines if p), result)


BROWSER_SKILLS = (BrowsePageSkill, BrowserActSkill)


def browser_available() -> bool:
    """Whether to register the tier at all: an unconfigured browser advertising
    tools it cannot run costs the model a turn, every turn."""
    return browser_svc.configured()
