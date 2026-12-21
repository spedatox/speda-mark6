"""Owner-scoped transaction search over the whole posted ledger. No model calls, no writes.

A person or merchant is searched by the names a bank may print, not by relation:
Iacon knows who "my sister" is, this module only finds the names it is given.
Confident matches carry the totals. Anything weaker (masked, truncated, misspelt,
only a first name in common, or named only beside the line in its source) is
returned separately as possible, so a near miss is neither hidden nor counted.
"""
import re
from collections import defaultdict
from datetime import date
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.models.solus_ledger import SolusAccount, SolusEvent, SolusPosting
from app.services.memory_store import fold
from app.services.solus.commands import SolusError, book_for
from app.services.solus.money import money

EXACT, PARTIAL, WEAK = 3, 2, 1
# "İL*** BA***": banks mask counterparties. A single * is a separator (PAYPAL *STEAM).
_TOKEN = re.compile(r"[^\W_]+\*{2,}|[^\W_]+")
# Turkish case endings that never turn one given name into another. Bare vowels and
# -ye are left out on purpose: Kerim/Kerime and Sami/Samiye are different people.
_ENDING = re.compile(r"(?:l[ae]r[iu]?)?(?:n?[dt][ae]n?|n[iu]n|ya|y?l[ae])?")
_SOURCE_LINE = 1000  # longer evidence is a whole document, not the words around one line
_POSSIBLE = 20


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    terms: list[str] = Field(default_factory=list, max_length=12, description=(
        "Alternative names, any of which may match: the full names ONE person, merchant or subject goes by, e.g. "
        "maiden and married name. A first name in common is returned as possible without asking for it. Also matches IBANs, document numbers, category and account names. "
        "Never a relation such as sister or kardeşim: resolve it to names first. Omit to list by the filters alone."))
    direction: Literal["in", "out", "transfer"] | None = Field(default=None, description=(
        "in = income and refunds received, out = spending, transfer = moved between own accounts, including debts "
        "and receivables. Usually omit: excluded matches are only counted, not listed."))
    since: date | None = Field(default=None, description="Inclusive YYYY-MM-DD. Omit both dates to search all history.")
    until: date | None = Field(default=None, description="Inclusive YYYY-MM-DD.")
    account: str | None = Field(default=None, max_length=120, description="Own bank, cash, card or loan account, by name or id.")
    category: str | None = Field(default=None, max_length=120, description="Spending or income category, by name or id.")
    min_amount: str | None = Field(default=None, max_length=32)
    max_amount: str | None = Field(default=None, max_length=32)

    @model_validator(mode="after")
    def ordered(self):
        if any(not term.strip() or len(term) > 120 for term in self.terms):
            raise ValueError("Each search term needs 1 to 120 characters.")
        if self.since and self.until and self.until < self.since:
            raise ValueError("until cannot precede since.")
        return self


def tokens(value):
    return _TOKEN.findall(fold(value or ""))


def closeness(word, token, whole_words):
    """How well one printed word supports one searched word; 0 when it does not."""
    if word == token:
        return EXACT
    if token.endswith("*"):
        return WEAK if word.startswith(token.rstrip("*")) else 0
    short, long = sorted((word, token), key=len)
    if len(short) >= 4 and long.startswith(short) and _ENDING.fullmatch(long[len(short):]):
        return EXACT  # İlayda'dan is split already; this is ilaydadan / marketten
    if token.startswith(word) and (len(word) >= 4 or not whole_words):
        return PARTIAL
    if len(word) >= 5 and word in token:
        return PARTIAL  # glued merchant names: SPOTIFYSTOCKHOLM
    if len(token) >= 4 and word.startswith(token):
        return WEAK  # cut off by the bank's column width
    if len(short) >= 5 and word.isalpha() and token.isalpha():
        ratio = SequenceMatcher(None, word, token)
        if ratio.real_quick_ratio() >= .8 and ratio.quick_ratio() >= .8 and ratio.ratio() >= .8:
            return WEAK
    return 0


class Matcher:
    def __init__(self, terms, whole_words):
        self.whole_words, self.cache, self.terms = whole_words, {}, []
        for term in terms:
            words = tokens(term)
            compact = "".join(words)
            number = compact if len(compact) >= 8 and sum(c.isdigit() for c in compact) >= 6 else None
            if words:
                self.terms.append((words, number))
        if terms and not self.terms:
            raise SolusError("Search terms need letters or digits.")

    def word(self, word, token):
        if (word, token) not in self.cache:
            self.cache[word, token] = closeness(word, token, self.whole_words)
        return self.cache[word, token]

    def match(self, text):
        """(confident, reason when only possible) for one transaction's text."""
        if not self.terms:
            return True, None
        found = list(dict.fromkeys(tokens(text)))
        compact = None
        reason = None
        for words, number in self.terms:
            if number:  # an IBAN is printed with or without its spaces
                compact = compact if compact is not None else "".join(tokens(text))
                if number in compact:
                    return True, None
            levels = [max((self.word(word, token) for token in found), default=0) for word in words]
            if min(levels) >= (EXACT if self.whole_words else PARTIAL):
                return True, None
            if min(levels) >= WEAK:
                reason = "similar, masked or shortened name"
            elif len(words) > 1 and levels[0] == EXACT:
                reason = reason or "only part of the name matches"
        return False, reason


def movement(lines, only=None):
    """What one event meant to its owner: (direction, {currency: minor units})."""
    def total(chosen, sign):
        sums = defaultdict(int)
        for account, amount in chosen:
            sums[account.currency] += amount * sign
        return {currency: value for currency, value in sums.items() if value}
    flow = total([l for l in lines if l[0].account_type in {"income", "expense"} and (not only or l[0].id in only)], -1)
    if not flow and any(a.account_type == "equity" for a, _ in lines):
        flow = total([l for l in lines if l[0].account_type in {"asset", "liability"}], 1)
    if flow:
        first = next(iter(flow.values()))
        return ("in" if first > 0 else "out"), flow
    return "transfer", total([l for l in lines if l[1] > 0], 1)


def pick_accounts(accounts, selector, types, field):
    allowed = [a for a in accounts.values() if a.account_type in types]
    key = fold(selector).strip()
    chosen = [a for a in allowed if a.id == selector or fold(a.name).strip() == key]
    chosen = chosen or [a for a in allowed if key and key in fold(a.name)]
    if not chosen:
        raise SolusError(f"No {field} named {selector!r}. Existing: " + ", ".join(sorted({a.name for a in allowed})[:60]))
    return {a.id for a in chosen}


async def search(db, user_id, book_id, query, *, cursor=None, limit=50, whole_words=True):
    from app.services.solus.capture import parse_amount
    book = await book_for(db, user_id, book_id)
    query = Search.model_validate(query)
    matcher = Matcher(query.terms, whole_words)
    after = None
    if cursor:
        day, _, identity = cursor.partition("|")
        try:
            after = (date.fromisoformat(day), identity)
        except ValueError:
            raise SolusError("Search cursor is invalid.") from None
    accounts = {a.id: a for a in await db.scalars(select(SolusAccount).where(SolusAccount.book_id == book.id))}
    own = pick_accounts(accounts, query.account, {"asset", "liability"}, "account") if query.account else None
    category = pick_accounts(accounts, query.category, {"expense", "income"}, "category") if query.category else None

    # One owner's journal is a few thousand short rows: reading it whole keeps
    # Turkish folding, masks and misspellings in one place and needs no second
    # index that could drift from the immutable ledger.
    columns = [SolusEvent.id, SolusEvent.kind, SolusEvent.description, SolusEvent.occurred_on, SolusEvent.details,
               SolusEvent.reverses_id, SolusEvent.actor]
    if query.terms and whole_words:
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

    limits = {}
    def amount_fits(flow):
        def bound(text, currency):
            if (text, currency) not in limits:
                try:
                    limits[text, currency] = parse_amount(text, currency)
                except ValueError as exc:
                    raise SolusError(f"Amount filter: {exc}") from None
            return limits[text, currency]
        return any((query.min_amount is None or abs(value) >= bound(query.min_amount, currency))
                   and (query.max_amount is None or abs(value) <= bound(query.max_amount, currency))
                   for currency, value in flow.items())

    confident, possible, excluded = [], [], defaultdict(int)
    for row in journal:
        document = row.details.get("document") or {}
        text = "\n".join(filter(None, [row.description, document.get("party"), document.get("number"),
            document.get("reference"), *(account.name for account, _ in lines[row.id])]))
        sure, reason = matcher.match(text)
        if not sure and not reason and whole_words and row.source and len(row.source) <= _SOURCE_LINE:
            if matcher.match(row.source)[0]:
                reason = "named only in the source text around this line"
        if not sure and not reason:
            continue
        direction, flow = movement(lines[row.id], category)
        touched = {account.id for account, _ in lines[row.id]}
        failed = ("date" if (query.since and row.occurred_on < query.since) or (query.until and row.occurred_on > query.until)
            else "account" if own and not touched & own else "category" if category and not touched & category
            else "amount" if (query.min_amount or query.max_amount) and not amount_fits(flow)
            else f"direction_{direction}" if query.direction and direction != query.direction else None)
        if failed:
            excluded[failed] += sure
            continue
        (confident if sure else possible).append((row, direction, flow, reason))

    totals = defaultdict(lambda: defaultdict(int))
    for row, direction, flow, _ in confident:
        if row.id in undone:
            continue
        for currency, value in flow.items():
            side = direction if direction == "transfer" else "in" if value > 0 else "out"
            totals[currency][side] += abs(value)
    scales = {account.currency: account.scale for account in accounts.values()}

    def item(row, direction, flow, reason):
        document = row.details.get("document") or {}
        currency, value = next(iter(flow.items()), (book.currency, 0))
        return {"id": row.id, "kind": row.kind, "description": row.description, "occurred_on": row.occurred_on.isoformat(),
            "booked_on": row.details.get("booked_on", row.occurred_on.isoformat()), "counterparty": document.get("party"),
            "direction": direction, "amount": money(abs(value), scales.get(currency, 2)), "currency": currency,
            "reversed": row.id in undone, "reverses_id": None, "actor": row.actor,
            "lines": [{"account_id": a.id, "account": a.name, "account_type": a.account_type, "side": "debit" if v > 0 else "credit",
                "amount": money(abs(v), a.scale), "currency": a.currency} for a, v in lines[row.id]],
            **({"possible_because": reason} if reason else {})}

    limit = max(1, min(limit, 100))
    remaining = [m for m in confident if not after or (m[0].occurred_on, m[0].id) < after]
    page = remaining[:limit]
    result = {"book_id": book.id, "book": book.name, "revision": book.revision,
        "searched": {"transactions": len(journal), "first": journal[-1].occurred_on.isoformat() if journal else None,
            "last": journal[0].occurred_on.isoformat() if journal else None,
            "since": query.since.isoformat() if query.since else None, "until": query.until.isoformat() if query.until else None},
        "count": len(confident), "reversed_count": sum(row.id in undone for row, *_ in confident),
        "totals": {currency: {side: money(sides[side], scales[currency]) for side in ("in", "out", "transfer")}
            for currency, sides in totals.items()},
        "items": [item(*m) for m in page],
        "next_cursor": f"{page[-1][0].occurred_on.isoformat()}|{page[-1][0].id}" if len(remaining) > len(page) else None,
        "possible_count": len(possible), "possible": [item(*m) for m in possible[:_POSSIBLE]] if not after else [],
        "excluded_by_filters": {name: count for name, count in excluded.items() if count},
        "scope": "Totals cover every confident match, not only this page; reversed and possible matches are left out of them."}
    if query.terms and not confident:
        result["next_step"] = ("No confident match, which is not proof that none exist. Check possible and excluded_by_filters. "
            "For a relation (sister, kardeşim, landlord) get the person's name from context or memory_lookup and search again "
            "with every full name a bank could print, including a former or married surname.")
    return result
