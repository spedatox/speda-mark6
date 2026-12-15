# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for the navigation skills (get_route / find_places).

Network is mocked — these assert the request shaping, origin defaulting, and the
graceful-degradation paths (no key, no location, upstream error), never a live
Google call.
"""

import json
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.services import places as place_store
from app.skills.navigation import (
    FindPlacesSkill,
    GetRouteSkill,
    _congestion_summary,
    _dur_min,
    _maps_dir_link,
    _place_record,
    _steps,
    _traffic_bands,
)


def _ctx(client_location=None, db=None):
    """Minimal AgentContext stand-in — the skills read .extra and .db (the route
    store, which get_route writes the geometry to before handing back an id)."""
    return SimpleNamespace(
        extra={"client_location": client_location} if client_location else {},
        db=db,
    )


@pytest_asyncio.fixture
async def db():
    """A real in-memory DB so get_route exercises the route store rather than
    the 'could not store' fallback."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text

    def json(self):
        return self._payload


class _FakeClient:
    """Records requests and replays a queued response per call."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append(("POST", url, json, headers))
        return self._responses.pop(0)

    async def get(self, url, params=None, headers=None):
        self.calls.append(("GET", url, params, headers))
        return self._responses.pop(0)


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setattr(settings, "google_maps_api_key", "test-key")
    monkeypatch.setattr(settings, "owner_home_lat", None)
    monkeypatch.setattr(settings, "owner_home_lng", None)


def _patch_client(monkeypatch, fake):
    monkeypatch.setattr("app.skills.navigation.httpx.AsyncClient", lambda *a, **k: fake)


# ── pure helpers ──────────────────────────────────────────────────────────────

def test_dur_min_parses_seconds():
    assert _dur_min("1234s") == 21
    assert _dur_min("59s") == 1
    assert _dur_min(None) is None
    assert _dur_min("banana") is None


def test_maps_dir_link_shape():
    link = _maps_dir_link({"lat": 41.0, "lng": 29.0}, {"lat": 41.1, "lng": 29.1}, "drive")
    assert "origin=41.0,29.0" in link
    assert "destination=41.1,29.1" in link
    assert "travelmode=driving" in link


def test_traffic_bands_default_missing_start_to_zero():
    # The Routes API omits startPolylinePointIndex when it is 0. Defaulting it
    # wrong shifts every colour band along the line.
    route = {"travelAdvisory": {"speedReadingIntervals": [
        {"endPolylinePointIndex": 12, "speed": "NORMAL"},
        {"startPolylinePointIndex": 12, "endPolylinePointIndex": 20, "speed": "TRAFFIC_JAM"},
        {"startPolylinePointIndex": 20, "speed": "SLOW"},          # no end → unusable
        {"startPolylinePointIndex": 21, "endPolylinePointIndex": 30, "speed": "WAT"},
    ]}}
    bands = _traffic_bands(route)
    assert bands == [
        {"start": 0, "end": 12, "speed": "NORMAL"},
        {"start": 12, "end": 20, "speed": "TRAFFIC_JAM"},
    ]


def test_traffic_bands_absent_is_empty_not_clear():
    # No data and free-flowing are different answers; the clients rely on the
    # distinction to decide between a plain line and a green one.
    assert _traffic_bands({}) == []


def test_congestion_summary_weights_by_span():
    bands = [
        {"start": 0, "end": 60, "speed": "NORMAL"},
        {"start": 60, "end": 90, "speed": "SLOW"},
        {"start": 90, "end": 100, "speed": "TRAFFIC_JAM"},
    ]
    assert _congestion_summary(bands) == "60% clear · 30% slow · 10% jammed"
    assert _congestion_summary([]) == ""


def test_steps_flatten_legs_and_drop_instructionless():
    route = {"legs": [
        {"steps": [
            {"navigationInstruction": {"instructions": "Head north", "maneuver": "DEPART"},
             "distanceMeters": 240, "staticDuration": "60s"},
            {"distanceMeters": 90},                       # no instruction → nothing to show
        ]},
        {"steps": [{"navigationInstruction": {"instructions": "Turn right"}}]},
    ]}
    steps = _steps(route)
    assert [s["instruction"] for s in steps] == ["Head north", "Turn right"]
    assert steps[0]["distanceM"] == 240 and steps[0]["durationMin"] == 1


def test_place_record_drops_empties_and_measures_distance():
    raw = {
        "id": "ChIJabc",
        "displayName": {"text": "Kuaför Emre"},
        "location": {"latitude": 40.2200, "longitude": 28.9900},
        "rating": 4.6, "userRatingCount": 231,
        "currentOpeningHours": {"openNow": True, "weekdayDescriptions": ["Monday: 09:00–20:00"]},
        "priceLevel": "PRICE_LEVEL_MODERATE",
        "businessStatus": "OPERATIONAL",
        "primaryTypeDisplayName": {"text": "Barber shop"},
    }
    rec = _place_record(raw, {"lat": 40.2100, "lng": 28.9900})
    assert rec["name"] == "Kuaför Emre" and rec["placeId"] == "ChIJabc"
    assert rec["priceLevel"] == "moderate"          # the shouted wire enum is unshouted here
    assert rec["category"] == "Barber shop"
    assert rec["openNow"] is True and rec["hours"] == ["Monday: 09:00–20:00"]
    assert 1.0 < rec["distanceKm"] < 1.3            # ~1.11 km per 0.01° of latitude
    # An operational business is the unremarkable case — no status field to show.
    assert "status" not in rec and "website" not in rec


def test_place_record_without_coordinates_is_dropped():
    # A place we cannot put on the map is not a map result.
    assert _place_record({"displayName": {"text": "Nowhere"}}, None) is None


# ── get_route ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_route_no_key(monkeypatch):
    monkeypatch.setattr(settings, "google_maps_api_key", "")
    out = await GetRouteSkill().execute({"destination": "Kadıköy"}, _ctx())
    assert "unavailable" in out.lower()


@pytest.mark.asyncio
async def test_get_route_defaults_origin_to_client_location(monkeypatch, db):
    # destination is a coordinate object (no geocode call); origin defaults to the
    # live client location → exactly one POST to computeRoutes.
    routes_payload = {
        "routes": [{
            "duration": "2040s", "staticDuration": "1320s", "distanceMeters": 18400,
            "polyline": {"encodedPolyline": "abcd"}, "description": "D-100",
            "routeLabels": ["DEFAULT_ROUTE"],
            "travelAdvisory": {"speedReadingIntervals": [
                {"endPolylinePointIndex": 8, "speed": "NORMAL"},
                {"startPolylinePointIndex": 8, "endPolylinePointIndex": 10, "speed": "TRAFFIC_JAM"},
            ]},
            "legs": [{"steps": [
                {"navigationInstruction": {"instructions": "Head north on D-100"},
                 "distanceMeters": 1200},
            ]}],
        }]
    }
    fake = _FakeClient([_FakeResponse(200, routes_payload)])
    _patch_client(monkeypatch, fake)

    ctx = _ctx(client_location={"lat": 41.00, "lng": 29.00, "place": "Kadıköy"}, db=db)
    out = await GetRouteSkill().execute(
        {"destination": json.dumps({"lat": 41.11, "lng": 29.02})}, ctx
    )

    assert len(fake.calls) == 1
    method, url, body, headers = fake.calls[0]
    assert method == "POST" and "computeRoutes" in url
    assert body["origin"]["location"]["latLng"]["latitude"] == 41.00
    assert body["routingPreference"] == "TRAFFIC_AWARE_OPTIMAL"
    # Per-segment congestion — what colours the drawn line — is refused by the
    # API without a traffic-aware preference, so the two always ship together.
    assert body["extraComputations"] == ["TRAFFIC_ON_POLYLINE"]
    assert "speedReadingIntervals" in headers["X-Goog-FieldMask"]
    assert "34 min" in out.lower()          # 2040s → 34 min
    assert "+12 min vs no-traffic" in out   # 34 − 22
    assert "80% clear · 20% jammed" in out  # the shape of it, not just the delay
    assert "1 steps (held client-side)" in out
    # The polyline must NOT reach the model — that is the whole fix. It is
    # stored server-side and referenced by id, because a hand-copied polyline
    # that loses one character still parses and still looks like a road.
    assert "abcd" not in out, "the raw geometry must never be handed to the model"
    assert "routeId=r_" in out
    # …and neither do the turn instructions or the band indices: bulky, purely
    # mechanical text that only loses accuracy by passing through a model.
    assert "Head north on D-100" not in out


@pytest.mark.asyncio
async def test_get_route_no_origin_no_home(monkeypatch):
    out = await GetRouteSkill().execute(
        {"destination": json.dumps({"lat": 41.1, "lng": 29.0})}, _ctx()
    )
    assert "no origin" in out.lower()


@pytest.mark.asyncio
async def test_get_route_upstream_error(monkeypatch):
    fake = _FakeClient([_FakeResponse(403, {}, text="permission denied")])
    _patch_client(monkeypatch, fake)
    ctx = _ctx(client_location={"lat": 41.0, "lng": 29.0})
    out = await GetRouteSkill().execute(
        {"destination": json.dumps({"lat": 41.1, "lng": 29.0})}, ctx
    )
    assert "HTTP 403" in out


# ── origin/destination text resolution ────────────────────────────────────────
#
# Regression cover for the Bursa routing failure: a text origin the owner DID
# supply must be resolved via Places (not Geocoding, which returns nothing for
# station/mall names), and each way it can fail must report itself as itself.

@pytest.mark.asyncio
async def test_text_origin_resolves_via_places_first(monkeypatch, db):
    places_payload = {
        "places": [{
            "displayName": {"text": "Bursa Uludağ Üniversitesi Metro İstasyonu"},
            "location": {"latitude": 40.2265, "longitude": 28.8720},
            "formattedAddress": "Nilüfer/Bursa",
        }]
    }
    routes_payload = {"routes": [{
        "duration": "1500s", "staticDuration": "1200s", "distanceMeters": 12000,
        "polyline": {"encodedPolyline": "xyz"}, "description": "Bursa Ring",
    }]}
    fake = _FakeClient([_FakeResponse(200, places_payload), _FakeResponse(200, routes_payload)])
    _patch_client(monkeypatch, fake)

    out = await GetRouteSkill().execute({
        "origin": "Bursa Uludağ Üniversitesi Metro İstasyonu",
        "destination": json.dumps({"lat": 40.2100, "lng": 29.0100}),
    }, _ctx(db=db))

    # Places is consulted first, and Geocoding is never reached on a hit.
    assert "searchText" in fake.calls[0][1]
    assert len(fake.calls) == 2
    body = fake.calls[1][2]
    assert body["origin"]["location"]["latLng"]["latitude"] == 40.2265
    # The geometry is stored server-side now; the model gets an id.
    assert "routeId=r_" in out


@pytest.mark.asyncio
async def test_text_origin_falls_back_to_geocoding(monkeypatch, db):
    geo_payload = {"status": "OK", "results": [{
        "geometry": {"location": {"lat": 40.19, "lng": 29.06}},
        "formatted_address": "Bursa, Türkiye",
    }]}
    routes_payload = {"routes": [{"duration": "600s", "distanceMeters": 5000,
                                  "polyline": {"encodedPolyline": "q"}}]}
    fake = _FakeClient([
        _FakeResponse(200, {"places": []}),      # Places misses
        _FakeResponse(200, geo_payload),          # Geocoding catches it
        _FakeResponse(200, routes_payload),
    ])
    _patch_client(monkeypatch, fake)

    out = await GetRouteSkill().execute({
        "origin": "Bursa", "destination": json.dumps({"lat": 40.21, "lng": 29.01}),
    }, _ctx(db=db))

    assert "searchText" in fake.calls[0][1]
    assert "geocode" in fake.calls[1][1]
    # The geometry is stored server-side now; the model gets an id.
    assert "routeId=r_" in out


@pytest.mark.asyncio
async def test_unresolvable_text_origin_does_not_blame_missing_home(monkeypatch):
    fake = _FakeClient([
        _FakeResponse(200, {"places": []}),
        _FakeResponse(200, {"status": "ZERO_RESULTS", "results": []}),
    ])
    _patch_client(monkeypatch, fake)

    out = await GetRouteSkill().execute({
        "origin": "asdkjhasd nowhere",
        "destination": json.dumps({"lat": 41.1, "lng": 29.0}),
    }, _ctx())

    assert "couldn't resolve the origin" in out
    # The bug: an origin the owner DID give reporting itself as no origin at all.
    assert "no origin" not in out.lower()
    assert "home" not in out.lower()


@pytest.mark.asyncio
async def test_request_denied_reports_as_api_fault_not_bad_place(monkeypatch):
    """The actual Bursa root cause: billing off → REQUEST_DENIED on every call."""
    denied = {"status": "REQUEST_DENIED", "results": [],
              "error_message": "You must enable Billing on the Google Cloud Project"}
    fake = _FakeClient([
        _FakeResponse(403, {}, text="PERMISSION_DENIED"),  # Places
        _FakeResponse(200, denied),                        # Geocoding
    ])
    _patch_client(monkeypatch, fake)

    out = await GetRouteSkill().execute({
        "origin": "Bursa Uludağ Üniversitesi Metro İstasyonu",
        "destination": json.dumps({"lat": 40.21, "lng": 29.01}),
    }, _ctx())

    assert "refused" in out.lower()
    assert "billing" in out.lower() or "403" in out
    # Must not send the owner chasing their own phrasing or a missing home.
    assert "no origin" not in out.lower()
    assert "rephrase" in out.lower()  # explicitly tells the model NOT to


# ── find_places ───────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_find_places_biases_to_client_location(monkeypatch, db):
    places_payload = {
        "places": [{
            "id": "ChIJkronotrop",
            "displayName": {"text": "Kronotrop"},
            "location": {"latitude": 41.05, "longitude": 29.01},
            "rating": 4.6, "userRatingCount": 320,
            "currentOpeningHours": {"openNow": True},
            "formattedAddress": "Cihangir, İstanbul",
            "nationalPhoneNumber": "0212 000 00 00",
        }]
    }
    fake = _FakeClient([_FakeResponse(200, places_payload)])
    _patch_client(monkeypatch, fake)

    ctx = _ctx(client_location={"lat": 41.03, "lng": 29.00}, db=db)
    out = await FindPlacesSkill().execute({"query": "specialty coffee"}, ctx)

    method, url, body, _ = fake.calls[0]
    assert "searchText" in url
    assert body["textQuery"] == "specialty coffee"
    assert body["locationBias"]["circle"]["center"]["latitude"] == 41.03
    assert "Kronotrop" in out and "4.6★" in out and "open now" in out

    # The digest is what the model reasons over; the record is what the card
    # draws. Contact details and coordinates belong to the card — retyping them
    # into the answer spends context on something already in hand, and loses a
    # digit doing it.
    assert "0212 000 00 00" not in out
    assert "41.05" not in out

    set_id = out.split('"places": "')[1].split('"')[0]
    stored = await place_store.fetch(db, set_id)
    assert stored["places"][0]["phone"] == "0212 000 00 00"
    assert stored["places"][0]["placeId"] == "ChIJkronotrop"
    assert stored["places"][0]["distanceKm"] == 2.4
    assert stored["centerKind"] == "live"
    assert f'```map\n{{"places": "{set_id}"}}\n```' in out


@pytest.mark.asyncio
async def test_find_places_ranking_and_filters(monkeypatch, db):
    fake = _FakeClient([_FakeResponse(200, {"places": []})])
    _patch_client(monkeypatch, fake)

    ctx = _ctx(client_location={"lat": 41.03, "lng": 29.00}, db=db)
    await FindPlacesSkill().execute({
        "query": "eczane", "rank_by": "distance", "radius_m": 900,
        "min_rating": 9.0,            # out of range — the API rejects it outright
        "open_now": True,
    }, ctx)

    body = fake.calls[0][2]
    assert body["rankPreference"] == "DISTANCE"
    assert body["locationBias"]["circle"]["radius"] == 900.0
    assert body["minRating"] == 5.0
    assert body["openNow"] is True


@pytest.mark.asyncio
async def test_find_places_without_store_prints_coordinates(monkeypatch):
    """No DB session → no placesId, so the model must be handed the coordinates
    it needs to write markers by hand. A map with pins beats no map."""
    places_payload = {"places": [{
        "displayName": {"text": "Kronotrop"},
        "location": {"latitude": 41.05, "longitude": 29.01},
    }]}
    fake = _FakeClient([_FakeResponse(200, places_payload)])
    _patch_client(monkeypatch, fake)

    out = await FindPlacesSkill().execute(
        {"query": "coffee"}, _ctx(client_location={"lat": 41.03, "lng": 29.00})
    )
    assert "placesId" in out and "could NOT be stored" in out
    assert "41.050000" in out


# ── trips with times, stops, avoidances and transit ───────────────────────────

_TRANSIT_ROUTE = {"routes": [{
    "duration": "1500s", "distanceMeters": 6000, "description": "",
    "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
    "legs": [{"steps": [
        {"navigationInstruction": {"instructions": "Walk to Tandoğan"}, "travelMode": "WALK",
         "staticDuration": "300s", "distanceMeters": 400},
        {"travelMode": "TRANSIT", "staticDuration": "900s", "distanceMeters": 5000,
         "transitDetails": {
             "headsign": "Sıhhiye", "stopCount": 10,
             "stopDetails": {"departureStop": {"name": "Tandoğan"}, "arrivalStop": {"name": "Sıhhiye"},
                             "departureTime": "2030-01-07T06:00:00Z", "arrivalTime": "2030-01-07T06:15:00Z"},
             "transitLine": {"nameShort": "454", "name": "Örnek - Lizbon",
                             "vehicle": {"type": "BUS", "name": {"text": "Bus"}}}}},
        {"navigationInstruction": {"instructions": "Walk to destination"}, "travelMode": "WALK",
         "staticDuration": "120s", "distanceMeters": 100},
    ]}],
}]}


@pytest.mark.asyncio
async def test_transit_keeps_the_ride_and_prints_itinerary(monkeypatch, db):
    fake = _FakeClient([_FakeResponse(200, _TRANSIT_ROUTE)])
    _patch_client(monkeypatch, fake)
    ctx = _ctx(client_location={"lat": 39.95, "lng": 32.88}, db=db)
    ctx.timezone = "Europe/Istanbul"
    out = await GetRouteSkill().execute({
        "destination": json.dumps({"lat": 39.93, "lng": 32.85}), "mode": "transit",
        "arrive_by": "2030-01-07T09:30", "transit_preference": "less_walking",
    }, ctx)
    body, headers = fake.calls[0][2], fake.calls[0][3]
    assert body["travelMode"] == "TRANSIT"
    assert body["arrivalTime"] == "2030-01-07T06:30:00Z"      # 09:30 Istanbul
    assert body["transitPreferences"] == {"routingPreference": "LESS_WALKING"}
    assert "transitDetails" in headers["X-Goog-FieldMask"]
    # The bus ride has no navigationInstruction and used to vanish from the list.
    assert "Bus 454 toward Sıhhiye — board at Tandoğan 09:00 → get off at Sıhhiye 09:15, 10 stops" in out
    assert "3 steps" in out
    # Leave-by = first departure less the walk to the stop.
    assert "LEAVE BY 08:55" in out

    rid = out.split("routeId=")[1].split()[0]
    from app.services import routes as route_store
    stored = await route_store.fetch(db, rid)
    assert stored["leaveBy"] == "08:55" and stored["arriveBy"] == "09:30"
    ride = stored["steps"][1]
    assert ride["transit"]["line"] == "454" and ride["transit"]["from"] == "Tandoğan"


@pytest.mark.asyncio
async def test_drive_arrive_by_plans_departure_from_a_first_estimate(monkeypatch, db):
    route = {"routes": [{"duration": "1800s", "staticDuration": "1500s", "distanceMeters": 20000,
                         "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"},
                         "warnings": ["This route has tolls."]}]}
    fake = _FakeClient([_FakeResponse(200, route), _FakeResponse(200, route)])
    _patch_client(monkeypatch, fake)
    ctx = _ctx(client_location={"lat": 39.95, "lng": 32.88}, db=db)
    ctx.timezone = "Europe/Istanbul"
    out = await GetRouteSkill().execute({
        "destination": json.dumps({"lat": 41.0, "lng": 29.0}),
        "arrive_by": "2030-01-07T09:00", "avoid": ["tolls", "bogus"],
    }, ctx)
    assert len(fake.calls) == 2              # an estimate, then the planned departure
    second = fake.calls[1][2]
    assert second["departureTime"] == "2030-01-07T05:30:00Z"   # 09:00 local − 30 min
    assert second["routeModifiers"] == {"avoidTolls": True, "avoidHighways": False, "avoidFerries": False}
    assert second["languageCode"]
    assert "LEAVE BY 08:30" in out
    assert "warning: This route has tolls." in out
    assert "avoiding tolls" in out


@pytest.mark.asyncio
async def test_depart_at_in_the_past_is_refused(monkeypatch):
    out = await GetRouteSkill().execute({
        "destination": json.dumps({"lat": 41.0, "lng": 29.0}), "depart_at": "2001-01-01T08:00",
    }, _ctx(client_location={"lat": 39.95, "lng": 32.88}))
    assert "in the past" in out


@pytest.mark.asyncio
async def test_via_stops_become_intermediates_and_link_waypoints(monkeypatch, db):
    route = {"routes": [{"duration": "600s", "distanceMeters": 5000,
                         "polyline": {"encodedPolyline": "_p~iF~ps|U_ulLnnqC"}}]}
    fake = _FakeClient([_FakeResponse(200, route)])
    _patch_client(monkeypatch, fake)
    out = await GetRouteSkill().execute({
        "destination": json.dumps({"lat": 41.0, "lng": 29.0}),
        "via": [json.dumps({"lat": 40.5, "lng": 29.5})],
    }, _ctx(client_location={"lat": 39.95, "lng": 32.88}, db=db))
    body = fake.calls[0][2]
    assert body["intermediates"][0]["location"]["latLng"] == {"latitude": 40.5, "longitude": 29.5}
    assert body["computeAlternativeRoutes"] is False
    assert "waypoints=40.5,29.5" in out


def test_place_record_reads_travel_time_and_detour():
    p = {"displayName": {"text": "Cafe"}, "location": {"latitude": 39.9, "longitude": 32.8}}
    rec = _place_record(p, {"lat": 39.95, "lng": 32.88},
                        {"legs": [{"duration": "600s", "distanceMeters": 2300},
                                  {"duration": "900s", "distanceMeters": 9000}]}, "drive", 1200)
    assert rec["travelMin"] == 10 and rec["travelKm"] == 2.3 and rec["travelMode"] == "drive"
    assert rec["detourMin"] == 5            # 600 + 900 − 1200 s


@pytest.mark.asyncio
async def test_find_places_measures_real_travel_time(monkeypatch, db):
    payload = {
        "places": [
            {"displayName": {"text": "No coords"}},
            {"id": "a", "displayName": {"text": "Nursu Eczanesi"}, "location": {"latitude": 39.94, "longitude": 32.87}},
        ],
        "routingSummaries": [{"legs": [{"duration": "60s"}]}, {"legs": [{"duration": "1938s", "distanceMeters": 2345}]}],
    }
    fake = _FakeClient([_FakeResponse(200, payload)])
    _patch_client(monkeypatch, fake)
    out = await FindPlacesSkill().execute({"query": "eczane", "radius_m": 1500},
                                          _ctx(client_location={"lat": 39.95, "lng": 32.88}, db=db))
    body, headers = fake.calls[0][2], fake.calls[0][3]
    assert body["routingParameters"]["travelMode"] == "WALK"     # small radius → on foot
    assert "routingSummaries" in headers["X-Goog-FieldMask"]
    # Paired before the coordinate-less result was dropped.
    assert "32 min walk (2.3 km)" in out


@pytest.mark.asyncio
async def test_find_places_along_a_stored_route(monkeypatch, db):
    from app.services import routes as route_store
    [rid] = await route_store.store(db, [{
        "polyline": "_p~iF~ps|U_ulLnnqC", "mode": "drive", "duration_min": 20,
        "origin_lat": 39.95, "origin_lng": 32.88, "dest_lat": 39.86, "dest_lng": 32.73,
        "extra": {"originLabel": "Yurt", "destLabel": "Campus"},
    }])
    payload = {
        "places": [
            {"displayName": {"text": "Far"}, "location": {"latitude": 39.9, "longitude": 32.8}},
            {"displayName": {"text": "Near"}, "location": {"latitude": 39.9, "longitude": 32.8}},
        ],
        "routingSummaries": [
            {"legs": [{"duration": "900s"}, {"duration": "900s"}]},
            {"legs": [{"duration": "600s"}, {"duration": "660s"}]},
        ],
    }
    fake = _FakeClient([_FakeResponse(200, payload)])
    _patch_client(monkeypatch, fake)
    out = await FindPlacesSkill().execute({"query": "kahve", "along_route": rid}, _ctx(db=db))
    body = fake.calls[0][2]
    assert body["searchAlongRouteParameters"]["polyline"]["encodedPolyline"] == "_p~iF~ps|U_ulLnnqC"
    assert "locationBias" not in body
    assert body["routingParameters"]["travelMode"] == "DRIVE"
    assert "along the route Yurt → Campus" in out
    assert out.index("Near") < out.index("Far")           # sorted by detour
    assert "+1 min detour" in out and "+10 min detour" in out


@pytest.mark.asyncio
async def test_find_places_unknown_route_id(monkeypatch, db):
    out = await FindPlacesSkill().execute({"query": "kahve", "along_route": "r_nope"}, _ctx(db=db))
    assert "no stored route" in out
