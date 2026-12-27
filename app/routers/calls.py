"""The owner's call rules and recent agent calls, for the phone settings of both clients."""
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.services.calls import Refused

router = APIRouter(prefix='/calls', tags=['calls'])
OWNER = 1


class Reaction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reaction: Literal['wanted', 'unwanted']


@router.get('')
async def overview(request: Request):
    return await request.app.state.calls.overview(OWNER)


@router.delete('/rules/{rule_id}')
async def end_rule(rule_id: str, request: Request):
    try:
        return request.app.state.calls.rule_view(await request.app.state.calls.end_rule(OWNER, rule_id))
    except Refused as exc:
        return JSONResponse(status_code=404, content={'code': exc.code, 'detail': exc.message})


@router.post('/{call_id}/reaction')
async def react(call_id: str, body: Reaction, request: Request):
    try:
        return request.app.state.calls.view(await request.app.state.calls.react(OWNER, call_id, body.reaction))
    except Refused as exc:
        return JSONResponse(status_code=404, content={'code': exc.code, 'detail': exc.message})
