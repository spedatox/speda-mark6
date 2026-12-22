"""Owner-scoped transaction search over the whole posted ledger. No model calls, no writes.

A person or merchant is searched by the names a bank may print, not by relation:
Iacon knows who "my sister" is, this module only finds the names it is given.
Confident matches carry the totals. Anything weaker (masked, truncated, misspelt,
only a first name in common, or named only beside the line in its source) is
returned separately as possible, so a near miss is neither hidden nor counted.
A saved payee settles such cases: its names and confirmed transactions count.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.models.solus_ledger import SolusAccount, SolusEvent, SolusPosting
from app.services.memory_store import fold
from app.services.solus.commands import SolusError, book_for
from app.services.solus.money import money
from app.services.solus.names import Matcher, printed_tokens
from app.services.solus.payees import PayeeIndex, active_payees, named, view

_SOURCE_LINE = 1000  # longer evidence is a whole document, not the words around one line
_POSSIBLE = 20
OWN, FLOW = {"asset", "liability"}, {"income", "expense"}


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terms: list[str] = Field(default_factory=list, max_length=12, description=(
        "Alternative names, any of which may match: the full names ONE person, merchant or subject goes by, e.g. "
        "maiden and married name. A first name in common is returned as possible without asking for it. Also "
        "matches IBANs, document numbers, category and account names. A saved payee's name brings its other names along. "
        "Never a relation such as sister or kardeşim: resolve it to names first. Omit to list by the filters alone."))
    payee: str | None = Field(default=None, max_length=120, description=(
        "A saved payee, by name or id. Together with terms both must match, e.g. payee İlayda Bayrak, terms ['kira']."))
    direction: Literal["in", "out", "transfer"] | None = Field(default=None, description=(
        "in = income and refunds received, out = spending, transfer = moved between own accounts, including debts "
        "and receivables. Usually omit: excluded matches are only counted, not listed."))
    since: date | None = Field(default=None, description="Inclusive YYYY-MM-DD. Omit both dates to search all history.")
    until: date | None = Field(default=None, description="Inclusive YYYY-MM-DD.")
    account: str | None = Field(default=None, max_length=120, description="Own bank, cash, card or loan account, by name or id.")
    category: str | None = Field(default=None, max_length=120, description="Spending or income category, by name or id.")
    min_amount: str | None = Field(default=None, max_length=32)
    max_amount: str | None = Field(default=None, max_length=32)
    sort: Literal["newest", "oldest", "largest", "smallest"] = "newest"
    group_by: Literal["month", "year", "payee", "category", "account"] | None = Field(default=None, description=(
        "Exact subtotals over every confident match: use it for per-month, per-person or per-category questions "
        "instead of adding up items yourself."))

    @model_validator(mode="after")
    def ordered(self):
        if any(not term.strip() or len(term) > 120 for term in self.terms):
            raise ValueError("Each search term needs 1 to 120 characters.")
        if self.since and self.until and self.until < self.since:
            raise ValueError("until cannot precede since.")
        return self


@dataclass
class Match:
    row: Any
    lines: list
    found: list  # printed tokens
    direction: str
    flow: dict  # currency -> signed minor units
    reason: str | None = None
    printed: str | None = None


@dataclass
class Found:
    book: Any
    query: Search
    accounts: dict
    payees: list
    payee: Any
    journal: list
    undone: set
    category: set | None
    confident: list = field(default_factory=list)
    possible: list = field(default_factory=list)
    excluded: dict = field(default_factory=lambda: defaultdict(int))

    @property
    def scales(self):
        return {account.currency: account.scale for account in self.accounts.values()}

    @property
    def counted(self):
        return [m for m in self.confident if m.row.id not in self.undone]


def movement(lines, only=None):
    """What one event meant to its owner: (direction, {currency: signed minor units})."""
    def total(chosen, sign):
        sums = defaultdict(int)
        for account, amount in chosen:
            sums[account.currency] += amount * sign
        return {currency: value for currency, value in sums.items() if value}
    flow = total([l for l in lines if l[0].account_type in FLOW and (not only or l[0].id in only)], -1)
    if not flow and any(a.account_type == "equity" for a, _ in lines):
        flow = total([l for l in lines if l[0].account_type in OWN], 1)
    if flow:
        first = next(iter(flow.values()))
        return ("in" if first > 0 else "out"), flow
    return "transfer", total([l for l in lines if l[1] > 0], 1)


def pick_accounts(accounts, selector, types, label):
    allowed = [a for a in accounts.values() if a.account_type in types]
    key = fold(selector).strip()
    chosen = [a for a in allowed if a.id == selector or fold(a.name).strip() == key]
    chosen = chosen or [a for a in allowed if key and key in fold(a.name)]
    if not chosen:
        raise SolusError(f"No {label} named {selector!r}. Existing: " + ", ".join(sorted({a.name for a in allowed})[:60]))
    return {a.id for a in chosen}


async def find(db, user_id, book_id, query, *, whole_words=True):
    """Every match, before paging. Search and export share it, so they cannot disagree."""
    from app.services.solus.capture import parse_amount
    book = await book_for(db, user_id, book_id)
    query = Search.model_validate(query)
    terms = Matcher(query.terms, whole_words)
    if query.terms and not terms.names:
        raise SolusError("Search terms need letters or digits.")
    accounts = {a.id: a for a in await db.scalars(select(SolusAccount).where(SolusAccount.book_id == book.id))}
    own = pick_accounts(accounts, query.account, OWN, "account") if query.account else None
    category = pick_accounts(accounts, query.category, FLOW, "category") if query.category else None
    known = await active_payees(db, book.id)
    if query.payee:
        payee = next((p for p in known if p.id == query.payee), None) or named(known, query.payee)
        if not payee:
            raise SolusError(f"No payee named {query.payee!r}. Search it in terms, or use one of: "
                + (", ".join(p.name for p in known[:60]) or "none saved yet"))
    else:
        payee = next((p for p in (named(known, term) for term in query.terms) if p), None)
    names = Matcher(payee.names if payee else [])
    confirmed, rejected = (set(payee.confirmed_events), set(payee.rejected_events)) if payee else (set(), set())

    # One owner's journal is a few thousand short rows: reading it whole keeps
    # Turkish folding, masks and misspellings in one place and needs no second
    # index that could drift from the immutable ledger.
    columns = [SolusEvent.id, SolusEvent.kind, SolusEvent.description, SolusEvent.occurred_on, SolusEvent.details,
               SolusEvent.reverses_id, SolusEvent.actor]
    nearby = bool(payee or query.terms and whole_words)
    if nearby:
        columns.append(func.substr(SolusEvent.evidence[(0, "quote")].as_string(), 1, _SOURCE_LINE + 1).label("source"))
    rows = (await db.execute(select(*columns).where(SolusEvent.book_id == book.id, SolusEvent.posted.is_(True))
        .order_by(SolusEvent.occurred_on.desc(), SolusEvent.id.desc()))).all()
    lines = defaultdict(list)
    for event_id, account_id, amount in await db.execute(select(SolusPosting.event_id, SolusPosting.account_id,
            SolusPosting.amount_minor).where(SolusPosting.book_id == book.id).order_by(SolusPosting.id)):
        lines[event_id].append((accounts[account_id], amount))
    # A correction is shown on the transaction it undoes, never as money of its own.
    undone = {row.reverses_id for row in rows if row.reverses_id}
    journal = [row for row in rows if not row.reverses_id]
    result = Found(book, query, accounts, known, payee, journal, undone, category)

    def text_match(matcher, row, found):
        sure, reason, printed = matcher.match(found)
        if not sure and not reason and nearby and row.source and len(row.source) <= _SOURCE_LINE:
            if matcher.match(printed_tokens(row.source))[0]:
                reason = "named only in the source text around this line"
        return sure, reason, printed

    def judge(row, found):
        if not payee:
            return text_match(terms, row, found) if query.terms else (True, None, None)
        if row.id in rejected:
            return False, None, None
        about = (True, None, None) if row.id in confirmed else text_match(names, row, found)
        if not query.terms:
            return about
        said = text_match(terms, row, found)
        if not query.payee:  # the payee came from a term: either is enough
            return about if about[0] or (about[1] and not said[0]) else said
        if about[0] and said[0]:
            return about
        reason = about[1] if not about[0] else said[1]
        return False, reason if (about[0] or about[1]) and (said[0] or said[1]) else None, about[2]

    limits = {}
    def bound(text, currency):
        if (text, currency) not in limits:
            try:
                limits[text, currency] = parse_amount(text, currency)
            except ValueError as exc:
                raise SolusError(f"Amount filter: {exc}") from None
        return limits[text, currency]
    def amount_fits(flow):
        return any((not query.min_amount or abs(value) >= bound(query.min_amount, currency))
                   and (not query.max_amount or abs(value) <= bound(query.max_amount, currency))
                   for currency, value in flow.items())

    for row in journal:
        document = row.details.get("document") or {}
        found = list(dict.fromkeys(printed_tokens("\n".join(filter(None, [row.description, document.get("party"),
            document.get("number"), document.get("reference"), *(account.name for account, _ in lines[row.id])])))))
        sure, reason, printed = judge(row, found)
        if not sure and not reason:
            result.excluded["rejected_for_payee"] += row.id in rejected
            continue
        direction, flow = movement(lines[row.id], category)
        touched = {account.id for account, _ in lines[row.id]}
        failed = ("date" if (query.since and row.occurred_on < query.since) or (query.until and row.occurred_on > query.until)
            else "account" if own and not touched & own else "category" if category and not touched & category
            else "amount" if (query.min_amount or query.max_amount) and not amount_fits(flow)
            else f"direction_{direction}" if query.direction and direction != query.direction else None)
        if failed:
            result.excluded[failed] += sure
            continue
        (result.confident if sure else result.possible).append(
            Match(row, lines[row.id], found, direction, flow, None if sure else reason, None if sure else printed))

    scales = result.scales
    def size(match):
        return max((abs(Decimal(value)).scaleb(-scales[currency]) for currency, value in match.flow.items()), default=Decimal(0))
    if query.sort == "oldest":
        result.confident.reverse()
    elif query.sort in {"largest", "smallest"}:
        result.confident.sort(key=size, reverse=query.sort == "largest")
    return result


def sums(parts, scales):
    """{currency: {in, out, transfer}} from (direction, currency, signed minor units)."""
    result = defaultdict(lambda: defaultdict(int))
    for direction, currency, value in parts:
        result[currency]["transfer" if direction == "transfer" else "in" if value > 0 else "out"] += abs(value)
    return {currency: {side: money(sides[side], scales[currency]) for side in ("in", "out", "transfer")}
        for currency, sides in result.items()}


def groups(found):
    by = found.query.group_by
    index = PayeeIndex(found.payees) if by == "payee" else None
    parts, labels, members = defaultdict(list), {}, defaultdict(set)
    def add(key, label, match, direction, currency, value):
        labels.setdefault(key, label)
        members[key].add(match.row.id)
        parts[key].append((direction, currency, value))
    for match in found.counted:
        whole = [(match.direction, currency, value) for currency, value in match.flow.items()]
        if by in {"month", "year"}:
            key = match.row.occurred_on.isoformat()[:7 if by == "month" else 4]
            entries = [(key, key, *part) for part in whole]
        elif by == "payee":
            # Asking about one payee already settles whose transactions these are.
            owners = [found.payee] if found.payee else index.owners(match.row.id, match.found)
            party = (match.row.details.get("document") or {}).get("party")
            key, label = ((owners[0].id, owners[0].name) if len(owners) == 1 else ("several", "Several payees") if owners
                else ("party:" + fold(party), party) if party else ("none", "No payee"))
            entries = [(key, label, *part) for part in whole]
        elif by == "category":
            entries = [(a.id, a.name, "flow", a.currency, -amount) for a, amount in match.lines
                if a.account_type in FLOW and (not found.category or a.id in found.category)]
            entries = entries or [("none", "No category", *part) for part in whole]
        else:
            entries = [(a.id, a.name, "flow", a.currency, amount) for a, amount in match.lines if a.account_type in OWN]
        for entry in entries:
            add(entry[0], entry[1], match, *entry[2:])
    order = sorted(parts, reverse=True) if by in {"month", "year"} else sorted(
        parts, key=lambda key: -max(abs(Decimal(value)).scaleb(-found.scales[currency])
            for currency, value in volume(parts[key]).items()))
    return [{"key": key, "label": labels[key], "count": len(members[key]), "totals": sums(parts[key], found.scales)} for key in order]


def volume(parts):
    result = defaultdict(int)
    for _, currency, value in parts:
        result[currency] += abs(value)
    return result


def totals(found):
    return sums([(m.direction, currency, value) for m in found.counted for currency, value in m.flow.items()], found.scales)


async def search(db, user_id, book_id, query, *, cursor=None, limit=50, whole_words=True):
    found = await find(db, user_id, book_id, query, whole_words=whole_words)
    query, journal = found.query, found.journal
    start = 0
    if cursor:  # the last transaction already shown
        start = next((i + 1 for i, m in enumerate(found.confident) if m.row.id == cursor), None)
        if start is None:
            raise SolusError("Search cursor does not belong to these results; start again without it.")

    def item(match):
        row = match.row
        currency, value = next(iter(match.flow.items()), (found.book.currency, 0))
        return {"id": row.id, "kind": row.kind, "description": row.description, "occurred_on": row.occurred_on.isoformat(),
            "booked_on": row.details.get("booked_on", row.occurred_on.isoformat()),
            "counterparty": (row.details.get("document") or {}).get("party"),
            "direction": match.direction, "amount": money(abs(value), found.scales.get(currency, 2)), "currency": currency,
            "reversed": row.id in found.undone, "reverses_id": None, "actor": row.actor,
            "lines": [{"account_id": a.id, "account": a.name, "account_type": a.account_type, "side": "debit" if v > 0 else "credit",
                "amount": money(abs(v), a.scale), "currency": a.currency} for a, v in match.lines],
            **({"possible_because": match.reason, "printed_name": match.printed} if match.reason else {})}

    page = found.confident[start:start + max(1, min(limit, 100))]
    result = {"book_id": found.book.id, "book": found.book.name, "revision": found.book.revision,
        "payee": view(found.payee) if found.payee else None,
        "searched": {"transactions": len(journal), "first": journal[-1].occurred_on.isoformat() if journal else None,
            "last": journal[0].occurred_on.isoformat() if journal else None,
            "since": query.since.isoformat() if query.since else None, "until": query.until.isoformat() if query.until else None},
        "count": len(found.confident), "reversed_count": len(found.confident) - len(found.counted),
        "totals": totals(found), "groups": groups(found) if query.group_by and not cursor else None,
        "items": [item(m) for m in page],
        "next_cursor": page[-1].row.id if start + len(page) < len(found.confident) else None,
        "possible_count": len(found.possible), "possible": [item(m) for m in found.possible[:_POSSIBLE]] if not cursor else [],
        "excluded_by_filters": {name: count for name, count in found.excluded.items() if count},
        "scope": "Totals and groups cover every confident match, not only this page; reversed and possible matches are left out of them."
            + (" Account groups show money entering and leaving each account, so a transfer appears in both." if query.group_by == "account" else "")}
    if (query.terms or query.payee) and not found.confident:
        result["next_step"] = ("No confident match, which is not proof that none exist. Check possible and excluded_by_filters. "
            "For a relation (sister, kardeşim, landlord) get the person's name from context or memory_lookup and search again "
            "with every full name a bank could print, including a former or married surname.")
    return result
