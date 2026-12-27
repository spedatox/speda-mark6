"""When an agent may ring the owner's phone (BRIDGE_DESIGN §15.1).

Agents judge importance differently, so none of them decides alone that something is
important. A call needs the owner's request, one of the owner's rules, a named emergency,
or a deadline the owner has already been messaged about and has not reacted to. Whether
two calls are about the same matter is the agent's judgement, but it cannot call before
it has been shown the calls every agent made lately and how the owner took them.
"""
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from app.database import write_session
from app.models.calls import AgentCall, CallRule
from app.models.user import User
from app.services.coordination_budget import digest

logger = logging.getLogger(__name__)

HELD_CALL = 'held_call'
REVIEW_DAYS = 7          # calls an agent has to look at before making another
LESSON_DAYS = 90         # reactions that keep teaching
MIN_NOTICE = timedelta(minutes=10)      # the message gets at least this long to be seen
TICK = timedelta(minutes=6)             # how late the tick may notice that a call is due
LEAD = timedelta(minutes=30)            # ring this long before the deadline
MAX_HOLD = timedelta(hours=24)
MAX_RULES = 40
# Rows that reached, or may still reach, the owner's phone.
RINGS = ('waiting', 'checking', 'ringing', 'answered', 'declined', 'missed', 'busy', 'not_reached', 'unknown')
CHECK_FIRST = (
    'Earlier you messaged the owner about the matter below and they have not written to anyone since. Check with your '
    'tools whether it is still open and still worth a call before the deadline. If so, call them now with device_call, '
    'reason `deadline`. If it is settled or no longer matters, do nothing. The owner does not see what you write here.')


def in_quiet_hours(hour, start, end):
    """Hours from start up to end, which may cross midnight. Equal values mean no quiet hours."""
    return start <= hour < end if start <= end else hour >= start or hour < end


def aware(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def naive(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


class Refused(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


class Calls:
    def __init__(self, sessions, config, admissions=None):
        self.sessions, self.config, self.admissions = sessions, config, admissions

    def quiet(self, moment=None):
        zone = ZoneInfo(self.config.owner_timezone)
        return in_quiet_hours((moment or datetime.now(timezone.utc)).astimezone(zone).hour,
                              self.config.agent_calls_quiet_start, self.config.agent_calls_quiet_end)

    def local(self, value):
        return aware(value).astimezone(ZoneInfo(self.config.owner_timezone)).strftime('%Y-%m-%d %H:%M') if value else None

    @staticmethod
    async def _lock(db, owner):
        """One decision at a time per owner, so two agents cannot both ring about one thing."""
        await db.execute(update(User).where(User.id == owner).values(name=User.name))

    # ── the owner's rules ───────────────────────────────────────────────────

    async def rules(self, owner):
        async with self.sessions() as db:
            return list(await db.scalars(select(CallRule).where(CallRule.user_id == owner, CallRule.active.is_(True))
                                         .order_by(CallRule.created_at)))

    async def save_rule(self, owner, agent, words, *, once, at_night, run_id=None):
        async with write_session(self.sessions) as db:
            await self._lock(db, owner)
            active = list(await db.scalars(select(CallRule).where(CallRule.user_id == owner, CallRule.active.is_(True))))
            if len(active) >= MAX_RULES:
                raise Refused('too_many_rules', f'There are already {MAX_RULES} call rules. End some with the owner first.')
            row = CallRule(id=uuid4().hex[:12], user_id=owner, agent_id=agent, words=words, once=once,
                           at_night=at_night, source_run_id=run_id)
            db.add(row)
        return row

    async def end_rule(self, owner, rule_id):
        async with write_session(self.sessions) as db:
            row = await db.get(CallRule, rule_id)
            if row is None or row.user_id != owner:
                raise Refused('not_found', 'There is no such call rule.')
            if row.active:
                row.active, row.ended_at = False, datetime.utcnow()
        return row

    # ── what the owner thought of a call ────────────────────────────────────

    async def react(self, owner, call_id, reaction, comment=''):
        async with write_session(self.sessions) as db:
            row = await db.get(AgentCall, call_id)
            if row is None or row.user_id != owner or row.reason == 'feedback':
                raise Refused('not_found', 'There is no such call.')
            row.reaction, row.updated_at = reaction, datetime.utcnow()
            if comment:
                row.comment = comment[:500]
        return row

    async def should_have_called(self, owner, agent, matter, comment=''):
        async with write_session(self.sessions) as db:
            row = AgentCall(id=uuid4().hex[:12], user_id=owner, agent_id=agent, reason='feedback', matter=matter[:300],
                            status='feedback', reaction='missing', comment=comment[:500])
            db.add(row)
        return row

    # ── deciding ────────────────────────────────────────────────────────────

    @staticmethod
    def _recent(owner, now):
        return select(AgentCall).where(AgentCall.user_id == owner, AgentCall.reason.not_in(['asked', 'feedback']),
            AgentCall.status.in_(RINGS), AgentCall.created_at > now - timedelta(days=REVIEW_DAYS)
            ).order_by(AgentCall.created_at.desc(), AgentCall.id).limit(12)

    async def _reviewed(self, db, owner, args, now, own=None):
        """The agent has seen the newest call, and says how this one relates to it."""
        recent = [c for c in await db.scalars(self._recent(owner, now)) if c.id != own]
        if not recent:
            return None
        if args.get('last_call_seen') != recent[0].id:
            raise Refused('check_first', 'Not called yet. Compare your matter with these recent calls from all agents. '
                'If one was about the same matter, call again only if something has changed since, and pass its id as '
                '`earlier_call` with `changed`. Otherwise pass `earlier_call` "none". In both cases repeat the call with '
                f'`last_call_seen` "{recent[0].id}". If the owner did not want a call like this, send a message instead.',
                recent_calls=[self.view(c) for c in recent])
        earlier = args.get('earlier_call')
        if not earlier:
            raise Refused('earlier_call_required', 'Say which recent call was about the same matter in `earlier_call`, or "none".')
        if earlier == 'none':
            return None
        same = await db.get(AgentCall, earlier)
        if same is None or same.user_id != owner:
            raise Refused('unknown_call', '`earlier_call` is not one of the recent calls.')
        if not str(args.get('changed') or '').strip():
            raise Refused('nothing_changed', 'The owner was already called about this and nothing has changed. Do not call again.')
        if same.reaction == 'unwanted' and args['reason'] == 'deadline':
            raise Refused('unwanted', 'The owner said they do not want calls about this. Send a message instead.')
        return same.id

    async def _rule(self, db, owner, args):
        rule = await db.get(CallRule, str(args.get('rule_id') or ''))
        if rule is None or rule.user_id != owner or not rule.active:
            raise Refused('no_such_rule', 'Reason `rule` needs the id of one of the owner\'s active call rules. '
                          'Without one, send a normal message.')
        if self.quiet() and not rule.at_night:
            raise Refused('quiet_hours', 'It is quiet hours and this rule does not ring at night. Send a normal message instead.')
        return rule

    async def check(self, context, args):
        """Raise Refused unless this call may ring now. Reads only, so it runs before a recording is paid for."""
        now = datetime.utcnow()
        held = self.held_id(context)
        async with self.sessions() as db:
            if args['reason'] == 'asked':
                return
            if args['reason'] == 'rule':
                await self._rule(db, context.user_id, args)
            if args['reason'] == 'deadline':
                row = await db.get(AgentCall, held) if held else None
                if row is None or row.user_id != context.user_id or row.status not in {'waiting', 'checking'}:
                    raise Refused('not_held', 'This call is no longer waiting. Do not call.')
                if row.deadline <= now or self.quiet():
                    raise Refused('too_late', 'The deadline has passed or quiet hours have begun. Do not call.')
            await self._reviewed(db, context.user_id, args, now, held)

    @staticmethod
    def held_id(context):
        payload = context.trigger_payload or {}
        return payload.get('call_id') if payload.get('type') == HELD_CALL else None

    async def begin(self, context, args, operation_id):
        """Record the call that is about to ring. Repeats the check, because another agent may have called meanwhile."""
        now, held = datetime.utcnow(), self.held_id(context)
        async with write_session(self.sessions) as db:
            await self._lock(db, context.user_id)
            prior = await db.scalar(select(AgentCall).where(AgentCall.operation_id == operation_id))
            if prior:
                return prior
            rule = earlier = None
            if args['reason'] == 'rule':
                rule = await self._rule(db, context.user_id, args)
            if args['reason'] != 'asked':
                earlier = await self._reviewed(db, context.user_id, args, now, held)
            row = await db.get(AgentCall, held) if args['reason'] == 'deadline' else None
            if row is None:
                row = AgentCall(id=uuid4().hex[:12], user_id=context.user_id, agent_id=context.agent_id,
                                run_id=context.run_id, reason=args['reason'], created_at=now,
                                matter=(args.get('matter') or args['message'])[:300])
                db.add(row)
            row.operation_id, row.status, row.updated_at = operation_id, 'ringing', now
            row.message, row.earlier_call, row.rule_id = args['message'], earlier, rule.id if rule else None
            if rule and rule.once:
                rule.active, rule.ended_at = False, now
        return row

    async def hold(self, context, args):
        """An agent's own idea: the run's message goes first, the call only follows if the owner stays silent."""
        now = datetime.now(timezone.utc)
        try:
            deadline = datetime.fromisoformat(str(args.get('deadline') or '').replace('Z', '+00:00'))
        except ValueError:
            deadline = None
        if deadline is None or deadline.tzinfo is None or not str(args.get('loss') or '').strip():
            raise Refused('deadline_required', 'Give `deadline` with a UTC offset and `loss`: what the owner loses if they '
                          'only see your message later. If you cannot name both, it is not worth a call. Send a message.')
        if deadline <= now + MIN_NOTICE + TICK:
            raise Refused('too_late', 'There is no time left to message first and call afterwards. Send the message now.')
        call_at = max(now + MIN_NOTICE, deadline - LEAD)
        if call_at > now + MAX_HOLD:
            raise Refused('too_early', 'The deadline is more than a day away. Send a message; that is soon enough.')
        if self.quiet(call_at):
            raise Refused('quiet_hours', 'The call would fall in quiet hours. Send a message and say what is at stake.')
        async with write_session(self.sessions) as db:
            await self._lock(db, context.user_id)
            earlier = await self._reviewed(db, context.user_id, args, datetime.utcnow())
            row = AgentCall(id=uuid4().hex[:12], user_id=context.user_id, agent_id=context.agent_id, run_id=context.run_id,
                reason='deadline', matter=args['matter'][:300], loss=args['loss'][:500], message=args['message'],
                status='waiting', call_at=naive(call_at), deadline=naive(deadline), earlier_call=earlier)
            db.add(row)
        return row

    # ── held calls coming due (n8n's reminder tick is the clock) ────────────

    async def tick(self, owner):
        now, started = datetime.utcnow(), 0
        async with write_session(self.sessions) as db:
            # Looked into again and not called: the agent found it settled.
            await db.execute(update(AgentCall).where(AgentCall.user_id == owner, AgentCall.status == 'checking',
                AgentCall.updated_at < now - timedelta(minutes=30)).values(status='dropped', updated_at=now))
        async with self.sessions() as db:
            due = list(await db.scalars(select(AgentCall).where(AgentCall.user_id == owner, AgentCall.status == 'waiting',
                AgentCall.call_at <= now).order_by(AgentCall.call_at).limit(8)))
        for row in due:
            status = await self._still_silent(row, now)
            if status == 'checking':
                from app.schemas.trigger import TriggerRequest
                try:
                    # The identity makes a repeated tick find the same run instead of starting a second one.
                    await self.admissions.start(owner, row.agent_id, TriggerRequest(output_mode='silent',
                        idempotency_key=digest([HELD_CALL, row.id]), payload={'job': 'Before calling you', 'type': HELD_CALL,
                            'call_id': row.id, 'instructions': CHECK_FIRST, 'matter': row.matter, 'at_stake': row.loss,
                            'deadline': self.local(row.deadline), 'messaged_at': self.local(row.created_at)}))
                    started += 1
                except Exception:  # noqa: BLE001 — stays waiting, so the next tick tries again until the deadline
                    logger.warning('held_call_start_failed', extra={'call': row.id}, exc_info=True)
                    continue
            async with write_session(self.sessions) as db:
                await db.execute(update(AgentCall).where(AgentCall.id == row.id, AgentCall.status == 'waiting').values(
                    status=status, updated_at=datetime.utcnow()))
        return {'due': len(due), 'started': started}

    async def _still_silent(self, row, now):
        from app.models.coordination import CoordinationRun
        from app.models.delivery import Delivery
        async with self.sessions() as db:
            if await db.scalar(select(CoordinationRun.id).where(CoordinationRun.user_id == row.user_id,
                    CoordinationRun.created_at > row.created_at,
                    CoordinationRun.policy['origin'].as_string() == 'user').limit(1)):
                return 'seen'
            # No message went out, so the agent itself did not find it worth telling.
            messaged = await db.scalar(select(Delivery.id).where(Delivery.run_id == row.run_id).limit(1))
        return 'checking' if messaged and row.deadline > now and not self.quiet() else 'dropped'

    # ── how it ended ────────────────────────────────────────────────────────

    @staticmethod
    async def settle(db, operation_id, result, *, silent='not_reached'):
        """Save the phone's report. A key pressed at the end is the owner's verdict on the call."""
        row = await db.scalar(select(AgentCall).where(AgentCall.operation_id == operation_id))
        if row is None or row.status != 'ringing':
            return
        outcome = (result or {}).get('outcome')
        row.status = outcome if outcome in {'answered', 'declined', 'missed', 'busy'} else 'failed' if result else silent
        row.updated_at = datetime.utcnow()
        if row.status == 'failed' and row.rule_id:
            # It never rang, so a one-time rule is not used up.
            rule = await db.get(CallRule, row.rule_id)
            if rule and rule.once and rule.ended_at and rule.ended_at >= row.created_at:
                rule.active, rule.ended_at = True, None
        verdict = [k for k in str((result or {}).get('keys') or '') if k in '12']
        if verdict and row.reason != 'asked':
            row.reaction = 'wanted' if verdict[-1] == '1' else 'unwanted'

    # ── what agents and the owner see ───────────────────────────────────────

    def view(self, row):
        out = {'id': row.id, 'agent': row.agent_id, 'at': self.local(row.created_at), 'reason': row.reason,
               'matter': row.matter, 'status': row.status, 'reaction': row.reaction or None}
        if row.comment:
            out['comment'] = row.comment
        if row.status == 'waiting':
            out['calls_at'] = self.local(row.call_at)
        return out

    @staticmethod
    def rule_view(row):
        return {'id': row.id, 'words': row.words, 'once': row.once, 'at_night': row.at_night, 'agent': row.agent_id}

    async def overview(self, owner, limit=20):
        async with self.sessions() as db:
            rows = list(await db.scalars(select(AgentCall).where(AgentCall.user_id == owner)
                                         .order_by(AgentCall.created_at.desc(), AgentCall.id).limit(limit)))
        return {'rules': [self.rule_view(r) for r in await self.rules(owner)], 'calls': [self.view(r) for r in rows]}

    async def lessons(self, owner, limit=10):
        async with self.sessions() as db:
            return [self.view(r) for r in await db.scalars(select(AgentCall).where(AgentCall.user_id == owner,
                AgentCall.reaction != '', AgentCall.created_at > datetime.utcnow() - timedelta(days=LESSON_DAYS))
                .order_by(AgentCall.updated_at.desc(), AgentCall.id).limit(limit))]
