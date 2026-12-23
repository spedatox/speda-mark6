from datetime import datetime,timezone
import pytest
from app.services.reminders import Reminders
from app.services.coordination_budget import CoordinationError
from app.schemas.llm import ProviderError
from tests.test_delivery import channel,pair,event


async def test_tick_owner_clock_buttons_and_bound_answer_stop_pending_reasks(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery); bits.coordinator.reminders=reminders
    await pair(gateway)
    await reminders.save(1,'evening',{'text':'Did you take the supplement?','agent':'sentinel','at':'21:00','options':['taken','skipped'],'max_asks':2,'every_minutes':5})
    early=datetime(2026,10,26,17,59,tzinfo=timezone.utc).timestamp()
    due=early+60
    assert (await reminders.tick(1,'sentinel',now=early))['skipped']==['evening']
    assert len((await reminders.tick(1,'sentinel',now=due))['queued'])==1
    assert not (await reminders.tick(1,'sentinel',now=due+600))['queued']
    await delivery.drain(1)
    sent=[c for c in calls if c[1]=='sendMessage'][-1]
    button=sent[2]['reply_markup']['inline_keyboard'][0][0]['callback_data']
    row=(await reminders.list(1))[0]
    assert row['asks']==1
    assert len((await reminders.tick(1,'sentinel',now=due+600))['queued'])==1
    remote=(await delivery.list(1))[-1]['remote_id']
    callback={'update_id':15,'callback_query':{'from':{'id':12345678901},'data':button,
        'message':{'message_id':int(remote),'chat':{'id':12345678901,'type':'private'}}}}
    result=await gateway.receive(1,'sentinel',callback)
    assert result['status']=='answered' and result['answer']=='taken'
    await delivery.drain(1)
    assert len([c for c in calls if c[1]=='sendMessage'])==1
    assert (await gateway.receive(1,'sentinel',callback))['answer']=='taken'
    assert not (await reminders.tick(1,'sentinel',now=due+1200))['queued']
    assert not bits.client.calls
    await bits.coordinator.shutdown()


async def test_unknown_reminder_send_holds_same_day_and_rejects_other_owner(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery); bits.coordinator.reminders=reminders
    await pair(gateway)
    now=datetime(2026,10,26,18,tzinfo=timezone.utc).timestamp()
    first=await reminders.ask(1,'sentinel','question',{'text':'Ready?','max_asks':3},now=now)
    sends=0
    async def lost(*args):
        nonlocal sends
        sends+=1
        raise ProviderError('unknown','Lost acknowledgement')
    delivery.telegram=lost
    await delivery.drain(1)
    assert (await reminders.ask(1,'sentinel','question',{'text':'Different wording'},now=now+600))['status']=='already_open'
    assert not (await reminders.tick(1,'sentinel',now=now+600))['queued']
    assert len(await reminders.list(1))==1 and sends==1
    with pytest.raises(CoordinationError): await reminders.answer(2,first['cycle_id'],'done','owner_api')
    await reminders.answer(1,first['cycle_id'],'done','owner_api',expected_version=1)
    assert (await reminders.list(1,history=True))[0]['via']=='owner_api'
    await bits.coordinator.shutdown()


async def test_unanswered_or_unconfirmed_cycle_never_silences_later_days(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery); bits.coordinator.reminders=reminders
    await pair(gateway)
    await reminders.save(1,'evening',{'text':'Did you train?','agent':'sentinel','max_asks':50,'every_minutes':5})
    now=datetime(2026,10,26,18,tzinfo=timezone.utc).timestamp()
    assert len((await reminders.tick(1,'sentinel',now=now))['queued'])==1
    async def lost(*args): raise ProviderError('unknown','Lost acknowledgement')
    real,delivery.telegram=delivery.telegram,lost
    await delivery.drain(1)
    assert (await delivery.list(1))[-1]['status']=='unknown'
    delivery.telegram=real
    for day in range(1,4):
        result=await reminders.tick(1,'sentinel',now=now+day*86400)
        assert len(result['queued'])==1, day
        await delivery.drain(1)
    history=await reminders.list(1,history=True,reminder_id='evening')
    assert [r['status'] for r in history]==['expired']*3
    assert len(await reminders.list(1))==1
    assert len([c for c in calls if c[1]=='sendMessage'])==3
    await bits.coordinator.shutdown()


async def test_ambiguous_answer_and_superseded_definition_never_close_wrong_cycle(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery)
    await pair(gateway)
    for identity in ('one','two'):
        await reminders.save(1,identity,{'text':identity,'agent':'sentinel'})
    await reminders.tick(1,'sentinel')
    with pytest.raises(CoordinationError,match='Select one'): await reminders.answer(1,0,'done','owner_api')
    await reminders.save(1,'one',{'text':'Revised one','agent':'sentinel','expected_version':1})
    await delivery.drain(1)
    assert len([c for c in calls if c[1]=='sendMessage'])==1
    assert {r['status'] for r in await delivery.list(1)}=={'accepted','cancelled'}
    await bits.coordinator.shutdown()


async def test_every_owner_button_is_acknowledged_and_answered_question_shows_the_answer(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery); bits.coordinator.reminders=reminders
    await pair(gateway)
    owner=12345678901
    # A button left by an older system used to answer 422 forever: Telegram kept the spinner and redelivered.
    legacy={'update_id':20,'callback_query':{'id':'old','from':{'id':owner},'data':'aldim',
        'message':{'message_id':5,'chat':{'id':owner,'type':'private'},'text':'Did you take it?'}}}
    result=await gateway.receive(1,'sentinel',legacy)
    assert result=={'accepted':False,'status':'telegram_callback'}
    assert [c[1] for c in calls[-2:]]==['answerCallbackQuery','editMessageReplyMarkup']
    await reminders.save(1,'evening',{'text':'Did you take the supplement?','agent':'sentinel','options':['taken','skipped']})
    await reminders.tick(1,'sentinel',now=datetime(2026,10,26,18,0,tzinfo=timezone.utc).timestamp())
    await delivery.drain(1)
    sent=[c for c in calls if c[1]=='sendMessage'][-1]
    remote=(await delivery.list(1))[-1]['remote_id']
    press={'update_id':21,'callback_query':{'id':'new','from':{'id':owner},
        'data':sent[2]['reply_markup']['inline_keyboard'][0][0]['callback_data'],
        'message':{'message_id':int(remote),'chat':{'id':owner,'type':'private'},'text':sent[2]['text'],
                   'reply_markup':sent[2]['reply_markup']}}}
    assert (await gateway.receive(1,'sentinel',press))['answer']=='taken'
    assert calls[-1][1]=='editMessageText' and calls[-1][2]['text']=='Did you take the supplement?\n\n→ taken'
    await bits.coordinator.shutdown()


async def test_a_tick_a_moment_early_still_repeats_on_schedule(memory):
    bits,gateway,delivery,calls=await channel(memory)
    reminders=Reminders(bits.coordinator,delivery); bits.coordinator.reminders=reminders
    await pair(gateway)
    await reminders.save(1,'evening',{'text':'Did you take it?','agent':'sentinel','every_minutes':5,'max_asks':3})
    now=datetime(2026,10,26,18,tzinfo=timezone.utc).timestamp()
    assert len((await reminders.tick(1,'sentinel',now=now+1.5))['queued'])==1
    await delivery.drain(1)
    assert not (await reminders.tick(1,'sentinel',now=now+240))['queued']
    assert len((await reminders.tick(1,'sentinel',now=now+300.2))['queued'])==1
    await bits.coordinator.shutdown()
