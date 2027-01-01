# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Render an Office document to page images in the sandbox.

LibreOffice converts the file to PDF and Poppler rasterises the first pages.
The sandbox holds no secrets and the document is deleted after rendering.
Rendering is a review aid, never a gate the API depends on: when the sandbox is
unconfigured or fails, ``render_pages`` returns None and callers say the pages
were not visually checked.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

from app.config import settings
from app.schemas.llm import ProviderError
from app.services.remote_tools import request_bytes

logger = logging.getLogger(__name__)

RENDER_TIMEOUT = 110
MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_PDF_BYTES = 60 * 1024 * 1024
CONVERT_SECONDS = 480
POLL_SECONDS = 2
KEPT_FILES, KEPT_BYTES = 8, 150 * 1024 * 1024
_SUFFIXES = {".docx", ".xlsx", ".pptx", ".odt", ".doc", ".pdf"}


@dataclass
class Rendering:
    page_count: int
    images: list[bytes]          # JPEG, consecutive pages from first_page
    first_page: int = 1

    def blocks(self, label: str) -> list[dict]:
        import base64
        out: list[dict] = []
        for number, image in enumerate(self.images, self.first_page):
            out.append({"type": "text", "text": f"{label}, page {number} of {self.page_count}:"})
            out.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(image).decode("ascii")}})
        return out


def _command(name: str, max_pages: int, dpi: int, job: str, first_page: int = 1) -> str:
    profile = f"/tmp/speda-lo-{job}"
    convert = (f"HOME={profile} soffice -env:UserInstallation=file://{profile} --headless "
               f"--convert-to pdf --outdir . {name} >/dev/null 2>&1")
    if name.endswith(".pdf"):
        convert = "true"
    pdf = re.sub(r"\.[a-z]+$", ".pdf", name)
    last = first_page + max_pages - 1
    pages = (f"pdftoppm -r {dpi} -jpeg -jpegopt quality=72 -f {first_page} -l {last} {pdf} page; "
             f"ls page-*.jpg | sort -V; "
             if max_pages > 0 else "")
    return f"set -e; {convert}; pdfinfo {pdf} | sed -n 's/^Pages: *//p'; {pages}rm -rf {profile}"


async def sandbox_job(files: dict[str, bytes], command: str, *, timeout: int, collect=None,
                      job: str | None = None, output_bytes: int = 200_000, fetch_bytes: int = MAX_PAGE_BYTES):
    """Run one command over uploaded files in a fresh sandbox folder, then delete it.

    ``collect(stdout)`` names files the command wrote that should be fetched back.
    Returns (result, fetched) or None when the sandbox is unconfigured or fails.
    """
    if not settings.sandbox_url:
        return None
    base = settings.sandbox_url.rstrip("/")
    job = job or uuid.uuid4().hex
    folder = f".render/{job}"
    try:
        for name, blob in files.items():
            status, _ = await request_bytes("PUT", f"{base}/file", params={"path": f"{folder}/{name}"},
                                            content=blob, timeout=60)
            if status >= 300:
                return None
        status, body = await request_bytes("POST", f"{base}/exec", timeout=timeout + 10, maximum=output_bytes,
                                           json={"command": command, "timeout": timeout, "workdir": folder})
        if status >= 300:
            return None
        result = json.loads(body)
        fetched: dict[str, bytes] = {}
        for path in (collect(str(result.get("stdout", ""))) if collect and result.get("exit_code") == 0 else []):
            status, data = await request_bytes("GET", f"{base}/file", params={"path": f"{folder}/{path}"},
                                               maximum=fetch_bytes, timeout=60)
            if status < 300 and data:
                fetched[path] = data
        return result, fetched
    except (ProviderError, ValueError) as exc:
        logger.warning("sandbox_job_unavailable", extra={"error": str(exc)[:200]})
        return None
    finally:
        try:
            await request_bytes("POST", f"{base}/exec", timeout=20,
                                json={"command": f"rm -rf {folder} /tmp/speda-lo-{job}", "timeout": 10})
        except ProviderError:
            pass


async def render_pages(blob: bytes, suffix: str, *, max_pages: int = 6, dpi: int = 80,
                       first_page: int = 1) -> Rendering | None:
    if suffix not in _SUFFIXES:
        return None
    job = uuid.uuid4().hex
    name = f"document{suffix}"

    def pages(stdout: str) -> list[str]:
        lines = [line.strip() for line in stdout.splitlines() if line.strip()]
        return [p for p in lines[1:max_pages + 1] if re.fullmatch(r"page-\d+\.jpg", p)]

    async with _office_slot():
        done = await sandbox_job({name: blob}, _command(name, max_pages, dpi, job, first_page),
                                 timeout=RENDER_TIMEOUT, collect=pages, job=job)
    if done is None:
        return None
    result, fetched = done
    lines = [line.strip() for line in str(result.get("stdout", "")).splitlines() if line.strip()]
    if result.get("exit_code") != 0 or not lines or not lines[0].isdigit():
        logger.warning("document_render_failed", extra={"stderr": str(result.get("stderr", ""))[:400]})
        return None
    return Rendering(page_count=int(lines[0]), images=[fetched[p] for p in pages(result["stdout"]) if p in fetched],
                     first_page=first_page)


async def convert_to_pdf(blob: bytes, suffix: str) -> bytes | None:
    """The whole document as one PDF.

    A slide deck full of formulas takes LibreOffice about a minute on the sandbox's single
    processor, and a big one longer than one sandbox command may run. So the conversion runs
    on its own there, and this asks every few seconds whether it has finished.
    """
    if not settings.sandbox_url or suffix not in _SUFFIXES - {".pdf"}:
        return None
    base, job = settings.sandbox_url.rstrip("/"), uuid.uuid4().hex
    folder, profile = f".render/{job}", f"/tmp/speda-lo-{job}"

    async def run(command):
        status, body = await request_bytes("POST", f"{base}/exec", timeout=30, maximum=20_000,
                                           json={"command": command, "timeout": 20, "workdir": folder})
        return str(json.loads(body).get("stdout", "")).strip() if status < 300 else ""

    try:
        status, _ = await request_bytes("PUT", f"{base}/file", params={"path": f"{folder}/document{suffix}"},
                                        content=blob, timeout=60)
        if status >= 300:
            return None
        convert = (f"HOME={profile} timeout {CONVERT_SECONDS} soffice -env:UserInstallation=file://{profile} "
                   f"--headless --convert-to pdf --outdir . document{suffix}; touch finished")
        await run(f"setsid sh -c '{convert}' >/dev/null 2>&1 </dev/null & echo started")
        give_up = time.monotonic() + CONVERT_SECONDS + 30
        while await run("[ -e finished ] && echo finished") != "finished":
            if time.monotonic() > give_up:
                logger.warning("document_conversion_unfinished", extra={"suffix": suffix})
                return None
            await asyncio.sleep(POLL_SECONDS)
        status, data = await request_bytes("GET", f"{base}/file", params={"path": f"{folder}/document.pdf"},
                                           maximum=MAX_PDF_BYTES, timeout=60)
        return data if status < 300 and data else None
    except (ProviderError, ValueError) as exc:
        logger.warning("document_conversion_failed", extra={"error": str(exc)[:200]})
        return None
    finally:
        try:
            # Two commands: the brackets keep the pattern from matching, and killing, its own shell.
            for command in (f"pkill -f '[s]peda-lo-{job}'", f"rm -rf {folder} {profile}"):
                await request_bytes("POST", f"{base}/exec", timeout=20, json={"command": command, "timeout": 10})
        except ProviderError:
            pass


_finished: OrderedDict[str, bytes] = OrderedDict()
_running: dict[str, asyncio.Task] = {}


async def office_pdf(blob: bytes, suffix: str) -> bytes | None:
    """An Office file as PDF, converted once however many ask for it.

    The work belongs to no caller: a tool call that runs out of time leaves it running, and
    the next call gets the result. One file converts at a time, since two share one processor
    and both end up too slow.
    """
    key = hashlib.sha256(blob).hexdigest()
    if key in _finished:
        _finished.move_to_end(key)
        return _finished[key]
    task = _running.get(key)
    if task is None:
        async def convert():
            try:
                async with _office_slot():
                    document = await convert_to_pdf(blob, suffix)
                if document:
                    _finished[key] = document
                    while len(_finished) > 1 and (len(_finished) > KEPT_FILES
                                                  or sum(map(len, _finished.values())) > KEPT_BYTES):
                        _finished.popitem(last=False)
                return document
            finally:
                _running.pop(key, None)
        task = _running[key] = asyncio.create_task(convert())
    return await asyncio.shield(task)


def prepare(blob: bytes, name: str) -> None:
    """Start converting a deck the moment it arrives, so its pages are ready when the agent asks."""
    if settings.sandbox_url and name.lower().endswith(".pptx"):
        work = asyncio.create_task(office_pdf(blob, ".pptx"))
        _early.add(work)
        work.add_done_callback(_early.discard)


_early: set[asyncio.Task] = set()
_slots: dict[int, asyncio.Lock] = {}


def _office_slot() -> asyncio.Lock:
    """One LibreOffice at a time, per event loop."""
    return _slots.setdefault(id(asyncio.get_running_loop()), asyncio.Lock())
