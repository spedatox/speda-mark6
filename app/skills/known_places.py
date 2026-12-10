# SPDX-License-Identifier: AGPL-3.0-or-later
"""
Known places (Tier 1): the owner's home, dorm, university and other places that
mean something to them.

`known_places` is read-only and local, so its context_data rides along on every
turn: the agent is told "the owner is at Yurt (dorm)" instead of being handed a
device geocoder's district name and left to repeat it. `save_place` is how those
places get learned — usually while the owner is standing in one ("burası
yurdum"), so it defaults to the live location.
"""

import json
import logging
from dataclasses import replace

import httpx

from app.core.context import AgentContext
from app.services import owner_places
from app.skills.base import Skill

logger = logging.getLogger(__name__)

# A live fix vaguer than this cannot pin a place the owner will be told they are "at".
_MAX_SAVE_ACCURACY_M = 250


def _sessions():
    from app.database import AsyncSessionLocal
    return AsyncSessionLocal


def _live(context: AgentContext) -> dict | None:
    loc = context.extra.get("client_location")
    if isinstance(loc, dict) and "lat" in loc and "lng" in loc:
        return loc
    return None


def whereabouts(places: list[dict], live: dict | None) -> dict:
    """The per-turn location packet the agents read. Compact: it shares a 4 KB budget."""
    out: dict = {}
    if live is None:
        out["owner_location"] = "No live location was shared this turn; do not assume where the owner is."
    else:
        area = live.get("place")
        spot = owner_places.locate(places, float(live["lat"]), float(live["lng"]), live.get("accuracy_m"))
        if spot["at"] is not None:
            out["owner_location"] = (f"At {owner_places.describe(spot['at'])}"
                                     f" (~{spot['distance_m']} m from its saved point).")
        elif spot["nearest"] is not None:
            out["owner_location"] = (f"Not at any saved place. Nearest saved place: "
                                     f"{owner_places.describe(spot['nearest'])}, {spot['nearest_km']} km away.")
        else:
            out["owner_location"] = "Live location shared, but no places are saved yet."
        if area:
            out["device_area_label"] = area
        if live.get("accuracy_m") is not None:
            out["accuracy_m"] = round(float(live["accuracy_m"]))
    out["saved_places"] = [
        {k: v for k, v in (("name", p["name"]), ("kind", p.get("kind")), ("note", p.get("note"))) if v}
        for p in places[:20]
    ]
    out["guidance"] = (
        "Refer to the owner's whereabouts by what the saved place is to them (at the dorm, at home, on campus), "
        "never by the device's district label alone. To route to or search around a saved place, pass its name "
        "verbatim to get_route / find_places. When the owner says where they are and it is not saved, or corrects "
        "a saved place, offer to record it with save_place."
    )
    return out


class KnownPlacesSkill(Skill):
    name = "known_places"
    read_only = True
    deferred = True
    search_keywords = "home dorm university campus where am I saved places my places location"
    description = (
        "Lists the owner's saved places — home, dorm, university, and any other place they have named — with what "
        "each one is to them and how far each is from the owner's current live location. Use it when the owner "
        "asks where they are, how far they are from one of their places, or which places you know about; the "
        "current whereabouts summary is already supplied every turn, so call this only when you need distances "
        "or the full list. Do NOT use it to search for businesses or to get directions (use find_places and "
        "get_route, passing a saved place's name verbatim). Returns JSON: owner_location, saved places with kind, "
        "note, radius and distance_km from the live location when one was shared."
    )
    input_schema = {"type": "object", "properties": {}, "additionalProperties": False}

    def __init__(self, sessions=None):
        self._sessions_factory = sessions

    async def _places(self, context: AgentContext) -> list[dict]:
        if context.db is not None:
            return await owner_places.list_places(context.db, context.user_id)
        async with (self._sessions_factory or _sessions())() as db:
            return await owner_places.list_places(db, context.user_id)

    async def context_data(self, context: AgentContext):
        places = await self._places(context)
        live = _live(context)
        if not places and live is None:
            return None
        return whereabouts(places, live)

    async def execute(self, args: dict, context: AgentContext) -> str:
        places = await self._places(context)
        live = _live(context)
        packet = whereabouts(places, live)
        rows = []
        for p in places:
            row = {k: p[k] for k in ("name", "kind", "note", "address", "radius_m") if p.get(k)}
            if p.get("source"):
                row["source"] = p["source"]
            if live is not None:
                from app.services.places import haversine_km
                row["distance_km"] = round(haversine_km(float(live["lat"]), float(live["lng"]), p["lat"], p["lng"]), 2)
            rows.append(row)
        packet["saved_places"] = rows
        if not rows:
            packet["status"] = "none_saved"
        return json.dumps(packet, ensure_ascii=False)


class SavePlaceSkill(Skill):
    name = "save_place"
    read_only = False
    deferred = True
    search_keywords = "save remember this place my home dorm university location here burası"
    description = (
        "Saves, updates or removes one of the owner's named places (home, dorm, university, a gym, a family "
        "home) so every agent can recognise it later and route to it by name. Use it when the owner tells you "
        "what a place is — typically while standing in it ('this is my dorm', 'burası yurdum') — or asks you to "
        "remember, move or forget a place. By default it pins the owner's current live location; pass `at` to "
        "pin an address or landmark instead. Do NOT use it for one-off destinations, businesses the owner merely "
        "visits, or without the owner's say-so. Returns the saved record and whether it was created or updated, "
        "or a clear reason it could not be saved (e.g. no live location or a fix too imprecise to trust)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 80,
                     "description": "The place's name as the owner says it, e.g. 'Yurt', 'Uludağ Üniversitesi', 'Ev'. "
                                    "Saving an existing name replaces that place. Required."},
            "kind": {"type": "string", "maxLength": 80,
                     "description": "What the place is to the owner, e.g. 'dorm', 'family home', 'university campus'."},
            "note": {"type": "string", "maxLength": 300,
                     "description": "Optional detail worth knowing, e.g. 'room 214, block C' or 'weekends and holidays'."},
            "at": {"type": "string", "maxLength": 200,
                   "description": "Where it is: an address/landmark or '{\"lat\":..,\"lng\":..}'. OMIT to use the "
                                  "owner's current live location."},
            "radius_m": {"type": "integer", "minimum": 30, "maximum": 3000,
                         "description": "How far from the point still counts as being there. ~100 for a building, "
                                        "~150 for a house, 500–1500 for a campus. Default 150."},
            "remove": {"type": "boolean", "description": "Forget the place called `name` instead of saving it."},
        },
        "required": ["name"],
        "additionalProperties": False,
    }

    def __init__(self, sessions=None):
        self._sessions_factory = sessions

    async def execute(self, args: dict, context: AgentContext) -> str:
        if context.db is None:
            async with (self._sessions_factory or _sessions())() as db:
                return await self.execute(args, replace(context, db=db))
        name = (args.get("name") or "").strip()
        if not owner_places.name_key(name):
            return json.dumps({"status": "invalid_arguments", "reason": "A place name is required."})
        if args.get("remove"):
            gone = await owner_places.remove(context.db, context.user_id, name)
            return json.dumps({"status": "removed" if gone else "not_found", "name": name}, ensure_ascii=False)

        at = (args.get("at") or "").strip()
        address = ""
        if at:
            from app.config import settings
            from app.skills.navigation import _resolve_point
            if not at.startswith("{") and not settings.google_maps_api_key:
                return json.dumps({"status": "unavailable",
                                   "reason": "No Maps key is configured to look up that address; save it while "
                                             "the owner is there, or give coordinates."})
            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0)) as client:
                point, why = await _resolve_point(client, at, context, allow_defaults=False)
            if point is None:
                return json.dumps({"status": "unresolved", "reason": why, "at": at}, ensure_ascii=False)
            address = point.get("place") or ""
        else:
            point = _live(context)
            if point is None:
                return json.dumps({"status": "no_location",
                                   "reason": "The owner's device did not share a location this turn. Ask them to "
                                             "enable location sharing, or pass `at` with an address."})
            accuracy = point.get("accuracy_m")
            if accuracy is not None and float(accuracy) > _MAX_SAVE_ACCURACY_M:
                return json.dumps({"status": "imprecise_location", "accuracy_m": round(float(accuracy)),
                                   "reason": "The live fix is too vague to pin a place. Ask the owner to retry "
                                             "with GPS on, or pass `at` with the address."})
            address = point.get("place") or ""
        try:
            record, created = await owner_places.save(
                context.db, context.user_id, name=name, lat=point["lat"], lng=point["lng"],
                kind=args.get("kind") or "", note=args.get("note") or "",
                radius_m=int(args.get("radius_m") or 150), address=address)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "reason": str(exc)}, ensure_ascii=False)
        record = {k: v for k, v in record.items() if k not in ("lat", "lng")}
        return json.dumps({"status": "created" if created else "updated", "place": record}, ensure_ascii=False)
