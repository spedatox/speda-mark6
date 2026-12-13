# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Render an Office document to page images in the sandbox.

LibreOffice converts the file to PDF and Poppler rasterises the first pages.
The sandbox holds no secrets and the document is deleted after rendering.
Rendering is a review aid, never a gate the API depends on: when the sandbox is
unconfigured or fails, ``render_pages`` returns None and callers say the pages
were not visually checked.
"""

import json
import logging
import re
import uuid
from dataclasses import dataclass

from app.config import settings
from app.schemas.llm import ProviderError
from app.services.remote_tools import request_bytes

logger = logging.getLogger(__name__)

RENDER_TIMEOUT = 110
MAX_PAGE_BYTES = 2 * 1024 * 1024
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


async def render_pages(blob: bytes, suffix: str, *, max_pages: int = 6, dpi: int = 80,
                       first_page: int = 1) -> Rendering | None:
    if not settings.sandbox_url or suffix not in _SUFFIXES:
        return None
    base = settings.sandbox_url.rstrip("/")
    job = uuid.uuid4().hex
    folder = f".render/{job}"
    name = f"document{suffix}"
    try:
        status, _ = await request_bytes("PUT", f"{base}/file", params={"path": f"{folder}/{name}"},
                                        content=blob, timeout=60)
        if status >= 300:
            return None
        status, body = await request_bytes("POST", f"{base}/exec", timeout=RENDER_TIMEOUT + 10, maximum=200_000,
                                           json={"command": _command(name, max_pages, dpi, job, first_page),
                                                 "timeout": RENDER_TIMEOUT, "workdir": folder})
        if status >= 300:
            return None
        result = json.loads(body)
        lines = [line.strip() for line in str(result.get("stdout", "")).splitlines() if line.strip()]
        if result.get("exit_code") != 0 or not lines or not lines[0].isdigit():
            logger.warning("document_render_failed", extra={"stderr": str(result.get("stderr", ""))[:400]})
            return None
        images = []
        for page in lines[1:max_pages + 1]:
            if not re.fullmatch(r"page-\d+\.jpg", page):
                continue
            status, image = await request_bytes("GET", f"{base}/file", params={"path": f"{folder}/{page}"},
                                                maximum=MAX_PAGE_BYTES, timeout=30)
            if status < 300 and image:
                images.append(image)
        return Rendering(page_count=int(lines[0]), images=images, first_page=first_page)
    except (ProviderError, ValueError) as exc:
        logger.warning("document_render_unavailable", extra={"error": str(exc)[:200]})
        return None
    finally:
        try:
            await request_bytes("POST", f"{base}/exec", timeout=20,
                                json={"command": f"rm -rf {folder} /tmp/speda-lo-{job}", "timeout": 10})
        except ProviderError:
            pass
