# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Navigation desk skills (Tier 1) — traffic-aware routing and place search.

Two tools over the Google Maps Platform, both read-only and network-gated:
  - get_route    — A→B directions with LIVE traffic, alternatives, encoded
                   polylines (Routes API v2)
  - find_places  — "where can I go" POI search near a point (Places API New)

The design intent — encoded in the descriptions so the model routes correctly —
is: NEVER recite raw coordinates to the owner. Call get_route / find_places to
get real geometry, then render a ```map fence (see prompts/core/06_visual_output).
The client turns the fence into an inline Stark map and a one-tap Google Maps
handoff. The API key lives here only; clients never see it.

Origin defaults to the owner's live location (AgentContext.extra["client_location"],
stamped by the chat router) and falls back to owner_home_* from config — so
"how do I get home?" works from any surface without the model re-asking where
the owner is.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.config import settings
from app.services import places as place_store
from app.services import routes as route_store
from app.core.context import AgentContext
from app.skills.base import Skill
from app.schemas.llm import ProviderError

logger = logging.getLogger(__name__)

_ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
_PLACES_URL = "https://places.googleapis.com/v1/places:searchText"
_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
_TIMEOUT = httpx.Timeout(12.0, connect=6.0)

# Routes API travel modes ← our compact vocabulary.
_TRAVEL_MODE = {
    "drive": "DRIVE",
    "walk": "WALK",
    "transit": "TRANSIT",
    "two_wheeler": "TWO_WHEELER",
    "bicycle": "BICYCLE",
}


def _client_location(context: AgentContext) -> dict | None:
    """The owner's live location for this turn, if the client shared it.
    Stamped onto context.extra by the chat router (never persisted)."""
    loc = context.extra.get("client_location")
    if isinstance(loc, dict) and "lat" in loc and "lng" in loc:
        return {"lat": float(loc["lat"]), "lng": float(loc["lng"]),
                "place": "your current location", "accuracy_m": loc.get("accuracy_m")}
    return None


async def _saved_place(text: str, context: AgentContext) -> dict | None:
    """The owner's saved place named exactly `text`, if there is one.

    Checked before any Google lookup: "Yurt" or "Ev" is a place the owner has
    told us about, and sending it to Places Text Search finds a stranger's
    business with that word in its name.
    """
    if context.db is None:
        return None
    from app.services import owner_places
    try:
        hit = await owner_places.find(context.db, context.user_id, text)
    except Exception as exc:  # noqa: BLE001 — a store hiccup must not break routing
        logger.warning("saved place lookup failed: %s", exc)
        return None
    if hit is None:
        return None
    return {"lat": hit["lat"], "lng": hit["lng"], "place": owner_places.describe(hit)}


async def _name_point(context: AgentContext, point: dict, *, live: bool = False) -> dict:
    """Name a coordinate after the owner's saved place it falls in, when it does.

    Agents usually pass the owner's position as raw coordinates, so without this
    a route reads "[40.1803,28.7419] → …" when the owner is simply at home.
    """
    if context.db is None or (point.get("place") and not live):
        return point
    from app.services import owner_places
    try:
        places = await owner_places.list_places(context.db, context.user_id)
    except Exception:  # noqa: BLE001 — naming is a courtesy, never a failure
        return point
    spot = owner_places.locate(places, point["lat"], point["lng"], point.get("accuracy_m"))
    if spot["at"] is None:
        return point
    name = owner_places.describe(spot["at"])
    return {**point, "place": f"your current location (at {name})" if live else name}


def _home_location() -> dict | None:
    # Coerce defensively: a value set live from the Configuration tab arrives as a
    # string, while a value from .env is already a float — either must end up float
    # so the request body and the coordinate formatting can't choke.
    lat, lng = settings.owner_home_lat, settings.owner_home_lng
    if lat in (None, "") or lng in (None, ""):
        return None
    try:
        return {"lat": float(lat), "lng": float(lng)}
    except (TypeError, ValueError):
        return None


async def _geocode(client: httpx.AsyncClient, address: str) -> tuple[dict | None, str | None]:
    """Free-text → ({lat,lng,place} | None, api_error | None) via the Geocoding API.

    Per Google's own guidance this is only good for COMPLETE, unambiguous postal
    addresses — it is the second leg of _text_to_point, never the first.

    The second element is non-None only when the API itself refused us (bad key,
    billing disabled, quota). "No candidates" is (None, None) — a genuine miss.
    Keeping those apart is the whole point: a REQUEST_DENIED once masqueraded as
    an unfindable place, which sent debugging after Turkish place names for hours
    when billing was simply switched off.
    """
    resp = await client.get(
        _GEOCODE_URL,
        params={"address": address, "key": settings.google_maps_api_key},
    )
    if resp.status_code != 200:
        logger.warning("geocode: HTTP %s for %r — %s", resp.status_code, address, resp.text[:300])
        return None, f"Geocoding API HTTP {resp.status_code}: {resp.text[:200]}"
    payload = resp.json()
    status = payload.get("status")
    if status not in ("OK", "ZERO_RESULTS"):
        msg = payload.get("error_message") or ""
        logger.error("geocode: %s for %r — %s", status, address, msg)
        return None, f"Geocoding API {status}: {msg}"
    results = payload.get("results") or []
    if not results:
        logger.info("geocode: no candidates for %r", address)
        return None, None
    top = results[0]
    loc = top["geometry"]["location"]
    return {"lat": loc["lat"], "lng": loc["lng"],
            "place": top.get("formatted_address")}, None


async def _place_search(
    client: httpx.AsyncClient, text: str, bias: dict | None
) -> tuple[dict | None, str | None]:
    """Free-text → {lat,lng,place} via Places Text Search (New). None on no match.

    This is the FIRST resolver leg because the owner names places the way people
    do — "Bursa Uludağ Üniversitesi Metro İstasyonu", "Suryapı Marka AVM" — and
    those are establishments/transit stops, not postal addresses. The Geocoding
    API is documented as the wrong tool for non-address queries and returns zero
    candidates for them; Text Search resolves both, and also handles addresses,
    so it strictly dominates as the opening move.
    """
    body: dict = {"textQuery": text, "maxResultCount": 1}
    if bias is not None:
        # A soft bias, not a restriction: keeps "metro istasyonu" landing in the
        # owner's city without ever excluding a correct far-away match.
        body["locationBias"] = {
            "circle": {
                "center": {"latitude": bias["lat"], "longitude": bias["lng"]},
                "radius": 50000.0,
            }
        }
    resp = await client.post(
        _PLACES_URL,
        json=body,
        headers={
            "X-Goog-Api-Key": settings.google_maps_api_key,
            "X-Goog-FieldMask": "places.displayName,places.formattedAddress,places.location",
            "Content-Type": "application/json",
        },
    )
    if resp.status_code != 200:
        logger.error("place_search: HTTP %s for %r — %s", resp.status_code, text, resp.text[:300])
        return None, f"Places API HTTP {resp.status_code}: {resp.text[:200]}"
    places = resp.json().get("places") or []
    if not places:
        logger.info("place_search: no candidates for %r", text)
        return None, None
    top = places[0]
    loc = top.get("location") or {}
    if "latitude" not in loc or "longitude" not in loc:
        return None, None
    name = (top.get("displayName") or {}).get("text")
    return {
        "lat": loc["latitude"],
        "lng": loc["longitude"],
        "place": name or top.get("formattedAddress"),
    }, None


async def _text_to_point(
    client: httpx.AsyncClient, text: str, context: AgentContext
) -> tuple[dict | None, str | None]:
    """Resolve owner-written place text: Places first, Geocoding second.

    Returns (point, api_error). Both legs must miss cleanly before we call a place
    unfindable; if either leg was refused by Google we surface that instead, so an
    infrastructure fault never gets reported to the owner as a bad place name.
    """
    bias = _client_location(context) or _home_location()
    hit, err = await _place_search(client, text, bias)
    if hit is not None:
        logger.info("resolved %r → %s [%.6f,%.6f] via places", text,
                    hit.get("place"), hit["lat"], hit["lng"])
        return hit, None
    hit, err2 = await _geocode(client, text)
    if hit is not None:
        logger.info("resolved %r → %s [%.6f,%.6f] via geocoding", text,
                    hit.get("place"), hit["lat"], hit["lng"])
        return hit, None
    api_error = err or err2
    if api_error:
        logger.error("place text %r unresolved due to upstream refusal: %s", text, api_error)
        return None, api_error
    logger.warning("could not resolve place text %r (places + geocoding both empty)", text)
    return None, None


async def _resolve_point(
    client: httpx.AsyncClient, value: Any, context: AgentContext, *, allow_defaults: bool
) -> tuple[dict | None, str]:
    """A route/search endpoint → ({lat,lng,place?} | None, reason).

    Accepts a {lat,lng} object (used verbatim), a JSON-object STRING like
    '{"lat":..,"lng":..}' (the schema's coordinate form — the model passes strings),
    free-text (resolved via _text_to_point), or — when allow_defaults and the value
    is empty — the owner's live location, then their configured home.

    The second element says WHY there is no point, and the failure modes are kept
    apart deliberately: "unresolved" means the owner named a place we could not
    find, "missing" means nothing was supplied and there was no fallback, and
    "api:<detail>" means Google refused the lookup and nothing is wrong with the
    input at all. Collapsing these is what made a disabled-billing 403 report
    itself to the owner as a missing home location.
    """
    if isinstance(value, dict) and "lat" in value and "lng" in value:
        return await _name_point(context, {"lat": float(value["lat"]), "lng": float(value["lng"]),
                                           "place": value.get("place")}), "ok"
    text = (value or "").strip() if isinstance(value, str) else ""
    if text:
        # A coordinate object may arrive as a JSON string — parse it before
        # falling back to treating the text as a place name.
        if text.startswith("{"):
            parsed = None
            try:
                parsed = json.loads(text)
            except (json.JSONDecodeError, ValueError):
                parsed = None
            if isinstance(parsed, dict) and "lat" in parsed and "lng" in parsed:
                return await _name_point(context, {"lat": float(parsed["lat"]), "lng": float(parsed["lng"]),
                                                   "place": parsed.get("place")}), "ok"
        saved = await _saved_place(text, context)
        if saved is not None:
            return saved, "ok"
        hit, api_error = await _text_to_point(client, text, context)
        if hit is not None:
            return hit, "ok"
        return None, (f"api:{api_error}" if api_error else "unresolved")
    if allow_defaults:
        live = _client_location(context)
        if live is not None:
            return await _name_point(context, live, live=True), "ok"
        hit = _home_location()
        if hit is not None:
            hit["place"] = "home"
        return (hit, "ok" if hit else "missing")
    return None, "missing"


class GetRouteSkill(Skill):
    name = "get_route"
    deferred = True
    search_keywords = ("directions drive driving navigate navigation route traffic eta commute travel time map "
                       "transit bus metro leave arrive tolls stop waypoint")
    description = (
        "Computes directions between two points WITH LIVE OR PREDICTED TRAFFIC, using Google's "
        "Routes API: driving, walking, cycling, motorbike, or public transit with the actual bus/"
        "metro lines, stops and departure times. Use it whenever the owner asks how to get "
        "somewhere, how long a trip takes now or at a given time, when to leave to arrive by a "
        "deadline ('9'da orada olmam lazım, ne zaman çıkayım'), which way is fastest, which bus to "
        "take, or for a route that avoids tolls/highways or stops somewhere on the way — then render "
        "the result as a ```map fence, never as spoken coordinates. Do NOT use it to merely show "
        "where a single place IS, or to search for places (use find_places — which can also search "
        "along a route this tool returned). Origin may be omitted to route from the owner's current "
        "location, and any endpoint may be one of the owner's saved places by its exact name (see "
        "known_places). Returns, per route: distance, traffic duration and no-traffic duration, the "
        "road summary, Google's warnings (e.g. tolls on the route), the transit itinerary when "
        "mode=transit, the leave-by time when arrive_by was given, and a routeId the client resolves "
        "into the drawn line, endpoints, stops and turn list."
    )
    read_only = True
    requires_network = True
    input_schema = {
        "type": "object",
        "properties": {
            "destination": {
                "type": "string",
                "description": "Where to go: the exact name of one of the owner's saved places, a free-text address/place name, OR a JSON string like '{\"lat\":41.1,\"lng\":29.0}'. Required.",
            },
            "origin": {
                "type": "string",
                "description": "Where from. Same forms as destination. OMIT to route from the owner's current live location (falls back to their configured home).",
            },
            "mode": {
                "type": "string",
                "enum": ["drive", "walk", "transit", "two_wheeler", "bicycle"],
                "description": "Travel mode. Default 'drive'. Use 'transit' for bus/metro/tram questions.",
                "default": "drive",
            },
            "via": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Stops to pass through on the way, in order (same forms as destination), e.g. ['Migros Bahçelievler']. Up to 5. Not available with mode=transit.",
            },
            "depart_at": {
                "type": "string",
                "description": "Leave at this LOCAL time, ISO format like '2026-12-14T08:30'. Gives predicted traffic for that hour (or the timetable for transit). Omit for 'now'.",
            },
            "arrive_by": {
                "type": "string",
                "description": "Must arrive by this LOCAL time, ISO format like '2026-12-14T09:00'. The result then says when to leave. Use instead of depart_at for 'when should I leave'.",
            },
            "avoid": {
                "type": "array",
                "items": {"type": "string", "enum": ["tolls", "highways", "ferries"]},
                "description": "Road features to avoid (drive / two_wheeler only), e.g. ['tolls'] for 'otoyol ücreti ödemeyeyim'.",
            },
            "transit_preference": {
                "type": "string",
                "enum": ["less_walking", "fewer_transfers"],
                "description": "Transit only: favour less walking or fewer transfers.",
            },
            "alternatives": {
                "type": "boolean",
                "description": "Ask for up to 2 alternative routes as well as the primary. Default true (ignored when via stops are given).",
                "default": True,
            },
        },
        "required": ["destination"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        if not settings.google_maps_api_key:
            return (
                "get_route is unavailable — no Google Maps key is configured "
                "(GOOGLE_MAPS_API_KEY). Tell the owner routing isn't set up rather "
                "than reciting coordinates."
            )
        mode = (args.get("mode") or "drive").strip().lower()
        travel_mode = _TRAVEL_MODE.get(mode, "DRIVE")
        motorised = travel_mode in ("DRIVE", "TWO_WHEELER")
        tz = _zone(context)

        depart_at = arrive_by = None
        for key in ("depart_at", "arrive_by"):
            raw = args.get(key)
            if not raw:
                continue
            when = _parse_local(raw, tz)
            if when is None:
                return (f"get_route: couldn't read {key}='{raw}'. Pass a local time in ISO form, "
                        f"e.g. '2026-12-14T08:30'.")
            if key == "depart_at":
                depart_at = when
            else:
                arrive_by = when
        if depart_at and arrive_by:
            return "get_route: give depart_at OR arrive_by, not both."
        now = datetime.now(timezone.utc)
        if depart_at is not None and depart_at < now - timedelta(minutes=1):
            return (f"get_route: depart_at {depart_at.astimezone(tz):%Y-%m-%d %H:%M} is in the past. "
                    f"Omit it for 'now', or give a future time.")
        if arrive_by is not None and arrive_by <= now:
            return (f"get_route: arrive_by {arrive_by.astimezone(tz):%Y-%m-%d %H:%M} is already past.")

        via_raw = [v for v in (args.get("via") or []) if isinstance(v, str) and v.strip()][:5]
        if via_raw and travel_mode == "TRANSIT":
            return "get_route: stops along the way (via) aren't supported for transit. Route each leg separately."
        avoid = [a for a in (args.get("avoid") or []) if a in ("tolls", "highways", "ferries")]

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                origin, origin_why = await _resolve_point(
                    client, args.get("origin"), context, allow_defaults=True)
                dest, dest_why = await _resolve_point(
                    client, args.get("destination"), context, allow_defaults=False)
                via: list[dict] = []
                via_whys: list[tuple[str, str]] = []
                for text in via_raw:
                    pt, why = await _resolve_point(client, text, context, allow_defaults=False)
                    via_whys.append((f"stop '{text}'", why))
                    if pt is not None:
                        via.append(pt)
                # Report the failure the owner can actually act on, in priority
                # order. An upstream refusal outranks everything (nothing the owner
                # types will fix it); an origin they NAMED that we couldn't find is
                # a lookup failure, not a missing home. Never answer one with another.
                for field, why in (("origin", origin_why), ("destination", dest_why), *via_whys):
                    if why.startswith("api:"):
                        return (f"get_route: Google refused the {field} lookup — "
                                f"{why[4:]}. This is a configuration/billing fault on "
                                f"the Maps API key, NOT a bad place name. Tell the owner "
                                f"routing is down and needs the key checked; do not ask "
                                f"them to rephrase.")
                if origin is None:
                    if origin_why == "unresolved":
                        return (f"get_route: couldn't resolve the origin "
                                f"'{args.get('origin')}' — no matching place was found. "
                                f"Ask the owner to name it differently (add the city, or "
                                f"a nearby landmark), or retry with coordinates.")
                    return ("get_route: no origin was given — the owner didn't share a "
                            "location this turn and no home is configured. Ask where to "
                            "start from.")
                if dest is None:
                    return (f"get_route: couldn't resolve the destination "
                            f"'{args.get('destination')}' — no matching place was found.")
                for field, why in via_whys:
                    if why != "ok":
                        return f"get_route: couldn't resolve the {field} — no matching place was found."

                body: dict = {
                    "origin": _waypoint(origin),
                    "destination": _waypoint(dest),
                    "travelMode": travel_mode,
                    # Turn-by-turn, transit line names and warnings in the owner's
                    # language; Google's default is English regardless of place.
                    "languageCode": _language(),
                    "computeAlternativeRoutes": bool(args.get("alternatives", True)) and not via,
                }
                if via:
                    body["intermediates"] = [_waypoint(p) for p in via]
                field_mask = (
                    "routes.duration,routes.staticDuration,routes.distanceMeters,"
                    "routes.polyline.encodedPolyline,routes.description,routes.routeLabels,"
                    "routes.warnings,"
                    # Turn-by-turn. Stored, never printed — see the polyline note below.
                    "routes.legs.steps.navigationInstruction,routes.legs.steps.travelMode,"
                    "routes.legs.steps.distanceMeters,routes.legs.steps.staticDuration"
                )
                if travel_mode == "TRANSIT":
                    field_mask += ",routes.legs.steps.transitDetails"
                    pref = {"less_walking": "LESS_WALKING",
                            "fewer_transfers": "FEWER_TRANSFERS"}.get(args.get("transit_preference") or "")
                    if pref:
                        body["transitPreferences"] = {"routingPreference": pref}
                # Traffic-aware timing — and the per-segment congestion bands that
                # colour the drawn line green/amber/red — only apply to motorised
                # modes, and TRAFFIC_ON_POLYLINE is rejected outright without a
                # traffic-aware routing preference. Both flags move together.
                if motorised:
                    body["routingPreference"] = "TRAFFIC_AWARE_OPTIMAL"
                    body["extraComputations"] = ["TRAFFIC_ON_POLYLINE"]
                    field_mask += ",routes.travelAdvisory.speedReadingIntervals"
                    if avoid:
                        body["routeModifiers"] = {
                            "avoidTolls": "tolls" in avoid,
                            "avoidHighways": "highways" in avoid,
                            "avoidFerries": "ferries" in avoid,
                        }

                if arrive_by is not None and travel_mode == "TRANSIT":
                    # Transit is timetable-driven: Google plans backwards from the
                    # arrival itself.
                    body["arrivalTime"] = _rfc3339(arrive_by)
                elif arrive_by is not None:
                    # Every other mode only plans forwards. Ask once for "now" to
                    # learn roughly how long the trip is, then plan the real
                    # departure at arrive_by minus that — for driving, that second
                    # call gets the traffic predicted for the hour the owner will
                    # actually be on the road, not the traffic right now.
                    first = await _post_route(client, body, field_mask)
                    if isinstance(first, str):
                        return first
                    guess = _dur_seconds((first[0] if first else {}).get("duration"))
                    if guess and motorised:
                        leave = arrive_by - timedelta(seconds=guess)
                        if leave > now + timedelta(minutes=1):
                            body["departureTime"] = _rfc3339(leave)
                elif depart_at is not None:
                    body["departureTime"] = _rfc3339(depart_at)

                routes = await _post_route(client, body, field_mask)
                if isinstance(routes, str):
                    return routes
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            return f"get_route: couldn't reach Google Routes ({type(e).__name__})."
        except Exception as e:  # noqa: BLE001
            raise ProviderError("request_failed", f"get_route: request failed ({type(e).__name__}: {e}).")

        if not routes:
            return (f"get_route: no route found from {_label(origin)} to {_label(dest)} "
                    f"by {mode}. It may be unreachable in this mode"
                    + (" at that time (no service running)." if travel_mode == "TRANSIT" else "."))

        deep_link = _maps_dir_link(origin, dest, mode, via)
        when_line = ""
        if depart_at is not None:
            when_line = f"departing {depart_at.astimezone(tz):%a %d %b %H:%M} (predicted traffic)"
        elif arrive_by is not None:
            when_line = f"arriving by {arrive_by.astimezone(tz):%a %d %b %H:%M}"
        lines = [
            f"ROUTE {_label(origin)} → "
            + "".join(f"{_label(p)} → " for p in via)
            + f"{_label(dest)} · mode={mode} · {len(routes)} option(s)"
            + (f" · {when_line}" if when_line else "")
            + (f" · avoiding {', '.join(avoid)}" if avoid and motorised else ""),
            f"origin=[{origin['lat']:.6f},{origin['lng']:.6f}] "
            f"destination=[{dest['lat']:.6f},{dest['lng']:.6f}]",
            f"google_maps_link={deep_link}",
            "",
        ]
        # Park the geometry server-side and hand back ids. The polyline is
        # deliberately NOT printed below: a ~500-character delta-encoded string
        # containing backslashes cannot be retyped reliably, and when it is
        # retyped wrong the route still parses and still looks like a road — it
        # just goes somewhere else entirely. What is not in the context cannot
        # be corrupted. See models/route.py.
        parsed = []
        for r in routes:
            seconds = _dur_seconds(r.get("duration"))
            steps = _steps(r, tz)
            extra: dict[str, Any] = {
                "originLabel": origin.get("place"),
                "destLabel": dest.get("place"),
                "via": [{"lat": p["lat"], "lng": p["lng"], "label": p.get("place")} for p in via],
                "warnings": [w for w in (r.get("warnings") or []) if isinstance(w, str)],
                "avoid": avoid if motorised else [],
                "googleMapsUrl": deep_link,
            }
            start, end = _trip_window(steps, depart_at, arrive_by, seconds, body, now)
            if start is not None:
                extra["departAt"] = start.astimezone(tz).strftime("%H:%M")
                extra["departIso"] = start.isoformat()
            if end is not None:
                extra["arriveAt"] = end.astimezone(tz).strftime("%H:%M")
            if arrive_by is not None and start is not None:
                extra["leaveBy"] = start.astimezone(tz).strftime("%H:%M")
                extra["arriveBy"] = arrive_by.astimezone(tz).strftime("%H:%M")
            parsed.append({
                "polyline": (r.get("polyline") or {}).get("encodedPolyline", ""),
                "label": r.get("description") or "",
                "mode": mode,
                "distance_km": round((r.get("distanceMeters") or 0) / 1000.0, 1),
                "duration_min": _dur_min(r.get("duration")),
                "no_traffic_min": _dur_min(r.get("staticDuration")),
                # Congestion bands and the turn list travel with the geometry
                # for the same reason it does: they are indexed against the
                # decoded polyline and are worthless retyped.
                "traffic": _traffic_bands(r),
                "steps": steps,
                "extra": {k: v for k, v in extra.items() if v not in (None, "", [])},
                "origin_lat": origin["lat"], "origin_lng": origin["lng"],
                "dest_lat": dest["lat"], "dest_lng": dest["lng"],
            })
        route_ids = await route_store.store(context.db, parsed)

        for i, (r, p) in enumerate(zip(routes, parsed)):
            dur, static = p["duration_min"], p["no_traffic_min"]
            labels = ", ".join(r.get("routeLabels") or []) or ("primary" if i == 0 else "alternative")
            delay = (f", +{dur - static} min vs no-traffic"
                     if dur is not None and static is not None and dur > static else "")
            lines.append(
                f"[{i}] {labels}: {p['distance_km']} km, ~{dur if dur is not None else '?'} min"
                f"{delay} via {p['label'] or '—'}"
            )
            ex = p["extra"]
            if ex.get("leaveBy"):
                lines.append(f"    LEAVE BY {ex['leaveBy']} to arrive ~{ex.get('arriveAt', '?')} "
                             f"(deadline {ex['arriveBy']})")
            elif ex.get("departAt") and ex.get("arriveAt") and (depart_at or travel_mode == "TRANSIT"):
                lines.append(f"    depart {ex['departAt']} → arrive {ex['arriveAt']}")
            # The shape of the congestion, in words — the numbers alone say a trip
            # is slow, not WHERE or how badly, and "mostly clear with one jam"
            # versus "slow the whole way" are different answers to "trafik nasıl".
            congestion = _congestion_summary(p["traffic"])
            if congestion:
                lines.append(f"    traffic: {congestion}")
            for w in ex.get("warnings", []):
                lines.append(f"    warning: {w}")
            # Transit: the itinerary IS the answer ("which bus, from where, when"),
            # and it is short — so unlike the turn list it is printed.
            for leg in _transit_summary(p["steps"]):
                lines.append(f"    {leg}")
            if p["steps"]:
                lines.append(f"    {len(p['steps'])} steps (held client-side)")
            if i < len(route_ids):
                lines.append(f"    routeId={route_ids[i]}")

        if route_ids:
            alts = "".join(
                f', {{"routeId": "{rid}", "durationMin": …, "distanceKm": …, "label": "…"}}'
                for rid in route_ids[1:]
            )
            lines.append(
                "\nRender this as a ```map fence. Give EVERY route above its routeId EXACTLY "
                "as printed — copy each character for character and invent nothing:\n"
                '  "routes": [{"routeId": "' + route_ids[0] + '", "primary": true, '
                '"durationMin": …, "noTrafficMin": …, "distanceKm": …, "label": "…"}'
                + alts + "]\n"
                "The client fetches the real geometry, the endpoints and stops, the live-traffic "
                "colouring, warnings, transit legs and the turn-by-turn from those ids; there is "
                "no polyline or marker for you to write and you must NOT invent one. List the "
                "alternatives too even when one is clearly best — the card turns them into a "
                "route switcher. Mark route 0 primary and include durationMin AND noTrafficMin on "
                "each. The card's NAVIGATE already targets the selected route's destination — "
                "leave `navigate` out unless you need autoNavigate, and if you write it, it must "
                'be an object: {"lat": …, "lng": …, "mode": "' + mode + '"}, never a name.'
            )
        else:
            # The store failed. Say so rather than drawing a line from memory.
            lines.append(
                "\nRoute geometry could NOT be stored, so no map line can be drawn this "
                "turn. Render the distances and timings as text, tell the owner the map "
                "is unavailable right now, and do NOT invent a polyline."
            )
        return "\n".join(lines)


class FindPlacesSkill(Skill):
    name = "find_places"
    deferred = True
    search_keywords = ("map maps place restaurant cafe shop nearby location address where geocode search place "
                       "on the way along route gas station walking distance")
    description = (
        "Searches for places (cafés, barbers, pharmacies, gas stations, restaurants, "
        "ATMs, …) near a point using Google's Places API, to answer 'where can I go "
        "for X', 'nearest Y', 'best Z around here'. Use it to gather real candidates, "
        "then put the returned placesId into a ```map fence and reason about the best "
        "options in prose; do NOT recite a bare list of coordinates. Do NOT use it for "
        "directions to a known place (use get_route). Search centres on the owner's "
        "current location by default; pass a saved place's name (e.g. their dorm or "
        "home, as listed in known_places) as `near` to search around it instead. It "
        "can rank by distance instead of relevance. For 'on the way' questions ('yolda "
        "benzinlik', 'coffee on my way to campus') call get_route first and pass its "
        "routeId as `along_route`: results then sit along that road and each says how "
        "many minutes the detour adds. "
        "Returns a one-line summary of each hit (name, real travel time and road "
        "distance from the search centre, rating, open state) "
        "plus a placesId — the client resolves that id into tappable markers carrying "
        "the full record: address, phone, website, opening hours and a per-place "
        "navigate action, none of which you need to transcribe."
    )
    read_only = True
    requires_network = True
    input_schema = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to look for, e.g. 'specialty coffee', 'eczane', '24 saat açık benzin istasyonu'. Required.",
            },
            "near": {
                "type": "string",
                "description": "Centre point: a saved place's exact name, an address, or '{\"lat\":..,\"lng\":..}'. OMIT to use the owner's current location.",
            },
            "open_now": {
                "type": "boolean",
                "description": "Only return places open right now. Default false.",
                "default": False,
            },
            "max_results": {
                "type": "integer",
                "description": "How many places to return (1–20, default 8).",
                "default": 8,
            },
            "radius_m": {
                "type": "integer",
                "description": "How far out to look, in metres (100–50000, default 5000). Widen it when a first search comes back thin, narrow it for 'right here'.",
                "default": 5000,
            },
            "rank_by": {
                "type": "string",
                "enum": ["relevance", "distance"],
                "description": "'distance' sorts strictly by proximity — use it for 'nearest', 'en yakın'. 'relevance' (default) favours well-rated, well-known places.",
                "default": "relevance",
            },
            "min_rating": {
                "type": "number",
                "description": "Drop places rated below this (1.0–5.0). Use for 'best' / 'iyi bir', not for 'nearest'.",
            },
            "travel_mode": {
                "type": "string",
                "enum": ["walk", "drive", "two_wheeler", "bicycle"],
                "description": "How the owner would get there, for the travel time on each result. Default: walk within 2 km, drive beyond. Ignored with along_route (the route's own mode is used).",
            },
            "along_route": {
                "type": "string",
                "description": "A routeId from get_route (e.g. 'r_1a2b3c4d'). Searches along that route instead of around a point, and reports the detour each stop adds. `near` and `radius_m` are ignored.",
            },
        },
        "required": ["query"],
    }

    async def execute(self, args: dict, context: AgentContext) -> str:
        if not settings.google_maps_api_key:
            return ("find_places is unavailable — no Google Maps key is configured "
                    "(GOOGLE_MAPS_API_KEY).")
        query = (args.get("query") or "").strip()
        if not query:
            return "find_places: a 'query' is required."
        max_results = min(max(int(args.get("max_results", 8) or 8), 1), 20)
        open_now = bool(args.get("open_now", False))
        radius = float(min(max(int(args.get("radius_m", 5000) or 5000), 100), 50000))
        rank_by = (args.get("rank_by") or "relevance").strip().lower()

        # Along a route: the stored route is the search area, its origin the
        # point every travel time is measured from.
        along = None
        along_id = (args.get("along_route") or "").strip()
        if along_id:
            along = await route_store.fetch(context.db, along_id) if context.db is not None else None
            if not along or not along.get("polyline") or not along.get("origin"):
                return (f"find_places: no stored route '{along_id}'. Call get_route first and pass "
                        f"the routeId it printed, exactly.")
        travel_mode = _place_travel_mode(args.get("travel_mode"), radius, along)

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                if along is not None:
                    centre, centre_why = {**along["origin"], "place": along.get("originLabel")}, "ok"
                else:
                    centre, centre_why = await _resolve_point(client, args.get("near"), context, allow_defaults=True)
                # A `near` the owner named but we could not place must not quietly
                # become an unanchored, country-wide search: the results would look
                # like answers and be from the wrong city.
                if centre_why.startswith("api:"):
                    return (f"find_places: Google refused the lookup for near='{args.get('near')}' — "
                            f"{centre_why[4:]}. This is a Maps key/billing fault, not a bad place name.")
                if centre_why == "unresolved":
                    return (f"find_places: couldn't place near='{args.get('near')}'. Use one of the owner's "
                            f"saved place names exactly, add the city, or omit `near` to search around the "
                            f"owner's current location.")
                body: dict = {"textQuery": query, "maxResultCount": max_results, "openNow": open_now,
                              "languageCode": _language()}
                if along is not None:
                    body["searchAlongRouteParameters"] = {
                        "polyline": {"encodedPolyline": along["polyline"]}}
                elif centre is not None:
                    body["locationBias"] = {
                        "circle": {
                            "center": {"latitude": centre["lat"], "longitude": centre["lng"]},
                            "radius": radius,
                        }
                    }
                if rank_by == "distance" and along is None:
                    body["rankPreference"] = "DISTANCE"
                if centre is not None:
                    # Real travel time and road distance to every result, in the
                    # same request: Google returns one routing summary per place.
                    # Straight-line km lied about anything across a river, a
                    # motorway or a campus fence.
                    body["routingParameters"] = {
                        "origin": {"latitude": centre["lat"], "longitude": centre["lng"]},
                        "travelMode": _TRAVEL_MODE.get(travel_mode, "WALK"),
                    }
                try:
                    min_rating = float(args["min_rating"])
                except (KeyError, TypeError, ValueError):
                    min_rating = None
                if min_rating is not None:
                    # The API rejects anything outside 1.0–5.0 outright.
                    body["minRating"] = min(max(min_rating, 1.0), 5.0)
                # Everything a place card needs to stand on its own — the owner
                # asked "find me a barber", and the follow-up is always "which
                # one, is it open, call them, take me there". Fetching those
                # fields here costs one request; making the model ask again costs
                # a turn.
                field_mask = (
                    "places.id,places.displayName,places.formattedAddress,"
                    "places.shortFormattedAddress,places.location,"
                    "places.rating,places.userRatingCount,"
                    "places.currentOpeningHours.openNow,"
                    "places.currentOpeningHours.weekdayDescriptions,"
                    "places.priceLevel,places.googleMapsUri,places.businessStatus,"
                    "places.nationalPhoneNumber,places.websiteUri,"
                    "places.primaryTypeDisplayName,places.editorialSummary,"
                    "places.accessibilityOptions.wheelchairAccessibleEntrance,"
                    "places.paymentOptions.acceptsCreditCards,places.paymentOptions.acceptsCashOnly"
                    + (",routingSummaries" if centre is not None else "")
                )
                resp = await client.post(
                    _PLACES_URL,
                    json=body,
                    headers={
                        "X-Goog-Api-Key": settings.google_maps_api_key,
                        "X-Goog-FieldMask": field_mask,
                        "Content-Type": "application/json",
                    },
                )
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            return f"find_places: couldn't reach Google Places ({type(e).__name__})."
        except Exception as e:  # noqa: BLE001
            raise ProviderError("request_failed", f"find_places: request failed ({type(e).__name__}: {e}).")

        if resp.status_code == 403:
            return ("find_places: Places API returned HTTP 403 — the Maps key is refused (API not enabled, "
                    f"billing off, or key restrictions). {resp.text[:200]} This is a configuration fault, "
                    "not a search problem; tell the owner place search is down.")
        if resp.status_code != 200:
            return f"find_places: Places API returned HTTP {resp.status_code}. {resp.text[:200]}"

        payload = resp.json()
        places = payload.get("places") or []
        summaries = payload.get("routingSummaries") or []
        if not places:
            return f"find_places: no results for '{query}'" + (
                f" near [{centre['lat']:.4f},{centre['lng']:.4f}]." if centre else ".")

        # routingSummaries runs parallel to places, so pair them BEFORE dropping
        # coordinate-less results or every travel time after the gap shifts by one.
        route_secs = (int(along["durationMin"]) * 60
                      if along and along.get("durationMin") is not None else None)
        records = [
            _place_record(p, centre, summaries[i] if i < len(summaries) else None,
                          travel_mode, route_secs)
            for i, p in enumerate(places)
        ]
        records = [r for r in records if r is not None]
        if along is not None:
            records.sort(key=lambda r: r.get("detourMin", 1e9))
        if not records:
            return f"find_places: results for '{query}' had no usable coordinates."

        # The card marks the owner's own position only when the centre IS it.
        near = args.get("near")
        if along is not None:
            centre_kind = "route"
        elif near.strip() if isinstance(near, str) else near:
            centre_kind = "given"
        else:
            centre_kind = "live" if _client_location(context) else "home"
        set_id = await place_store.store(context.db, query, centre, records, centre_kind=centre_kind)

        if along is not None:
            where = (f" along the route {along.get('originLabel') or 'start'} → "
                     f"{along.get('destLabel') or 'destination'}")
        else:
            where = (f" near {centre['place']}" if centre and centre.get("place")
                     else f" near [{centre['lat']:.5f},{centre['lng']:.5f}]" if centre else "")
        lines = [f"PLACES — {len(records)} result(s) for '{query}'{where}:"]
        for r in records:
            # A one-line digest per place: enough to compare and recommend, and
            # nothing the client is about to render anyway. The address, phone,
            # website and hours are deliberately NOT here — they are in the
            # stored record, one tap away on the card, and printing them would
            # spend context on text the owner reads off the map instead.
            bits = []
            if r.get("detourMin") is not None:
                bits.append(f"+{r['detourMin']} min detour")
            elif r.get("travelMin") is not None:
                bits.append(f"{r['travelMin']} min {_MODE_WORD.get(r.get('travelMode'), '')}".rstrip()
                            + (f" ({r['travelKm']} km)" if r.get("travelKm") is not None else ""))
            elif r.get("distanceKm") is not None:
                bits.append(f"{r['distanceKm']} km")
            if r.get("rating") is not None:
                bits.append(f"{r['rating']}★" + (f" ({r['reviews']})" if r.get("reviews") else ""))
            if r.get("openNow") is True:
                bits.append("open now")
            elif r.get("openNow") is False:
                bits.append("closed")
            if r.get("priceLevel"):
                bits.append(r["priceLevel"])
            if r.get("category"):
                bits.append(r["category"])
            lines.append(f"- {r['name']}" + (f" — {' · '.join(bits)}" if bits else ""))

        if set_id:
            lines.append(
                "\nRender this result with exactly this fence, copied whole — braces "
                "included, and with THIS id, never a placesId from an earlier search:\n"
                f"{place_store.map_fence(set_id)}\n"
                + ("The card marks the owner's current location as YOU ARE HERE.\n"
                   if centre_kind == "live" else
                   "No live location was shared this turn, so this searched around the "
                   "configured HOME, and the card marks HOME — say so if it matters.\n"
                   if centre_kind == "home" else "") +
                "The client draws every place as a tappable marker and resolves the full "
                "record itself (address, phone, website, opening hours, ratings, and a "
                "per-place NAVIGATE), so do NOT write a markers array for these and do NOT "
                "retype their details into the fence or into a list below it. Your prose "
                "should say which one you'd pick and why — one or two sentences — because "
                "the browsing is what the card is for."
            )
        else:
            # The store failed. Fall back to hand-written markers: fewer fields
            # and a coordinate each to copy, but a map with pins beats no map.
            # Coordinates are printed ONLY on this path — on the happy path they
            # would be context spent on something the client already holds.
            lines.append(
                "\nThe result set could NOT be stored, so there is no placesId this turn. "
                "Write the markers yourself in the ```map fence (kind='poi', name as label, "
                "rating/open state as subtitle) using these coordinates exactly:"
            )
            for r in records:
                lines.append(f"- {r['name']} [{r['lat']:.6f},{r['lng']:.6f}]")
        return "\n".join(lines)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _zone(context: AgentContext) -> ZoneInfo:
    """The owner's timezone for reading and printing trip times."""
    for name in (getattr(context, "timezone", None), settings.owner_timezone):
        if name:
            try:
                return ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return ZoneInfo("UTC")


def _parse_local(raw: str, tz: ZoneInfo) -> datetime | None:
    """'2026-12-14T08:30' (owner's local time) → aware UTC datetime. An explicit
    offset in the string is honoured; a bare time-of-day is not accepted, because
    'which day' is exactly what the model must decide, not this parser."""
    try:
        when = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=tz)
    return when.astimezone(timezone.utc)


def _rfc3339(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _language() -> str:
    """Language for Google's text (turn instructions, warnings, line names): the
    configured reply language, else English — the language the owner chats in
    unless told otherwise. Place names stay local either way."""
    return settings.agent_language or "en"


def _waypoint(point: dict) -> dict:
    return {"location": {"latLng": {"latitude": point["lat"], "longitude": point["lng"]}}}


async def _post_route(client: httpx.AsyncClient, body: dict, field_mask: str) -> list | str:
    """One computeRoutes call → its routes, or the error text to hand the model."""
    resp = await client.post(
        _ROUTES_URL,
        json=body,
        headers={
            "X-Goog-Api-Key": settings.google_maps_api_key,
            "X-Goog-FieldMask": field_mask,
            "Content-Type": "application/json",
        },
    )
    if resp.status_code != 200:
        return f"get_route: Routes API returned HTTP {resp.status_code}. {resp.text[:200]}"
    return resp.json().get("routes") or []


def _dur_seconds(dur: Any) -> int | None:
    """Routes API durations are strings like '1234s'. → whole seconds."""
    if not dur or not isinstance(dur, str) or not dur.endswith("s"):
        return None
    try:
        return int(float(dur[:-1]))
    except ValueError:
        return None


def _trip_window(steps: list[dict], depart_at: datetime | None, arrive_by: datetime | None,
                 seconds: int | None, body: dict, now: datetime) -> tuple[datetime | None, datetime | None]:
    """When the owner leaves the door and when they arrive, in UTC.

    Transit times come from the timetable itself: the first vehicle's departure
    less the walk to its stop, the last vehicle's arrival plus the walk after.
    Everything else is a departure plus the trip's duration — the departure
    being the one actually sent to Google, else the one asked for, else now.
    """
    transit = [i for i, s in enumerate(steps) if s.get("transit")]
    if transit:
        first, last = steps[transit[0]]["transit"], steps[transit[-1]]["transit"]
        t0, t1 = _iso(first.get("departIso")), _iso(last.get("arriveIso"))
        if t0 is not None and t1 is not None:
            before = sum(s.get("durationSec") or 0 for s in steps[:transit[0]])
            after = sum(s.get("durationSec") or 0 for s in steps[transit[-1] + 1:])
            return t0 - timedelta(seconds=before), t1 + timedelta(seconds=after)
    if seconds is None:
        return None, None
    if body.get("departureTime"):
        start = _iso(body["departureTime"]) or now
    elif arrive_by is not None:
        # Nothing to predict for (walking, or already too late to leave on
        # time): leave-by is plain subtraction, never earlier than now.
        start = max(now, arrive_by - timedelta(seconds=seconds))
    else:
        start = depart_at or now
    return start, start + timedelta(seconds=seconds)


def _transit_summary(steps: list[dict]) -> list[str]:
    """The ride legs in one line each: which line, where to board, when, where to
    get off. Short enough to print, and the whole answer to 'which bus'."""
    out = []
    for s in steps:
        t = s.get("transit")
        if not t:
            continue
        line = " ".join(x for x in (t.get("vehicleName"), t.get("line")) if x)
        head = f" toward {t['headsign']}" if t.get("headsign") else ""
        stops = f", {t['stops']} stops" if t.get("stops") else ""
        out.append(f"ride: {line}{head} — board at {t.get('from', '?')} {t.get('depart', '')}".rstrip()
                   + f" → get off at {t.get('to', '?')} {t.get('arrive', '')}".rstrip() + stops)
    return out


def _place_record(p: dict, centre: dict | None, routing: dict | None = None,
                  travel_mode: str | None = None, route_secs: int | None = None) -> dict | None:
    """One Places API result → the stored client record (services/places.py).

    None when there are no coordinates — a place we cannot put on the map is not
    a map result, and letting it through would mean a card with a row that has
    nowhere to point.

    Missing fields are dropped rather than nulled: Places returns a ragged set
    (a barber has no website, a chain has no editorial summary) and a card that
    hides what it doesn't know reads better than one full of em-dashes.
    """
    loc = p.get("location") or {}
    lat, lng = loc.get("latitude"), loc.get("longitude")
    if lat is None or lng is None:
        return None

    rec: dict[str, Any] = {
        "placeId": p.get("id"),
        "name": (p.get("displayName") or {}).get("text") or "(unnamed)",
        "lat": lat,
        "lng": lng,
    }
    hours = p.get("currentOpeningHours") or {}
    optional = {
        "address": p.get("shortFormattedAddress") or p.get("formattedAddress"),
        "category": (p.get("primaryTypeDisplayName") or {}).get("text"),
        "rating": p.get("rating"),
        "reviews": p.get("userRatingCount"),
        "openNow": hours.get("openNow"),
        "hours": hours.get("weekdayDescriptions"),
        # "PRICE_LEVEL_MODERATE" → "moderate": the wire enum is shouted and
        # prefixed, and both clients would otherwise strip it themselves.
        "priceLevel": (str(p["priceLevel"]).replace("PRICE_LEVEL_", "").lower()
                       if p.get("priceLevel") else None),
        "phone": p.get("nationalPhoneNumber"),
        "website": p.get("websiteUri"),
        "mapsUri": p.get("googleMapsUri"),
        "summary": (p.get("editorialSummary") or {}).get("text"),
        # Anything not OPERATIONAL is worth showing — a permanently closed shop
        # still comes back in results and must not read as a live suggestion.
        "status": (p.get("businessStatus") if p.get("businessStatus") != "OPERATIONAL" else None),
        "wheelchair": (p.get("accessibilityOptions") or {}).get("wheelchairAccessibleEntrance"),
        "cashOnly": True if (p.get("paymentOptions") or {}).get("acceptsCashOnly") else None,
    }
    for key, value in optional.items():
        if value is not None and value != "" and value != []:
            rec[key] = value
    if centre is not None:
        rec["distanceKm"] = round(
            place_store.haversine_km(centre["lat"], centre["lng"], lat, lng), 1
        )
    legs = (routing or {}).get("legs") or []
    secs = [_dur_seconds(leg.get("duration")) for leg in legs]
    if legs and secs[0] is not None:
        rec["travelMin"] = max(1, round(secs[0] / 60))
        rec["travelMode"] = travel_mode
        if legs[0].get("distanceMeters") is not None:
            rec["travelKm"] = round(legs[0]["distanceMeters"] / 1000.0, 1)
    # Along a route Google returns two legs — start → place → end — so the
    # detour is their sum less the trip without the stop.
    if route_secs is not None and len(legs) >= 2 and all(x is not None for x in secs[:2]):
        rec["detourMin"] = max(0, round((secs[0] + secs[1] - route_secs) / 60))
    return rec


_MODE_WORD = {"walk": "walk", "drive": "drive", "two_wheeler": "ride", "bicycle": "cycle"}


def _place_travel_mode(asked: Any, radius_m: float, along: dict | None) -> str:
    """Which way the travel time on each result is measured. Transit is not a
    mode Places can summarise, so a transit route is measured as a walk."""
    if along is not None:
        mode = along.get("mode") or "drive"
        return mode if mode in _MODE_WORD else "walk"
    if isinstance(asked, str) and asked in _MODE_WORD:
        return asked
    return "walk" if radius_m <= 2000 else "drive"


def _label(pt: dict) -> str:
    return pt.get("place") or f"[{pt['lat']:.4f},{pt['lng']:.4f}]"


def _dur_min(dur: Any) -> int | None:
    """Routes API durations are strings like '1234s'. → whole minutes."""
    if not dur or not isinstance(dur, str) or not dur.endswith("s"):
        return None
    try:
        return round(int(dur[:-1]) / 60)
    except ValueError:
        return None


# How congested each band is, in the client's vocabulary. Google's own scale;
# kept verbatim rather than remapped so the colours the owner sees on our card
# mean exactly what they mean in Google Maps.
_SPEEDS = ("NORMAL", "SLOW", "TRAFFIC_JAM")


def _traffic_bands(route: dict) -> list[dict]:
    """travelAdvisory.speedReadingIntervals → [{start, end, speed}].

    Indices address points of the DECODED polyline, so a band is only meaningful
    beside the geometry it was computed against — which is why both are stored
    together and neither goes through the model. `startPolylinePointIndex` is
    omitted by the API when it is 0, hence the default.

    Non-motorised modes get no intervals at all, and that is not an error: it is
    the difference between "we have no traffic data" (draw the line plain) and
    "the road is clear" (draw it green), which the clients must keep apart.
    """
    intervals = ((route.get("travelAdvisory") or {}).get("speedReadingIntervals") or [])
    bands: list[dict] = []
    for iv in intervals:
        speed = iv.get("speed")
        end = iv.get("endPolylinePointIndex")
        if speed not in _SPEEDS or end is None:
            continue
        bands.append({
            "start": int(iv.get("startPolylinePointIndex") or 0),
            "end": int(end),
            "speed": speed,
        })
    return bands


def _congestion_summary(bands: list[dict]) -> str:
    """Bands → "62% clear · 25% slow · 13% jammed", weighted by span length.

    Point spans, not metres — an approximation, but polyline points are dense
    where the road bends and sparse on a straight motorway, which is close
    enough to how long you actually spend in each band.
    """
    if not bands:
        return ""
    spans = {s: 0 for s in _SPEEDS}
    for b in bands:
        spans[b["speed"]] += max(b["end"] - b["start"], 0)
    total = sum(spans.values())
    if total <= 0:
        return ""
    words = {"NORMAL": "clear", "SLOW": "slow", "TRAFFIC_JAM": "jammed"}
    return " · ".join(
        f"{round(100 * spans[s] / total)}% {words[s]}" for s in _SPEEDS if spans[s]
    )


# Enough turns for any real trip; a cap so an intercity route cannot park a
# thousand rows of "continue straight" in the database.
_MAX_STEPS = 60


def _steps(route: dict, tz: ZoneInfo | None = None) -> list[dict]:
    """legs[].steps[] → a flat turn list the card can show.

    Flattened across legs deliberately: the owner reads one sequence of turns,
    and a stop on the way is a marker on the map, not a break in the list.

    A transit ride is one step with no navigationInstruction at all — Google
    puts the line, stops and times in transitDetails instead. Dropping
    instruction-less steps used to drop every bus and metro from the list,
    leaving only the walks; a ride now gets its own line built from its details.
    """
    steps: list[dict] = []
    for leg in route.get("legs") or []:
        for s in leg.get("steps") or []:
            instruction = (s.get("navigationInstruction") or {})
            text = instruction.get("instructions")
            transit = _transit_step(s.get("transitDetails"), tz)
            if transit and not text:
                text = " ".join(x for x in (transit.get("vehicleName"), transit.get("line")) if x)
                if transit.get("headsign"):
                    text += f" → {transit['headsign']}"
            if not text:
                continue
            step = {
                "instruction": text,
                "maneuver": instruction.get("maneuver"),
                "distanceM": s.get("distanceMeters"),
                "durationMin": _dur_min(s.get("staticDuration")),
                "durationSec": _dur_seconds(s.get("staticDuration")),
            }
            if s.get("travelMode"):
                step["travelMode"] = s["travelMode"]
            if transit:
                step["transit"] = transit
            steps.append({k: v for k, v in step.items() if v is not None})
            if len(steps) >= _MAX_STEPS:
                return steps
    return steps


def _transit_step(td: dict | None, tz: ZoneInfo | None) -> dict | None:
    """Routes API transitDetails → the card's ride record (line, stops, times)."""
    if not td:
        return None
    line = td.get("transitLine") or {}
    stops = td.get("stopDetails") or {}
    vehicle = line.get("vehicle") or {}
    depart_iso, arrive_iso = stops.get("departureTime"), stops.get("arrivalTime")

    def local(raw: Any) -> str | None:
        when = _iso(raw)
        return when.astimezone(tz).strftime("%H:%M") if when and tz else None

    rec = {
        "line": line.get("nameShort") or line.get("name"),
        "lineName": line.get("name") if line.get("nameShort") else None,
        "vehicle": vehicle.get("type"),
        "vehicleName": (vehicle.get("name") or {}).get("text"),
        "color": line.get("color"),
        "textColor": line.get("textColor"),
        "agency": ((line.get("agencies") or [{}])[0]).get("name"),
        "headsign": td.get("headsign"),
        "from": (stops.get("departureStop") or {}).get("name"),
        "to": (stops.get("arrivalStop") or {}).get("name"),
        "departIso": depart_iso,
        "arriveIso": arrive_iso,
        "depart": local(depart_iso),
        "arrive": local(arrive_iso),
        "stops": td.get("stopCount"),
    }
    return {k: v for k, v in rec.items() if v not in (None, "")}


def _maps_dir_link(origin: dict, dest: dict, mode: str, via: list[dict] | None = None) -> str:
    travel = {"drive": "driving", "walk": "walking", "transit": "transit",
              "two_wheeler": "driving", "bicycle": "bicycling"}.get(mode, "driving")
    link = (
        "https://www.google.com/maps/dir/?api=1"
        f"&origin={origin['lat']},{origin['lng']}"
        f"&destination={dest['lat']},{dest['lng']}"
        f"&travelmode={travel}"
    )
    if via:
        link += "&waypoints=" + "%7C".join(f"{p['lat']},{p['lng']}" for p in via)
    return link
