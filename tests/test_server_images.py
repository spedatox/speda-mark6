"""Orion's image cleanup: what 2026-12-27's `docker image prune -a` deleted must survive it."""
import json
import time
from types import SimpleNamespace

import httpx
import pytest

from app.config import settings
from app.services import server_images
from app.skills.lifeboat import LifeboatProtocolSkill

DAY = 86400


class Docker:
    def __init__(self):
        now = time.time()

        def image(identity, tags, days, digests=()):
            return {"Id": identity, "RepoTags": tags, "RepoDigests": list(digests), "Created": now - days * DAY, "Size": 2 * 1024**3}
        self.images = [
            image("app-now", [], 2, ["ghcr.io/o/app@sha256:1"]), image("app-before", [], 20, ["ghcr.io/o/app@sha256:2"]),
            image("app-old", [], 40, ["ghcr.io/o/app@sha256:3"]), image("hisar", ["hisar:latest"], 50),
            image("hisar-back", ["hisar:rollback-b"], 60), image("hisar-older", ["hisar:rollback-a", "hisar:a2"], 70),
            image("coder", ["autobot:1"], 30), image("lab", ["registry:5000/lab:1"], 30),
            image("fresh", ["new:1"], 1), image("orphan", [], 9)]
        self.containers = [{"Names": ["/app"], "ImageID": "app-now", "State": "running"},
                           {"Names": ["/hisar"], "ImageID": "hisar", "State": "exited"}]
        self.deleted, self.refuse = [], set()

    def __call__(self, request):
        path = request.url.path
        if path == "/images/json":
            return httpx.Response(200, json=self.images)
        if path == "/containers/json":
            assert request.url.params["all"] == "true"
            return httpx.Response(200, json=self.containers)
        name = path.removeprefix("/images/").removesuffix("/json")
        found = next((i for i in self.images if name in [i["Id"], *i["RepoTags"], *i["RepoDigests"]]), None)
        if found is None:
            return httpx.Response(404, json={"message": "No such image"})
        if request.method == "GET":
            return httpx.Response(200, json=found)
        assert request.method == "DELETE" and "force" not in request.url.params
        if name in self.refuse:
            return httpx.Response(409, json={"message": "image is being used"})
        self.deleted.append(name)
        for names in (found["RepoTags"], found["RepoDigests"]):
            if name in names:
                names.remove(name)
        if not found["RepoTags"] and not found["RepoDigests"]:
            self.images.remove(found)
        return httpx.Response(200, json=[])


@pytest.fixture
def docker(monkeypatch):
    fake = Docker()
    monkeypatch.setattr(server_images, "client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(fake), base_url="http://docker"))
    async def pinned():
        return dict(fake.pinned)
    fake.pinned = {}
    monkeypatch.setattr(server_images, "pinned", pinned)
    monkeypatch.setattr(settings, "project_cell_image", "")
    monkeypatch.setattr(settings, "project_cell_images",
                        json.dumps({"coder": "autobot:1", "reviewer": "autobot:1", "pentester": "scourge:gone"}))
    return fake


def owner(triggered_by="user"):
    return SimpleNamespace(user_id=1, triggered_by=triggered_by, extra={}, coordination=None)


async def test_every_image_gets_a_verdict_and_a_missing_one_is_named(docker):
    report = await server_images.inventory()
    names = {verdict: {item["image"] for item in report[verdict]} for verdict in ("obsolete", "ask", "keep")}
    assert names["obsolete"] == {"ghcr.io/o/app@sha256:3", "hisar:rollback-a", "orphan"}
    assert names["ask"] == {"registry:5000/lab:1"}
    assert names["keep"] == {"ghcr.io/o/app@sha256:1", "ghcr.io/o/app@sha256:2", "hisar:latest", "hisar:rollback-b",
                             "autobot:1", "new:1"}
    assert report["missing"] == [{"image": "scourge:gone", "needed_for": ["pentester jobs"]}]
    assert "coder jobs" in next(item["reason"] for item in report["keep"] if item["image"] == "autobot:1")


async def test_removal_takes_only_named_images_and_refuses_needed_ones(docker):
    result = await server_images.remove(["hisar:rollback-a", "orphan", "registry:5000/lab:1", "autobot:1",
                                         "hisar:rollback-b", "ghcr.io/o/app@sha256:1", "typo:1"])
    assert {item["image"] for item in result["removed"]} == {"hisar:rollback-a", "orphan", "registry:5000/lab:1"}
    assert {item["image"] for item in result["refused"]} == {"autobot:1", "hisar:rollback-b", "ghcr.io/o/app@sha256:1", "typo:1"}
    assert docker.deleted == ["hisar:rollback-a", "hisar:a2", "orphan", "registry:5000/lab:1"]
    assert result["status"] == "partial"


async def test_an_image_taken_meanwhile_is_reported_as_kept(docker):
    docker.refuse = {"orphan"}
    result = await server_images.remove(["orphan"])
    assert not result["removed"] and "being used" in result["failed"][0]["reason"]


async def test_docker_out_of_reach_removes_nothing_and_says_so(docker, monkeypatch):
    def down(request):
        raise httpx.ConnectError("no socket")
    monkeypatch.setattr(server_images, "client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(down), base_url="http://docker"))
    assert (await server_images.inventory())["status"] == "error"
    assert (await server_images.remove(["a:1"]))["removed"] == []


async def test_an_image_a_project_environment_is_fixed_to_is_never_obsolete(docker):
    docker.pinned = {"hisar-older": ["a project environment"]}
    cleared = await server_images.clear_obsolete()
    assert {item["image"] for item in cleared["removed"]} == {"ghcr.io/o/app@sha256:3", "orphan"}
    assert [item["image"] for item in cleared["ask"]] == ["registry:5000/lab:1"]


async def test_pins_come_from_the_environments_projects_really_use(memory, monkeypatch):
    from app.models.coordination import Project, ProjectOperation
    monkeypatch.setattr("app.database.AsyncSessionLocal", memory.sessions)
    async with memory.sessions() as db, db.begin():
        db.add(Project(id="p", user_id=1, name="p", host_id="h", path="/p", legacy_id="l"))
        await db.flush()
        for identity, status, details in [("a", "published", {"image": "old", "published_at": "2026-01-01"}),
                                          ("b", "published", {"image": "now", "published_at": "2026-02-01"}),
                                          ("c", "ready", {"image": "next"}), ("d", "failed", {"image": "bad"})]:
            db.add(ProjectOperation(id=identity, project_id="p", kind="cloud_environment", status=status, details=details))
    assert set(await server_images.pinned()) == {"now", "next"}


async def test_no_pins_means_no_removal(docker, monkeypatch):
    from sqlalchemy.exc import OperationalError

    async def down():
        raise OperationalError("select", {}, Exception("down"))
    monkeypatch.setattr(server_images, "pinned", down)
    assert (await server_images.clear_obsolete())["status"] == "error" and not docker.deleted


async def test_orion_removes_only_obsolete_images_without_the_owner(docker):
    tool, remove = LifeboatProtocolSkill(), {"action": "remove_images", "names": ["orphan"]}
    alone = json.loads(await tool.execute({"action": "remove_images", "names": ["registry:5000/lab:1", "hisar:rollback-a"]}, owner("n8n")))
    assert [item["image"] for item in alone["removed"]] == ["hisar:rollback-a"]
    assert [item["image"] for item in alone["refused"]] == ["registry:5000/lab:1"]
    docker.deleted.clear()
    assert json.loads(await tool.execute({"action": "remove_images"}, owner()))["status"] == "error"
    assert json.loads(await tool.execute({"action": "images"}, owner()))["status"] == "ok"
    assert json.loads(await tool.execute(remove, owner()))["status"] == "ok" and docker.deleted == ["orphan"]
