# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Explicit CSV mapping with stable source occurrences; no fuzzy classification."""
import csv
import io
import re
from datetime import date
from hashlib import sha256
from sqlalchemy import select
from app.models.solus_ledger import SolusAccount, SolusCardCalendar
from app.schemas.solus import Post
from app.services.solus.commands import book_for, SolusError
from app.services.solus.money import minor, money, currency_scale


def csv_reader(original, label="CSV"):
    """DictReader for a spreadsheet export: BOM, an Excel ``sep=`` line, and
    comma, semicolon or tab delimiters; header names are case-insensitive."""
    if not isinstance(original, str) or len(original.encode()) > 1_000_000:
        raise SolusError(f"{label} must be text under 1 MB.")
    text = original.lstrip('\ufeff')
    first, _, rest = text.partition('\n')
    marker = re.fullmatch(r'\s*"?sep=(.)"?\s*', first, re.I)
    if marker:
        delimiter, text = marker[1], rest
    else:
        header = text.partition('\n')[0]
        counts = {d: header.count(d) for d in (',', ';', '\t')}
        delimiter = max(counts, key=counts.get) if any(counts.values()) else ','
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter, strict=True)
    if reader.fieldnames:
        reader.fieldnames = [name.strip().casefold() for name in reader.fieldnames]
    return reader


_DATE = (re.compile(r'(\d{4})-(\d{1,2})-(\d{1,2})'), re.compile(r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})'))


def cell_date(value, where):
    """ISO 2026-08-10 or day-first 10.08.2026 / 10/08/2026; returns ISO text."""
    value = value.strip()
    for index, pattern in enumerate(_DATE):
        found = pattern.fullmatch(value)
        if found:
            y, m, d = (found[1], found[2], found[3]) if index == 0 else (found[3], found[2], found[1])
            try:
                return date(int(y), int(m), int(d)).isoformat()
            except ValueError:
                break
    raise SolusError(f"{where}: date must look like 2026-08-10 or 10.08.2026.")


def cell_amount(value, currency, where, *, signed=False):
    """1.234,56 / 1,234.56 / 1234.56 with an optional currency mark; exact minor units."""
    from app.services.solus.capture import parse_amount, NeedsInformation
    text = value.strip()
    if not re.fullmatch(r'[+-]?\s*(?:₺|TL|tl|[A-Z]{3})?\s*\d[\d.,\s]*\s*(?:₺|TL|tl|[A-Z]{3})?', text):
        raise SolusError(f"{where}: amount must be a number such as 1250.00 or 1.250,00.")
    negative = text.startswith('-')
    if negative and not signed:
        raise SolusError(f"{where}: amount must be positive; the accounts give the direction.")
    try:
        value = parse_amount(text.replace(' ', ''), currency)
    except (NeedsInformation, ValueError) as exc:
        raise SolusError(f"{where}: {exc}") from None
    return -value if negative else value


class MissingCategories(SolusError):
    """Simple-import categories the book does not have yet, with the type their rows imply."""
    def __init__(self, missing):
        self.missing = missing
        super().__init__("Create these categories first: " + ", ".join(m["name"] for m in missing))


SIMPLE_REQUIRED = {"date", "description", "amount", "account", "category"}
SIMPLE_OPTIONAL = {"installments", "first_installment", "currency", "event_ref", "statement"}


def simple_row(row, where, by_name, carded):
    """Map a personal-finance row (signed amount, account, category) to the ledger.

    Negative money leaves ``account``; positive money arrives in it. The category
    is a spending/income category, another own account (a transfer or card
    payment) or an opening-balance equity account."""
    account = by_name.get(row["account"].casefold())
    other = by_name.get(row["category"].casefold())
    if not account or account.account_type not in {"asset", "liability"}:
        raise SolusError(f"{where}: account must be one of your bank, cash, card or loan accounts.")
    if not other or other.id == account.id:
        raise SolusError(f"{where}: category must be a category or another account in this book.")
    text = row["amount"].strip()
    outgoing = text.startswith("-")
    row["amount"] = text.lstrip("-+ ").strip()
    target, source = (other, account) if outgoing else (account, other)
    kind_of = other.account_type
    if kind_of == "expense":
        if not outgoing:
            kind = "refund"
        elif account.account_type == "liability":
            if account.id not in carded:
                raise SolusError(f"{where}: set the statement dates of card {account.name} before importing its spending.")
            kind = "card_purchase"
        else:
            kind = "expense"
    elif kind_of == "income":
        # Money sent back out of an income source reduces that income.
        kind = "journal" if outgoing else "income"
    elif kind_of == "equity":
        kind = "opening"
    else:
        sides = (target.account_type, source.account_type)
        kind = {("asset", "asset"): "transfer", ("liability", "asset"): "debt_payment",
                ("asset", "liability"): "loan_disbursement"}.get(sides, "journal")
    if row.get("installments") and kind != "card_purchase":
        raise SolusError(f"{where}: installments apply to card spending only.")
    if row.get("statement"):
        # The card statement this line was printed on, which can be a later one
        # than its date suggests when the bank posts it after the closing day.
        if account.id not in carded and other.id not in carded:
            raise SolusError(f"{where}: statement applies to card lines only.")
        row["first_statement_on" if kind == "card_purchase" else "billed_on"] = row.pop("statement")
    else:
        row.pop("statement", None)
    row.update(kind=kind, debit_account=target.name, credit_account=source.name)
    return row


async def parse_csv(db, user_id, book_id, original):
    book = await book_for(db, user_id, book_id)
    reader = csv_reader(original)
    found = set(reader.fieldnames or [])
    simple = "account" in found
    if simple:
        required, optional = SIMPLE_REQUIRED, SIMPLE_OPTIONAL
    else:
        required = {"date", "description", "kind", "amount", "debit_account", "credit_account", "event_ref"}
        optional = {"currency", "installments", "booked_on", "billed_on", "first_due_on", "document_number", "party"}
    if not reader.fieldnames or len(found) != len(reader.fieldnames) or not required <= found or found - required - optional:
        raise SolusError("CSV needs unique headers: " + ", ".join(sorted(required)) + ". Optional: " + ", ".join(sorted(optional)))
    book_accounts = list((await db.execute(select(SolusAccount).where(SolusAccount.book_id == book_id))).scalars())
    accounts = {(a.name, a.currency): a.id for a in book_accounts}
    by_name = {a.name.casefold(): a for a in book_accounts if not a.closed}
    carded = set((await db.execute(select(SolusCardCalendar.account_id).where(SolusCardCalendar.book_id == book_id))).scalars())
    rows, identities, repeats, unknown = [], set(), {}, {}
    try:
        for index, row in enumerate(reader, 2):
            if len(rows) >= 500:
                raise SolusError("Import at most 500 rows at a time.")
            if None in row or any(v is None for v in row.values()):
                raise SolusError(f"CSV row {index} has missing or extra columns.")
            row = {k: v.strip() for k, v in row.items()}
            if not any(row.values()):
                continue
            if simple:
                name = row["category"].strip()
                if name and name.casefold() not in by_name:
                    signs = unknown.setdefault(name.casefold(), {"name": name, "out": 0, "in": 0})
                    signs["out" if row["amount"].strip().startswith("-") else "in"] += 1
                    continue
                row = simple_row(row, f"CSV row {index}", by_name, carded)
                if not row.get("event_ref"):
                    # The same line of the same export always gets the same identity,
                    # so importing a file twice cannot record it twice.
                    line = "|".join(" ".join(row[k].split()).casefold() for k in ("date", "description", "amount", "account", "category"))
                    repeats[line] = repeats.get(line, 0) + 1
                    row["event_ref"] = "row:" + sha256(f"{line}|{repeats[line]}".encode()).hexdigest()[:24]
            if not row["event_ref"] or row["event_ref"] in identities:
                raise SolusError(f"CSV row {index} needs a unique, stable event_ref.")
            identities.add(row["event_ref"])
            currency = (row.get("currency") or book.currency).upper()
            where = f"CSV row {index}"
            try:
                scale = currency_scale(currency)
            except ValueError as exc:
                raise SolusError(f"{where}: {exc}") from None
            row["amount"] = money(cell_amount(row["amount"], currency, where), scale)
            row["kind"] = row["kind"].casefold()
            row["date"] = cell_date(row["date"], where)
            for field in ("booked_on", "billed_on", "first_due_on", "first_statement_on"):
                if row.get(field):
                    row[field] = cell_date(row[field], f"{where} {field}")
            debit, credit = accounts.get((row["debit_account"], currency)), accounts.get((row["credit_account"], currency))
            if not debit or not credit:
                raise SolusError(f"CSV row {index}: account name/currency does not match this book.")
            payload = {"operation": "post", "book_id": book_id, "command_key": f"import-row:{row['event_ref']}",
                "occurrence_key": f"import:{row['event_ref']}", "kind": row["kind"], "description": row["description"],
                "occurred_on": row["date"], "lines": [{"account_id": debit, "side": "debit", "amount": row["amount"]},
                    {"account_id": credit, "side": "credit", "amount": row["amount"]}]}
            if row.get("booked_on"):
                payload["booked_on"] = row["booked_on"]
            if row.get("billed_on"):
                payload["billed_on"] = row["billed_on"]
            if row.get("first_statement_on"):
                payload["first_statement_on"] = row["first_statement_on"]
            if row.get("first_installment"):
                payload["first_installment"] = money(cell_amount(row["first_installment"], currency, f"{where} first_installment"), scale)
            if row.get("installments"):
                if not row["installments"].isdigit():
                    raise SolusError(f"{where}: installments must be a whole number.")
                payload["installments"] = int(row["installments"])
            if row.get("first_due_on"):
                payload.update(first_due_on=row["first_due_on"], schedule_amount=row["amount"], schedule_currency=currency)
            if row.get("document_number") or row.get("party"):
                payload["document"] = {"number": row.get("document_number") or None, "party": row.get("party") or None}
            try:
                rows.append(Post.model_validate(payload))
            except ValueError as exc:
                raise SolusError(f"{where}: {exc}") from None
    except csv.Error as exc:
        raise SolusError(f"Invalid CSV: {exc}") from None
    if unknown:
        # Mostly money out means a spending category; mostly money in, an income one.
        raise MissingCategories([{"name": u["name"], "account_type": "expense" if u["out"] >= u["in"] else "income"}
                                 for u in unknown.values()])
    if not rows:
        raise SolusError("CSV contains no transactions.")
    return sha256(original.encode()).hexdigest(), rows
