# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from app.skills.base import Skill


class RemindersSkill(Skill):
    name='reminders'
    deferred=True
    memoize=False
    search_keywords='reminder ask nag confirm taken done medication followup'
    description=('Open, inspect and answer persistent owner-authorized reminder questions. '
        'An ask queues one exact question with buttons; n8n alone drives bounded re-asks, without model calls. '
        'options are answers that close the question. Anything meaning later belongs in snooze_label, never in options: '
        'that button postpones the question by snooze_minutes (30 by default) and then the repeats start over. '
        'reword replaces the text of the next asks of an open question. '
        'Use list and an explicit cycle_id before answering; an ambiguous yes must not close an arbitrary question. '
        'Returns queued, already_open, delivery_unknown or an attributed answer; uncertain sends are held.')
    input_schema={'type':'object','properties':{'action':{'type':'string','enum':['ask','list','answer','history','reword']},
        'reminder_id':{'type':'string','maxLength':64},'text':{'type':'string','minLength':1,'maxLength':2000},
        'options':{'type':'array','items':{'type':'string','minLength':1,'maxLength':24},'maxItems':6},
        'every_minutes':{'type':'integer','minimum':1,'maximum':1440},'max_asks':{'type':'integer','minimum':1,'maximum':200},
        'snooze_label':{'type':'string','maxLength':40},'snooze_minutes':{'type':'integer','minimum':1,'maximum':1440},
        'cycle_id':{'type':'integer','minimum':1},'expected_version':{'type':'integer','minimum':1},
        'answer':{'type':'string','minLength':1,'maxLength':64}},'required':['action'],'additionalProperties':False}

    async def execute(self,args,context):
        service=getattr(context.coordination,'reminders',None)
        if not service or context.task_role=='worker': return '{"status":"unavailable"}'
        await context.coordination.ensure_active(context)
        action=args['action']; owner=context.user_id
        if action in {'list','history'}: return json.dumps({action:await service.list(owner,context.agent_id,history=action=='history',reminder_id=args.get('reminder_id',''))},ensure_ascii=False)
        if action=='reword':
            if not args.get('cycle_id') or not args.get('expected_version') or not args.get('text'):
                return '{"status":"needs_information","detail":"cycle_id, expected_version and text are required."}'
            result=await service.reword(owner,context.agent_id,args['cycle_id'],args['text'],args['expected_version'])
        elif action=='answer':
            if context.triggered_by!='user': return '{"status":"rejected","detail":"An answer requires the owner or a bound owner button."}'
            if not args.get('cycle_id') or not args.get('expected_version') or not args.get('answer'):
                return '{"status":"needs_information","detail":"List questions and select cycle_id, expected_version and an offered answer."}'
            result=await service.answer(owner,args['cycle_id'],args['answer'],'owner_chat:'+context.request_id,expected_version=args['expected_version'])
        else:
            identity=args.get('reminder_id')
            if not identity or not args.get('text'): return '{"status":"needs_information","detail":"reminder_id and text are required."}'
            settings=('options','every_minutes','max_asks','snooze_label','snooze_minutes')
            raw={k:v for k,v in args.items() if k in settings}
            if context.triggered_by!='user':
                # The owner's stored settings win; an automation without any may still ask.
                from app.models.automation import Automation
                from sqlalchemy import select
                async with service.sessions() as db:
                    row=await db.scalar(select(Automation).where(Automation.user_id==owner,Automation.public_key==context.trigger_payload.get('automation_key','')))
                if row and row.spec.get('reminder_id')==identity:
                    raw.update({k:row.spec[k] for k in settings if k in row.spec})
            result=await service.ask(owner,context.agent_id,identity,{'text':args['text'],**raw},
                origin_run=getattr(context,'run_id',None))
            await service.deliveries.drain(owner)
        return json.dumps(result,ensure_ascii=False)
