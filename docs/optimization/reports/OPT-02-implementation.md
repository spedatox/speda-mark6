# OPT-02 & OPT-03b — Implementation & Benchmark Delta Report

| Field | Value |
|:--|:--|
| **Assignments** | `OPT-03a` (Baseline Benchmark), `OPT-02` (Repair Semantic & Episodic Retrieval), `OPT-03b` (Regression Benchmark & CI Gate) |
| **Baseline Commit** | `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` (`main`) |
| **Baseline Report** | [OPT-03a-baseline-benchmark.md](OPT-03a-baseline-benchmark.md) |
| **Specification** | [OPT-02-iacon-memory-retrieval.md](../specs/OPT-02-iacon-memory-retrieval.md) |

---

## 1. Summary of Root-Cause Repairs (`OPT-02`)

1. **Eliminated Synchronous ONNX Blocking on the `asyncio` Event Loop (`app/services/episodic_cortex.py`, `app/services/history_lookup.py`, `app/services/memory_query.py`, `app/services/memory_store.py`, `app/services/memory_runtime.py`)**
   - Added `prewarm_vectors()` batching all cache-miss queries and passages into a single `asyncio.to_thread` ONNX batch call before any synchronous scoring executes, and expanded `_PASSAGE_VEC_CACHE` (`4096`) and `_QUERY_VEC_CACHE` (`512`).
   - Replaced up to 72–80 sequential synchronous `embed_passages_sync([text])` calls inside `search_archive` with a single thread-offloaded batch prewarm.
   - Cached dated-state embeddings via `SemanticIndex.embed_passages_cached()` instead of re-embedding state summaries on every foreground turn, and pre-warmed domain/intent prototypes inside `SemanticIndex.warm()`.

2. **Full Incremental Vector Indexing & Strictly Read-Only Foreground Reads (`app/services/semantic_index.py`, `app/services/memory_store.py`, `app/services/iacon_worker.py`)**
   - Removed the foreground `async with self.sessions() as sdb, sdb.begin():` write transaction from `MemoryStore.read()`, executing vector reads strictly on `self.reader(deadline)` with bounded in-memory-only ephemeral tail sync (`_ephemeral_sync_units` / `_ephemeral_sync_sources`, zero DB mutations).
   - Added `SemanticIndex.backfill_user()` computing ONNX vectors outside SQLite write transactions and persisting unit/source vectors in short bounded batches, purging revoked and `IaconSourceRetirement` source embeddings.
   - Wired `backfill_user()` into `Orion.drain()` and startup `MemoryStore.warm_search()` (strictly gated on `settings.memory_capture_enabled` so `deploy_production.py` `MEMORY_CAPTURE_ENABLED=false` rehearsals mutate zero database bytes).

3. **Full-Archive Hybrid Episodic Recall Beyond 72/80 Messages (`app/services/memory_store.py`, `app/services/memory_runtime.py`, `app/services/history_lookup.py`, `app/skills/memory_lookup.py`)**
   - Added `MemoryStore.matching_episode_anchors()` fusing FTS5/`PostgresMemorySearch` lexical hits with `SemanticIndex.search_sources` vector hits across the entire `memory_changes` table.
   - Wired anchor message windows into both `MemoryRuntime._recent()` and `search_archive(..., episode=True)` while enforcing all `base_stmt` owner, persona, room, hidden-message, and input-fence visibility constraints.

4. **Bi-Temporal `as_of`, Historical Recall & PPR Retirement Fencing (`app/services/memory_store.py`, `app/services/memory_runtime.py`, `app/skills/memory_lookup.py`)**
   - Validated PPR `extra_units` against `deps`, content hashes, `retired_ids` (`IaconSourceRetirement`), `eligible_for_context`, and `scoped_sections()`, and filtered retired nodes out of `associative_chains`.
   - Eliminated N+1 narrative `MemoryServingUnit.id` queries in `MemoryStore.read()`.
   - Forwarded `on_date` -> `as_of` in `MemoryLookupSkill` for `personal` lookups, reserved `lookup()`'s 3 KB budget for Tier-3 source evidence rather than repeating Dreaming summary cards, and enabled semantic recall on historical events and explicit `as_of`-bracketed records.

---

### Semantic retrieval and the conversation-history timeout

The incident showed an explicit archive lookup expiring while the chat retained its inline evidence. Archive, catalogue, personal and Hall of Records lookups now share the configured Iacon deadline and the active turn allowance. Persisted archive passage vectors cover both speakers and long messages. The local model ranks the original excerpts after checking current visibility. When recent passages are still indexing, the result can return already-ranked evidence with partial coverage.

Topic lookups use local multilingual vectors. Personal graph traversal starts from semantically retrieved records. Explicit dates, passage offsets and record IDs continue to select original evidence. Another persona's private chats require an explicit archive-tool selection and an owner message naming the persona in a one-to-one room. Group rooms and consultations retain their privacy boundaries.

Orion maintains archive vectors and queues local Hall of Records embeddings. Existing generations are backfilled from retained passages and originals without changing receipts, authoritative records or revision history. Hall of Records signals partial coverage while indexing catches up. The deployment rehearsal keeps the source database and its disposable projections read-only when capture is disabled.

## 2. Quantitative Benchmark Deltas (`OPT-03a` Baseline vs. `OPT-03b` Post-Repair)

| Metric | `OPT-03a` Baseline (`555f96f`) | `OPT-03b` Post-Repair | Delta |
|:--|:--:|:--:|:--:|
| **Overall Accuracy (`passed / total`)** | `70.59%` (`12 / 17`) | **`100.00%` (`17 / 17`)** | **`+29.41 pp`** |
| **Mean Reciprocal Rank (`MRR`)** | `0.3477` | **`0.5476`** | **`+57.5%`** |
| **Superseded / Retired Leak Rate** | `25.00%` (`1 / 4`) | **`0.00%` (`0 / 4`)** | **`-25.00 pp` (eliminated)** |
| **Persisted Unit Section Embeddings** | `4 / 83` (`4.8%`) | **`83 / 83` (`100.0%`)** | **`+95.2 pp`** |
| **Persisted Active Owner Source Embeddings** | `0 / 138` (`0.0%`) | **`138 / 138` (`100.0%`)** | **`+100.0 pp`** |
| **`autobiographical_facts` Accuracy** | `75.00%` (`3 / 4`) | **`100.00%` (`4 / 4`)** | **`+25.00 pp`** |
| **`historical_events` Accuracy** | `66.67%` (`2 / 3`) | **`100.00%` (`3 / 3`)** | **`+33.33 pp`** |
| **`project_decisions` Accuracy** | `100.00%` (`3 / 3`) | **`100.00%` (`3 / 3`)** | `0.00 pp` (`MRR +13%`) |
| **`temporal_reasoning` Accuracy (`MRR`)** | `50.00%` (`0.6250`) | **`100.00%` (`0.8333`)** | **`+50.00 pp`** |
| **`episodic_recall` Accuracy (`MRR`)** | `66.67%` (`0.3750`) | **`100.00%` (`1.0000`)** | **`+33.33 pp` (all Rank 1)** |
| **Deep Episodic `prepare` Event-Loop Stall** | `512.64 ms` | **`19.59–26.02 ms`** | **`~20x reduction`** |
| **Read-Only Snapshot & Rehearsal Preservation** | Partial (write tx caught) | **`100%` (`0` mutated tables)** | Verified via `rehearse_sqlite` |

---

## 3. Automated Regression Gate (`OPT-03b`)

- Added `tests/test_iacon_regression_benchmark.py` (executed automatically inside `validate.yml` on every backend push/PR before production image export):
  1. `test_iacon_five_category_retrieval_regression_gate` — enforces 100% pass across all 5 categories, `MRR >= 0.50`, `0.0%` retired-source leakage, full unit/source embedding persistence, read-only SQLite compatibility, and event-loop responsiveness.
  2. `test_deployment_rehearsal_preserves_every_sqlite_table_when_capture_disabled` — verifies `scripts/rehearse_sqlite.py` row-digest preservation across `warm_search()`, `prepare()`, and `lookup()` when `memory_capture_enabled=False`.
