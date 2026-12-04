# OPT-02 & OPT-03 — Iacon Semantic & Episodic Memory Retrieval Repair Specification

| Field | Value |
|:--|:--|
| **Assignments** | `OPT-03a` (Baseline Benchmark), `OPT-02` (Repair Semantic & Episodic Retrieval), `OPT-03b` (Post-Repair Regression Gate) |
| **Priority** | **P0 — Critical Infrastructure (Owner-Prioritized First for Live Deployment)** |
| **Audited Baseline** | `main` @ `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` |
| **Branch** | `opt-02-iacon-retrieval` → fast-forward / merge to `main` |
| **Governing ADRs** | [DECISIONS.md](../DECISIONS.md) (`ADR-001`, `ADR-007`, `ADR-009`) |

---

## 1. Verified Root Causes on `main` (`555f96f`)

Source-code audit across `app/services/semantic_index.py`, `app/services/memory_store.py`, `app/services/memory_runtime.py`, `app/services/history_lookup.py`, `app/services/episodic_cortex.py`, and `app/services/iacon_worker.py` established five concrete root causes behind SPEDA's production retrieval timeouts and missing historical memories:

1. **Synchronous ONNX CPU Inference Blocking the `asyncio` Event Loop (Primary Timeout Root Cause)**
   - In `history_lookup.py:379` → `episodic_cortex.py:409`, `search_archive(..., recent=True | episode=True)` calls `hybrid_episode_score()` → `_cached_passage_vec()` → `NeuralEmbedder.embed_passages_sync([text])` **synchronously on the `asyncio` event loop up to 72–80 times one-by-one** per turn.
   - On VPS CPU cores, 72–80 unbatched synchronous ONNX calls stall the event loop for seconds, starving concurrent `MemoryRuntime._read()` inside `asyncio.gather()` and triggering `TimeoutError` (`status="deadline"`).
   - Additional synchronous event-loop ONNX calls occur in `episodic_cortex.py` (`classify_enrollment_intent`, `match_owner_relations`, `score_canonical_field_support`, `concept_vector`), `memory_query.py` (`_select_referent_sentence`), and uncached per-turn `embed_passages(texts)` on dated `state_candidates` in `memory_store.py:385`.

2. **Permanent Indexing Blindness Beyond Initial 32 Units & 16 Sources + Foreground Write Transactions**
   - In `semantic_index.py:532, 550`, `search_units()` and `search_sources()` only sync when `bucket.matrix.shape[0] == 0` (capped at `max_new=32` unit sections and `max_new=16` sources). Once `matrix.shape[0] > 0`, **all remaining imported `MemoryServingUnit` rows (>32) and all newly captured `MemoryChange` owner messages are never embedded**.
   - `Orion.drain()` (`iacon_worker.py`) never calls `sync_units_for_user()` or `sync_recent_sources()`, and `sync_recent_sources()` only scanned `.limit(300)` instead of incrementally backfilling unembedded rows across the full table.
   - `MemoryStore.read()` (`memory_store.py:271`) opens a read-write `async with self.sessions() as sdb, sdb.begin():` transaction on every foreground read, causing SQLite write-lock contention and failing silently (`except Exception`) on read-only connections (`PRAGMA query_only=ON`).

3. **Episodic History Truncation at 72/80 Messages & Missing Semantic Candidate Routing**
   - `MemoryRuntime._recent()` (`memory_runtime.py:142-155`) queries only the latest 72 global messages first and returns immediately whenever `rows` is non-empty (e.g., sticky last-session continuity `score=15.0` or weak overlap), never consulting older sessions (`matching_sessions()`), and `matching_sessions()` uses lexical FTS only (missing cross-lingual/paraphrased older episodes).
   - `search_archive(..., episode=True)` (`history_lookup.py:235-247`) filters strictly by literal SQL `LIKE` over folded JSON before neural scoring, returning `0` candidates whenever an older episode is queried via paraphrase or another language.

4. **PPR `extra_units` Bypass Retirement, Eligibility & Temporal Scope Fencing**
   - `MemoryStore.read()` (`memory_store.py:640-657`) appends `extra_units` reached by Personalized PageRank directly into `valid_units` without loading their `MemoryChange` dependencies, checking `retired_ids` (`IaconSourceRetirement`) or `eligible_for_context`, or applying `scoped_sections()` bi-temporal inheritance.

5. **Historical Semantic Recall Suppression, N+1 Narrative Queries & Missing `on_date` -> `as_of` Wiring**
   - `MemoryRuntime._select()` (`memory_runtime.py:516, 543`) sets `sem_hit = sem_score >= 0.26 and not checked.historical`, completely dropping `historical=True` events and past internships when queried via paraphrase/cross-lingual terms (`relevance == 0`), even when `as_of` falls inside `[valid_from, valid_until)`.
   - `MemoryLookupSkill._execute()` (`skills/memory_lookup.py:77`) ignores `on_date` for `personal` corpus lookups instead of forwarding `as_of` to `MemoryRuntime.lookup()`.
   - `MemoryStore.read()` (`memory_store.py:675-685`) executes up to 24 sequential `SELECT MemoryServingUnit.id` queries inside the `nar_rows` loop.

---

## 2. Architecture & Repair Design

### 2.1 Strictly Non-Blocking Batched Neural Inference (`episodic_cortex.py`, `semantic_index.py`, `memory_store.py`)
- Warm ONNX model weights, `_PROTOTYPE_MATRIX`, and `_INTENT_PROTOTYPES` inside `SemanticIndex.warm()` via `asyncio.to_thread`.
- Expand `_QUERY_VEC_CACHE` (`512`) and `_PASSAGE_VEC_CACHE` (`4096`, ~6 MB float32) and add `async def prewarm_texts(queries=(), passages=())` executing **one single batched `asyncio.to_thread(embed_passages_sync, misses)`** call for all cache misses before any synchronous scoring runs.
- In `MemoryStore.read()`, cache dated-state passage vectors by content digest rather than re-embedding on every foreground turn, and prewarm owner-relation phrases + enrollment sentences off-loop.
- In `history_lookup.py`, reuse persisted `SemanticIndex` (`target_kind="source"`) vectors via `source_ids` where available and batch any remaining candidate message cache misses into a single `await asyncio.to_thread(...)` call — reducing 72–80 sequential event-loop ONNX calls to **zero event-loop blocking**.

### 2.2 Read-Only Foreground Vector Search & Complete Incremental Background Indexing (`semantic_index.py`, `memory_store.py`, `iacon_worker.py`)
- Replace `async with self.sessions() as sdb, sdb.begin():` in `MemoryStore.read()` with `self.reader(deadline)` (100% read-only; zero DB writes during `MemoryStore.read()`, `warm_search()`, `PRAGMA query_only=ON` benchmarks, or `deploy_production.py` `MEMORY_CAPTURE_ENABLED=false` rehearsals).
- Update `SemanticIndex.sync_recent_sources()` to find unembedded active owner `MemoryChange` rows across the **entire** `memory_changes` table (via `LEFT OUTER JOIN memory_embeddings ... WHERE memory_embeddings.id IS NULL`, ordered newest-first) rather than stopping at `.limit(300)`, plus purge revoked/retired source embeddings.
- Wire bounded provider-free incremental vector synchronization (`sync_units_for_user` + `sync_recent_sources`) into:
  1. `Orion.drain()` (`iacon_worker.py`) before paid LLM work (runs even when `units_per_run == 0` or maintenance LLM budget is paused/unconfigured, because local ONNX uses zero paid provider calls!).
  2. `MemoryStore.warm_search()` background backfill loop **only when `settings.memory_capture_enabled` is `True`** (preserving strict zero-DB-mutation during `deploy_production.py` rehearsal where `MEMORY_CAPTURE_ENABLED=false`).
  3. Ephemeral in-memory `_MatrixBucket` backfill (`asyncio.to_thread`, zero DB writes) when `SemanticIndex` encounters unembedded active rows on a cold/read-only DB or newly captured turn messages before `Orion.drain()` persists them.

### 2.3 Full-History Hybrid Episodic Candidate Routing (`history_lookup.py`, `memory_runtime.py`)
- Add `MemoryStore.matching_episode_anchors(db, user_id, terms, query_vec)` combining FTS5/`PostgresMemorySearch` lexical hits AND `SemanticIndex.search_sources` vector hits to return top `(session_id, message_id)` anchors across the entire archive.
- In `MemoryRuntime._recent()`, gather candidate older sessions from `matching_episode_anchors` alongside the recent 72-message window so strong thematic/cross-lingual matches from older sessions (>72 messages ago) are ranked directly alongside sticky recent continuity instead of being short-circuited.
- In `search_archive(..., episode=True)`, union bounded SQL lexical matches with semantic + FTS `MemoryChange` message windows (`message_id` and its adjacent assistant reply in the same session) so paraphrased and cross-lingual episode lookups succeed across arbitrarily deep session histories on both SQLite and PostgreSQL.

### 2.4 Bi-Temporal & Retirement Fencing (`memory_store.py`, `memory_runtime.py`, `skills/memory_lookup.py`)
- Validate PPR `extra_units` through the exact same dependency fetch, `retired_ids` (`IaconSourceRetirement`), `revoked`, content-hash, `eligible_for_context`, and `scoped_sections(eu, deps)` pipeline as primary `units`.
- Batch narrative `MemoryServingUnit.id` lookups in `MemoryStore.read()` into a single `WHERE stable_key IN (...)` query (eliminating up to 24 N+1 queries per turn).
- Forward `on_date` as `as_of` in `MemoryLookupSkill._execute()` for `personal` lookups, pass `as_of` into `MemoryStore.read()` for `parse_structural_temporal_scope`, and allow high-confidence semantic hits (`sem_score >= 0.34`, or `>= 0.26` when valid at explicit `as_of`) on `historical=True` sections while retaining historical attribution warnings and current-truth ranking priority.

---

## 3. Verification & Deployment Gate (`OPT-03a` → `OPT-02` → `OPT-03b`)

1. **`OPT-03a` Pre-Repair Baseline**: Run `app/evals/iacon_benchmark.py` against unmodified `555f96f` and persist [OPT-03a-baseline-benchmark.md](../reports/OPT-03a-baseline-benchmark.md).
2. **`OPT-02` + `OPT-03b` Verification**:
   - Re-run the identical 17-case, 5-category benchmark harness and record before/after deltas in [OPT-02-implementation.md](../reports/OPT-02-implementation.md).
   - Add automated regression test `tests/test_iacon_regression_benchmark.py` enforcing minimum accuracy, zero superseded leakage, read-only snapshot compatibility, and latency/event-loop responsiveness gates in CI (`validate.yml`).
   - Run all memory/Iacon/PostgreSQL-projection/full backend test suites locally.
3. **Production Deployment & Live Verification**:
   - Fast-forward `main` and push to `origin/main` to trigger `validate.yml` (`backend` SQLite+PostgreSQL+Docker, `clients`, `heartbreaker`, `deploy`).
   - Verify live server readiness (`https://speda.spedatox.systems/health/ready` new `instance_id`) and end-to-end operational health before resuming `OPT-01`.
