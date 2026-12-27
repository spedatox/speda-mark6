"""Slow standing blocks finish for the next turn, and ranking keeps its exact order."""
import asyncio

import numpy as np
import pytest

from app.services.semantic_index import mmr_order
from app.services.standing_build import StandingBuild


async def test_a_turn_that_gives_up_still_leaves_the_block_for_the_next_one():
    builds, cache, release, started = StandingBuild(), {}, asyncio.Event(), []

    async def build():
        started.append(len(started))
        if "block" not in cache:
            await release.wait()
            cache["block"] = "ready"
        return cache["block"]

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await builds.get("owner", build)
    waiting = asyncio.create_task(builds.get("owner", build))
    await asyncio.sleep(0)
    release.set()
    assert await asyncio.wait_for(waiting, 30) == "ready"
    # The joined build predates the second request, so its result was verified by a fresh one.
    assert len(started) == 2


async def test_a_failed_build_is_reported_and_retried():
    builds = StandingBuild()

    async def broken():
        raise ValueError("store unavailable")

    async def fine():
        return "ok"

    with pytest.raises(ValueError):
        await builds.get("owner", broken)
    assert await builds.get("owner", fine) == "ok"


def reference_order(candidates, limit, weight):
    """The original pairwise definition, kept here as the authority on order."""
    top = max(max(0.0, c[1]) for c in candidates)
    remaining, chosen, vectors = list(range(len(candidates))), [], []
    while remaining and len(chosen) < limit:
        def value(i):
            _, score, vector = candidates[i]
            similar = max(float(np.dot(vector, v)) for v in vectors) if vectors and vector is not None else 0.0
            return weight * (max(0.0, score) / top if top else 0.0) - (1.0 - weight) * similar
        best = max(remaining, key=value)
        remaining.remove(best)
        chosen.append(candidates[best][0])
        if candidates[best][2] is not None:
            vectors.append(candidates[best][2])
    return chosen


@pytest.mark.parametrize("seed", range(8))
def test_fast_diversity_ranking_matches_the_original_order(seed):
    rng = np.random.default_rng(seed)
    candidates = []
    for i in range(64):
        vector = rng.normal(size=48).astype(np.float32)
        candidates.append((i, float(rng.random()), None if i % 9 == 0 else vector / np.linalg.norm(vector)))
    assert mmr_order(candidates, limit=40, lambda_mult=0.78) == reference_order(candidates, 40, 0.78)
