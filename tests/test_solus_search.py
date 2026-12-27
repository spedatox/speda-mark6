"""Whole-ledger transaction search: names as banks print them, honest totals, no silent misses."""
import json
from dataclasses import replace
from uuid import uuid4

import pytest

from app.services.solus.capture import capture
from app.services.solus.commands import SolusError
from app.services.solus.names import closeness
from app.services.solus.search import search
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


async def test_events_page_through_everything_and_respect_the_month(accounting):
    _, owner, book, ids, turn = accounting
    for index in range(45):
        await run_financial_command(owner, {"operation": "post", "command_key": uuid4().hex, "book_id": book,
            "occurrence_key": uuid4().hex, "kind": "expense", "description": "ş" * 480,
            "occurred_on": "2026-07-31" if index % 9 == 0 else "2026-08-01",
            "lines": [{"account_id": ids["Clothing"], "side": "debit", "amount": "1"}, {"account_id": ids["Bank"], "side": "credit", "amount": "1"}]})
    ctx, seen, cursor, pages = await turn("List them"), [], None, 0
    while pages < 20:
        args = {"operation": "events", "period": "2026-08", **({"cursor": cursor} if cursor else {})}
        page = json.loads(await SolusAccountingSkill().execute(args, ctx))
        seen += [(item["id"], item["occurred_on"]) for item in page["items"]]
        pages, cursor = pages + 1, page["next_cursor"]
        if not cursor:
            break
    assert pages > 1 and len(seen) == len(set(seen)) == 40 and {day for _, day in seen} == {"2026-08-01"}


async def payee(state, **changes):
    ctx, _, book, _ = state
    return (await run_financial_command(ctx, {"operation": "payee_put", "command_key": str(uuid4()), "book_id": book, **changes}))["payee"]


async def test_a_confirmed_payee_counts_past_and_future_matches(ledger):
    sure = await income(ledger, "10.00", "FAST ILAYDA BAYRAK")
    masked = await income(ledger, "20.00", "GELEN FAST İL**** BA**** kira")
    married = await income(ledger, "30.00", "FAST ILAYDA SONMEZ kira")
    unnamed = await income(ledger, "40.00", "Elden nakit")
    shop = await expense(ledger, "50.00", "ILAYDA KUAFOR")
    saved = await payee(ledger, name="İlayda Bayrak")
    first = await find(ledger, payee=saved["id"])
    assert {i["id"]: i["printed_name"] for i in first["possible"]} == {
        masked: "İL**** BA****", married: "ILAYDA SONMEZ", shop: "ILAYDA KUAFOR"}
    await payee(ledger, name="ilayda bayrak", add_names=["ILAYDA SONMEZ", "İL**** BA****"], confirm_events=[unnamed], reject_events=[shop])
    later = await income(ledger, "5.00", "IL*** BA*** harclik", "2026-08-20")
    # Its plain name in terms brings everything the payee knows.
    result = await find(ledger, "İlayda Bayrak")
    assert {i["id"] for i in result["items"]} == {sure, masked, married, unnamed, later}
    assert result["totals"]["TRY"] == {"in": "105.00", "out": "0.00", "transfer": "0.00"}
    assert result["possible_count"] == 0 and result["excluded_by_filters"] == {"rejected_for_payee": 1}
    assert (await find(ledger, "kira", payee="İlayda Sönmez"))["count"] == 2


async def test_payee_edits_are_guarded_and_leave_the_ledger_alone(ledger):
    ctx, factory, book, _ = ledger
    event = await income(ledger, "10.00", "MIGROS")
    before = (await find(ledger))["revision"]
    one = await payee(ledger, name="Migros", confirm_events=[event])
    await payee(ledger, name="Şok")
    for bad in ({"name": "Şok", "add_names": ["MİGROS"]}, {"name": "Şok", "confirm_events": [event]}, {"name": "Al"},
                {"name": "Migros", "remove_names": ["Migros"]}, {"name": "Şok", "confirm_events": ["missing"]}, {"payee_id": "missing"}):
        with pytest.raises(SolusError):
            await payee(ledger, **bad)
    assert (await payee(ledger, payee_id=one["id"], rename="Migros Ticaret"))["names"] == ["Migros", "Migros Ticaret"]
    await payee(ledger, payee_id=one["id"], active=False)
    with pytest.raises(SolusError):
        await find(ledger, payee="Migros")
    assert (await find(ledger))["revision"] == before and (await find(ledger, "migros"))["count"] == 1


async def test_groups_sum_to_the_totals_and_sort_and_page_agree(ledger):
    await income(ledger, "100.00", "ILAYDA BAYRAK", "2026-07-01")
    await income(ledger, "50.00", "ILAYDA BAYRAK", "2026-08-01")
    await expense(ledger, "30.00", "MIGROS", "2026-08-02")
    await expense(ledger, "7.00", "Tamir", "2026-08-03", document={"party": "Ali Usta"})
    await post(ledger, "debt_payment", "Card", "Bank", "75.00", "Kart ödemesi", "2026-08-05")
    await payee(ledger, name="İlayda Bayrak")
    async def group(by, **options):
        return {g["label"]: (g["count"], *g["totals"]["TRY"].values()) for g in (await find(ledger, group_by=by, **options))["groups"]}
    assert await group("month") == {"2026-08": (4, "50.00", "37.00", "75.00"), "2026-07": (1, "100.00", "0.00", "0.00")}
    assert await group("payee") == {"İlayda Bayrak": (2, "150.00", "0.00", "0.00"), "No payee": (2, "0.00", "30.00", "75.00"), "Ali Usta": (1, "0.00", "7.00", "0.00")}
    assert await group("category") == {"Earnings": (2, "150.00", "0.00", "0.00"), "Clothing": (2, "0.00", "37.00", "0.00"), "No category": (1, "0.00", "0.00", "75.00")}
    assert await group("account") == {"Bank": (5, "150.00", "112.00", "0.00"), "Card": (1, "75.00", "0.00", "0.00")}
    amounts, cursor = [], None
    while True:
        page = await find(ledger, sort="largest", limit=2, cursor=cursor)
        amounts += [i["amount"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert amounts == ["100.00", "75.00", "50.00", "30.00", "7.00"]


async def test_browser_payees_and_exports(client, ledger):
    from io import BytesIO
    from openpyxl import load_workbook
    csrf = await configure(client)
    await income(ledger, "1250.50", "=HYPERLINK(\"x\") ILAYDA BAYRAK")
    await income(ledger, "20.00", "ILAYDA SONMEZ")
    base = f"/solus/api/v1/books/{ledger[2]}"
    saved = await client.post("/solus/api/v1/commands", headers={"X-Solus-CSRF": csrf}, json={"operation": "payee_put",
        "command_key": "browser-payee-1", "book_id": ledger[2], "name": "İlayda Bayrak"})
    assert saved.status_code == 200, saved.text
    assert [p["name"] for p in (await client.get(base + "/payees")).json()] == ["İlayda Bayrak"]
    asked = {"payee": saved.json()["payee"]["id"], "group_by": "month", "language": "tr"}
    book = load_workbook(BytesIO((await client.get(base + "/export", params=asked)).content))
    assert book.sheetnames == ["Hareketler", "Özet", "Olası eşleşmeler"]
    row = [c.value for c in book["Hareketler"][2]]
    assert book["Hareketler"]["B2"].data_type == "s" and row[1].startswith("=HYPERLINK") and row[4] == 1250.5 and row[2] == "İlayda Bayrak"
    text = (await client.get(base + "/export", params={**asked, "format": "csv"})).content.decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Tarih;Açıklama") and "1250,50" in text and "'=HYPERLINK" in text
    assert (await client.get(base + "/export", params={"format": "exe"})).status_code == 422


async def test_sentinel_saves_a_payee_and_exports(accounting, monkeypatch, tmp_path):
    from app.config import settings
    monkeypatch.setattr(settings, "temp_outputs_dir", str(tmp_path))
    _, owner, book, ids, turn = accounting
    event = (await run_financial_command(owner, {"operation": "post", "command_key": uuid4().hex, "book_id": book,
        "occurrence_key": uuid4().hex, "kind": "income", "description": "FAST ILAYDA SONMEZ", "occurred_on": "2026-08-01",
        "lines": [{"account_id": ids["Bank"], "side": "debit", "amount": "1"}, {"account_id": ids["Salary"], "side": "credit", "amount": "1"}]}))["event_id"]
    ctx = await turn("Evet, İlayda Sönmez kardeşim İlayda Bayrak.")
    skill = SolusAccountingSkill()
    async def call(**args):
        return json.loads(await skill.execute(args, ctx))
    change = {"operation": "payee_put", "name": "İlayda Bayrak", "add_names": ["İlayda Sönmez"]}
    saved = await call(operation="configure", book_id=book, configuration=change)
    assert saved["status"] == "success", saved
    result = await call(operation="search", search={"terms": ["İlayda Bayrak"], "group_by": "year"})
    assert result["items"][0]["id"] == event and result["groups"][0]["totals"]["TRY"]["in"] == "1.00"
    assert (await call(operation="payees"))[0]["names"] == ["İlayda Bayrak", "İlayda Sönmez"]
    sent = await call(operation="export", search={"payee": "İlayda Bayrak"}, language="tr")
    assert sent["status"] == "delivered" and sent["count"] == 1 and len(list(tmp_path.glob("*.xlsx"))) == 1
