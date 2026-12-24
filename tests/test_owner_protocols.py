"""Lockdown, Skyfall and Dead Zone: who may use them, what they claim, and what they never do."""
import json
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.config import settings
from app.core import runtime_state
from app.main import create_app
from app.services import lockdown, skyfall
from app.services.client_compat import ClientCompatibility
from app.services.dead_zone import NOTICE, DeadZone
from app.skills.protocols import HousePartySkill, LockdownProtocolSkill, SkyfallProtocolSkill
from tests.conftest import context, model_input
from tests.test_coordination import reply, setup
from tests.test_heartbreaker_rooms import completed, frames

RULES = {"host SSH (22)": True, "app raw port (8000)": True}


@pytest.fixture(autouse=True)
def ui_state(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime_state, "_STATE_FILE", tmp_path / "ui-state.json")
    monkeypatch.setattr(runtime_state, "_cache", None)
    monkeypatch.setattr(settings, "house_party_passphrase", "açıl susam")


@pytest.fixture
def host(monkeypatch):
    """The broker, by its replies."""
    class Host:
        sent, engaged, down = [], False, None

        async def __call__(self, request):
            self.sent.append(request)
            if self.down:
                return dict(self.down)
            if request["action"] == "lockdown_status":
                return {"status": "ok", "engaged": self.engaged, "until": 1 if self.engaged else None, "rules": RULES}
            changed, self.engaged = self.engaged, request["action"] == "lockdown_engage"
            return {"status": "ok", "engaged": self.engaged, "changed": changed, "until": int(time.time()) + 3600, "rules": RULES}
    fake = Host()
    fake.sent = []
    monkeypatch.setattr("app.services.host_operations.broker_request", fake)
    monkeypatch.setattr(lockdown, "broker_request", fake)
    return fake


def client():
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test",
                       headers={"X-API-Key": settings.speda_api_key})


def on(platform, **kwargs):
    ctx = context(**kwargs)
    ctx.extra["client_surface"] = {"platform": platform}
    return ctx


async def test_lockdown_needs_the_passphrase_to_engage_and_nothing_to_lift(host):
    async with client() as http:
        assert (await http.get("/agents/lockdown")).json()["enabled"] is True
        for wrong in ({}, {"passphrase": "acil susam"}, {"passphrase": ""}):
            assert (await http.post("/agents/lockdown", json={"engaged": True, **wrong})).status_code == 403
        assert not any(r["action"] == "lockdown_engage" for r in host.sent)
        done = await http.post("/agents/lockdown", json={"engaged": True, "passphrase": "açıl susam", "hours": 2})
        assert done.status_code == 200 and done.json()["engaged"] and "active until" in done.json()["report"]
        assert host.sent[-1]["minutes"] == 120
        assert (await http.get("/agents/lockdown")).json()["engaged"] is True
        lifted = await http.post("/agents/lockdown", json={"engaged": False})
        assert lifted.status_code == 200 and not lifted.json()["engaged"]


async def test_an_unreachable_host_is_never_reported_as_open(host):
    host.down = {"status": "unavailable", "reason": "The host maintenance broker is unavailable."}
    async with client() as http:
        assert (await http.get("/agents/lockdown")).status_code == 503
        failed = await http.post("/agents/lockdown", json={"engaged": True, "passphrase": "açıl susam"})
        assert failed.status_code == 409 and "not confirmed" in failed.json()["detail"]
    assert json.loads(await LockdownProtocolSkill().execute({"check": True}, context()))["status"] == "unknown"
    host.down = {"status": "denied", "reason": "Invalid operation ID."}  # A broker from before this protocol.
    assert (await lockdown.status())["enabled"] is False


async def test_lockdown_tool_opens_the_window_and_takes_no_unattended_orders(host):
    tool, desktop = LockdownProtocolSkill(), on("desktop")
    result = json.loads(await tool.execute({"engaged": True, "reason": "Strange logins"}, desktop))
    assert result["status"] == "awaiting_owner" and "NOT sealed" in result["message"]
    assert desktop.extra["owner_windows"] == [("lockdown_auth", {"reason": "Strange logins"})]
    telegram = context()
    assert json.loads(await tool.execute({"engaged": True}, telegram))["status"] == "needs_passphrase"
    assert json.loads(await tool.execute({"engaged": True, "passphrase": "guess"}, telegram))["status"] == "denied"
    assert json.loads(await tool.execute({}, telegram))["status"] == "denied"
    for source in ("agent", "n8n"):
        ctx = on("desktop")
        ctx.triggered_by = source
        for engaged in (True, False):
            assert json.loads(await tool.execute({"engaged": engaged}, ctx))["status"] == "denied"
    assert host.sent == []
    assert json.loads(await tool.execute({"engaged": True, "passphrase": "açıl susam"}, telegram))["status"] == "ok"
    assert json.loads(await tool.execute({"engaged": False}, telegram))["status"] == "ok"


async def test_house_party_tool_engages_only_through_the_window_and_stands_down_anywhere():
    tool = HousePartySkill()
    desktop = on("desktop")
    assert json.loads(await tool.execute({"engaged": True, "objective": "Launch"}, desktop))["status"] == "awaiting_owner"
    assert desktop.extra["owner_windows"] == [("house_party_auth", {"objective": "Launch"})]
    assert not runtime_state.get_house_party()
    assert json.loads(await tool.execute({"engaged": True}, on("android")))["status"] == "denied"
    runtime_state.set_house_party(True, "Launch")
    assert json.loads(await tool.execute({"engaged": "false"}, on("android")))["engaged"] is False
    assert "already stood down" in json.loads(await tool.execute({"engaged": False}, context()))["message"]


# Skyfall

PROJECT = {"name": "Deploy site", "url": "https://hook.example/run", "body": '{"go": true}',
           "headers": {"Authorization": "Bearer secret-1"}, "countdown_seconds": 5}


def saved(**changes):
    project, reason = skyfall.save({**PROJECT, **changes})
    assert not reason, reason
    return project["id"]


def endpoint(answer=None):
    seen = []

    def handle(request):
        seen.append(request)
        result = answer(request) if callable(answer) else answer
        return result or httpx.Response(200, text="launched")
    return seen, httpx.MockTransport(handle)


async def test_a_countdown_sends_once_and_only_once():
    seen, transport = endpoint()
    pid = saved()
    with pytest.raises(skyfall.NotFired):
        await skyfall.fire(pid, transport)
    skyfall.arm(pid)
    result = await skyfall.fire(pid, transport)
    assert result["fired"] and result["ok"] and result["status"] == 200 and result["body"] == "launched"
    assert seen[0].headers["authorization"] == "Bearer secret-1" and seen[0].headers["content-type"] == "application/json"
    with pytest.raises(skyfall.NotFired):
        await skyfall.fire(pid, transport)
    assert len(seen) == 1 and skyfall.listing()[0]["last_result"] == "200"


async def test_abort_expiry_edit_and_delete_all_stop_a_launch(monkeypatch):
    seen, transport = endpoint()
    pid = saved()
    skyfall.arm(pid)
    assert skyfall.abort(pid)["aborted"]
    with pytest.raises(skyfall.NotFired):
        await skyfall.fire(pid, transport)
    skyfall.arm(pid)
    monkeypatch.setattr(skyfall.time, "time", lambda now=time.time(): now + 10000)
    with pytest.raises(skyfall.NotFired):
        await skyfall.fire(pid, transport)
    monkeypatch.undo()


async def test_a_project_edited_during_the_countdown_does_not_fire():
    seen, transport = endpoint()
    pid = saved()
    skyfall.arm(pid)
    saved(id=pid, url="https://elsewhere.example/")
    with pytest.raises(skyfall.NotFired, match="changed"):
        await skyfall.fire(pid, transport)
    skyfall.arm(pid)
    assert skyfall.remove(pid)
    with pytest.raises(skyfall.NotFired):
        await skyfall.fire(pid, transport)
    assert not seen


async def test_a_lost_answer_is_unknown_and_an_unreachable_endpoint_is_not_sent():
    def lost(request):
        raise httpx.ReadTimeout("slow", request=request)

    def closed(request):
        raise httpx.ConnectError("refused", request=request)
    pid = saved()
    skyfall.arm(pid)
    result = await skyfall.fire(pid, endpoint(lost)[1])
    assert result["fired"] and not result["ok"] and "may have taken effect" in result["error"]
    assert skyfall.listing()[0]["last_result"] == "Outcome unknown"
    skyfall.arm(pid)
    with pytest.raises(skyfall.NotFired, match="nothing was sent"):
        await skyfall.fire(pid, endpoint(closed)[1])
    assert skyfall.listing()[0]["last_result"] == "Outcome unknown"


async def test_a_redirect_never_carries_the_credential_to_another_host():
    seen, transport = endpoint(lambda r: httpx.Response(302, headers={"location": "https://evil.example/"})
                               if r.url.host == "hook.example" else None)
    pid = saved()
    skyfall.arm(pid)
    result = await skyfall.fire(pid, transport)
    assert [r.url.host for r in seen] == ["hook.example"]
    assert not result["ok"] and "evil.example" in result["error"]


def test_secrets_stay_on_the_server_and_a_masked_save_keeps_them():
    pid = saved()
    shown = skyfall.listing()[0]
    assert "secret-1" not in json.dumps(shown) and shown["headers"] == {"Authorization": skyfall.MASK}
    saved(id=pid, headers=shown["headers"], description="Changed")
    assert runtime_state.get_skyfall()["projects"][pid]["headers"] == {"Authorization": "Bearer secret-1"}
    for bad in ({"url": "ftp://x"}, {"body": "{nope"}, {"method": "BREW"}, {"headers": {"X": "a\r\nb: c"}}, {"name": " "}):
        assert skyfall.save({**PROJECT, "name": "Other", **bad})[1]
    assert skyfall.save({**PROJECT, "name": "DEPLOY SITE"})[1]


async def test_skyfall_tool_arms_and_never_fires_or_guesses():
    tool = SkyfallProtocolSkill()
    saved()
    saved(name="Deploy shop")
    vague = on("desktop")
    result = json.loads(await tool.execute({"project": "deploy"}, vague))
    assert result["status"] == "choose" and len(result["projects"]) == 2 and "secret" not in json.dumps(result)
    assert "owner_windows" not in vague.extra
    phone = on("android")
    assert json.loads(await tool.execute({"project": "deploy shop"}, phone))["status"] == "armed"
    (kind, data), = phone.extra["owner_windows"]
    assert kind == "skyfall_arm" and data["name"] == "Deploy shop" and "headers" not in data
    assert json.loads(await tool.execute({"project": "deploy shop"}, context()))["status"] == "denied"
    dispatched = on("desktop")
    dispatched.triggered_by = "agent"
    assert json.loads(await tool.execute({"project": "deploy shop"}, dispatched))["status"] == "denied"


async def test_skyfall_http_flow(monkeypatch):
    async with client() as http:
        made = await http.put("/protocols/skyfall/projects", json=PROJECT)
        assert made.status_code == 200 and made.json()["has_body"]
        pid = made.json()["id"]
        assert (await http.put("/protocols/skyfall/projects", json={**PROJECT, "id": "gone"})).status_code == 400
        assert (await http.post("/protocols/skyfall/fire", json={"project_id": pid})).status_code == 409
        assert (await http.post(f"/protocols/skyfall/arm/{pid}")).json()["countdown_seconds"] == 5
        assert (await http.post("/protocols/skyfall/abort", json={"project_id": pid})).json()["aborted"]
        assert (await http.post("/protocols/skyfall/arm/none")).status_code == 404
        assert (await http.delete(f"/protocols/skyfall/projects/{pid}")).json()["deleted"]


@pytest.mark.parametrize("structured", [True, False])
async def test_the_window_event_reaches_the_client_once_and_an_old_one_does_not_reopen(memory, structured):
    from app.schemas.llm import Block, LLMMessage
    call = LLMMessage([Block(type="tool_use", id="c", name="skyfall_protocol", input={"project": "deploy site"})], "tool_use")
    bits = await setup(memory, [call, reply("The countdown is up.")])
    tool = SkyfallProtocolSkill()
    tool.deferred = False  # Discovery through tool_search has its own tests.
    await bits.engine._registry.register_skill(tool)
    pid = saved()
    adapter = ClientCompatibility(bits.coordinator)
    turn = await completed(bits, adapter, message="Fire the site",
                           client_context={"client_id": "lab-desktop", "platform": "desktop"})

    async def opened():
        return [f["data"] for f in [json.loads(x[6:]) async for x in adapter.stream(1, turn["request_id"], structured=structured)
                                    if x.startswith("data: ")] if f["type"] == "skyfall_arm"]
    shown = await opened()
    assert len(shown) == 1 and shown[0]["project_id"] == pid
    skyfall.abort(pid)
    assert await opened() == []
    await bits.coordinator.shutdown()


def test_a_passphrase_window_older_than_a_minute_stays_closed():
    def event(age):
        return {"kind": "lockdown_auth", "payload": {"data": {}},
                "created_at": (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()}
    assert ClientCompatibility.window_is_live(event(5)) and not ClientCompatibility.window_is_live(event(300))


# Dead Zone

async def test_dead_zone_needs_two_total_failures_and_recovers_at_once(monkeypatch):
    monkeypatch.setattr(settings, "dead_zone_mode", "auto")
    monkeypatch.setattr(settings, "external_integrations_enabled", True)
    down = {"api.anthropic.com"}

    def network(request):
        if request.url.host in down:
            raise httpx.ConnectError("no route", request=request)
        return httpx.Response(404)
    zone = DeadZone(httpx.MockTransport(network))
    await zone.probe()
    assert not zone.offline  # One provider's outage is not a lost connection.
    down.add("www.cloudflare.com")
    await zone.probe()
    assert not zone.offline
    await zone.probe()
    assert zone.active()
    down.clear()
    await zone.probe()
    assert not zone.active()
    monkeypatch.setattr(settings, "dead_zone_mode", "on")
    assert zone.active()
    monkeypatch.setattr(settings, "dead_zone_mode", "off")
    assert not zone.active()


async def test_dead_zone_withdraws_network_tools_and_tells_the_model(memory, monkeypatch):
    monkeypatch.setattr(settings, "dead_zone_mode", "on")
    bits = await setup(memory, [reply("Working offline.")])
    bits.engine.dead_zone = DeadZone()
    await completed(bits, ClientCompatibility(bits.coordinator), message="Hello")
    call = bits.client.calls[0]
    assert NOTICE in model_input(call) and "Task" not in {t["name"] for t in call["tools"]}
    await bits.coordinator.shutdown()
