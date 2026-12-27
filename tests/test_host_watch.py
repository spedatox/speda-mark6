"""Octavius restore from the app side, and the watches that decide when Orion wakes the owner."""
import gzip
import hashlib
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.services import host_watch, octavius_restore
from app.services.coordination_budget import CoordinationError
from app.services.host_watch import HostWatch, edge
from app.services.octavius_restore import OctaviusRestore
from app.skills.lifeboat import LifeboatProtocolSkill
from tests.conftest import context

JOB = "a" * 32
DUMP = b"PGDMP a real looking dump" * 100


class Protocol:
    engine = "postgres"
    url = SimpleNamespace(database="speda")

    def __init__(self, packed, sha=None, name="octavius-postgres-1.dump.gz"):
        self.packed, self.name = packed, name
        self.sha = hashlib.sha256(packed).hexdigest() if sha is None else sha

    async def backups(self):
        return [{"id": "f1", "name": self.name, "sha256": self.sha, "bytes": len(self.packed)}]

    async def _token(self):
        return "t"

    def _client(self):
        async def body():
            yield self.packed
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body())))


@pytest.fixture
def broker(monkeypatch):
    sent = []

    async def ask(request):
        sent.append(request)
        return dict(ask.reply)
    ask.sent, ask.reply = sent, {"status": "started"}
    monkeypatch.setattr(octavius_restore, "broker_request", ask)

    async def listing(*args, **_):
        return "; TABLE DATA public messages"
    monkeypatch.setattr(octavius_restore, "_run", listing)
    monkeypatch.setattr(octavius_restore.shutil, "disk_usage", lambda _: SimpleNamespace(free=10 ** 12))
    return ask


async def finish(restore):
    for task in list(restore.live.values()):
        await task


async def test_restore_verifies_then_hands_the_exact_file_to_the_host_and_follows_it(tmp_path, broker):
    restore = OctaviusRestore(Protocol(gzip.compress(DUMP)), tmp_path)
    assert (await restore.status())["phase"] == "idle"
    assert (await restore.start("f1", JOB))["phase"] == "preparing"
    await finish(restore)
    request, = broker.sent
    assert request == {"action": "octavius_restore", "operation_id": JOB, "database": "speda",
                       "path": str(tmp_path / JOB / "restore.dump"), "sha256": hashlib.sha256(DUMP).hexdigest()}
    assert (tmp_path / JOB / "restore.dump").read_bytes() == DUMP and not (tmp_path / JOB / "backup.gz").exists()
    after_restart = OctaviusRestore(Protocol(b""), tmp_path)  # The restore restarts the app; the job survives it.
    broker.reply = {"status": "running", "phase": "installing"}
    assert (await after_restart.status(JOB))["phase"] == "installing"
    broker.reply = {"status": "unavailable", "reason": "The host maintenance broker is unavailable."}
    assert (await after_restart.status(JOB))["phase"] == "installing"
    broker.reply = {"status": "ok", "phase": "complete", "rollback_path": "speda_before_aaaa"}
    done = await after_restart.status()
    assert done["ok"] and done["phase"] == "complete" and done["rollback_path"] == "speda_before_aaaa"
    asked = len(broker.sent)
    assert (await after_restart.start("f1", JOB))["phase"] == "complete" and len(broker.sent) == asked


@pytest.mark.parametrize("protocol,reason", [
    (Protocol(gzip.compress(DUMP), sha="0" * 64), "does not match"),
    (Protocol(gzip.compress(DUMP), sha=""), "no recorded hash"),
    (Protocol(b"not gzip"), "could not be prepared"),
    (Protocol(gzip.compress(DUMP), name="octavius-sqlite-1.db.gz"), "not a PostgreSQL"),
])
async def test_a_bad_backup_never_reaches_the_host(tmp_path, broker, protocol, reason):
    restore = OctaviusRestore(protocol, tmp_path)
    await restore.start("f1", JOB)
    await finish(restore)
    state = await restore.status()
    assert state["phase"] == "failed" and reason in state["error"] and "Nothing was changed" in state["error"]
    assert not broker.sent and not (tmp_path / JOB / "restore.dump").exists()


async def test_restore_failures_and_lost_outcomes_are_told_apart(tmp_path, broker):
    restore = OctaviusRestore(Protocol(gzip.compress(DUMP)), tmp_path)
    broker.reply = {"status": "failed", "phase": "failed", "reason": "Unhealthy.", "rolled_back": True}
    await restore.start("f1", JOB)
    await finish(restore)
    state = await restore.status()
    assert state["rolled_back"] and state["error"] == "Unhealthy."
    broker.reply = {"status": "unknown", "reason": "Broker restarted without a terminal receipt."}
    await restore.start("f1", "b" * 32)
    await finish(restore)
    assert (await restore.status("b" * 32))["phase"] == "recovery_required"
    assert "checked on the server" in (await restore.start("f1", "c" * 32))["error"]


async def test_an_app_restart_while_preparing_changes_nothing(tmp_path, broker):
    first = OctaviusRestore(Protocol(b""), tmp_path)
    first._save({**octavius_restore.IDLE, "job_id": JOB, "phase": "preparing", "created": 1})
    state = await OctaviusRestore(Protocol(b""), tmp_path).status()
    assert state["phase"] == "failed" and "Nothing was changed" in state["error"] and not broker.sent
    local = Protocol(b"")
    local.engine = "sqlite"
    assert "SQLite" in (await OctaviusRestore(local, tmp_path / "x").start("f1", JOB))["error"]


# Watches

def test_only_a_change_or_a_day_of_trouble_is_news():
    now = time.time()
    assert edge({}, "healthy", now) == "" and edge({}, "critical", now) == "critical" and edge({}, "watch", now) == "worse"
    assert edge({"level": "critical"}, "watch", now) == "improved" and edge({"level": "watch"}, "healthy", now) == "recovered"
    assert edge({"level": "watch", "told_at": now - 60}, "watch", now) == ""
    assert edge({"level": "watch", "told_at": now - 90000}, "watch", now) == "reminder"


class Admissions:
    def __init__(self):
        self.sent, self.down = [], False

    async def start(self, owner, agent, body):
        if self.down:
            raise CoordinationError("budget_paused", "Paused")
        self.sent.append((agent, body))


def reading(level, disk=None):
    return {"level": level, "by_resource": {"disk": disk or level, "inodes": "healthy"}, "summary": level}


@pytest.fixture
def watch(tmp_path, monkeypatch):
    monkeypatch.setattr(host_watch, "CONFIRM_SECONDS", 0)
    monkeypatch.setattr(settings, "lifeboat_auto_reclaim", True)
    cleared = []

    async def clear(request, identity, **_):
        cleared.append(request)
        return {"status": "ok", "freed_gb": 12}
    monkeypatch.setattr(host_watch, "completed_operation", clear)
    result = HostWatch(Admissions(), tmp_path / "watch.json")
    result.cleared = cleared

    def see(*levels):
        queue = list(levels)

        async def read():
            return reading(queue.pop(0) if len(queue) > 1 else queue[0])
        monkeypatch.setattr("app.services.lifeboat.read", read)
        monkeypatch.setattr("app.services.lifeboat.scan", lambda: reading("watch"))
    result.see = see
    return result


async def test_a_critical_disk_is_cleared_first_and_reported_once(watch):
    watch.see("critical")
    assert (await watch.lifeboat())["reported"]
    (agent, body), = watch.admissions.sent
    assert agent == "orion" and watch.cleared == [{"action": "reclaim", "autonomous": True}]
    assert body.payload["reclaimed"]["freed_gb"] == 12 and body.payload["after"]["level"] == "watch"
    assert not (await watch.lifeboat())["reported"] and len(watch.cleared) == 1
    watch.see("healthy")
    await watch.lifeboat()
    assert watch.admissions.sent[-1][1].payload["reason"] == "recovered" and len(watch.cleared) == 1


async def test_a_blip_is_ignored_and_pressure_alone_clears_nothing(watch):
    watch.see("critical", "healthy")
    assert not (await watch.lifeboat())["reported"] and not watch.cleared
    watch.see("watch")
    assert (await watch.lifeboat())["reported"] and not watch.cleared


async def test_a_failed_handover_is_retried_with_the_same_identity(watch):
    watch.see("critical")
    watch.admissions.down = True
    assert not (await watch.lifeboat())["reported"]
    key = json.loads(watch.path.read_text())["lifeboat"]["pending"]["key"]
    watch.admissions.down = False
    await watch.lifeboat()
    assert [b.idempotency_key for _, b in watch.admissions.sent] == [key] and len(watch.cleared) == 1


@pytest.fixture
def shortage(watch, monkeypatch):
    def set_to(used, removed=()):
        async def clear():
            shortage.cleared += 1
            return {"status": "ok", "removed": [{"image": name} for name in removed], "ask": []}
        monkeypatch.setattr("app.services.server_images.clear_obsolete", clear)
        monkeypatch.setattr("app.services.lifeboat.scan", lambda: {"readings": {"disk_pct": used}})
    shortage = SimpleNamespace(watch=watch, set=set_to, cleared=0)
    return shortage


async def test_orion_clears_what_spark_could_not_and_reports_it_as_his_work(shortage):
    watch = shortage.watch
    shortage.set(40, ["old:1"])
    assert await watch.storage(45, 50, ["removed 1 old deploy folders"]) == {"handled": True, "removed": 1}
    (agent, body), = watch.admissions.sent
    assert agent == "orion" and body.output_mode == "push" and body.payload["level"] == "healthy"
    assert body.payload["cleared"]["removed"] == [{"image": "old:1"}] and "Ask for nothing" in body.payload["instruction"]
    shortage.set(40)
    assert (await watch.storage(45, 50, []))["handled"] and len(watch.admissions.sent) == 1


async def test_a_lasting_shortage_is_one_message_a_day(shortage):
    watch = shortage.watch
    shortage.set(60)
    for _ in range(3):
        assert (await watch.storage(40, 50, []))["handled"]
    assert len(watch.admissions.sent) == 1 and "one decision" in watch.admissions.sent[0][1].payload["instruction"]
    state = json.loads(watch.path.read_text())
    state["storage"]["told_at"] -= 90000
    watch.path.write_text(json.dumps(state))
    await watch.storage(40, 50, [])
    assert len(watch.admissions.sent) == 2 and shortage.cleared == 4


async def test_a_storage_report_orion_missed_is_delivered_later(shortage):
    watch = shortage.watch
    shortage.set(40, ["old:1"])
    watch.admissions.down = True
    assert await watch.storage(45, 50, []) == {"handled": False, "removed": 1}
    watch.admissions.down = False
    watch.see("healthy")
    await watch.lifeboat()
    assert [body.payload["type"] for _, body in watch.admissions.sent] == ["storage_watch"]


async def test_the_owner_can_switch_unattended_clearing_off(shortage, monkeypatch):
    monkeypatch.setattr(settings, "lifeboat_auto_reclaim", False)
    shortage.set(60, ["old:1"])
    await shortage.watch.storage(40, 50, [])
    assert shortage.cleared == 0 and len(shortage.watch.admissions.sent) == 1


async def test_spark_hands_over_with_the_api_key(shortage):
    from httpx import ASGITransport, AsyncClient
    from app.main import create_app
    app = create_app()
    app.state.host_watch = shortage.watch
    shortage.set(40)
    body = {"free_percent": 45, "target_percent": 50, "actions": []}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.post("/host/spark/storage", json=body)).status_code in {401, 403}
        good = await http.post("/host/spark/storage", json=body, headers={"X-API-Key": settings.speda_api_key})
    assert good.status_code == 200 and good.json() == {"handled": True, "removed": 0}


async def test_watch_endpoints_need_the_n8n_secret(watch, monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from app.main import create_app
    monkeypatch.setattr(settings, "n8n_secret", "watch-secret")
    app = create_app()
    app.state.host_watch = watch
    watch.see("healthy")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                           headers={"X-API-Key": settings.speda_api_key}) as http:
        assert (await http.post("/host/lifeboat/watch")).status_code in {401, 403}
        good = await http.post("/host/lifeboat/watch", headers={"X-N8N-Secret": "watch-secret"})
        assert good.status_code == 200 and good.json() == {"level": "healthy", "reported": False}


async def test_bail_claims_the_owner_only_when_the_owner_is_there(monkeypatch):
    sent = []

    async def host(args, ctx):
        sent.append(args)
        return {"status": "ok"}
    monkeypatch.setattr("app.skills.lifeboat.host_operation", host)
    tool, unattended = LifeboatProtocolSkill(), context()
    unattended.triggered_by = "n8n"
    await tool.execute({"action": "bail"}, context())
    await tool.execute({"action": "bail"}, unattended)
    await tool.execute({"action": "assess", "hot_spots": True}, context())
    assert sent == [{"action": "reclaim", "autonomous": False}, {"action": "reclaim", "autonomous": True},
                    {"action": "diagnostics", "diagnostic": "hot_spots"}]


async def test_docker_garbage_counts_only_what_a_cleanup_would_remove():
    from app.services.lifeboat import _garbage
    usage = {"BuildCache": [{"Size": 5}, {"Size": 100, "InUse": True}, {"Size": 100, "Shared": True}],
             "Images": [{"Size": 7, "Containers": 0, "RepoTags": None}, {"Size": 100, "Containers": 0, "RepoTags": ["kept:1"]}],
             "Containers": [{"State": "exited", "SizeRw": 3, "Labels": {}},
                            {"State": "exited", "SizeRw": 100, "Labels": {"com.docker.compose.project": "x"}}]}
    assert _garbage(usage) == 15
