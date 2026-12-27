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


async def test_docker_out_of_reach_removes_nothing_and_says_so(monkeypatch):
    def down(request):
        raise httpx.ConnectError("no socket")
    monkeypatch.setattr(server_images, "client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(down), base_url="http://docker"))
    assert (await server_images.inventory())["status"] == "error"
    assert (await server_images.remove(["a:1"]))["removed"] == []


async def test_orion_removes_images_only_with_the_owner_present(docker):
    tool, remove = LifeboatProtocolSkill(), {"action": "remove_images", "names": ["orphan"]}
    assert json.loads(await tool.execute(remove, owner("n8n")))["status"] == "denied" and not docker.deleted
    assert json.loads(await tool.execute({"action": "remove_images"}, owner()))["status"] == "error"
    assert json.loads(await tool.execute({"action": "images"}, owner()))["status"] == "ok"
    assert json.loads(await tool.execute(remove, owner()))["status"] == "ok" and docker.deleted == ["orphan"]
