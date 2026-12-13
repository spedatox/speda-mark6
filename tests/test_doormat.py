"""Doormat: domain moves, the Spare Key, identity-proven serving and the registration watch."""
import json
import shlex
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import settings
from app.core.registry import CapabilityRegistry
from app.profiles.registry import ProfileRegistry
from app.services import doormat as doormat_module
from app.services.config_store import ConfigStore
from app.services.doormat import PEER_AWK, DoormatProtocol, Refusal, spare_suffix
from app.skills.doormat import DoormatProtocolSkill
from tests.conftest import context

ME = "instance-under-test"
IP = "93.184.216.34"  # public, as the Spare Key requires
OLD = "speda.old.example.com"
SPARE = f"speda.{IP.replace('.', '-')}.sslip.io"


class World:
    """DNS, the hostnames that reach this process, Telegram and RDAP, all in memory."""

    def __init__(self):
        self.dns = {OLD: {IP}, "new.example.org": {IP}, SPARE: {IP}}
        self.ours = {OLD, "new.example.org", SPARE}   # answer /health/live with this instance's id
        self.parked = set()                           # answer 200 without it
        self.hooks = {"speda": f"https://{OLD}/telegram/webhook/speda",
                      "orion": f"https://{OLD}/telegram/webhook/orion"}
        self.tokens = {"T1": "speda", "T2": "orion"}
        self.refuse_set = set()
        self.sets = []
        self.rdap = {"old.example.com": {"status": ["active"], "events": [
            {"eventAction": "expiration", "eventDate": (datetime.now(timezone.utc) + timedelta(days=200)).isoformat()}]}}
        self.rdap_calls = 0

    async def resolve(self, name):
        return set(self.dns.get(name, set()))

    def __call__(self, request):
        host, path = request.url.host, request.url.path
        if host == "api.telegram.org":
            agent = self.tokens[path.split("/")[1][3:]]
            if path.endswith("/getWebhookInfo"):
                return httpx.Response(200, json={"ok": True, "result": {
                    "url": self.hooks[agent], "allowed_updates": ["message"], "pending_update_count": 0}})
            body = json.loads(request.content)
            self.sets.append((agent, body))
            if agent in self.refuse_set:
                return httpx.Response(200, json={"ok": False})
            self.hooks[agent] = body["url"]
            return httpx.Response(200, json={"ok": True, "result": True})
        if host == "rdap.org":
            self.rdap_calls += 1
            name = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json=self.rdap[name]) if name in self.rdap else httpx.Response(404)
        if path == "/health/live":
            if host in self.ours:
                return httpx.Response(200, json={"status": "ok", "instance_id": ME})
            if host in self.parked:
                return httpx.Response(200, text="<html>This domain is for sale</html>")
        if host in self.ours or host.endswith(".new.example.org") or host.endswith(".old.example.com"):
            return httpx.Response(200)
        raise httpx.ConnectError("no route", request=request)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "google_oauth_redirect", f"https://{OLD}/oauth/google/callback")
    monkeypatch.setattr(settings, "notion_oauth_redirect", f"https://{OLD}/oauth/notion/callback")
    monkeypatch.setattr(settings, "microsoft_oauth_redirect", "http://localhost:8000/oauth/microsoft/callback")
    monkeypatch.setattr(settings, "telegram_bot_tokens", json.dumps({"speda": "T1", "orion": "T2"}))
    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    w = World()
    w.store = ConfigStore(tmp_path / "configuration.json")
    w.protocol = DoormatProtocol(tmp_path / "doormat.json", httpx.MockTransport(w), w.resolve, w.store, ME)
    return w


def restarted_on(monkeypatch, domain):
    monkeypatch.setattr(settings, "google_oauth_redirect", f"https://{domain}/oauth/google/callback")
    monkeypatch.setattr(settings, "notion_oauth_redirect", f"https://{domain}/oauth/notion/callback")


# ── move ─────────────────────────────────────────────────────────────────────

async def test_stage_refuses_bad_names_and_a_domain_that_does_not_point_here(world):
    with pytest.raises(Refusal, match="valid hostname"):
        await world.protocol.stage("not a domain; rm -rf /")
    with pytest.raises(Refusal, match="single labels"):
        await world.protocol.stage("new.example.org", peers=["hisar; reboot"])
    world.dns["new.example.org"] = {"198.51.100.9"}
    with pytest.raises(Refusal, match=f"A record.*{IP}"):
        await world.protocol.stage("new.example.org")
    assert (await world.protocol.status())["phase"] == ""


async def test_a_move_runs_stage_cutover_retire_in_order_with_its_peers(world, monkeypatch):
    p = world.protocol
    with pytest.raises(Refusal):
        await p.cutover()
    staged = await p.stage("New.Example.org", peers=["hisar", "n8n"], peer_base="new.example.org")
    assert staged["target"] == "new.example.org"
    steps = "\n".join(staged["host_steps"])
    assert "new.example.org {" in steps and "old='.old.example.com'" in steps and "new='.new.example.org'" in steps
    assert "caddy validate" in steps and "rm -f /opt/speda/caddy-sites/doormat.caddy" in steps
    values = {item["value"] for item in staged["checklist"]}
    assert "https://new.example.org/oauth/google/callback" in values
    assert "https://hisar.new.example.org/drive/oauth/callback" in values
    with pytest.raises(Refusal, match="already in phase"):
        await p.stage("other.example.org")

    status = await p.status()
    assert status["target_probe"]["serving"] and {x["host"] for x in status["peers"]} == {
        "hisar.new.example.org", "n8n.new.example.org"}

    cut = await p.cutover()
    assert world.store.read()["values"]["google_oauth_redirect"] == "https://new.example.org/oauth/google/callback"
    assert "microsoft_oauth_redirect" not in world.store.read()["values"]
    assert set(world.hooks.values()) == {"https://new.example.org/telegram/webhook/speda",
                                         "https://new.example.org/telegram/webhook/orion"}
    assert all(body["secret_token"] == "s3cret" and body["allowed_updates"] == ["message"] for _, body in world.sets)
    assert cut["phase"] == "cutover" and (await p.status())["restart_pending"] is True
    with pytest.raises(Refusal, match="not restarted"):
        await p.retire()

    restarted_on(monkeypatch, "new.example.org")
    retired = await p.retire()
    steps = "\n".join(retired["host_steps"])
    assert "caddy validate" in retired["host_steps"][0] and "DOMAIN=new.example.org" in steps
    assert "N8N_DOMAIN=" in steps and "hisar-mk1/.env" in steps and "/root/doormat-retired" in steps
    assert any("force-recreate n8n" in s for s in retired["peer_steps"])
    status = await p.status()
    assert status["phase"] == "" and p.load()["history"][-1]["to"] == "new.example.org"


async def test_a_parking_page_that_answers_200_is_not_serving(world):
    await world.protocol.stage("new.example.org")
    world.ours.discard("new.example.org")
    world.parked.add("new.example.org")
    with pytest.raises(Refusal, match="another server answers"):
        await world.protocol.cutover()
    assert (await world.protocol.status())["target_serving"] is False


async def test_abort_after_cutover_restores_each_webhook_exactly(world):
    world.hooks["orion"] = f"https://{SPARE}/telegram/webhook/orion"   # one bot was elsewhere before the move
    await world.protocol.stage("new.example.org")
    await world.protocol.cutover()
    result = await world.protocol.abort()
    assert world.store.read()["values"]["notion_oauth_redirect"] == f"https://{OLD}/oauth/notion/callback"
    assert world.hooks == {"speda": f"https://{OLD}/telegram/webhook/speda",
                           "orion": f"https://{SPARE}/telegram/webhook/orion"}
    assert result["aborted"] == "cutover" and "doormat-peers.caddy" in result["host_steps"][0]
    assert (await world.protocol.status())["phase"] == ""


async def test_cutover_reports_a_bot_that_did_not_repoint(world):
    world.refuse_set.add("orion")
    await world.protocol.stage("new.example.org")
    cut = await world.protocol.cutover()
    assert {w["agent"]: w["ok"] for w in cut["telegram_webhooks"]} == {"speda": True, "orion": False}
    assert "orion" in world.protocol.load()["detail"]


# ── lost domain and the Spare Key ────────────────────────────────────────────

def lose_the_domain(world):
    world.dns[OLD] = {"91.195.240.94"}
    world.ours.discard(OLD)
    world.parked.add(OLD)


async def test_a_lost_domain_is_critical_and_staging_asks_for_the_spare_key(world):
    lose_the_domain(world)
    status = await world.protocol.status()
    assert status["level"] == "critical" and "does not reach this server" in status["reasons"][0]
    assert "91.195.240.94" in status["reasons"][0]
    with pytest.raises(Refusal, match="Spare Key"):
        await world.protocol.stage("new.example.org")


async def test_the_spare_key_carries_telegram_through_a_lost_domain_and_back(world):
    p = world.protocol
    lose_the_domain(world)
    for bad, why in (("not-an-ip", "not an IP"), ("10.0.0.5", "not a public")):
        with pytest.raises(Refusal, match=why):
            await p.spare_key_open(bad)
    with pytest.raises(Refusal, match="not open"):
        await p.spare_key_use()

    opened = await p.spare_key_open(IP)
    assert opened["spare_key"]["host"] == SPARE
    steps = "\n".join(opened["host_steps"])
    assert f"{SPARE} {{" in steps and f"new='.{spare_suffix(IP)}'" in steps and "caddy validate" in steps
    with pytest.raises(Refusal, match="already open"):
        await p.spare_key_open("93.184.216.35")

    world.ours.discard(SPARE)
    with pytest.raises(Refusal, match="does not reach"):
        await p.spare_key_use()
    world.ours.add(SPARE)
    used = await p.spare_key_use()
    assert used["ok"] and set(world.hooks.values()) == {f"https://{SPARE}/telegram/webhook/speda",
                                                        f"https://{SPARE}/telegram/webhook/orion"}
    assert (await p.status())["spare_key"]["serving"] is True

    with pytest.raises(Refusal, match="dead address"):
        await p.spare_key_return()
    world.dns[OLD] = {IP}
    world.parked.discard(OLD)
    world.ours.add(OLD)
    world.hooks["orion"] = "https://elsewhere.example.net/telegram/webhook/orion"   # moved by hand meanwhile
    returned = await p.spare_key_return()
    assert world.hooks == {"speda": f"https://{OLD}/telegram/webhook/speda",
                           "orion": "https://elsewhere.example.net/telegram/webhook/orion"}
    assert "doormat-spare.caddy" in returned["host_steps"][0] and p.load()["spare"] is None


async def test_the_spare_key_proves_the_address_for_a_move_off_a_lost_domain(world, monkeypatch):
    p = world.protocol
    lose_the_domain(world)
    await p.spare_key_open(IP)
    await p.spare_key_use()
    await p.stage("new.example.org")
    await p.cutover()
    assert set(world.hooks.values()) == {"https://new.example.org/telegram/webhook/speda",
                                         "https://new.example.org/telegram/webhook/orion"}
    restarted_on(monkeypatch, "new.example.org")
    retired = await p.retire()
    assert "doormat-spare.caddy" in retired["host_steps"][-3] and p.load()["spare"] is None


# ── registration watch ───────────────────────────────────────────────────────

async def test_registration_is_read_from_rdap_and_cached(world):
    first = await world.protocol.registration(OLD)
    assert first["known"] and first["domain"] == "old.example.com" and 198 <= first["days_left"] <= 200
    calls = world.rdap_calls   # example.com is tried first and 404s, then old.example.com
    await world.protocol.registration(OLD)
    assert world.rdap_calls == calls
    assert (await world.protocol.status())["level"] == "healthy"


async def test_scan_rises_for_expiry_and_registry_holds_and_says_when_it_changed(world):
    assert (await world.protocol.scan())["level"] == "healthy"
    world.rdap["old.example.com"]["events"][0]["eventDate"] = (
        datetime.now(timezone.utc) + timedelta(days=12)).isoformat()
    state = world.protocol.load()
    state.pop("rdap")
    world.protocol.save(state)
    scan = await world.protocol.scan()
    assert scan["level"] == "watch" and scan["changed"] and "expires in 1" in scan["reasons"][0]
    world.rdap["old.example.com"]["status"] = ["redemption period"]
    state = world.protocol.load()
    state.pop("rdap")
    world.protocol.save(state)
    scan = await world.protocol.scan()
    assert scan["level"] == "critical" and scan["previous"] == "watch"
    assert not (await world.protocol.scan())["changed"]


# ── the shell the host steps run ─────────────────────────────────────────────

AWK = shutil.which("awk")
SED = shutil.which("sed")
SITES = """# hand-written peers
hisar.old.example.com {
	reverse_proxy hisar:8600

	request_body {
		max_size 2GB
	}
}
other.unrelated.net {
	reverse_proxy other:1
}
n8n.old.example.com {
	reverse_proxy n8n:5678
}
"""


@pytest.mark.skipif(AWK is None, reason="awk is not installed")
def test_peer_sites_are_copied_onto_the_new_base_and_nothing_else(tmp_path):
    site = tmp_path / "peers.caddy"
    site.write_text(SITES, encoding="utf-8")
    out = subprocess.run([AWK, "-v", "old=.old.example.com", "-v", "new=.new.example.org", PEER_AWK, str(site)],
                         capture_output=True, text=True, check=True).stdout
    assert out == ("hisar.new.example.org {\n\treverse_proxy hisar:8600\n\n\trequest_body {\n\t\tmax_size 2GB\n\t}\n}\n"
                   "n8n.new.example.org {\n\treverse_proxy n8n:5678\n}\n")


@pytest.mark.skipif(SED is None, reason="sed is not installed")
async def test_retire_renames_peer_sites_in_place(world, monkeypatch, tmp_path):
    await world.protocol.stage("new.example.org", peers=["hisar"])
    await world.protocol.cutover()
    restarted_on(monkeypatch, "new.example.org")
    retired = await world.protocol.retire()
    rename = next(s for s in retired["host_steps"] if s.startswith("for f in /opt/speda/caddy-sites"))
    sed_command = shlex.split(rename.split(";; *) ", 1)[1].split(' "$f"', 1)[0])
    assert sed_command[0] == "sed"
    site = tmp_path / "peers.caddy"
    site.write_text(SITES, encoding="utf-8")
    subprocess.run([SED, *sed_command[1:], str(site)], check=True)
    text = site.read_text(encoding="utf-8")
    # No peer_base given: the peers' base is the new hostname minus its first label.
    assert "hisar.example.org {" in text and "n8n.example.org {" in text
    assert "other.unrelated.net {" in text and "old.example.com" not in text


# ── the tool ─────────────────────────────────────────────────────────────────

async def test_tool_is_orion_only_and_needs_the_owner_present():
    registry = CapabilityRegistry()
    await registry.register_skill(DoormatProtocolSkill())
    orion = context(agent_id="orion")
    orion.allowed_tools = ProfileRegistry().require("orion").tools
    assert "doormat_protocol" in {tool["name"] for tool in registry.list_tools(orion)}
    n8n = context(agent_id="orion")
    n8n.triggered_by = "n8n"
    for args in ({"action": "stage", "domain": "x.example.org"}, {"action": "spare_key_open", "address": IP}):
        assert json.loads(await DoormatProtocolSkill().execute(args, n8n))["status"] == "denied"
    unknown = json.loads(await DoormatProtocolSkill().execute({"action": "rm"}, orion))
    assert unknown["ok"] is False


def test_health_live_carries_this_process_identity():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.instance import INSTANCE_ID
    from app.routers.health import router
    app = FastAPI()
    app.include_router(router)
    app.state.backend_instance_id = INSTANCE_ID
    assert TestClient(app).get("/health/live").json() == {"status": "ok", "instance_id": INSTANCE_ID}
    assert doormat_module.DoormatProtocol().instance_id == INSTANCE_ID
