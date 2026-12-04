# OPT-03a — Baseline Iacon Memory Retrieval Benchmark Report (Pre-OPT-02)

| Field | Value |
|:--|:--|
| **Assignment** | `OPT-03a` — Baseline Iacon Retrieval Benchmark (`ADR-001`) |
| **Evaluated Commit** | `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` (`main`, unmodified retrieval implementation) |
| **Benchmark Harness** | `app/evals/iacon_benchmark.py` (`v1.0`, 17 deterministic cases across 5 categories) |
| **Execution Date** | 2026-12-05 |

---

## 1. Corpus & Indexing Freshness Baseline

| Metric | Unmodified `main` (`555f96f`) | Root Cause Confirmed |
|:--|:--:|:--|
| `serving_units` | `68` | — |
| `persisted_unit_embeddings` | **`4`** (5.9%) | `warm_search()` + `Orion.drain()` never backfill `memory_embeddings`; `search_units` skips sync whenever `matrix.shape[0] > 0` |
| `owner_sources` | `141` | — |
| `persisted_source_embeddings` | **`0`** (0.0%) | `capture_source()` and `Orion.drain()` never persist source vectors; cold `search_sources` embeds at most 16 latest rows |
| `messages` | `107` (across 13 sessions) | Deep sessions (#1–#3) sit >95 messages back, beyond `72`/`80` candidate caps |

---

## 2. Aggregate Metrics (`555f96f` Baseline)

| Metric | Baseline Value |
|:--|:--:|
| **Overall Pass Rate (`accuracy`)** | **70.59%** (`12 / 17`) |
| **Mean Reciprocal Rank (`MRR`)** | **0.3477** |
| **Superseded / Retired Leak Rate** | **25.00%** (`1 / 4` — `temp_03_ppr_retired_document_fenced` leaked retired draft) |
| **Omission Detection Fidelity** | **100.0%** (`1 / 1`) |
| **Foreground `prepare` Latency (`p50` / `p95`)** | **49.37 ms** / **513.10 ms** |
| **Deliberate `lookup` / `archive` Latency (`p50` / `p95`)** | **38.30 ms** / **54.74 ms** |
| **Max `asyncio` Event-Loop Blocking Stall** | **512.64 ms** (72 synchronous ONNX passage calls inside `search_archive`) |

---

## 3. Category Breakdown (`555f96f` Baseline)

| Category | Passed | Total | Accuracy | MRR | Failing Cases on Baseline |
|:--|:--:|:--:|:--:|:--:|:--|
| `autobiographical_facts` | 3 | 4 | 75.00% | 0.1607 | `auto_03_allergy_raw_source_tail` (`0.0`) |
| `historical_events` | 2 | 3 | 66.67% | 0.3333 | `hist_02_paraphrased_past_incident` (`0.0`) |
| `project_decisions` | 3 | 3 | 100.00% | 0.2143 | — (low MRR due to unembedded units) |
| `temporal_reasoning` | 2 | 4 | 50.00% | 0.6250 | `temp_01_point_in_time_2024_internship` (`0.0`), `temp_03_ppr_retired_document_fenced` (`leaked_forbidden=True`) |
| `episodic_recall` | 2 | 3 | 66.67% | 0.3750 | `epis_02_cross_lingual_episode_lookup` (`0.0`), plus `512.64 ms` loop freeze on `epis_01` |

---

## 4. Per-Case Baseline Ledger

| Case ID | Category | Mode | Passed | RR | Leaked | Elapsed (ms) | Loop Lag (ms) |
|:--|:--|:--|:-:|:--:|:-:|--:|--:|
| `auto_01_bilingual_transport_tail` | `autobiographical_facts` | `prepare` | Yes | 0.1429 | No | 416.17 | 150.18 |
| `auto_02_siblings_tr` | `autobiographical_facts` | `lookup` | Yes | 0.3333 | No | 36.09 | 1.26 |
| `auto_03_allergy_raw_source_tail` | `autobiographical_facts` | `prepare` | **No** | 0.0000 | No | 43.20 | 8.04 |
| `auto_04_coffee_preference_tr_to_en` | `autobiographical_facts` | `prepare` | Yes | 0.1667 | No | 48.88 | 6.37 |
| `hist_01_multihop_robotics` | `historical_events` | `prepare` | Yes | 0.5000 | No | 49.58 | 8.97 |
| `hist_02_paraphrased_past_incident` | `historical_events` | `lookup` | **No** | 0.0000 | No | 36.91 | 6.51 |
| `hist_03_bilingual_book_club_chain` | `historical_events` | `prepare` | Yes | 0.5000 | No | 54.07 | 3.13 |
| `proj_01_vector_storage_decision` | `project_decisions` | `prepare` | Yes | 0.2500 | No | 45.74 | 6.57 |
| `proj_02_cell_network_isolation` | `project_decisions` | `lookup` | Yes | 0.2500 | No | 38.30 | 6.08 |
| `proj_03_scheduler_authority` | `project_decisions` | `prepare` | Yes | 0.1429 | No | 50.51 | 7.57 |
| `temp_01_point_in_time_2024_internship` | `temporal_reasoning` | `lookup` | **No** | 0.0000 | No | 40.48 | 6.56 |
| `temp_02_current_excludes_future_span` | `temporal_reasoning` | `lookup` | Yes | 1.0000 | No | 28.63 | 4.75 |
| `temp_03_ppr_retired_document_fenced` | `temporal_reasoning` | `prepare` | **No** | 0.5000 | **Yes** | 49.15 | 6.98 |
| `temp_04_dated_active_state` | `temporal_reasoning` | `prepare` | Yes | 1.0000 | No | 46.52 | 6.64 |
| `epis_01_deep_session_seismic_prepare` | `episodic_recall` | `prepare_room_episodic` | Yes | 0.1250 | No | 592.41 | **512.64** |
| `epis_02_cross_lingual_episode_lookup` | `episodic_recall` | `archive_episode` | **No** | 0.0000 | No | 57.72 | 23.04 |
| `epis_03_hardware_troubleshooting_episode` | `episodic_recall` | `archive_episode` | Yes | 1.0000 | No | 47.78 | 18.80 |
