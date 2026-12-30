"""Sentinel's deterministic ledger interface, independent of memory maintenance."""
import asyncio
import hashlib
import json
import re
from uuid import uuid4
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pydantic import ValidationError
from sqlalchemy import select
from app.skills.base import Skill
from app.models.solus_ledger import SolusBook, SolusCommand
from app.schemas.solus_capture import Capture
from app.services.solus import reports
from app.services.solus.payees import payees
from app.services.solus.search import Search, find, search
from app.services.solus.capture import capture, configure_routing
from app.services.solus.store import run_financial_command, source_for
from app.services.solus.commands import SolusError

ROUTING_FIELDS = {'book_id','expected_version','payment_account','income_account','card_account',
    'expense_category','income_category','card_payment_allocation'}


def compact(result):
    """Search rows small enough that a full page always fits the tool preview."""
    def row(item):
        account = {side:' + '.join(l['account'] for l in item['lines'] if l['side']==side)[:120] for side in ('credit','debit')}
        return {'id':item['id'],'date':item['occurred_on'],'description':item['description'][:160],'kind':item['kind'],
            'direction':item['direction'],'amount':item['amount'],'currency':item['currency'],
            'from':account['credit'],'to':account['debit'],
            **{key:item[key] for key in ('counterparty','reversed','possible_because','printed_name') if item.get(key)}}
    result = {**result,'items':[row(i) for i in result['items']],'possible':[row(i) for i in result['possible'][:10]]}
    if result['payee']: result['payee'] = {**result['payee'],'names':result['payee']['names'][:20]}
    if result['groups'] and len(result['groups'])>60:
        result['groups'],result['groups_omitted'] = result['groups'][:60],len(result['groups'])-60
    return fit_page(result)


def fit_page(result):
    """Shorten a page to the tool preview and continue from its last row, never refuse it."""
    items = result['items']
    while len(items)>1 and len(json.dumps(result,ensure_ascii=False).encode())>31000:
        items.pop()
        result['next_cursor'] = items[-1]['id']
    return result


class SolusAccountingSkill(Skill):
    name = 'solus_accounting'
    read_only = False
    memoize = False
    deferred = False
    restricted_to = frozenset({'sentinel'})
    search_keywords = 'solus accounting finance expense income transfer card installment debt ledger budget receipt search find person merchant'
    description = (
        'Record owner financial occurrences in Solus or read its exact ledger reports. '
        'Use capture with the transaction facts (kind, amount in any common format such as 1.166,33, date in any common format, accounts by name or id, optional quote of the source line); it posts immediately and the server builds balanced postings, installments and duplicate identities, so the same line captured twice records once. '
        'To find transactions by person, merchant, subject, category, account, amount or date use search: it reads the whole history at once. events only pages through the latest entries (of one month when period is set), so never conclude from it that something is absent. '
        'Ledger lines carry printed names, not relations: for my sister, kardeşim or my landlord take the name from context or memory_lookup, then pass its full forms together in search.terms (e.g. maiden and married name). '
        'Report count and totals from the result, follow next_cursor for the rest, and mention possible matches separately; when those are plainly the same person, search once more with the form they use for an exact total. For per-month, per-person or per-category questions set search.group_by; never add up items yourself. If nothing is found, say which names were searched. '
        'A payee is a saved set of printed names and IBANs for one party. When the owner confirms that a printed name or a possible match is someone, save it with configure payee_put (name, add_names, confirm_events, reject_events) so it counts from then on; never save one on your own guess. '
        'habits compares a month with the usual month before it per category, with money received, spent and left each month and what repeats; start there for any question about spending habits, saving or what could be invested. '
        'export delivers every match of the same search fields as an Excel or CSV file card. '
        'Set counterparty on capture whenever the person or merchant is known. '
        'Use books/accounts to see names, configure for book/account/card-calendar setup or to set default accounts (payment_account, card_account, expense_category, income_account, income_category), and receipt to read a saved result. '
        'Record a card payment as card_payment, not new spending, and do not invent exchange rates. '
        'Before capturing, read accounts once and use the existing category names; create a new category (configure account_create) only when none fits. '
        'From a card statement: pass statement_date on every line; capture an installment purchase once, from its 1/n line, with the full price in parentheses as amount, installments n and first_installment as printed; skip its later k/n lines, which are already scheduled. Interest, KKDF and BSMV lines are card spending in the card interest category. '
        'Give dates as YYYY-MM-DD and state installments and per_installment yourself from what the owner said. '
        'A needs_information result means only that an account or book could not be resolved; pick from the returned candidates and retry once. '
        'A date_note means a date was assumed; tell the owner or record the correction. This records bookkeeping only and never moves money.')
    input_schema = {'type':'object','properties':{
        'operation':{'type':'string','enum':['books','accounts','search','export','payees','events','summary','habits','schedules','plans','statement','forecast','business','positions','reconciliations','capture','configure','receipt']},
        'book_id':{'type':'string','maxLength':120}, 'period':{'type':'string','pattern':r'^\d{4}-\d{2}$'},
        'account_id':{'type':'string','maxLength':36},'cursor':{'type':'string','maxLength':200},
        'months':{'type':'integer','minimum':1,'maximum':24,'description':'For habits: how many earlier months to compare with; 6 by default.'},
        'command_key':{'type':'string','maxLength':200}, 'facts':Capture.model_json_schema(),'search':Search.model_json_schema(),'format':{'type':'string','enum':['xlsx','csv'],'description':'For export; xlsx by default.'},'language':{'type':'string','enum':['tr','en'],'description':'Column language for export.'},
        'configuration':{'type':'object','description':'book_create, account_create, card_calendar_put or payee_put fields with that operation (payee_put: name or payee_id, plus any of rename, add_names, remove_names, confirm_events, reject_events, active=false to remove); or default accounts (operation routing_put, or no operation) given as account names or ids for payment_account, income_account, card_account, expense_category, income_category, plus optional card_payment_allocation unallocated|oldest_billed. book_id may be given here or at the top level. No journal commands.'},
        'quote':{'type':'string','maxLength':12000}},
        'required':['operation'],'additionalProperties':False}

    def available(self, context):
        return context.agent_id=='sentinel' and context.task_role!='worker'

    async def execute(self, args, context):
        if not self.available(context): return '{"status":"rejected","detail":"Only Sentinel may use Solus."}'
        try:
            operation = args['operation']
            if operation=='capture': result = await capture(context,args['facts'])
            elif operation=='configure':
                config = dict(args['configuration'])
                if args.get('book_id') and config.get('operation')!='book_create': config.setdefault('book_id',args['book_id'])
                if {'command_key','evidence'} & set(config):
                    raise SolusError('Configuration evidence and command identity are assigned by the server.')
                if config.get('operation') in {None,'routing_put'} and set(config)-{'operation'} <= ROUTING_FIELDS:
                    config.pop('operation',None)
                    return json.dumps(await configure_routing(context,config,args.get('quote')),ensure_ascii=False)
                if config.get('operation') not in {'book_create','account_create','card_calendar_put','payee_put'}:
                    raise SolusError('configuration.operation must be book_create, account_create, card_calendar_put, payee_put or routing_put.')
                async with context.coordination.sessions() as db:
                    source = await source_for(db,context)
                    quote = args.get('quote') or 'Set by Sentinel'
                    if config['operation']=='book_create':
                        if not config.get('currency'): raise SolusError('Choose the book currency (e.g. TRY).')
                        config.setdefault('timezone',context.timezone)
                    else:
                        book = await db.get(SolusBook,config['book_id'])
                        if not book or book.user_id!=context.user_id: raise SolusError('Book not found.',404)
                        if config['operation']=='account_create': config.setdefault('currency',book.currency)
                        if config['operation']=='card_calendar_put':
                            stamp=source.created_at.replace(tzinfo=timezone.utc) if source.created_at.tzinfo is None else source.created_at
                            config.setdefault('effective_period',stamp.astimezone(ZoneInfo(book.timezone)).strftime('%Y-%m'))
                    config['evidence']=[{'ref':f'source:{source.id}','quote':quote}]
                    config['command_key']='setup:'+hashlib.sha256(json.dumps({'source':source.id,'configuration':config},sort_keys=True).encode()).hexdigest()
                    # Payee edits are additive and safe to repeat; a shared key would
                    # swallow a name removed and added again in one conversation turn.
                    if config['operation']=='payee_put': config['command_key']='payee:'+uuid4().hex
                result = await run_financial_command(context,config)
            else:
                result = await self.read(args,context)
            encoded = json.dumps(result,ensure_ascii=False)
            if len(encoded.encode())>32000:
                return '{"status":"needs_narrower_query","detail":"Report exceeds the bounded tool preview; narrow the period or use the event cursor."}'
            return encoded
        except (SolusError,ValueError,KeyError,ValidationError) as exc:
            return json.dumps({'status':'rejected','detail':str(exc)[:1200],'posted':False},ensure_ascii=False)

    async def export(self, found, args, context):
        from pathlib import Path
        from app.config import settings
        from app.core.files import register_file
        from app.services.solus.export import spreadsheet
        kind = args.get('format') or 'xlsx'
        body,_ = await asyncio.to_thread(spreadsheet,found,kind,args.get('language') or 'en')
        folder = Path(settings.temp_outputs_dir)
        folder.mkdir(parents=True,exist_ok=True)
        path = folder/f'{uuid4().hex[:8]}_solus.{kind}'
        path.write_bytes(body)
        title = f'Solus · {found.payee.name}' if found.payee else 'Solus'
        return {'status':'delivered','file':register_file(context,str(path),title),'count':len(found.confident),
            'possible_count':len(found.possible)}

    async def read(self, args, context):
        from sqlalchemy.ext.asyncio import AsyncSession
        async with AsyncSession(bind=context.db.bind,expire_on_commit=False) as db:
            op = args['operation']
            if op=='books': return await reports.books(db,context.user_id)
            if op=='receipt':
                saved = await db.scalar(select(SolusCommand).where(SolusCommand.user_id==context.user_id,
                    SolusCommand.command_key==args['command_key']))
                return dict(saved.receipt) if saved else {'status':'not_found','meaning':'No committed receipt; this does not authorize a new occurrence.'}
            book_id = args.get('book_id')
            if not book_id:
                owned = await reports.books(db,context.user_id)
                owned = [b for b in owned if b['kind']=='personal'] or owned
                if len(owned)!=1: raise SolusError('Choose a book_id: '+', '.join(f"{b['name']} ({b['id']})" for b in owned))
                book_id = owned[0]['id']
            book = await db.get(SolusBook,book_id)
            if not book or book.user_id!=context.user_id: raise SolusError('Book not found.',404)
            # Current-period reads use the admitted turn's clock, not a later
            # provider/tool execution time across midnight.
            stamp = datetime.fromisoformat(context.prompt_datetime.replace('Z','+00:00')) if context.prompt_datetime else datetime.now(timezone.utc)
            if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
            period = args.get('period') or stamp.astimezone(ZoneInfo(book.timezone)).strftime('%Y-%m')
            if op=='accounts':
                from app.models.solus_routing import SolusRouting
                routing = await db.get(SolusRouting,book.id)
                return {'accounts':await reports.accounts(db,context.user_id,book.id),
                    'routing':{'version':routing.version,'settings':routing.settings} if routing else {'version':0,'settings':{}}}
            if op=='payees': return await payees(db,context.user_id,book.id)
            if op in {'search','export'}:
                query = dict(args.get('search') or {})
                if args.get('period') and not {'since','until'} & set(query):
                    query['since'],query['until'] = reports.period_bounds(args['period'])
                if op=='export': return await self.export(await find(db,context.user_id,book.id,query),args,context)
                return compact(await search(db,context.user_id,book.id,query,cursor=args.get('cursor'),
                    limit=10 if query.get('group_by') else 40))
            if op=='events':
                return fit_page(await reports.events(db,context.user_id,book.id,before=args.get('cursor'),
                    between=reports.period_bounds(args['period']) if args.get('period') else None))
            if op=='schedules': return await reports.schedules(db,context.user_id,book.id,period=period,after=args.get('cursor'))
            if op=='plans': return await reports.plans(db,context.user_id,book.id)
            if op=='habits':
                from app.services.solus.insights import habits
                return await habits(db,context.user_id,book.id,period,months=args.get('months',6))
            if op=='summary': return await reports.summary(db,context.user_id,book.id,period)
            if op=='forecast': return await reports.forecast(db,context.user_id,book.id,period)
            if op=='statement': return await reports.statement(db,context.user_id,book.id,args['account_id'],period)
            if op=='business': return await reports.business_report(db,context.user_id,book.id,period)
            if op=='reconciliations': return await reports.reconciliations(db,context.user_id,book.id)
            if op=='positions':
                from app.services.solus.investments import positions
                return await positions(db,context.user_id,book.id,period)
            raise SolusError('Unknown Solus operation.')
