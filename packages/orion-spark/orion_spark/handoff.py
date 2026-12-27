# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Spark's line to Orion, whose extension on the host it is.

Plain HTTP to a local Speda endpoint, never Speda code. Speda may be down, so
every failure is an ordinary answer (None) and the caller keeps its own way to
the owner.
"""

from __future__ import annotations

import json
import logging
import urllib.request

from orion_spark.config import SparkConfig

logger = logging.getLogger("orion_spark.handoff")

# Orion removes images before he answers, and that can take minutes.
TIMEOUT_SECONDS = 300


def hand_over(config: SparkConfig, report: dict) -> dict | None:
    request = urllib.request.Request(
        f"http://{config.speda_host}:{config.speda_port}/host/spark/storage",
        data=json.dumps(report).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-API-Key": config.speda_api_key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            reply = json.loads(response.read())
        return reply if isinstance(reply, dict) else None
    except (OSError, ValueError) as exc:
        logger.warning("Orion could not take the storage report: %s", exc)
        return None
