# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

import json
import os
import subprocess
import time

import pytest

from orion_spark.config import SparkConfig
from orion_spark.storage import StorageKeeper

NOW = time.time()
REPO = "ghcr.io/acme/app"


def image(ident, repository="<none>", tag="<none>", age_days=0.0):
    created = time.strftime("%Y-%m-%d %H:%M:%S +0000 UTC", time.gmtime(NOW - age_days * 86400))
    return {"ID": f"sha256:{ident}", "Repository": repository, "Tag": tag, "CreatedAt": created}


class Docker:
    def __init__(self, images, containers=(), *, locked=()):
        self.images, self.containers, self.locked, self.calls = list(images), dict(containers), set(locked), []

    def __call__(self, argv, timeout=300):
        self.calls.append(argv)
        if argv[:3] == ["docker", "image", "ls"]:
            return "\n".join(json.dumps(i) for i in self.images)
        if argv[:2] == ["docker", "ps"]:
            return "\n".join(self.containers)
        if argv[:2] == ["docker", "inspect"]:
            return "\n".join(f"sha256:{self.containers[c]}" for c in argv[4:])
        if argv[:3] == ["docker", "image", "rm"]:
            ref = argv[3]
            if ref in self.locked:
                raise subprocess.CalledProcessError(1, argv, stderr="image has dependent child images")
            if ":" in ref and not ref.startswith("sha256"):
                repository, tag = ref.rsplit(":", 1)
                self.images = [i for i in self.images if not (i["Repository"] == repository and i["Tag"] == tag)]
            else:
                self.images = [i for i in self.images if i["ID"].removeprefix("sha256:") != ref]
            return ""
        if argv[:3] == ["docker", "builder", "prune"]:
            return "Total:\t1.2GB"
        if argv[:3] == ["docker", "system", "df"]:
            return "TYPE TOTAL"
        raise AssertionError(argv)

    def removed(self):
        return [c[3] for c in self.calls if c[:3] == ["docker", "image", "rm"]]


class Disk:
    """Free space that grows by one point per removed thing, so thresholds can be crossed."""

    def __init__(self, docker, free):
        self.docker, self.free = docker, free

    def __call__(self, path):
        return int(self.free + len(self.docker.removed())), 100


class Notes:
    def __init__(self):
        self.sent = []

    def send(self, message):
        self.sent.append(message)


@pytest.fixture
def host(tmp_path):
    deploys, uploads, state = tmp_path / "deployments", tmp_path / "tmp", tmp_path / "state"
    for d in (deploys, uploads, state):
        d.mkdir()
    (deploys / "deployment.lock").touch()
    (deploys / "current.json").write_text(json.dumps(
        {"image": f"{REPO}@sha256:{'c' * 64}", "image_id": "sha256:cur", "previous_image_id": "sha256:prev"}))
    config = SparkConfig(state_dir=state, storage_deploy_dir=str(deploys), storage_upload_dir=str(uploads),
                         storage_keep_deploys=2, storage_keep_releases=2)
    return config, deploys, uploads


def keeper(config, docker, free=60.0, notifier=None):
    return StorageKeeper(config, notifier, run=docker, disk=Disk(docker, free), clock=lambda: NOW)


def test_old_deploy_folders_and_spent_uploads_go_but_recent_ones_stay(host):
    config, deploys, uploads = host
    names = [f"{c * 12}-2026121{d}T120000Z-{c * 8}" for c, d in (("a", 1), ("b", 2), ("c", 3), ("d", 4))]
    for name in names:
        (deploys / name).mkdir(); (deploys / name / "before.pgdump").write_bytes(b"x" * 10)
    (deploys / "model-policy-before-x.json").write_text("{}")
    (deploys / "not-a-deploy").mkdir()
    old = uploads / f"speda-deploy-{'1' * 40}-1-1"; fresh = uploads / f"speda-deploy-{'2' * 40}-2-1"
    for folder in (old, fresh):
        folder.mkdir(); (folder / "image.tar.gz").write_bytes(b"y")
    stale = NOW - 7 * 3600
    os.utime(old / "image.tar.gz", (stale, stale)); os.utime(old, (stale, stale))
    (uploads / "unrelated").mkdir()

    report = keeper(config, Docker([])).pass_once()

    assert sorted(p.name for p in deploys.iterdir() if p.is_dir()) == sorted([names[2], names[3], "not-a-deploy"])
    assert (deploys / "model-policy-before-x.json").exists() and (deploys / "current.json").exists()
    assert not old.exists() and fresh.exists() and (uploads / "unrelated").exists()
    assert any("2 old deploy folders" in a for a in report.actions)
    assert any("1 spent deploy uploads" in a for a in report.actions)


def test_untagged_releases_go_except_running_current_previous_and_newest(host):
    config, *_ = host
    docker = Docker([
        image("cur", REPO, age_days=0), image("prev", REPO, age_days=1), image("r3", REPO, age_days=2),
        image("r4", REPO, age_days=3), image("orphan", age_days=5), image("stopped", age_days=6),
        image("parent", age_days=7), image("ci", "speda:ci", "ci", age_days=4), image("ci", tag="<none>"),
        image("base", "python", "3.11"), image("other", "someone/else", "<none>"),
    ], {"c1": "cur", "c2": "stopped"}, locked={"parent"})
    report = keeper(config, docker).pass_once()
    assert docker.removed() == ["orphan", "parent", "r3", "r4"]
    assert any("3 stale untagged images" in a for a in report.actions)


def test_below_target_removes_old_snapshot_tags_then_cache_and_reports_once(host):
    config, *_ = host
    docker = Docker([
        image("live", "hisar", "latest"), image("snap1", "hisar", "rollback-before-x-20261110t102145z", age_days=30),
        image("snap2", "sandbox", "pre-pdf-layout-20261110", age_days=60), image("sb", "sandbox", "latest"),
        image("young", "hisar", "backup-new", age_days=2), image("only", "lab", "rollback-1", age_days=90),
        image("cell", "forge-cell", "renovated", age_days=90),
    ])
    notes = Notes()
    report = keeper(config, docker, free=10, notifier=notes).pass_once()
    assert docker.removed() == ["hisar:rollback-before-x-20261110t102145z", "sandbox:pre-pdf-layout-20261110"]
    assert ["docker", "builder", "prune"] == [c for c in docker.calls if c[:2] == ["docker", "builder"]][0][:3]
    assert not report.reached and len(notes.sent) == 1 and "below its free-space target" in notes.sent[0]
    keeper(config, docker, free=10, notifier=notes).pass_once()
    assert len(notes.sent) == 1  # throttled across restarts through the state folder


def test_above_target_leaves_snapshots_and_cache_alone(host):
    config, *_ = host
    docker = Docker([image("live", "hisar", "latest"), image("snap", "hisar", "rollback-old", age_days=30)])
    report = keeper(config, docker, free=70).pass_once()
    assert docker.removed() == [] and report.reached
    assert not any(c[:2] == ["docker", "builder"] for c in docker.calls)


def test_nothing_happens_while_a_deploy_is_in_progress(host):
    config, deploys, uploads = host
    (deploys / "orion-spark.inhibit").touch()
    docker = Docker([image("orphan")])
    report = keeper(config, docker).pass_once()
    assert report.skipped and docker.calls == []


def test_dry_run_reports_without_removing(host):
    config, deploys, _ = host
    config.dry_run = True
    for d in range(4):
        (deploys / f"{'a' * 12}-2026121{d}T120000Z-{'a' * 8}").mkdir()
    docker = Docker([image("orphan")])
    report = keeper(config, docker).pass_once()
    assert len([p for p in deploys.iterdir() if p.is_dir()]) == 4
    assert docker.removed() == []
    assert any(a.startswith("would remove 2 old deploy folders") for a in report.actions)
    assert any(a.startswith("would remove 1 stale") for a in report.actions)


def test_a_dry_run_alert_does_not_silence_the_real_one(host):
    config, *_ = host
    config.dry_run = True
    keeper(config, Docker([]), free=10, notifier=Notes()).pass_once()
    config.dry_run = False
    notes = Notes()
    keeper(config, Docker([]), free=10, notifier=notes).pass_once()
    assert len(notes.sent) == 1


class Orion:
    def __init__(self, reply):
        self.reply, self.reports = reply, []

    def __call__(self, config, report):
        self.reports.append(report)
        return self.reply


def test_a_shortage_goes_to_orion_and_not_to_the_owner(host):
    config, *_ = host
    config.speda_api_key = "key"
    orion, notes, docker = Orion({"handled": True, "removed": 2}), Notes(), Docker([])
    subject = StorageKeeper(config, notes, run=docker, disk=Disk(docker, 10), clock=lambda: NOW, orion=orion)
    report = subject.pass_once()
    assert orion.reports[0]["free_percent"] == 10 and orion.reports[0]["target_percent"] == 50
    assert any("build cache" in a for a in orion.reports[0]["actions"])
    assert not notes.sent and "Orion removed 2 obsolete images" in report.actions
    config.dry_run = True
    subject.pass_once()
    assert len(orion.reports) == 1 and not notes.sent


@pytest.mark.parametrize("reply", [None, {"handled": False}])
def test_the_owner_hears_from_spark_only_after_orion_stays_out_of_reach(host, reply):
    config, *_ = host
    config.speda_api_key = "key"
    orion, notes, docker = Orion(reply), Notes(), Docker([])
    subject = StorageKeeper(config, notes, run=docker, disk=Disk(docker, 10), clock=lambda: NOW, orion=orion)
    subject.pass_once()
    subject.pass_once()
    assert not notes.sent
    subject.pass_once()
    assert len(notes.sent) == 1 and "could not reach Orion" in notes.sent[0]


def test_hand_over_speaks_http_and_survives_a_dead_speda():
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from orion_spark.handoff import hand_over
    seen = []

    class Speda(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers["X-API-Key"], body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"handled": true, "removed": 0}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Speda)
    config = SparkConfig(speda_port=server.server_port, speda_api_key="key")
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    assert hand_over(config, {"free_percent": 10}) == {"handled": True, "removed": 0}
    thread.join()
    server.server_close()
    assert seen == [("/host/spark/storage", "key", {"free_percent": 10})]
    assert hand_over(config, {}) is None


def test_a_failing_pass_never_reaches_the_watchdog(host):
    config, *_ = host

    def broken(argv, timeout=300):
        raise OSError("docker is gone")

    assert StorageKeeper(config, run=broken, disk=lambda p: (60, 100)).pass_logged() is None


def test_storage_settings_load_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SPARK_STORAGE_MIN_FREE_PERCENT", "55")
    monkeypatch.setenv("SPARK_STORAGE_DEPLOY_DIR", "/ops/deployments")
    monkeypatch.setenv("SPARK_STORAGE_ENABLED", "false")
    config = SparkConfig.load(env_file=tmp_path / "missing.env")
    assert config.storage_min_free_percent == 55 and config.storage_deploy_dir == "/ops/deployments"
    assert config.storage_enabled is False and config.storage_keep_releases == 2
