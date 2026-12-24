"""Deterministic ordinary transaction templates above the exact ledger."""
import hashlib
import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.solus_ledger import SolusBook, SolusAccount, SolusCommand
from app.models.solus_routing import SolusRouting, SolusRoutingRevision
from app.schemas.solus_capture import Capture
from app.services.solus.money import minor, money, currency_scale
from app.services.solus.store import run_financial_command, source_for
from app.services.solus.commands import SolusError



class NeedsInformation(ValueError):
    """Only for facts the ledger cannot post without (e.g. no such account)."""
    def __init__(self, field, detail, candidates=None):
        self.field, self.detail, self.candidates = field, detail, candidates or []
        super().__init__(detail)


def parse_amount(text, currency):
    """Accept 1.166,33 / 1,166.33 / 1166.33 / '5.000 TL' and return minor units."""
    token = re.sub(r'[^\d.,]','',str(text))
    if not token or not re.search(r'\d',token):
        raise NeedsInformation('amount','Give the amount as a number.')
    if ',' in token and '.' in token:
        decimal = ',' if token.rfind(',') > token.rfind('.') else '.'
        token = token.replace('.' if decimal==',' else ',','').replace(decimal,'.')
    elif ',' in token or '.' in token:
        separator = ',' if ',' in token else '.'
        parts = token.split(separator)
        if len(parts)>2 or (len(parts[-1])==3 and currency_scale(currency)!=3):
            token = ''.join(parts)  # grouping: 5.000 / 1,250,000
        else:
            token = parts[0]+'.'+parts[1]
    whole, _, fraction = token.partition('.')
    token = (whole.lstrip('0') or '0')+('.'+fraction[:currency_scale(currency)] if fraction else '')
    try:
        return minor(token,currency)
    except ValueError as exc:
        raise NeedsInformation('amount',str(exc)) from exc


_DATE_PATTERNS = [
    (r'(\d{4})-(\d{1,2})-(\d{1,2})', lambda m: (int(m[1]),int(m[2]),int(m[3]))),
    (r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})', lambda m: (int(m[3]),int(m[2]),int(m[1]))),
    (r'(\d{1,2})[./-](\d{1,2})[./-](\d{2})', lambda m: (2000+int(m[3]),int(m[2]),int(m[1]))),
]
def parse_date(text, today):
    """A written date (ISO or day/month numbers); None otherwise. Sentinel resolves wording into these."""
    if not text: return None
    value = text.strip().casefold()
    for pattern,parts in _DATE_PATTERNS:
        match = re.search(r'(?<!\d)'+pattern+r'(?!\d)',value)
        if match:
            try: return date(*parts(match))
            except ValueError: pass
    match = re.search(r'(?<!\d)(\d{1,2})[./](\d{1,2})(?![./]?\d)',value)
    if match:
        try:
            found = date(today.year,int(match[2]),int(match[1]))
            return found if found<=today else found.replace(year=today.year-1)
        except ValueError: pass
    return None


def account(rows, selector, field, types, currency, *, default=None):
    available = [a for a in rows if a.account_type in types and not a.closed and a.report_role=='financial']
    same = [a for a in available if a.currency==currency] or available
    def pick(value):
        if not value: return []
        key = str(value).casefold()
        exact = [a for a in same if a.id==value or a.name.casefold()==key]
        return exact or [a for a in same if key in a.name.casefold() or a.name.casefold() in key]
    candidates = [pick(selector)] if selector else [pick(default), same]
    for candidate in candidates:
        if len(candidate)==1: return candidate[0]
    raise NeedsInformation(field,'Choose one of these accounts (id or name).',
        [{'id':a.id,'name':a.name,'currency':a.currency,'type':a.account_type} for a in same])


async def capture(context, facts):
    facts = Capture.model_validate(facts)
    if context.agent_id!='sentinel' or context.task_role=='worker':
        raise SolusError('Only Sentinel can record conversation-backed financial events.',403)
    source_id = None
    try:
        async with context.db.bind.connect() as connection:
            # Independent snapshot, never commit a caller's pending chat/tool data.
            async with AsyncSession(bind=connection,expire_on_commit=False) as db:
                source = await source_for(db,context,facts.source_id,attachment_id=facts.attachment_id)
                source_id = source.id
                quote = facts.quote or facts.description
                books = list(await db.scalars(select(SolusBook).where(SolusBook.user_id==context.user_id)))
                if facts.book:
                    key = facts.book.casefold()
                    selected = [b for b in books if facts.book==b.id or b.name.casefold()==key]
                else:
                    selected = [b for b in books if b.kind=='personal'] or books
                if len(selected)!=1: raise NeedsInformation('book','Choose one book.',
                    [{'id':b.id,'name':b.name,'kind':b.kind} for b in books])
                book = selected[0]
                currency = (facts.currency or book.currency).upper()
                amount = parse_amount(facts.amount,currency)
                installments = facts.installments
                # Sentinel read the owner's words; its structured count and per-installment flag are the facts.
                if installments>1 and facts.per_installment:
                    amount = amount*installments
                stamp = source.created_at.replace(tzinfo=timezone.utc) if source.created_at.tzinfo is None else source.created_at
                today = stamp.astimezone(ZoneInfo(book.timezone)).date()
                dated_text = quote.replace(facts.due_date_phrase,' ') if facts.due_date_phrase else quote
                assumed = []
                def exact(phrase, field):
                    # Wording is Sentinel's to resolve; an unreadable phrase never blocks, it is reported back.
                    found = parse_date(phrase,today)
                    if phrase and not found:
                        assumed.append(f'{field} "{phrase}" is not a date; used the source day {today.isoformat()} '
                            f'({today.strftime("%A")}). If the owner meant another day, record the correction.')
                    return found
                occurred_on = exact(facts.date_phrase,'date_phrase') or parse_date(dated_text,today) or today
                obligation = facts.kind in {'bill','invoice','loan_disbursement'}
                due_on = exact(facts.due_date_phrase,'due_date_phrase')
                statement_on = exact(facts.statement_date,'statement_date') if facts.statement_date else None
                if statement_on and facts.kind not in {'card_purchase','card_payment','refund'}:
                    statement_on = None
                if obligation and installments>1 and not due_on: due_on = occurred_on
                rows = list(await db.scalars(select(SolusAccount).where(SolusAccount.book_id==book.id)))
                routing = await db.get(SolusRouting,book.id)
                defaults = routing.settings if routing else {}
                if facts.kind=='expense':
                    debit = account(rows,facts.category,'category',{'expense'},currency,default=defaults.get('expense_category'))
                    credit = account(rows,facts.from_account,'from_account',{'asset','liability'},currency,default=defaults.get('payment_account'))
                elif facts.kind=='income':
                    debit = account(rows,facts.to_account,'to_account',{'asset'},currency,default=defaults.get('income_account'))
                    credit = account(rows,facts.category,'category',{'income'},currency,default=defaults.get('income_category'))
                elif facts.kind=='card_purchase':
                    debit = account(rows,facts.category,'category',{'expense'},currency,default=defaults.get('expense_category'))
                    credit = account(rows,facts.from_account,'from_account',{'liability'},currency,default=defaults.get('card_account'))
                elif facts.kind=='bill':
                    debit = account(rows,facts.category,'category',{'expense'},currency,default=defaults.get('expense_category'))
                    credit = account(rows,facts.to_account,'to_account',{'liability'},currency)
                elif facts.kind=='invoice':
                    debit = account(rows,facts.to_account,'to_account',{'asset'},currency)
                    credit = account(rows,facts.category,'category',{'income'},currency,default=defaults.get('income_category'))
                elif facts.kind=='loan_disbursement':
                    debit = account(rows,facts.to_account,'to_account',{'asset'},currency)
                    credit = account(rows,facts.from_account,'from_account',{'liability'},currency)
                elif facts.kind=='refund':
                    debit = account(rows,facts.to_account,'to_account',{'asset','liability'},currency,default=defaults.get('card_account'))
                    credit = account(rows,facts.category,'category',{'expense'},currency,default=defaults.get('expense_category'))
                else:
                    debit = account(rows,facts.to_account,'to_account',{'liability'} if facts.kind in {'card_payment','bill_payment'} else {'asset'},currency,
                        default=defaults.get('card_account') if facts.kind=='card_payment' else None)
                    credit = account(rows,facts.from_account,'from_account',{'asset'},currency,default=defaults.get('payment_account'))
                if debit.id==credit.id: raise NeedsInformation('to_account','The two sides must be different accounts.')
                source_hash = source.content_hash
                reference = getattr(source,'reference',f'source:{source_id}')
                offset = locate(source.content,quote,facts.quote_start)
                if offset is not None:
                    evidence_quote = source.content[max(0,offset-100):offset+len(quote)+100]
                else:
                    evidence_quote = quote
        # One quoted line of one source is one occurrence: retries collapse, and
        # an identical line printed twice on a statement records once.
        line = ' '.join(quote.split()).casefold()
        marker = f':{facts.quote_start}' if facts.quote_start is not None else ''
        occurrence = (f'source:{source_id}:line:'
            +hashlib.sha256(f'{line}|{facts.kind}|{amount}|{occurred_on.isoformat()}{marker}'.encode()).hexdigest()[:32])
        key = 'capture:'+hashlib.sha256(f'{context.user_id}:{occurrence}'.encode()).hexdigest()
        value = money(amount,currency_scale(currency))
        # The counterparty describes an occurrence, it does not identify one. A retry or
        # re-read statement keeps what was first recorded instead of conflicting with it.
        async with AsyncSession(bind=context.db.bind) as db:
            recorded = await db.scalar(select(SolusCommand.payload).where(
                SolusCommand.user_id==context.user_id,SolusCommand.command_key==key))
        party = facts.counterparty if recorded is None else (recorded.get('document') or {}).get('party')
        payload = {'operation':'post','command_key':key,'book_id':book.id,'occurrence_key':occurrence,
            'kind':'debt_payment' if facts.kind=='card_payment' else facts.kind,
            'description':(facts.quote or facts.description)[:500],'occurred_on':occurred_on.isoformat(),
            'lines':[{'account_id':debit.id,'side':'debit','amount':value},
                     {'account_id':credit.id,'side':'credit','amount':value}],
            'evidence':[{'ref':reference,'quote':evidence_quote}]}
        if facts.kind=='card_purchase':
            payload['installments']=installments
            if facts.first_installment and installments>1:
                payload['first_installment']=money(parse_amount(facts.first_installment,currency),currency_scale(currency))
        if statement_on:
            payload['first_statement_on' if facts.kind=='card_purchase' else 'billed_on']=statement_on.isoformat()
        if obligation and due_on:
            payload.update(first_due_on=due_on.isoformat(),installments=installments,schedule_amount=value,schedule_currency=currency)
        if facts.document_number or party: payload['document']={'number':facts.document_number,'party':party}
        local = replace(context,extra={**context.extra,'solus_template':True,
            'solus_routing_version':routing.version if routing else 0,
            'solus_settle_document':facts.document_number if facts.kind in {'bill_payment','invoice_payment'} else None,
            'solus_allocation_policy':defaults.get('card_payment_allocation','unallocated') if facts.kind=='card_payment' else None})
        result = await run_financial_command(local,payload)
        return {**result,'source_id':source_id,'source_sha256':source_hash,'occurred_on':occurred_on.isoformat(),
            'amount':value,'currency':currency,'accounting_kind':payload['kind'],'monetary_side_effect':'ledger_record_only',
            'debit_account':debit.name,'credit_account':credit.name,
            'schedule_status':'created' if due_on or facts.kind=='card_purchase' else 'not_supplied',
            'settlement_status':('matched' if result.get('settlement',{}).get('allocated') not in {None,'0.00'} else 'unmatched') if facts.kind in {'invoice_payment','bill_payment'} else None,
            **({'date_note':' '.join(assumed)} if assumed else {})}
    except NeedsInformation as exc:
        return {'status':'needs_information','source_id':source_id,'field':exc.field,'detail':exc.detail,
            'candidates':exc.candidates,'posted':False}


def locate(content, quote, start=None):
    """Offset of the quote in the source, tolerant of whitespace; None if not found."""
    if start is not None and content[start:start+len(quote)]==quote: return start
    starts = [m.start() for m in re.finditer(re.escape(quote),content)]
    if len(starts)==1: return starts[0]
    words = quote.split()
    if not words: return None
    pattern = r'\s+'.join(re.escape(w) for w in words)
    loose = [m.start() for m in re.finditer(pattern,content,re.I)]
    if start is not None and start in loose: return start
    return loose[0] if loose else None


ROUTING_KEYS = {'payment_account':{'asset','liability'},'income_account':{'asset'},'card_account':{'liability'},
    'expense_category':{'expense'},'income_category':{'income'}}


async def configure_routing(context, config, quote=None):
    from app.services.solus.store import writer_fence, validate_agent
    from sqlalchemy.ext.asyncio import async_sessionmaker
    if set(config)-{'operation','book_id','expected_version','card_payment_allocation',*ROUTING_KEYS}:
        raise SolusError('Unknown bookkeeping default field.')
    sessions = async_sessionmaker(context.db.bind,expire_on_commit=False)
    async with sessions() as db, db.begin():
        await writer_fence(db,context.user_id)
        await validate_agent(db,context)
        source = await source_for(db,context)
        book = await db.get(SolusBook,config['book_id'])
        if not book or book.user_id!=context.user_id: raise SolusError('Book not found.',404)
        row = await db.get(SolusRouting,book.id)
        settings = dict(row.settings) if row else {}
        rows = list(await db.scalars(select(SolusAccount).where(SolusAccount.book_id==book.id)))
        for key,kinds in ROUTING_KEYS.items():
            if key not in config: continue
            try:
                settings[key] = account(rows,config[key],key,kinds,book.currency).id
            except NeedsInformation as exc:
                return {'status':'needs_information','field':key,'detail':exc.detail,'candidates':exc.candidates,'posted':False}
        if 'card_payment_allocation' in config:
            policy = config['card_payment_allocation']
            if policy not in {'unallocated','oldest_billed'}: raise SolusError('Use unallocated or oldest_billed.')
            settings['card_payment_allocation']=policy
        if not any(key in config for key in ROUTING_KEYS) and 'card_payment_allocation' not in config:
            raise SolusError('At least one default is required.')
        if row and settings==row.settings:
            return {'status':'success','book_id':book.id,'version':row.version,'settings':settings,'duplicate':True}
        if row is None:
            row = SolusRouting(book_id=book.id,version=0)
            db.add(row)
        row.settings,row.version,row.updated_at = settings,row.version+1,datetime.now(timezone.utc).replace(tzinfo=None)
        row.evidence=[{'ref':f'source:{source.id}','quote':quote or 'Set by Sentinel','source_sha256':source.content_hash}]
        db.add(SolusRoutingRevision(book_id=book.id,version=row.version,settings=dict(settings),evidence=row.evidence))
        return {'status':'success','book_id':book.id,'version':row.version,'settings':settings}
