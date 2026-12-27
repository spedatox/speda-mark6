"""LIFEBOAT PROTOCOL: which Docker images on the server are obsolete, and removing exactly those.

Docker calls every image without a container "unused", and `docker image prune -a` deletes them all.
On this server that is wrong: coding and security containers exist only while a job runs, so their
images are idle most of the time, and an older image of a service is its way back after a bad update.
`inventory` therefore gives each image a verdict and a reason, and `remove` deletes only images named
to it, one by one, judging each again at that moment.

Verdicts: `keep` is never removed here. `obsolete` is what a cleanup means. `ask` has no known user,
so the owner decides on it by name. Orion clears `obsolete` images without being asked when the disk
runs short; nothing else goes unattended.
"""

import asyncio
import json
import time

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings

SOCKET = "/var/run/docker.sock"
RECENT_DAYS = 7
GB = 1024 ** 3


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=SOCKET), base_url="http://docker",
                             timeout=120, trust_env=False)


def configured() -> dict[str, list[str]]:
    """Images the app starts on demand, with the jobs that need them."""
    try:
        images = json.loads(settings.project_cell_images or "{}")
    except ValueError:
        images = {}
    if not isinstance(images, dict):
        images = {}
    uses: dict[str, list[str]] = {}
    for role, reference in images.items():
        uses.setdefault(str(reference), []).append(f"{role} jobs")
    if settings.project_cell_image:
        uses.setdefault(settings.project_cell_image, []).append("project jobs")
    return uses


async def pinned() -> dict[str, list[str]]:
    """Images project environments are fixed to by ID, whatever the configured image is now."""
    from app.database import AsyncSessionLocal
    from app.models.coordination import ProjectOperation
    async with AsyncSessionLocal() as db:
        rows = list(await db.scalars(select(ProjectOperation).where(
            ProjectOperation.kind == "cloud_environment", ProjectOperation.status.in_(["published", "ready"]))))
    # A new run takes the project's latest published environment; `ready` ones may be published next.
    latest = {row.project_id: row for row in sorted(
        (row for row in rows if row.status == "published"), key=lambda row: row.details.get("published_at", ""))}
    chosen = [*latest.values(), *(row for row in rows if row.status == "ready")]
    return {row.details["image"]: ["a project environment"] for row in chosen if row.details.get("image")}


def _repository(reference: str) -> str:
    name = reference.split("@", 1)[0]
    head, _, tail = name.rpartition("/")
    return (head + "/" if head else "") + tail.split(":", 1)[0]


def classify(images: list[dict], containers: list[dict], needed: dict[str, list[str]], now: float) -> list[dict]:
    """`needed` maps an image ID to the jobs that start it on demand."""
    users: dict[str, list[str]] = {}
    for item in containers:
        name = (item.get("Names") or ["?"])[0].lstrip("/")
        users.setdefault(item.get("ImageID", ""), []).append(
            name if item.get("State") == "running" else f"{name} (not running)")
    rows = []
    for image in images:
        tags = [tag for tag in image.get("RepoTags") or [] if tag != "<none>:<none>"]
        digests = [ref for ref in image.get("RepoDigests") or [] if ref != "<none>@<none>"]
        rows.append({"id": image["Id"], "names": tags or digests, "created": image.get("Created", 0),
                     "repositories": {_repository(ref) for ref in tags or digests},
                     "age_days": int(max(0, now - image.get("Created", 0)) // 86400),
                     "size_gb": round(image.get("Size", 0) / GB, 2)})
    rows.sort(key=lambda row: row["created"], reverse=True)
    live = {repo for row in rows if row["id"] in users or row["id"] in needed for repo in row["repositories"]}
    way_back: set[str] = set()
    for row in rows:
        idle = row["repositories"] & live
        if row["id"] in users:
            verdict, reason = "keep", "Used by " + ", ".join(sorted(users[row["id"]]))
        elif row["id"] in needed:
            verdict, reason = "keep", "Started on demand for " + ", ".join(needed[row["id"]])
        elif not row["names"]:
            verdict, reason = "obsolete", "Has no name and nothing uses it"
        elif row["age_days"] < RECENT_DAYS:
            verdict, reason = "keep", f"Newer than {RECENT_DAYS} days, so it may be about to be used"
        elif idle - way_back:
            verdict, reason = "keep", "The previous version of " + ", ".join(sorted(idle)) + ", for going back"
        elif idle:
            verdict, reason = "obsolete", "Older than the version in use and the one kept for going back"
        else:
            verdict, reason = "ask", "Nothing known uses it"
        # The newest idle image of a service in use is its way back, whichever rule kept it.
        if verdict == "keep" and row["id"] not in users and row["id"] not in needed:
            way_back |= idle
        row.update(verdict=verdict, reason=reason)
    return rows


async def _get(http: httpx.AsyncClient, path: str, **params):
    reply = await http.get(path, params=params)
    reply.raise_for_status()
    return reply.json()


async def _survey(http: httpx.AsyncClient) -> tuple[list[dict], list[dict]]:
    images, containers, fixed = await asyncio.gather(
        _get(http, "/images/json"), _get(http, "/containers/json", all="true"), pinned())
    needed: dict[str, list[str]] = {}
    missing = []
    for reference, jobs in [*configured().items(), *fixed.items()]:
        reply = await http.get(f"/images/{reference}/json")
        if reply.status_code == 404:
            missing.append({"image": reference, "needed_for": jobs})
            continue
        reply.raise_for_status()
        needed.setdefault(reply.json()["Id"], []).extend(jobs)
    return classify(images, containers, needed, time.time()), missing


def _public(row: dict) -> dict:
    return {"image": row["names"][0] if row["names"] else row["id"], "size_gb": row["size_gb"],
            "age_days": row["age_days"], "reason": row["reason"],
            **({"also_named": row["names"][1:]} if row["names"][1:] else {})}


def _unavailable(exc: Exception) -> dict:
    return {"status": "error", "reason": f"The images could not be checked ({type(exc).__name__}). Nothing was removed."}


async def inventory() -> dict:
    try:
        async with client() as http:
            rows, missing = await _survey(http)
    except (httpx.HTTPError, SQLAlchemyError, OSError, ValueError, KeyError) as exc:
        return _unavailable(exc)
    report = {"status": "ok"}
    for verdict in ("obsolete", "ask", "keep"):
        report[verdict] = [_public(row) for row in rows if row["verdict"] == verdict]
    report["missing"] = missing
    report["note"] = ("Sizes overlap where images share layers. `missing` images are configured but not on the "
                      "server, so the jobs that need them cannot start.")
    return report


async def clear_obsolete() -> dict:
    """The cleanup Orion does on his own: every obsolete image and nothing else. `ask` lists what the owner may decide."""
    report = await inventory()
    if report["status"] != "ok":
        return {**report, "removed": []}
    names = [item["image"] for item in report["obsolete"]]
    result = await remove(names, unattended=True) if names else {"status": "ok", "removed": []}
    return {**result, "ask": report["ask"][:20]}


async def remove(names: list[str], *, unattended: bool = False) -> dict:
    """Delete the named images. What is in use, needed or a way back is refused whatever is asked.

    Unattended, only what is obsolete at this moment goes; an `ask` image needs the owner.
    """
    removed, refused, failed = [], [], []
    try:
        async with client() as http:
            rows, _ = await _survey(http)
            known = {name: row for row in rows for name in [row["id"], *row["names"]]}
            done: set[str] = set()
            for name in dict.fromkeys(names):
                row = known.get(name)
                if row is None:
                    refused.append({"image": name, "reason": "No image has exactly this name"})
                elif row["verdict"] == "keep":
                    refused.append({"image": name, "reason": row["reason"]})
                elif unattended and row["verdict"] != "obsolete":
                    refused.append({"image": name, "reason": "Nothing known uses it, so the owner decides"})
                elif row["id"] not in done:
                    done.add(row["id"])
                    # Never forced: Docker itself refuses if a container took the image meanwhile.
                    for reference in row["names"] or [row["id"]]:
                        try:
                            reply = await http.delete(f"/images/{reference}")
                            error = "" if reply.status_code in (200, 404) else reply.text[:300]
                        except httpx.HTTPError as exc:
                            error = f"The outcome is unknown ({type(exc).__name__}); list the images again"
                        if error:
                            failed.append({"image": reference, "reason": error})
                            break
                    else:
                        removed.append(_public(row))
            left = {row["Id"] for row in await _get(http, "/images/json")}
    except (httpx.HTTPError, SQLAlchemyError, OSError, ValueError, KeyError) as exc:
        return {"status": "unknown" if removed or failed else "error", "removed": removed, "refused": refused,
                "failed": failed, "reason": f"The images could not be checked ({type(exc).__name__}). List the images again."}
    still = [item for item in removed if known[item["image"]]["id"] in left]
    return {"status": "partial" if failed or refused or still else "ok",
            "removed": [item for item in removed if item not in still], "still_there": still,
            "refused": refused, "failed": failed}
