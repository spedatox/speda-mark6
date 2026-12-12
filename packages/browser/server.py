# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Speda Browser — the eyes. A Playwright service in its own container.

Same shape as packages/sandbox: a small HTTP service the API talks to over the
internal Docker network, isolated from Igor's secrets and never published to the
internet (CLAUDE.md Security — the CVE-2025-9611 rule applies to any Playwright
surface).

One verb, no state
------------------
  POST /browse   open a URL in a fresh browser. If a login form shows up and
                 the caller sent the portal's credentials, sign in and carry
                 on. Run the steps, read the page, close the browser.

Every call starts from nothing and ends with nothing. No session ids, no tabs
kept open between calls, no cookie jars on disk, no "am I still signed in"
guess. That guess was the failure: the old design probed a stored session,
read a redirect interstitial ("Yönlendirme Yapılıyor") as "already signed in",
and handed the agent a blank tab. Now the page itself answers the question: a
visible password field after the page has settled IS a login page, and the
response to a login page is to log in.

A flow that needs several pages (open the menu, click the category, click the
item) is one call carrying the whole path as steps. To go one step further, the
agent re-sends the same path plus the next step; the browser replays it from the
URL. Replays are deterministic enough for element refs (see below) to line up.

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
No host mounts except its own artifact volume, no access to Igor's .env or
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
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("browser")

STATE_DIR = Path(os.environ.get("BROWSER_STATE_DIR", "/state"))
ARTIFACT_DIR = STATE_DIR / "artifacts"
TOKEN = os.environ.get("BROWSER_TOKEN", "")
# Backs the login-control chooser and the captcha reader below. Absent, both
# fall back (structural submit detection, local OCR) with no behaviour change.
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip().strip('"').strip("'")
PORT = int(os.environ.get("BROWSER_PORT", "9200"))
HEADLESS = os.environ.get("BROWSER_HEADLESS", "1") != "0"

# Ceilings on what can reach a model's context or fill a disk.
MAX_TEXT = 30_000
MAX_ARIA = 16_000
MAX_LINKS = 80
MAX_IMAGES = 8
MIN_IMAGE_PX = 120
MAX_STEPS = 40             # a replayed path plus its next step
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
NAV_TIMEOUT = 45_000       # ms — a navigation is allowed to be slow
ACT_TIMEOUT = 12_000       # ms — an element interaction is not
STABLE_FOR = 1.2           # s the URL must hold still before a page counts as landed
STABLE_MAX = 10.0          # s to wait for that before reading anyway
ARTIFACT_TTL = 3 * 3600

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


class Engine:
    """One Chromium for the container; one fresh context per call."""

    def __init__(self) -> None:
        self._pw = None
        self.browser: Browser | None = None
        self.active = 0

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
        # Cookie jars from the stateful design. Nothing reads them any more,
        # and a signed-in cookie nobody uses is only a liability.
        shutil.rmtree(STATE_DIR / "profiles", ignore_errors=True)
        logger.info("browser_started headless=%s", HEADLESS)

    async def stop(self) -> None:
        if self.browser:
            await self.browser.close()
        if self._pw:
            await self._pw.stop()

    async def new_context(self, locale: str) -> BrowserContext:
        assert self.browser is not None
        context = await self.browser.new_context(
            user_agent=UA,
            locale=locale,
            timezone_id=os.environ.get("TZ", "Europe/Istanbul"),
            viewport={"width": 1440, "height": 900},
            accept_downloads=True,
        )
        await context.add_init_script(_STEALTH_INIT_JS)
        return context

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
    }


def active_page(run: dict) -> Page:
    return run["pages"][run["active"]]


def wire_page(run: dict, page: Page) -> None:
    """Listeners every tab in a call needs — the first and any opened later."""
    page.set_default_timeout(ACT_TIMEOUT)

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


async def settle(page: Page, wait_for: str | None = None, wait_ms: int = 0) -> None:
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
        await page.wait_for_load_state("networkidle", timeout=6000)
    deadline = time.time() + STABLE_MAX
    last, since = page.url, time.time()
    while time.time() < deadline:
        await asyncio.sleep(0.25)
        if page.url != last:
            last, since = page.url, time.time()
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT)
        elif time.time() - since >= STABLE_FOR:
            break
    if wait_ms:
        await page.wait_for_timeout(min(wait_ms, 15_000))


async def goto(run: dict, url: str) -> int | None:
    """Navigate; a URL that answers with a file is a download, not an error."""
    page = active_page(run)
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


async def locate(page: Page, target: str):
    """A locator for an AI-mode ref (e12) or any Playwright selector, searched
    in the top document and every child frame — a person clicking a button
    neither knows nor cares which document it lives in."""
    target = (target or "").strip()
    if _REF_RE.match(target):
        ref = target.removeprefix("ref=")
        await ai_snapshot(page)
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


async def run_step(step: dict, run: dict) -> str:
    """One step against the call's active tab; returns a one-line account.

    `target` is a ref from the snapshot (e12) or a Playwright selector.
    """
    if not isinstance(step, dict):
        raise ValueError(f"a step must be an object, got {type(step).__name__}")
    action = (step.get("action") or "").strip().lower()
    target = str(step.get("target") or "")
    value = step.get("value")
    page = active_page(run)

    if action == "goto":
        status = await goto(run, target or str(value or ""))
        await settle(page)
        return f"goto {page.url} → {status if status is not None else '?'}"
    if action == "click":
        await (await locate(page, target)).click(timeout=ACT_TIMEOUT)
        await settle(page)
        return f"click {target}"
    if action in ("fill", "type"):
        loc = await locate(page, target)
        # Readonly-until-focus fields (an anti-autofill trick) unlock on click.
        with contextlib.suppress(Exception):
            await loc.click(timeout=ACT_TIMEOUT)
        if action == "fill":
            await loc.fill(str(value or ""), timeout=ACT_TIMEOUT)
        else:
            # Real keystrokes, for fields whose JS listens to keydown.
            await loc.press_sequentially(str(value or ""), timeout=ACT_TIMEOUT)
        return f"{action} {target}"
    if action == "select":
        await (await locate(page, target)).select_option(str(value or ""), timeout=ACT_TIMEOUT)
        await settle(page)
        return f"select {target} = {value}"
    if action == "check":
        await (await locate(page, target)).check(timeout=ACT_TIMEOUT)
        return f"check {target}"
    if action == "press":
        if target:
            await (await locate(page, target)).press(str(value or "Enter"))
        else:
            await page.keyboard.press(str(value or "Enter"))
        await settle(page)
        return f"press {value or 'Enter'}"
    if action == "hover":
        await (await locate(page, target)).hover(timeout=ACT_TIMEOUT)
        return f"hover {target}"
    if action == "drag":
        source = await locate(page, target)
        await source.drag_to(await locate(page, str(value or "")), timeout=ACT_TIMEOUT)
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
        await (await locate(page, target)).wait_for(state="visible", timeout=NAV_TIMEOUT)
        return f"wait_for {target}"
    if action == "wait":
        await page.wait_for_timeout(min(int(value or 1000), 15_000))
        return f"wait {value or 1000}ms"
    if action == "back":
        await page.go_back(timeout=NAV_TIMEOUT)
        await settle(page)
        return f"back → {page.url}"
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
            result = await (await locate(page, target)).evaluate(js, timeout=ACT_TIMEOUT)
        else:
            result = await page.evaluate(js)
        return "evaluate → " + ("null" if result is None else json.dumps(result, default=str)[:2000])
    if action == "upload_file":
        path = (run.get("uploads") or {}).get(str(value or ""))
        if not path:
            raise ValueError(f"no attached file named '{value}'")
        await (await locate(page, target)).set_input_files(path, timeout=ACT_TIMEOUT)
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
        await run["pages"].pop(idx).close()
        if run["active"] >= len(run["pages"]):
            run["active"] = len(run["pages"]) - 1
        elif run["active"] > idx:
            run["active"] -= 1
        return f"close_tab {idx}"
    raise ValueError(
        f"unknown action '{action}' — use goto, click, fill, type, select, check, press, "
        f"hover, drag, scroll, resize, wait, wait_for, back, screenshot, evaluate, "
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
    if not user_sel:
        return {"ok": False, "steps": steps,
                "message": "Found the password box but no username field before it. "
                           "Set the username selector on the portal."}
    user_loc = frame.locator(user_sel).first
    pass_loc = frame.locator(f"{pass_sel} >> visible=true").first

    with contextlib.suppress(Exception):
        await user_loc.click(timeout=ACT_TIMEOUT)
    try:
        await user_loc.fill(spec.get("username") or "", timeout=ACT_TIMEOUT)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "steps": steps,
                "message": f"Could not fill the username field ({type(e).__name__})."}
    with contextlib.suppress(Exception):
        await pass_loc.click(timeout=ACT_TIMEOUT)
    try:
        await pass_loc.fill(spec.get("password") or "", timeout=ACT_TIMEOUT)
    except Exception:  # noqa: BLE001
        # The TimeoutError's call log contains the password. Never touched.
        return {"ok": False, "steps": steps,
                "message": "The password field never became editable."}
    steps.append("filled username + password")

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
    return {"ok": ok, "steps": steps,
            "message": "Signed in." if ok else f"Login did not complete: {reason}"}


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


@app.post("/browse")
async def browse(body: dict, x_browser_token: str | None = Header(default=None)):
    """Open `url` in a fresh browser; log in if a login form shows up and
    credentials came with the call; run `steps`; read the page; close.

    Body: url, steps[], login{username, password, selectors, extra_fields,
    success_selector, success_url_contains}, aria, screenshot (a JPEG of the
    final viewport, inline as base64, for the model to see), wait_for,
    wait_ms, files{name: base64}, dialog_policy, dialog_text,
    include_network, locale.
    """
    check(x_browser_token)
    url = (body.get("url") or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="url is required")
    steps = body.get("steps") or []
    if not isinstance(steps, list):
        raise HTTPException(status_code=400, detail="steps must be a list")
    if len(steps) > MAX_STEPS:
        raise HTTPException(status_code=400, detail=f"at most {MAX_STEPS} steps per call")
    login = body.get("login") or None

    engine.reap_artifacts()
    engine.active += 1
    context = await engine.new_context(body.get("locale") or "tr-TR")
    run = new_run(context)
    run["dialog_policy"] = (body.get("dialog_policy") or "dismiss").strip().lower()
    run["dialog_text"] = body.get("dialog_text") or ""
    uploads: list[Path] = []
    try:
        uploads = _attach_files(run, body.get("files"))
        page = await context.new_page()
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
            if not login:
                out["login"] = {"required": True, "ok": False}
            else:
                result = await do_login(page, login)
                out["login"] = {"required": True, **result}
                logger.info("login ok=%s", result.get("ok"))
                if result.get("ok") and page.url.split("#")[0] != url.split("#")[0]:
                    # Portals tend to land on their home page; go where we were asked.
                    with contextlib.suppress(Exception):
                        await goto(run, url)
                        await settle(page, body.get("wait_for"))
                        # A portal that bounces the deep link back to its login
                        # form after a good sign-in gets one more try.
                        if await find_login_frame(page) is not None:
                            retry = await do_login(page, login)
                            out["login"] = {"required": True, **retry}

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
        tabs = []
        for i, p in enumerate(run["pages"]):
            title = ""
            with contextlib.suppress(Exception):
                title = (await p.title())[:120]
            tabs.append({"index": i, "url": p.url, "title": title})
        out.update({"downloads": run["downloads"], "console_errors": run["errors"][:5],
                    "console": run["console"], "dialogs": run["dialogs"],
                    "tabs": tabs, "active_tab": run["active"]})
        if body.get("include_network"):
            out["network"] = run["network"][-20:]
        return out
    finally:
        for p in uploads:
            with contextlib.suppress(OSError):
                p.unlink()
        with contextlib.suppress(Exception):
            await context.close()
        engine.active -= 1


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
