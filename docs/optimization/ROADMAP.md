# Mark VI — Optimization Campaign Roadmap (Owner-Approved)

> [!IMPORTANT]
> **Status**: Approved by the owner on 2026-12-02, subject to the adjustments recorded in [DECISIONS.md](DECISIONS.md) (ADR-001 – ADR-009) and summarised in Part 0 below. OPT-01 Rev 3 approved for implementation on 2026-12-03.
> **Audit baseline**: `main` @ `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` (2026-11-24), clean working tree, identical to `origin/main` (re-verified 2026-12-03 with `git ls-remote origin refs/heads/main`). Read-only references: `../first`, `../final`.
> Parts 1–3 are the original reconnaissance record. Where Part 0 differs from Parts 1–3, **Part 0 governs**.

---

## Part 0 — Approved Execution Order & Campaign Status Ledger

### 0.1 Owner adjustments applied

1. Four-wave sequence and priority changes approved (`OPT-03` P1→P0, `OPT-04` →P0, `OPT-09` P2→P1, untagged items classified as proposed).
2. `OPT-03` is split (ADR-001):
   - **`OPT-03a` — Baseline Iacon retrieval benchmark** runs **before** `OPT-02` against the unmodified implementation, producing a frozen baseline report.
   - **`OPT-03b` — Full regression benchmark & CI gate** runs **after** `OPT-02` and reports deltas against the `OPT-03a` baseline.
3. Repository `HEAD` currency is re-verified before every specification (ADR-007).
4. `OPT-01` eight-agent effective permission matrix approved in Rev 3 (ADR-002, ADR-008); indirect sensitive-data exposure through shared `memory_lookup`/`search_history` is tracked as a domain-aware memory access requirement for the Iacon optimization assignments (ADR-009).
5. `OPT-02` implementation waits for Orion's 2026-11-29 incident report (ADR-003) and evaluates domain-aware memory scoping (ADR-009).
6. `OPT-11` keeps all five protocols; a protocol inventory precedes implementation (ADR-004).
7. Phony is external; Atomix Wear / Phony boundaries investigated before specs; CITADEL extends existing interfaces (ADR-005).
8. `OPT-10` remediation is bounded by repository policy, protected paths, budgets, verification gates, independent rollback and incident audit (ADR-006).

### 0.2 Approved execution order

| # | ID | Title | Priority | Gate before start |
|:-:|:--|:--|:-:|:--|
| 1 | OPT-01 | Runtime enforcement of agent role boundaries | P0 | Approved for implementation (Rev 3, 2026-12-03) |
| 2 | OPT-03a | Baseline Iacon retrieval benchmark (pre-repair) | P0 | OPT-01 verified |
| 3 | OPT-02 | Repair semantic & episodic retrieval | P0 | OPT-03a baseline frozen; Orion 2026-11-29 report received; ADR-009 scope check |
| 4 | OPT-03b | Full regression benchmark & CI gate | P0 | OPT-02 verified |
| 5 | OPT-04 | Optimus dev/deploy pipeline | P0 | OPT-01 verified |
| 6 | OPT-05 | Spark deployment validation & rollback | P0 | OPT-03b, OPT-04 |
| 7 | OPT-06 | Mid-response error recovery | P1 | — |
| 8 | OPT-07 | Mobile background-resilient runs | P1 | OPT-06 |
| 9 | OPT-08 | Persistent inter-agent delegation | P1 | OPT-01 |
| 10 | OPT-09 | Orion incident lifecycle | P1 | OPT-01, OPT-08 |
| 11 | OPT-10 | Optimus nightly remediation | P1 | OPT-01, 04, 05, 09; ADR-006 policy |
| 12 | OPT-11 | Dropped Igor protocols | P1 | Protocol inventory approved (ADR-004) |
| 13 | OPT-12 | Atomix Wear medication adherence | P1 | OPT-01, OPT-07; boundary investigation (ADR-005) |
| 14 | OPT-13 | Ultron academic catch-up | P1 | OPT-01, OPT-02 |
| 15 | OPT-14 | Friday watchlist + digest | P1 | OPT-01, OPT-02 |
| 16 | OPT-15 | Prettier tool-step labels | P2 | — (may run opportunistically) |
| 17 | OPT-16 | CITADEL operational views | P2 | OPT-03b, 05, 08, 09; ADR-005 |
| 18 | OPT-17 | Phony proactive voice | P2 | OPT-01; Phony boundary investigation (ADR-005) |

Only one assignment is specified at a time. The next specification is prepared only after the current assignment is verified (Phase 4) **and** the owner authorizes progression.

### 0.3 Campaign status ledger

Statuses: `PLANNED` → `SPEC_IN_PROGRESS` → `AWAITING_SPEC_APPROVAL` → `APPROVED_FOR_IMPLEMENTATION` → `IN_IMPLEMENTATION` → `IN_REVIEW` → `CHANGES_REQUIRED` / `REJECTED` / `VERIFIED` → `CLOSED` (owner authorizes progression).

| ID | Status | Specification | Implementation report | Review |
|:--|:--|:--|:--|:--|
| OPT-01 | `CHANGES_REQUIRED` (parked on `opt-01-role-boundaries` while memory retrieval deploys first) | [specs/OPT-01-agent-role-boundaries.md](specs/OPT-01-agent-role-boundaries.md) | [reports/OPT-01-implementation.md](reports/OPT-01-implementation.md) | [reviews/OPT-01-review.md](reviews/OPT-01-review.md) |
| OPT-03a | `VERIFIED` | [specs/OPT-02-iacon-memory-retrieval.md](specs/OPT-02-iacon-memory-retrieval.md) | [reports/OPT-03a-baseline-benchmark.md](reports/OPT-03a-baseline-benchmark.md) | — |
| OPT-02 | `VERIFIED` | [specs/OPT-02-iacon-memory-retrieval.md](specs/OPT-02-iacon-memory-retrieval.md) | [reports/OPT-02-implementation.md](reports/OPT-02-implementation.md) | — |
| OPT-03b | `VERIFIED` | [specs/OPT-02-iacon-memory-retrieval.md](specs/OPT-02-iacon-memory-retrieval.md) | [reports/OPT-02-implementation.md](reports/OPT-02-implementation.md) | — |
| OPT-04 | `PLANNED` | — | — | — |
| OPT-05 | `PLANNED` | — | — | — |
| OPT-06 | `PLANNED` | — | — | — |
| OPT-07 | `PLANNED` | — | — | — |
| OPT-08 | `PLANNED` | — | — | — |
| OPT-09 | `PLANNED` | — | — | — |
| OPT-10 | `PLANNED` | — | — | — |
| OPT-11 | `PLANNED` (inventory required first) | — | — | — |
| OPT-12 | `PLANNED` (boundary investigation first) | — | — | — |
| OPT-13 | `PLANNED` | — | — | — |
| OPT-14 | `PLANNED` | — | — | — |
| OPT-15 | `PLANNED` | — | — | — |
| OPT-16 | `PLANNED` | — | — | — |
| OPT-17 | `PLANNED` (boundary investigation first) | — | — | — |

Implementation reports go to `docs/optimization/reports/OPT-XX-implementation.md`; reviews to `docs/optimization/reviews/OPT-XX-review-N.md`.

### 0.4 OPT-03 split detail

- **OPT-03a (baseline)** — Deterministic, provider-free benchmark harness and fixture corpus covering the five required categories, executed against the *unmodified* `555f96f`-lineage retrieval code. Output: frozen baseline report (recall@k, MRR, omission/superseded false-positive rate, p50/p95 `prepare`/`lookup` latency) stored under `docs/optimization/reports/`. No retrieval code changes; no CI gate yet. Complexity: Medium.
- **OPT-03b (regression gate)** — Re-runs the identical harness after OPT-02, reports deltas vs. OPT-03a, adds thresholds and CI integration in `validate.yml`, and supports read-only offline snapshot execution. Complexity: Medium.
- The harness, fixtures and metric definitions are frozen at OPT-03a; OPT-03b may add cases but must report the original case set separately so comparisons stay like-for-like.

---

## Part 1 — Repository Reconnaissance & Verified Architecture

### 1.1 Runtime Architecture & Responsibility Boundaries

Mark VI (`renovated`) consolidates the single-owner multi-agent system into one FastAPI backend ([main.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/main.py)) with strict separation of concerns:

- **Personas & Prompts**: [ProfileRegistry](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/profiles/registry.py#L41-L91) defines 8 named personas (`speda`, `ultron`, `optimus`, `friday` [aliasing `nightcrawler`], `atomix`, `scourge`, `sentinel`, `orion`). [AgentOrchestrator](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/orchestrator.py#L24-L32) exclusively owns `build_system_prompt()` and the 30-iteration bounded tool loop.
- **Orchestration & Rooms**: [Coordinator](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/coordination.py#L33-L54) owns multi-agent rooms, turn admission, speaker queues (`invite`, `address`, `consult`, `return`), monotonic `RoomEvent` streams, versioned decisions, and root spending budgets ([coordination_budget.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/coordination_budget.py)).
- **Capabilities & Execution**: [CapabilityRegistry](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py#L55-L76) unifies Tier 0 (`Task` / Legion read-only workers via [task_runner.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/task_runner.py)), Tier 1 Python skills ([integration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/integration.py)), Tier 2 MCP & vendor REST bridges ([servers.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/servers.py), [rest_bridge.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/rest_bridge.py)), and Tier 3 OSS adapters (`gpt_researcher`, `shannon`). Pre-effect `ToolExecutionReceipt` rows commit before side effects; unknown outcomes halt replay.
- **Engineering Cells (IGOR / FORGE)**: Identity-free `forge/` runtime executes `autobot`, `decepticon`, and `forge_reviewer` assignments inside network-disabled Docker Cells over isolated snapshots ([projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/projects.py), [cloud_projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_projects.py)).
- **Host Administration**: Orion administers the host via root Unix-socket broker [orion_host_ops.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/orion_host_ops.py) and durable suspension/resumption in [operation_waits.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/operation_waits.py).
- **Scheduling**: External **n8n** is the sole recurring scheduler (`/trigger/{agent_id}`, `/iacon/drain`, `/news/poll`, `/reminders/tick`, `/academic/ask-pending`, `/jarvis/pulse`).

### 1.2 Subsystem Audit & Technical Debt Findings

| Subsystem | Verified Implementation State | Critical Deficiencies & Technical Debt Verified in Code |
| :--- | :--- | :--- |
| **Role Authorization** | `ProfileRegistry` scopes core orchestration tools; `CapabilityRegistry` checks `allowed_tools` and `restricted_to`. | **Severe over-permissioning**: [integration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/integration.py#L43-L45) grants every skill with `restricted_to = None` (29+ skills, including `run_command`, `manage_automations`, `hisar`, `portal_login`, `osint.*`, `record_attendance`, `news_watch`) to **all 8 agents**. [servers.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/servers.py#L218) grants all MCP servers (`github`, `playwright`, `cve_intelligence`, `google_*`) to `all_agents`, and [registry.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py#L219-L221) bypasses `allowed_tools` when `_mcp_allowed()` is true. Rejected calls are not recorded in `IncidentJournal`. |
| **Iacon Memory** | Canonical [iacon_catalogue.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/iacon_catalogue.py), Orion background worker ([iacon_worker.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/iacon_worker.py)), ONNX vectors ([semantic_index.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/semantic_index.py)), sparse PPR ([associative_graph.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/associative_graph.py)), Dreaming narratives ([iacon_dreaming.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/iacon_dreaming.py)). | **4 concrete retrieval root causes**: (1) Commits `9afa801` + `825061a` orphaned `sync_units_for_user` and `sync_recent_sources` once `matrix.shape[0] > 0`—leaving >32 legacy units and all new `MemoryChange` rows permanently unembedded; (2) Foreground `MemoryStore.read()` opens a read-write `sdb.begin()` transaction, re-embeds dated states uncached on every turn, and runs N+1 narrative queries; (3) `history_lookup.py` runs up to 80 synchronous ONNX `embed_passages_sync()` calls on the `asyncio` event loop and caps `recent=True` candidates at the latest 72 global messages; (4) PPR `extra_units` bypass `retired_ids` and `scoped_sections()` source-boundary checks. |
| **Spark & CI/CD** | [validate.yml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/.github/workflows/validate.yml) builds/tests Docker images; [deploy_production.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/deploy_production.py) & [deploy_postgres.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/deploy_postgres.py) rehearse DDL and check boot readiness. | Legacy `orion-spark` (`git checkout <lkg>`) was omitted from `renovated` and disabled in production. **No post-deploy stability window, continuous regression monitor, LKG image rollback, or revision quarantine exists** once `locked_deploy()` exits. `deploy` job in `validate.yml` blocks on a 35-min `windows-latest` Heartbreaker installer job even for backend-only fixes. |
| **Incidents & Orion** | [damage_control.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/damage_control.py) and [incident_journal.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/incident_journal.py) capture errors/Docker crashes into `incidents.sqlite3`, deduplicate fingerprints, and send Telegram alerts. | **Passive "graveyard"**: Only tracks boolean `reviewed_at`. Lacks lifecycle status, accountable owner, linked remediation assignment, resolution evidence, verification status, and stale-incident escalation. |
| **Inter-Agent Delegation & Recovery** | `AgentStep`, `LegionExecution`, and `ProjectTask` track single-run work. `client_room_projection.py` renders failed partials in UI. | (1) **No cross-session inter-agent delegation ledger**; service restarts strand active `CoordinationRun`/`LegionExecution` rows in `reconciling`. (2) **Mid-response failure loses context**: failed `_speak()` skips `Message`/`RoomEvent("message")` persistence, and `Coordinator.context_for()` ignores `delta`/`tool` events, forcing `"go on"` to restart from scratch. `CapabilityRegistry.execute()` turns transient read-only skill errors into turn-killing `ProviderError`s. |
| **Igor Protocols** | `House Party`, `Damage Control`, and `System Ops` were re-implemented natively. | *Update 2026-12-24: all are now implemented in code; see `docs/PROTOCOLS.md`. As surveyed then:* **5 pre-rewrite Igor protocols remain unimplemented in backend** (`Lockdown`, `Lifeboat`, `Octavius`, `Skyfall`, `Doormat`), while their UI tabs/modals remain mounted and non-functional in both `heartbreaker` and `speda-go` ([ProtocolsTab.tsx](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/components/ProtocolsTab.tsx), [ProtocolsTab.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/settings/ProtocolsTab.kt)). |
| **Clients, CITADEL, Wear & Phony** | Desktop (`heartbreaker`, `striker`) and Android (`speda-go`) share `ClientCompatibility` (`room-v1`). `Device` table supports `android` and `wear` FCM pushes. | (1) `speda-go` binds `sendJob` to `viewModelScope` with no `ForegroundService`, burns 5 zero-backoff reconnects while backgrounded, and lacks `ON_START` lifecycle reconciliation. (2) Commit `555f96f` only partially cleaned MCP labels (leaves lowercase server prefixes like `google tasks list lists` and missed `striker` completely). (3) `SystemsBoard` lacks operational health/incident/assignment/memory telemetry (CITADEL). (4) Zero medication adherence or `Phony` call-delivery code exists in the repo. |

> [!NOTE]
> **Distinguishing Verified Facts from External Boundaries**:
> 1. **Orion's Nov 29, 2026 Incident Report**: Because repository `HEAD` is `2026-11-24` (`555f96f`), no `2026-11-29` incident file is committed in Git; it resides in live `$SPEDA_DATA_DIR/damage-control/incidents.sqlite3` or Telegram. However, all four retrieval failure modes named in the assignment were independently verified in commits `12548cf`–`9afa801` (`2026-11-22` to `2026-11-23`).
> 2. **Smartwatch & Phony Repositories**: `speda-go` contains `:app` and `:designsystem` (no `:wear` Gradle module in this repo; Ultron Wear communicates via `/academic/*` + `/devices/register` FCM), and `Phony` has zero code references across `first`, `final`, and `renovated`. Their external client boundaries are flagged for owner confirmation below.

---

## Part 2 — Dependency-Aware Campaign Architecture & Execution Order

### 2.1 Execution Waves & Dependency Graph

```mermaid
flowchart TD
    subgraph W1["Wave 1: P0 Critical Infrastructure & Safety Foundations"]
        OPT01["OPT-01: Agent Role Boundaries (P0)"]
        OPT02["OPT-02: Repair Iacon Retrieval (P0)"]
        OPT03["OPT-03: Iacon Regression Benchmark (P1 -> P0)"]
        OPT04["OPT-04: Optimus Dev & Deploy Pipeline (Uncl. -> P0)"]
        OPT05["OPT-05: Spark Validation & Rollback (P0)"]
    end

    subgraph W2["Wave 2: P1 Core Runtime, Client Resilience & Governance"]
        OPT06["OPT-06: Mid-Response Error Recovery (Uncl. -> P1)"]
        OPT07["OPT-07: Mobile Background-Resilient Runs (Uncl. -> P1)"]
        OPT08["OPT-08: Persistent Inter-Agent Delegation (P1)"]
        OPT09["OPT-09: Orion Incident Lifecycle (P2 -> P1)"]
    end

    subgraph W3["Wave 3: P1 Autonomous Remediation, Protocols & Domain Modules"]
        OPT10["OPT-10: Optimus Nightly Error Remediation (Uncl. -> P1)"]
        OPT11["OPT-11: Dropped Igor Protocols (Uncl. -> P1)"]
        OPT12["OPT-12: Atomix Wear Medication Adherence (P1)"]
        OPT13["OPT-13: Ultron Academic Catch-Up Planning (P1)"]
        OPT14["OPT-14: Friday Persistent Watchlist & Digest (Uncl. -> P1)"]
    end

    subgraph W4["Wave 4: P2 Client Polish, CITADEL Visibility & Phony Voice"]
        OPT15["OPT-15: Prettier MCP Tool Step Labels (Uncl. -> P2)"]
        OPT16["OPT-16: CITADEL Operational Dashboard (P2)"]
        OPT17["OPT-17: Phony Proactive Voice Delivery (P2)"]
    end

    OPT02 --> OPT03
    OPT03 --> OPT05
    OPT04 --> OPT05
    OPT01 --> OPT08
    OPT08 --> OPT09
    OPT06 --> OPT07
    OPT01 --> OPT10
    OPT04 --> OPT10
    OPT05 --> OPT10
    OPT09 --> OPT10
    OPT01 --> OPT11
    OPT01 --> OPT12
    OPT07 --> OPT12
    OPT01 --> OPT13
    OPT02 --> OPT13
    OPT01 --> OPT14
    OPT02 --> OPT14
    OPT03 --> OPT16
    OPT05 --> OPT16
    OPT08 --> OPT16
    OPT09 --> OPT16
    OPT01 --> OPT17
```

### 2.2 Foundational Gates & Priority Adjustment Justifications

Four foundational capabilities must precede dependent assignments:

1. **Runtime Authorization Gate (`OPT-01`)**: Must land first so persistent inter-agent delegation (`OPT-08`), autonomous code pushes (`OPT-10`), host protocols (`OPT-11`), medication/academic/news mutations (`OPT-12`–`OPT-14`), and proactive voice calls (`OPT-17`) execute inside enforced per-agent boundaries with incident auditing.
2. **Verified Memory Foundation (`OPT-02` + `OPT-03`)**:
   - **Priority Adjustment (`OPT-03`: `P1` → `P0`)**: Repairing semantic/episodic retrieval (`OPT-02`) without an automated accuracy/latency/omission benchmark leaves production exposed to silent regressions and prevents `OPT-05` (Spark/CI) from gating deploys on memory health. Elevating `OPT-03` immediately behind `OPT-02` locks in the P0 fix before Ultron (`OPT-13`), Friday (`OPT-14`), and CITADEL (`OPT-16`) build upon Iacon.
3. **Safe Continuous Delivery Loop (`OPT-04` + `OPT-05`)**:
   - **Priority Adjustment (`OPT-04`: `Unclassified` → `P0`)**: `Görevler.pdf` explicitly states that Optimus nightly remediation depends on Optimus's dev/deploy pipeline being reliable first, and `OPT-05` (Spark post-deploy validation & rollback) directly hooks into the CI/CD + host deployment pipeline refined in `OPT-04`.
4. **Tracked Delegation & Incident Governance (`OPT-08` + `OPT-09`)**:
   - **Priority Adjustment (`OPT-09`: `P2` → `P1`)**: `OPT-10` (*Optimus nightly error remediation — replace passive incident reporting with automated remediation*) and `OPT-16` (*CITADEL — display unresolved incidents & active assignments*) cannot function properly over `IncidentJournal`'s current single-boolean `reviewed_at` table. Elevating `OPT-09` to Wave 2 (`P1`), right after `OPT-08` (`Persistent inter-agent delegation`), gives Optimus and CITADEL a canonical incident state machine and remediation assignment link.
5. **Classification of Remaining Unclassified Items**:
   - `OPT-06` (*Mid-response error recovery*), `OPT-07` (*Mobile background-resilient runs*), `OPT-10` (*Optimus nightly remediation*), `OPT-11` (*Dropped Igor protocols*), and `OPT-14` (*Friday news tracking*) directly impact operational reliability and core capability parity → **`P1`**.
   - `OPT-15` (*Prettier tool-call step labels*) is pure UI presentation polish partially started in `555f96f` → **`P2`** *(self-contained; can also be executed opportunistically without blocking any backend wave)*.

### 2.3 Master Campaign Summary Table

| ID | Assignment Title | Orig. Priority | Rec. Priority | Status | Complexity | Depends On |
| :--- | :--- | :---: | :---: | :--- | :---: | :--- |
| **OPT-01** | Mark VI — Runtime enforcement of agent role boundaries | P0 | **P0** | Partially Implemented | Medium | None (Foundational #1) |
| **OPT-02** | Iacon — Repair semantic and episodic memory retrieval | P0 | **P0** | Partially Implemented | High | None (Foundational #2) |
| **OPT-03** | Iacon — Memory retrieval regression benchmark | P1 | **P0** *(↑)* | Partially Implemented | Medium | `OPT-02` |
| **OPT-04** | Optimize Optimus' dev environment — GitHub develop & deploy | Unclassified | **P0** *(↑)* | Partially Implemented | High | `OPT-01` |
| **OPT-05** | Spark — Automated deployment validation and rollback | P0 | **P0** | Partially Implemented | High | `OPT-03`, `OPT-04` |
| **OPT-06** | Mark VI — Fix mid-response error recovery | Unclassified | **P1** | Partially Implemented | High | None |
| **OPT-07** | Mark VI — Mobile background-resilient agent runs | Unclassified | **P1** | Partially Implemented | High | `OPT-06` |
| **OPT-08** | Mark VI — Persistent inter-agent delegation | P1 | **P1** | Partially Implemented | High | `OPT-01` |
| **OPT-09** | Orion — Incident lifecycle management | P2 | **P1** *(↑)* | Partially Implemented | Medium | `OPT-01`, `OPT-08` |
| **OPT-10** | Optimus nightly error remediation — auto-fix & push to `main` | Unclassified | **P1** | Not Implemented | Very High | `OPT-01`, `OPT-04`, `OPT-05`, `OPT-09` |
| **OPT-11** | Mark VI — Re-implement protocols dropped in Igor rewrite | Unclassified | **P1** | Partially Implemented | High | `OPT-01` |
| **OPT-12** | Atomix Wear — Medication adherence module | P1 | **P1** | Not Implemented | High | `OPT-01`, `OPT-07` |
| **OPT-13** | Ultron — Academic awareness and catch-up planning | P1 | **P1** | Partially Implemented | Medium | `OPT-01`, `OPT-02` |
| **OPT-14** | Friday's news tracking — Iacon watchlist + Telegram digest | Unclassified | **P1** | Partially Implemented | Medium | `OPT-01`, `OPT-02` |
| **OPT-15** | Prettier tool-call step labels in the client UI | Unclassified | **P2** | Partially Implemented | Low | None |
| **OPT-16** | CITADEL — Agent operational dashboard | P2 | **P2** | Partially Implemented | High | `OPT-03`, `OPT-05`, `OPT-08`, `OPT-09` |
| **OPT-17** | Phony — Proactive agent voice delivery | P2 | **P2** | Not Implemented | High | `OPT-01` |

---

## Part 3 — Detailed Catalog of All 17 Assignments

### Wave 1 — P0 Critical Infrastructure & Safety Foundations

#### `OPT-01` — Mark VI: Runtime enforcement of agent role boundaries
- **Original Priority**: P0 (Critical Infrastructure) · **Owner**: Optimus
- **Recommended Priority**: **P0** (Execute 1st — foundational security gate)
- **Current Implementation Status**: **Partially Implemented**
  - `ProfileRegistry` scopes core orchestration skills, and `task_role == "worker"` enforces `read_only`. However, 29+ Tier 1 skills in [integration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/integration.py#L43-L45) leave `restricted_to = None`, granting `run_command`, `manage_automations`, `hisar`, `portal_login`, `browser_act`, OSINT tools, `record_attendance`, and `news_watch` to all 8 personas. [servers.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/servers.py#L218) assigns `all_agents` to every MCP server except `filesystem` (`github`, `playwright`, `cve_intelligence`, `alpha_vantage`, Google/Microsoft write tools), [registry.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py#L219-L221) bypasses `context.allowed_tools` for MCP tools, Tier 3 `ShannonAdapter` lacks Scourge-only restriction, and rejected unauthorized calls are not logged to `IncidentJournal`.
- **Architectural Dependencies**: None.
- **Estimated Complexity**: **Medium**
- **Implementation Risks**: Over-tightening shared utility reads (e.g., calendar/weather/places/reminders read access needed during executive coordination by SPEDA) could break legitimate cross-domain checks if read vs. mutation grants per persona are not explicitly mapped and verified against `/admin/evals/behavior-config`.
- **Affected Components**: [registry.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py), [registry.py (profiles)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/profiles/registry.py), [integration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/integration.py), [servers.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/servers.py), [google_rest.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/google_rest.py), [microsoft_rest.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/microsoft_rest.py), `app/skills/*.py`, `app/adapters/*.py`, [damage_control.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/damage_control.py), [behavior_config.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/behavior_config.py).
- **Acceptance Criteria**:
  1. Declarative, centralized authorization policy enforces per-agent tool and MCP server/operation grants (separating read vs. write/infrastructure authority) across Tier 0–3 in both `list_tools()` discovery and `validate_call()`/`execute()` runtime gates.
  2. Infrastructure/mutation tools (`system_ops`, `run_command`, `hisar`, `github` writes, `shannon`, `osint`, `solus_accounting`, `update_course_memory`/`save_schedule`/`record_attendance`, `news_watch`) cannot be executed outside their authorized persona domains even if injected into tool calls.
  3. Every rejected unauthorized tool/action attempt is deterministically recorded in `IncidentJournal` with `agent`, `tool`, `run_id`, `request_id`, and rejection reason, and `/admin/evals/behavior-config` reflects the exact effective matrix.

---

#### `OPT-02` — Iacon: Repair semantic and episodic memory retrieval
- **Original Priority**: P0 (Critical Infrastructure) · **Owner**: Optimus
- **Recommended Priority**: **P0** (Execute 2nd)
- **Current Implementation Status**: **Partially Implemented (Active Root-Cause Defects Verified)**
  - Hybrid ONNX + FTS5 + Sparse PPR + Dreaming exists, but commits `12548cf`–`9afa801` introduced 4 verified defects: (1) `SemanticIndex` stops embedding units beyond the initial 32 sections and sources beyond the initial 16 rows once `bucket.matrix.shape[0] > 0`, and `Orion.drain()` never syncs `memory_embeddings`; (2) `MemoryStore.read()` opens a write transaction (`sdb.begin()`), re-embeds dated states uncached on every foreground turn, and runs N+1 narrative queries; (3) `history_lookup.py` calls synchronous ONNX `embed_passages_sync()` up to 80 times on the `asyncio` event loop and limits `recent=True` continuity to the last 72 global messages while doing unindexed full-table `LIKE` scans when `recent=False`; (4) PPR `extra_units` bypass `retired_ids` and `scoped_sections()` source-boundary checks.
- **Architectural Dependencies**: None (incorporates Orion's Nov 29, 2026 incident report if provided by owner).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Maintaining `warm_search()` zero-DB-mutation invariant during isolated startup rehearsals (`scripts/deploy_production.py` / `release_smoke.py`); preserving SQLite + PostgreSQL parity (`postgres_search.py`) when indexing episodic archive messages.
- **Affected Components**: [memory_runtime.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/memory_runtime.py), [memory_store.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/memory_store.py), [semantic_index.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/semantic_index.py), [history_lookup.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/history_lookup.py), [episodic_cortex.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/episodic_cortex.py), [iacon_worker.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/iacon_worker.py), [postgres_search.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/postgres_search.py).
- **Acceptance Criteria**:
  1.Zero synchronous ONNX embedding inference or read-write DB transactions occur on the foreground `asyncio` event loop; dated-state vectors and passage vectors use persistent/cached embeddings.
  2. Incremental background indexing in `Orion.drain()` (and non-rehearsal maintenance) keeps 100% of active `MemoryServingUnit` sections and owner `MemoryChange` sources fresh without violating read-only deployment rehearsal.
  3. Episodic archive retrieval (`_recent` and `search_history(episode=True)`) selects candidates across full session history (beyond the 72-message window) via indexed lexical + semantic routing on both SQLite and PostgreSQL without full-table JSON scans.
  4. All PPR-expanded units pass `retired_ids`, `eligible_for_context`, and `scoped_sections()` temporal/source boundary checks, and p95 foreground `prepare` / `lookup` latency stays well inside nominal budgets without raising timeout ceilings.

---

#### `OPT-03` — Iacon: Memory retrieval regression benchmark
- **Original Priority**: P1 (Intelligence & Operational Reliability) · **Owner**: Optimus
- **Recommended Priority**: **P0** *(Elevated from P1 — required to certify `OPT-02` and gate CI/Spark deployments)*
- **Current Implementation Status**: **Partially Implemented**
  - Ad-hoc scripts exist ([benchmark_iacon.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/benchmark_iacon.py), [benchmark_operation_iacon.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/benchmark_operation_iacon.py), [benchmark_c2_vs_c3_50q.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/benchmark_c2_vs_c3_50q.py)), but they do not cover project decisions or episodic chat recall (`search_archive`), do not score ranking relevance (MRR/nDCG) or meaningful omissions (`packet.omissions` / superseded-fact leakage), and are not wired into CI regression gates.
- **Architectural Dependencies**: `OPT-02`.
- **Estimated Complexity**: **Medium**
- **Implementation Risks**: Overfitting benchmark fixtures to synthetic phrasing; must include bilingual (TR/EN) paraphrases, superseded historical traps, cross-session episodes, and distractor scale without leaking private owner DB data into Git.
- **Affected Components**: `scripts/benchmark_iacon.py` (or unified `app/evals/iacon_benchmark.py` + CLI), `tests/test_iacon_regression_benchmark.py`, [.github/workflows/validate.yml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/.github/workflows/validate.yml).
- **Acceptance Criteria**:
  1. Deterministic, provider-free benchmark suite covers all 5 required categories: autobiographical facts, historical events, project decisions, bi-temporal reasoning (supersession & `as_of`), and cross-session episodic recall.
  2. Reports quantitative metrics: recall@k / accuracy, ranking relevance (MRR), p50/p95 `prepare` and `lookup` latency, superseded/distractor false-positive rate, and meaningful omission detection.
  3. Enforces minimum regression thresholds automatically in CI (`validate.yml`) whenever memory modules change, and supports read-only execution against an offline production snapshot.

---

#### `OPT-04` — Optimize Optimus' development environment — reliable GitHub develop & deploy
- **Original Priority**: Unclassified · **Owner**: Optimus
- **Recommended Priority**: **P0** *(Elevated — explicit prerequisite for `OPT-10` and co-designed with `OPT-05`)*
- **Current Implementation Status**: **Partially Implemented**
  - [cloud_projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_projects.py) and [cloud_github.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_github.py) provision repos/forks and push isolated task branches, while [validate.yml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/.github/workflows/validate.yml) builds and deploys `main`. However, `deploy` is blocked by a 35-minute `windows-latest` Heartbreaker installer build on every backend commit, Docker builds lack GHA layer caching, and Optimus lacks a fast cached git workspace + authenticated branch/PR/CI-status/merge workflow for authorized repositories.
- **Architectural Dependencies**: `OPT-01` (ensuring GitHub/deploy capabilities remain strictly Optimus-scoped with pre-effect receipts).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Weakening Cell network isolation or leaking GitHub credentials into untrusted worker Cells; all GitHub API / git push / CI check / merge actions must stay host-brokered (`cloud_github.py`) while coding/test execution remains inside network-isolated prewarmed Docker Cells.
- **Affected Components**: [.github/workflows/validate.yml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/.github/workflows/validate.yml), [Dockerfile](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/Dockerfile), [cloud_projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_projects.py), [cloud_github.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_github.py), [projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/projects.py), [collaboration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/collaboration.py).
- **Acceptance Criteria**:
  1. CI/CD decouples Heartbreaker Windows installer packaging (path-filtered / release-triggered) from backend/web validation & production deployment, and adds Docker BuildKit caching—cutting backend commit-to-deploy time substantially while keeping full SQLite, PostgreSQL, and Docker Cell gates mandatory.
  2. Cloud workspaces reuse cached local git mirrors/fetch updates instead of slow full re-clones and eliminate redundant manual re-publish friction for Optimus-managed repositories.
  3. Optimus has receipt-backed, host-brokered tools to sync branches, run fast Cell verification, inspect GitHub Actions check status, and push/merge verified changes within explicitly authorized repository policies.

---

#### `OPT-05` — Spark: Automated deployment validation and rollback
- **Original Priority**: P0 (Critical Infrastructure) · **Owner**: Optimus
- **Recommended Priority**: **P0** (Execute 5th)
- **Current Implementation Status**: **Partially Implemented (Deploy-Time Smoke Check Only; Spark Absent)**
  - `deploy_production.py` and `deploy_postgres.py` verify `/health/ready` once during cutover, while pre-renovation `orion-spark` (`final/packages/orion-spark`) was omitted and disabled because it relied on `git checkout <lkg>`. No post-deploy stability window, runtime regression detection, or automatic rollback to Last Known Good (LKG) exists.
- **Architectural Dependencies**: `OPT-03` (memory smoke/regression probe), `OPT-04` (CI/CD release manifest & deploy driver).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Infinite restart/rollback loops; rolling back application code across non-additive DB changes (must preserve Renovated's additive-only schema rule and refuse unsafe destructive DB replacement after traffic opens while safely rolling back the immutable container image `SPEDA_IMAGE` to LKG!).
- **Affected Components**: `packages/orion-spark/` (restored & adapted zero-app-dependency host daemon), [deploy_production.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/deploy_production.py), [deploy_postgres.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/deploy_postgres.py), [release_smoke.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/release_smoke.py), [orion_host_ops.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/orion_host_ops.py), [health.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/health.py).
- **Acceptance Criteria**:
  1. Host-isolated `orion-spark` daemon monitors container state, `/health/live`, `/health/ready`, authenticated functional probes, crash-loop count, and post-deploy `IncidentJournal` critical error spikes across a configurable stability window (e.g., 5 minutes) before promoting a candidate image digest to LKG.
  2. Confirmed post-deploy failure or regression automatically quarantines the bad revision/image digest, atomically restores the verified LKG image digest (`deploy.env` + `docker compose up -d --no-deps app`), verifies recovery health, records a structured deployment-rollback incident, and notifies the owner directly via Telegram/webhook without depending on Mark VI's runtime.
  3. Enforces bounded attempt limits/cooldowns, honors explicit operator maintenance inhibits during active cutovers, and exposes quarantine status so Optimus's autonomous remediation (`OPT-10`) cannot re-push a quarantined commit or enter a deploy loop.

---

### Wave 2 — P1 Core Runtime, Client Resilience & Governance

#### `OPT-06` — Mark VI: Fix mid-response error recovery — don't restart half-done answers
- **Original Priority**: Unclassified · **Owner**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - Commit `555f96f` converted definite 4xx and read-only vendor REST errors in `RestCapabilityClient` into model-visible error strings, and `client_room_projection.py` renders failed partials visually. However, `CapabilityRegistry.execute()` ([registry.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py#L588-L599)) and `MCPClient.call_tool()` still abort the entire turn on transient read-only skill/MCP errors, and `Coordinator.execute()` + `context_for()` ([coordination.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/coordination.py#L643-L688)) drop partial prose and completed tool exchanges from model context on the next turn.
- **Architectural Dependencies**: None.
- **Estimated Complexity**: **High**
- **Implementation Risks**: **Must never auto-retry mutating (`read_only=False`) tools** with uncertain external outcomes (violates AGENTS.md pre-effect receipt invariant!). Partial assistant output fed into continuation turns must be clearly attributed as an interrupted partial draft, never as verified completion or owner evidence.
- **Affected Components**: [registry.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/registry.py), [client.py (mcp)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/mcp/client.py), [orchestrator.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/core/orchestrator.py), [coordination.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/coordination.py), [chat_turns.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/chat_turns.py), [ChatMain.tsx](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/components/ChatMain.tsx), `packages/striker/`, [ChatViewModel.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/chat/ChatViewModel.kt).
- **Acceptance Criteria**:
  1. Transient failures (`TimeoutError`, `httpx.TransportError`, 429/5xx) on idempotent `read_only=True` skills, MCP reads, and adapters perform bounded exponential-backoff retry (e.g., 1–2 retries) and, if still failing, return structured `is_error: True` tool results to the model so the turn continues instead of aborting. Mutating tools retain strict non-replay reconciliation.
  2. When a turn terminates mid-response (provider stream drop, deadline, or unrecoverable error), partial assistant text and completed read/effect receipts are durably persisted on the step/room transcript.
  3. When the owner sends `"go on"` / `"continue"` (or clicks a Resume/Continue control in desktop/Android clients), `Coordinator.context_for()` (and client fallback context) supplies the prior partial assistant output and completed tool results so the model resumes from the exact cutoff point without repeating completed work.

---

#### `OPT-07` — Mark VI: Mobile background-resilient agent runs — response survives leaving the app
- **Original Priority**: Unclassified · **Owner**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - Backend `Coordinator` executes runs detached from client SSE sockets, but Android `speda-go` ([ChatViewModel.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/chat/ChatViewModel.kt#L471-L508), [AndroidManifest.xml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/AndroidManifest.xml)) runs `sendJob` inside `viewModelScope` with no `ForegroundService` or persisted pending-turn ledger, cancels unconfirmed new-chat `POST /chat` sends on view switches, exhausts 5 zero-delay reconnects while background network is frozen by Android Doze, and has no `ON_START` lifecycle resume reconciliation.
- **Architectural Dependencies**: `OPT-06` (shared stream/partial recovery semantics).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Android 14+ strict foreground-service type enforcement (`dataSync` / `shortService` + `POST_NOTIFICATIONS` permission handling); avoiding duplicate submissions by strictly reusing the persisted idempotent `requestId`.
- **Affected Components**: [AndroidManifest.xml](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/AndroidManifest.xml), [MainActivity.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/MainActivity.kt), [AppGraph.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/AppGraph.kt), [ChatViewModel.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/chat/ChatViewModel.kt), [IgorApi.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/data/IgorApi.kt), [client_compat.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/client_compat.py) (`resolve` / status lookup by `request_id`).
- **Acceptance Criteria**:
  1. Once the owner taps Send in `speda-go`, prompt admission (`POST /chat` with durable local `requestId` journal) runs inside an `Application`-scoped background-resilient executor backed by an Android foreground service until server admission + run completion (or explicit owner Stop).
  2. Switching chats, locking the screen, backgrounding the app, or Android tearing down the SSE socket never cancels the backend run or paints a false network error; reconnects use network/lifecycle-aware backoff.
  3. Returning to the chat or reopening the app (`ON_START` / cold process restart) deterministically resolves `requestId → sessionId`, reattaches if still streaming, or loads and displays the finished answer (including for brand-new chats where `sessionId` was `null` at send time). Only explicit Stop (`cancelRun`) aborts the run.

---

#### `OPT-08` — Mark VI: Persistent inter-agent delegation
- **Original Priority**: P1 (Intelligence & Operational Reliability) · **Owner**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - Intra-round `AgentStep` (`collaborate`), anonymous `LegionExecution`, and Forge `ProjectTask` rows exist, but named-agent delegations do not have a persistent cross-session assignment ledger with explicit dependency graphs and restart-survivable outcome tracking (`Coordinator.recover()` leaves interrupted runs/workers stranded in `reconciling`).
- **Architectural Dependencies**: `OPT-01` (runtime role boundaries).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Must preserve Coordinator's root-budget fence (delegated assignments cannot multiply daily/run spending allowances without explicit admission) and never auto-replay uncertain side effects on service restart.
- **Affected Components**: [coordination.py (models)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/models/coordination.py), [coordination.py (service)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/coordination.py), [coordination.py (router)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/coordination.py), [collaboration.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/collaboration.py), [worker_control.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/worker_control.py).
- **Acceptance Criteria**:
  1. Additive persistent `DelegatedAssignment` model and API/skills track `assignment_id`, `delegator_agent`, `assignee_agent`, `origin_room_id`/`run_id`, `dependencies` (DAG validation, cycle rejection), `status` (`pending`, `blocked_on_dependencies`, `admitted`, `running`, `waiting_external`, `completed`, `failed`, `cancelled`, `reconciling`), `lease_until`, and structured `outcome` + evidence refs.
  2. Dependent assignments unblock deterministically when upstream dependencies succeed (or fail/hold cleanly when a dependency fails).
  3. Assignments survive chat session closure and backend service restarts: startup/n8n recovery safely resumes `pending`/`admitted` read/safe-boundary assignments and forces explicit terminal outcome recording (`reconciling` → `completed`/`failed`/`cancelled`) so zero delegated assignments vanish silently.

---

#### `OPT-09` — Orion: Incident lifecycle management
- **Original Priority**: P2 (Capability Expansion) · **Owner**: Orion; **Engineering**: Optimus
- **Recommended Priority**: **P1** *(Elevated from P2 — foundational prerequisite for `OPT-10` and `OPT-16`)*
- **Current Implementation Status**: **Partially Implemented**
  - `IncidentJournal` ([damage_control.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/damage_control.py), [incident_journal.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/incident_journal.py), [incident_journal.py (router)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/incident_journal.py)) captures incidents, groups fingerprints, and stores a boolean `reviewed_at` + text `assessment`. It lacks lifecycle states, accountable owner assignment, remediation delegation links, resolution evidence, verification status, and unreviewed-SLA enforcement.
- **Architectural Dependencies**: `OPT-01`, `OPT-08` (for transforming incidents into tracked remediation assignments).
- **Estimated Complexity**: **Medium**
- **Implementation Risks**: `incidents.sqlite3` is a separate SQLite journal so Damage Control survives primary DB outages—schema migrations on `incidents.sqlite3` must be strictly additive (`ALTER TABLE` / auxiliary lifecycle table) while linking cleanly by ID to `DelegatedAssignment` in the main DB.
- **Affected Components**: [damage_control.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/damage_control.py), [incident_journal.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/incident_journal.py), [incident_journal.py (router)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/incident_journal.py), [damage_control.py (skills)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/damage_control.py), [system_ops.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/system_ops.py).
- **Acceptance Criteria**:
  1. Every incident fingerprint tracks `severity` (`critical`, `error`, `warning`, `test`), `owner_agent` (`orion`, `optimus`, `scourge`, `owner`), `investigation_status` (`new`, `triaged`, `investigating`, `remediation_assigned`, `awaiting_owner`, `resolved`, `dismissed`), `remediation_assignment_id` (`OPT-08`), `resolution_evidence` (commit SHA, test receipt, or host op ID), and `verification_status` (`unverified`, `verified`, `regressed`), with full audit history.
  2. Orion can transform any significant incident into a tracked `OPT-08` remediation assignment (e.g., to Optimus or Scourge) and independently verify closure before marking `verified` (re-occurrences of the same fingerprint after `resolved`/`verified` automatically transition to `regressed`).
  3. n8n-driven SLA check prevents significant (`critical`/`error`) incidents from remaining `new`/unreviewed past a configurable window by auto-assigning triage to Orion and escalating overdue items.

---

### Wave 3 — P1 Autonomous Remediation, Protocols & Domain Modules

#### `OPT-10` — Optimus nightly error remediation — auto-fix & push to Mark VI `main`
- **Original Priority**: Unclassified · **Owner**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Not Implemented**
- **Architectural Dependencies**: `OPT-01` (role boundaries), `OPT-04` (reliable Optimus GitHub dev/deploy), `OPT-05` (Spark automatic post-deploy validation & rollback), `OPT-09` (Orion incident lifecycle).
- **Estimated Complexity**: **Very High**
- **Implementation Risks**: Autonomous commits to `main` are high-risk if unconstrained. Must enforce: (1) strict path denylist (never autonomously modify `middleware/auth.py`, `deploy_production.py`, `orion_spark`, budget caps, or secrets/workflows); (2) mandatory passing pytest suite inside an isolated Forge Cell before push; (3) per-night budget/commit cap (e.g., max 1–3 verified fixes per nightly run); (4) Spark quarantine integration so a rolled-back commit is never re-pushed.
- **Affected Components**: `app/services/remediation.py` (new orchestration service), `app/routers/trigger.py` / dedicated n8n nightly endpoint, [incident_journal.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/incident_journal.py), [cloud_projects.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_projects.py), [cloud_github.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/cloud_github.py), [automations/templates.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/automations/templates.py).
- **Acceptance Criteria**:
  1. Nightly n8n job invokes bounded remediation sweep over unreviewed/open `IncidentJournal` error fingerprints.
  2. Deterministic + Orion/Optimus triage classifies each incident into: (a) **owner-actionable external issue** (depleted provider credits, revoked OAuth/API keys, upstream downtime → transitions incident to `awaiting_owner` and sends one concise notification; zero code changes), (b) **autonomously code-solvable defect**, or (c) **architectural/protected-path issue** (escalated with diagnosis, not auto-pushed).
  3. For autonomously solvable defects, Optimus reproduces the bug with a regression test in an isolated Forge Cell, implements the minimal fix, passes the test suite, pushes to Mark VI `main` (triggering CI/CD + Spark validation), attaches commit SHA + test evidence to `OPT-09`, and suppresses passive error spam unless owner action or rollback intervention is required.

---

#### `OPT-11` — Mark VI: Re-implement protocols dropped in the Igor rewrite
- **Original Priority**: Unclassified · **Owner**: Optimus / Orion / Speda
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - Verified pre-rewrite inventory from `final/packages/igor`: `House Party`, `Damage Control`, and `System Ops` are already implemented natively. **5 protocols were dropped in the backend** (`Lockdown`, `Lifeboat`, `Octavius`, `Skyfall`, `Doormat`)—accounting for 23 of the 42 pending routes and 5 of the 6 pending skills in [capabilities.json](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/docs/integration/capabilities.json)—while their complete client UIs remain mounted in `heartbreaker`, `striker`, and `speda-go`.
- **Architectural Dependencies**: `OPT-01` (protocol skill restrictions: `Lockdown`/`Skyfall` owner+passphrase/countdown gated; `Lifeboat`/`Doormat` Orion-only; `Octavius` owner/admin + Orion).
- **Estimated Complexity**: **High**
- **Implementation Risks**:
  - `Octavius` backup/restore in `final` assumed SQLite-only `speda.db`; in `renovated`, it must back up and integrity-verify SQLite *or* PostgreSQL (`pg_dump`), `$SPEDA_DATA_DIR/configuration.json` (encrypted/authenticated), and `damage-control/incidents.sqlite3`, while keeping restore as an independent host job (`orion_host_ops.py`) that cannot kill itself mid-restore.
  - `Lockdown` must never lock out SSH or leave UFW rules stranded without ungated `standDown`.
- **Affected Components**: `app/services/{lockdown,lifeboat,octavius,skyfall,doormat}.py`, `app/routers/{lockdown,lifeboat,octavius,skyfall,doormat}.py` (or mounted under original client paths `/agents/lockdown`, `/host/lifeboat*`, `/admin/octavius*`, `/protocols/skyfall/*`, `/host/doormat*`), `app/skills/{lockdown,lifeboat,octavius,skyfall,doormat}.py`, [orion_host_ops.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/scripts/orion_host_ops.py), [ProtocolsTab.tsx](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/components/ProtocolsTab.tsx), [ProtocolsTab.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/settings/ProtocolsTab.kt).
- **Acceptance Criteria**:
  1. Formal protocol disposition table approved by owner (`Lockdown`, `Lifeboat`, `Octavius`, `Skyfall`, plus `Doormat` keep-or-defer decision).
  2. Each retained protocol is implemented natively with pre-effect receipts, host-brokered execution (no raw container SSH/subprocess hacks), passphrase/countdown owner gates (`Lockdown`, `Skyfall`), and real state reconciliation (reporting actual UFW rules, disk/inode/RAM pressure, verified Drive backup age/restore status).
  3. Existing `Settings → Protocols` tabs in `heartbreaker`, `striker`, and `speda-go` operate end-to-end without regressions.

---

#### `OPT-12` — Atomix Wear: Medication adherence module
- **Original Priority**: P1 (Intelligence & Operational Reliability) · **Owner**: Atomix; **Engineering**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Not Implemented**
  - Reusable foundations exist: `Device` table (`android`/`wear` FCM tokens in [academic.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/academic.py#L171-L179)), [fcm.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/fcm.py), and Telegram-only [reminders.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/reminders.py). No medication schedule, dose log, missed-dose detector, or phone/watch medication notification exists.
- **Architectural Dependencies**: `OPT-01` (Atomix/owner domain permissions), `OPT-07` (`speda-go` Android notification/background handling).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Timezone/DST transitions causing duplicate or skipped dose prompts; bidirectional phone/watch offline confirmation races (should reuse `academic.py`'s proven `recorded_at` idempotent sync pattern so taking a dose on the watch immediately dismisses the persistent phone notification and vice versa).
- **Affected Components**: `app/models/medication.py`, `app/schemas/medication.py`, `app/services/medication.py`, `app/routers/medication.py`, `app/skills/medication.py` (Atomix + automatic `context_data` summary), [fcm.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/fcm.py), [SpedaMessagingService.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/push/SpedaMessagingService.kt), `packages/speda-go/.../ui/settings/HealthTab.kt` (or dedicated Medication UI + Heartbreaker parity).
- **Acceptance Criteria**:
  1. Persistent SQL tables and REST/skill interfaces manage medication schedules (name, dosage, instructions, daily/weekday/interval times, grace window, repeat reminder cadence, active state) and immutable/versioned dose occurrences (`pending`, `reminded`, `taken`, `skipped`, `missed` with timestamp and source device).
  2. n8n-driven deterministic tick endpoint (zero LLM calls per tick, matching `/academic/ask-pending`) triggers persistent, ongoing phone (`speda-go`) and smartwatch (`platform="wear"` FCM + sync endpoints) notifications with one-tap `Taken` / `Snooze` / `Skip` actions, and transitions unanswered doses past their grace window to `missed`.
  3. Atomix queries live adherence rates, today's pending/taken doses, and missed-dose history directly from the database (`context_data` + skill) with zero reliance on chat history.

---

#### `OPT-13` — Ultron: Academic awareness and catch-up planning
- **Original Priority**: P1 (Intelligence & Operational Reliability) · **Owner**: Ultron; **Engineering**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - [academic.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/academic.py) tracks weekly `CourseSlot`s and `AttendanceEntry` (`attended`/`absent`/`cancelled`) with 70% absence math, and [course_memory.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/course_memory.py) reads/edits markdown sections in Iacon. However, absences are not linked to missed syllabus topics/materials, exam results and academic obligations lack structured tracking, and Ultron has no gap-analysis or catch-up study planner.
- **Architectural Dependencies**: `OPT-01` (restricting `record_attendance`/`save_schedule` to Ultron/SPEDA), `OPT-02` (Iacon/Hisar retrieval for course notes and lecture materials).
- **Estimated Complexity**: **Medium**
- **Implementation Risks**: Avoiding dual-authority drift with Google Calendar (per `ultron.md`, Google Calendar remains authoritative for scheduled commitment times, while structured academic tables/Iacon records own course progress, syllabus topics, lecture material citations, exam scores, and missed-topic state).
- **Affected Components**: [academic.py (models)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/models/academic.py), [academic.py (schemas)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/schemas/academic.py), [academic.py (service)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/academic.py), [academic.py (router)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/routers/academic.py), [course_memory.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/course_memory.py), `app/skills/academic_planning.py` (new Ultron skill).
- **Acceptance Criteria**:
  1. Persistent academic state tracks per-course syllabus units/weekly topics, linked Hisar/Iacon lecture materials, exam/assignment obligations & recorded scores, and topic mastery status (`covered`, `missed`, `needs_review`, `caught_up`).
  2. Recording an `absent` `AttendanceEntry` (via Ultron Wear or chat) automatically flags that lecture date/week's topic as `missed` (or `unmapped_absence` if syllabus week topic is not yet entered, prompting Ultron to resolve it).
  3. Ultron's catch-up planning capability deterministically aggregates missed lectures, unreviewed materials, weak exam/quiz topics, absence-budget risk, and upcoming assessment deadlines to produce a prioritized, calendar-aware recovery study plan and tracks topic completion as the owner catches up.

---

#### `OPT-14` — Friday's news tracking: persistent watchlist + headline-only digest on Telegram
- **Original Priority**: Unclassified · **Owner**: Friday; **Engineering**: Optimus
- **Recommended Priority**: **P1**
- **Current Implementation Status**: **Partially Implemented**
  - `NewsWatch` SQL table + RSS `poll_all()` ([collector.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/news/collector.py), [news.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/news.py)) do basic single-substring matching and fire full-text `news_flash` pushes. Watch topics are not stored in canonical **Iacon** records (so rich topic context like *"Bursa high-speed rail"* is absent from Iacon memory), and Telegram delivery dumps full text rather than an interactive headline-only digest.
- **Architectural Dependencies**: `OPT-01` (scoping `news_watch` mutations to Friday/SPEDA), `OPT-02` (Iacon projection & semantic/multi-term matching).
- **Estimated Complexity**: **Medium**
- **Implementation Risks**: Respecting Iacon's single-canonical-writer invariant (`Catalogue` in `iacon_catalogue.py` must own the canonical watchlist records/states, with `NewsWatch` projected/synced from Iacon rather than acting as an unlinked shadow store); binding Telegram inline-button callbacks strictly to owner + chat + link version (`TelegramGateway`).
- **Affected Components**: [news.py (skills)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/skills/news.py), [collector.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/news/collector.py), [escalate.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/news/escalate.py), [news_watch.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/models/news_watch.py), [iacon_catalogue.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/iacon_catalogue.py), [telegram_gateway.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/telegram_gateway.py), [delivery.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/delivery.py).
- **Acceptance Criteria**:
  1. Standing news-tracking topics asked of Friday persist as canonical Iacon records (with topic title, query terms/aliases, owner context, and active/retired revision history) visible across all future Friday sessions and synced with the Tier-1/Tier-2 news matcher (supporting multi-term/phrase and bilingual topic matching such as *"Bursa high-speed rail"* / *"Bursa hızlı tren"*).
  2. Scheduled/watch digests on Telegram deliver a **compact numbered headline-only card** (outlet + 1-line headline + corroboration badge, zero prose wall) with owner-bound inline selection buttons (and natural-language reply support, e.g., `"expand 2 and 4"`).
  3. Selecting a headline triggers on-demand article extraction/synthesis (`read_article` / stored summary) and delivers the expanded brief **only** for the chosen items.

---

### Wave 4 — P2 Client Polish, CITADEL Visibility & Phony Voice

#### `OPT-15` — Prettier tool-call step labels in the client UI
- **Original Priority**: Unclassified · **Owner**: Optimus
- **Recommended Priority**: **P2** *(Low-risk UI polish; zero backend blockers, can also run opportunistically)*
- **Current Implementation Status**: **Partially Implemented**
  - Commit `555f96f` added basic `mcp_` and `_<10-hex>` stripping in [toolName.ts](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/lib/toolName.ts) and [ToolStatus.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/domain/ToolStatus.kt), but it leaves the `<server>_` prefix intact and lowercase (rendering `mcp_google_tasks_tasks_list_lists_0a2cf2f17a` as `"google tasks list lists"` instead of `"List Task Lists"` / `"Search Task Lists"`), does not apply clean verb-first Title Case on step cards, and **completely missed `packages/striker`** ([Message.tsx](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/striker/src/renderer/src/components/Message.tsx#L78)).
- **Architectural Dependencies**: None.
- **Estimated Complexity**: **Low**
- **Implementation Risks**: Stripping `<server>_` when server names themselves contain underscores (e.g., `google_tasks`, `google_calendar`, `google_gmail`, `microsoft_outlook`, `brave_search`, `alpha_vantage`, `cve_intelligence`); must match known multi-word server prefixes or pass `original_name`/`display_name` metadata cleanly and keep parity tests in JS + Kotlin.
- **Affected Components**: [toolName.ts](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/lib/toolName.ts), [Message.tsx (heartbreaker)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/components/Message.tsx), `packages/striker/src/renderer/src/lib/toolName.ts`, [Message.tsx (striker)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/striker/src/renderer/src/components/Message.tsx), [SubagentDetailView.tsx (striker)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/striker/src/renderer/src/components/SubagentDetailView.tsx), [ToolStatus.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/domain/ToolStatus.kt), [ToolFeed.kt](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/chat/ToolFeed.kt).
- **Acceptance Criteria**:
  1. Strips `mcp_<server>_` (including multi-segment server names like `google_tasks_`, `microsoft_outlook_`, `brave_search_`) and `mcp__<server>__`, drops trailing 10-char hex hashes, removes duplicated noun prefixes (`tasks_list_lists` → `List Task Lists`, `tasks_create` → `Create Task`), and converts `snake_case` to clean Title Case.
  2. Applied consistently across live step cards, collapsed tool disclosures, subagent detail feeds, and status pills in **all three clients** (`heartbreaker`, `striker`, `speda-go`), verified by shared fixture parity tests.

---

#### `OPT-16` — CITADEL: Agent operational dashboard
- **Original Priority**: P2 (Capability Expansion) · **Owner**: Optimus
- **Recommended Priority**: **P2**
- **Current Implementation Status**: **Partially Implemented (Fragmented Telemetry Only)**
  - `SystemsBoard.tsx` / `SystemsBoardScreen.kt` display model routing tiles, `/health` RTT sparkline, MCP tool counts, and memory file folders, while `/rooms-ui` shows raw rooms. Neither provides centralized operational visibility over agent health, active assignments, unresolved incidents, tool failures, and memory performance.
- **Architectural Dependencies**: `OPT-03` (memory performance & freshness metrics), `OPT-05` (Spark LKG/deployment health), `OPT-08` (active delegated assignments), `OPT-09` (incident lifecycle states).
- **Estimated Complexity**: **High**
- **Implementation Risks**: Avoiding expensive live polling queries against SQLite/PostgreSQL; dashboard aggregation endpoint must be strictly read-only, bounded (<100 ms), authenticated (`X-API-Key`), and free of decorative/invented metrics.
- **Affected Components**: `app/services/citadel.py` & `app/routers/citadel.py` (authenticated operational snapshot + reconciliation actions), [SystemsBoard.tsx (heartbreaker)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/heartbreaker/src/renderer/src/components/SystemsBoard.tsx), [SystemsBoard.tsx (striker)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/striker/src/renderer/src/components/SystemsBoard.tsx), [SystemsBoardScreen.kt (speda-go)](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/ui/systems/SystemsBoardScreen.kt) (and/or authenticated `/citadel` web console).
- **Acceptance Criteria**:
  1. Centralized CITADEL backend aggregation & client interface displays 5 live, factual operational panels: (a) **Agent & Deployment Health** (per-persona provider/model readiness, budget utilization, Spark LKG/quarantine status, n8n/sidecar reachability); (b) **Active Assignments** (`OPT-08` inter-agent delegations, active Coordinator runs, Forge Cells, Legion workers); (c) **Unresolved Incidents** (`OPT-09` severity, owner, remediation status, overdue count); (d) **Tool Failures & Held Receipts** (recent failed tools by server/skill + `unknown`/`reconciling` receipts/deliveries); (e) **Iacon Memory Performance** (prepare/lookup p50/p95 latency, timeout/omission rate, semantic index coverage/freshness, Orion queue depth).
  2. Provides direct owner actions (triage/assign incident, inspect/cancel stalled assignment, reconcile held run/delivery, trigger non-paid index check) rather than decorative charts.

---

#### `OPT-17` — Phony: Proactive agent voice delivery
- **Original Priority**: P2 (Capability Expansion) · **Owner**: Optimus
- **Recommended Priority**: **P2**
- **Current Implementation Status**: **Not Implemented**
  - Reusable components exist: budgeted TTS MP3 generation in [voice.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/voice.py), transactional outbox in [delivery.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/delivery.py), repeat-ask state machine in [reminders.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/reminders.py), and FCM push in [fcm.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/fcm.py). Zero `Phony` integration code exists in the repo.
- **Architectural Dependencies**: `OPT-01` (strict runtime authorization of which personas may place voice calls and at what urgency level), plus owner confirmation of Phony's client/API contract.
- **Estimated Complexity**: **High**
- **Implementation Risks**: Unbounded repeat-calling or paid TTS re-synthesis on retries (audio must be synthesized once under global budget admission and reused across repeat call attempts by `call_id`!); respecting quiet hours for non-critical urgency levels; reconciling unknown call-delivery outcomes without blind spam.
- **Affected Components**: `app/models/phony.py`, `app/schemas/phony.py`, `app/services/phony.py`, `app/routers/phony.py`, `app/skills/phony.py`, [voice.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/voice.py), [delivery.py](file:///c:/Users/ahmet/OneDrive/Belgeler/ChatGPT/revamped%20mark%20VI/renovated/app/services/delivery.py), plus Phony webhook/FCM bridge (and `speda-go` CallStyle/incoming-call receiver if Phony is hosted on Android).
- **Acceptance Criteria**:
  1. Authorized agents can initiate proactive voice calls via a pre-effect-receipted `phony` capability that synthesizes persona-voiced audio once (`Voice.speak`) and dispatches a simulated incoming call through Phony with caller persona identity, spoken transcript fallback, and urgency level (`routine`, `important`, `critical`).
  2. Tracks durable call lifecycle (`queued`, `ringing`, `answered`, `acknowledged`, `declined`, `missed`, `gave_up`, `unknown`) via authenticated Phony callbacks/webhooks.
  3. Supports configurable n8n-driven repeat call schedules (`every_minutes`, `max_attempts`) per urgency tier until acknowledged or explicitly dismissed, honoring quiet hours for non-`critical` calls and owner configuration toggles.

---

