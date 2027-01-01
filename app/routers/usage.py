# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Token analysis: totals and breakdowns, single calls, and the raw rows as CSV."""
import csv
import io
import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.services.usage_ledger import COLUMNS

router = APIRouter(prefix="/usage", tags=["usage"])

EXPORT_PAGE = 1000


def filters(model: str | None = None, agent_id: str | None = None, purpose: str | None = None,
            day: str | None = None, request_id: str | None = None, session_id: int | None = None,
            cache_reason: str | None = None, status: str | None = None):
    return {"model": model, "agent_id": agent_id, "purpose": purpose, "day": day, "request_id": request_id,
            "session_id": session_id, "cache_reason": cache_reason, "status": status}


@router.get("/summary")
async def summary(request: Request, days: int = Query(default=7, ge=1, le=3650), chosen: dict = Depends(filters)):
    return await request.app.state.usage_ledger.summary(1, days, **chosen)


@router.get("/calls")
async def calls(request: Request, days: int = Query(default=7, ge=1, le=3650), limit: int = Query(default=100, ge=1, le=500),
                offset: int = Query(default=0, ge=0), missed: bool = False, chosen: dict = Depends(filters)):
    return await request.app.state.usage_ledger.calls(1, days=days, limit=limit, offset=offset, missed=missed, **chosen)


def cell(value):
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    # A label beginning with a formula character must open as text in a spreadsheet.
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@") else value


@router.get("/calls.csv")
async def export(request: Request, days: int = Query(default=30, ge=1, le=3650), missed: bool = False,
                 chosen: dict = Depends(filters)):
    ledger = request.app.state.usage_ledger

    async def rows():
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(COLUMNS)
        offset = 0
        while True:
            page = await ledger.calls(1, days=days, limit=EXPORT_PAGE, offset=offset, missed=missed, **chosen)
            writer.writerows([cell(row[name]) for name in COLUMNS] for row in page)
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
            if len(page) < EXPORT_PAGE:
                return
            offset += EXPORT_PAGE

    return StreamingResponse(rows(), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": 'attachment; filename="speda-token-usage.csv"'})
