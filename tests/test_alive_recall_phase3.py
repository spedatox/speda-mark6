# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Alive-recall Phase 3: the always-on L1 continuity log."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import update

from app.config import Settings
from app.models.iacon import IaconRecord
from app.schemas.iacon import StateWrite
from app.services.client_memory import ClientMemory
from app.services.continuity_log import ContinuityLog
from app.services.iacon_catalogue import Catalogue
from app.services.memory_runtime import MemoryRuntime

TODAY = date.today()


def _state(request_id, title, status, question, summary, record=None):
    closed = TODAY.isoformat() if status in {"completed", "cancelled", "superseded"} else None
    return StateWrite(request_id=request_id, title=title, **(record or {}), state={
        "summary": summary, "status": status, "question": question,
        "review_on": (TODAY + timedelta(days=5)).isoformat(), "verified_on": TODAY.isoformat(),
        **({"closed_on": closed} if closed else {})})


async def _postponed(memory):
    editor = ClientMemory(Catalogue(memory.store))
    laptop = await editor.save_state(1, _state("laptop-1", "Laptop purchase", "waiting",
        "MacBook Air or ThinkPad X1?", "Owner postponed choosing a laptop until after payday."))
    viewing = await editor.save_state(1, _state("flat-1", "Flat viewing in Kadıköy", "completed",
        "Did the viewing happen?", "The owner viewed the flat and turned it down."))
    return editor, laptop, viewing


async def test_postponed_decision_reaches_another_chat_without_a_lookup(memory):
    await _postponed(memory)
    runtime = MemoryRuntime(memory.store)
    later = memory.context("ok let's get back to that thing I was deciding on")
    later.session_id = 42  # a different chat
    await runtime.prepare(later)
    log = later.extra["continuity_log"].text
    assert "Laptop purchase · waiting" in log and "open question: MacBook Air or ThinkPad X1?" in log
    assert "Flat viewing in Kadıköy · closed (completed)" in log and f"closed {TODAY.isoformat()}" in log
    assert "open question: Did the viewing happen?" not in log  # settled items carry no open question
    assert all(f"[{h}]" in log for h in later.extra["continuity_log"].handles)


async def test_lifecycle_change_rerenders_the_line(memory):
    editor, laptop, _ = await _postponed(memory)
    log = ContinuityLog(memory.store)
    before = (await log.get(memory.context())).text
    assert before == (await log.get(memory.context())).text  # byte-stable within an epoch
    await editor.save_state(1, _state("laptop-2", "Laptop purchase", "completed", "Which laptop?",
        "Owner bought the ThinkPad X1.", {"record_id": laptop["record_id"], "expected_version": laptop["version"]}))
    after = (await log.get(memory.context())).text
    assert "Laptop purchase · closed (completed) · Owner bought the ThinkPad X1." in after
    assert "MacBook Air or ThinkPad X1?" not in after


async def test_old_changes_age_out_of_the_window(memory):
    _, laptop, _ = await _postponed(memory)
    async with memory.sessions() as db, db.begin():
        await db.execute(update(IaconRecord).where(IaconRecord.id == laptop["record_id"]).values(
            updated_at=datetime.now(timezone.utc) - timedelta(days=30)))
    block = await ContinuityLog(memory.store, settings=Settings(memory_continuity_log_window_days=14)).get(memory.context())
    assert "Laptop purchase" not in block.text and "Flat viewing" in block.text


async def test_withdrawn_support_removes_the_line(memory):
    _, laptop, _ = await _postponed(memory)
    log = ContinuityLog(memory.store)
    assert "Laptop purchase" in (await log.get(memory.context())).text
    record = await Catalogue(memory.store).get(1, laptop["record_id"])
    for evidence in record["evidence"]:
        await memory.store.revoke(memory.context(), evidence["source_id"])
    assert "Laptop purchase" not in (await log.get(memory.context())).text


async def test_budget_keeps_the_newest_and_the_setting_turns_it_off(memory):
    await _postponed(memory)
    small = Settings(memory_continuity_log_budget_bytes=600)
    block = await ContinuityLog(memory.store, settings=small).get(memory.context())
    assert len(block.text.encode()) <= 600 and block.omitted == 1
    assert "Flat viewing" in block.text  # saved last, so newest
    runtime = MemoryRuntime(memory.store, settings=Settings(memory_continuity_log_enabled=False))
    ctx = memory.context("hi")
    await runtime.prepare(ctx)
    assert ctx.extra["continuity_log"] is None


async def test_snapshot_for_the_editors(memory):
    _, laptop, _ = await _postponed(memory)
    snap = await ContinuityLog(memory.store).snapshot(1, "Europe/Istanbul")
    assert snap["enabled"] and snap["available"] and snap["window_days"] == 14
    waiting = next(i for i in snap["items"] if i["record_id"] == laptop["record_id"])
    assert waiting["lifecycle"] == "waiting" and waiting["question"] == "MacBook Air or ThinkPad X1?"
    assert [i["title"] for i in snap["items"]] == ["Laptop purchase", "Flat viewing in Kadıköy"]  # oldest first
