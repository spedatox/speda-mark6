# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Where every token went: one durable row per provider call, with the cache result explained.

LLMClient reports each attempt here, so no caller can spend unseen. Callers only say why
they are calling, through the `usage` argument or `usage_scope`. Recording never fails a call.

Prompt caches reuse an identical opening. To explain a miss, the opening of each request is
fingerprinted in order (tools, instructions, owner memory, messages) and compared with recent
requests to the same model. Fingerprints stay in memory; message text is never stored here.
"""
import asyncio
from collections import OrderedDict, deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
from time import monotonic
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import String, Integer, case, cast, delete, func, select

from app.database import write_session
from app.models.llm_usage import LLMUsage

logger = logging.getLogger(__name__)

CHUNK = 2000          # characters per fingerprint, so a change inside long text can be located
IMAGE_BYTES = 4000    # an image's base64 length says nothing about its tokens
RECENT_CALLS = 300    # earlier requests remembered per model
RECENT_MODELS = 32
COMPOSITION_ROWS = 5000
IMPORT_BATCH = 500

_scope: ContextVar[dict] = ContextVar("llm_usage_scope", default={})


@contextmanager
def usage_scope(**fields):
    """Label the model calls awaited inside. Do not hold it open across a generator's yield."""
    token = _scope.set({**_scope.get(), **{k: v for k, v in fields.items() if v is not None}})
    try:
        yield
    finally:
        _scope.reset(token)


def turn_usage(context, step=None):
    """Labels for an agent's own loop: the chat, automation or worker that is paying."""
    trigger = context.trigger_payload if isinstance(context.trigger_payload, dict) else {}
    detail = None
    if context.task_role == "worker":
        purpose = "worker"
        detail = context.extra.get("worker_role")
    elif context.triggered_by == "user":
        purpose = "telegram" if trigger.get("channel") == "telegram" else "chat"
    else:
        purpose = f"auto:{trigger.get('type') or context.triggered_by}"
        detail = trigger.get("job")
    return {"purpose": purpose, "detail": detail, "session_id": context.session_id or None,
            "run_id": context.run_id, "request_id": context.request_id, "step": step}


def normalize(usage):
    """Provider usage in one shape, or None when nothing was reported. Input includes cached tokens."""
    usage = usage if isinstance(usage, dict) else {}

    def number(*path):
        value = usage
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0

    if "promptTokenCount" in usage:  # Google: thoughts are billed as output but counted apart
        reasoning = number("thoughtsTokenCount")
        result = (number("promptTokenCount"), number("cachedContentTokenCount"), 0,
                  number("candidatesTokenCount") + reasoning, reasoning)
    elif "prompt_tokens" in usage:  # Chat Completions, DeepSeek
        result = (number("prompt_tokens"),
                  number("prompt_tokens_details", "cached_tokens") or number("prompt_cache_hit_tokens"), 0,
                  number("completion_tokens"), number("completion_tokens_details", "reasoning_tokens"))
    elif "input_tokens_details" in usage:  # Responses
        result = (number("input_tokens"), number("input_tokens_details", "cached_tokens"),
                  number("input_tokens_details", "cache_write_tokens"), number("output_tokens"),
                  number("output_tokens_details", "reasoning_tokens"))
    elif "input_tokens" in usage:  # Anthropic counts cached input outside input_tokens
        read, write = number("cache_read_input_tokens"), number("cache_creation_input_tokens")
        result = (number("input_tokens") + read + write, read, write, number("output_tokens"), 0)
    else:
        return None
    total, cached, written, output, reasoning = result
    cached = min(cached, total)
    return {"input_tokens": total, "cached_tokens": cached, "cache_write_tokens": min(written, total - cached),
            "output_tokens": output, "reasoning_tokens": min(reasoning, output)}


def read_prices(raw):
    """{model: {input, cached, cache_write, output}} in dollars per million tokens; bad entries are ignored."""
    try:
        table = json.loads(raw or "{}")
    except (TypeError, ValueError):
        logger.warning("llm_usage_prices_invalid")
        return {}
    prices = {}
    for model, row in (table.items() if isinstance(table, dict) else ()):
        try:
            rate = {"input": float(row["input"]), "output": float(row["output"])}
            rate["cached"] = float(row.get("cached", rate["input"]))
            rate["cache_write"] = float(row.get("cache_write", rate["input"]))
        except (TypeError, ValueError, KeyError, AttributeError):
            logger.warning("llm_usage_price_ignored", extra={"model": str(model)[:120]})
            continue
        if all(math.isfinite(v) and v >= 0 for v in rate.values()):
            prices[model] = rate
    return prices


def price(rate, tokens):
    """Dollars per million tokens are microdollars per token."""
    if rate is None:
        return None
    fresh = tokens["input_tokens"] - tokens["cached_tokens"] - tokens["cache_write_tokens"]
    return round(fresh * rate["input"] + tokens["cached_tokens"] * rate["cached"]
                 + tokens["cache_write_tokens"] * rate["cache_write"] + tokens["output_tokens"] * rate["output"])


@dataclass(frozen=True, slots=True)
class Part:
    kind: str
    size: int
    mark: bytes
    name: str = ""


def _text(kind, text):
    for start in range(0, len(text), CHUNK):
        raw = text[start:start + CHUNK].encode("utf-8", "replace")
        yield Part(kind, len(raw), hashlib.blake2b(raw, digest_size=12).digest())


def _value(kind, value, name=""):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8", "replace")
    return Part(kind, len(raw), hashlib.blake2b(raw, digest_size=12).digest(), name)


def _image(block):
    return Part("images", IMAGE_BYTES, _value("images", block.get("source") or block).mark)


def fingerprint(system, messages, tools):
    """The request in the order providers read it: tools, system, then the conversation."""
    parts = [_value("tools", tool, str(tool.get("name", ""))) for tool in tools or []]
    segments = getattr(system, "segments", None) or (system if isinstance(system, list) else None)
    if segments is None:
        parts.extend(_text("instructions", str(system or "")))
    else:
        cached = iter(("instructions", "owner_memory"))
        for segment in segments:
            kind = next(cached, "owner_memory") if segment.get("cache") else "turn_context"
            parts.extend(_text(kind, segment.get("text", "")))
    for message in messages or []:
        content = message.get("content")
        mine = message.get("role") == "assistant"
        for block in [{"type": "text", "text": content}] if isinstance(content, str) else content or []:
            kind = block.get("type") if isinstance(block, dict) else None
            if kind == "text":
                text = block.get("text", "")
                label = ("turn_context" if text.startswith("<turn_context>") else
                         "step_guidance" if text.startswith("<step_guidance>") else
                         "replies" if mine else "messages")
                parts.extend(_text(label, text))
            elif kind == "image":
                parts.append(_image(block))
            elif kind == "tool_use":
                parts.append(_value("tool_calls", [block.get("name"), block.get("input")], str(block.get("name", ""))))
            elif kind == "tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    for item in inner:
                        if isinstance(item, dict) and item.get("type") == "image":
                            parts.append(_image(item))
                        else:
                            parts.extend(_text("tool_results", item.get("text", "") if isinstance(item, dict) else str(item)))
                else:
                    parts.extend(_text("tool_results", str(inner or "")))
    return parts


def _shared(new, old):
    """(index of the first difference, bytes that match before it)."""
    size = 0
    for index, (a, b) in enumerate(zip(new, old)):
        if a.mark != b.mark:
            return index, size
        size += a.size
    return min(len(new), len(old)), size


# Parts that stay the same from turn to turn, so a change in one throws away everything after it.
FIXED = ("tools", "instructions", "owner_memory", "turn_context", "step_guidance")


class CacheExplainer:
    """Compares a request with recent ones to the same model and says why input was not reused."""

    def __init__(self):
        self.recent: OrderedDict[str, deque] = OrderedDict()

    def remember(self, model, parts, at):
        calls = self.recent.setdefault(model, deque(maxlen=RECENT_CALLS))
        self.recent.move_to_end(model)
        calls.append((at, parts))
        while len(self.recent) > RECENT_MODELS:
            self.recent.popitem(last=False)

    def explain(self, model, parts, at, tokens, idle_limit):
        total = sum(p.size for p in parts) or 1
        best = {}
        for seen, old in self.recent.get(model, ()):
            fresh = at - seen <= idle_limit
            index, size = _shared(parts, old)
            # The latest of equally good matches is the one a cache would still hold.
            if fresh not in best or size >= best[fresh][1]:
                best[fresh] = (index, size, seen, old)
        if not best:
            return {"cache_reason": "first_use", "cache_changed": None, "reusable_tokens": 0, "idle_seconds": None}
        warm, cold = best.get(True), best.get(False)
        index, size, seen, old = warm or cold
        if warm and cold and cold[1] > warm[1] * 1.25:
            index, size, seen, old = cold
        sent, cached = tokens["input_tokens"], tokens["cached_tokens"]
        reusable = min(sent, round(sent * size / total))
        result = {"cache_changed": None, "reusable_tokens": reusable, "idle_seconds": max(0, round(at - seen))}
        ended = index >= len(old) or index >= len(parts)
        kind, names = None, []
        if not ended:
            new, was = parts[index], old[index]
            # Content that only one request carries is what broke the match, whichever side it is on.
            kind = next((k for k in FIXED if k in (new.kind, was.kind)), new.kind)
            names = [f"{label} {part.name}" for label, part in (("now", new), ("before", was)) if part.name]
        # A changed tool can cost far more than what the provider forgot before it: name the larger loss.
        # A different conversation is not a loss, so it never hides one.
        broken = sent - reusable if kind in FIXED else 0
        if reusable >= 1024 and cached < reusable * 0.7 and reusable - cached >= broken:
            # The same opening was sent before, yet the provider charged for it again.
            return {**result, "cache_reason": "expired" if at - seen > idle_limit else "provider_miss"}
        if ended:
            return {**result, "cache_reason": "new_content"}
        return {**result, "cache_reason": f"{kind}_changed", "cache_changed": ", ".join(names)[:200] or None}


def _fit(row):
    """Make labels fit their columns: Postgres refuses a whole row for one long or mistyped id."""
    fitted = {}
    for key, value in row.items():
        kind = LLMUsage.__table__.c[key].type
        if isinstance(kind, String) and value is not None:
            value = str(value)[:kind.length]
        elif key in ("session_id", "step") and not isinstance(value, int):
            value = int(value) if str(value).isdigit() else None
        fitted[key] = value
    return fitted


class UsageLedger:
    def __init__(self, sessions, settings):
        self.sessions, self.settings = sessions, settings
        self.explainer = CacheExplainer()
        self._import = None

    def _day(self, moment):
        return moment.astimezone(ZoneInfo(self.settings.owner_timezone)).date().isoformat()

    def begin(self, *, model, user_id, agent_id, role, usage, system, messages, tools, attempt=1):
        """Fingerprint one attempt before it is sent. Returns None when tracking is off or fails."""
        if not self.settings.llm_usage_tracking_enabled:
            return None
        try:
            labels = {**_scope.get(), **{k: v for k, v in (usage or {}).items() if v is not None}}
            parts = fingerprint(system, messages, tools)
            return {"parts": parts, "at": monotonic(), "row": dict(
                id=uuid4().hex, user_id=user_id, created_at=datetime.now(timezone.utc), model=model,
                agent_id=agent_id, role=role, attempt=attempt, source="live",
                purpose=str(labels.get("purpose") or "unlabelled")[:64],
                detail=str(labels["detail"])[:200] if labels.get("detail") else None,
                session_id=labels.get("session_id"), run_id=labels.get("run_id"),
                request_id=labels.get("request_id"), step=labels.get("step"),
                request_bytes=sum(p.size for p in parts))}
        except Exception:  # noqa: BLE001 — accounting must never stop a reply
            logger.exception("llm_usage_begin_failed")
            return None

    async def finish(self, call, status, *, usage=None, error_code=None):
        if call is None:
            return
        try:
            row, parts = call["row"], call["parts"]
            tokens = normalize(usage)
            row.update(day=self._day(row["created_at"]), status=status, error_code=error_code,
                       duration_ms=round((monotonic() - call["at"]) * 1000), reported=tokens is not None)
            kinds = {}
            for part in parts:
                kinds[part.kind] = kinds.get(part.kind, 0) + part.size
            row["parts"] = kinds
            if tokens is not None:
                row.update(tokens)
                row["cost_microdollars"] = price(read_prices(self.settings.llm_usage_prices).get(row["model"]), tokens)
                row.update(self.explainer.explain(row["model"], parts, call["at"], tokens,
                                                  self.settings.llm_usage_cache_idle_minutes * 60))
            if status != "rejected":  # a refused request never reached a cache
                self.explainer.remember(row["model"], parts, call["at"])
            async with write_session(self.sessions) as db:
                db.add(LLMUsage(**_fit(row)))
        except Exception:  # noqa: BLE001 — accounting must never stop a reply
            logger.exception("llm_usage_record_failed")

    # ── Startup ───────────────────────────────────────────────────────────────

    def start(self):
        self._import = asyncio.create_task(self._prepare())

    async def close(self):
        if self._import:
            self._import.cancel()
            await asyncio.gather(self._import, return_exceptions=True)

    async def _prepare(self):
        try:
            count = await self.import_history()
            await self.prune()  # after the import, which would otherwise bring old rows back
            if count:
                logger.info("llm_usage_history_imported", extra={"calls": count})
        except Exception:  # noqa: BLE001
            logger.exception("llm_usage_prepare_failed")

    async def prune(self):
        days = self.settings.llm_usage_retention_days
        if days:
            async with write_session(self.sessions) as db:
                await db.execute(delete(LLMUsage).where(
                    LLMUsage.created_at < datetime.now(timezone.utc) - timedelta(days=days)))

    async def import_history(self):
        """Copy the real counts kept before this ledger existed. Safe to repeat.

        Agent turns and memory upkeep kept provider usage; small background checks did not,
        so those cannot be recovered. Old prompts are gone, so misses stay unexplained.
        """
        from app.models.coordination import CoordinationRun, ModelCallReceipt, Room
        from app.models.iacon import IaconCall
        async with self.sessions() as db:
            first = await db.scalar(select(func.min(LLMUsage.created_at)).where(LLMUsage.source == "live"))
            known = set((await db.execute(select(LLMUsage.id).where(LLMUsage.source == "import"))).scalars())
            calls = select(ModelCallReceipt.id, ModelCallReceipt.call_key, ModelCallReceipt.route, ModelCallReceipt.usage,
                CoordinationRun.id, CoordinationRun.user_id, CoordinationRun.created_at, Room.lead, Room.session_id).join(
                CoordinationRun, CoordinationRun.id == ModelCallReceipt.run_id).join(
                Room, Room.id == CoordinationRun.room_id).where(ModelCallReceipt.status == "complete")
            upkeep = select(IaconCall.id, IaconCall.work_id, IaconCall.route, IaconCall.usage,
                IaconCall.user_id, IaconCall.created_at).where(IaconCall.status == "complete")
            if first is not None:
                if first.tzinfo:  # the older tables keep plain UTC times
                    first = first.astimezone(timezone.utc).replace(tzinfo=None)
                calls = calls.where(CoordinationRun.created_at < first)
                upkeep = upkeep.where(IaconCall.created_at < first)
            found = [dict(id=f"turn-{i}", route=route, usage=usage, user_id=owner, created_at=at, agent_id=lead,
                          role="imported", purpose="agent_turn", run_id=run, session_id=session,
                          step=int(key.rsplit(":", 1)[1]) if key.rsplit(":", 1)[-1].isdigit() else None)
                     for i, key, route, usage, run, owner, at, lead, session in (await db.execute(calls)).all()]
            found += [dict(id=f"memory-{i}", route=route, usage=usage, user_id=owner, created_at=at, agent_id="orion",
                           role="background", purpose="memory_upkeep", detail=str(work)[:200])
                      for i, work, route, usage, owner, at in (await db.execute(upkeep)).all()]
        prices, rows = read_prices(self.settings.llm_usage_prices), []
        for item in found:
            route, tokens = item.pop("route"), normalize(item.pop("usage"))
            model = route.get("model") if isinstance(route, dict) else None
            if tokens is None or not model or item["id"][:48] in known or item["created_at"] is None:
                continue
            at = item["created_at"]
            at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            rows.append(LLMUsage(**{**item, **tokens, "id": item["id"][:48], "created_at": at, "day": self._day(at),
                "model": model, "source": "import", "status": "complete", "reported": True, "attempt": 1,
                "request_bytes": 0, "cost_microdollars": price(prices.get(model), tokens)}))
        for start in range(0, len(rows), IMPORT_BATCH):
            async with write_session(self.sessions) as db:
                db.add_all(rows[start:start + IMPORT_BATCH])
        return len(rows)

    # ── Reading ───────────────────────────────────────────────────────────────

    def _where(self, user_id, days=None, **filters):
        rules = [LLMUsage.user_id == user_id]
        if days:
            first = datetime.now(ZoneInfo(self.settings.owner_timezone)).date() - timedelta(days=days - 1)
            rules.append(LLMUsage.day >= first.isoformat())
        for key in ("model", "agent_id", "purpose", "day", "request_id", "cache_reason", "status"):
            if filters.get(key):
                rules.append(getattr(LLMUsage, key) == filters[key])
        if filters.get("session_id") is not None:
            rules.append(LLMUsage.session_id == filters["session_id"])
        return rules

    async def summary(self, user_id, days, **filters):
        rules = self._where(user_id, days, **filters)
        unpriced = (LLMUsage.reported.is_(True)) & (LLMUsage.cost_microdollars.is_(None))
        sums = [func.count().label("calls")]
        sums += [func.coalesce(func.sum(getattr(LLMUsage, key)), 0).label(key) for key in (
            "input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens", "cost_microdollars")]
        sums += [func.coalesce(func.sum(case((rule, 1), else_=0)), 0).label(name) for name, rule in (
            ("rejected_calls", LLMUsage.status == "rejected"), ("unpriced_calls", unpriced),
            ("unreported_calls", (LLMUsage.status != "rejected") & LLMUsage.reported.is_(False)),
            ("missed_calls", LLMUsage.reported.is_(True) & (LLMUsage.cached_tokens == 0)))]

        def read(row, **extra):
            # PostgreSQL sums arrive as Decimal.
            return {**extra, **{column.name: int(getattr(row, column.name)) for column in sums}}

        async with self.sessions() as db:
            result = {"days": days, "totals": read((await db.execute(select(*sums).where(*rules))).one()), "groups": {}}
            for name in ("day", "model", "agent_id", "purpose", "cache_reason"):
                column = getattr(LLMUsage, name)
                spent = func.coalesce(func.sum(LLMUsage.cost_microdollars), 0)
                scope = [*rules, LLMUsage.reported.is_(True)] if name == "cache_reason" else rules
                rows = (await db.execute(select(column.label("group_key"), *sums).where(*scope).group_by(column).order_by(
                    *([column.desc()] if name == "day" else [spent.desc(), func.sum(LLMUsage.input_tokens).desc()]))))
                result["groups"][name] = [read(row, key=row.group_key or "not_recorded") for row in rows]
            turn = func.coalesce(LLMUsage.request_id, LLMUsage.run_id)
            rows = await db.execute(select(turn.label("turn"), func.min(LLMUsage.agent_id).label("agent_id"),
                func.min(LLMUsage.purpose).label("purpose"), func.min(LLMUsage.detail).label("detail"),
                func.min(LLMUsage.session_id).label("session_id"), func.min(LLMUsage.created_at).label("created_at"), *sums)
                .where(*rules, turn.is_not(None)).group_by(turn)
                .order_by(func.coalesce(func.sum(LLMUsage.cost_microdollars), 0).desc(),
                          func.sum(LLMUsage.input_tokens).desc()).limit(20))
            result["turns"] = [read(row, turn=row.turn, agent_id=row.agent_id, purpose=row.purpose, detail=row.detail,
                                    session_id=row.session_id, created_at=utc(row.created_at)) for row in rows]
            sizes = (await db.execute(select(LLMUsage.parts, LLMUsage.input_tokens, LLMUsage.request_bytes).where(
                *rules, LLMUsage.source == "live", LLMUsage.reported.is_(True))
                .order_by(LLMUsage.created_at.desc()).limit(COMPOSITION_ROWS))).all()
        kinds = {}
        for parts, sent, size in sizes:
            for kind, amount in (parts or {}).items():
                kinds[kind] = kinds.get(kind, 0) + sent * amount / max(size, 1)
        # Providers report one input total; the split follows each part's share of the bytes sent.
        result["composition"] = [{"kind": kind, "estimated_tokens": round(tokens)}
                                 for kind, tokens in sorted(kinds.items(), key=lambda item: -item[1])]
        return result

    async def calls(self, user_id, *, days=None, limit=100, offset=0, missed=False, **filters):
        rules = self._where(user_id, days, **filters)
        if missed:
            rules += [LLMUsage.reported.is_(True), cast(LLMUsage.cached_tokens, Integer) * 2 < LLMUsage.input_tokens]
        async with self.sessions() as db:
            rows = (await db.execute(select(LLMUsage).where(*rules).order_by(
                LLMUsage.created_at.desc(), LLMUsage.step.desc(), LLMUsage.id).limit(limit).offset(offset))).scalars()
            return [as_dict(row) for row in rows]


COLUMNS = [column.name for column in LLMUsage.__table__.columns if column.name != "user_id"]


def utc(moment):
    return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).isoformat() if moment else None


def as_dict(row):
    return {**{name: getattr(row, name) for name in COLUMNS}, "created_at": utc(row.created_at)}
