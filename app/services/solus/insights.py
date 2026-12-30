# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The owner's habits as exact figures: this month beside their own usual month.

Sentinel supplies the judgment. This module only counts, so a claimed habit is
always something the record shows."""
from collections import defaultdict
from datetime import datetime
from statistics import median_high
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models.solus_ledger import SolusAccount, SolusEvent, SolusPosting
from app.services.solus.calendars import shift_month
from app.services.solus.commands import SolusError, book_for
from app.services.solus.money import currency_scale, money
from app.services.solus.reports import period_bounds


async def habits(db, user_id, book_id, period, *, months=6, today=None):
    """Spending and money kept for ``period`` against the complete months before it."""
    if not 1 <= months <= 24:
        raise SolusError("Compare against 1 to 24 months.")
    first, last = period_bounds(period)
    book = await book_for(db, user_id, book_id)
    today = today or datetime.now(ZoneInfo(book.timezone)).date()
    if first > today:
        raise SolusError("That month has not started.")
    running = today < last
    # A month still running is compared with the same days of earlier months.
    cutoff = today.day if running else 31
    rows = (await db.execute(select(SolusPosting.amount_minor, SolusAccount.name, SolusAccount.account_type,
        SolusEvent.id, SolusEvent.occurred_on, SolusEvent.description, SolusEvent.reverses_id).join(
        SolusAccount, SolusAccount.id == SolusPosting.account_id).join(
        SolusEvent, SolusEvent.id == SolusPosting.event_id).where(SolusPosting.book_id == book.id,
            SolusEvent.posted.is_(True), SolusAccount.currency == book.currency,
            SolusAccount.account_type.in_(("expense", "income")), SolusEvent.occurred_on <= min(last, today))
        .order_by(SolusEvent.occurred_on, SolusEvent.id))).all()
    # A corrected transaction and its correction are not habits.
    undone = {row.reverses_id for row in rows if row.reverses_id}
    rows = [row for row in rows if not row.reverses_id and row.id not in undone]
    scale = currency_scale(book.currency)
    show = lambda value: money(value, scale)
    if not rows:
        return {"period": period, "currency": book.currency, "compared_months": [], "months": [], "categories": [],
            "received_items": [], "repeated": [], "note": "Nothing recorded up to this month."}
    began = rows[0].occurred_on.strftime("%Y-%m")
    earlier = [shift_month(first, -n, 1).strftime("%Y-%m") for n in range(months, 0, -1)]
    # The month the record begins in is partial, so it is no baseline.
    earlier = [month for month in earlier if month > began]
    window = {*earlier, period}
    spent, same_days = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
    counts, received = defaultdict(lambda: defaultdict(int)), defaultdict(lambda: defaultdict(int))
    repeated, arrived = defaultdict(list), []
    for row in rows:
        month = row.occurred_on.strftime("%Y-%m")
        if month not in window:
            continue
        if row.account_type == "income":
            received[month][row.name] -= row.amount_minor
            if month == period:
                arrived.append((-row.amount_minor, row))
            continue
        spent[row.name][month] += row.amount_minor
        if row.amount_minor > 0:
            counts[row.name][month] += 1
            repeated[" ".join(row.description.split())].append((month, row.amount_minor, row.name))
        if row.occurred_on.day <= cutoff:
            same_days[row.name][month] += row.amount_minor
    categories = []
    for name, by_month in spent.items():
        now = by_month[period]
        usual = median_high([by_month[m] for m in earlier]) if earlier else None
        usual_by_now = median_high([same_days[name][m] for m in earlier]) if earlier else None
        categories.append({"category": name, "spent": show(now), "purchases": counts[name][period],
            "usual_month": show(usual) if usual is not None else None,
            "usual_by_this_day": show(usual_by_now) if usual_by_now is not None else None,
            "difference": show(now - usual_by_now) if usual_by_now is not None else None,
            "usual_purchases": median_high([counts[name][m] for m in earlier]) if earlier else None,
            "months_with_spending": sum(1 for m in earlier if counts[name][m])})
        categories[-1]["_order"] = max(abs(now), abs(usual or 0))
    categories.sort(key=lambda item: -item.pop("_order"))
    history = []
    for month in [*earlier, period]:
        out, into = sum(by[month] for by in spent.values()), sum(received[month].values())
        history.append({"month": month, "received": show(into), "spent": show(out), "left": show(into - out),
            "received_from": {name: show(value) for name, value in sorted(received[month].items(), key=lambda i: -i[1]) if value},
            **({"running": True} if month == period and running else {})})
    often = [(text, seen) for text, seen in repeated.items() if len({m for m, *_ in seen}) >= 3]
    often.sort(key=lambda item: -sum(amount for _, amount, _ in item[1]))
    return {"period": period, "through": min(last, today).isoformat(), "currency": book.currency,
        "compared_months": earlier, "months": history, "categories": categories,
        # The owner notes the real source of a transfer in its description.
        "received_items": [{"date": row.occurred_on.isoformat(), "description": row.description, "amount": show(value),
            "category": row.name} for value, row in sorted(arrived, key=lambda item: -abs(item[0]))[:25]],
        "repeated": [{"printed_as": text, "category": seen[-1][2], "purchases": len(seen),
            "months": len({m for m, *_ in seen}), "total": show(sum(a for _, a, _ in seen)),
            "typical": show(median_high([a for _, a, _ in seen]))} for text, seen in often[:15]],
        "note": "Usual means the median of the compared months. Card purchases count in full when made, so installments "
            "do not repeat. Received includes money the owner moved in from their own other accounts; received_from shows it "
            "separately, and it is not earnings unless its description in received_items names the real source. Repeated groups identical printed names only."}
