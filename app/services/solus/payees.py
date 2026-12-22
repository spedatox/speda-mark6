"""Payees: the owner's confirmed answer to "which printed names are this one party?"."""
from sqlalchemy import select

from app.models.solus_ledger import SolusEvent, SolusPayee
from app.services.solus.commands import SolusError, book_for
from app.services.solus.names import Matcher, same_name, tokens


async def active_payees(db, book_id):
    return list(await db.scalars(select(SolusPayee).where(SolusPayee.book_id == book_id,
        SolusPayee.active.is_(True)).order_by(SolusPayee.name)))


def view(payee):
    return {"id": payee.id, "name": payee.name, "names": payee.names, "confirmed": len(payee.confirmed_events),
        "rejected": len(payee.rejected_events), "version": payee.version}


async def payees(db, user_id, book_id):
    await book_for(db, user_id, book_id)
    return [view(p) for p in await active_payees(db, book_id)]


def named(rows, name):
    """The payee that owns this exact name, ignoring case and Turkish letters."""
    return next((p for p in rows if any(same_name(name, known) for known in p.names)), None)


class PayeeIndex:
    """Assign transactions to payees without comparing every name with every line."""
    def __init__(self, rows):
        self.rows = [(p, Matcher(p.names), set(p.confirmed_events), set(p.rejected_events)) for p in rows]
        self.by_start, self.numbered = {}, set()
        for position, (_, matcher, _, _) in enumerate(self.rows):
            for words, number in matcher.names:
                if number:
                    self.numbered.add(position)
                for word in words:  # an exact word always shares its first letters
                    self.by_start.setdefault(word[:4], set()).add(position)
        self.confirmed = {event: p for p, _, confirmed, _ in self.rows for event in confirmed}

    def owners(self, event_id, found):
        if event_id in self.confirmed:
            return [self.confirmed[event_id]]
        near = set(self.numbered)
        for plain, _ in found:
            near |= self.by_start.get(plain[:4], set())
        return [self.rows[i][0] for i in sorted(near) if event_id not in self.rows[i][3] and self.rows[i][1].match(found)[0]]


async def apply_payee(db, command):
    rows = list(await db.scalars(select(SolusPayee).where(SolusPayee.book_id == command.book_id)))
    active = [p for p in rows if p.active]
    if command.payee_id:
        payee = next((p for p in rows if p.id == command.payee_id), None)
        if not payee:
            raise SolusError("Payee not found in this book.", 404)
    else:
        payee = named(active, command.name) or next((p for p in rows if same_name(p.name, command.name)), None)
    if payee is None:
        if not command.active:
            raise SolusError("Payee not found in this book.", 404)
        payee = SolusPayee(book_id=command.book_id, name=command.name, names=[command.name],
            confirmed_events=[], rejected_events=[], active=True, version=0)
        db.add(payee)
    others = [p for p in active if p is not payee]
    names = list(payee.names)
    for name in [*([command.rename] if command.rename else []), *command.add_names]:
        if not any(same_name(name, known) for known in names):
            names.append(name)
    names = [n for n in names if not any(same_name(n, gone) for gone in command.remove_names)]
    if not names:
        raise SolusError("A payee needs at least one name; remove the payee instead.")
    if len(names) > 60:
        raise SolusError("A payee can hold at most 60 names.")
    if command.active:
        for name in names:
            if sum(len(word.rstrip("*")) for word in tokens(name)) < 3:
                raise SolusError(f"{name!r} is too short to identify anyone.")
            taken = named(others, name)
            if taken:
                raise SolusError(f"{name!r} already belongs to payee {taken.name}.", 409)
    if command.rename:
        payee.name = command.rename
    elif not any(same_name(payee.name, n) for n in names):
        payee.name = names[0]
    if any(p is not payee and p.name == payee.name for p in rows):
        raise SolusError(f"Another payee is or was called {payee.name}; use that one.", 409)
    decided = set(command.confirm_events) | set(command.reject_events)
    if decided:
        known = set(await db.scalars(select(SolusEvent.id).where(SolusEvent.id.in_(decided),
            SolusEvent.book_id == command.book_id, SolusEvent.posted.is_(True), SolusEvent.reverses_id.is_(None))))
        if known != decided:
            raise SolusError("Transaction not found in this book.", 404)
        for other in others:
            if set(command.confirm_events) & set(other.confirmed_events):
                raise SolusError(f"That transaction is already confirmed for {other.name}.", 409)
    # Assigned as new lists: an edited JSON list is not noticed by the ORM.
    payee.confirmed_events = sorted((set(payee.confirmed_events) | set(command.confirm_events)) - set(command.reject_events))
    payee.rejected_events = sorted((set(payee.rejected_events) | set(command.reject_events)) - set(command.confirm_events))
    payee.names, payee.active, payee.version = names, command.active, payee.version + 1
    await db.flush()
    # Labels are not ledger facts, so the book revision that guards closing stays put.
    return {"book_id": command.book_id, "payee": view(payee), "active": payee.active}
