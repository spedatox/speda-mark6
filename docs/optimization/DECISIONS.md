# Mark VI Optimization Campaign — Architectural Decision Records

Owner decisions that bind every assignment in [ROADMAP.md](ROADMAP.md). An ADR changes only by a new owner decision recorded here.

| ADR | Title | Status | Date |
|:--|:--|:--|:--|
| ADR-001 | Benchmark before and after the Iacon retrieval repair | Accepted | 2026-12-02 |
| ADR-002 | Executive coordination, least-privilege boundaries, default-deny, resource & target scope, and delegation provenance | Accepted (Final — OPT-01 Rev 3) | 2026-12-03 |
| ADR-003 | Orion's 2026-11-29 incident report gates OPT-02 implementation | Accepted | 2026-12-02 |
| ADR-004 | Retain all five legacy Igor protocols pending an inventory | Accepted | 2026-12-02 |
| ADR-005 | External applications and CITADEL boundaries | Accepted | 2026-12-02 |
| ADR-006 | Guardrails for Optimus autonomous remediation | Accepted | 2026-12-02 |
| ADR-007 | Campaign documentation, status tracking and HEAD currency | Accepted | 2026-12-02 |
| ADR-008 | Configurable shared notification limits, duplicate suppression and separate medication/critical channels | Accepted (Final) | 2026-12-03 |
| ADR-009 | Indirect memory exposure boundary and domain-aware Iacon follow-up | Accepted | 2026-12-03 |
| ADR-010 | Igor protocol disposition (OPT-11 scope) | Accepted | 2026-12-09 |

---

## ADR-001 — Benchmark before and after the Iacon retrieval repair

**Context.** OPT-02 repairs four verified retrieval defects. Without a pre-repair measurement the improvement cannot be quantified.

**Decision.** OPT-03 is split. OPT-03a builds the deterministic, provider-free harness and records a frozen baseline against the unmodified retrieval code before any OPT-02 change. OPT-03b re-runs the same harness after OPT-02, reports deltas against the baseline and adds the CI gate.

**Consequences.** OPT-02 cannot start until the OPT-03a baseline report is committed under `docs/optimization/reports/`. Metric definitions and the original case set are frozen at OPT-03a.

## ADR-002 — Executive coordination, least-privilege boundaries, default-deny, resource & target scope, and delegation provenance

**Context.** Prior to OPT-01, Tier-1 skills without `restricted_to`, all built-in MCP/vendor servers except `filesystem`, and Tier-3 adapters in unbound contexts were exposed across personas. Remote MCP servers with dynamic catalogues could introduce new privileged operations after approval, `hisar` granted vault-wide reads across unrelated personal folders, `security_analysis` lacked owner-approved target scoping, and authorization incident recording depended on Damage Control / Telegram configuration.

**Decision (final owner approval, 2026-12-03).**
1. **Executive coordination without specialist over-privilege.** SPEDA remains the executive coordinator and personal assistant of Mark VI with full cross-persona and worker delegation authority (`collaborate`, Legion `Task`, Forge `project_delegate`), **without** holding specialist execution privileges (`system_ops`, `start_github_project`, `github` MCP, `security_analysis`, 12 OSINT tools, `cve_intelligence`, `playwright` MCP, `solus_accounting`, `alpha_vantage`, `read/update_course_memory`, `ask/record_attendance`, `save_schedule`, `news_watch` writes, `generate_daily_training_program`).
2. **Delegation provenance and non-bypass.** Every delegated execution (`collaborate`, Legion `Task`, Forge `project_delegate`) preserves originating identity (`originating_agent_id` / `owner_agent`) and executing identity (`agent_id` / `worker_role` / `runtime_role`), executes strictly within the callee's or worker's narrowed `AuthorityGrant`, shares the root `CoordinationRun` budget/deadline and `MemoryBudget`, and carries `triggered_by="agent"` so direct owner-trigger and owner-approval gates cannot be bypassed.
3. **Strict default-deny — including dynamically changing remote MCP catalogues.**
   - Every capability, multiplexed action, and built-in/policy MCP operation is default-deny unless explicitly enumerated in `app/profiles/permissions.py` (`AuthorityGrant.mcp` contains **only** explicit `frozenset[str]` operation sets — zero server-wide wildcards).
   - For all MCP connections (`policy`, `owner_custom`, and `operator_config`), `CapabilityRegistry` pins the admitted `{tool_name: schema_fingerprint}` baseline at registration. Any newly introduced tool or schema-mutated operation appearing during remote `refresh_tools()` catalogue updates is **quarantined and denied by default** until explicitly approved in policy or re-admitted by the owner. Server `readOnlyHint` annotations are never trusted as authority.
4. **Least-privilege data & resource-level Hisar boundaries.**
   - `health_data` & `on_duty_pharmacies` → `{speda, atomix}`; `solus_accounting` & `alpha_vantage` → `{sentinel}`; Gmail/Outlook reads → `{speda, ultron, sentinel}`; Gmail/Outlook writes & `contacts_search` → `{speda}`; Drive reads → `{speda, ultron, optimus, sentinel}`; `check_attendance`/`read_schedule` → `{speda, ultron}`; academic mutations → `{ultron}`; `reminders` → `A` (`list`, `history`, `ask`, `answer`) for `{speda, ultron, atomix, orion}`, `R` (`list`, `history`) for `{sentinel}`, denied (`–`) for `{optimus, friday, scourge}`.
   - **Hisar resource-level path scoping**: Existing server-side `/Speda` and `/Forge` write (`deposit`) confinement and non-overwrite/no-delete guarantees are preserved, and runtime path-prefix scoping restricts `list`/`read`/`deposit` per persona (`optimus`: `/Forge`, `/Speda`, `/Projects`; `sentinel`: read-only `/Speda/Finance`, `/Documents/Finance`; `ultron`: `/Speda`, `/Projects`, `/Documents/Academic`, `/Documents/Courses`; `friday`: `/Speda`, `/Documents/Research`; `speda` & `orion`: `/Speda`, `/Forge`, `/Documents`, `/Projects` excluding `/Media` and `/Desktop`; `atomix` & `scourge`: denied). Ancestor directory listings (`/` or `/Documents`) filter entries to authorized prefixes only; remaining transport/folder-organization limitations are documented explicitly.
5. **Explicit owner-authorized scope for active security assessments.** Persona authorization (`scourge`) alone never authorizes assessing an external target. Active security assessments (`security_analysis` / `ShannonAdapter`) additionally require an owner-originated interactive run naming the target **and** a match against the explicit owner-configured `security_authorized_targets` allowlist (default empty = deny all).
6. **Independent, side-effect-free incident auditing & pre-effect receipts.** Authorization validation runs strictly before `ToolExecutionReceipt(status="started")` creation. `IncidentJournal` (`incidents.sqlite3`) is initialized unconditionally at backend startup — completely independent of `damage_control_enabled`, paid LLM incident analysis, and Telegram configuration — and records every rejected attempt with `status="recorded"` (zero paid LLM calls, zero outbound Telegram/FCM side effects).
7. **Inspectability & continuity.** `GET /admin/evals/behavior-config` (`version: 4`) exposes the effective matrix, policy revision, resource/target rules, and notification configuration. Single denials return structured `is_error: true` tool results (ending the turn on the 4th denial).

**Consequences.** Persona identity strings remain exclusively in `app/profiles/` (CLAUDE.md Rule 10). Authority only narrows mid-run, never widens.

## ADR-003 — Orion's 2026-11-29 incident report gates OPT-02

**Decision.** Preliminary OPT-02 planning may use the source-verified findings. OPT-02 implementation starts only after the owner supplies Orion's 2026-11-29 incident report and its findings are reconciled with the specification.

## ADR-004 — Retain all five legacy Igor protocols pending an inventory

**Decision.** `Lockdown`, `Lifeboat`, `Octavius`, `Skyfall` and `Doormat` stay in the backlog. Before OPT-11 is specified, a protocol inventory documents for each: original purpose, current relevance, implementation requirements and operational risks. Final scope is an owner decision taken separately.

## ADR-005 — External applications and CITADEL boundaries

**Decision.**
1. ~~Phony is an existing standalone application. It is not recreated inside Mark VI; OPT-17 integrates with it.~~ Superseded by the owner on 24 December 2026: agent calls are built into SPEDA Go using Phony's (GPL-3.0) Telecom approach. See `docs/architecture/device/BRIDGE_DESIGN.md` §15.
2. Before OPT-12 (Atomix Wear) or OPT-17 (Phony) is specified, existing companion-application boundaries are investigated. Existing APIs (`/devices/register`, `/academic/*`), FCM/Telegram delivery infrastructure (`fcm.py`, `delivery.py`, `reminders.py`) and client capabilities are reused.
3. CITADEL (OPT-16) extends existing operational interfaces (`SystemsBoard` in Heartbreaker/Striker, `SystemsBoardScreen` in SPEDA Go, `/rooms-ui`, Iacon Hall of Records). No new standalone application is introduced without a separate owner decision.

## ADR-006 — Guardrails for Optimus autonomous remediation

**Decision.** OPT-10 remediation operates only within: explicitly authorized repository policies; a protected-path denylist (authentication, deployment, rollback, budget, secrets and workflow files at minimum); bounded per-run budgets and commit counts; mandatory verification gates (isolated Forge Cell test pass before push, CI pass after push); independent Spark rollback (OPT-05) that does not depend on Mark VI's runtime; and incident auditing through the OPT-09 lifecycle. A quarantined revision is never re-pushed.

## ADR-007 — Campaign documentation, status tracking and HEAD currency

**Decision.**
1. Roadmap, specifications, decisions, implementation reports and review results are persisted under `docs/optimization/` (`ROADMAP.md`, `DECISIONS.md`, `specs/`, `reports/`, `reviews/`).
2. The status ledger in ROADMAP.md §0.3 is updated at every transition.
3. Before each specification, the reviewer re-verifies that the audited `HEAD` is current with `origin/main`, and records the commit in the specification header.
4. The architect/reviewer does not modify application source, commit or deploy without explicit owner authorization.

## ADR-008 — Configurable shared notification limits, duplicate suppression and separate medication/critical channels

**Context.** Agent-invoked notification skills (`send_push_notification`, `send_telegram_message`, `send_telegram_file`) previously lacked unified rate limits, cross-call duplicate suppression, and urgency controls, while deterministic reminders and critical infrastructure alerts must never be starved by routine agent chatter.

**Decision.**
1. **Configurable defaults (`Settings` / owner configuration UI, not hardcoded constants).** Notification thresholds are exposed as validated `Settings` fields (`notification_max_per_run=2`, `notification_max_per_agent_window=3`, `notification_max_normal_window=5`, `notification_max_high_window=3`, `notification_window_seconds=900`, `notification_dedupe_seconds=300`, `notification_quiet_start_hour=22`, `notification_quiet_end_hour=9`).
2. **Agent-skill governance (`NotificationGate`).** Applies to `send_push_notification`, `send_telegram_message`, and `send_telegram_file`: content-hash duplicate suppression (same-run + configurable rolling window unless user-triggered `high`), configurable rate caps, quiet-hours `low` FCM suppression, Telegram `disable_notification=True` for `low`, and `normal` FCM ceiling on `optimus`.
3. **Separate dedicated channels preserved.** Deterministic scheduled reminder/attendance/medication ticks (`/reminders/tick`, `/academic/ask-pending`, and upcoming `OPT-12` Atomix Wear medication adherence) and critical infrastructure/security alerts (`DamageControl` security watchdog, `Deliveries.security_fallback`, and upcoming `OPT-05` Spark rollback notifications) operate on **separate, non-competing delivery paths** outside the model-tool `NotificationGate` quota, each retaining its own deterministic idempotency key (`dedupe_key` / `cycle_id` / `dose_id` / `incident_id`) and bounded retry/ask limits (`every_minutes`, `max_asks`).

## ADR-009 — Indirect memory exposure boundary and domain-aware Iacon follow-up

**Context.** In Mark VI's single-owner architecture, `memory_lookup`, `search_history`, and foreground `MemoryRuntime.prepare()` packets remain shared across personas so agents preserve conversational continuity (whereas Hall of Records library documents already enforce `access_policy.allowed_agents`). Consequently, health, financial, or personal facts captured in canonical Iacon units or historical transcripts may still be surfaced indirectly to non-specialist personas through shared memory or history retrieval.

**Decision.**
1. **Do not expand OPT-01 into an Iacon rewrite.** `memory_lookup` and `search_history` remain in the shared baseline in OPT-01, and this residual indirect-exposure boundary is documented explicitly in OPT-01.
2. **Tracked Iacon follow-up requirement.** Domain-aware / sensitivity-scoped memory and episodic-history access (ensuring sensitive health, financial, or private domain records are scoped or redacted according to the requesting persona's domain during `prepare()` and `lookup()`/`search_archive()`) is recorded as a formal architectural requirement to evaluate and address within the Iacon optimization workstream (`OPT-02` / `OPT-03` or dedicated follow-up decision).

## ADR-010 — Igor protocol disposition (OPT-11 scope)

**Decision.** The ADR-004 inventory is [docs/PROTOCOLS.md](../PROTOCOLS.md). `Octavius` (backup, status, list), the read-only `Lifeboat` watch and `Doormat` (a domain move is planned) are re-implemented now. Production PostgreSQL had no backup since the 2026-11-08 cutover. Octavius restore, the unattended Lifeboat Tier 1 bail and `Lockdown` remain in OPT-11 as host-broker work. `Skyfall` (never configured) is not re-implemented until there is a use.
