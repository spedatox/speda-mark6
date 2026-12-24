"""SKYFALL PROTOCOL: the owner's own launch rail.

The owner configures projects: a name, an explanation and an endpoint. Arming one opens a
full-screen countdown on their device. If the clock runs out, or they press Fire now, the
request is sent. If they abort, nothing is.

What keeps that true:

  * Agents can arm, by name, and nothing else. No tool creates a project or fires one.
  * Firing needs a live arm. An arm is single use, expires, is withdrawn by an abort, and is
    void if the project was edited after the clock opened. A repeated or late request, or one
    replayed by a reconnecting client, therefore sends nothing.
  * The launch is written down before the request leaves. If the answer is lost, the record
    says the outcome is unknown, and it is never sent again on its own.
  * Header values are stored on the server and never returned. A redirect is followed only on
    the same host, so a credential is never handed to another one.

Internal addresses are allowed: the owner wrote the target, and n8n is a likely one.
"""
import json
import logging
import time
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from app.core import runtime_state
from app.services.coordination_budget import digest

logger = logging.getLogger(__name__)
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
MIN_COUNTDOWN, MAX_COUNTDOWN = 3, 300
FIRE_TIMEOUT = 60.0
ARM_GRACE = 120          # A slow or briefly disconnected device may still finish its clock.
RESPONSE_CHARS = 4000
MASK = runtime_state.MASKED
PINNED = ("name", "url", "method", "body", "headers", "countdown_seconds")


class NotFired(Exception):
    """Nothing was sent. The text is for the owner."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fingerprint(project) -> str:
    return digest({key: project.get(key) for key in PINNED})


def problem(record) -> str:
    """Why a project cannot be used, or an empty string. Checked when saved, not at zero."""
    if not record["name"]:
        return "A project needs a name."
    try:
        url = httpx.URL(record["url"])
    except httpx.InvalidURL:
        url = None
    if url is None or url.scheme not in {"http", "https"} or not url.host:
        return "The endpoint must be a full address starting with http:// or https://."
    if record["method"] not in METHODS:
        return f"The method must be one of {', '.join(METHODS)}."
    if record["body"]:
        try:
            json.loads(record["body"])
        except ValueError as exc:
            return f"The request body is not valid JSON: {exc}"
    try:
        httpx.Headers(record["headers"]).raw
        for key, value in record["headers"].items():
            if any(c in key + value for c in "\r\n\0"):
                raise ValueError
    except (ValueError, UnicodeError):
        return "A header contains characters that cannot be sent."
    if not MIN_COUNTDOWN <= record["countdown_seconds"] <= MAX_COUNTDOWN:
        return f"The countdown must be between {MIN_COUNTDOWN} and {MAX_COUNTDOWN} seconds."
    return ""


def mask(project) -> dict:
    return {**project, "headers": {key: MASK for key in project.get("headers") or {}}, "has_body": bool(project.get("body"))}


def listing() -> list[dict]:
    projects = runtime_state.get_skyfall()["projects"].values()
    return [mask(p) for p in sorted(projects, key=lambda p: p.get("created_at", ""), reverse=True)]


def save(submitted) -> tuple[dict | None, str]:
    """Create or update a project. A header sent back masked keeps its stored value."""
    with runtime_state.skyfall_transaction() as state:
        prior = state["projects"].get(submitted.get("id") or "", {})
        if submitted.get("id") and not prior:
            return None, "This project no longer exists."
        kept = prior.get("headers") or {}
        headers = {}
        for key, value in (submitted.get("headers") or {}).items():
            key = key.strip()
            if not key or (value == MASK and key not in kept):
                continue
            headers[key] = kept[key] if value == MASK else value.strip()
        record = {
            "id": prior.get("id") or uuid4().hex[:12],
            "name": submitted["name"].strip(), "description": (submitted.get("description") or "").strip(),
            "url": submitted["url"].strip(), "method": (submitted.get("method") or "POST").strip().upper(),
            "body": (submitted.get("body") or "").strip(), "headers": headers,
            "countdown_seconds": submitted["countdown_seconds"],
            "created_at": prior.get("created_at") or _now(), "updated_at": _now(),
            "last_fired_at": prior.get("last_fired_at", ""), "last_result": prior.get("last_result", "")}
        if reason := problem(record):
            return None, reason
        if any(p["name"].casefold() == record["name"].casefold() and p["id"] != record["id"]
               for p in state["projects"].values()):
            return None, "Another project already has this name. Names must differ so the right one is armed."
        state["projects"][record["id"]] = record
    return mask(record), ""


def remove(project_id) -> bool:
    with runtime_state.skyfall_transaction() as state:
        state["arms"].pop(project_id, None)
        return state["projects"].pop(project_id, None) is not None


def find(query) -> tuple[dict | None, list[dict]]:
    """The one project the owner named, or none and the candidates to ask about."""
    projects = list(runtime_state.get_skyfall()["projects"].values())
    text = (query or "").strip().casefold()
    if not text:
        return None, projects
    exact = [p for p in projects if text in {p["id"].casefold(), p["name"].casefold()}]
    hits = exact or [p for p in projects if text in p["name"].casefold()]
    return (hits[0] if len(hits) == 1 else None), hits or projects


def arm(project_id) -> dict | None:
    """Open one launch window and return what the countdown shows. Sends nothing."""
    with runtime_state.skyfall_transaction() as state:
        project = state["projects"].get(project_id)
        if project is None:
            return None
        state["arms"][project_id] = {"expires": time.time() + project["countdown_seconds"] + ARM_GRACE,
                                     "fingerprint": _fingerprint(project)}
    logger.warning("skyfall_armed", extra={"project": project_id})
    return {"project_id": project_id, "name": project["name"], "description": project["description"],
            "method": project["method"], "url": project["url"],
            "countdown_seconds": project["countdown_seconds"], "armed_at": _now()}


def live(project_id) -> bool:
    return runtime_state.get_skyfall()["arms"].get(project_id, {}).get("expires", 0) > time.time()


def abort(project_id, remaining=0.0) -> dict:
    with runtime_state.skyfall_transaction() as state:
        withdrawn = state["arms"].pop(project_id, None) is not None
    logger.warning("skyfall_aborted", extra={"project": project_id, "remaining_s": round(remaining, 1)})
    return {"aborted": withdrawn, "fired": False, "project_id": project_id}


def _record(project_id, **fields):
    with runtime_state.skyfall_transaction() as state:
        if project := state["projects"].get(project_id):
            project.update(fields)


def _same_host(before: httpx.URL, after: httpx.URL) -> bool:
    if (before.scheme, before.host, before.port) == (after.scheme, after.host, after.port):
        return True
    return before.host == after.host and before.scheme == "http" and after.scheme == "https" and not after.port


async def fire(project_id, transport=None) -> dict:
    """Send an armed project's request once. Raises NotFired when nothing left the server."""
    started = _now()
    with runtime_state.skyfall_transaction() as state:
        project, window = state["projects"].get(project_id), state["arms"].pop(project_id, None)
        if project is None:
            raise NotFired("This project was deleted, so nothing was sent.")
        if window is None or window["expires"] <= time.time():
            raise NotFired("This countdown is no longer live: it was already used, aborted or has expired. Nothing was sent.")
        if window["fingerprint"] != _fingerprint(project):
            raise NotFired("The project changed after the countdown started, so nothing was sent. Arm it again.")
        before = {key: project.get(key, "") for key in ("last_fired_at", "last_result")}
        project.update(last_fired_at=started, last_result="Sent; the answer was not recorded.")
        project = dict(project)
    headers = dict(project["headers"])
    if project["body"] and not any(key.lower() == "content-type" for key in headers):
        headers["Content-Type"] = "application/json"
    logger.warning("skyfall_fire", extra={"project": project_id, "method": project["method"]})
    result = {"fired": True, "ok": False, "status": 0, "body": "", "truncated": False, "error": "", "started_at": started}
    try:
        async with httpx.AsyncClient(timeout=FIRE_TIMEOUT, transport=transport, trust_env=False) as client:
            request = client.build_request(project["method"], project["url"], headers=headers,
                                           content=project["body"].encode() or None)
            for _ in range(6):
                response = await client.send(request, stream=True)
                target = response.next_request
                if target is None or not _same_host(request.url, target.url):
                    break
                await response.aclose()
                request = target
            result["status"] = response.status_code
            if target is not None:
                result["error"] = f"The endpoint redirected to {target.url.host}, which was not followed."
            content = bytearray()
            async for block in response.aiter_bytes():
                content.extend(block)
                if len(content) > RESPONSE_CHARS * 4:
                    break
            await response.aclose()
            text = content.decode(response.encoding or "utf-8", "replace")
            result.update(ok=response.is_success, body=text[:RESPONSE_CHARS], truncated=len(text) > RESPONSE_CHARS)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.UnsupportedProtocol) as exc:
        if not result["status"]:
            _record(project_id, **before)
            raise NotFired(f"The endpoint could not be reached, so nothing was sent ({type(exc).__name__}).") from None
        result["error"] = "The connection failed after the endpoint answered."
    except (httpx.HTTPError, httpx.StreamError, LookupError) as exc:
        result["error"] = (f"The endpoint answered {result['status']}, but its reply could not be read." if result["status"] else
                           f"The request was sent but no answer arrived ({type(exc).__name__}). It may have taken effect; "
                           "check the endpoint before firing again.")
    result["finished_at"] = _now()
    _record(project_id, last_fired_at=result["finished_at"],
            last_result=str(result["status"]) if result["status"] else "Outcome unknown")
    logger.warning("skyfall_fired", extra={"project": project_id, "status": result["status"]})
    return result
