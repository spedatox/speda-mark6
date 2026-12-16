"""The public face of the domain: home page, privacy policy and terms.

Google's brand verification needs a public home page that explains the app and links its
privacy policy, all on the verified domain. These pages are static, carry no private data and
need no API key; every other path still does (app/middleware/auth.py).
"""
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

router = APIRouter(include_in_schema=False)

SITE = Path(__file__).resolve().parent.parent / "static" / "public"
PAGES = {"/": "index.html", "/privacy": "privacy.html", "/terms": "terms.html",
         "/site.css": "site.css", "/logo.png": "logo.png"}
HEADERS = {"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer"}


def _page(name: str):
    async def serve():
        return FileResponse(SITE / name, headers=HEADERS)
    return serve


for path, name in PAGES.items():
    router.add_api_route(path, _page(name), methods=["GET", "HEAD"])
