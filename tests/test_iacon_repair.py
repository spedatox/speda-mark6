"""Putting memory in order: what the plan proposes, and that applying it does only that."""
import json
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.models.iacon import IaconEdge, IaconLink, IaconNarrative, IaconRecord, IaconWork
from app.models.memory_serving import MemoryChange
from app.services.iacon_catalogue import Catalogue
from app.services.iacon_dreaming import OrionDreamer
from app.services.iacon_repair import (CARD_WRITER, DUPLICATES_JUDGE, EPISODE_JUDGE, OPEN_ITEM_JUDGE,
                                       MemoryRepair)
from app.services.iacon_worker import Orion
from tests.test_iacon import FakeClient, command, effective, funded, judge, owner_said

TZ = "Europe/Istanbul"


async def entity(memory, catalogue, title, kind="course", description="", links=()):
    return (await catalogue.apply(1, await command(memory, f"About {title}", kind="entity", title=title,
        payload={"entity_type": kind, "description": description}, links=list(links))))["id"]


def scripted(answers):
    """A model that answers by which judge is asking."""
    async def ask(system, payload, max_tokens):
        answer = answers.get(system)
        return answer(payload) if callable(answer) else answer
    return ask


async def test_merge_moves_everything_onto_one_card_and_erases_nothing(memory):
    catalogue = Catalogue(memory.store)
    keep = await entity(memory, catalogue, "MIS 243", description="A course.")
    twin = await entity(memory, catalogue, "Accounting MIS 243", description="One of five midterm courses.")
    teacher = await entity(memory, catalogue, "Melike", "person", "An instructor.",
                           links=[{"target_id": twin, "relation": "about"}])
    plan = await MemoryRepair(catalogue, scripted({
        DUPLICATES_JUDGE: {"groups": [{"keep": keep, "drop": [twin, "invented"], "reason": "One course."}]},
        CARD_WRITER: {"title": "MIS 243 General Accounting", "entity_type": "course", "aliases": ["MIS243"],
                      "description": "The owner's accounting course, a midterm course."}})).plan(
                          1, TZ, sections=("entities",))
    assert [d["record_id"] for d in plan["merges"][0]["drop"]] == [twin]
    async with memory.sessions() as db:  # planning changes nothing
        assert (await db.get(IaconRecord, twin)).status == "accepted"
    repair = MemoryRepair(catalogue, scripted({}))
    result = await repair.apply(1, TZ, json.loads(json.dumps(plan)))
    assert result["applied"]["merges"] == 1 and not result["skipped"]
    card = await catalogue.get(1, keep, history=True)
    assert card["title"] == "MIS 243 General Accounting" and card["version"] == 2
    assert {"MIS243", "MIS 243", "Accounting MIS 243"} <= set(card["payload"]["aliases"])
    assert len(card["evidence"]) == 2
    gone = await catalogue.get(1, twin, history=True)
    assert gone["status"] == "retracted" and len(gone["revisions"]) == 2
    async with memory.sessions() as db:
        assert [(x.source_id, x.target_id) for x in await db.scalars(select(IaconLink))] == [(teacher, keep)]
        edges = list(await db.scalars(select(IaconEdge).where(IaconEdge.status == "accepted")))
        assert [(e.source_id, e.target_id) for e in edges] == [(teacher, keep)]
        sources = (await db.execute(select(MemoryChange).where(
            MemoryChange.id.in_([e["source_id"] for e in gone["evidence"]])))).scalars().all()
        assert sources and not any(s.revoked for s in sources)
    # Running the same plan twice, or after a change, touches nothing.
    again = await repair.apply(1, TZ, plan)
    assert again["applied"]["merges"] == 0 and len(again["skipped"]) == 1


async def test_blank_card_is_written_from_its_dossier(memory):
    catalogue = Catalogue(memory.store)
    person = await entity(memory, catalogue, "Akın", "person")
    await catalogue.apply(1, await command(memory, "Akın runs IT at the university.", kind="document",
        title="/memories/akin.md", payload={"content": "Akın runs IT at the university."},
        links=[{"target_id": person, "relation": "about"}]))
    seen = []
    def write(payload):
        seen.append(payload)
        return {"title": "Akın", "entity_type": "person", "aliases": [], "description": "Runs university IT."}
    repair = MemoryRepair(catalogue, scripted({DUPLICATES_JUDGE: {"groups": []}, CARD_WRITER: write}))
    plan = await repair.plan(1, TZ, sections=("entities",))
    assert seen[0]["entries"][0]["documents"] == ["Akın runs IT at the university."]
    assert (await repair.apply(1, TZ, plan))["applied"]["cards"] == 1
    assert (await catalogue.get(1, person))["payload"]["description"] == "Runs university IT."


async def test_junk_episodes_retire_but_pattern_support_stays(memory):
    catalogue = Catalogue(memory.store)
    async def episode(title):
        return (await catalogue.apply(1, await command(memory, title, kind="episode", title=title,
                                                       payload={"description": title})))["id"]
    junk, real = await episode("Owner: good night buddy"), await episode("Won the hackathon")
    misses = [await episode(f"Missed deadline {n}") for n in range(3)]
    await catalogue.apply(1, await command(memory, "Late", kind="pattern", title="Late",
        payload={"text": "Late", "confidence": "high", "countermeasure": "Remind"},
        links=[{"target_id": m, "relation": "supports"} for m in misses]))
    shown = []
    def review(payload):
        shown.extend(e["record_id"] for e in payload["episodes"])
        return {"retire": [{"record_id": junk, "verdict": "retire", "reason": "chatter"},
                           {"record_id": misses[0], "verdict": "retire", "reason": "x"},
                           {"record_id": real, "verdict": "retire", "reason": "repeat", "same_as": "nowhere"}]}
    repair = MemoryRepair(catalogue, scripted({EPISODE_JUDGE: review}))
    plan = await repair.plan(1, TZ, sections=("episodes",))
    assert set(shown) == {junk, real} and [e["record_id"] for e in plan["retire"]] == [junk]
    hesitant = MemoryRepair(catalogue, scripted({EPISODE_JUDGE: {"retire": [{"record_id": real, "reason": "keep"}]}}))
    assert (await hesitant.plan(1, TZ, sections=("episodes",)))["retire"] == []
    await repair.apply(1, TZ, plan)
    assert (await catalogue.get(1, junk))["status"] == "retracted"
    assert (await catalogue.get(1, real))["status"] == "accepted"


async def open_item(memory, worker, title, **extra):
    ctx = replace(memory.context(), agent_id="speda", llm=judge("{}"))
    return (await worker.declare_state(ctx, {"title": title, "summary": title, "ends_when": "over", **extra}))["record_id"]


async def test_open_items_close_with_a_reason_and_twins_never_both_close(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    a, b, old, unsure = [await open_item(memory, worker, t) for t in ("Report", "Report due", "Meeting", "Lid")]
    repair = MemoryRepair(catalogue, scripted({OPEN_ITEM_JUDGE: {"items": [
        {"record_id": a, "verdict": "close", "status": "superseded", "same_as": b, "reason": "Twin."},
        {"record_id": b, "verdict": "close", "status": "superseded", "same_as": a, "reason": "Twin."},
        {"record_id": old, "verdict": "close", "status": "superseded", "reason": "Was on 14 October."},
        {"record_id": unsure, "verdict": "ask", "question": "Did the lid arrive?"}]}}))
    plan = await repair.plan(1, TZ, sections=("open_items",))
    assert len(plan["close"]) == 2 and plan["ask"][0]["question"] == "Did the lid arrive?"
    await repair.apply(1, TZ, plan)
    left = {s["record_id"] for s in await worker.open_states(1)}
    assert unsure in left and len(left & {a, b}) == 1 and old not in left
    assert "Was on 14 October." in (await catalogue.get(1, old))["payload"]["summary"]


async def test_an_unanswered_judge_changes_nothing_and_is_reported(memory):
    catalogue = Catalogue(memory.store)
    await entity(memory, catalogue, "MIS 243")
    plan = await MemoryRepair(catalogue, scripted({})).plan(1, TZ)
    assert not plan["merges"] and not plan["retire"] and plan["unjudged"]


class Policy:
    async def resolve(self, **kwargs):
        return effective()


async def test_daily_pass_closes_only_items_whose_date_has_passed(memory):
    catalogue = Catalogue(memory.store)
    client = FakeClient()
    worker = Orion(catalogue, await funded(memory, client), Policy(), lambda stage: stage)
    gone, live = await open_item(memory, worker, "Meeting"), await open_item(memory, worker, "Lost case")
    async with memory.sessions() as db, db.begin():
        row = await db.get(IaconRecord, gone)
        row.payload = {**row.payload, "ends_on": (date.today() - timedelta(days=3)).isoformat()}
    await worker.queue_reconcile(1, TZ)
    await worker.queue_reconcile(1, TZ)  # once a day, however often the pass runs
    async with memory.sessions() as db:
        jobs = list(await db.scalars(select(IaconWork).where(IaconWork.kind == "stale_items")))
    assert len(jobs) == 1
    client.outputs = [json.dumps({"items": [
        {"record_id": gone, "verdict": "close", "status": "superseded", "reason": "It was three days ago."},
        {"record_id": live, "verdict": "close", "status": "superseded", "reason": "Never offered."}]})]
    result = await worker._run(memory.context(), jobs[0])
    assert result["examined"] == 1 and [c["id"] for c in result["closed"]] == [gone]
    assert [s["record_id"] for s in await worker.open_states(1)] == [live]


async def test_remember_recognises_the_same_thing_under_another_name(memory):
    catalogue = Catalogue(memory.store)
    worker = Orion(catalogue, await funded(memory, FakeClient()), None, lambda stage: stage)
    known = await entity(memory, catalogue, "MIS 243", description="Accounting.")
    said = "I have MIS243 tomorrow"
    ctx = replace(memory.context(), agent_id="speda", memory_source_id=await owner_said(memory, said))
    ctx.llm = judge({"same_as": known, "reason": "One course."})
    args = {"category": "course", "title": "MIS243", "text": "Accounting course.", "owner_words": said}
    with pytest.raises(ValueError) as refused:
        await worker.remember(ctx, args)
    assert json.loads(str(refused.value))["record_id"] == known
    assert (await worker.remember(ctx, {**args, "distinct": True}))["record_id"] != known


async def test_chapters_need_content_and_a_real_answer(memory):
    catalogue = Catalogue(memory.store)
    siberay = await entity(memory, catalogue, "Siberay", "organization", "The club he leads.")
    await catalogue.apply(1, await command(memory, "file", kind="document", title="/memories/x.md",
        payload={"content": "file"}, links=[{"target_id": siberay, "relation": "about"}]))
    await catalogue.upsert_narrative(1, tier="chapter", slug="chapter:old", title="Life Chapter: x & y",
        summary_markdown="x", source_record_ids=[siberay])
    async def status():
        async with memory.sessions() as db:
            return {n.slug: (n.status, n.title) for n in await db.scalars(select(IaconNarrative).where(
                IaconNarrative.tier == "chapter"))}
    # A card and its own file are not a chapter, and the hollow one is withdrawn.
    plan = await MemoryRepair(catalogue, scripted({})).plan(1, TZ, sections=("chapters",))
    assert [c["slug"] for c in plan["chapters"]] == ["chapter:old"]
    await OrionDreamer(catalogue).dream_user(1, use_llm=False)
    assert {s for s, _ in (await status()).values()} == {"deleted"}
    for n in range(3):
        await catalogue.apply(1, await command(memory, f"Event {n}", kind="episode", title=f"Event {n}",
            payload={"description": f"Siberay event {n}"}, links=[{"target_id": siberay, "relation": "about"}]))
    slug = f"chapter:{siberay}"
    client = FakeClient(["not json"] * 4)
    budget = await funded(memory, client)
    policy = (await budget.policy(1))
    await budget.save(1, policy[0], policy[1].model_copy(update={"model": "kimi:test"}))
    dreamer = OrionDreamer(catalogue, budget, Policy())
    await dreamer.dream_user(1)
    assert slug not in await status()  # no answer, no chapter
    client.outputs = [json.dumps({"title": "Leading Siberay", "summary_markdown": "He led it.",
                                  "explicit_facts": [], "inferred_links": []})] * 4
    async with memory.sessions() as db, db.begin():
        from app.models.iacon import IaconCall
        for call in await db.scalars(select(IaconCall)):
            await db.delete(call)
    await dreamer.dream_user(1)
    assert (await status())[slug] == ("accepted", "Leading Siberay")
