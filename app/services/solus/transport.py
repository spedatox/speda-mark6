# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Credential validation errors must never echo submitted secrets."""
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute


def ui_root():
    from pathlib import Path
    from app.config import settings
    return Path(settings.solus_ui_dir).resolve() if settings.solus_ui_dir else Path(__file__).resolve().parents[2] / 'static' / 'solus'


def security_headers():
    return {'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'}


def ui_response():
    from pathlib import Path
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    path = ui_root() / 'index.html'
    if not path.is_file():
        raise HTTPException(503, "Build the Solus UI: cd packages/solus; npm ci; npm run build")
    return FileResponse(path, headers={"Cache-Control": "no-cache", **security_headers()})


# Installed-app files that need a fixed address. They are public, like the shell.
APP_FILES = {'sw.js': 'text/javascript', 'manifest.webmanifest': 'application/manifest+json',
             'manifest.tr.webmanifest': 'application/manifest+json'}
APP_FILE_PATHS = frozenset(f'/solus/{name}' for name in APP_FILES)


def app_file_response(name):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    path = ui_root() / name
    if name not in APP_FILES or not path.is_file():
        raise HTTPException(404, "File not found.")
    # Never cached by the browser: a stale worker would hold back updates.
    return FileResponse(path, media_type=APP_FILES[name], headers={"Cache-Control": "no-cache", **security_headers()})


def asset_response(asset_path):
    from pathlib import Path
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    root = (ui_root() / 'assets').resolve()
    path = (root / asset_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Asset not found.")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable", **security_headers()})


class SolusRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def sanitized(request):
            length = request.headers.get('Content-Length', '0')
            if not length.isdecimal() or int(length) > 2_000_000:
                return JSONResponse(status_code=413, content={"detail":"Solus request is too large."})
            try:
                return await handler(request)
            except RequestValidationError as exc:
                errors = [{k: v for k, v in error.items() if k in {"loc", "msg", "type"}} for error in exc.errors()]
                return JSONResponse(status_code=422, content={"detail": errors}, headers={"Cache-Control":"no-store"})
        return sanitized
