# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""One shared build per standing block, which outlives the turn that asked for it.

A turn waits only for its own deadline. Cancelling the build at that point threw the work
away, so a block that was slow once was slow, and missing, on every later turn.
"""
import asyncio

BUILD_SECONDS = 30


class StandingBuild:
    def __init__(self):
        self._tasks: dict[tuple, asyncio.Task] = {}

    async def get(self, key, build):
        """The result of a build that started after this call, so it can never predate it."""
        running = self._tasks.get(key)
        if running is not None and not running.done():
            # Started before this request: its epoch may already be old. Let it fill the
            # cache, then verify with a fresh read, which is quick when nothing changed.
            await asyncio.wait({running})
        task = self._tasks.get(key)
        if task is None or task.done():
            task = self._tasks[key] = asyncio.create_task(self._bounded(build))
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
        return await asyncio.shield(task)

    @staticmethod
    async def _bounded(build):
        async with asyncio.timeout(BUILD_SECONDS):
            return await build()
