import json
from dataclasses import replace

from app.schemas.client_compat import ClientChat
from app.services import owner_places
from app.services.client_compat import ClientCompatibility
from app.skills import navigation
from app.skills.known_places import KnownPlacesSkill, SavePlaceSkill, whereabouts
from tests.test_coordination import reply, setup

DORM = (40.2290, 28.8720)
CAMPUS = (40.2260, 28.8700)
HOME = (40.1803, 28.7419)


class NoNetwork:
    """A Maps client that fails the test if a saved place ever reaches Google."""
    async def post(self, *a, **k): raise AssertionError("saved place sent to Google")
    async def get(self, *a, **k): raise AssertionError("saved place sent to Google")


async def _seed(db):
    await owner_places.save(db, 1, name="Yurt", kind="dorm", lat=DORM[0], lng=DORM[1], radius_m=80)
    await owner_places.save(db, 1, name="Uludağ Üniversitesi", kind="university campus",
                            lat=CAMPUS[0], lng=CAMPUS[1], radius_m=1200)
    await owner_places.save(db, 1, name="Ev", kind="family home in Bursa", lat=HOME[0], lng=HOME[1])


async def test_saved_places_are_found_by_exact_folded_name_and_replaced_on_resave(memory):
    async with memory.sessions() as db:
        await _seed(db)
        assert (await owner_places.find(db, 1, "ULUDAG ÜNİVERSİTESİ"))["kind"] == "university campus"
        assert await owner_places.find(db, 1, "dorm") is None  # a kind is not a name
        _, created = await owner_places.save(db, 1, name="yurt", kind="dorm room", lat=DORM[0], lng=DORM[1])
        assert created is False
        assert [p["name"] for p in await owner_places.list_places(db, 1)].count("yurt") == 1
        assert await owner_places.remove(db, 1, "YURT") and await owner_places.find(db, 1, "Yurt") is None


async def test_being_at_a_place_is_geometry_and_the_tightest_place_wins(memory):
    async with memory.sessions() as db:
        await _seed(db)
        places = await owner_places.list_places(db, 1)
    # Inside both the dorm and the campus around it: the dorm.
    assert owner_places.locate(places, DORM[0] + 0.0003, DORM[1], 10)["at"]["name"] == "Yurt"
    # On campus, away from the dorm.
    assert owner_places.locate(places, CAMPUS[0] - 0.004, CAMPUS[1], 10)["at"]["name"] == "Uludağ Üniversitesi"
    # A vague cell fix cannot claim the owner is home from 1.5 km away.
    away = owner_places.locate(places, HOME[0] + 0.0135, HOME[1], 5000)
    assert away["at"] is None and away["nearest"]["name"] == "Ev" and 1.4 < away["nearest_km"] < 1.6


async def test_configured_home_appears_only_when_no_saved_place_covers_it(memory, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "owner_home_lat", HOME[0])
    monkeypatch.setattr(settings, "owner_home_lng", HOME[1])
    async with memory.sessions() as db:
        assert [p["name"] for p in await owner_places.list_places(db, 1)] == ["Home"]
        await _seed(db)
        assert "Home" not in [p["name"] for p in await owner_places.list_places(db, 1)]


async def test_whereabouts_names_the_place_not_the_district():
    places = [{"name": "Yurt", "kind": "dorm", "lat": DORM[0], "lng": DORM[1], "radius_m": 80}]
    packet = whereabouts(places, {"lat": DORM[0], "lng": DORM[1], "accuracy_m": 12, "place": "Çalışkanlar, Bursa"})
    assert packet["owner_location"].startswith("At Yurt (dorm)")
    assert packet["device_area_label"] == "Çalışkanlar, Bursa"
    assert "No live location" in whereabouts(places, None)["owner_location"]


async def test_routes_resolve_saved_names_without_google_and_name_raw_coordinates(memory):
    async with memory.sessions() as db:
        await _seed(db)
        context = replace(memory.context(), db=db, user_id=1)
        point, why = await navigation._resolve_point(NoNetwork(), "yurt", context, allow_defaults=False)
        assert why == "ok" and point["place"] == "Yurt (dorm)" and point["lat"] == DORM[0]
        raw = json.dumps({"lat": HOME[0], "lng": HOME[1]})
        point, _ = await navigation._resolve_point(NoNetwork(), raw, context, allow_defaults=False)
        assert point["place"] == "Ev (family home in Bursa)"
        context.extra["client_location"] = {"lat": DORM[0], "lng": DORM[1], "accuracy_m": 15}
        point, _ = await navigation._resolve_point(NoNetwork(), None, context, allow_defaults=True)
        assert point["place"] == "your current location (at Yurt (dorm))"


async def test_save_place_pins_the_live_fix_and_refuses_a_vague_one(memory):
    skill = SavePlaceSkill(memory.sessions)
    context = replace(memory.context(), db=None, user_id=1)
    context.extra["client_location"] = {"lat": DORM[0], "lng": DORM[1], "accuracy_m": 900}
    assert json.loads(await skill.execute({"name": "Yurt"}, context))["status"] == "imprecise_location"
    context.extra["client_location"] = {"lat": DORM[0], "lng": DORM[1], "accuracy_m": 20, "place": "Çalışkanlar, Bursa"}
    saved = json.loads(await skill.execute({"name": "Yurt", "kind": "dorm", "radius_m": 80}, context))
    assert saved["status"] == "created" and saved["place"]["address"] == "Çalışkanlar, Bursa"
    context.extra.pop("client_location")
    listed = json.loads(await KnownPlacesSkill(memory.sessions).execute({}, context))
    assert [p["name"] for p in listed["saved_places"]] == ["Yurt"]


async def test_agents_are_told_they_are_talking_to_the_owner_at_the_dorm(memory):
    async with memory.sessions() as db:
        await _seed(db)
    bits = await setup(memory, [reply("Evet, yurttasın.")])
    await bits.engine._registry.register_skill(KnownPlacesSkill(memory.sessions))
    adapter = ClientCompatibility(bits.coordinator)
    run = await adapter.start(1, "speda", ClientChat(message="Neredeyim?", client_context={
        "platform": "android", "location": {"lat": DORM[0], "lng": DORM[1], "accuracy_m": 10,
                                            "place": "Çalışkanlar, Bursa, Türkiye"}}))
    await bits.coordinator.live[run["run_id"]]
    seen = json.dumps(bits.client.calls[0], ensure_ascii=False, default=str)
    assert "At Yurt (dorm)" in seen
    await bits.coordinator.shutdown()
