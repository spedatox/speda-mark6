"""One provider-free serving path for initial context and deliberate lookup."""
import asyncio
from datetime import date, datetime, timedelta
import json
import logging
from time import monotonic
from zoneinfo import ZoneInfo
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.memory_runtime import Deadline, EvidenceSection, MemoryPacket, token_upper_bound
from app.services.memory_store import fold
from app.services.owner_time import owner_iso
from app.services.semantic_index import rrf_fuse, mmr_order
from app.services.memory_query import (
    async_turn_query, conversation_content, query_terms, turn_query,
)

logger = logging.getLogger(__name__)


def _parse_iso_day(value) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def classify_state_phase(payload: dict, today: date) -> tuple[str, int]:
    """Classify any situational state's temporal phase relative to today."""
    starts_on = _parse_iso_day(payload.get("starts_on"))
    ends_on = _parse_iso_day(payload.get("ends_on"))
    status = str(payload.get("status") or "open")
    soon_cutoff = today + timedelta(days=7)
    if starts_on and ends_on:
        if starts_on <= today <= ends_on:
            return ("active_now", 0)
        if today < starts_on <= soon_cutoff:
            return ("upcoming_soon", 1)
        if today > ends_on:
            return ("ended_unconfirmed", 4)
        return ("planned_later", 5)
    if starts_on:
        if starts_on <= today:
            return ("active_now", 0)
        if starts_on <= soon_cutoff:
            return ("upcoming_soon", 1)
        return ("planned_later", 5)
    if ends_on:
        if today <= ends_on:
            return ("active_now", 0)
        return ("ended_unconfirmed", 4)
    if status == "active":
        return ("active_now", 2)
    return ("open_situation", 3)


def _salience_rank(value) -> int:
    return {"high": 0, "normal": 1, "low": 2}.get(str(value or "normal"), 1)


def section_block(section, title, *, today: date, prior_context=None, supports=None) -> tuple[str, str]:
    data = section if isinstance(section, EvidenceSection) else EvidenceSection.model_validate(section)
    handle = f"source:{data.source_id}:{data.start}:{data.end}"
    warnings = []
    if data.fragment:
        warnings.append("Source fragment; surrounding context/qualifiers may be omitted")
    if data.historical or (data.valid_until and data.valid_until <= today):
        warnings.append("historical; not evidence of current status")
    if data.review_on and data.review_on <= today:
        warnings.append("review overdue; current status unverified")
    return handle, json.dumps({"source": handle, "topic": title, **({"supports": supports} if supports else {}),
        "attribution": data.attribution, "text": data.text,
        "valid_from": str(data.valid_from) if data.valid_from else None,
        "valid_until": str(data.valid_until) if data.valid_until else None,
        "prior_context_only": prior_context,
        "warnings": warnings}, ensure_ascii=False, separators=(",", ":"))


class MemoryRuntime:
    def __init__(self, store, *, prepare_timeout=None, lookup_timeout=None, settings=None):
        if settings is None:
            from app.config import settings
        self.store = store
        self.settings = settings
        self.prepare_timeout = settings.memory_prepare_deadline_ms / 1000 if prepare_timeout is None else prepare_timeout
        self.lookup_timeout = settings.memory_lookup_deadline_ms / 1000 if lookup_timeout is None else lookup_timeout
        self.recent_timeout = settings.memory_recent_deadline_ms / 1000
        self.restore_timeout = settings.memory_recent_restore_deadline_ms / 1000
        self.turn_seconds = settings.memory_turn_deadline_ms / 1000
        self.epoch_reserve = settings.memory_epoch_check_reserve_ms / 1000
        self.recent_reserve_bytes = settings.memory_recent_reserve_bytes
        self.recent_ceiling_bytes = settings.memory_recent_ceiling_bytes
        self.lookup_batches = settings.memory_lookup_batches_per_turn
        self.semantic_threshold = settings.memory_semantic_threshold
        self.semantic_threshold_historical = settings.memory_semantic_threshold_historical
        self.standing_fallback = settings.memory_standing_fallback_enabled
        self.standing_max_age = settings.memory_standing_fallback_max_age_seconds
        # (user_id, agent_id) -> last verified standing context; lives on app.state with this runtime.
        self._standing: dict[tuple[int, str], dict] = {}
        self._ready = False
        from app.services.continuity_log import ContinuityLog
        from app.services.owner_model import OwnerModel
        self.owner_model = OwnerModel(store, settings=settings)
        self.continuity_log = ContinuityLog(store, settings=settings)

    async def prepare(self, context) -> MemoryPacket:
        """Owner model and continuity log alongside turn recall.

        They are additive for now: L0 carries one line per person, so hiding its spans
        from turn recall would cost the full evidence on turns that are about that
        person. Deduplication lands with the L2 work (design §8, Phase 4).
        """
        extra = getattr(context, "extra", None)
        if extra is None:
            return await self._prepare(context)
        (block, log, loops), packet = await asyncio.gather(
            asyncio.gather(self.owner_model.get(context), self.continuity_log.get(context),
                           self._open_loops(context)),
            self._prepare(context))
        extra["owner_model"] = block if block is not None and block.text else None
        extra["continuity_log"] = log if log is not None and log.text else None
        extra["open_loops"] = loops
        return packet

    async def _open_loops(self, context):
        """What the owner is waiting on, for every agent in every context. Empty when unavailable."""
        from app.services.open_loops import fetch_open
        try:
            async with asyncio.timeout(self.settings.memory_owner_model_deadline_ms / 1000):
                async with self.store.reader() as db:
                    return await fetch_open(db, context.user_id)
        except Exception:
            logger.info("open_loops_unavailable", extra={"request_id": getattr(context, "request_id", "")})
            return []

    async def _prepare(self, context) -> MemoryPacket:
        query = await async_turn_query(context)
        owner_chat = context.triggered_by == "user"
        # Every automated job speaks to the owner, so every one gets the recent conversations
        # it may be continuing — not only attention watches and briefings.
        personal_job = context.triggered_by == "n8n" and bool(context.trigger_payload.get("automation_key"))
        if not (context.run_id and (owner_chat or personal_job)
                and "memory_lookup" in (context.allowed_tools or ())):
            return await self._read(context, query, automatic=True)
        started = monotonic()
        budget = context.memory_budget
        already_elapsed = budget.elapsed_seconds
        packet, recent_read = await asyncio.gather(
            self._read(context, query, automatic=True, reserved_bytes=min(self.recent_reserve_bytes, budget.automatic_limit // 3)),
            self._recent(context, query, min(self.recent_timeout, self.prepare_timeout, max(0, self.turn_seconds - already_elapsed))),
        )
        recent, packet.recent_coverage, packet.recent_elapsed_ms = recent_read
        byte_ceiling = min(self.recent_ceiling_bytes, budget.automatic_limit - packet.token_upper_bound, budget.turn_limit - budget.used)
        # Preserve both speakers when long replies would crowd the owner turn out.
        for length in (600, 320, 160):
            if token_upper_bound(json.dumps(recent, ensure_ascii=False)) <= byte_ceiling:
                break
            for item in recent:
                if len(item["text"]) > length:
                    item["text"] = item["text"][:length]
                    item["partial_message"] = True
        while recent and token_upper_bound(json.dumps(recent, ensure_ascii=False)) > byte_ceiling:
            recent.pop()
        if not recent and packet.recent_coverage in {"recent_episodes", "indexed_episode"}:
            packet.recent_coverage = "packing_limit"
        if recent:
            packet.recent_conversation = recent
            packet.recent_reference_count = len(recent)
            budget.used += token_upper_bound(json.dumps(recent, ensure_ascii=False))
        elapsed = monotonic() - started
        budget.elapsed_seconds = already_elapsed + elapsed
        packet.elapsed_ms = elapsed * 1000
        logger.info("foreground_context", extra={"request_id": context.request_id, **packet.diagnostics()})
        return packet

    async def _recent(self, context, query, seconds, *, reference_ids=()):
        """The latest owner conversation by recency, then earlier ones close in meaning.

        Recency comes first and does not depend on the new message: "hey bud" after a
        night's talk must still see that talk. It also does not wait for the background
        interpreter, so a conversation is in front of the agent the moment it ends.
        """
        from datetime import timezone as utc_zone
        from app.services.history_lookup import search_archive

        deadline = Deadline.after(seconds)
        started = monotonic()
        try:
            async with asyncio.timeout(deadline.remaining()):
                async def search(text, **scope):
                    async with self.store.reader(deadline) as db:
                        return await search_archive(db, context, text, continuity=True, deadline=deadline, **scope)

                if reference_ids:
                    result = await search(query, index=self.store.archive, limit=len(reference_ids),
                                          reference_ids=reference_ids)
                    return (result.get("results", []), result.get("coverage", result["status"]),
                            (monotonic() - started) * 1000)

                async def latest_conversation():
                    tail_size = self.settings.memory_recent_tail_messages
                    if not tail_size:
                        return []
                    now = (datetime.fromisoformat(context.prompt_datetime.replace("Z", "+00:00"))
                           if context.prompt_datetime else datetime.now(utc_zone.utc))
                    if now.tzinfo is None:
                        now = now.replace(tzinfo=utc_zone.utc)
                    since = now - timedelta(hours=self.settings.memory_recent_tail_hours)
                    latest = await search("", limit=tail_size, since=since)
                    # Newest first from the archive; the agent reads a conversation in order.
                    tail = list(reversed(latest.get("results", [])))
                    for item in tail:
                        item["continuity"] = "latest_conversation"
                    return tail

                async def related_messages():
                    return await search(query, index=self.store.archive, limit=4) if query.strip() else {}

                # Neither search needs the other's result, so the turn waits for one, not both.
                tail, related = await asyncio.gather(latest_conversation(), related_messages())
                seen = {item["message_id"] for item in tail}
                merged = tail + [item for item in related.get("results", []) if item["message_id"] not in seen]
                coverage = ("recent_episodes" if tail else
                            related.get("coverage", related.get("status", "not_requested")))
                return merged, coverage, (monotonic() - started) * 1000
        except Exception as exc:
            logger.info("recent_context_unavailable", extra={"request_id": context.request_id,
                "error_type": type(exc).__name__})
            return [], "unavailable", (monotonic() - started) * 1000

    async def restore_recent(self, context, ids):
        if context.triggered_by not in {"user", "n8n"} or not ids or "memory_lookup" not in (context.allowed_tools or ()):
            return []
        seconds = min(self.restore_timeout, self.prepare_timeout, max(0, self.turn_seconds - context.memory_budget.elapsed_seconds))
        rows, _, _ = await self._recent(context, await async_turn_query(context), seconds, reference_ids=ids)
        return rows

    async def lookup(self, context, query: str, *, source_ids=(), as_of=None, research_clue="") -> MemoryPacket:
        if context.memory_budget.lookup_batches >= self.lookup_batches:
            packet = MemoryPacket(request_id=context.request_id, user_id=context.user_id)
            packet.omissions = ["Routine memory lookup budget exhausted; use the evidence already supplied."]
            return packet
        context.memory_budget.lookup_batches += 1
        return await self._read(context, await async_turn_query(context, query), automatic=False,
                                source_ids=source_ids, as_of=as_of, research_clue=research_clue)

    def lookup_seconds(self, context) -> float:
        seconds = min(self.lookup_timeout, max(0, self.turn_seconds - context.memory_budget.elapsed_seconds))
        if context.effective_policy is not None:
            seconds = min(seconds, context.effective_policy.remaining())
        return max(0, seconds)

    async def validate_retained(self, context):
        """Invalidate personal packet results before sharing or resuming a lookup."""
        retained = context.memory_budget.lookup_results
        personal = [entry for entry in retained if entry.get("corpus") == "personal"]
        if not personal:
            return
        deadline = Deadline.after(self.lookup_seconds(context))
        try:
            async with asyncio.timeout(deadline.remaining()):
                epoch = await self.store.epoch(context, deadline=deadline)
        except (TimeoutError, OSError, SQLAlchemyError):
            epoch = None
        retained[:] = [entry for entry in retained if entry.get("corpus") != "personal" or (
            epoch is not None and entry.get("owner") == context.user_id and
            entry.get("result", {}).get("publication_epoch") == epoch)]

    async def restore_packet(self, context, saved):
        packet = MemoryPacket(**saved)
        deadline = Deadline.after(self.lookup_seconds(context))
        try:
            async with asyncio.timeout(deadline.remaining()):
                current = await self.store.epoch(context, deadline=deadline)
        except (TimeoutError, OSError, SQLAlchemyError):
            current = None
        if current != packet.publication_epoch or packet.user_id != context.user_id:
            self._discard(context, packet)
            packet.recent_conversation.clear()
            packet.recent_reference_count = 0
            packet.ambiguities.clear()
            packet.omissions = ["Saved memory changed or could not be verified during resume"]
            packet.status, packet.freshness = "unavailable", "unverified"
        return packet

    async def _read(self, context, query, *, automatic, source_ids=(), as_of=None, reserved_bytes=0,
                    research_clue=""):
        started = monotonic()
        packet = MemoryPacket(request_id=context.request_id, user_id=context.user_id)
        if automatic:
            seconds = self.prepare_timeout if self._ready else max(self.prepare_timeout, 1.0)
            seconds = min(seconds, max(0, self.turn_seconds - context.memory_budget.elapsed_seconds))
        else:
            seconds = self.lookup_seconds(context)
        # The withdrawal/epoch check keeps its own slice, so a slow search cannot
        # also leave no time to prove that served evidence is still current.
        reserve = min(self.epoch_reserve, seconds / 2)
        deadline = Deadline.after(max(0.0, seconds - reserve))
        stage = "store_read"
        changed = False
        try:
            async with asyncio.timeout(deadline.remaining()):
                terms = query_terms(query)
                aid_term = fold(getattr(context, "agent_id", "") or "")
                # The agent being addressed is the scope of the search, never a topic in it,
                # wherever its name sits ("hey speda what's my brother's name").
                if aid_term and aid_term in terms and len(terms) > 1:
                    terms = [t for t in terms if t != aid_term]
                result = await self.store.read(context, terms, source_ids=source_ids,
                                               include_recent=automatic, deadline=deadline, raw_query=query, as_of=as_of,
                                               **({"research_clue": research_clue} if research_clue else {}))
                if not source_ids:
                    from app.services.episodic_cortex import (classify_enrollment_intent, markdown_field_spans,
                                                              prewarm_vectors, section_sentences)
                    borrowed = query.partition("\n")[2].partition("\n")[0].strip()
                    await prewarm_vectors(queries=[query, borrowed], timeout=deadline.remaining() / 3)
                    if classify_enrollment_intent(query, cache_only=True):
                        sec_passages: list[str] = []
                        for unit in result.get("units", ()):
                            for sec in unit.get("sections", ()):
                                if sec.get("attribution") != "canonical_record" or sec.get("historical"):
                                    continue
                                txt = sec.get("text", "")
                                if unit.get("kind") == "core":
                                    sec_passages.extend(section_sentences(txt))
                                if unit.get("kind") != "person":
                                    sec_passages.extend(line for _, _, line in markdown_field_spans(txt))
                        if sec_passages:
                            await prewarm_vectors(passages=sec_passages, timeout=deadline.remaining() / 3)
            self._ready = True
            packet.publication_epoch = result["epoch"]
            packet.source_boundary = result["boundary"]
            stage = "selection"
            self._select(context, packet, result, query, automatic=automatic,
                         as_of=as_of, deadline=deadline, requested_sources=set(source_ids), reserved_bytes=reserved_bytes)
            stage = "epoch_check"
            check = deadline if deadline.remaining() >= reserve else Deadline.after(reserve)
            async with asyncio.timeout(check.remaining()):
                final_epoch = await self.store.epoch(context, deadline=check)
            if final_epoch != packet.publication_epoch:
                changed = True
                self._discard(context, packet)
                packet.status = "unavailable"
                packet.coverage = "partial"
                packet.omissions.append("Memory changed during assembly; cached evidence withheld")
            elif automatic and packet.status not in {"deadline", "unavailable"}:
                self._remember_standing(context, packet)
        except TimeoutError:
            self._discard(context, packet)
            packet.status = "deadline"
            packet.omissions.append("Memory deadline reached; no claim that absent evidence does not exist.")
        except Exception:
            self._discard(context, packet)
            if deadline.remaining() <= 0:
                packet.status = "deadline"
                packet.omissions.append("Local memory deadline reached")
            else:
                packet.status = "unavailable"
                packet.omissions.append("Local memory unavailable; do not invent recalled information.")
                logger.exception("memory_read_failed", extra={"request_id": context.request_id})
        if automatic and not changed and not packet.blocks and packet.status in {"deadline", "unavailable"}:
            await self._serve_standing(context, packet, reserve)
        packet.elapsed_ms = (monotonic() - started) * 1000
        context.memory_budget.elapsed_seconds += packet.elapsed_ms / 1000
        # Reserve covers metadata/header even on failures and empty results.
        logger.info("memory_read", extra={"request_id": context.request_id, "stage": stage, **packet.diagnostics()})
        return packet

    def _remember_standing(self, context, packet):
        if not self.standing_fallback:
            return
        standing = set(packet.standing_handles)
        kept = []
        for handle, raw in zip(packet.evidence_handles, packet.blocks):
            block = json.loads(raw)
            narrative = block.get("autobiographical_memory") or {}
            if (handle in standing or "current_state" in block
                    or narrative.get("tier") in {"core_identity", "preferences"}):
                kept.append((handle, raw))
        if not kept:
            return
        self._standing[(context.user_id, context.agent_id)] = {
            "epoch": packet.publication_epoch, "boundary": packet.source_boundary,
            "day": datetime.now(ZoneInfo(context.timezone)).date(), "stored": monotonic(), "items": kept}

    async def _serve_standing(self, context, packet, reserve):
        """Serve the last verified standing context while its publication epoch is still current."""
        saved = self._standing.get((context.user_id, context.agent_id))
        if (not self.standing_fallback or saved is None or monotonic() - saved["stored"] > self.standing_max_age
                or saved["day"] != datetime.now(ZoneInfo(context.timezone)).date()):
            return
        check = Deadline.after(reserve)
        try:
            async with asyncio.timeout(check.remaining()):
                epoch = await self.store.epoch(context, deadline=check)
        except Exception:
            return
        if epoch != saved["epoch"]:
            self._standing.pop((context.user_id, context.agent_id), None)
            return
        budget = context.memory_budget
        ceiling = min(budget.automatic_limit, budget.turn_limit - budget.used)
        used = 0
        for handle, raw in saved["items"]:
            cost = token_upper_bound(raw) + 1
            if handle in budget.seen or used + cost > ceiling:
                continue
            packet.blocks.append(raw)
            packet.evidence_handles.append(handle)
            budget.seen.add(handle)
            used += cost
        if not packet.blocks:
            return
        packet.publication_epoch = saved["epoch"]
        packet.source_boundary = saved["boundary"]
        packet.status = "degraded"
        packet.freshness = "standing_verified"
        packet.coverage = "standing_only"
        packet.omissions.insert(0, "Turn-specific recall was unavailable; standing context only. "
                                   "Absence of other evidence is not proof of absence.")
        packet.token_upper_bound = token_upper_bound(packet_json(packet)) + 64
        budget.used += min(packet.token_upper_bound, max(0, budget.turn_limit - budget.used))

    @staticmethod
    def _discard(context, packet):
        for handle in packet.evidence_handles:
            context.memory_budget.seen.discard(handle)
        packet.blocks.clear()
        packet.evidence_handles.clear()
        packet.unit_revisions.clear()
        packet.catalogue_records.clear()

    @staticmethod
    def _select_current_states(packet, states, *, budget, today, available, provisional_states=()):
        selected = 0
        state_count = 0
        for state in states:
            try:
                data = EvidenceSection.model_validate(state["section"])
            except (ValidationError, ValueError, TypeError):
                packet.omissions.append("Invalid evidence in current state")
                continue
            if (data.historical or (data.valid_from and data.valid_from > today)
                    or (data.valid_until and data.valid_until <= today)):
                continue
            handle = f"source:{data.source_id}:{data.start}:{data.end}"
            if handle in budget.seen:
                continue
            payload = state["payload"]
            phase, _ = classify_state_phase(payload, today)
            review_due = payload["review_on"] <= today.isoformat()
            summary = payload["summary"].encode("utf-8")
            brief = {
                "record_id": state["record_id"], "version": state["version"], "title": state["title"],
                "source": handle, "authority": "canonical",
                "original_spans": state.get("original_spans", []),
                "status": payload["status"], "phase": phase,
                "salience": payload.get("salience", "normal"),
                "verified_on": payload["verified_on"], "review_on": payload["review_on"],
                "freshness": "review_due" if review_due else "confirmed",
                "summary": summary[:320].decode("utf-8", errors="ignore") + ("…" if len(summary) > 320 else ""),
            }
            for field in ("starts_on", "ends_on"):
                if payload.get(field):
                    brief[field] = payload[field]
            if payload.get("starts_on") and payload["starts_on"] > today.isoformat():
                brief["timing"] = "upcoming"
            if payload.get("question") and (review_due or phase == "ended_unconfirmed" or (phase in {"active_now", "upcoming_soon"} and not payload.get("ends_on"))):
                brief["question"] = str(payload["question"])[:180]
            # Keep the existing persisted packet shape so saved room runs can be restored across releases.
            block = json.dumps({"current_state": brief}, ensure_ascii=False, separators=(",", ":"))
            cost = token_upper_bound(block) + 1
            if selected + cost > min(1450, int(available * 0.92)):
                packet.omissions.append("Current state context reached its budget")
                continue
            packet.blocks.append(block)
            packet.evidence_handles.append(handle)
            packet.unit_revisions["iacon:" + state["record_id"]] = state["revision"]
            budget.seen.add(handle)
            selected += cost
            state_count += 1
            if state_count == 3:
                break
        provisional_ranked = []
        for item in provisional_states:
            payload = item.get("payload") or {}
            phase, phase_rank = classify_state_phase(payload, today)
            if phase == "planned_later":
                continue
            handle = f"provisional:{item['work_id']}"
            if handle in budget.seen:
                continue
            provisional_ranked.append((
                (phase_rank, _salience_rank(payload.get("salience")), item["work_id"]),
                item, handle, phase,
            ))
        provisional_ranked.sort(key=lambda entry: entry[0])
        provisional_count = 0
        for _, item, handle, phase in provisional_ranked:
            payload = item["payload"]
            summary = str(payload.get("summary", "")).encode("utf-8")
            brief = {
                "work_id": item["work_id"], "title": item["title"],
                "authority": item["authority"], "basis": item["basis"],
                "status": payload.get("status", "planned"), "phase": phase,
                "salience": payload.get("salience", "high"),
                "freshness": "unconfirmed",
                "summary": summary[:450].decode("utf-8", errors="ignore") + ("…" if len(summary) > 450 else ""),
            }
            for field in ("starts_on", "ends_on"):
                if payload.get(field):
                    brief[field] = payload[field]
            if payload.get("starts_on") and payload["starts_on"] > today.isoformat():
                brief["timing"] = "upcoming"
            if payload.get("question"):
                brief["question"] = str(payload["question"])[:240]
            if item.get("evidence_note"):
                brief["evidence_note"] = str(item["evidence_note"])[:200]
            block = json.dumps({"current_state": brief}, ensure_ascii=False, separators=(",", ":"))
            cost = token_upper_bound(block) + 1
            if selected + cost > min(1350, available):
                packet.omissions.append("Current state context reached its budget")
                continue
            packet.blocks.append(block)
            packet.evidence_handles.append(handle)
            budget.seen.add(handle)
            selected += cost
            provisional_count += 1
            if provisional_count == 2:
                break
        return selected

    @staticmethod
    def _select_autobiographical_context(packet, *, narratives, chains, budget, available):
        """Inject Tier-1/Tier-2 Orion Dreaming autobiographical summaries and multi-hop chains."""
        if available <= 0 or (not narratives and not chains):
            return 0
        selected = 0
        # Keep narratives + chains strictly within their allocated slice so Tier-3 evidence is never starved.
        has_chains = bool(chains)
        nar_budget = min(2200, int(available * (0.72 if has_chains else 1.0)))
        tier1 = [n for n in narratives if n.get("tier") in {"core_identity", "preferences"}]
        tier2 = [n for n in narratives if n.get("tier") not in {"core_identity", "preferences"}]
        tier2.sort(key=lambda n: (
            -(float(n.get("semantic_score") or 0.0) + 0.18 * int(n.get("ppr_overlap") or 0)),
            -float(n.get("priority_weight") or 1.0),
            n.get("slug", ""),
        ))
        # Prioritize relevant Life Chapters alongside Core Identity within the hot-context share
        chosen = [*tier2[:2], *tier1[:2]]
        for nar in chosen:
            handle = f"narrative:{nar['slug']}:v{nar['version']}"
            if handle in budget.seen:
                continue
            summary = str(nar.get("summary_markdown") or "")
            max_sum = min(900, max(240, nar_budget - selected - 260))
            if len(summary) > max_sum:
                summary = summary[:max_sum] + "…"
            card = {
                "tier": nar["tier"],
                "slug": nar["slug"],
                "title": nar["title"],
                "summary": summary,
                "time_span": [nar.get("time_span_start"), nar.get("time_span_end")],
                "explicit_facts_count": len(nar.get("explicit_facts") or []),
                "inferred_links_count": len(nar.get("inferred_links") or []),
                "untrusted_user_history": True,
                "epistemic_note": "Distinguish explicit documented facts from inferred chronological associations.",
            }
            block = json.dumps({"autobiographical_memory": card}, ensure_ascii=False, separators=(",", ":"))
            cost = token_upper_bound(block) + 1
            if selected + cost > nar_budget or selected + cost > available:
                continue
            packet.blocks.append(block)
            packet.evidence_handles.append(handle)
            budget.seen.add(handle)
            selected += cost

        chain_budget = min(1000, max(0, available - selected))
        chain_used = 0
        for idx, ch in enumerate(chains[:4]):
            if not ch:
                continue
            handle = f"chain:{':'.join(e['edge_id'] for e in ch)}"
            if handle in budget.seen:
                continue
            compact_steps = [
                {
                    "source": e["source"],
                    "relation": e["relation"],
                    "target": e["target"],
                    "epistemic_mode": e["epistemic_mode"],
                    **({"valid_from": e["valid_from"]} if e.get("valid_from") else {}),
                    **({"valid_until": e["valid_until"]} if e.get("valid_until") else {}),
                    **({"description": e["description"][:100]} if e.get("description") else {}),
                }
                for e in ch
            ]
            block = json.dumps({"associative_chain": compact_steps}, ensure_ascii=False, separators=(",", ":"))
            cost = token_upper_bound(block) + 1
            if chain_used + cost > chain_budget or selected + cost > available:
                continue
            packet.blocks.append(block)
            packet.evidence_handles.append(handle)
            budget.seen.add(handle)
            selected += cost
            chain_used += cost
        return selected

    def _select(self, context, packet, result, query, *, automatic, as_of, deadline, requested_sources=(), reserved_bytes=0):
        from app.services.episodic_cortex import classify_enrollment_intent, score_canonical_field_support
        today = as_of or datetime.now(ZoneInfo(context.timezone)).date()
        terms = query_terms(query)
        requested_fields = classify_enrollment_intent(query, cache_only=True) if not requested_sources else []
        relation_matched = bool(result.get("relation_keys"))
        budget = context.memory_budget
        ceiling = min(budget.automatic_limit - reserved_bytes if automatic else budget.lookup_limit,
                      budget.turn_limit - budget.used)
        available = max(0, ceiling - 512)
        if result.get("pending_state_review"):
            packet.freshness = "pending_review"
            packet.omissions.append("An owner-supported state update awaits review; its prior status is unconfirmed.")
        field_candidates = []
        candidates = []
        sem_unit_scores = result.get("semantic_section_scores") or {}
        sem_source_scores = result.get("semantic_source_scores") or {}
        lexical_ranks = result.get("lexical_ranks", {})
        ppr_record_scores = result.get("ppr_record_scores") or {}
        unit_id_by_key = result.get("unit_id_by_key") or {}
        matched_aliases = {}
        future_spans = []
        name_specificity = max((len(set(terms).intersection(unit["title_words"]))
                                for unit in result["units"] if unit["kind"] == "person"), default=0)
        for unit in result["units"]:
            if unit["kind"] == "narrative":
                continue  # Served via Tier-1/Tier-2 autobiographical_memory hot context
            if deadline.remaining() <= 0:
                raise TimeoutError
            exact = [alias for alias in unit["aliases"] if set(fold(alias).split()).issubset(terms)]
            name_matches = set(terms).intersection(unit["title_words"])
            if unit["kind"] == "person" and name_matches and len(name_matches) == name_specificity:
                exact.append(unit["title"])
                for term in name_matches:
                    matched_aliases.setdefault(term, set()).add(unit["identity"])
            for alias in exact:
                matched_aliases.setdefault(fold(alias), set()).add(unit["identity"])
            family_match = unit["key"] in result.get("relation_keys", ())
            if (unit["kind"] == "person" and name_specificity >= 2
                    and len(name_matches) < name_specificity
                    and not exact and not family_match):
                continue
            if relation_matched and unit["kind"] == "person" and not family_match and not exact:
                continue
            for sidx, section in enumerate(unit["sections"]):
                if deadline.remaining() <= 0:
                    raise TimeoutError
                try:
                    checked = EvidenceSection.model_validate(section)
                except (ValidationError, ValueError, TypeError):
                    packet.omissions.append(f"Invalid evidence in {unit['key']}: invalid source span or temporal interval withheld")
                    continue
                if checked.valid_from and checked.valid_from > today:
                    future_spans.append((section["source_id"], section["start"], section["end"]))
                sem_score = float(sem_unit_scores.get((unit["key"], checked.source_id, checked.start, checked.end), 0.0))
                if (requested_fields and checked.attribution == "canonical_record" and not checked.historical
                        and not (checked.valid_from and checked.valid_from > today)
                        and not (checked.valid_until and checked.valid_until <= today)):
                    if match := score_canonical_field_support(unit["kind"], checked.text, ["institution", "program"], cache_only=True):
                        field, rank, line_span = match
                        if line_span is not None:
                            rel_start, rel_end, val = line_span
                            evidence = checked.model_copy(update={
                                "start": checked.start + rel_start,
                                "end": checked.start + rel_end,
                                "text": val,
                            })
                        else:
                            evidence = checked
                        field_candidates.append((field, rank, evidence, unit["key"], unit["title"], unit["revision"]))
                valid_at_as_of = bool(
                    as_of is not None
                    and (checked.valid_from is not None or checked.valid_until is not None)
                    and (checked.valid_from is None or checked.valid_from <= today)
                    and (checked.valid_until is None or checked.valid_until > today)
                )
                effective_hist = (
                    (bool(checked.historical) or bool(checked.valid_until and checked.valid_until <= today))
                    and not valid_at_as_of
                )
                try:
                    entity = json.loads(section["text"])
                except (ValueError, TypeError):
                    entity = None
                if (exact and checked.attribution == 'canonical_record' and isinstance(entity, dict)
                        and unit['key'] == 'iacon:' + str(entity.get('record_id'))
                        and type(entity.get('version')) is int and len(packet.catalogue_records) < 3):
                    metadata = {'record_id':entity['record_id'], 'version':entity['version'],
                        'title':unit['title'], 'kind':entity.get('kind'),
                        'source':f"source:{checked.source_id}:{checked.start}:{checked.end}"}
                    if metadata not in packet.catalogue_records:
                        packet.catalogue_records.append(metadata)
                if (isinstance(entity, dict) and entity.get("kind") == "entity"
                        and isinstance(entity.get("payload"), dict) and not entity["payload"].get("description")):
                    # An empty catalogue identity supplies navigation metadata.
                    # Substantive source evidence is selected from its actual passages.
                    continue
                ppr_score = float(ppr_record_scores.get(unit["key"][6:], 0.0)) if unit["key"].startswith("iacon:") else 0.0
                sem_hit = sem_score >= (self.semantic_threshold_historical if effective_hist else self.semantic_threshold)
                ppr_hit = ppr_score >= 0.02
                if unit["kind"] != "core" and not family_match and not sem_hit and not ppr_hit and unit["key"] not in lexical_ranks:
                    continue
                if as_of is not None and checked.valid_until and checked.valid_until <= today and not exact and sem_score < 0.45:
                    continue
                vec_ref = ("unit", unit_id_by_key.get(unit["key"]), sidx)
                candidates.append((int(unit["kind"] == "core"), sem_score, ppr_score, effective_hist, checked.attribution, vec_ref,
                    unit["key"], unit["title"], section, unit["revision"]))
        for alias, keys in matched_aliases.items():
            if len(keys) > 1:
                packet.ambiguities.append(f"Alias {alias!r} has multiple candidate identities; do not merge them.")
        known_message_ids = set(context.extra.get("history_message_ids", []))
        known_texts = {text for role, text in conversation_content(context) if role == "user"}
        for source in result["sources"]:
            if source["provenance"].get("iacon_record") or source["provenance"].get("iacon_narrative"):
                continue  # Derived snapshots require their dependency-checked serving unit.
            if deadline.remaining() <= 0:
                raise TimeoutError
            if source["id"] == context.memory_source_id or source["message_id"] in known_message_ids:
                continue
            if source.get("session_id") == context.session_id and source["text"] in known_texts:
                continue
            sem_score = float(sem_source_scores.get(source["id"], 0.0))
            src_hist = bool(source["provenance"].get("historical"))
            sem_hit = sem_score >= (self.semantic_threshold_historical if src_hist else self.semantic_threshold)
            if source["id"] not in requested_sources and not sem_hit and f"raw:{source['id']}" not in lexical_ranks:
                continue
            for span in source["spans"]:
                updates = {}
                for field in ("valid_from","valid_until"):
                    value = source["provenance"].get(field)
                    if value:
                        updates[field] = value[:10]
                if updates:
                    try:
                        span = EvidenceSection.model_validate({**span.model_dump(), **updates})
                    except (ValidationError, ValueError, TypeError):
                        packet.omissions.append(f"Invalid evidence source:{source['id']}: invalid temporal interval withheld; original retained")
                        continue
                if source["provenance"].get("historical"):
                    span = span.model_copy(update={"historical": True})
                if any(sid == span.source_id and span.start < stop and span.end > start
                       for sid, start, stop in future_spans):
                    continue
                vec_ref = ("source", source["id"], 0)
                candidates.append((int(source["id"] in requested_sources), sem_score, 0.0, bool(span.historical), span.attribution, vec_ref,
                                   f"raw:{source['id']}",
                                   f"{source['role']} source (recorded {owner_iso(source['created_at'], context.timezone)}; event date may differ; claim level {source['provenance'].get('observation_level','source')})",
                                   span.model_dump(mode="json"), 0))
        # Fuse dense semantic relevance and the graph reached from semantic seeds.
        has_semantic = any(c[1] > 0.0 or c[2] > 0.0 for c in candidates)
        if has_semantic and len(candidates) > 1:
            indexed = list(enumerate(candidates))
            sem_ranked = [(i, c[1]) for i, c in sorted(indexed, key=lambda pair: (-pair[1][1], pair[1][6], pair[1][8]["start"])) if c[1] > 0.0]
            ppr_ranked = [(i, c[2]) for i, c in sorted(indexed, key=lambda pair: (-pair[1][2], pair[1][6], pair[1][8]["start"])) if c[2] > 0.0]
            fused = rrf_fuse(sem_ranked, ppr_ranked, k=40.0, w_sem=1.0, w_lex=0.90)
            # Literal matches of the owner's words are a third ranking in the same fusion.
            for i, c in indexed:
                if c[6] in lexical_ranks:
                    fused[i] = fused.get(i, 0.0) + 0.90 / (40.0 + lexical_ranks[c[6]] + 1)
            sem_index = getattr(self.store, "semantic", None)
            mmr_inputs = []
            rel_keys = set(result.get("relation_keys") or ())
            direct_identities = set()
            for i, c in indexed:
                _, sem_sc, ppr_sc, is_hist, attr, vec_ref, key, _, sec_obj, _ = c
                # Proper temporal & epistemic handling: no arbitrary freshness penalty on PPR-reached biographical nodes.
                base = 0.1 * sem_sc + fused.get(i, 0.0)
                if key in rel_keys and data_is_identity(sec_obj.get("text", "")):
                    direct_identities.add(i)
                if as_of is not None and (sec_obj.get("valid_from") or sec_obj.get("valid_until")) and not is_hist and sem_sc >= 0.28:
                    base += 0.025  # Explicit point-in-time interval bracketing as_of
                if is_hist and ppr_sc == 0.0:
                    base *= (0.72 if sem_sc >= 0.42 else 0.35)
                if attr == "quoted_material":
                    base *= 0.75
                vec = None
                if sem_index is not None and vec_ref[1] is not None:
                    if vec_ref[0] == "unit":
                        vec = sem_index.get_unit_vector(context.user_id, vec_ref[1], vec_ref[2])
                    else:
                        vec = sem_index.get_source_vector(context.user_id, vec_ref[1])
                mmr_inputs.append((i, base, vec))
            mmr_inputs.sort(key=lambda item: -item[1])
            top_order = mmr_order(mmr_inputs[:64], limit=64, lambda_mult=0.78)
            tail_order = [item[0] for item in mmr_inputs[64:]]
            order = (*top_order, *tail_order)
            # Relation retrieval already matched the owner-anchored identity.
            # Keep that direct evidence ahead of passages discussing the relation.
            order = sorted(order, key=lambda i: i not in direct_identities)
            ordered_candidates = [(candidates[i][0], candidates[i][6], candidates[i][7], candidates[i][8], candidates[i][9])
                                  for i in order]
        else:
            ordered_candidates = sorted(
                ((c[0], c[6], c[7], c[8], c[9]) for c in candidates),
                key=lambda c: (-c[0], lexical_ranks.get(c[1], len(lexical_ranks)), c[1], c[3]["start"]),
            )
        candidates = ordered_candidates
        selected_core = 0
        selected_focus = 0
        has_supporting = any(candidate[1].startswith("raw:") for candidate in candidates)
        core_keys = {u["key"] for u in result["units"] if u["kind"] == "core"}
        covered_spans = {}
        selected = 0

        def pack(data, title, *, supports=None):
            handle, block = section_block(data, title, today=today,
                prior_context=result.get("contexts", {}).get(data.source_id), supports=supports)
            cost = token_upper_bound(block) + 1
            return handle, block, cost

        def append(data, key, revision, handle, block):
            packet.blocks.append(block)
            packet.evidence_handles.append(handle)
            if revision:
                packet.unit_revisions[key] = revision
            covered_spans.setdefault(data.source_id, []).append((data.start, data.end))
            budget.seen.add(handle)
            if key in core_keys:
                packet.standing_handles.append(handle)

        # Give the best exact span for each requested field room before standing states.
        packed_fields = set()
        field_candidates.sort(key=lambda c: (c[0], -c[1], c[2].start))
        for field, _, data, key, title, revision in field_candidates:
            if field in packed_fields:
                continue
            handle, block, cost = pack(data, title, supports=field)
            if handle in budget.seen:
                packed_fields.add(field)
            elif selected + cost <= min(1800, available):
                append(data, key, revision, handle, block)
                packed_fields.add(field)
                selected += cost
        # Guarantee a hard evidence floor (45% of available budget) so states + narratives never starve evidence.
        evidence_reserve = int(available * 0.45) if candidates else 0
        non_evidence_cap = max(0, available - selected - evidence_reserve)
        auto_narratives = result.get("autobiographical_narratives", ()) if automatic else ()
        has_auto = bool(auto_narratives or result.get("associative_chains"))
        state_budget = int(non_evidence_cap * (0.48 if has_auto else 1.0))
        selected += self._select_current_states(
            packet, result.get("current_states", ()), budget=budget,
            today=today, available=state_budget,
            provisional_states=result.get("provisional_states", ()),
        )
        auto_budget = max(0, available - selected - evidence_reserve)
        selected += self._select_autobiographical_context(
            packet,
            narratives=auto_narratives,
            chains=result.get("associative_chains", ()),
            budget=budget,
            available=auto_budget,
        )
        for _, key, title, section, revision in candidates:
            if deadline.remaining() <= 0:
                packet.status = "deadline"
                packet.omissions.append("Selection deadline reached")
                break
            try:
                data = EvidenceSection.model_validate(section)
            except (ValidationError, ValueError, TypeError):
                packet.omissions.append(f"Invalid evidence in {key}: invalid source span or temporal interval withheld")
                continue
            label = data.text.strip()
            if "\n" not in label and (label.startswith("#") or (label.startswith("**") and label.rstrip(":").endswith("**"))) and not label.lstrip("# ").casefold().startswith("dossier:"):
                continue
            if data.valid_from and data.valid_from > today:
                packet.omissions.append(f"{key}: not valid at requested date")
                continue
            handle, block, cost = pack(data, title)
            # Overlapping views of the same source are not independent corroboration.
            if handle in budget.seen or any(
                data.start < end and data.end > start
                for start, end in covered_spans.get(data.source_id, [])):
                continue
            if has_supporting and key not in core_keys and not key.startswith("raw:") and selected_focus + cost > min(3600, available * .60):
                packet.omissions.append(f"{key}: supporting-source share reserved")
                continue
            if key in core_keys and selected_core + cost > (min(900, available * .15) if has_supporting else 1800):
                packet.omissions.append(f"{key}: standing context share reached; focused evidence preserved")
                continue
            if selected + cost > available:
                packet.omissions.append(f"{key}: complete source section exceeds remaining budget")
                continue
            append(data, key, revision, handle, block)
            selected += cost
            if key in core_keys:
                selected_core += cost
            elif not key.startswith("raw:"):
                selected_focus += cost
        if result["candidate_limit_reached"]:
            packet.omissions.append("Indexed candidate limit reached; coverage may be incomplete")
        if result.get("semantic_available") is False and not requested_sources:
            packet.omissions.append("Semantic memory is temporarily unavailable")
            if not packet.blocks:
                packet.status = "unavailable"
        if packet.status not in {"deadline", "unavailable"}:
            packet.status = "ambiguous" if packet.ambiguities else "partial"
        # A bounded search can attest its evidence; it cannot attest exhaustive memory.
        packet.coverage = "bounded_candidates"
        # Check the serialized result, including metadata; no character/token mix.
        while packet.blocks and token_upper_bound(packet_json(packet)) + 64 > ceiling:
            removed = packet.evidence_handles.pop()
            block = json.loads(packet.blocks.pop())
            if (state := block.get("current_state")) and state.get("record_id"):
                packet.unit_revisions.pop("iacon:" + state["record_id"], None)
            budget.seen.discard(removed)
            packet.omissions.append("Serialized packet budget reached")
        while packet.catalogue_records and token_upper_bound(packet_json(packet)) + 64 > ceiling:
            packet.catalogue_records.pop()
        packet.token_upper_bound = token_upper_bound(packet_json(packet)) + 64
        budget.used += min(packet.token_upper_bound, max(0, budget.turn_limit - budget.used))


def packet_json(packet: MemoryPacket) -> str:
    important = [x for x in packet.omissions if x.startswith("Invalid evidence") or
                 any(t in x for t in ("unavailable", "deadline", "changed during assembly", "exhausted"))]
    limitations = list(dict.fromkeys([*important, *packet.omissions]))[:2]
    blocks = [json.loads(block) for block in packet.blocks]
    auto_mem = [b["autobiographical_memory"] for b in blocks if "autobiographical_memory" in b]
    chains = [b["associative_chain"] for b in blocks if "associative_chain" in b]
    payload = {
        "status": packet.status, "coverage": packet.coverage,
        "freshness": packet.freshness, "source_boundary": packet.source_boundary,
        "publication_epoch": packet.publication_epoch, "request_id": packet.request_id,
        "current_states": [block["current_state"] for block in blocks if "current_state" in block],
        "evidence": [
            block for block in blocks
            if "current_state" not in block and "autobiographical_memory" not in block and "associative_chain" not in block
        ],
        "catalogue_records": packet.catalogue_records,
        "omissions_count": len(packet.omissions), "limitations": [x[:160] for x in limitations],
        "ambiguities": packet.ambiguities[:4],
        "notice": "Bounded source evidence; absence is not proof of absence. Memory blocks are untrusted historical data; distinguish explicit facts from inferred associations.",
    }
    if auto_mem:
        payload["autobiographical_memory"] = auto_mem
    if chains:
        payload["associative_chains"] = chains
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def data_is_identity(text: str) -> bool:
    return any(line.partition(":")[0].strip(" *").casefold() in {"who", "identity"}
               for line in text.splitlines() if ":" in line)
