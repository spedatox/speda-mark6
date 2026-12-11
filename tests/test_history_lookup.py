import json
import asyncio
from datetime import datetime
from sqlalchemy import select
from app.models.session import Session
from app.models.message import Message
from app.models.client_compat import HiddenMessage,ClientSession
from app.services.memory_store import capture_source
from app.services.memory_runtime import MemoryRuntime
from app.skills.memory_lookup import MemoryLookupSkill
from app.skills.search_history import SearchHistorySkill


async def seed(memory, body, *, owner=1, agent='speda',role='user',stamp=None):
    async with memory.sessions() as db,db.begin():
        session=Session(user_id=owner,agent_id=agent,triggered_by='user',model_used='fixture',title='Archive')
        db.add(session)
        await db.flush()
        message=Message(session_id=session.id,role=role,content=body,
            **({'created_at':stamp} if stamp else {}))
        db.add(message)
        await db.flush()
        source=await capture_source(db,user_id=owner,source_key=f'message:{message.id}',
            content=body if isinstance(body,str) else 'original statement',source_role='owner' if role=='user' else 'quoted',
            session_id=session.id,message_id=message.id)
        return session.id,message.id,source.id


async def test_archive_uses_real_text_owner_agent_scope_and_one_shared_batch(memory):
    _,identity,source=await seed(memory,[{'type':'text','text':'İLAYDA ile bütçeyi konuştuk.'}])
    _,other_owner,_=await seed(memory,'İlayda confidential',owner=2)
    _,other_agent,_=await seed(memory,'İlayda private Sentinel chat',agent='sentinel')
    _,provider_only,_=await seed(memory,[{'type':'_provider_state','text':'İlayda metadata only'}])
    lookup=MemoryLookupSkill(MemoryRuntime(memory.store))
    context=memory.context()
    await memory.store.archive.backfill(1)
    result=json.loads(await SearchHistorySkill(lookup).execute({'query':'What did İlayda and I discuss about the budget?'},context))
    assert result['results'][0]['message_id']==identity
    assert not ({row['message_id'] for row in result['results']} & {other_owner, other_agent, provider_only})
    assert result['results'][0]['source_id']==source
    assert context.memory_budget.lookup_batches==1 and lookup.offered(context)
    assert context.memory_budget.lookup_results
    from app.config import settings
    for _ in range(settings.memory_lookup_batches_per_turn - 1):
        await lookup.execute({'query':'İlayda'},context)
    assert json.loads(await lookup.execute({'query':'İlayda'},context))['status'] == 'budget_exhausted'


async def test_archive_date_range_is_owner_local_and_hidden_originals_remain_retained(memory):
    session,identity,_=await seed(memory,'Original midnight wording',stamp=datetime(2026,10,24,22,10))
    _,outside,_=await seed(memory,'Outside the local date',stamp=datetime(2026,10,24,19))
    lookup=MemoryLookupSkill(MemoryRuntime(memory.store))
    result=json.loads(await lookup.execute({'query':'','corpus':'conversation_history','after':'2026-10-25','before':'2026-10-25'},memory.context()))
    assert [r['message_id'] for r in result['results']]==[identity]
    async with memory.sessions() as db,db.begin():
        db.add(HiddenMessage(session_id=session,message_id=identity,request_id='display-edit'))
    result=json.loads(await lookup.execute({'query':'Original','corpus':'conversation_history'},memory.context()))
    assert all(row['message_id'] != identity for row in result['results'])
    async with memory.sessions() as db: assert await db.get(Message,identity)


async def test_archive_can_search_messages_with_escaped_zero_bytes(memory):
    text = "Lecture briefing\0original tail"
    _, identity, source = await seed(memory, text)
    _, literal, _ = await seed(memory, [{"type": "text", "text": r"Literal \u0000 notation"}])
    lookup = MemoryLookupSkill(MemoryRuntime(memory.store))
    from app.models.memory_serving import MemoryChange

    result = json.loads(await SearchHistorySkill(lookup).execute({"query": "What did the lecture briefing contain?"}, memory.context()))
    assert (result['results'][0]['message_id'], result['results'][0]['text']) == (identity, text)
    assert any(row["message_id"] == literal for row in json.loads(await SearchHistorySkill(lookup).execute(
        {"query": "", "after": "2000-01-01"}, memory.context()))["results"])
    async with memory.sessions() as db:
        assert (await db.get(MemoryChange, source)).content == text


async def test_archive_packing_keeps_cursors_and_assistant_attribution_honest(memory):
    expected=[]
    for index in range(9):
        _,identity,_=await seed(memory,[{'type':'text','text':f'Ledger evidence {index} '+('a'*900)},
            {'type':'_speaker','agent_id':'sentinel'}],role='assistant')
        expected.append(identity)
    lookup=MemoryLookupSkill(MemoryRuntime(memory.store))
    context=memory.context()
    first=json.loads(await lookup.execute({'query':'','after':'2000-01-01','corpus':'conversation_history','limit':8},context))
    assert first['has_more'] and context.memory_budget.used<=context.memory_budget.lookup_limit
    assert all(r['attribution']=='assistant_statement_not_owner_assertion' and r['agent_id']=='sentinel' for r in first['results'])
    second=json.loads(await lookup.execute({'query':'','after':'2000-01-01','corpus':'conversation_history',
        'before_message_id':first['next_before_message_id']},memory.context()))
    assert not ({r['message_id'] for r in first['results']} & {r['message_id'] for r in second['results']})
    assert second['results'][0]['message_id']==max(set(expected)-{r['message_id'] for r in first['results']})


async def test_history_lookup_uses_the_shared_runtime_deadline_after_preparation(memory):
    _, message_id, _ = await seed(memory, "The archive contains the timetable.")
    context = memory.context()
    context.memory_budget.elapsed_seconds = 5.1
    skill = MemoryLookupSkill(MemoryRuntime(memory.store))
    result = json.loads(await skill.execute({"query": "timetable", "corpus": "conversation_history"}, context))
    assert [row["message_id"] for row in result["results"]] == [message_id]
    assert context.memory_budget.lookup_batches == 1


async def test_archive_recovers_an_older_multilingual_passage_and_withholds_hidden_matches(memory):
    target_text = "Lineer cebir sınavı bittiğinde omuzlarımdan büyük bir yük kalktı."
    session, visible, _ = await seed(memory, "Unrelated notes. " * 120 + "\n\n" + target_text, role="assistant")
    for _ in range(28):
        await seed(memory, "The hardware invoice was submitted to the supplier.")
    _, hidden, _ = await seed(memory, target_text, owner=2)
    async with memory.sessions() as db, db.begin():
        db.add(HiddenMessage(session_id=session, message_id=visible, request_id="archive-visibility"))
    while await memory.store.archive.backfill(1):
        pass
    context = memory.context()
    skill = SearchHistorySkill(MemoryLookupSkill(MemoryRuntime(memory.store)))
    args = {"query": "What emotion came after completing the difficult linear algebra test?"}
    guarded = json.loads(await skill.execute(args, context))
    assert all(row["message_id"] not in {visible, hidden} for row in guarded["results"])
    async with memory.sessions() as db, db.begin():
        row = await db.scalar(select(HiddenMessage).where(HiddenMessage.message_id == visible))
        await db.delete(row)
    result = json.loads(await skill.execute(args, memory.context()))
    assert result["results"][0]["message_id"] == visible
    assert target_text in result["results"][0]["text"]
    assert result["results"][0]["offset_in_plain_text"] > 0
    assert result["results"][0]["attribution"] == "assistant_statement_not_owner_assertion"


async def test_semantic_archive_retains_indexed_evidence_when_recent_embedding_stalls(memory, monkeypatch):
    _, indexed, _ = await seed(memory, "The release review recorded the sample handoff.")
    await memory.store.archive.backfill(1)
    query = "What do the release review notes say about passing along the sample?"
    await memory.store.archive.index.embedder.embed_query(query)
    await seed(memory, "A new release review is tomorrow.")

    async def unavailable(_):
        await asyncio.Event().wait()

    monkeypatch.setattr(memory.store.archive.index.embedder, "embed_passages", unavailable)
    skill = MemoryLookupSkill(MemoryRuntime(memory.store, lookup_timeout=1.8))
    result = json.loads(await skill.execute({"query": query, "corpus": "conversation_history"}, memory.context()))
    assert result["status"] == "partial"
    assert result["coverage"] == "index_pending"
    assert result["results"][0]["message_id"] == indexed
