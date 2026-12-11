import json
from dataclasses import asdict

import pytest

from app.models.iacon import IaconSourceRetirement
from app.schemas.iacon import Command
from app.services.iacon_catalogue import Catalogue
from app.services.iacon_worker import _align_evidence_spans
from app.services.memory_runtime import MemoryRuntime
from app.skills.memory_lookup import MemoryLookupSkill


async def preference(memory, text):
    sid, _ = await memory.seed(text, role="owner", publish=False)
    command = Command(command_id=str(sid), kind="preference", title=text,
                      payload={"text": text}, evidence=[{
                          "source_id": sid, "start": 0, "end": len(text), "quote": text}])
    return await Catalogue(memory.store).apply(1, command), command


async def test_older_candidate_survives_recency_and_revocation(memory, monkeypatch):
    monkeypatch.setattr(memory.store.semantic, "enabled", False)
    old, command = await preference(memory, "Vesper quartz")
    await preference(memory, "Unrelated detail")
    catalogue = Catalogue(memory.store)
    hints = await catalogue.interpretation_context(1, "Vesper", limit=1)
    assert [h["id"] for h in hints] == [old["id"]]
    await memory.store.revoke(memory.context(), command.evidence[0].source_id)
    hints = await catalogue.interpretation_context(1, "Vesper", limit=2)
    assert old["id"] not in {h["id"] for h in hints}


async def test_retirement_between_review_and_apply(memory):
    row, command = await preference(memory, "Cerulean ceramics")
    async with memory.sessions() as db, db.begin():
        db.add(IaconSourceRetirement(user_id=1, source_id=command.evidence[0].source_id,
                                     record_id=row["id"], version=row["version"]))
    update = command.model_copy(update={"command_id": "review", "record_id": row["id"], "expected_version": 1})
    with pytest.raises(ValueError, match="eligible"):
        await Catalogue(memory.store).apply(1, update, actor="orion_review")
    assert (await Catalogue(memory.store).get(1, row["id"]))["version"] == 1


async def test_retained_lookup_and_saved_packet_after_withdrawal(memory, monkeypatch):
    from app.config import settings as _settings
    monkeypatch.setattr(_settings, 'memory_lookup_batches_per_turn', 1)  # exercises exhaustion itself
    row, command = await preference(memory, "Vermilion glaze")
    runtime = MemoryRuntime(memory.store)
    skill = MemoryLookupSkill(runtime, catalogue=Catalogue(memory.store))
    context = memory.context("Vermilion glaze")
    saved = asdict(await runtime.prepare(context))
    args = {"query": "Vermilion", "record_id": row["id"]}
    assert json.loads(await skill.execute(args, context))["version"] == 1
    assert json.loads(await skill.execute(args, context))["retained_lookups"]
    await memory.store.revoke(context, command.evidence[0].source_id)
    assert not json.loads(await skill.execute(args, context))["retained_lookups"]
    restored = await runtime.restore_packet(context, saved)
    assert not restored.blocks and restored.freshness == "unverified"


def test_repeated_quote_needs_unambiguous_offsets():
    item = {"source_id": 5, "quote": "yes", "start": 1, "end": 4}
    with pytest.raises(ValueError, match="Ambiguous"):
        _align_evidence_spans({"evidence": [item]}, 5, "yes / yes", 0, 9)
