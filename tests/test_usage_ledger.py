# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Every provider call leaves one row that says who paid, for what, and why the cache missed."""
import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.config import Settings
from app.models.llm_usage import LLMUsage
from app.schemas.llm import ProviderError
from app.services.llm_client import LLMClient
from app.services.usage_ledger import CacheExplainer, UsageLedger, fingerprint, normalize, price, read_prices, usage_scope
from tests.test_llm_streams import events
from tests.test_model_policy import service

FLASH = "zai:glm-5.3-flash"
TOOL = {"name": "lookup", "description": "find", "input_schema": {"type": "object"}}


def reply(prompt=1000, cached=0, output=50):
    return events({"choices": [{"delta": {"content": "Answer"}}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": output, "prompt_tokens_details": {"cached_tokens": cached},
                  "completion_tokens_details": {"reasoning_tokens": 20}}}, "[DONE]")


def client_for(memory, respond, **config):
    settings = Settings(_env_file=None, zai_api_key="fixture-only", **config)
    ledger = UsageLedger(memory.sessions, settings)
    http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    return LLMClient(service(memory), settings, http_client=http, ledger=ledger), ledger


def ok(body):
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)


async def rows(memory):
    async with memory.sessions() as db:
        return list((await db.execute(select(LLMUsage).order_by(LLMUsage.created_at))).scalars())


@pytest.mark.parametrize("raw,expected", [
    ({"prompt_tokens": 100, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 60}}, (100, 60, 0, 9, 0)),
    ({"prompt_tokens": 100, "completion_tokens": 9, "prompt_cache_hit_tokens": 40}, (100, 40, 0, 9, 0)),
    ({"input_tokens": 100, "input_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 10}, "output_tokens": 9,
      "output_tokens_details": {"reasoning_tokens": 4}}, (100, 30, 10, 9, 4)),
    ({"input_tokens": 10, "cache_read_input_tokens": 70, "cache_creation_input_tokens": 20, "output_tokens": 9}, (100, 70, 20, 9, 0)),
    ({"promptTokenCount": 100, "cachedContentTokenCount": 50, "candidatesTokenCount": 5, "thoughtsTokenCount": 4}, (100, 50, 0, 9, 4)),
])
def test_every_provider_shape_counts_cached_input_once(raw, expected):
    assert tuple(normalize(raw).values()) == expected


def test_missing_usage_is_unknown_not_zero():
    assert normalize({}) is None and normalize(None) is None


def test_price_separates_fresh_and_cached_input():
    rate = read_prices('{"m":{"input":1.4,"cached":0.26,"output":4.4},"bad":{"input":"x"}}')
    assert list(rate) == ["m"]
    tokens = normalize({"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 500}})
    assert price(rate["m"], tokens) == round(500 * 1.4 + 500 * 0.26 + 100 * 4.4)
    assert price(None, tokens) is None
    assert read_prices("not json") == {}
    assert FLASH in read_prices(Settings(_env_file=None).llm_usage_prices)


async def test_a_call_records_who_why_tokens_cost_and_cache(memory):
    client, ledger = client_for(memory, lambda _: ok(reply(1000, 600)))
    with usage_scope(session_id=7):
        await client.create_message(model=FLASH, system="rules", messages=[{"role": "user", "content": "hi"}],
            tools=[TOOL], agent_id="friday", usage={"purpose": "news_follow", "request_id": "r1"})
    row, = await rows(memory)
    assert (row.model, row.agent_id, row.role, row.purpose, row.session_id, row.request_id) == (
        FLASH, "friday", "background", "news_follow", 7, "r1")
    assert (row.input_tokens, row.cached_tokens, row.output_tokens, row.reasoning_tokens) == (1000, 600, 50, 20)
    assert row.cost_microdollars == round(400 * 0.15 + 600 * 0.03 + 50 * 0.5)
    assert row.status == "complete" and row.reported and set(row.parts) == {"tools", "instructions", "messages"}
    await client.close()


async def test_refused_and_broken_calls_are_recorded_without_invented_tokens(memory):
    answers = [httpx.Response(429, json={"error": {"code": "1113"}}),
               ok(events({"choices": [{"delta": {"content": "Par"}}]}))]
    client, _ = client_for(memory, lambda _: answers.pop(0))
    with pytest.raises(ProviderError):
        await client.create_message(model=FLASH, system="", messages=[])
    await client.create_message(model=FLASH, system="", messages=[])
    refused, broken = await rows(memory)
    assert (refused.status, refused.error_code, refused.reported, refused.input_tokens) == ("rejected", "http_402", False, 0)
    assert broken.reported is False and broken.cost_microdollars is None
    await client.close()


async def test_a_ledger_failure_never_breaks_the_reply(memory):
    client, ledger = client_for(memory, lambda _: ok(reply()))
    def broken():
        raise RuntimeError("database is away")
    ledger.sessions = broken
    assert (await client.create_message(model=FLASH, system="", messages=[])).content[0].text == "Answer"
    await client.close()


async def test_tracking_can_be_switched_off(memory):
    client, _ = client_for(memory, lambda _: ok(reply()), llm_usage_tracking_enabled=False)
    await client.create_message(model=FLASH, system="", messages=[])
    assert await rows(memory) == []
    await client.close()


def explain(first, second, *, gap=60, cached=0, sent=10000):
    explainer = CacheExplainer()
    explainer.remember(FLASH, fingerprint(*first), 0)
    return explainer.explain(FLASH, fingerprint(*second), gap, {"input_tokens": sent, "cached_tokens": cached}, 600)


LONG = [{"type": "text", "text": "rule " * 4000, "cache": True}, {"type": "text", "text": "owner " * 2000, "cache": True}]
ASK = [{"role": "user", "content": "first question"}]


def test_a_miss_names_what_changed():
    extra = {**TOOL, "name": "calendar"}
    added = explain((LONG, ASK, [TOOL]), (LONG, ASK, [TOOL, extra]))
    assert added["cache_reason"] == "tools_changed" and "calendar" in added["cache_changed"]
    memory_changed = [LONG[0], {**LONG[1], "text": "someone " * 2000}]
    assert explain((LONG, ASK, []), (memory_changed, ASK, []), cached=6000)["cache_reason"] == "owner_memory_changed"
    rules = [{**LONG[0], "text": "new " + LONG[0]["text"]}, LONG[1]]
    assert explain((LONG, ASK, []), (rules, ASK, []))["cache_reason"] == "instructions_changed"


def test_the_larger_loss_is_named():
    """A new tool after a long shared list: the provider forgot a little, the change cost the rest."""
    many = [{**TOOL, "name": f"tool{n}", "description": "d" * 900} for n in range(8)]
    late_tool = explain((LONG, ASK, many), (LONG, ASK, [*many, TOOL]))
    assert late_tool["reusable_tokens"] > 1024 and late_tool["cache_reason"] == "tools_changed"
    other_chat = (LONG, [{"role": "user", "content": "something else " * 9000}], many)
    assert explain((LONG, ASK, many), other_chat)["cache_reason"] == "provider_miss"


def test_a_miss_on_identical_content_is_expiry_or_the_provider():
    same = (LONG, ASK, [TOOL])
    assert explain(same, same, gap=60)["cache_reason"] == "provider_miss"
    assert explain(same, same, gap=3600)["cache_reason"] == "expired"
    grown = (LONG, [*ASK, {"role": "assistant", "content": "a"}, {"role": "user", "content": "b"}], [TOOL])
    assert explain(same, grown, cached=9900)["cache_reason"] == "new_content"
    assert CacheExplainer().explain(FLASH, fingerprint(*same), 0, {"input_tokens": 9, "cached_tokens": 0}, 600)["cache_reason"] == "first_use"


async def test_summary_filters_and_export(memory):
    sizes = iter([(1000, 0), (1000, 900), (4000, 0)])
    client, ledger = client_for(memory, lambda _: ok(reply(*next(sizes))))
    for agent, purpose, turn in (("speda", "chat", "t1"), ("speda", "chat", "t1"), ("friday", "=news", "t2")):
        await client.create_message(model=FLASH, system="rules", messages=[], agent_id=agent,
                                    usage={"purpose": purpose, "request_id": turn})
    summary = await ledger.summary(1, 1)
    assert summary["totals"]["calls"] == 3 and summary["totals"]["input_tokens"] == 6000
    assert summary["totals"]["cached_tokens"] == 900 and summary["totals"]["missed_calls"] == 2
    assert {g["key"]: g["calls"] for g in summary["groups"]["agent_id"]} == {"friday": 1, "speda": 2}
    assert [t["turn"] for t in summary["turns"]] == ["t2", "t1"]
    assert sum(c["estimated_tokens"] for c in summary["composition"]) == 6000
    assert (await ledger.summary(1, 1, agent_id="friday"))["totals"]["calls"] == 1
    assert (await ledger.summary(2, 1))["totals"]["calls"] == 0

    from app.routers.usage import router
    app = FastAPI()
    app.state.usage_ledger = ledger
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as web:
        listed = (await web.get("/usage/calls", params={"missed": True})).json()
        assert len(listed) == 2 and all(c["cached_tokens"] == 0 for c in listed)
        sheet = (await web.get("/usage/calls.csv")).text
    assert len(sheet.strip().splitlines()) == 4 and "'=news" in sheet
    await client.close()


async def test_old_calls_are_imported_once_and_pruned(memory):
    from app.models.iacon import IaconCall
    at = datetime.now(timezone.utc) - timedelta(days=5)
    async with memory.sessions() as db, db.begin():
        db.add(IaconCall(user_id=1, work_id="w", day="2026-01-01", route={"model": FLASH}, status="complete", created_at=at,
            reserved_tokens=1, reserved_microdollars=0, usage={"prompt_tokens": 100, "completion_tokens": 10}, response={}))
    ledger = UsageLedger(memory.sessions, Settings(_env_file=None, llm_usage_retention_days=3))
    assert await ledger.import_history() == 1
    assert await ledger.import_history() == 0
    row, = await rows(memory)
    assert row.source == "import" and row.purpose == "memory_upkeep" and row.cost_microdollars == 20
    await ledger.prune()
    assert await rows(memory) == []


def test_every_model_call_in_the_app_says_what_it_is_for():
    """A new caller without a purpose would show up as unexplained spending."""
    missing = []
    for path in Path("app").rglob("*.py"):
        if path.parts[1] == "evals" or path.name in {"llm_client.py", "anthropic_client.py", "coordination_budget.py", "orchestrator.py"}:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"create_message", "stream_message"}):
                names = {k.arg for k in node.keywords}
                if "usage" not in names and path.name != "memory_prepare.py":
                    missing.append(f"{path}:{node.lineno}")
    assert missing == []


def test_call_times_carry_a_time_zone():
    """Production's Postgres driver refuses a zoned time in a plain column; SQLite never complains."""
    assert LLMUsage.__table__.c.created_at.type.timezone is True


async def test_odd_labels_are_fitted_instead_of_losing_the_row(memory):
    client, _ = client_for(memory, lambda _: ok(reply()))
    await client.create_message(model=FLASH, system="", messages=[],
        usage={"purpose": "chat", "request_id": "r" * 300, "run_id": 12, "session_id": "7", "step": "first"})
    row, = await rows(memory)
    assert (len(row.request_id), row.run_id, row.session_id, row.step) == (64, "12", 7, None)
    await client.close()
