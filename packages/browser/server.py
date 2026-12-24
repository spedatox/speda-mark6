# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Speda Browser — the eyes. A Playwright service in its own container.

Same shape as packages/sandbox: a small HTTP service the API talks to over the
internal Docker network, isolated from Igor's secrets and never published to the
internet (CLAUDE.md Security — the CVE-2025-9611 rule applies to any Playwright
surface).

Two ways in
-----------
  POST /window   the agent's own browser. Each agent has a real Chrome profile
                 on disk; each conversation has a window in it whose tabs stay
                 open between calls. A click acts on the page exactly as the
                 last call left it, the way it does for a person.
  POST /browse   one page, read once: open, read, close. Public pages get a
                 throwaway context; a portal page opens in the agent's profile.

Nobody ever asks "am I signed in?". An earlier design kept a browser open and
guessed the answer from stored cookies; it read a redirect interstitial
("Yönlendirme Yapılıyor") as "already signed in" and handed over a blank tab.
The page answers instead: a visible password field on a portal's own address
means log in, anything else means carry on. Cookies are just cookies, kept or
expired as the site decides, and no response reports on them.

Credentials arrive only in the call that answers a form this service reported,
and are typed only into a form on one of the origins sent with them.

Page representation
-------------------
`aria=true` (and every call with steps) returns Playwright's AI-mode ARIA
snapshot: `- button "Giriş" [ref=e12]`. A step targets `e12` directly; the
sidecar re-snapshots at that point of the replay and resolves the ref, so the
model never writes a selector. Plain Playwright selectors still work.

Credentials
-----------
`/browse` and `/login` accept a portal's credentials, use them on the page, and
never echo, log, or persist them. Igor only sends them for a URL on that
portal's own host.

Isolation
---------
No host mounts except its own state volume (profiles and captured files), no access to Igor's .env or
database, resource-limited, internal network only. BROWSER_TOKEN gates every
request: on a shared Docker network "reachable" is not "authorized".
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import logging
import os
import re
import shutil
import time
import uuid
import weakref
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from playwright.async_api import Browser, BrowserContext, Page, async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeout

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("browser")

STATE_DIR = Path(os.environ.get("BROWSER_STATE_DIR", "/state"))
ARTIFACT_DIR = STATE_DIR / "artifacts"
PROFILE_DIR = STATE_DIR / "chrome"
TOKEN = os.environ.get("BROWSER_TOKEN", "")
# Backs the login-control chooser and the captcha reader below. Absent, both
# fall back (structural submit detection, local OCR) with no behaviour change.
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip().strip('"').strip("'")
PORT = int(os.environ.get("BROWSER_PORT", "9200"))
HEADLESS = os.environ.get("BROWSER_HEADLESS", "1") != "0"

# Ceilings on what can reach a model's context or fill a disk.
MAX_TEXT = 30_000
MAX_ARIA = 16_000
MAX_WINDOW_ARIA = 20_000
MAX_READ = 12_000          # characters one `read` action returns; it can page
MAX_LINKS = 80
MAX_IMAGES = 8
MIN_IMAGE_PX = 120
MAX_STEPS = 40             # a replayed path plus its next step
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
NAV_TIMEOUT = 45_000       # ms — a navigation is allowed to be slow
SWAP_TIMEOUT = 4_000       # ms before asking whether a clicked field was replaced
ACT_TIMEOUT = 12_000       # ms — an element interaction is not
STABLE_FOR = 1.2           # s the URL must hold still before a page counts as landed
STABLE_MAX = 10.0          # s to wait for that before reading anyway
NAV_SLOW = 30.0            # s to keep waiting on a page that is still being fetched
FRAME_SLOW = 8.0           # … and on a frame inside it, which may just be an ad
ARTIFACT_TTL = 3 * 3600
# Each profile is its own Chrome, so these bound memory, not usefulness: a
# window closed for room or idleness reopens at the address it was on.
MAX_PROFILES = 3
MAX_WINDOWS = 6            # per profile
WINDOW_IDLE = 45 * 60
PROFILE_IDLE = 10 * 60     # a Chrome with no windows left
# Named one by one: "all" makes this Chromium hang, and the whole browser with it.
SITE_STORAGE = "cookies,local_storage,indexeddb,cache_storage,service_workers"
LOGIN_HOLD = 10 * 60       # after a failed sign-in, so a portal never locks the account

# A real desktop Chrome UA: the default carries "HeadlessChrome", and several
# university portals serve a blank page to it.
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0.0.0 Safari/537.36"
)

# The three headless signals portals check first. These are the owner's own
# accounts; without this OBS rejected byte-for-byte-correct logins.
_STEALTH_INIT_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
window.chrome = { runtime: {} };
Object.defineProperty(navigator, 'plugins', {
  get: () => [1, 2, 3, 4, 5].map(() => ({ name: 'Chrome PDF Plugin' })),
});
Object.defineProperty(navigator, 'languages', { get: () => ['tr-TR', 'tr', 'en-US', 'en'] });
const origQuery = window.navigator.permissions && window.navigator.permissions.query;
if (origQuery) {
  window.navigator.permissions.query = (params) => (
    params && params.name === 'notifications'
      ? Promise.resolve({ state: Notification.permission })
      : origQuery(params)
  );
}
"""

# An AI-mode ARIA ref, e.g. e12 or f1e7 (inside a frame). Syntax, not language.
_REF_RE = re.compile(r"^(?:ref=)?(f\d+)?e\d+$")


# ── The browser, one per process ─────────────────────────────────────────────


class Busy(RuntimeError):
    """Every Chrome this container can afford is mid-call."""


class Profile:
    """One agent's Chrome: its own user-data directory, so its cookies survive a
    restart and are never visible to another agent."""

    def __init__(self, name: str, context: BrowserContext) -> None:
        self.name = name
        self.context = context
        self.windows: dict[str, dict] = {}
        self.login_lock = asyncio.Lock()
        self.logins: dict[str, float] = {}     # origin → when a sign-in last worked
        self.busy = 0
        self.used = time.time()


class Engine:
    """The agents' Chromes, plus one Chromium for throwaway public reads."""

    def __init__(self) -> None:
        self._pw = None
        self.browser: Browser | None = None
        self.active = 0
        self.profiles: dict[str, Profile] = {}
        self.last_urls: dict[tuple[str, str], str] = {}
        self.held: dict[tuple[str, str], float] = {}    # (profile, origin) → failed at
        self._gate = asyncio.Lock()
        self._reaper: asyncio.Task | None = None
        self._ua = UA

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        self.browser = await self._pw.chromium.launch(
            headless=HEADLESS,
            # The container is the isolation boundary; Chromium's own sandbox
            # needs user-namespace cloning that Docker's default seccomp denies.
            chromium_sandbox=False,
            args=["--disable-dev-shm-usage", "--disable-gpu",
                  "--disable-blink-features=AutomationControlled"],
        )
        ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        # Cookie jars from the first design. Nothing reads them any more, and a
        # signed-in cookie nobody uses is only a liability.
        shutil.rmtree(STATE_DIR / "profiles", ignore_errors=True)
        # The version this Chromium really is: a UA that disagrees with the
        # engine's own client hints is a louder signal than either alone.
        major = self.browser.version.split(".")[0]
        self._ua = re.sub(r"Chrome/\d+", f"Chrome/{major}", UA)
        self._reaper = asyncio.create_task(self._reap_forever())
        logger.info("browser_started headless=%s", HEADLESS)

    async def stop(self) -> None:
        if self._reaper:
            self._reaper.cancel()
        for profile in list(self.profiles.values()):
            await self._close(profile)
        if self.browser:
            await self.browser.close()
        if self._pw:
            await self._pw.stop()

    async def new_context(self, locale: str) -> BrowserContext:
        assert self.browser is not None
        context = await self.browser.new_context(
            user_agent=self._ua,
            locale=locale,
            timezone_id=os.environ.get("TZ", "Europe/Istanbul"),
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
        await context.add_init_script(_STEALTH_INIT_JS)
        watch_new_tabs(context)
        return context

    # ── Profiles ──

    @contextlib.asynccontextmanager
    async def use(self, name: str):
        """The named agent's Chrome, started if it isn't running, and safe from
        the reaper for as long as the caller holds it."""
        name = _safe(name)
        async with self._gate:
            profile = self.profiles.get(name) or await self._open(name)
            profile.busy += 1
        try:
            yield profile
        finally:
            profile.busy -= 1
            profile.used = time.time()

    async def _open(self, name: str) -> Profile:
        assert self._pw is not None
        if len(self.profiles) >= MAX_PROFILES:
            idle = sorted((p for p in self.profiles.values() if not p.busy), key=lambda p: p.used)
            if not idle:
                raise Busy("every browser is in use by another agent right now; try again shortly")
            await self._close(idle[0])
        directory = PROFILE_DIR / name
        directory.mkdir(parents=True, exist_ok=True)
        # A killed container leaves Chrome's lock behind, naming a host that no
        # longer exists, and Chrome then refuses to open the profile.
        for lock in directory.glob("Singleton*"):
            with contextlib.suppress(OSError):
                lock.unlink()
        context = await self._pw.chromium.launch_persistent_context(
            str(directory),
            # Full Chromium in its new headless mode: the same browser a person
            # runs, not the stripped headless shell, so nothing needs faking.
            channel="chromium",
            headless=HEADLESS,
            chromium_sandbox=False,
            args=["--disable-dev-shm-usage", "--disable-gpu",
                  "--disable-blink-features=AutomationControlled"],
            user_agent=self._ua,
            locale="tr-TR",
            timezone_id=os.environ.get("TZ", "Europe/Istanbul"),
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
        watch_new_tabs(context)
        profile = Profile(name, context)

        def _gone(_ctx) -> None:
            if self.profiles.get(name) is profile:
                del self.profiles[name]

        context.on("close", _gone)
        self.profiles[name] = profile
        logger.info("profile_opened name=%s", name)
        return profile

    async def _close(self, profile: Profile) -> None:
        for key, run in list(profile.windows.items()):
            self._remember(profile, key, run)
        self.profiles.pop(profile.name, None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(profile.context.close(), 20)
        logger.info("profile_closed name=%s", profile.name)

    def _remember(self, profile: Profile, key: str, run: dict) -> None:
        """Where a window was, so the next call can put it back."""
        if run["pages"] and run["pages"][run["active"]].url.startswith("http"):
            self.last_urls[(profile.name, key)] = run["pages"][run["active"]].url
            while len(self.last_urls) > 200:
                self.last_urls.pop(next(iter(self.last_urls)))

    async def close_window(self, profile: Profile, key: str) -> None:
        run = profile.windows.pop(key, None)
        if run is None:
            return
        self._remember(profile, key, run)
        for page in list(run["pages"]):
            with contextlib.suppress(Exception):
                await page.close()

    async def window(self, profile: Profile, key: str) -> dict:
        """The conversation's window: the same tabs, however long since the last call."""
        run = profile.windows.get(key)
        if run is None:
            idle = sorted((k for k, r in profile.windows.items() if not r["lock"].locked()),
                          key=lambda k: profile.windows[k]["used"])
            if len(profile.windows) >= MAX_WINDOWS and idle:
                await self.close_window(profile, idle[0])
            run = new_run(profile.context)
            run.update(live=True, lock=asyncio.Lock(), used=time.time())
            profile.windows[key] = run
        return run

    async def _reap_forever(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                self.reap_artifacts()
                async with self._gate:
                    now = time.time()
                    for profile in list(self.profiles.values()):
                        if profile.busy:
                            continue
                        for key, run in list(profile.windows.items()):
                            if now - run["used"] > WINDOW_IDLE:
                                await self.close_window(profile, key)
                        if not profile.windows and now - profile.used > PROFILE_IDLE:
                            await self._close(profile)
            except Exception as e:  # noqa: BLE001
                logger.warning("reap_failed err=%s", str(e)[:200])

    def reap_artifacts(self) -> None:
        cutoff = time.time() - ARTIFACT_TTL
        for f in ARTIFACT_DIR.glob("*"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass


engine = Engine()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:120] or "file"


def new_run(context: BrowserContext) -> dict:
    """Per-call state. Lives exactly as long as the call."""
    return {
        "context": context, "pages": [], "active": 0,
        "downloads": [], "pending": [], "errors": [], "console": [], "network": [],
        "dialogs": [], "dialog_policy": "dismiss", "dialog_text": "", "uploads": {},
        "outputs": [], "live": False, "since": time.time(),
    }


def active_page(run: dict) -> Page:
    return run["pages"][run["active"]]


# Page → {request: (is the whole page, when it started)}: navigations asked for
# whose answer hasn't arrived.
_inflight: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def navigating(page: Page) -> bool:
    """Whether the page, or a frame in it, is on its way somewhere else. The URL
    can't tell: it stays the old one until a slow server answers."""
    now = time.time()
    return any(now - started < (NAV_SLOW if whole else FRAME_SLOW)
               for whole, started in _inflight.get(page, {}).values())


def watch_navigation(page: Page) -> None:
    pending = _inflight.setdefault(page, {})

    def _start(req) -> None:
        with contextlib.suppress(Exception):
            if req.is_navigation_request():
                pending[req] = (req.frame == page.main_frame, time.time())

    page.on("request", _start)
    page.on("requestfinished", lambda req: pending.pop(req, None))
    page.on("requestfailed", lambda req: pending.pop(req, None))
    page.on("download", lambda _d: pending.clear())


# Context → requests for tabs that don't exist yet. A click on a new-tab link is
# only announced as a popup once its server answers, which a slow one takes its
# time over; until then the request, belonging to no page, is the only sign.
_opening: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def watch_new_tabs(context: BrowserContext) -> None:
    pending = _opening.setdefault(context, {})

    def _start(req) -> None:
        with contextlib.suppress(Exception):
            if not req.is_navigation_request():
                return
            try:
                _ = req.frame
            except Exception:  # noqa: BLE001 — Playwright's way of saying "no page yet"
                pending[req] = time.time()

    context.on("request", _start)
    context.on("requestfinished", lambda req: pending.pop(req, None))
    context.on("requestfailed", lambda req: pending.pop(req, None))


async def follow_new_tab(run: dict, page: Page) -> None:
    pending = _opening.get(run["context"], {})
    waited = False
    while run["pages"] and active_page(run) is page and any(
            time.time() - started < NAV_SLOW for started in pending.values()):
        waited = True
        await asyncio.sleep(0.1)
    if waited:
        await asyncio.sleep(0.3)      # the popup event trails its response


def wire_page(run: dict, page: Page) -> None:
    """Listeners every tab in a call needs — the first and any opened later."""
    page.set_default_timeout(ACT_TIMEOUT)
    watch_navigation(page)

    def _on_console(msg) -> None:
        if len(run["console"]) < 15:
            run["console"].append(f"[{msg.type}] {msg.text[:200]}")
        if msg.type == "error" and len(run["errors"]) < 10:
            run["errors"].append(msg.text[:200])

    def _on_response(resp) -> None:
        try:
            req = resp.request
            run["network"].append({"method": req.method, "url": resp.url[:200],
                                   "resource_type": req.resource_type,
                                   "status": resp.status, "ok": resp.ok})
        except Exception:  # noqa: BLE001
            return
        if len(run["network"]) > 50:
            run["network"].pop(0)

    def _on_popup(popup: Page) -> None:
        # A link that opens a new tab takes the person there; so does this.
        wire_page(run, popup)
        run["pages"].append(popup)
        run["active"] = len(run["pages"]) - 1

    def _on_close(_page) -> None:
        if page not in run["pages"]:
            return
        idx = run["pages"].index(page)
        run["pages"].pop(idx)
        if run["active"] > idx or run["active"] >= len(run["pages"]):
            run["active"] = max(0, run["active"] - 1)

    page.on("popup", _on_popup)
    page.on("close", _on_close)
    page.on("crash", _on_close)
    page.on("console", _on_console)
    page.on("response", _on_response)
    page.on("dialog", lambda d: asyncio.create_task(_handle_dialog(run, d)))
    page.on("download", lambda d: run["pending"].append(asyncio.create_task(_keep(run, d))))


async def _keep(run: dict, download) -> None:
    """A file the page handed us, parked as an artifact Igor pulls across."""
    try:
        token = uuid.uuid4().hex
        name = download.suggested_filename or "download"
        target = ARTIFACT_DIR / f"{token}__{_safe(name)}"
        await download.save_as(str(target))
        run["downloads"].append({"token": token, "name": name,
                                 "size": target.stat().st_size, "url": download.url})
        logger.info("download_captured name=%s", name)
    except Exception as e:  # noqa: BLE001
        logger.warning("download_failed err=%s", e)


async def _handle_dialog(run: dict, dialog) -> None:
    """Default DISMISS: wrongly accepting a "permanently delete?" can't be undone."""
    try:
        if len(run["dialogs"]) < 5:
            run["dialogs"].append({"type": dialog.type, "message": dialog.message[:300]})
        if run.get("dialog_policy") == "accept":
            await dialog.accept(run.get("dialog_text") or "")
        else:
            await dialog.dismiss()
    except Exception:  # noqa: BLE001
        pass


async def finish_downloads(run: dict, wait_s: float = 0.0) -> None:
    """Let a download that just started land before the context closes."""
    if wait_s:
        deadline = time.time() + wait_s
        while not run["pending"] and time.time() < deadline:
            await asyncio.sleep(0.2)
    if run["pending"]:
        await asyncio.gather(*run["pending"], return_exceptions=True)
        run["pending"] = []


# ── Reading a page ───────────────────────────────────────────────────────────

# Reads innerText off the LIVE element (a clone was never laid out, so its
# innerText silently degrades to textContent). A landmark shorter than MIN_LEN
# is ignored: ego.gov.tr ships a decorative `<div role="main"><hr></div>`.
_EXTRACT_JS = """
() => {
  const MIN_LEN = 40;
  const MIN_IMAGE_PX = __MIN_IMAGE_PX__;
  const landmark = document.querySelector('main, article, [role=main]');
  let text = landmark ? (landmark.innerText || '').trim() : '';
  if (text.length < MIN_LEN) text = ((document.body && document.body.innerText) || '').trim();
  text = text.replace(/\\n{3,}/g, '\\n\\n').trim();
  const links = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    const label = (a.innerText || a.getAttribute('aria-label') || '').trim();
    const href = a.href;
    if (!href || href.startsWith('javascript:')) continue;
    const key = label + '|' + href;
    if (seen.has(key)) continue;
    seen.add(key);
    links.push({ text: label.slice(0, 120), href });
  }
  // The page's own share image first, then content images largest first.
  const images = [];
  const seenSrc = new Set();
  const push = (src, alt, w, h) => {
    if (!src || seenSrc.has(src)) return;
    if (!/^https?:/i.test(src)) return;
    seenSrc.add(src);
    images.push({ src, alt: (alt || '').trim().slice(0, 160), w, h });
  };
  for (const sel of ['meta[property="og:image"]', 'meta[name="twitter:image"]',
                     'meta[property="og:image:url"]']) {
    for (const m of document.querySelectorAll(sel)) {
      const c = m.getAttribute('content');
      if (!c) continue;
      try { push(new URL(c, document.baseURI).href, document.title, 0, 0); }
      catch (e) { /* unparseable */ }
    }
  }
  const inline = [];
  for (const img of document.querySelectorAll('img')) {
    const r = img.getBoundingClientRect();
    const w = Math.round(r.width || img.naturalWidth || 0);
    const h = Math.round(r.height || img.naturalHeight || 0);
    if (w < MIN_IMAGE_PX || h < MIN_IMAGE_PX) continue;
    inline.push({ src: img.currentSrc || img.src, alt: img.alt, w, h });
  }
  inline.sort((a, b) => (b.w * b.h) - (a.w * a.h));
  for (const it of inline) push(it.src, it.alt, it.w, it.h);
  return { text, links, images };
}
""".replace("__MIN_IMAGE_PX__", str(MIN_IMAGE_PX))


async def ai_snapshot(page: Page) -> str:
    """The AI-mode ARIA tree with [ref=…] on every element. Taking it is also
    what (re)assigns the refs a step can target, so this runs before every
    ref-targeted step, not only when the model asked to see the tree."""
    try:
        return await page.locator("body").aria_snapshot(mode="ai")
    except Exception:  # noqa: BLE001
        return ""


async def page_text(page: Page) -> str:
    """Everything readable on the page, frames included."""
    parts = []
    for frame in page.frames:
        with contextlib.suppress(Exception):
            text = ((await frame.evaluate(_EXTRACT_JS)).get("text") or "").strip()
            parts.append(text)
    return "\n\n".join(p for p in parts if p)


async def snapshot(page: Page, want_aria: bool = False) -> dict:
    """Where the page is, what it says, and (on request) what can be clicked.

    Reads every frame: WebForms portals (OBS among them) render their real
    content one iframe down, and reading only the top document returned the
    menu after a perfectly good click. `login_form` is a fact asked of the DOM:
    a visible password field somewhere on the page.
    """
    out: dict[str, Any] = {"url": page.url, "title": ""}
    try:
        out["title"] = (await page.title())[:200]
    except Exception:  # noqa: BLE001
        pass
    out["login_form"] = await find_login_frame(page) is not None

    text, links, images = "", [], []
    try:
        data = await page.evaluate(_EXTRACT_JS)
        text, links, images = data.get("text") or "", data.get("links") or [], data.get("images") or []
    except Exception as e:  # noqa: BLE001
        out["extract_error"] = str(e)[:200]
    for frame in page.frames:
        if frame is page.main_frame:
            continue
        try:
            fdata = await frame.evaluate(_EXTRACT_JS)
        except Exception:  # noqa: BLE001
            continue
        ftext = (fdata.get("text") or "").strip()
        if len(ftext) < 20:
            continue
        text += f"\n\n--- embedded frame ({frame.url[:120]}) ---\n{ftext}"
        links.extend(fdata.get("links") or [])

    out["text"] = text[:MAX_TEXT]
    out["links"] = links[:MAX_LINKS]
    seen_src: set[str] = set()
    unique: list[dict] = []
    for img in images:
        src = (img or {}).get("src")
        if src and src not in seen_src:
            seen_src.add(src)
            unique.append(img)
    out["images"] = unique[:MAX_IMAGES]
    if want_aria:
        out["aria"] = (await ai_snapshot(page))[:MAX_ARIA]
    return out


async def settle(page: Page, wait_for: str | None = None, wait_ms: int = 0,
                 quiet_ms: int = 6000) -> None:
    """Wait until the page has actually landed.

    networkidle is best-effort (a polling widget never goes idle). Then the URL
    has to hold still for STABLE_FOR seconds: a JS or meta-refresh redirect page
    ("Yönlendirme Yapılıyor…") has no password field and no content, and reading
    it before it moves on is exactly how the old flow concluded "signed in".
    """
    if wait_for:
        with contextlib.suppress(Exception):
            await (await locate(page, wait_for)).wait_for(state="visible", timeout=NAV_TIMEOUT)
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=quiet_ms)
    deadline = time.time() + STABLE_MAX
    last, since = page.url, time.time()
    while time.time() < deadline:
        await asyncio.sleep(0.25)
        if page.is_closed():
            return
        if navigating(page):
            # Its own clock bounds this wait; the stillness starts over after it.
            since = time.time()
            deadline = since + STABLE_MAX
        elif page.url != last:
            last, since = page.url, time.time()
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT)
        elif time.time() - since >= STABLE_FOR:
            break
    if wait_ms:
        await page.wait_for_timeout(min(wait_ms, 15_000))


async def landed(run: dict) -> None:
    """Settle after an interaction, following it into a tab it opened."""
    page = active_page(run)
    if not page.is_closed():
        await settle(page, quiet_ms=2500)
        await follow_new_tab(run, page)
    if run["pages"] and active_page(run) is not page:
        await settle(active_page(run))


async def goto(run: dict, url: str) -> int | None:
    """Navigate; a URL that answers with a file is a download, not an error."""
    page = active_page(run)
    # The profiles on this container's own disk hold cookies: file:, chrome: and
    # friends are never a place an agent has business going.
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("only http:// and https:// addresses can be opened")
    try:
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        return resp.status if resp else None
    except Exception as e:  # noqa: BLE001
        if "Download is starting" in str(e):
            await finish_downloads(run, wait_s=5.0)
            if run["downloads"]:
                return 200
        raise


# ── Steps ────────────────────────────────────────────────────────────────────


async def locate(page: Page, target: str, live: bool = False):
    """A locator for an AI-mode ref (e12) or any Playwright selector, searched
    in the top document and every child frame — a person clicking a button
    neither knows nor cares which document it lives in."""
    target = (target or "").strip()
    if _REF_RE.match(target):
        ref = target.removeprefix("ref=")
        # A live window resolves a ref against the tree the model was shown. Re-
        # reading first would renumber a page that changed underneath it, and
        # e12 would quietly become some other button.
        if not live:
            await ai_snapshot(page)
        elif not await page.locator(f"aria-ref={ref}").count():
            raise ValueError(f"{ref} is not on the page any more — use the refs from the newest result")
        return page.locator(f"aria-ref={ref}")
    try:
        loc = page.locator(target).first
        if await loc.count():
            return loc
    except Exception:  # noqa: BLE001
        pass
    for frame in page.frames:
        if frame is page.main_frame:
            continue
        try:
            loc = frame.locator(target).first
            if await loc.count():
                return loc
        except Exception:  # noqa: BLE001
            continue
    return page.locator(target).first


def _tab_index(raw) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"needs a tab index, got {raw!r}") from None


async def cursor_moved_to_a_field(page: Page, loc) -> bool:
    """Whether clicking `loc` made it go away and put the cursor in another text
    field — and never a password field, which only a saved login may fill."""
    with contextlib.suppress(Exception):
        if await loc.count() and await loc.is_visible():
            return False
        return await page.evaluate("""() => {
          const e = document.activeElement;
          return !!e && !e.readOnly && !e.disabled && (e.isContentEditable || e.tagName === 'TEXTAREA'
            || (e.tagName === 'INPUT' && ['text','search','email','tel','url','number',''].includes(
                (e.getAttribute('type') || '').toLowerCase())));
        }""")
    return False


async def run_step(step: dict, run: dict) -> str:
    """One step against the call's active tab; returns a one-line account.

    `target` is a ref from the snapshot (e12) or a Playwright selector.
    """
    if not isinstance(step, dict):
        raise ValueError(f"a step must be an object, got {type(step).__name__}")
    action = (step.get("action") or "").strip().lower()
    target = str(step.get("target") or "")
    value = step.get("value")
    live = bool(run.get("live"))
    page = active_page(run)

    if action == "goto":
        status = await goto(run, target or str(value or ""))
        await settle(page)
        return f"goto {page.url} → {status if status is not None else '?'}"
    if action == "click":
        await (await locate(page, target, live)).click(timeout=ACT_TIMEOUT)
        await landed(run)
        return f"click {target}"
    if action == "double_click":
        await (await locate(page, target, live)).dblclick(timeout=ACT_TIMEOUT)
        await landed(run)
        return f"double_click {target}"
    if action == "click_at":
        # For what has no element: a canvas, a map, a drawn chart. Coordinates
        # are the pixels of the screenshot the model was shown.
        x, _, y = str(value or target).partition(",")
        try:
            point = float(x), float(y)
        except ValueError:
            raise ValueError("click_at needs value like '640,380'") from None
        await page.mouse.click(*point)
        await landed(run)
        return f"click_at {value or target}"
    if action in ("fill", "type"):
        loc = await locate(page, target, live)
        # Readonly-until-focus fields (an anti-autofill trick) unlock on click.
        with contextlib.suppress(Exception):
            await loc.click(timeout=ACT_TIMEOUT)
        try:
            if action == "fill":
                await loc.fill(str(value or ""), timeout=SWAP_TIMEOUT)
            else:
                # Real keystrokes, for fields whose JS listens to keydown. The wait
                # is for the field, so a long text still gets all the time it needs.
                await loc.focus(timeout=SWAP_TIMEOUT)
                await loc.press_sequentially(str(value or ""), timeout=ACT_TIMEOUT)
        except PlaywrightTimeout:
            # Search boxes that swap themselves for a richer one when clicked
            # (Wikipedia's) leave the ref pointing at the old one, with the cursor
            # already in the new. Type where the cursor is, as a person would.
            if not await cursor_moved_to_a_field(page, loc):
                raise
            await page.keyboard.press("ControlOrMeta+A")
            if action == "fill":
                await page.keyboard.insert_text(str(value or ""))
            else:
                await page.keyboard.type(str(value or ""))
        return f"{action} {target}"
    if action == "select":
        await (await locate(page, target, live)).select_option(str(value or ""), timeout=ACT_TIMEOUT)
        await landed(run)
        return f"select {target} = {value}"
    if action == "check":
        await (await locate(page, target, live)).check(timeout=ACT_TIMEOUT)
        return f"check {target}"
    if action == "uncheck":
        await (await locate(page, target, live)).uncheck(timeout=ACT_TIMEOUT)
        return f"uncheck {target}"
    if action == "press":
        if target:
            await (await locate(page, target, live)).press(str(value or "Enter"))
        else:
            await page.keyboard.press(str(value or "Enter"))
        await landed(run)
        return f"press {value or 'Enter'}"
    if action == "hover":
        await (await locate(page, target, live)).hover(timeout=ACT_TIMEOUT)
        return f"hover {target}"
    if action == "drag":
        source = await locate(page, target, live)
        await source.drag_to(await locate(page, str(value or ""), live), timeout=ACT_TIMEOUT)
        return f"drag {target} → {value}"
    if action == "scroll":
        await page.mouse.wheel(0, int(value or 900))
        return f"scroll {value or 900}"
    if action == "resize":
        dims = str(value or "").lower().split("x")
        if len(dims) != 2 or not all(d.isdigit() for d in dims):
            raise ValueError("resize needs value like '390x844' (widthxheight)")
        await page.set_viewport_size({"width": int(dims[0]), "height": int(dims[1])})
        return f"resize {value}"
    if action == "wait_for":
        await (await locate(page, target, live)).wait_for(state="visible", timeout=NAV_TIMEOUT)
        return f"wait_for {target}"
    if action == "wait":
        await page.wait_for_timeout(min(int(value or 1000), 15_000))
        return f"wait {value or 1000}ms"
    if action == "back":
        await page.go_back(timeout=NAV_TIMEOUT)
        await settle(page)
        return f"back → {page.url}"
    if action == "forward":
        await page.go_forward(timeout=NAV_TIMEOUT)
        await settle(page)
        return f"forward → {page.url}"
    if action == "reload":
        await page.reload(wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        await settle(page)
        return f"reload {page.url}"
    if action == "read":
        text = (await (await locate(page, target, live)).inner_text(timeout=ACT_TIMEOUT)
                if target else await page_text(page))
        start = max(0, int(value or 0))
        chunk = text[start:start + MAX_READ]
        more = (f"\n…({len(text)} characters in all; continue with value={start + MAX_READ})"
                if len(text) > start + MAX_READ else "")
        run["outputs"].append({"label": f"Text of {target or 'the page'}", "text": chunk + more})
        return f"read {target or 'page'}"
    if action == "snapshot":
        if target:
            tree = await (await locate(page, target, live)).aria_snapshot(mode="ai")
            # A partial tree replaces the page's ref table; take the whole one
            # again so every ref already shown keeps working.
            await ai_snapshot(page)
            run["outputs"].append({"label": f"Elements inside {target}",
                                   "text": tree[:MAX_WINDOW_ARIA]})
        return f"snapshot {target}".strip()
    if action == "screenshot":
        token = uuid.uuid4().hex
        path = ARTIFACT_DIR / f"{token}__screenshot.png"
        await page.screenshot(path=str(path), full_page=bool(value))
        run["downloads"].append({"token": token, "name": "screenshot.png",
                                 "size": path.stat().st_size, "url": page.url,
                                 "screenshot": True})
        return f"screenshot of {page.url}"
    if action == "evaluate":
        # Full power, like @playwright/mcp's browser_evaluate. Scoped to an
        # element when target is set (value is then `el => …`).
        js = str(value or "")
        if not js:
            raise ValueError("evaluate needs a JS expression in 'value'")
        if target:
            result = await (await locate(page, target, live)).evaluate(js, timeout=ACT_TIMEOUT)
        else:
            result = await page.evaluate(js)
        return "evaluate → " + ("null" if result is None else json.dumps(result, default=str)[:8000])
    if action == "upload_file":
        path = (run.get("uploads") or {}).get(str(value or ""))
        if not path:
            raise ValueError(f"no attached file named '{value}'")
        loc = await locate(page, target, live)
        if await loc.evaluate("e => e.tagName === 'INPUT' && e.type === 'file'"):
            await loc.set_input_files(path, timeout=ACT_TIMEOUT)
        else:
            # The styled "choose file" button most sites show instead.
            async with page.expect_file_chooser(timeout=ACT_TIMEOUT) as chooser:
                await loc.click(timeout=ACT_TIMEOUT)
            await (await chooser.value).set_files(path)
        return f"upload_file {target} ← {value}"
    if action == "new_tab":
        new_page = await run["context"].new_page()
        wire_page(run, new_page)
        run["pages"].append(new_page)
        run["active"] = len(run["pages"]) - 1
        dest = str(target or value or "")
        if dest:
            await goto(run, dest)
            await settle(new_page)
        return f"new_tab → tab {run['active']}" + (f" ({dest})" if dest else "")
    if action == "switch_tab":
        idx = _tab_index(value if value is not None else target)
        if idx < 0 or idx >= len(run["pages"]):
            raise ValueError(f"no tab {idx} — {len(run['pages'])} open (0-indexed)")
        run["active"] = idx
        return f"switch_tab → tab {idx}"
    if action == "close_tab":
        idx = _tab_index(value if value is not None else target)
        if len(run["pages"]) == 1:
            raise ValueError("cannot close the only tab")
        if idx < 0 or idx >= len(run["pages"]):
            raise ValueError(f"no tab {idx} — {len(run['pages'])} open (0-indexed)")
        closing = run["pages"][idx]
        await closing.close()
        with contextlib.suppress(Exception):
            await active_page(run).bring_to_front()
        return f"close_tab {idx}"
    raise ValueError(
        f"unknown action '{action}' — use goto, click, double_click, click_at, fill, type, "
        f"select, check, uncheck, press, hover, drag, scroll, resize, wait, wait_for, back, "
        f"forward, reload, read, snapshot, screenshot, evaluate, "
        f"upload_file, new_tab, switch_tab, close_tab"
    )


# ── Login ────────────────────────────────────────────────────────────────────

_PASSWORD = "input[type=password]"


async def find_login_frame(page: Page):
    """The frame holding a VISIBLE password field, or None.

    Visible matters: plenty of signed-in pages keep a hidden login form in the
    DOM, and counting it made every page look like a login wall.
    """
    for frame in page.frames:
        try:
            boxes = frame.locator(_PASSWORD)
            for i in range(min(await boxes.count(), 5)):
                if await boxes.nth(i).is_visible():
                    return frame
        except Exception:  # noqa: BLE001
            continue
    return None


def frame_origin(frame) -> str:
    """scheme://host[:port] of the document holding the form. A srcdoc or blank
    frame belongs to whoever wrote it, which is its parent."""
    while frame is not None:
        parts = urlsplit(frame.url)
        if parts.scheme in ("http", "https"):
            return f"{parts.scheme}://{parts.netloc}".lower()
        frame = frame.parent_frame
    return ""


# Marks the username box and the form's own submit control by STRUCTURE — the
# last visible text-like input before the password field, and the submit
# control of the password field's form — never by what the markup is named.
_MARK_FORM_JS = """
() => {
  const visible = el => { const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const pwd = [...document.querySelectorAll('input[type=password]')].find(visible);
  if (!pwd) return {user: false, submit: false, form: false};
  const textlike = ['text', 'email', 'tel', 'number', ''];
  const inputs = [...document.querySelectorAll('input')];
  let user = null;
  for (const el of inputs) {
    if (el === pwd) break;
    if (textlike.includes((el.getAttribute('type') || '').toLowerCase()) && visible(el) && !el.disabled) user = el;
  }
  if (user) user.setAttribute('data-speda-user', '1');
  let submit = null;
  if (pwd.form) {
    submit = [...pwd.form.querySelectorAll('button, input[type=submit], input[type=image]')]
      .find(el => visible(el) && ((el.tagName === 'BUTTON' && (el.getAttribute('type') || 'submit').toLowerCase() === 'submit')
                                  || el.tagName === 'INPUT'));
  }
  if (submit) submit.setAttribute('data-speda-submit', '1');
  if (pwd.form) pwd.form.setAttribute('data-speda-form', '1');
  return {user: !!user, submit: !!submit, form: !!pwd.form};
}
"""

# ── Captcha reading and the login-control chooser (unchanged) ─────────────────

_CAPTCHA_IMG_HINTS = (
    "img[id*=captcha i]", "img[id*=guvkod i]", "img[id*=güvkod i]",
    "img[alt*=güvenlik i]", "img[alt*=captcha i]",
    "img[title*=güvenlik i]", "img[title*=captcha i]",
)
_CAPTCHA_INPUT_HINTS = (
    "input[id*=seccode i]", "input[name*=seccode i]",
    "input[id*=captcha i]", "input[name*=captcha i]",
)


async def find_captcha(frame):
    img = None
    for sel in _CAPTCHA_IMG_HINTS:
        try:
            loc = frame.locator(sel).first
            if await loc.count():
                img = loc
                break
        except Exception:  # noqa: BLE001
            continue
    if img is None:
        return None, None
    inp = None
    for sel in _CAPTCHA_INPUT_HINTS:
        try:
            loc = frame.locator(sel).first
            if await loc.count():
                inp = loc
                break
        except Exception:  # noqa: BLE001
            continue
    return img, inp


async def solve_captcha_with_vision(png: bytes) -> str | None:
    """Read a "N + M = ?" captcha image with a vision-capable model and
    return the sum as a string, or None on any failure.

    This is the primary solver, not a fallback: the noise these images carry
    (wavy background lines, colored circles overlapping the digits — see
    OSTİM's OBS) is specifically the kind of thing pixel-level OCR struggles
    with and a vision model reads past without effort, the same way a human
    glancing at the image does. It also runs from THIS container rather than
    round-tripping to Igor and back — some portals expire the login session
    faster than that round trip takes, so solving has to happen in the same
    breath as the capture and the submit. That is the whole reason
    OPENAI_API_KEY is configured here at all, bending the "this container
    holds no secrets" isolation rule as a deliberate, narrow exception.
    """
    if not OPENAI_API_KEY:
        return None
    import base64
    try:
        import httpx
    except ImportError:
        return None
    b64 = base64.b64encode(png).decode()
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": (
                                "This is a captcha image showing an arithmetic "
                                "expression like 'N + M = ?'. Reply with ONLY the "
                                "computed numeric answer, nothing else — no words, "
                                "no punctuation."
                            )},
                            {"type": "image_url", "image_url": {
                                "url": f"data:image/png;base64,{b64}"
                            }},
                        ],
                    }],
                    "max_tokens": 10,
                    "temperature": 0,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        text = (data["choices"][0]["message"]["content"] or "").strip()
        digits = re.search(r"-?\d{1,4}", text)
        return digits.group(0) if digits else None
    except Exception as e:  # noqa: BLE001
        logger.warning("captcha_vision_failed err=%s", str(e)[:200])
        return None


_CLICKABLE = "button, input[type=submit], input[type=button], a[href]"


async def choose_element_by_reasoning(frame, description: str):
    """Read every clickable element's own text/attributes and have a model
    pick which one matches `description`, by understanding, not by pixels.

    CSS-hint lists (_SUBMIT_HINTS and friends) encode an assumption about
    markup — button vs. anchor, a type= attribute, an ARIA role someone
    remembered to set — and a portal is free to change any of that without
    changing what a human reads. OSTİM's OBS renders its login control as a
    plain <a> driving a postback, which matched none of the "real button"
    hints and let a later hint grab an unrelated <button> instead (the
    password show/hide toggle).

    A first attempt at the general fix asked a vision model to POINT at the
    control in a screenshot — that failed too, off by over 100px on this
    exact page, because pixel-grounding is a known weak spot for general
    vision-chat models even when reading the same page's TEXT is trivial for
    them. This asks a strictly easier question: given each candidate's own
    label, does IT read as the login button — text classification, not
    spatial guessing, so it plays to the model's actual strength.
    """
    if not OPENAI_API_KEY:
        return None
    try:
        import httpx
    except ImportError:
        return None

    candidates = frame.locator(_CLICKABLE)
    try:
        count = await candidates.count()
    except Exception:  # noqa: BLE001
        return None
    if count == 0:
        return None

    rows = []
    locs = []
    for i in range(min(count, 40)):
        loc = candidates.nth(i)
        try:
            if not await loc.is_visible():
                continue
            text = (await loc.inner_text()).strip()[:60]
            aria = (await loc.get_attribute("aria-label") or "")[:60]
            title = (await loc.get_attribute("title") or "")[:60]
            tag = await loc.evaluate("el => el.tagName.toLowerCase()")
        except Exception:  # noqa: BLE001
            continue
        rows.append(f"{len(locs)}: <{tag}> text={text!r} aria-label={aria!r} title={title!r}")
        locs.append(loc)
    if not rows:
        return None

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                json={
                    "model": "gpt-4o-mini",
                    "messages": [{
                        "role": "user",
                        "content": (
                            "Clickable elements on a web page, one per line as "
                            "index: <tag> text=... aria-label=... title=...\n\n"
                            + "\n".join(rows)
                            + f"\n\nWhich index is: {description}? "
                            "Reply with ONLY the index number, or -1 if none match."
                        ),
                    }],
                    "max_tokens": 10,
                    "temperature": 0,
                },
            )
            resp.raise_for_status()
            text = (resp.json()["choices"][0]["message"]["content"] or "").strip()
        m = re.search(r"-?\d+", text)
        if not m:
            return None
        idx = int(m.group(0))
        if idx < 0 or idx >= len(locs):
            return None
        return locs[idx]
    except Exception as e:  # noqa: BLE001
        logger.warning("choose_element_failed err=%s", str(e)[:200])
        return None


def solve_arithmetic_captcha(png: bytes) -> str | None:
    """Read a two-number "N + M = ?" captcha image and return the sum as a
    string, or None if it couldn't be read with any confidence.

    This style renders the digits in a flat, desaturated color and buries them
    in colored noise circles and wavy lines — the noise is what defeats a
    plain OCR pass, and it is also the thing that gives the digits away: it is
    saturated where the digits are not. Thresholding on saturation isolates
    the glyphs before Tesseract ever sees the image, which is doing the actual
    work here — not the OCR step.
    """
    try:
        from PIL import Image
        import pytesseract
    except ImportError:
        return None
    try:
        im = Image.open(io.BytesIO(png)).convert("RGB")
        px = im.load()
        mask = Image.new("L", im.size, 255)
        mpx = mask.load()
        for y in range(im.height):
            for x in range(im.width):
                r, g, b = px[x, y]
                hi, lo = max(r, g, b), min(r, g, b)
                if hi - lo < 40 and hi < 200:   # low saturation, not near-white
                    mpx[x, y] = 0
        text = pytesseract.image_to_string(
            mask, config="--psm 7 -c tessedit_char_whitelist=0123456789+-x*="
        )
        m = re.search(r"(\d{1,3})\s*([+\-x*])\s*(\d{1,3})", text)
        if not m:
            return None
        a, op, b_ = int(m.group(1)), m.group(2), int(m.group(3))
        if op == "+":
            return str(a + b_)
        if op == "-":
            return str(a - b_)
        return str(a * b_)
    except Exception:  # noqa: BLE001
        return None




async def do_login(page: Page, spec: dict) -> dict:
    """Fill the login form the page is showing, submit, and say honestly
    whether it worked. The page is already on the form; nothing navigates here.

    The verdict: after the page settles, is a visible password field still
    there? That survives every portal's habit of answering a bad password with
    HTTP 200 and a red span. The credential is never logged or returned; a
    Playwright error that would embed it is swallowed, never echoed.
    """
    steps: list[str] = []
    frame = await find_login_frame(page)
    if frame is None:
        return {"ok": False, "message": "No login form on the page.", "steps": steps}

    sel = spec.get("selectors") or {}
    marks = {"user": False, "submit": False, "form": False}
    with contextlib.suppress(Exception):
        marks = await frame.evaluate(_MARK_FORM_JS)

    user_sel = sel.get("username") or ("[data-speda-user]" if marks.get("user") else "")
    pass_sel = sel.get("password") or _PASSWORD
    pass_loc = frame.locator(f"{pass_sel} >> visible=true").first

    if user_sel:
        user_loc = frame.locator(user_sel).first
        with contextlib.suppress(Exception):
            await user_loc.click(timeout=ACT_TIMEOUT)
        try:
            await user_loc.fill(spec.get("username") or "", timeout=ACT_TIMEOUT)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "steps": steps,
                    "message": f"Could not fill the username field ({type(e).__name__})."}
        steps.append("filled username")
    else:
        # The second page of a username-first login asks for the password alone.
        steps.append("no username field on this page")
    with contextlib.suppress(Exception):
        await pass_loc.click(timeout=ACT_TIMEOUT)
    try:
        await pass_loc.fill(spec.get("password") or "", timeout=ACT_TIMEOUT)
    except Exception:  # noqa: BLE001
        # The TimeoutError's call log contains the password. Never touched.
        return {"ok": False, "steps": steps,
                "message": "The password field never became editable."}
    steps.append("filled password")

    cap_img, cap_inp = await find_captcha(frame)
    if cap_img is not None and cap_inp is not None:
        answer, source = None, ""
        with contextlib.suppress(Exception):
            answer = await solve_captcha_with_vision(await cap_img.screenshot())
            source = "vision"
        if answer is None:
            with contextlib.suppress(Exception):
                answer = solve_arithmetic_captcha(await cap_img.screenshot())
                source = "OCR"
        if answer:
            try:
                await cap_inp.click(timeout=ACT_TIMEOUT)
                await cap_inp.fill(answer, timeout=ACT_TIMEOUT)
                steps.append(f"filled captcha via {source}")
            except Exception:  # noqa: BLE001
                steps.append("read the captcha but could not fill its field")
        else:
            steps.append("captcha present and unreadable")

    for extra_sel, extra_val in (spec.get("extra_fields") or {}).items():
        try:
            await frame.locator(extra_sel).first.fill(str(extra_val), timeout=10_000)
            steps.append(f"filled {extra_sel}")
        except Exception as e:  # noqa: BLE001
            steps.append(f"extra field {extra_sel} failed: {type(e).__name__}")

    # The submit control: the owner's selector, else a model reading every
    # clickable's own label, else the password field's own form's submit
    # control, else submitting that form directly (a form with two fields and
    # no submit button ignores Enter), else Enter in the password box.
    submit, how = None, ""
    if sel.get("submit"):
        submit, how = frame.locator(sel["submit"]).first, "configured selector"
    if submit is None and OPENAI_API_KEY:
        submit = await choose_element_by_reasoning(
            frame, "the login/submit control that signs the user in — NOT a password "
                   "show/hide icon, NOT a language switcher, NOT a forgot-password link")
        how = "chosen by reading the labels"
    if submit is None and marks.get("submit"):
        submit, how = frame.locator("[data-speda-submit]").first, "the form's submit control"
    try:
        if submit is not None:
            await submit.click(timeout=ACT_TIMEOUT)
            steps.append(f"submitted via {how}")
        elif marks.get("form"):
            await frame.locator("[data-speda-form]").first.evaluate("f => f.requestSubmit()")
            steps.append("submitted the form directly")
        else:
            await pass_loc.press("Enter")
            steps.append("submitted via Enter")
    except Exception as e:  # noqa: BLE001
        steps.append(f"submit click failed ({type(e).__name__}) — pressing Enter")
        with contextlib.suppress(Exception):
            await pass_loc.press("Enter")

    await settle(page, spec.get("success_selector") or None)

    still_there = await find_login_frame(page) is not None
    ok, reason = not still_there, ""
    if still_there:
        reason = ("still on a login form after submitting — wrong credentials, an "
                  "unread captcha, or a field the form wants")
    if ok and spec.get("success_selector"):
        with contextlib.suppress(Exception):
            ok = await (await locate(page, spec["success_selector"])).count() > 0
            reason = "" if ok else "the success selector never appeared"
    if ok and spec.get("success_url_contains"):
        ok = spec["success_url_contains"].lower() in page.url.lower()
        if not ok:
            reason = f"landed on {page.url}, not a page containing '{spec['success_url_contains']}'"
    if still_there:
        # Never leave the password sitting in a page the agent can inspect.
        with contextlib.suppress(Exception):
            left = await find_login_frame(page)
            boxes = left.locator(_PASSWORD)
            for i in range(min(await boxes.count(), 5)):
                await boxes.nth(i).evaluate("e => { e.value = ''; }")
    return {"ok": ok, "steps": steps, "captcha": cap_img is not None,
            "message": "Signed in." if ok else f"Login did not complete: {reason}"}


async def sign_in(profile: Profile, run: dict, login: dict) -> dict:
    """Answer the login form on screen with a portal's credentials.

    `login` carries the credentials, the `origins` they may be typed on, and
    `want`, the address that was being opened when the form got in the way.
    """
    page = active_page(run)
    frame = await find_login_frame(page)
    if frame is None:
        return {"ok": True, "message": "No login form on screen.", "steps": []}
    origin = frame_origin(frame)
    if origin not in {o.lower() for o in login.get("origins") or []}:
        return {"ok": False, "steps": [], "origin": origin,
                "message": f"The login form belongs to {origin or 'an unknown site'}, not to this portal."}

    async with profile.login_lock:
        want = login.get("want") or ""
        form_path = urlsplit(frame.url).path
        if profile.logins.get(origin, 0) > run["since"]:
            # Another tab got in after this one started loading. Open what we came
            # for again; the login page itself would show its form either way.
            if want and urlsplit(want).path != form_path:
                await goto(run, want)
            else:
                await page.reload(wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            await settle(page)
            if await find_login_frame(page) is None:
                return {"ok": True, "message": "Signed in.", "steps": []}
        if on_hold(profile.name, origin):
            return {"ok": False, "steps": [], "origin": origin, "held": True,
                    "message": "a sign-in failed here minutes ago; waiting before trying again so "
                               "the site doesn't lock the account"}
        result = await do_login(page, login)
        if not result["ok"] and result.get("captcha") and await find_login_frame(page) is not None:
            # Captchas get misread; the site draws a new one each time.
            result = await do_login(page, login)
        if not result["ok"]:
            engine.held[(profile.name, origin)] = time.time()
            return {**result, "origin": origin}

        # Portals drop you on their home page; go where we were headed, unless
        # that WAS the login page — reopening it would only show the form again.
        home = page.url
        if want and urlsplit(want).path != form_path and want.split("#")[0] != home.split("#")[0]:
            with contextlib.suppress(Exception):
                await goto(run, want)
                await settle(page)
            if await find_login_frame(page) is not None:
                # It won't open that address directly. Stay on its home page
                # rather than signing in twice.
                with contextlib.suppress(Exception):
                    await goto(run, home)
                    await settle(page)
        profile.logins[origin] = time.time()
        engine.held.pop((profile.name, origin), None)
        return {**result, "origin": origin, "home": home}


def on_hold(profile_name: str, origin: str) -> bool:
    return time.time() - engine.held.get((profile_name, origin), 0) < LOGIN_HOLD


async def waiting_form(profile_name: str, page: Page, origins: list[str]) -> str:
    """The origin of a visible login form we should answer, or ''. One that just
    refused us is left alone, so the page stays usable by hand meanwhile."""
    frame = await find_login_frame(page)
    origin = frame_origin(frame) if frame is not None else ""
    if origin not in {o.lower() for o in origins} or on_hold(profile_name, origin):
        return ""
    return origin


# ── HTTP surface ─────────────────────────────────────────────────────────────

@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine.start()
    try:
        yield
    finally:
        await engine.stop()


app = FastAPI(title="Speda Browser", docs_url=None, redoc_url=None, lifespan=lifespan)


def check(token: str | None) -> None:
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=401, detail="bad or missing X-Browser-Token")


@app.get("/health")
async def health():
    """Liveness, unauthenticated so a container healthcheck works."""
    return {
        "status": "ok" if engine.browser and engine.browser.is_connected() else "down",
        "active": engine.active,
        "windows": sum(len(p.windows) for p in engine.profiles.values()),
    }


def _attach_files(run: dict, files: dict | None) -> list[Path]:
    paths: list[Path] = []
    for name, b64 in (files or {}).items():
        try:
            data = base64.b64decode(b64)
        except Exception:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"file '{name}' is not valid base64") from None
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=400, detail=f"file '{name}' is over the upload cap")
        path = ARTIFACT_DIR / f"upload_{uuid.uuid4().hex}__{_safe(name)}"
        path.write_bytes(data)
        run["uploads"][name] = str(path)
        paths.append(path)
    return paths


async def list_tabs(run: dict) -> list[dict]:
    tabs = []
    for i, p in enumerate(run["pages"]):
        title = ""
        with contextlib.suppress(Exception):
            title = (await p.title())[:120]
        tabs.append({"index": i, "url": p.url, "title": title})
    return tabs


def _steps(raw) -> list:
    steps = raw or []
    if not isinstance(steps, list):
        raise HTTPException(status_code=400, detail="steps must be a list")
    if len(steps) > MAX_STEPS:
        raise HTTPException(status_code=400, detail=f"at most {MAX_STEPS} steps per call")
    return steps


@app.post("/window")
async def window(body: dict, x_browser_token: str | None = Header(default=None)):
    """Act in the conversation's own browser window and return the page as it now is.

    Body: profile, window, actions[], origins[] (where the caller holds a saved
    login), login{…, origins, want} (the answer to a `login_needed`),
    screenshot, files{name: base64}, dialog_policy, dialog_text, include_network.

    When a login form we have credentials for appears, the call stops there and
    returns `login_needed` with the actions it had left. The caller sends the
    credentials and those actions back; nothing about it reaches the model.
    """
    check(x_browser_token)
    name, key = (body.get("profile") or "").strip(), str(body.get("window") or "").strip()
    if not name or not key:
        raise HTTPException(status_code=400, detail="profile and window are required")
    actions, origins = _steps(body.get("actions")), body.get("origins") or []
    engine.active += 1
    try:
        async with engine.use(name) as profile:
            run = await engine.window(profile, key)
            async with run["lock"]:
                try:
                    return await _act(profile, key, run, actions, origins, body)
                finally:
                    run["used"] = time.time()
    except Busy as e:
        return {"error": str(e)}
    finally:
        engine.active -= 1


async def _act(profile: Profile, key: str, run: dict, actions: list, origins: list, body: dict) -> dict:
    out: dict[str, Any] = {"performed": [], "failed": None, "login": None}
    run["dialog_policy"] = (body.get("dialog_policy") or "dismiss").strip().lower()
    run["dialog_text"] = body.get("dialog_text") or ""
    if not body.get("login"):
        run["since"] = time.time()    # the follow-up call continues the first one
    # Left on disk until the artifact reaper: the page reads the file when its
    # form is submitted, which may be several calls from now.
    _attach_files(run, body.get("files"))

    if not run["pages"]:
        first = (actions[0].get("action") if actions and isinstance(actions[0], dict) else "") or ""
        last = engine.last_urls.pop((profile.name, key), "")
        opens = first.strip().lower() in ("goto", "new_tab")
        if not opens and not last:
            return {**out, "error": "no page is open in this window yet; start with a goto"}
        page = await profile.context.new_page()
        wire_page(run, page)
        run["pages"].append(page)
        run["active"] = 0
        if not opens:
            # Refs from before mean nothing on a fresh load, so do nothing but
            # put the page back and let the model look at it.
            actions, out["reopened"] = [], True
            try:
                await goto(run, last)
                await settle(page)
            except Exception as e:  # noqa: BLE001
                out["failed"] = f"reopening {last} → {str(e)[:300]}"

    if body.get("login"):
        out["login"] = await sign_in(profile, run, body["login"])
        logger.info("login ok=%s", out["login"].get("ok"))
        if not out["login"]["ok"]:
            actions = []

    want = active_page(run).url if out.get("reopened") else ""
    for i, step in enumerate([None, *actions]):
        if step is not None:
            try:
                out["performed"].append(await run_step(step, run))
            except Exception as e:  # noqa: BLE001
                out["failed"] = (f"{json.dumps(step, ensure_ascii=False)} → "
                                 f"{type(e).__name__}: {str(e)[:300]}")
                break
            if not run["pages"]:
                break
            opened = (step.get("action") or "").lower() in ("goto", "new_tab")
            want = str(step.get("target") or step.get("value") or "") if opened else ""
        # A failed sign-in leaves its form on screen; that is the answer, not a
        # reason to ask again.
        if out["login"] and not out["login"]["ok"]:
            break
        # Before the first action, only when there is nothing else to do: a goto
        # is allowed to walk away from a login page.
        if step is None and actions:
            continue
        origin = await waiting_form(profile.name, active_page(run), origins)
        if origin:
            return {**out, "login_needed": {"origin": origin, "want": want},
                    "remaining": actions[i:]}

    if any(isinstance(a, dict) and (a.get("action") or "").lower() in ("click", "press", "click_at")
           for a in actions):
        await finish_downloads(run, wait_s=0.5)
    await finish_downloads(run)

    if run["pages"]:
        page = active_page(run)
        out["url"] = page.url
        with contextlib.suppress(Exception):
            out["title"] = (await page.title())[:200]
        form = await find_login_frame(page)
        out["login_form"] = form is not None
        out["login_held"] = form is not None and on_hold(profile.name, frame_origin(form))
        last_step = actions[-1] if actions and isinstance(actions[-1], dict) else {}
        partial = not out["failed"] and run["outputs"] and (
            (last_step.get("action") or "").lower() in ("read", "snapshot"))
        if not partial:
            tree = await ai_snapshot(page)
            out["aria"] = tree[:MAX_WINDOW_ARIA]
            out["aria_total"] = len(tree)
            out["unchanged"] = bool(actions) and tree == run.get("shown")
            run["shown"] = tree
        if body.get("screenshot"):
            with contextlib.suppress(Exception):
                # CSS pixels, so a point on the picture is a point for click_at.
                shot = await page.screenshot(type="jpeg", quality=70, scale="css")
                out["screenshot_jpeg"] = base64.b64encode(shot).decode()
    else:
        profile.windows.pop(key, None)
        out["closed"] = True
    out.update({"tabs": await list_tabs(run), "active_tab": run["active"],
                "outputs": run["outputs"], "downloads": run["downloads"],
                "console_errors": run["errors"][:5], "dialogs": run["dialogs"]})
    if body.get("include_network"):
        out["network"] = run["network"][-20:]
    # Each result reports what happened since the one before it.
    run.update(outputs=[], downloads=[], errors=[], console=[], dialogs=[])
    return out


@app.post("/forget")
async def forget(body: dict, x_browser_token: str | None = Header(default=None)):
    """Remove every trace of some origins from every agent's profile: cookies,
    site storage, open tabs, and any sign-in hold. Called when the owner removes
    a portal or changes who may use it."""
    check(x_browser_token)
    origins = [str(o).lower().rstrip("/") for o in body.get("origins") or [] if o]
    if not origins:
        raise HTTPException(status_code=400, detail="origins are required")
    hosts = {urlsplit(o).hostname or "" for o in origins} - {""}
    cleared = []
    for directory in sorted(p for p in PROFILE_DIR.iterdir() if p.is_dir()):
        try:
            async with engine.use(directory.name) as profile:
                for run in list(profile.windows.values()):
                    for page in list(run["pages"]):
                        if any((urlsplit(f.url).hostname or "") in hosts for f in page.frames):
                            with contextlib.suppress(Exception):
                                await page.close()
                for c in await profile.context.cookies():
                    domain = c["domain"].lstrip(".")
                    if any(h == domain or h.endswith("." + domain) for h in hosts):
                        await profile.context.clear_cookies(name=c["name"], domain=c["domain"],
                                                            path=c["path"])
                page = await profile.context.new_page()
                try:
                    cdp = await profile.context.new_cdp_session(page)
                    for origin in origins:
                        await cdp.send("Storage.clearDataForOrigin",
                                       {"origin": origin, "storageTypes": SITE_STORAGE})
                finally:
                    await page.close()
                cleared.append(profile.name)
        except Busy as e:
            return {"ok": False, "cleared": cleared, "message": str(e)}
    for held in [k for k in engine.held if k[1] in origins]:
        engine.held.pop(held, None)
    for where in [k for k, url in engine.last_urls.items()
                  if (urlsplit(url).hostname or "") in hosts]:
        engine.last_urls.pop(where, None)
    logger.info("forgot origins=%d profiles=%d", len(origins), len(cleared))
    return {"ok": True, "cleared": cleared}


@app.post("/browse")
async def browse(body: dict, x_browser_token: str | None = Header(default=None)):
    """Open `url` in a tab of its own; log in if a login form shows up and
    credentials came with the call; run `steps`; read the page; close the tab.

    With `profile` the tab opens in that agent's Chrome, so a portal it uses is
    not signed into again for every page; without, in a throwaway context.

    Body: url, profile, steps[], login{username, password, origins, selectors,
    extra_fields, success_selector, success_url_contains}, aria, screenshot (a JPEG of the
    final viewport, inline as base64, for the model to see), wait_for,
    wait_ms, files{name: base64}, dialog_policy, dialog_text,
    include_network, locale.
    """
    check(x_browser_token)
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    steps = _steps(body.get("steps"))
    if body.get("login") and not body.get("profile"):
        raise HTTPException(status_code=400, detail="login needs a profile")

    engine.active += 1
    try:
        if body.get("profile"):
            async with engine.use(body["profile"]) as profile:
                run = new_run(profile.context)
                try:
                    return await _browse(url, steps, run, body, profile)
                finally:
                    for page in list(run["pages"]):
                        with contextlib.suppress(Exception):
                            await page.close()
        context = await engine.new_context(body.get("locale") or "tr-TR")
        try:
            return await _browse(url, steps, new_run(context), body, None)
        finally:
            with contextlib.suppress(Exception):
                await context.close()
    except Busy as e:
        return {"error": str(e)}
    finally:
        engine.active -= 1


async def _browse(url: str, steps: list, run: dict, body: dict, profile: Profile | None) -> dict:
    login = body.get("login") or None
    run["dialog_policy"] = (body.get("dialog_policy") or "dismiss").strip().lower()
    run["dialog_text"] = body.get("dialog_text") or ""
    uploads: list[Path] = []
    try:
        uploads = _attach_files(run, body.get("files"))
        page = await run["context"].new_page()
        wire_page(run, page)
        run["pages"].append(page)

        out: dict[str, Any] = {"performed": [], "failed": None, "login": None}
        try:
            out["status"] = await goto(run, url)
        except Exception as e:  # noqa: BLE001
            return {"error": f"could not load {url}: {str(e)[:400]}"}
        if run["downloads"] and page.url in ("", "about:blank"):
            # The URL was a file. Nothing to read; the file is the answer.
            out.update({"url": url, "title": "", "text": "", "links": [], "images": [],
                        "downloads": run["downloads"]})
            return out
        await settle(page, body.get("wait_for"), int(body.get("wait_ms") or 0))

        # The whole of the login logic: is there a login form? Then log in.
        if await find_login_frame(page) is not None:
            if not login or profile is None:
                out["login"] = {"required": True, "ok": False}
            else:
                out["login"] = {"required": True,
                                **await sign_in(profile, run, {**login, "want": url})}
                logger.info("login ok=%s", out["login"].get("ok"))

        stop_early = bool(out["login"] and not out["login"].get("ok"))
        if not stop_early:
            for step in steps:
                try:
                    out["performed"].append(await run_step(step, run))
                except Exception as e:  # noqa: BLE001
                    out["failed"] = f"{json.dumps(step, ensure_ascii=False)} → {type(e).__name__}: {str(e)[:300]}"
                    break
            if any(isinstance(s, dict) and (s.get("action") or "").lower() in ("click", "press")
                   for s in steps):
                await finish_downloads(run, wait_s=1.0)

        page = active_page(run)
        out.update(await snapshot(page, want_aria=bool(body.get("aria")) or bool(steps)))
        if body.get("screenshot"):
            # For the model to look at, so it rides inline: a viewport JPEG is
            # a few dozen KB, and a token would need a second round trip.
            with contextlib.suppress(Exception):
                shot = await page.screenshot(type="jpeg", quality=70)
                out["screenshot_jpeg"] = base64.b64encode(shot).decode()
        await finish_downloads(run)
        out.update({"downloads": run["downloads"], "console_errors": run["errors"][:5],
                    "console": run["console"], "dialogs": run["dialogs"],
                    "tabs": await list_tabs(run), "active_tab": run["active"]})
        if body.get("include_network"):
            out["network"] = run["network"][-20:]
        return out
    finally:
        for p in uploads:
            with contextlib.suppress(OSError):
                p.unlink()


@app.post("/login")
async def login_check(body: dict, x_browser_token: str | None = Header(default=None)):
    """The Settings panel's "Test" button: open the login page fresh, sign in,
    report. Nothing is kept."""
    check(x_browser_token)
    login_url = (body.get("login_url") or "").strip()
    if not login_url:
        raise HTTPException(status_code=400, detail="login_url is required")
    engine.active += 1
    context = await engine.new_context(body.get("locale") or "tr-TR")
    run = new_run(context)
    try:
        page = await context.new_page()
        wire_page(run, page)
        run["pages"].append(page)
        try:
            await goto(run, login_url)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": f"could not load {login_url}: {str(e)[:300]}"}
        await settle(page)
        if await find_login_frame(page) is None:
            return {"ok": False, "url": page.url, "title": await page.title(),
                    "message": "No login form at the login URL."}
        result = await do_login(page, body)
        logger.info("login_check ok=%s", result.get("ok"))
        if result.get("ok"):
            # The credentials work, so whatever failed earlier is over.
            origin = "://".join(urlsplit(login_url)[:2]).lower()
            for held in [k for k in engine.held if k[1] == origin]:
                engine.held.pop(held, None)
        return {**result, "url": page.url, "title": (await page.title())[:200]}
    finally:
        with contextlib.suppress(Exception):
            await context.close()
        engine.active -= 1


@app.get("/artifact")
async def artifact(token: str = Query(...), x_browser_token: str | None = Header(default=None)):
    """Fetch a captured download or screenshot by token."""
    check(x_browser_token)
    if not re.fullmatch(r"[a-f0-9]{8,40}", token):
        raise HTTPException(status_code=400, detail="bad token")
    for path in ARTIFACT_DIR.glob(f"{token}__*"):
        return FileResponse(str(path), filename=path.name.split("__", 1)[-1])
    raise HTTPException(status_code=404, detail="artifact not found or expired")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")
