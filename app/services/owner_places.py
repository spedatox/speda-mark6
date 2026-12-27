# SPDX-License-Identifier: AGPL-3.0-or-later
"""
The owner's saved places, and where the owner is relative to them.

See models/owner_place.py for why. Two rules hold this together:

- A place is matched by its exact saved name (case/diacritic-folded), never by
  guessing what a word means. The model is shown the saved names every turn and
  passes one back verbatim; deciding that "yurda" means the dorm is the model's
  job, not a lookup table's.
- Being "at" a place is geometry: within its radius, widened by the fix's own
  accuracy (capped, so a 5 km cell-tower fix cannot claim the owner is home).
"""

import logging
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.owner_place import OwnerPlace
from app.services.lexical import fold
from app.services.places import haversine_km

logger = logging.getLogger(__name__)

MAX_PLACES = 40
# Accuracy slack added to a place's radius. Beyond this a fix is too vague to
# place the owner anywhere specific.
_MAX_ACCURACY_SLACK_M = 300
# A configured home within this distance of a saved place IS that place.
_SAME_POINT_M = 300


def name_key(name: str) -> str:
    return " ".join(fold(name or "").split())[:80]


def _record(row: OwnerPlace) -> dict:
    rec = {"name": row.name, "lat": row.lat, "lng": row.lng, "radius_m": row.radius_m}
    for key in ("kind", "note", "address"):
        if getattr(row, key):
            rec[key] = getattr(row, key)
    return rec


def _configured_home() -> dict | None:
    from app.config import settings
    lat, lng = settings.owner_home_lat, settings.owner_home_lng
    if lat in (None, "") or lng in (None, ""):
        return None
    try:
        return {"name": "Home", "kind": "home (from configuration)",
                "lat": float(lat), "lng": float(lng), "radius_m": 150, "source": "configuration"}
    except (TypeError, ValueError):
        return None


async def list_places(db: AsyncSession, user_id: int) -> list[dict]:
    """Saved places, plus the configured home when no saved place already covers it."""
    rows = (await db.execute(select(OwnerPlace).where(OwnerPlace.user_id == user_id)
                             .order_by(OwnerPlace.name).limit(MAX_PLACES))).scalars().all()
    places = [_record(r) for r in rows]
    home = _configured_home()
    if home and name_key(home["name"]) not in {name_key(p["name"]) for p in places} and not any(
            haversine_km(home["lat"], home["lng"], p["lat"], p["lng"]) * 1000 <= _SAME_POINT_M
            for p in places):
        places.append(home)
    return places


async def find(db: AsyncSession, user_id: int, text: str) -> dict | None:
    """The saved place whose name is exactly `text` (folded), else None."""
    key = name_key(text)
    if not key:
        return None
    return next((p for p in await list_places(db, user_id) if name_key(p["name"]) == key), None)


async def save(db: AsyncSession, user_id: int, *, name: str, lat: float, lng: float,
               kind: str = "", note: str = "", radius_m: int = 150, address: str = "") -> tuple[dict, bool]:
    """Create or replace the place called `name`. Returns (record, created)."""
    key = name_key(name)
    if not key:
        raise ValueError("A place needs a name.")
    row = (await db.execute(select(OwnerPlace).where(
        OwnerPlace.user_id == user_id, OwnerPlace.name_key == key))).scalars().first()
    created = row is None
    if created:
        count = len((await db.execute(select(OwnerPlace.id).where(OwnerPlace.user_id == user_id))).all())
        if count >= MAX_PLACES:
            raise ValueError(f"At most {MAX_PLACES} places can be saved; remove one first.")
        row = OwnerPlace(user_id=user_id, name_key=key)
        db.add(row)
    row.name = name.strip()[:80]
    row.kind, row.note, row.address = kind.strip()[:80], note.strip()[:300], address.strip()[:300]
    row.lat, row.lng = float(lat), float(lng)
    row.radius_m = int(min(max(radius_m or 150, 30), 3000))
    row.updated_at = datetime.utcnow()
    await db.commit()
    logger.info("owner_place_saved", extra={"place_created": created})
    return _record(row), created


async def remove(db: AsyncSession, user_id: int, name: str) -> bool:
    result = await db.execute(delete(OwnerPlace).where(
        OwnerPlace.user_id == user_id, OwnerPlace.name_key == name_key(name)))
    await db.commit()
    return bool(result.rowcount)


def locate(places: list[dict], lat: float, lng: float, accuracy_m: float | None = None) -> dict:
    """Where (lat, lng) sits among `places`.

    {"at": place|None, "distance_m": int|None, "nearest": place|None, "nearest_km": float|None}
    When several places contain the fix, the tightest radius wins — the dorm
    building, not the campus around it.
    """
    if not places:
        return {"at": None, "distance_m": None, "nearest": None, "nearest_km": None}
    slack = min(float(accuracy_m or 0), _MAX_ACCURACY_SLACK_M)
    scored = [(haversine_km(lat, lng, p["lat"], p["lng"]) * 1000, p) for p in places]
    inside = [(d, p) for d, p in scored if d <= p.get("radius_m", 150) + slack]
    if inside:
        d, p = min(inside, key=lambda dp: (dp[1].get("radius_m", 150), dp[0]))
        return {"at": p, "distance_m": round(d), "nearest": p, "nearest_km": round(d / 1000, 1)}
    d, p = min(scored, key=lambda dp: dp[0])
    return {"at": None, "distance_m": None, "nearest": p, "nearest_km": round(d / 1000, 1)}


def describe(place: dict) -> str:
    """"Yurt (dorm room)" — name plus what it is to the owner."""
    kind = place.get("kind")
    return f"{place['name']} ({kind})" if kind and name_key(kind) != name_key(place["name"]) else place["name"]
