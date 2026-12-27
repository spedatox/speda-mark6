"""Owner-bound Telegram input over Coordinator; no independent turn engine."""
import hmac
import re
import secrets
import time
from uuid import uuid4,uuid5,NAMESPACE_URL
from sqlalchemy import select,update
from app.database import write_session
from app.models.delivery import TelegramOwner,TelegramLink,TelegramInput
from app.models.user import User
from app.models.coordination import Room,CoordinationRun
from app.models.session import Session
from app.schemas.coordination import RoomInput
from app.schemas.llm import ProviderError
from app.services.coordination_budget import CoordinationError,digest


class TelegramGateway:
    def __init__(self,coordinator,deliveries,config,*,iacon_followups=None):
        self.coordinator,self.sessions,self.deliveries,self.config=coordinator,coordinator.sessions,deliveries,config
        self.iacon_followups=iacon_followups

    def agent(self,agent):
        aid=self.coordinator.profiles.canonical(agent)
        if not self.deliveries.token(aid): raise CoordinationError('telegram_unconfigured','No bot is configured for this agent',503)
        return aid

    async def link(self,owner,agent):
        aid=self.agent(agent)
        bot=await self.deliveries.telegram(aid,'getMe',{})
        username=bot.get('username') if isinstance(bot,dict) else None
        if not username or not re.fullmatch(r'[A-Za-z0-9_]{5,32}',username):
            raise CoordinationError('telegram_identity','Telegram bot username could not be verified',503)
        nonce=secrets.token_urlsafe(24)
        async with self.sessions() as db,db.begin():
            await db.execute(update(User).where(User.id==owner).values(name=User.name))
            row=await db.get(TelegramLink,(owner,aid))
            if not row: row=TelegramLink(user_id=owner,agent_id=aid); db.add(row)
            row.nonce_hash=digest(nonce); row.nonce_expires=time.time()+600
            linked=bool(row.chat_id)
        return {'agent_id':aid,'link':'https://t.me/'+username+'?start='+nonce,'linked':linked,'expires_in':600}

    async def status(self,owner):
        async with self.sessions() as db:
            links={r.agent_id:r for r in await db.scalars(select(TelegramLink).where(TelegramLink.user_id==owner))}
            principal=await db.get(TelegramOwner,owner)
        agents=[p['agent_id'] for p in self.coordinator.profiles.roster() if self.deliveries.token(p['agent_id'])]
        return {'configured':bool(agents),'mode':'webhook','owner_linked':bool(principal),
            'bots':[{'agent_id':aid,'linked':aid in links and bool(links[aid].chat_id)} for aid in agents]}

    async def disconnect(self,owner,agent):
        aid=self.coordinator.profiles.canonical(agent)
        async with self.sessions() as db,db.begin():
            await db.execute(update(TelegramLink).where(TelegramLink.user_id==owner,TelegramLink.agent_id==aid).values(
                chat_id=None,nonce_hash=None,nonce_expires=0,version=TelegramLink.version+1))
        return {'agent_id':aid,'linked':False}

    async def receive(self,owner,agent,event):
        aid=self.agent(agent)
        if aid == "orion" and self.iacon_followups and self.iacon_followups.matches_native(event):
            from types import SimpleNamespace
            callback = event.get("callback_query") or {}
            try:
                result = await self.iacon_followups.receive(
                    SimpleNamespace(user_id=owner, timezone=self.config.owner_timezone), event, native=True)
            except ValueError as exc:
                async with self.sessions() as db: principal = await db.get(TelegramOwner, owner)
                if not callback.get("id") or not principal or principal.sender_id != callback.get("from", {}).get("id"):
                    raise CoordinationError("iacon_telegram_reply", str(exc), 422) from exc
                await self.settle_button(aid, callback, "This question can no longer be answered here.", None)
                return {"accepted": False, "status": "iacon_telegram_reply", "detail": str(exc)}
            if callback.get("id"):
                feedback = {"accepted": "Got it", "stale_reply": "This question was already settled.",
                    "snoozed": "I'll ask again in a week.", "muted": "I'll stop asking about this."}
                await self.settle_button(aid, callback, feedback.get(result["status"], "Got it"),
                    None if result["status"] == "stale_reply" else self.pressed_label(callback))
            return {"accepted": True, **result}
        if event.get('callback_query'): return await self.callback(owner,aid,event)
        update_id=event.get('update_id')
        message=event.get('message')
        if type(update_id) is not int or update_id<0 or not isinstance(message,dict):
            raise CoordinationError('telegram_update','A new text message update is required',422)
        sender=message.get('from',{}).get('id'); chat=message.get('chat',{})
        if type(sender) is not int or chat.get('type')!='private' or chat.get('id')!=sender or message.get('from',{}).get('is_bot'):
            raise CoordinationError('telegram_scope','Only the linked owner in a private chat is accepted',403)
        if message.get('forward_origin') or message.get('sender_chat'):
            return {'accepted':False,'status':'forwarded_material','detail':'Send an owner instruction with any quoted material separately.'}
        text=message.get('text','')
        if not isinstance(text,str) or not text.strip() or len(text)>8000:
            return {'accepted':False,'status':'unsupported_message','detail':'Send text up to 8000 characters.'}
        reply_context=None
        reference=message.get('reply_to_message')
        if isinstance(reference,dict) and reference.get('chat',{}).get('id')==sender:
            quoted=reference.get('text') or reference.get('caption')
            if isinstance(quoted,str) and quoted.strip():
                reply_context={'text':quoted[:4000], 'speaker':'bot' if reference.get('from',{}).get('is_bot') else 'owner'}
        return await self.accept_text(owner,aid,sender,update_id,text,reply_context)

    async def accept_text(self,owner,aid,sender,update_id,text,reply_context):
        paired=False
        identity=uuid5(NAMESPACE_URL,f'speda:telegram:{aid}:{update_id}').hex
        async with write_session(self.sessions) as db:
            await db.execute(update(User).where(User.id==owner).values(name=User.name))
            principal=await db.get(TelegramOwner,owner)
            configured=self.config.telegram_owner_id
            if (principal and principal.sender_id!=sender) or (configured and configured!=sender):
                raise CoordinationError('telegram_owner','Sender is not the configured owner',403)
            link=await db.get(TelegramLink,(owner,aid))
            start=re.fullmatch(r'/start(?:@[A-Za-z0-9_]+)?\s+([A-Za-z0-9_-]{20,64})',text.strip())
            if start:
                if not link or not link.nonce_hash or link.nonce_expires<time.time() or not hmac.compare_digest(link.nonce_hash,digest(start.group(1))):
                    raise CoordinationError('telegram_nonce','Use a fresh pairing link from authenticated Settings',403)
                if not principal: db.add(TelegramOwner(user_id=owner,sender_id=sender))
                link.chat_id=sender; link.version+=1; link.nonce_hash=None; link.nonce_expires=0
                paired=True
            else:
                if not principal or not link or link.chat_id!=sender:
                    raise CoordinationError('telegram_unlinked','Pair this bot from authenticated Settings first',403)
                from app.core.runtime_state import get_telegram_cutover_offset
                if update_id < get_telegram_cutover_offset(aid):
                    return {'accepted':True,'status':'historical_update_retained','duplicate':True}
                prior=await db.get(TelegramInput,(aid,update_id))
                input_data={'sender':sender,'chat':sender,'text':text}
                fingerprint=digest({**input_data,'reply_context':reply_context}) if reply_context else digest(input_data)
                if prior:
                    legacy_match=prior.reply_context is None and prior.request_hash==digest(input_data)
                    if prior.user_id!=owner or (prior.request_hash!=fingerprint and not legacy_match):
                        raise CoordinationError('input_conflict','This Telegram update identity belongs to different input')
                    room_id=prior.room_id
                    model=prior.model
                    reply_context=prior.reply_context
                    saved=await db.scalar(select(CoordinationRun).where(CoordinationRun.user_id==owner,
                        CoordinationRun.room_id==prior.room_id,CoordinationRun.input_id==identity))
                    if saved:
                        prior.run_id=saved.id
                        return {'accepted':True,'run_id':saved.id,'status':saved.status,'duplicate':True}
                else:
                    if not link.room_id:
                        session=Session(user_id=owner,agent_id=aid,triggered_by='user',model_used='unassigned',title='Telegram · '+aid)
                        db.add(session); await db.flush()
                        room=Room(id=uuid4().hex,user_id=owner,session_id=session.id,title=session.title,lead=aid,members=[aid])
                        db.add(room); await db.flush(); link.room_id=room.id
                    room_id=link.room_id
                    _,document=await self.coordinator.policy.snapshot(owner)
                    model=document.telegram_models.get(aid)
                    db.add(TelegramInput(agent_id=aid,update_id=update_id,user_id=owner,request_hash=fingerprint,
                        room_id=room_id,text=text,model=model,reply_context=reply_context))
        if paired: return {'accepted':True,'status':'linked','agent_id':aid}
        payload={'channel':'telegram','agent_id':aid,'update_id':update_id}
        if reply_context:
            payload['telegram_reply']=reply_context
        result=await self.coordinator.start(owner,room_id,RoomInput(input_id=identity,message=text,agent_id=aid,model=model),
            origin='user',output_mode='push',trigger_payload=payload,client_context={'platform':'telegram'})
        async with write_session(self.sessions) as db:
            await db.execute(update(TelegramInput).where(TelegramInput.agent_id==aid,TelegramInput.update_id==update_id,
                TelegramInput.user_id==owner).values(run_id=result['run_id']))
        return {'accepted':True,**result}

    async def callback(self,owner,agent,event):
        callback=event.get('callback_query',{})
        message=callback.get('message',{})
        sender=callback.get('from',{}).get('id'); chat=message.get('chat',{})
        async with self.sessions() as db: principal=await db.get(TelegramOwner,owner)
        if not principal or principal.sender_id!=sender or chat.get('id')!=sender or chat.get('type')!='private':
            raise CoordinationError('telegram_owner','Callback does not belong to the linked owner',403)
        match=re.fullmatch(r'rm:(\d+):(\d+):(\d+)',callback.get('data',''))
        reminders=getattr(self.coordinator,'reminders',None)
        if not match or not reminders:
            # A button from an older system or a retired question. Telegram keeps the
            # spinner and redelivers until it is acknowledged, so it is always settled.
            await self.settle_button(agent,callback,'This button is from an older question and no longer works.',None)
            return {'accepted':False,'status':'telegram_callback'}
        cycle,version,index=map(int,match.groups())
        try:
            result=await reminders.answer(owner,cycle,'','telegram',expected_version=version,
                callback=(agent,sender,message.get('message_id'),index))
        except CoordinationError as exc:
            await self.settle_button(agent,callback,'This question has changed or closed; it can no longer be answered.',None)
            return {'accepted':False,'status':exc.code}
        if result.get('status')=='snoozed':
            # The real answers stay usable during the pause; only the snooze button goes.
            rows=((callback.get('message') or {}).get('reply_markup') or {}).get('inline_keyboard') or []
            keep=[kept for row in rows if (kept:=[b for b in row if b.get('callback_data')!=callback.get('data')])]
            again='\u23f0 '+result['again_at']
            await self.settle_button(agent,callback,again,f"{self.pressed_label(callback) or ''} {again}".strip(),keep=keep)
            return {'accepted':True,**result}
        answered=result.get('status')=='answered' and result.get('via')=='telegram'
        await self.settle_button(agent,callback,'Got it' if answered else 'This question was already closed.',
            self.pressed_label(callback) if answered else None)
        return {'accepted':True,**result}

    @staticmethod
    def pressed_label(callback):
        data=callback.get('data')
        for row in ((callback.get('message') or {}).get('reply_markup') or {}).get('inline_keyboard') or []:
            for button in row:
                if isinstance(button,dict) and button.get('callback_data')==data:
                    return str(button.get('text') or '')[:64] or None
        return None

    async def settle_button(self,agent,callback,toast,answer,keep=()):
        """Stop the spinner, then take the buttons off so the question reads as answered."""
        try:
            await self.deliveries.telegram(agent,'answerCallbackQuery',{'callback_query_id':callback['id'],'text':toast[:200]})
        except (ProviderError,TimeoutError,KeyError):
            pass  # The answer is committed even when the acknowledgement is unavailable.
        message=callback.get('message') or {}
        chat=(message.get('chat') or {}).get('id'); identity=message.get('message_id')
        if not chat or not identity: return
        text=message.get('text')
        try:
            if answer and isinstance(text,str) and text and len(text)+len(answer)<4000:
                await self.deliveries.telegram(agent,'editMessageText',{'chat_id':chat,'message_id':identity,
                    'text':f'{text}\n\n→ {answer}','entities':message.get('entities') or [],
                    **({'reply_markup':{'inline_keyboard':list(keep)}} if keep else {})})
            else:
                await self.deliveries.telegram(agent,'editMessageReplyMarkup',{'chat_id':chat,'message_id':identity,
                    'reply_markup':{'inline_keyboard':list(keep)}})
        except (ProviderError,TimeoutError):
            pass  # Too old to edit (48h) or already edited: the toast already told the owner.

    async def drain(self,owner,limit=8):
        async with self.sessions() as db:
            rows=list(await db.scalars(select(TelegramInput).where(TelegramInput.user_id==owner,
                TelegramInput.run_id.is_(None)).limit(max(1,min(limit,8)))))
            principal=await db.get(TelegramOwner,owner)
        if not principal: return {'inputs':[]}
        results=[]
        for row in rows:
            try:
                results.append(await self.accept_text(owner,self.agent(row.agent_id),principal.sender_id,
                    row.update_id,row.text,row.reply_context))
            except CoordinationError as exc: results.append({'accepted':False,'status':exc.code})
        return {'inputs':results}
