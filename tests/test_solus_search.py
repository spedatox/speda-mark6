"""Whole-ledger transaction search: names as banks print them, honest totals, no silent misses."""
import json
from dataclasses import replace
from uuid import uuid4

import pytest

from app.services.solus.capture import capture
from app.services.solus.commands import SolusError
from app.services.solus.search import closeness, search
from app.services.solus.store import run_financial_command
from app.skills.solus import SolusAccountingSkill
from tests.test_solus_capture import accounting
from tests.test_solus_core import ledger
from tests.test_solus_http import client, configure


async def post(state, kind, debit, credit, amount, text, day, **extra):
    ctx, _, book, ids = state
    return (await run_financial_command(ctx, {"operation": "post", "command_key": str(uuid4()), "book_id": book,
        "occurrence_key": str(uuid4()), "kind": kind, "description": text, "occurred_on": day,
        "lines": [{"account_id": ids[debit], "side": "debit", "amount": amount},
                  {"account_id": ids[credit], "side": "credit", "amount": amount}], **extra}))["event_id"]


async def income(state, amount, text, day="2026-08-10", **extra):
    return await post(state, "income", "Bank", "Earnings", amount, text, day, **extra)


async def expense(state, amount, text, day="2026-08-10", **extra):
    return await post(state, "expense", "Clothing", "Bank", amount, text, day, **extra)


async def find(state, *terms, **options):
    _, factory, book, _ = state
    paging = {k: options.pop(k) for k in ("cursor", "limit", "whole_words") if k in options}
    async with factory() as db:
        return await search(db, 1, book, {"terms": list(terms), **options}, **paging)


async def test_finds_every_transaction_with_a_person_beyond_the_recent_feed(ledger):
    first = await income(ledger, "1500.00", "GELEN FAST - ILAYDA BAYRAK - kira", "2024-02-01")
    second = await income(ledger, "250.50", "İLAYDA BAYRAK'tan havale", "2025-06-01")
    sent = await expense(ledger, "100.00", "FAST Alıcı: İlayda Bayrak", "2025-07-01")
    for index in range(60):
        await expense(ledger, "10.00", f"MIGROS {index}")
    result = await find(ledger, "İlayda Bayrak")
    assert [i["id"] for i in result["items"]] == [sent, second, first]
    assert result["totals"] == {"TRY": {"in": "1750.50", "out": "100.00", "transfer": "0.00"}}
    assert result["searched"]["transactions"] == 63 and result["searched"]["first"] == "2024-02-01"
    received = await find(ledger, "ilayda bayrak", direction="in")
    assert received["count"] == 2 and received["excluded_by_filters"] == {"direction_out": 1}


async def test_weaker_names_are_possible_and_never_in_totals(ledger):
    sure = await income(ledger, "10.00", "FAST ILAYDA BAYRAK")
    for text in ("FAST İL**** BA****", "FAST ILAYDA BAYR", "FAST ILAYDA SONMEZ", "FAST ILYADA BAYRAK"):
        await income(ledger, "20.00", text)
    await income(ledger, "30.00", "FAST ALPER BAYRAK")  # a shared surname is somebody else
    result = await find(ledger, "İlayda Bayrak")
    assert [i["id"] for i in result["items"]] == [sure] and result["totals"]["TRY"]["in"] == "10.00"
    assert result["possible_count"] == 4 and all(i["possible_because"] for i in result["possible"])
    # Knowing the married name makes it certain.
    assert (await find(ledger, "İlayda Bayrak", "İlayda Sönmez"))["count"] == 2


@pytest.mark.parametrize("word,token,expected", [
    ("ilayda", "ilaydadan", 3), ("ilaydaya", "ilayda", 3), ("market", "marketten", 3),
    ("kerim", "kerime", 2), ("sami", "samiye", 2), ("bayrak", "bayraktar", 2), ("spotify", "spotifystockholm", 2),
    ("ali", "alisveris", 0), ("ilayda", "il***", 1), ("ilayda", "me***", 0), ("migros", "decathlon", 0)])
def test_word_closeness(word, token, expected):
    assert closeness(word, token, True) == expected


async def test_reversed_transactions_are_shown_but_not_counted(ledger):
    ctx, _, book, _ = ledger
    await income(ledger, "10.00", "İlayda Bayrak")
    undone = await income(ledger, "500.00", "İlayda Bayrak")
    await run_financial_command(ctx, {"operation": "reverse", "command_key": str(uuid4()), "book_id": book,
        "event_id": undone, "occurred_on": "2026-08-11", "reason": "İlayda Bayrak recorded twice"})
    result = await find(ledger, "İlayda Bayrak")
    assert result["count"] == 2 and result["reversed_count"] == 1 and result["totals"]["TRY"]["in"] == "10.00"
    assert {i["id"]: i["reversed"] for i in result["items"]}[undone] is True


async def test_filters_party_iban_category_and_pages(ledger):
    await expense(ledger, "40.00", "Shirt", "2026-01-05", document={"party": "Mavi Jeans"})
    await expense(ledger, "1250.00", "TR12 0006 4000 0011 2345 6789 01 hesabına", "2026-02-05")
    await post(ledger, "debt_payment", "Card", "Bank", "75.00", "Kart ödemesi", "2026-03-05")
    assert (await find(ledger, "mavi"))["items"][0]["counterparty"] == "Mavi Jeans"
    assert (await find(ledger, "TR120006400000112345678901"))["count"] == 1
    assert (await find(ledger, "clothing"))["count"] == 2  # category names are searchable
    assert (await find(ledger, category="Clothing", min_amount="1.000,00"))["count"] == 1
    assert (await find(ledger, account="card"))["totals"]["TRY"]["transfer"] == "75.00"
    dated = await find(ledger, "mavi", since="2026-02-01")
    assert dated["count"] == 0 and dated["excluded_by_filters"] == {"date": 1} and "not proof" in dated["next_step"]
    seen, cursor = [], None
    while True:
        page = await find(ledger, limit=1, cursor=cursor)
        assert page["count"] == 3
        seen += [i["occurred_on"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ["2026-03-05", "2026-02-05", "2026-01-05"]
    for bad in ({"category": "Nonexistent"}, {"min_amount": "lots"}, {"cursor": "nonsense"}):
        with pytest.raises(SolusError):
            await find(ledger, **bad)
    with pytest.raises(SolusError):
        async with ledger[1]() as db:
            await search(db, 2, ledger[2], {"terms": ["mavi"]})


async def test_typing_matches_unfinished_words(ledger):
    await expense(ledger, "40.00", "MIGROS")
    assert (await find(ledger, "mig", whole_words=False))["count"] == 1
    assert (await find(ledger, "mig"))["count"] == 0


async def test_browser_search_route(client, ledger):
    await configure(client)
    await income(ledger, "10.00", "İLAYDA BAYRAK")
    base = f"/solus/api/v1/books/{ledger[2]}/search"
    found = await client.get(base, params={"q": "ilay", "direction": "in"})
    assert found.status_code == 200 and found.json()["count"] == 1 and found.json()["items"][0]["lines"]
    for bad in ({"since": "yesterday"}, {"direction": "sideways"}, {"min_amount": "x", "q": "ilay"}):
        assert (await client.get(base, params=bad)).status_code == 422


async def test_sentinel_records_a_counterparty_and_finds_it_without_a_book_id(accounting):
    _, _, _, _, turn = accounting
    line = "14.08.2026 GELEN FAST 5.000,00 TL"
    ctx = await turn("Statement\nILAYDA BAYRAK\n" + line)
    facts = {"kind": "income", "amount": "5.000,00", "description": "Transfer", "quote": line,
        "to_account": "Bank", "category": "Salary"}
    named = {**facts, "counterparty": "İlayda Bayrak"}
    first = await capture(ctx, named)
    assert first["status"] == "success"
    # A retry that words or omits the counterparty differently is still the same occurrence.
    assert await capture(ctx, facts) == first and await capture(ctx, {**named, "counterparty": "Ilayda"}) == first
    other = "15.08.2026 GELEN EFT 70,00 TL"
    late = await turn("ILAYDA BAYRAK\n" + other)
    unnamed = {**facts, "amount": "70", "quote": other}
    recorded = await capture(late, unnamed)
    assert await capture(late, {**unnamed, "counterparty": "İlayda Bayrak"}) == recorded
    skill = SolusAccountingSkill()
    result = json.loads(await skill.execute({"operation": "search", "search": {"terms": ["ilayda bayrak"]}}, ctx))
    assert result["count"] == 1 and result["totals"]["TRY"]["in"] == "5000.00"
    assert result["items"][0] == {"id": first["event_id"], "date": "2026-08-14", "description": line, "kind": "income",
        "direction": "in", "amount": "5000.00", "currency": "TRY", "from": "Salary", "to": "Bank", "counterparty": "İlayda Bayrak"}
    assert [i["possible_because"] for i in result["possible"]] == ["named only in the source text around this line"]
    empty = json.loads(await skill.execute({"operation": "search", "search": {"terms": ["my sister"]}}, ctx))
    assert empty["count"] == 0 and "memory_lookup" in empty["next_step"]
    assert json.loads(await skill.execute({"operation": "search"}, replace(ctx, agent_id="speda")))["status"] == "rejected"


async def test_a_full_page_of_long_lines_fits_the_tool_preview(accounting):
    _, owner, book, ids, turn = accounting
    for index in range(55):
        await run_financial_command(owner, {"operation": "post", "command_key": uuid4().hex, "book_id": book,
            "occurrence_key": uuid4().hex, "kind": "expense", "description": "İlayda Bayrak " + "ş" * 480, "occurred_on": "2026-08-01",
            "lines": [{"account_id": ids["Clothing"], "side": "debit", "amount": "1"}, {"account_id": ids["Bank"], "side": "credit", "amount": "1"}]})
    ctx = await turn("List them")
    result = json.loads(await SolusAccountingSkill().execute({"operation": "search", "search": {"terms": ["İlayda Bayrak"]}}, ctx))
    assert result["count"] == 55 and len(result["items"]) == 40 and result["next_cursor"]
