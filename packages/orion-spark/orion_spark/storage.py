# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Storage keeper for Orion Spark: deploys must never fill the disk.

Every deploy leaves an uploaded payload, an evidence folder (with a database
dump) and a release image behind. Each pass the keeper removes those beyond
what a rollback needs, so they cannot pile up. While free space is still under
the minimum it also removes old point-in-time image tags and unused build cache.
When even that is not enough it hands the rest to Orion, who knows which images
are still needed, clears the obsolete ones and speaks to the owner. Spark itself
messages the owner only when Orion cannot be reached.

It never removes an image a container uses (running or stopped), the current
or previous release, a tagged image that something could start from, volumes,
or anything it cannot attribute to deploys or snapshots; and it does nothing
while a deploy is in progress.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from orion_spark.config import SparkConfig
from orion_spark.handoff import hand_over

logger = logging.getLogger("orion_spark.storage")

GIB = 1024 ** 3
DEPLOY_FOLDER = re.compile(r"[0-9a-f]{12}-\d{8}T\d{6}Z-[0-9a-f]{8}")
UPLOAD_FOLDER = re.compile(r"speda-deploy-[0-9a-f]{40}-\d+-\d+")
# A tag that marks a point-in-time copy rather than an image something starts from.
SNAPSHOT_TAG = re.compile(r"rollback|backup|snapshot|^pre-|^before-|(?<!\d)20\d{6}(?!\d)", re.IGNORECASE)
NONE = "<none>"
# Passes Orion may miss before Spark goes to the owner: a restart of Speda is not news.
HANDOFF_TRIES = 3


@dataclass
class StorageReport:
    free_before: float
    free_after: float
    target: float
    actions: list[str] = field(default_factory=list)
    skipped: str = ""

    @property
    def reached(self) -> bool:
        return self.free_after >= self.target

    def summary(self) -> str:
        if self.skipped:
            return f"Storage pass skipped: {self.skipped}."
        done = "; ".join(self.actions) if self.actions else "nothing to remove"
        return f"Disk free {self.free_before:.0f}% -> {self.free_after:.0f}% (target {self.target:.0f}%): {done}."


def run_command(argv: list[str], timeout: float = 300) -> str:
    return subprocess.run(argv, check=True, capture_output=True, text=True, timeout=timeout).stdout


def short(image_id: str) -> str:
    return image_id.removeprefix("sha256:")


def tagged(image: dict) -> bool:
    return image.get("Tag") not in (None, "", NONE)


class StorageKeeper:
    def __init__(self, config: SparkConfig, notifier=None, *, run: Callable[..., str] = run_command,
                 disk: Callable[[str], tuple[int, int]] | None = None, clock: Callable[[], float] = time.time,
                 orion: Callable[[SparkConfig, dict], dict | None] = hand_over) -> None:
        self.config, self.notifier, self.run, self.clock = config, notifier, run, clock
        self.disk = disk or self._disk
        self.orion, self.missed = orion, 0

    # ── Measurement ──────────────────────────────────────────────────────────

    @staticmethod
    def _disk(path: str) -> tuple[int, int]:
        usage = shutil.disk_usage(path)
        return usage.free, usage.total

    def free_percent(self) -> float:
        free, total = self.disk(self.config.storage_path)
        return 100.0 * free / total if total else 100.0

    # ── One pass ─────────────────────────────────────────────────────────────

    def pass_logged(self) -> StorageReport | None:
        try:
            report = self.pass_once()
        except Exception as exc:  # the watchdog's probes must outlive any storage failure
            logger.error("Storage pass failed: %s", exc, exc_info=True)
            return None
        (logger.info if report.actions or report.skipped else logger.debug)(report.summary())
        return report

    def pass_once(self) -> StorageReport:
        target = self.config.storage_min_free_percent
        before = self.free_percent()
        report = StorageReport(before, before, target)
        busy = self._deploying()
        if busy:
            report.skipped = busy
            return report
        # Always: what deploys leave behind never piles up.
        self._sweep_uploads(report)
        self._trim_deploy_folders(report)
        self._trim_release_images(report)
        # Under the minimum: older point-in-time copies, then old build cache.
        if self.free_percent() < target:
            self._prune_snapshot_tags(report)
        if self.free_percent() < target:
            self._prune_build_cache(report)
        report.free_after = self.free_percent()
        if not report.reached and not self._hand_to_orion(report):
            self._alert(report)
        return report

    def _deploy_dir(self) -> Path | None:
        raw = self.config.storage_deploy_dir
        return Path(raw) if raw and Path(raw).is_dir() else None

    def _deploying(self) -> str:
        """Why a deploy may be in progress, or empty. The lock is only probed, never held."""
        directory = self._deploy_dir()
        if directory is None:
            return ""
        if (directory / "orion-spark.inhibit").exists():
            return "a deploy is in progress"
        lock = directory / "deployment.lock"
        if not lock.exists():
            return ""
        try:
            import fcntl
        except ImportError:  # not a POSIX host: nothing to coordinate with
            return ""
        with open(lock, "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return "a deploy holds the deployment lock"
            fcntl.flock(handle, fcntl.LOCK_UN)
        return ""

    def _current(self) -> dict:
        directory = self._deploy_dir()
        if directory is None:
            return {}
        try:
            return json.loads((directory / "current.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _remove_tree(self, folder: Path) -> int:
        size = self._size(folder)
        if self.config.dry_run:
            logger.info("[DRY RUN] Would remove %s", folder)
        else:
            shutil.rmtree(folder)
        return size

    def _verb(self) -> str:
        return "would remove" if self.config.dry_run else "removed"

    # ── Deploy leftovers ─────────────────────────────────────────────────────

    def _sweep_uploads(self, report: StorageReport) -> None:
        """Payloads CI uploads for a deploy; any older than a deploy can take are spent."""
        directory = Path(self.config.storage_upload_dir) if self.config.storage_upload_dir else None
        if directory is None or not directory.is_dir():
            return
        cutoff = self.clock() - self.config.storage_upload_hours * 3600
        count, freed = 0, 0
        for folder in sorted(directory.iterdir()):
            if (UPLOAD_FOLDER.fullmatch(folder.name) and folder.is_dir() and not folder.is_symlink()
                    and self._newest(folder) < cutoff):
                freed += self._remove_tree(folder)
                count += 1
        if count:
            report.actions.append(f"{self._verb()} {count} spent deploy uploads ({freed / GIB:.1f} GiB)")

    def _trim_deploy_folders(self, report: StorageReport) -> None:
        directory = self._deploy_dir()
        if directory is None:
            return
        # Named <commit12>-<UTC time>-<id>: the time orders them, newest first.
        folders = sorted((p for p in directory.iterdir()
                          if DEPLOY_FOLDER.fullmatch(p.name) and p.is_dir() and not p.is_symlink()),
                         key=lambda p: p.name[13:], reverse=True)
        count, freed = 0, 0
        for folder in folders[max(1, self.config.storage_keep_deploys):]:
            freed += self._remove_tree(folder)
            count += 1
        if count:
            report.actions.append(f"{self._verb()} {count} old deploy folders ({freed / GIB:.1f} GiB)")

    # ── Images ───────────────────────────────────────────────────────────────

    def _images(self) -> list[dict]:
        out = self.run(["docker", "image", "ls", "--all", "--no-trunc", "--format", "{{json .}}"], 60)
        images = []
        for line in out.splitlines():
            if line.strip():
                image = json.loads(line)
                image["ID"] = short(image.get("ID", ""))
                images.append(image)
        return images

    def _in_use(self) -> set[str]:
        ids = self.run(["docker", "ps", "--all", "--quiet", "--no-trunc"], 60).split()
        if not ids:
            return set()
        out = self.run(["docker", "inspect", "--format", "{{.Image}}", *ids], 60)
        return {short(line.strip()) for line in out.splitlines() if line.strip()}

    @staticmethod
    def _created(image: dict) -> float:
        match = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ([+-]\d{4})", str(image.get("CreatedAt", "")))
        if not match:
            return 0.0
        return datetime.strptime(" ".join(match.groups()), "%Y-%m-%d %H:%M:%S %z").timestamp()

    def _remove_image(self, reference: str) -> bool:
        if self.config.dry_run:
            logger.info("[DRY RUN] Would remove image %s", reference)
            return True
        try:
            self.run(["docker", "image", "rm", reference], 300)
            return True
        except subprocess.CalledProcessError as exc:
            logger.info("Kept image %s: %s", reference, (exc.stderr or "").strip()[:200])
            return False

    def _trim_release_images(self, report: StorageReport) -> None:
        """Untagged images: old releases and the ones each archive deploy orphans."""
        current = self._current()
        repository = str(current.get("image", "")).split("@")[0]
        images = self._images()
        protected = self._in_use() | {short(str(current.get(k, ""))) for k in ("image_id", "previous_image_id")}
        releases = sorted({i["ID"]: i for i in images if repository and i.get("Repository") == repository}.values(),
                          key=self._created, reverse=True)
        protected |= {i["ID"] for i in releases[:max(1, self.config.storage_keep_releases)]}
        # An image that carries any tag is not stale, whatever other rows say about it.
        protected |= {i["ID"] for i in images if tagged(i)}
        stale = {i["ID"] for i in images if i.get("Repository") in (NONE, repository)} - protected
        removed = sum(self._remove_image(image) for image in sorted(stale))
        if removed:
            report.actions.append(f"{self._verb()} {removed} stale untagged images")

    def _prune_snapshot_tags(self, report: StorageReport) -> None:
        images = [i for i in self._images() if tagged(i)]
        used = self._in_use()
        cutoff = self.clock() - self.config.storage_snapshot_days * 86400
        removed = []
        for image in images:
            repository, tag = image.get("Repository", ""), image["Tag"]
            if not SNAPSHOT_TAG.search(tag) or image["ID"] in used or self._created(image) > cutoff:
                continue
            # Only beside a regular tag of the same repository: something may still start from the last one.
            if not any(o.get("Repository") == repository and not SNAPSHOT_TAG.search(o["Tag"]) for o in images):
                continue
            if self._remove_image(f"{repository}:{tag}"):
                removed.append(f"{repository}:{tag}")
        if removed:
            report.actions.append(f"{self._verb()} old snapshot tags " + ", ".join(removed))

    def _prune_build_cache(self, report: StorageReport) -> None:
        if self.config.dry_run:
            return
        try:
            out = self.run(["docker", "builder", "prune", "--all", "--force", "--filter",
                            f"until={int(self.config.storage_cache_hours)}h"], 600)
        except (subprocess.CalledProcessError, OSError):
            return
        reclaimed = re.search(r"Total(?: reclaimed space)?:\s*(\S+)", out)
        if reclaimed and re.search(r"[1-9]", reclaimed.group(1)):
            report.actions.append(f"pruned old build cache ({reclaimed.group(1)})")

    # ── Orion, then the owner ────────────────────────────────────────────────

    def _hand_to_orion(self, report: StorageReport) -> bool:
        """True when the shortage is in Orion's hands, or may still get there on a later pass."""
        if not self.config.speda_api_key:
            return False
        if self.config.dry_run:
            logger.info("[DRY RUN] Would hand the shortage to Orion")
            return True
        reply = self.orion(self.config, {"free_percent": report.free_after, "target_percent": report.target,
                                         "actions": report.actions})
        if not reply or reply.get("handled") is not True:
            self.missed += 1
            return self.missed < HANDOFF_TRIES
        self.missed = 0
        if reply.get("removed"):
            report.actions.append(f"Orion removed {reply['removed']} obsolete images")
            report.free_after = self.free_percent()
        return True


    def _alert(self, report: StorageReport) -> None:
        if self.notifier is None:
            return
        marker = Path(self.config.state_dir) / "storage_alert.json"
        try:
            last = float(json.loads(marker.read_text(encoding="utf-8")).get("at", 0))
        except (OSError, ValueError, AttributeError):
            last = 0.0
        if self.clock() - last < self.config.storage_alert_hours * 3600:
            return
        try:
            usage = self.run(["docker", "system", "df"], 60).strip()
        except (subprocess.SubprocessError, OSError):
            usage = "docker system df unavailable"
        self.notifier.send(
            "Orion Spark: disk is below its free-space target.\n\n" + report.summary()
            + "\n\nWhat is left is in use, tagged, or not attributable to deploys, so it needs your decision."
            + ("\nI could not reach Orion to look into it." if self.config.speda_api_key else "")
            + "\n\n" + usage)
        if self.config.dry_run:  # nothing was sent, so nothing may be throttled
            return
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({"at": self.clock()}), encoding="utf-8")
        except OSError:
            pass

    # ── Helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _walk(folder: Path):
        for directory, _, names in os.walk(folder, followlinks=False):
            for name in names:
                try:
                    yield os.lstat(os.path.join(directory, name))
                except OSError:
                    pass

    def _size(self, folder: Path) -> int:
        return sum(stat.st_size for stat in self._walk(folder))

    def _newest(self, folder: Path) -> float:
        return max([folder.lstat().st_mtime, *(stat.st_mtime for stat in self._walk(folder))])
