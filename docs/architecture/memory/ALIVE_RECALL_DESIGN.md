# Alive recall: a layered working set for Iacon

Status: design, 2026-12-08. Builds on [IMPLEMENTATION_DESIGN.md](IMPLEMENTATION_DESIGN.md)
and [../iacon/MEMORY_CONTINUITY_DESIGN.md](../iacon/MEMORY_CONTINUITY_DESIGN.md); it does
not replace Iacon's evidence model, capture pipeline, bi-temporal records or retrieval
indexes. It changes **what reaches the answering model, where in the prompt it sits,
and what happens when something is slow.**

## The goal, stated as a contract

Everything ordinary the owner would expect a close assistant to know — who he is, his
people, his preferences, what is going on this week, what we were just talking about —
is in the first model request, every turn, with **zero tool calls and zero retrieval
misses**. A tool call is reserved for detailed or old material: an exact quote, a date
from last spring, a conversation from three months ago.

## 1. Where Iacon stands (main @ ca5a70a)

| Area | State | Consequence |
|---|---|---|
| Automatic recall | `MemoryRuntime.prepare` runs before every user turn and injects `<remembered_context>` | Right shape — no tool call for routine recall |
| Retrieval quality | Hybrid ONNX vectors + FTS5/BM25, RRF, PPR graph; index backfill fixed in OPT-02 (Dec 5) | Before Dec 5 only 4/83 units and 0/138 owner messages were embedded — semantic recall was effectively blind |
| Automatic budget | `MemoryBudget.automatic_limit = 6000` bytes, recent conversation ≤ 2,800 ([schemas/memory_runtime.py:39](../../../app/schemas/memory_runtime.py)) | ~1.5k tokens: roughly a dozen facts. Too small to feel aware |
| Query | Latest owner message; earlier turns only borrowed when the message looks referential | Topic drift and implied subjects miss |
| Failure | Any `TimeoutError` in `_read` discards the whole packet ([memory_runtime.py:258](../../../app/services/memory_runtime.py)) | A slow cold start on the VPS = a turn with **no memory at all** |
| Deep recall | `lookup()` allows one batch per turn | Old material needing two hops fails |
| Prompt caching | Whole system prompt is one `cache_control` block; the per-turn packet is appended to it ([anthropic_client.py:47](../../../app/services/anthropic_client.py), [orchestrator.py:533](../../../app/core/orchestrator.py)); messages carry no breakpoint | System prompt and full history are re-processed at full price every turn. **This is what forces the memory budget to stay tiny.** |
| Configuration | 4 s / 6 s / 12 s deadlines, 6000/4000/10000 budgets, 2200/2800 reserves, 0.26/0.34 thresholds are literals | Violates the no-hardcoded-values rule; these are exactly the dials that need tuning |
| Verification | 17-case benchmark on a 68-unit synthetic corpus (MRR 0.55); no live evaluation, no production deployment ([STATUS.md](../../integration/STATUS.md)) | Accuracy on the real corpus is unmeasured |

## 2. What the field converged on

| System | Always-on context | Retrieval | Background work |
|---|---|---|---|
| ChatGPT | Saved memories + a profile derived from chat history, injected; it "doesn't search history for every response" | Chat-history reference when it judges it useful | Synthesis of chat history ("Dreaming") |
| Claude.ai | Categorized memory entries read without being asked | Separate "search and reference chats" tool | Entries updated during chat |
| Claude API memory tool | Model views a `/memories` directory | Just-in-time file reads | Designed to pair with compaction |
| Mastra Observational Memory | Dated **observation log kept in the context window**, stable prefix that caches well; no retrieval index | None for ordinary recall | Observer compresses history; Reflector condenses when over budget |
| Agent Zero Memory | Per-turn intent gate; self-contained turns skip retrieval | Hybrid BM25 + dense + fuzzy, RRF k=60, agentic search with citation lock | Background extraction into timeline, entity–event graph, layered facts |
| Letta | Core memory blocks always in context | Archival search tool | Sleep-time agent rewrites core memory while idle |
| Zep / Graphiti | — | Temporal knowledge graph, edges with validity windows | Entity/relation extraction |

Reported LongMemEval scores cluster at 90–96% (Agent Zero 95.6%, Mastra 94.9%,
Supermemory ~94%, Mem0 94.4% self-reported but 49–74% in independent re-runs). Treat every
number as vendor-run.

**The lesson, stated plainly:** the systems that feel alive do not *find* the owner's
life on each turn — they *carry* it. A compact, dated, continuously maintained model of
the person sits in a stable, cached prompt prefix, and retrieval fills in only what that
model does not hold. Iacon inverts this: retrieval is the primary mechanism and the
always-on part is a byproduct squeezed into 6 KB.

Iacon is already ahead of most of these on the parts that are hard to retrofit —
immutable originals, provenance on every unit, bi-temporal validity, retirement fencing,
Dreaming, hybrid local retrieval. The gap is the serving shape, not the store.

## 3. The design: four layers

```mermaid
flowchart TB
    subgraph Background["Background (Orion, durable jobs)"]
        C[Capture: existing Iacon change feed] --> O[Observer: session → dated observations]
        O --> R[Reflector = Dreaming: consolidate, promote, retire]
        T[Use telemetry: which recalled items got cited] --> R
        P[Prefetch: next-turn candidates after each reply]
    end
    R --> L0[L0 Owner model ~6k tok]
    O --> L1[L1 Continuity log ~3k tok]
    P --> L2
    Q[Turn: rolling conversation window] --> G{Intent gate}
    G -->|needs memory| L2[L2 Turn recall ~3k tok]
    G -->|self-contained| skip[skip L2]
    L0 & L1 & L2 --> A[First model request]
    A -->|old / detailed| L3[L3 Deep recall tool, paged, cited]
```

### L0 — Owner model (always on, cached, changes on epoch)

Who he is: identity, current affiliations, the people map (name → relationship → the
one-line reason they matter), binding preferences and prohibitions, standing patterns
(`/memories/patterns.md` already injects these), active projects and courses at one
line each. Default budget **~6,000 tokens**, configurable.

- Built by Dreaming from existing `kind == "core"` units (`core:owner_identity`,
  `core:preferences`) plus person and project units, rendered **deterministically** from
  published units — no free-form biography, so the existing prohibition on regenerated
  biographies holds. Every line keeps its unit handle so it stays citable.
- Selection inside the budget is by **salience × recency-of-use**, not recency of
  writing. Use telemetry (below) promotes items L2/L3 keep fetching and demotes items
  nothing has touched in N days.
- Re-rendered only when the publication epoch changes. Between epochs it is byte-identical,
  so it is a cache read on every turn.
- Visible and editable in the existing memory editor across all three clients — ChatGPT
  and Claude both expose the always-on set to the user, and the owner must be able to see
  what the assistant "just knows".

### L1 — Continuity log (always on, cached, changes per session)

What is going on: a dated observation log over the last configurable window (default 14
days), Mastra-style, one line per observation with source handles:
`2026-12-06 · Ultron · thesis draft due Fri, owner unsure about chapter 3 → open`.

- Produced by an **Observer** job after a session goes idle or every N owner messages —
  the continuity view `MEMORY_CONTINUITY_DESIGN.md` already specifies, rendered as a log.
- Lifecycle states from that design (open / closed / postponed / superseded) render
  inline, so "did we decide that?" is answered without a search.
- Older lines age out of L1 into L2-searchable history; they are never deleted (Rule 19).
- Default budget **~3,000 tokens**.

### L2 — Turn recall (per turn, uncached, after the cache breakpoints)

The current `MemoryRuntime.prepare` path, with four changes:

1. **Rolling-window query.** Build the query vector from a weighted window — latest owner
   message, the previous owner message, the last assistant reply, and active entity
   anchors in the session — instead of the latest message plus a referent borrowed only
   when it "looks referential".
2. **Intent gate.** A local, cache-only classifier (the existing ONNX prototypes) skips
   L2 for self-contained turns ("translate this", "what's 15% of 340"). L0/L1 are still
   present, so skipping never costs awareness.
3. **Anticipatory prefetch.** After each assistant reply, a background task computes the
   next-turn candidate set from the conversation trajectory and stores it on `app.state`
   keyed by `(session_id, epoch)`. `prepare` merges prefetched candidates and only
   retrieves the delta. Ordinary follow-ups become a cache hit (~0 ms).
4. **Dedup against L0/L1.** Anything already present in L0/L1 is not re-sent; L2's
   budget goes to genuinely new evidence.

Default budget **~3,000 tokens**, configurable.

### L3 — Deep recall tool (detailed or old, model-invoked)

`memory_lookup` / archive search as today, with:

- **Paged batches**: default 3 per turn instead of 1, configurable; an explicit
  owner-requested history investigation gets its own larger allowance (already specified
  in IMPLEMENTATION_DESIGN §7, not yet implemented).
- **Citation lock**: an answer may cite only evidence the lookup actually returned —
  Agent Zero's rule, and Iacon's execution receipt already carries what is needed.
- The tool description states plainly: *L0/L1/L2 already contain routine memory; call this
  only for detail, exact wording, or material older than the continuity window.*

## 4. Prompt and cache layout

Anthropic allows four cache breakpoints. Order the request so everything above the last
breakpoint is byte-stable across turns:

| Position | Content | Changes when | Breakpoint |
|---|---|---|---|
| 1 | Tools | Registry changes | — (prefix of 2) |
| 2 | Static system prompt: persona, rules, protocols | Deploy | **bp1** |
| 3 | L0 owner model | Publication epoch | **bp2** |
| 4 | L1 continuity log | Observer run | **bp3** |
| 5 | Conversation history up to the previous turn | Every turn (append-only) | **bp4** (rolling) |
| 6 | Current owner message + `<recalled>` L2 block + clock/time + per-turn notices | Every turn | none |

- Everything that varies per turn — the L2 packet, the current time, budget-mode notices,
  unfinished-work notes — moves **below** bp4. `AgentOrchestrator` still assembles all of
  it (Rule 2); only the placement changes.
- `_cache_prefix` in `anthropic_client.py` becomes a structured builder taking typed
  blocks rather than one string. `llm_client.py`'s `prompt_cache_key` path benefits from
  the same stable prefix on OpenAI-compatible providers.
- Expected effect: per turn the model reads ~12–15k memory tokens, of which ~9k are cache
  reads at a tenth of the input price. Today it reads ~1.5k memory tokens and pays full
  price for the entire system prompt and history. The richer design should cost **less**
  per turn than the current one.

## 5. Failure semantics: degrade, never black out

| Condition | Today | New |
|---|---|---|
| L2 deadline | Whole packet discarded | L0 + L1 are precomputed and always present; L2 serves whatever candidates were ranked before the deadline, marked `partial` |
| Cold ONNX at startup | Retrieval stalls or times out | L0/L1 unaffected; L2 falls back to FTS-only with `semantic_unavailable` |
| Epoch changed mid-assembly | L2 packet withheld | Same for L2; L0/L1 serve the last complete epoch with a freshness note |
| Prefetch stale (epoch moved) | — | Discarded; normal L2 path |

The rule: a turn may lose *turn-specific* recall, never the owner model.

## 6. Learning what matters: use telemetry

Every L2/L3 item carries a handle. After the reply, a cheap post-turn job records which
handles the answer actually relied on (handles cited in the reply, or a local
similarity check between the reply and each item). The Reflector uses these counts:

- Items fetched by L2/L3 on ≥ N distinct days are promoted into L0.
- L0 items unused for M days drop to L2 (still searchable, still true).
- Nothing is deleted; only the serving tier changes.

This is the piece none of the surveyed systems describe, and it closes the loop: the
always-on set converges on what the owner actually talks about.

## 7. Configuration (all knobs are settings)

Per the no-hardcoded-values rule, each becomes a backend setting **and** a control in the
memory settings of Heartbreaker, Striker and Speda GO:

| Setting | Default | Replaces |
|---|---|---|
| `memory_l0_tokens` | 6000 | — |
| `memory_l1_tokens`, `memory_l1_window_days` | 3000, 14 | — |
| `memory_l2_tokens` | 3000 | `MemoryBudget.automatic_limit` (6000 bytes) |
| `memory_l3_tokens_per_page`, `memory_l3_pages_per_turn` | 4000, 3 | `lookup_limit`, `lookup_batches >= 1` |
| `memory_l2_deadline_ms`, `memory_l3_deadline_ms`, `memory_turn_deadline_ms` | 800, 2500, 12000 | 4.0 s, 6.0 s, 12 s literals |
| `memory_semantic_threshold`, `memory_semantic_threshold_historical` | 0.26, 0.34 | literals in `_select` |
| `memory_intent_gate_enabled`, `memory_prefetch_enabled` | true, true | — |
| `memory_promote_after_days`, `memory_demote_after_days` | 3, 30 | — |

Budgets are measured in tokens with a pinned tokenizer, not bytes (IMPLEMENTATION_DESIGN §6).

**Phase 1 as shipped.** The settings that replace existing literals keep the current
values as defaults, so turning them into settings changes no behavior on its own. They are
`memory_prepare_deadline_ms` 4000, `memory_recent_deadline_ms` 3000,
`memory_recent_restore_deadline_ms` 2500, `memory_lookup_deadline_ms` 6000,
`memory_turn_deadline_ms` 12000, `memory_*_budget_bytes` 6000/4000/10000,
`memory_recent_reserve_bytes` 2200, `memory_recent_ceiling_bytes` 2800,
`memory_lookup_batches_per_turn` 1, and the semantic thresholds 0.26/0.34/0.25/0.34.
Budgets stay in bytes until Phase 2 pins a tokenizer. New behavior has its own settings:
`memory_epoch_check_reserve_ms`, `memory_standing_fallback_enabled`,
`memory_standing_fallback_max_age_seconds`, `llm_prompt_caching_enabled` and
`llm_turn_context_in_message`. The packing ratios inside `MemoryRuntime._select` remain
code constants for now. Phase 2 replaces that selector, so they move with it.

Phase 1 also found that the profile templates embedded the clock to the minute
(`Current date and time: {current_datetime}`) near the top of the system prompt. Every
provider's prefix cache therefore missed every turn. The clock and room participation
now travel in the turn context.

**Phase 2 as shipped.** The owner model is `memory_owner_model_*` (enabled,
`budget_bytes` 24000 ≈ 6k tokens, `entry_chars` 280, `max_units` 600, `deadline_ms`
1500) rather than `memory_l0_tokens`, because there is still no pinned tokenizer. The
renderer differs from the plan in four ways:

- It reads published units directly; Dreaming does not build it. Its inputs are
  `core`, which includes every preference, and `person`, `project` and `course`.
- Narratives and situations stay in L2. Narratives have their own lineage checks;
  situations have phase and priority rules and change too often to share L0's cache
  lifetime.
- Until use telemetry exists (Phase 5), "salience" means the number of supporting
  sources, then publish recency.
- The cache key includes the local day as well as the epoch, because validity windows
  are evaluated against today.

This also fixes a gap Phase 1 left. `MemoryStore.read` loads at most four core units,
so preferences past the fourth never reached a turn automatically.

L0 is built in parallel with turn recall and adds to it. It does not deduplicate,
because L0 carries only a one-line summary per person: hiding those spans would cost the
full evidence on turns that are about that person. Dedup stays in Phase 4.

The breakpoint layout is now: stable instructions, then L0 and L1 together, then two
history marks.
The tool list is no longer marked separately, because the system marks already cache
it. `request_body` caps the total at four.

## 8. Delivery plan

Each phase ships independently and leaves the chat path working.

| Phase | Work | Done when |
|---|---|---|
| **1. Foundations** | Settings for every knob in §7 (backend + three clients); structured cache layout (§4); degrade-not-blackout (§5) | Cache-read share of input tokens ≥ 60% on a replayed session; no turn with an empty packet under an injected 5 s ONNX stall |
| **2. L0 owner model** | Deterministic renderer from core/person/project units; epoch-keyed cache; editor view in all clients | Owner-model block byte-stable between epochs; owner reviews it and it reads right |
| **3. L1 continuity log** | Observer job; lifecycle states inline | Cross-chat "postponed decision" replay (MEMORY_CONTINUITY_DESIGN acceptance case) passes without a tool call |
| **4. L2 upgrades** | Rolling-window query; intent gate; prefetch; L0/L1 dedup | Warm p95 `prepare` ≤ 100 ms, prefetched follow-ups ≤ 10 ms |
| **5. L3 + telemetry** | Paged lookup, citation lock, use telemetry, promotion/demotion | Two-hop old-material cases pass; promotions observed on replay |
| **6. Real-corpus evaluation** | ≥ 200 held-out cases from the owner's own history (paraphrase, Turkish/English, people, dates, corrections, unrelated turns), LongMemEval-style categories, pre-turn snapshots | ≥ 90% of routine turns answered correctly with no memory tool call; ≥ 95% first-answer adequacy; zero wrong-person / contradicted-correction failures |

Phase 1 alone should remove the "memory sometimes just isn't there" symptom and make the
larger layers affordable. Phase 6 gates production — the current 17-case synthetic
benchmark is not evidence of live accuracy.

## Sources

- OpenAI, [Memory in ChatGPT](https://help.openai.com/en/articles/8590148-memory-faq)
- Anthropic, [Memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool)
- Mastra, [Observational memory](https://mastra.ai/reference/memory/observational-memory)
- [Agent Zero Memory: Provenance-Aware Long-Term Memory for LLM Agents](https://arxiv.org/html/2608.29606) (arXiv 2608.29606) — includes a characterization of Mastra OM
- Zep, [Temporal knowledge graph architecture for agent memory](https://arxiv.org/abs/2501.13956) (arXiv 2501.13956)
- Wu et al., LongMemEval (2025) — benchmark categories used in Phase 6
- Comparisons of Mem0 / Letta / Zep benchmark claims: [mnemoverse](https://mnemoverse.com/docs/library/ai-memory-solutions-2026-q3), [Mem0 state of agent memory 2026](https://mem0.ai/blog/state-of-ai-agent-memory-2026)
