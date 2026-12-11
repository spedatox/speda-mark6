import gzip
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx

from app.core.registry import CapabilityRegistry
from app.profiles.registry import ProfileRegistry
from app.services import lifeboat
from app.services.octavius import OctaviusProtocol
from app.skills.octavius import OctaviusProtocolSkill
from tests.conftest import context


class Token:
    def __init__(self, value="token"):
        self.value = value

    async def get(self):
        return self.value


class FakeDrive:
    """Just enough of Drive v3 for folder lookup, resumable upload, confirm, list and trash."""

    def __init__(self, existing=()):
        self.files = {f["id"]: f for f in existing}
        self.folder = "folder-1" if existing else None
        self.pending = {}
        self.uploaded = b""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url, method = request.url, request.method
        if url.path == "/drive/v3/files" and method == "GET":
            query = url.params["q"]
            if "mimeType" in query:
                return httpx.Response(200, json={"files": [{"id": self.folder}] if self.folder else []})
            live = [f for f in self.files.values() if not f.get("trashed")]
            live.sort(key=lambda f: f["createdTime"], reverse=True)
            return httpx.Response(200, json={"files": live})
        if url.path == "/drive/v3/files" and method == "POST":
            self.folder = "folder-1"
            return httpx.Response(200, json={"id": self.folder})
        if url.path == "/upload/drive/v3/files":
            self.pending = json.loads(request.content)
            return httpx.Response(200, headers={"location": "https://upload.example/session"})
        if url.host == "upload.example":
            self.uploaded += request.content
            file_id = f"file-{len(self.files) + 1}"
            self.files[file_id] = {"id": file_id, "name": self.pending["name"], "size": str(len(self.uploaded)),
                                   "createdTime": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                                   "appProperties": self.pending["appProperties"]}
            return httpx.Response(200, json={"id": file_id})
        if url.path.startswith("/drive/v3/files/") and method == "GET":
            return httpx.Response(200, json=self.files[url.path.rsplit("/", 1)[1]])
        if url.path.startswith("/drive/v3/files/") and method == "PATCH":
            self.files[url.path.rsplit("/", 1)[1]]["trashed"] = True
            return httpx.Response(200, json={})
        return httpx.Response(404)


def make_sqlite(tmp_path):
    path = tmp_path / "speda.db"
    with sqlite3.connect(path) as db:
        db.execute("create table messages (id integer primary key, body text)")
        db.execute("insert into messages (body) values ('remember me')")
    return path


async def test_backup_uploads_a_verified_snapshot_and_confirms_it_with_drive(tmp_path):
    drive = FakeDrive()
    protocol = OctaviusProtocol(Token(), httpx.MockTransport(drive), f"sqlite+aiosqlite:///{make_sqlite(tmp_path)}")
    result = await protocol.backup()
    assert result["ok"], result
    assert hashlib.sha256(drive.uploaded).hexdigest() == result["sha256"]
    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(drive.uploaded))
    with sqlite3.connect(restored) as db:
        assert db.execute("select body from messages").fetchone() == ("remember me",)
    status = await protocol.status()
    assert status["count"] == 1 and status["stale"] is False and status["latest"]["name"] == result["name"]


async def test_backup_names_the_google_stage_when_not_connected(tmp_path):
    protocol = OctaviusProtocol(Token(None), httpx.MockTransport(FakeDrive()),
                                f"sqlite+aiosqlite:///{make_sqlite(tmp_path)}")
    result = await protocol.backup()
    assert result == {"ok": False, "stage": "google", "error": result["error"]}


async def test_backup_refuses_a_corrupt_database_as_an_integrity_or_snapshot_failure(tmp_path):
    path = tmp_path / "broken.db"
    path.write_bytes(b"not a database at all" * 100)
    result = await OctaviusProtocol(Token(), httpx.MockTransport(FakeDrive()), f"sqlite:///{path}").backup()
    assert not result["ok"] and result["stage"] in {"snapshot", "integrity"}


async def test_status_reports_stale_when_the_newest_copy_is_old_or_missing(tmp_path):
    url = f"sqlite:///{tmp_path / 'x.db'}"
    empty = await OctaviusProtocol(Token(), httpx.MockTransport(FakeDrive()), url).status()
    assert empty["stale"] and empty["count"] == 0
    old = (datetime.now(timezone.utc) - timedelta(hours=72)).isoformat().replace("+00:00", "Z")
    drive = FakeDrive([{"id": "a", "name": "octavius-sqlite-old.db.gz", "size": "10", "createdTime": old}])
    status = await OctaviusProtocol(Token(), httpx.MockTransport(drive), url).status()
    assert status["stale"] and status["age_hours"] >= 71


def test_lifeboat_levels_follow_the_worst_resource(tmp_path, monkeypatch):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal: 8000000 kB\nMemFree: 100000 kB\nMemAvailable: 160000 kB\n"
                       "SwapTotal: 0 kB\nSwapFree: 0 kB\n")
    result = lifeboat.scan(tmp_path, meminfo)
    assert result["status"] == "ok"
    assert result["by_resource"]["memory"] == "critical" and result["level"] == "critical"
    assert "Disk reclamation will not help" in result["recommendation"] or "disk" in result["pressed"]
    meminfo.write_text("MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\n")
    assert lifeboat.scan(tmp_path, meminfo)["by_resource"]["memory"] == "healthy"


def test_lifeboat_reports_unknown_rather_than_healthy_when_nothing_reads(tmp_path):
    result = lifeboat.scan(tmp_path / "missing", tmp_path / "missing-meminfo")
    assert result["status"] == "error" and result["level"] == "unknown"


class Admissions:
    def __init__(self):
        self.started = []

    async def start(self, owner, agent, body):
        self.started.append((owner, agent, body))
        return {"accepted": True}


class Night:
    def __init__(self, result):
        self.result = result

    async def backup(self, reason="manual"):
        assert reason == "schedule"
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def test_a_verified_nightly_backup_says_nothing():
    from app.services.octavius import nightly
    admissions = Admissions()
    done = await nightly(Night({"ok": True, "name": "octavius-postgres-x.dump.gz", "mb": 12.0, "retired": 1}), admissions)
    assert done["ok"] is True and admissions.started == []


async def test_a_failed_nightly_backup_goes_to_orion_once_per_night():
    from app.services.octavius import nightly
    admissions = Admissions()
    done = await nightly(Night({"ok": False, "stage": "google", "error": "No Google connection with Drive access."}),
                         admissions)
    assert done == {"ok": False, "stage": "google", "reported": True}
    (owner, agent, body), = admissions.started
    assert (owner, agent, body.output_mode) == (1, "orion", "push")
    assert body.payload["failed_stage"] == "google" and "octavius_protocol" in body.payload["instruction"]
    assert body.idempotency_key.startswith("octavius-failure-")
    crashed = await nightly(Night(OSError("disk full")), Admissions())
    assert crashed["stage"] == "unexpected" and crashed["reported"] is True


async def test_octavius_tool_belongs_to_orion_only():
    registry = CapabilityRegistry()
    await registry.register_skill(OctaviusProtocolSkill())
    orion = context(agent_id="orion")
    orion.allowed_tools = ProfileRegistry().require("orion").tools
    assert "octavius_protocol" in {tool["name"] for tool in registry.list_tools(orion)}
    optimus = context(agent_id="optimus")
    optimus.allowed_tools = ProfileRegistry().require("optimus").tools
    assert "octavius_protocol" not in {tool["name"] for tool in registry.list_tools(optimus)}
    assert len(OctaviusProtocolSkill.description.split(". ")) >= 4


# ── Doormat ──────────────────────────────────────────────────────────────────

import pytest

from app.config import settings
from app.services.config_store import ConfigStore
from app.services.doormat import DoormatProtocol, Refusal
from app.skills.doormat import DoormatProtocolSkill


def doormat(tmp_path, monkeypatch, serving=True, resolves=True):
    monkeypatch.setattr(settings, "google_oauth_redirect", "https://old.example.com/oauth/google/callback")
    monkeypatch.setattr(settings, "notion_oauth_redirect", "https://old.example.com/oauth/notion/callback")
    monkeypatch.setattr(settings, "telegram_bot_tokens", json.dumps({"speda": "T1", "orion": "T2"}))
    monkeypatch.setattr(settings, "telegram_webhook_secret", "s3cret")
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/health/live":
            return httpx.Response(200 if serving else 502)
        if request.url.path.endswith("/getWebhookInfo"):
            return httpx.Response(200, json={"ok": True, "result": {"allowed_updates": ["message"]}})
        if request.url.path.endswith("/setWebhook"):
            return httpx.Response(200, json={"ok": True, "result": True})
        return httpx.Response(404)

    async def resolver(name):
        return {"203.0.113.7"} if resolves or name == "old.example.com" else set()

    store = ConfigStore(tmp_path / "configuration.json")
    protocol = DoormatProtocol(tmp_path / "doormat.json", httpx.MockTransport(handler), resolver, store)
    return protocol, store, calls


async def test_doormat_refuses_a_domain_that_does_not_point_here(tmp_path, monkeypatch):
    protocol, _, _ = doormat(tmp_path, monkeypatch, resolves=False)
    with pytest.raises(Refusal, match="A record"):
        await protocol.stage("new.example.org")
    with pytest.raises(Refusal, match="valid hostname"):
        await protocol.stage("not a domain; rm -rf /")
    assert (await protocol.status())["phase"] == ""


async def test_doormat_runs_stage_cutover_retire_in_order(tmp_path, monkeypatch):
    protocol, store, calls = doormat(tmp_path, monkeypatch)
    with pytest.raises(Refusal):
        await protocol.cutover()
    staged = await protocol.stage("New.Example.org")
    assert staged["target"] == "new.example.org" and "new.example.org {" in staged["host_steps"][0]
    assert any(item["value"] == "https://new.example.org/oauth/google/callback" for item in staged["checklist"])
    with pytest.raises(Refusal, match="already in phase"):
        await protocol.stage("other.example.org")

    cut = await protocol.cutover()
    assert store.read()["values"]["google_oauth_redirect"] == "https://new.example.org/oauth/google/callback"
    sets = [json.loads(c.content) for c in calls if c.url.path.endswith("/setWebhook")]
    assert {s["url"] for s in sets} == {"https://new.example.org/telegram/webhook/speda",
                                        "https://new.example.org/telegram/webhook/orion"}
    assert all(s["secret_token"] == "s3cret" and s["allowed_updates"] == ["message"] for s in sets)
    assert cut["phase"] == "cutover" and (await protocol.status())["restart_pending"] is True

    with pytest.raises(Refusal, match="not restarted"):
        await protocol.retire()
    monkeypatch.setattr(settings, "google_oauth_redirect", "https://new.example.org/oauth/google/callback")
    retired = await protocol.retire()
    assert "DOMAIN=new.example.org" in " ".join(retired["host_steps"]) and "caddy validate" in retired["host_steps"][0]
    status = await protocol.status()
    assert status["phase"] == "" and protocol.load()["history"][-1]["to"] == "new.example.org"


async def test_doormat_abort_after_cutover_restores_the_old_door(tmp_path, monkeypatch):
    protocol, store, calls = doormat(tmp_path, monkeypatch)
    await protocol.stage("new.example.org")
    await protocol.cutover()
    result = await protocol.abort()
    assert store.read()["values"]["notion_oauth_redirect"] == "https://old.example.com/oauth/notion/callback"
    assert json.loads([c for c in calls if c.url.path.endswith("/setWebhook")][-1].content)["url"].startswith(
        "https://old.example.com/")
    assert result["aborted"] == "cutover" and (await protocol.status())["phase"] == ""


async def test_doormat_moves_every_redirect_on_the_old_domain_and_no_other(tmp_path, monkeypatch):
    protocol, store, _ = doormat(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "microsoft_oauth_redirect", "https://old.example.com/oauth/microsoft/callback")
    staged = await protocol.stage("new.example.org")
    assert {item["provider"] for item in staged["checklist"]} >= {"Google", "Notion", "Microsoft"}
    await protocol.cutover()
    values = store.read()["values"]
    assert values["microsoft_oauth_redirect"] == "https://new.example.org/oauth/microsoft/callback"
    assert values["notion_oauth_redirect"] == "https://new.example.org/oauth/notion/callback"
    await protocol.abort()
    assert store.read()["values"]["microsoft_oauth_redirect"] == "https://old.example.com/oauth/microsoft/callback"


async def test_doormat_leaves_an_unconfigured_provider_alone(tmp_path, monkeypatch):
    protocol, store, _ = doormat(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "microsoft_oauth_redirect", "http://localhost:8000/oauth/microsoft/callback")
    staged = await protocol.stage("new.example.org")
    assert "Microsoft" not in {item["provider"] for item in staged["checklist"]}
    await protocol.cutover()
    assert "microsoft_oauth_redirect" not in store.read()["values"]


async def test_doormat_tool_is_orion_only_and_needs_the_owner_present():
    registry = CapabilityRegistry()
    await registry.register_skill(DoormatProtocolSkill())
    orion = context(agent_id="orion")
    orion.allowed_tools = ProfileRegistry().require("orion").tools
    assert "doormat_protocol" in {tool["name"] for tool in registry.list_tools(orion)}
    n8n = context(agent_id="orion")
    n8n.triggered_by = "n8n"
    denied = json.loads(await DoormatProtocolSkill().execute({"action": "stage", "domain": "x.example.org"}, n8n))
    assert denied["status"] == "denied"


def test_every_persona_prompt_names_the_protocols_and_the_guide_exists():
    from pathlib import Path
    profiles = ProfileRegistry()
    for agent in ("speda", "orion", "optimus"):
        prompt = profiles.build(profiles.require(agent).snapshot(), {})
        assert "read_skill('protocols')" in prompt and "Octavius" in prompt and "Doormat" in prompt
    guide = Path("app/skills/skill_docs/protocols/SKILL.md").read_text(encoding="utf-8")
    assert all(name in guide for name in ("Octavius", "Lifeboat", "Doormat", "Lockdown", "Skyfall"))
