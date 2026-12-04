# OPT-01 — Runtime Enforcement of Agent Role Boundaries (Rev 3 — Final Approved)

| Field | Value |
|:--|:--|
| Assignment | OPT-01 — Mark VI: Runtime enforcement of agent role boundaries |
| Revision | Rev 3 — Final Approved Specification (incorporating all owner corrections of 2026-12-03) |
| Priority | P0 (original P0, recommended P0) |
| Status | `APPROVED_FOR_IMPLEMENTATION` |
| Audited commit | `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` (= `origin/main`, re-verified 2026-12-03) |
| Implementer | Gemini Neon |
| Reviewer | Campaign architect (Phase 4 independent verification) |
| Governing decisions | [ADR-002](../DECISIONS.md#adr-002--executive-coordination-least-privilege-boundaries-default-deny-resource--target-scope-and-delegation-provenance), [ADR-007](../DECISIONS.md#adr-007--campaign-documentation-status-tracking-and-head-currency), [ADR-008](../DECISIONS.md#adr-008--configurable-shared-notification-limits-duplicate-suppression-and-separate-medicationcritical-channels), [ADR-009](../DECISIONS.md#adr-009--indirect-memory-exposure-boundary-and-domain-aware-iacon-follow-up) |

> [!IMPORTANT]
> **Approved for Implementation**: This specification and its permission matrix (§4) and binding decisions (`D-1` through `D-12`, §9.2) are approved by the owner for implementation by Gemini Neon. Gemini Neon must implement this specification without redesigning the architecture or modifying files outside §8.1.

---

## 1. Assignment identification

**Objective.** Enforce agent role boundaries, least-privilege data and vault-resource access, default-deny capability and remote-MCP-catalogue admission, active security target authorization, delegation provenance, configurable shared notification limits, and unconditional local incident auditing at runtime rather than relying on prompt instructions.

**Scope summary.**
1. **Single declarative, default-deny authority policy** in `app/profiles/permissions.py` governing all 73 Tier-1 skills, Tier-0 `Task`, all 17 Tier-2 built-in/vendor MCP & REST servers (per-operation explicit allowlists, zero server-wide wildcards), both Tier-3 OSS adapters, action-level rules for all 7 multiplexed tools, resource-prefix rules for `hisar`, target-scope rules for `security_analysis`, and delegation worker roles. Newly registered, unclassified, dynamically added, or unknown capabilities, operations, actions, and targets are **denied by default**.
2. **SPEDA executive boundary**: Preserve SPEDA's executive coordination, personal-assistant execution, and cross-team delegation authority (`collaborate`, Legion `Task`, Forge `project_delegate`) **without** granting specialist execution privileges (`system_ops`, `start_github_project`, `github` MCP, `security_analysis`, 12 OSINT tools, `cve_intelligence`, `playwright` MCP, `solus_accounting`, `alpha_vantage`, `read/update_course_memory`, `ask/record_attendance`, `save_schedule`, `news_watch` writes, or `generate_daily_training_program`).
3. **Least-privilege data & resource-level Hisar boundaries**: Scope health (`health_data`), financial (`solus_accounting`, `alpha_vantage`), personal mail/contacts/Drive, academic, reminder (`D-4`), and mobility tools strictly to operational need, and enforce per-persona vault path-prefix boundaries on `hisar` while documenting indirect exposure via shared `memory_lookup`/`search_history` for the Iacon assignments (`ADR-009`).
4. **Explicit owner-authorized target scope for active security assessments**: Require both an owner-originated interactive request naming the target and an explicit match in `settings.security_authorized_targets` before `security_analysis` (`ShannonAdapter`) can execute; persona grant (`scourge`) alone never authorizes assessing an external target.
5. **Delegation provenance & non-bypass**: Preserve `originating_agent_id` and executing `agent_id` across `collaborate`, Legion `Task`, and Forge supervision, enforce callee/worker authorization scopes without escalation, share root budgets, and preserve `triggered_by == "user"` and owner-approval gates.
6. **Configurable shared notification governance with separate medication & critical channels**: Enforce configurable rate limits, content-hash duplicate suppression, and 3-tier urgency controls (`NotificationGate`) on agent notification skills while keeping deterministic reminder/attendance/medication ticks and critical infrastructure/watchdog alerts on separate non-competing delivery paths.
7. **Unconditional, side-effect-free incident auditing & pre-effect receipts**: Initialize `IncidentJournal` unconditionally at startup (independent of `damage_control_enabled`, paid LLM analysis, and Telegram settings), reject unauthorized calls before `ToolExecutionReceipt(status="started")` creation, and record `status="recorded"` incidents locally with zero paid LLM calls and zero outbound network side effects.
8. **Runtime inspectability**: Expose the effective matrix, policy revision, resource/target rules, and notification configuration through `GET /admin/evals/behavior-config` (`version: 4`).

**Dependencies.** None. Foundational gate for `OPT-04`, `OPT-08`, `OPT-10`, `OPT-11`, `OPT-12`, `OPT-13`, `OPT-14`, and `OPT-17`.

---

## 2. Current-state investigation

All findings were verified against runtime source at commit `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1`.

### 2.1 Current authorization surfaces

| Mechanism | Location | Verified runtime behavior |
|:--|:--|:--|
| Persona tool set | [registry.py (profiles)](../../../app/profiles/registry.py#L45-L77) | Core tools + per-persona extras + `domain_tool_names(aid)` + unconditional shared set (`tool_search`, `set_budget_mode`, `mcp_browse`, `generate_document`, `send_push_notification`, `text_to_speech`, `speech_to_text`) + `system_info`/`declare_state`. |
| Domain skill grant | [integration.py](../../../app/integration.py#L43-L45) | `domain_tool_names(agent)` grants every domain skill where `restricted_to is None` **or** `agent in restricted_to` (default-allow; 66 of 73 skills have `restricted_to = None`). |
| MCP server grant | [servers.py](../../../app/mcp/servers.py#L214-L219), [oauth.py](../../../app/services/oauth.py#L175) | Every built-in and OAuth-connected vendor server receives `all_agents` (all 8 personas), except `filesystem` → `{speda, optimus, scourge, orion}`. |
| Dynamic MCP refresh | [client.py (mcp)](../../../app/mcp/client.py#L106-L144), [registry.py (core)](../../../app/core/registry.py#L108-L127) | `refresh_tools()` re-lists remote server catalogues every 30s and publishes any newly added tool into `_mcp_tool_map` for subsequent turns. |
| `allowed_tools` filter | [registry.py (core)](../../../app/core/registry.py#L219-L221) | Filters skills and adapters, but any MCP tool passes whenever `_mcp_allowed()` is true (`allowed_tools` never restricts MCP/REST operations). |
| Vault & security target | [hisar.py](../../../app/skills/hisar.py#L120-L244), [shannon.py](../../../app/adapters/shannon.py#L53-L70) | `hisar` confines `deposit` to `/Speda` & `/Forge`, but `list`/`read` allow arbitrary paths (`/Media`, `/Desktop`, `/Documents`) for every caller. `ShannonAdapter` posts arbitrary `target` strings to `shannon_url/analyze` without target allowlisting. |
| Notifications | [notifications.py](../../../app/skills/notifications.py#L62-L97), [telegram.py](../../../app/skills/telegram.py#L16-L41), [delivery.py](../../../app/services/delivery.py#L113-L141) | `send_push_notification` calls `fcm.send_data_message()` directly with no rate limit, no cross-call deduplication, and unconstrained Doze-waking `priority="high"`. |
| Incident journal | [main.py](../../../app/main.py#L20-L31), [orchestrator.py](../../../app/core/orchestrator.py#L740-L746) | When `damage_control_enabled` is `False` (the default in `config.py:204`) or Telegram is unconfigured, `damage_control_journal` is `None` unless `incidents.sqlite3` already exists on disk; `unauthorized_tool` aborts the turn and records no structured role-boundary incident. |

### 2.2 Verified deficiencies (`D1`–`D9`)

- **D1 — Default-allow domain skills & over-shared sensitive data** across 66 unrestricted skills (`health_data`, attendance/schedule, `hisar`, `manage_automations`, `reminders`, `run_command`, `browser_act`/`portal_login`, OSINT, `set_budget_mode`, mobility).
- **D2 — Blanket MCP/vendor grants & unguarded dynamic MCP catalogue updates** (`servers.py:218`, `oauth.py:175`, `client.py:138-142`): all 30 Google/Microsoft REST tools and all built-in MCP servers are open to all 8 personas, and dynamically added remote MCP operations automatically inherit server-level approval.
- **D3 — Tier-3 adapters lack authorization & active-target gates** (`ShannonAdapter` lacks `read_only = False`, persona restriction, and owner-authorized target validation).
- **D4 — Legacy `/chat` & `WS /ws` (`ChatTurns.start`) leave `allowed_tools = None`**, exposing unrestricted skills and both OSS adapters.
- **D5 — Multiplexed tools (`hisar`, `manage_automations`, `reminders`, `news_watch`, `onyx`, `legion_control`, `system_ops`) lack action-level enforcement**, and `hisar` lacks per-persona vault path-prefix enforcement.
- **D6 — Missing `originating_agent_id` provenance & pre-dispatch Forge role validation** across delegation paths.
- **D7 — Missing configurable notification rate-limiting, deduplication, and urgency enforcement** on agent-invoked notification skills.
- **D8 — Conditional `IncidentJournal` initialization & turn-killing denials** when `damage_control_enabled` or Telegram is off.

### 2.3 Root cause

Pre-renovation Igor broadened `tool_allowlist = None` across personas; the renovation retained `restricted_to is None ⇒ allow` for skills and `all_agents` for MCP/OAuth servers without introducing a centralized default-deny authority policy, MCP operation baseline, vault path policy, or target scope gate.

---

## 3. Proposed architecture

### 3.1 Architecture overview: strict default-deny policy, generic enforcement

```mermaid
flowchart LR
    P["app/profiles/permissions.py (Frozen Default-Deny POLICY)"] --> PR["ProfileRegistry: Persona.tools, worker_roles, authority"]
    P --> MS["MCP/OAuth registration: explicit tool sets + catalog baseline"]
    PR --> RS["run.profiles snapshot (pinned at admission)"]
    RS --> AC["AgentContext: authority + originating_agent_id"]
    P -->|"resolve(context) fallback (unknown -> EMPTY_GRANT)"| CR
    AC --> CR["CapabilityRegistry: discovery + validate_call + execute"]
    CR -->|"AuthorizationDenied (before receipt)"| D["Orchestrator: is_error tool_result (cap 4/turn)"]
    CR -->|"status='recorded' (always active, local SQLite)"| IJ["IncidentJournal: role_boundary_violation"]
    CR -->|"agent notification skills only"| NG["NotificationGate (configurable Settings defaults)"]
    CR --> BC["BehaviorConfiguration v4: authority_by_agent"]
```

- **Rule 10 compliance**: Persona IDs (`speda`, `ultron`, `optimus`, `friday`, `atomix`, `scourge`, `sentinel`, `orion`) and policy tables live exclusively in `app/profiles/permissions.py`. `app/schemas/authority.py`, `app/core/registry.py`, `app/core/orchestrator.py`, and `app/services/notification_gate.py` contain **zero** persona-name literals.
- **Default-deny everywhere**:
  - Unlisted Tier-1 skill or Tier-3 adapter → **denied**.
  - Unlisted `grant_source == "policy"` MCP server, unlisted MCP operation name (`frozenset[str]` only — **zero server-level wildcards**), or any newly introduced / schema-mutated tool appearing during a remote MCP `refresh_tools()` update → **quarantined & denied**.
  - Unlisted multiplexed tool action, non-string action, or vault path outside `resource_prefixes` → **denied**.
  - Active security target outside `settings.security_authorized_targets` or outside an owner-originated turn naming the target → **denied**.
  - Unrecognized `agent_id` → resolves to `EMPTY_GRANT`.

### 3.2 Dynamic remote MCP catalogue default-deny & quarantine (Correction 2)

Remote HTTP and stdio MCP servers (`MCPClient.refresh_tools()`, `app/mcp/client.py:106-144`) can change their published tool catalogues at runtime or across package updates. `OPT-01` enforces two independent barriers so newly introduced privileged or mutating operations **never** inherit authorization automatically:

1. **Barrier 1 — Explicit Per-Operation Allowlists (`frozenset[str]`) for All Policy Servers (No Wildcards):**
   - `AuthorityGrant.mcp` has type `Mapping[str, frozenset[str]]`. Wildcard `"server_level"` grants are **prohibited**.
   - Every built-in and vendor server in `permissions.py` enumerates the exact approved original tool names per persona (§4.3), separating read operations from write operations (e.g., `notion` read vs. write, `filesystem` read vs. write, `github` vetted operations excluding `delete_repository`, `playwright` vetted navigation/interaction operations excluding `browser_install`/`browser_evaluate`/`browser_file_upload`).
   - An optional operator JSON setting `mcp_approved_tools: str = "{}"` (`{"<server>": {"<agent>": ["<tool>", ...], "read_only": ["<tool>", ...]}}`, validated at startup so `<agent>` cannot exceed `server_agents(server)` unless explicitly added by the operator) allows an operator upgrading a pinned MCP package version to approve a renamed operation explicitly without code changes; **any unapproved operation remains 100% denied**.
   - `MCPClient.read_only_tools` is populated from the explicit read-only tool sets in `permissions.py` (never from untrusted remote `ToolAnnotations(read_only_hint=True)`).
2. **Barrier 2 — Admitted Catalogue Baseline & Dynamic-Addition Quarantine (`_mcp_admitted_catalog`):**
   - When `CapabilityRegistry.register_mcp(client)` runs (at startup, OAuth connect, or explicit owner `ConnectionManager.save` / `reconnect`), the registry records `self._mcp_admitted_catalog[client.server_name] = {t["name"]: fingerprint(t) for t in client._tools}` (and for `owner_custom` connections, `ConnectionManager.save`/`reconnect` persists `admitted_tools: dict[str, str]` in `connections.json` so restarts preserve the exact owner-reviewed tool fingerprints).
   - If a server later publishes a modified catalogue via `refresh_tools()` (`on_catalog_changed`):
     - Any **newly introduced tool name** not present in `_mcp_admitted_catalog[server]` is **quarantined** (excluded from `_mcp_allowed()` discovery and rejected at `validate_call`/`execute` with `AuthorizationDenied(reason="mcp_unapproved_dynamic_tool")`, plus a structured warning log `mcp_dynamic_tool_quarantined`), even on `owner_custom` or `operator_config` servers where `allowed_tools` was omitted!
     - Any existing tool whose schema fingerprint diverged from `_mcp_admitted_catalog[server][tool_name]` is likewise quarantined (`mcp_schema_changed`) until explicit owner reconnect/review.

### 3.3 Executive coordination, delegation provenance & non-bypass guarantees

1. **SPEDA executive scope**: SPEDA coordinates rooms, manages schedule/communications/tasks/reminders/automations, and delegates specialist work across `collaborate`, Legion `Task`, and Forge `project_delegate`, while holding **zero** specialist execution tools (§4.2–§4.3).
2. **Delegation provenance (`originating_agent_id` + `agent_id`)**:
   - `AgentContext` gains `originating_agent_id: str | None = None`: `None` on direct owner/n8n steps; `caller.agent_id` on `collaborate` / `@mention` steps; `parent.agent_id` on Legion `Task` workers; `task.owner_agent` on Forge supervision steps.
   - Recorded in `turn_facts(context)` (`"originating_agent"`), `ToolExecutionReceipt.result` completion metadata, and `IncidentJournal` violation records.
   - Peer `collaborate` steps run under `grant_for(step.agent_id) ∩ pinned_snapshot`; Legion workers run under `parent.authority ∩ read_only ∩ spec.tool_scope`; all delegated steps share the root `CoordinationRun` `CoordinationBudget`, deadline, and `MemoryBudget`; and `triggered_by == "agent"` prevents bypassing `triggered_by == "user"` or owner-approval gates (`onyx` delete, `manage_automations` writes, `reminders` answer, `start_github_project`, `record_decision` accepted, `project_release` approval).

### 3.4 Resource-level Hisar boundaries & active security target authorization (Corrections 3 & 7)

1. **Hisar resource-level path-prefix enforcement (`ResourcePrefixRule` + `AuthorityGrant.resource_prefixes`):**
   - Existing `HisarSkill._deposit` server-side `/Speda` & `/Forge` write confinement, non-overwrite, and absence of delete/rename remain intact.
   - `AuthorityGrant` carries `resource_prefixes: Mapping[str, Mapping[str, tuple[str, ...]]]` (`{"hisar": {"list": (...), "read": (...), "deposit": (...)}}`).
   - Path validation (`allows_resource("hisar", args, rule)`):
     - Resolves `raw_path = (args.get("path") or "").strip() or default_path` (`"/"` for `list`, `"/Speda"` for `deposit`; if `read` omits `path`, `allows_resource` passes so `HisarSkill` returns its missing-path prompt without a false security incident).
     - Rejects (`False` → `AuthorizationDenied(reason="resource_not_granted")`) any path containing `'\\'`, `'\x00'`, not starting with `'/'`, or containing `'..'` in `PurePosixPath(raw_path).parts`.
     - Canonicalizes `norm = str(PurePosixPath(raw_path))`:
       - For `read` and `deposit`: `norm` must equal an allowed prefix `p` or start with `p + "/"`.
       - For `list`: `norm` is permitted if it equals `p`, starts with `p + "/"`, **or** is a strict ancestor directory of `p` (`"/"` or `"/Documents"`), **and** when `norm` is an ancestor directory (`context.authority` present), `HisarSkill._list()` filters the returned entries so **only** directories/files matching or leading to one of the caller's authorized `list` prefixes are shown (hiding `/Media`, `/Desktop`, and unauthorized `/Documents/*` subfolders completely).
   - **Documented residual limitations**: (a) Resource isolation within Hisar relies on folder hierarchy (an unrelated personal file placed directly inside `/Projects` or `/Speda` is readable by personas granted that prefix, as raw Hisar vault files lack per-file ACL metadata, unlike indexed Hall of Records documents in `library_*` which enforce per-document `access_policy.allowed_agents`); (b) Mark VI authenticates to Hisar with a single deployment `X-Hisar-Token`, so per-persona path isolation is enforced by Mark VI's runtime gate rather than distinct upstream Hisar credentials. (`HisarSkill.entries()` used by the owner's `/hisar/dirs` workspace picker UI remains unrestricted for owner HTTP requests.)

2. **Explicit owner-authorized scope for active security assessments (`security_analysis` / `ShannonAdapter`):**
   - `Settings` (`app/config.py` + `connections` group in `app/config_schema.py`) adds `security_authorized_targets: str = Field(default="", description="Comma-separated hostnames, domains (e.g. example.com or *.example.com) or CIDR ranges explicitly authorized by the owner for active security_analysis assessments. Empty denies all targets.")`.
   - Even when called by `scourge`, `CapabilityRegistry` (via `TargetScopeRule` / `ShannonAdapter` pre-execution check called from `validate_call` and `execute`) enforces **all three** conditions before any HTTP request to `shannon_url`:
     1. **Strict target syntax & SSRF guard**: `target` must be a bare hostname, IPv4/IPv6 literal, or `host:port` (no scheme/path/userinfo/whitespace/shell metacharacters); loopback, link-local (`169.254.0.0/16`, `fe80::/10`), RFC1918 private ranges, and internal Docker service names (`speda*`, `postgres`, `hisar`, `n8n`, `sandbox`, `browser`, `playwright*`, `onyx*`) are denied unless explicitly listed as an exact entry in `security_authorized_targets`.
     2. **Owner-configured allowlist match**: `settings.security_authorized_targets` must be non-empty and `target` must match an authorized hostname, wildcard domain suffix, or CIDR network in that list.
     3. **Owner-originated request scope**: `context.user_id == 1`, `context.task_role == "interactive"`, and either `context.triggered_by == "user"` or (`context.triggered_by == "agent"` and `context.extra.get("owner_collaboration") is True`), **and** when `context.coordination` and `context.run_id` are present, the admitted root `user_message` `RoomEvent` text for `context.run_id` must contain the normalized `target` host/IP (case-insensitive) — proving the owner explicitly requested assessment of that target in the current run!
   - Failure of any condition raises `AuthorizationDenied(reason="target_not_authorized")` before receipt creation or network dispatch and records a `role_boundary_violation` in `IncidentJournal`.

### 3.5 Configurable notification governance & separate channels (`NotificationGate`, Correction 5)

1. **Configurable `Settings` fields (`app/config.py`, mapped to `'delivery'` in `app/config_schema.py`):**
   - `notification_max_per_run: int = Field(default=2, ge=1, le=20, description="Maximum agent-invoked push/Telegram notifications per run.")`
   - `notification_max_per_agent_window: int = Field(default=3, ge=1, le=50, description="Maximum agent-invoked notifications per persona within the rolling window.")`
   - `notification_max_normal_window: int = Field(default=5, ge=1, le=100, description="Maximum low/normal agent-invoked notifications across all personas within the rolling window.")`
   - `notification_max_high_window: int = Field(default=3, ge=1, le=50, description="Maximum high-urgency agent-invoked notifications within the rolling window.")`
   - `notification_window_seconds: int = Field(default=900, ge=60, le=86400, description="Rolling rate-limit window in seconds for agent-invoked notifications.")`
   - `notification_dedupe_seconds: int = Field(default=300, ge=0, le=86400, description="Cross-run duplicate-suppression window in seconds for identical agent notifications.")`
   - `notification_quiet_start_hour: int = Field(default=22, ge=0, le=23, description="Owner-local hour (0-23) when quiet hours start for low-urgency pushes.")`
   - `notification_quiet_end_hour: int = Field(default=9, ge=0, le=23, description="Owner-local hour (0-23) when quiet hours end for low-urgency pushes.")`
2. **Scope of `NotificationGate` (`app/services/notification_gate.py` on `app.state.notification_gate`):**
   - Governs **agent-invoked notification tools** (`send_push_notification`, `send_telegram_message`, `send_telegram_file`):
     - **Duplicate suppression**: Normalized `(channel, user_id, title, body_or_file_sha)` suppressed within the same `run_id`/`request_id` (across distinct `call_id`s) and within `notification_dedupe_seconds` across runs (unless `urgency == "high"` and `triggered_by == "user"`).
     - **Rate limits**: Enforces `notification_max_per_run`, `notification_max_per_agent_window`, `notification_max_normal_window` (`low`+`normal`), and independent `notification_max_high_window` (`high`) over `notification_window_seconds`.
     - **Urgency (`low`, `normal`, `high`)**: `low` suppressed on FCM during `[notification_quiet_start_hour, notification_quiet_end_hour)` local time and sent with `disable_notification=True` on Telegram; `normal` uses `android.priority="normal"`; `high` uses Doze-waking `android.priority="high"` (`optimus` capped at `normal` via policy `NOTIFICATION_URGENCY_CAPS`).
3. **Separate non-competing channels preserved:**
   - **Deterministic reminder, attendance & medication channels** (`/reminders/tick` via `Reminders`, `/academic/ask-pending` via `send_attendance_ask`, `TelegramFollowups.send_due`, and upcoming `OPT-12` Atomix Wear medication adherence) and **critical infrastructure / security channels** (`DamageControl.process` security watchdog alerts, `Deliveries.security_fallback`, and upcoming `OPT-05` Spark rollback alerts) **do NOT consume `NotificationGate` agent-tool quotas** and are never blocked by chat notification traffic. Each preserves its own deterministic deduplication (`Delivery.dedupe_key` unique index, `cycle_id`/`reminder_version`, `slot_id`/`date`, `incident_id`) and bounded delivery rules (`every_minutes`, `max_asks`, `ttl_seconds`).

### 3.6 Unconditional incident auditing, pre-effect receipts & turn continuity (Corrections 6 & 7)

1. **Unconditional `IncidentJournal` initialization (`main.py`):**
   - At the top of `lifespan(app)` in [main.py](../../../app/main.py#L20-L31), unconditionally initialize `journal = IncidentJournal(path)` (`$SPEDA_DATA_DIR/damage-control/incidents.sqlite3`) and set `app.state.damage_control_journal = journal`, **completely independent** of `settings.damage_control_enabled`, `settings.external_integrations_enabled`, Telegram bot tokens, and paid LLM analysis. When `DamageControl` is enabled, pass `journal` into `DamageControl(path, journal=journal)` so a single SQLite handle/WAL manages the file.
2. **Pre-effect validation & zero side effects:**
   - `validate_call()` executes before `ToolExecutionReceipt(status="started")` creation in `execute_recorded()`. Denied calls write **zero** `ToolExecutionReceipt` rows and invoke **zero** tool/MCP/adapter code.
   - Every `AuthorizationDenied` writes one idempotent row (`sha256(f"authz:{request_id}:{call_id}")[:32]`) to `journal.add(facts, status="recorded", analysis="Deterministic runtime role-boundary denial; blocked before execution.")`:
     - Visible immediately in `JournalView` (`/iacon/hall-of-records/incidents` selects `status <> 'active'`).
     - Ignored by `DamageControl.next()` (`status IN ('pending', 'ready')`), ensuring **zero** paid LLM analysis calls and **zero** outbound Telegram/FCM side effects.
3. **Orchestrator preflight continuity:**
   - Preflight catches `AuthorizationDenied` (`code == "authorization_denied"`) alongside `invalid_arguments`, `unknown_tool`, and `tool_not_loaded`, returning paired `is_error: True` `tool_result` blocks without executing any tool in the batch, and aborts the turn with `ProviderError("role_boundary_repeated")` on the **4th** `AuthorizationDenied` in a single turn.

---

## 4. Final approved eight-agent effective permission matrix

Legend: **✓** granted · **–** not granted · **R** read actions only · **A** all declared actions in `ACTION_RULES`.

### 4.1 Universal baseline (all eight personas — 19 tools)

| Capability | Class | Count | Notes |
|:--|:-:|:-:|--|
| `memory_lookup`, `search_history`, `resolve_followup`, `tool_search`, `read_skill`, `read_chat_attachment` | S | 6 | Shared conversational & Hall of Records memory contract. **Residual boundary (`ADR-009`)**: `memory_lookup` and `search_history` (plus foreground `prepare()`) may surface sensitive personal/health/financial facts stored in shared memory or past transcripts indirectly; domain-aware Iacon memory scoping is tracked for `OPT-02`/`OPT-03` (Hall of Records library documents already enforce `access_policy.allowed_agents`). |
| `collaborate`, `record_decision`, `project_status`, `project_read` | C / S | 4 | Room collaboration & bound-project inspection (`available()` gates preserved). |
| `report_incident` | O | 1 | Owner-scoped telemetry capture only. |
| `generate_document`, `save_file`, `text_to_speech`, `speech_to_text` | O | 4 | Local artifact/audio generation under `/tmp/speda_outputs`. |
| `send_push_notification`, `send_telegram_message`, `send_telegram_file` | O | 3 | Governed by configurable `NotificationGate` (§3.5; `optimus` capped at `normal` FCM priority). |
| `mcp_browse` | S | 1 | Restricted at discovery and execution to MCP connections already granted to the caller. |

### 4.2 Scoped Tier-1 skills & Tier-3 adapters (56 capabilities)

| Capability | Class | SPEDA | Ultron | Optimus | Friday | Atomix | Scourge | Sentinel | Orion |
|:--|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| **State & Custodian** ||||||||||
| `declare_state` | DM | ✓ | ✓ | – | ✓ | ✓ | – | ✓ | ✓ |
| `iacon_propose` | DM | – | – | – | – | – | – | – | ✓ |
| **Host, Telemetry & Budget** ||||||||||
| `system_info` | PI-R | ✓ | – | ✓ | – | – | ✓ | – | ✓ |
| `system_ops` | PI | – | – | – | – | – | – | – | **A** |
| `set_budget_mode` | DM | ✓ | – | – | – | – | – | – | – |
| **Sandbox, Vault, Automations & Reminders** ||||||||||
| `run_command`, `deliver_file` (2) | DM | ✓ | ✓ | ✓ | ✓ | – | ✓ | – | ✓ |
| `hisar` (action + resource prefixes in §4.2.1) | SR/DM | **A** | **A** | **A** | **A** | – | – | **R** | **A** |
| `manage_automations` (`R`=`list,runs`; `A`=`+create,update,toggle,delete,test,reconcile,sync`) | DM | **A** | **R** | **R** | **R** | **R** | **R** | **R** | **A** |
| `reminders` (`R`=`list,history`; `A`=`list,history,ask,answer` — **D-4 authoritative**) | SR/DM | **A** | **A** | – | – | **A** | – | **R** | **A** |
| **Health & Wellbeing** ||||||||||
| `health_data` | SR | ✓ | – | – | – | ✓ | – | – | – |
| `on_duty_pharmacies` | SR | ✓ | – | – | – | ✓ | – | – | – |
| `generate_daily_training_program` | DM | – | – | – | – | ✓ | – | – | – |
| **Finance & Commercial Work** ||||||||||
| `solus_accounting` | DM | – | – | – | – | – | – | ✓ | – |
| `onyx` (`A`=`list,get,update_status,add_comment,complete,delete`) | DM | **A** | **A** | **A** | – | – | – | – | – |
| **Academic** ||||||||||
| `read_course_memory`, `update_course_memory` (2) | SR/DM | – | ✓ | – | – | – | – | – | – |
| `check_attendance`, `read_schedule` (2) | SR | ✓ | ✓ | – | – | – | – | – | – |
| `ask_attendance`, `record_attendance`, `save_schedule` (3) | DM | – | ✓ | – | – | – | – | – | – |
| **Mobility, Weather & Aviation** ||||||||||
| `weather`, `get_route`, `find_places`, `bus_arrivals` (4) | SR | ✓ | ✓ | – | ✓ | ✓ | – | – | – |
| `track_aircraft` | DR | ✓ | – | – | ✓ | – | – | – | – |
| **Web, Portals, News & OSINT** ||||||||||
| `browse_page` | S | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| `browser_act`, `portal_login` (2) | DM | ✓ | ✓ | – | ✓ | – | – | – | – |
| `news_headlines`, `news_deep_dive`, `read_article` (3) | DR | ✓ | – | – | ✓ | – | – | ✓ | – |
| `news_watch` (`R`=`list`; `A`=`list,add,remove`) | DM | **R** | – | – | **A** | – | – | – | – |
| OSINT suite (12 tools: `crypto_trace`, `darkweb_search`, `email_discovery`, `ip_geolocate`, `ip_reputation`, `intelx_search`, `malwarebazaar_lookup`, `otx_lookup`, `pwned_password_check`, `shodan_lookup`, `threatfox_lookup`, `urlhaus_lookup`) | DR | – | – | – | ✓ | – | ✓ | – | – |
| **Engineering & Tier-3 Adapters** ||||||||||
| `start_github_project` | PI | – | – | ✓ | – | – | – | – | – |
| `deep_research` (`GptResearcherAdapter`, `read_only=True`) | DR | ✓ | ✓ | ✓ | ✓ | – | ✓ | ✓ | – |
| `security_analysis` (`ShannonAdapter`, `read_only=False`, **owner target-scope gated per §3.4.2**) | PI | – | – | – | – | – | ✓ | – | – |

*(Plus the 8 delegation/project coordination skills in §4.4 = all 73 Tier-1 skills + Tier-0 `Task` + 2 Tier-3 adapters.)*

#### 4.2.1 Resource-level Hisar path-prefix matrix (Correction 3)

| Persona | `hisar` actions | Allowed `list` / `read` prefixes (filtered on ancestor `list`) | Allowed `deposit` prefixes | Explicitly excluded vault trees |
|:--|:--|:--|:--|:--|
| `speda` | `list`, `read`, `deposit` | `/Speda`, `/Forge`, `/Documents`, `/Projects` | `/Speda`, `/Forge` | `/Media`, `/Desktop` |
| `orion` | `list`, `read`, `deposit` | `/Speda`, `/Forge`, `/Documents`, `/Projects` | `/Speda`, `/Forge` | `/Media`, `/Desktop` |
| `ultron` | `list`, `read`, `deposit` | `/Speda`, `/Projects`, `/Documents/Academic`, `/Documents/Courses` | `/Speda` | `/Forge`, `/Media`, `/Desktop`, non-academic `/Documents/*` |
| `optimus` | `list`, `read`, `deposit` | `/Forge`, `/Speda`, `/Projects` | `/Forge`, `/Speda` | `/Documents`, `/Media`, `/Desktop` |
| `friday` | `list`, `read`, `deposit` | `/Speda`, `/Documents/Research` | `/Speda` | `/Forge`, `/Projects`, `/Media`, `/Desktop`, other `/Documents/*` |
| `sentinel` | `list`, `read` | `/Speda/Finance`, `/Documents/Finance` | *none* | `/Forge`, `/Projects`, `/Media`, `/Desktop`, non-finance `/Speda/*` & `/Documents/*` |
| `atomix` | *not granted* | *none* | *none* | entire vault |
| `scourge` | *not granted* | *none* | *none* | entire vault |

### 4.3 Tier 2 — Built-in MCP and vendor REST operations (explicit per-operation allowlists, zero wildcards)

Every built-in and vendor server uses explicit `frozenset[str]` operation sets (`grant_source == "policy"`), plus `_mcp_admitted_catalog` quarantine on dynamic `refresh_tools()` updates (§3.2):

| Server | Explicit operation set | Read-only? | SPEDA | Ultron | Optimus | Friday | Atomix | Scourge | Sentinel | Orion |
|:--|:--|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `google_calendar` (reads) | `calendar_list_calendars`, `calendar_list_events`, `calendar_get_event`, `calendar_list_instances`, `calendar_freebusy` | Yes | ✓ | ✓ | – | ✓ | ✓ | – | ✓ | – |
| `google_calendar` (writes) | `calendar_create_event`, `calendar_update_event`, `calendar_delete_event`, `calendar_move_event`, `calendar_respond_to_event` | No | ✓ | ✓ | – | – | – | – | –* | – |
| `google_tasks` (reads) | `tasks_list_lists`, `tasks_list` | Yes | ✓ | ✓ | ✓ | – | – | – | ✓ | – |
| `google_tasks` (writes) | `tasks_create_list`, `tasks_create`, `tasks_update`, `tasks_delete`, `tasks_move`, `tasks_clear_completed` | No | ✓ | ✓ | – | – | – | – | – | – |
| `google_gmail` (reads) | `gmail_search`, `gmail_read` | Yes | ✓ | ✓ | – | – | – | – | ✓ | – |
| `google_gmail` (write) | `gmail_send` | No | ✓ | – | – | – | – | – | – | – |
| `microsoft_outlook` (reads) | `outlook_search`, `outlook_read`, `outlook_list_folders` | Yes | ✓ | ✓ | – | – | – | – | ✓ | – |
| `microsoft_outlook` (writes) | `outlook_send`, `outlook_reply`, `outlook_mark_read` | No | ✓ | – | – | – | – | – | – | – |
| `google_drive` (reads) | `drive_search`, `drive_read` | Yes | ✓ | ✓ | ✓ | – | – | – | ✓ | – |
| `google_people` (read) | `contacts_search` | Yes | ✓ | – | – | – | – | – | – | – |
| `notion` (reads) | `API-post-search`, `API-retrieve-a-page`, `API-get-block-children`, `API-retrieve-a-block`, `API-retrieve-a-database`, `API-post-database-query`, `API-retrieve-a-page-property`, `API-retrieve-a-comment`, `API-get-self`, `API-get-user`, `API-get-users` | Yes | ✓ | ✓ | ✓ | ✓ | – | – | – | – |
| `notion` (bounded writes; excludes delete/schema) | `API-post-page`, `API-patch-page`, `API-patch-block-children`, `API-create-a-comment` | No | ✓ | ✓ | ✓ | – | – | – | – | – |
| `github` (reads) | `get_file_contents`, `search_repositories`, `search_code`, `search_issues`, `search_users`, `list_issues`, `get_issue`, `list_pull_requests`, `get_pull_request`, `get_pull_request_files`, `get_pull_request_status`, `get_pull_request_comments`, `get_pull_request_reviews`, `list_commits`, `get_commit`, `list_branches` | Yes | – | – | ✓ | – | – | – | – | – |
| `github` (bounded writes; excludes repo/branch delete) | `create_or_update_file`, `push_files`, `create_repository`, `fork_repository`, `create_branch`, `create_issue`, `update_issue`, `add_issue_comment`, `create_pull_request`, `create_pull_request_review`, `merge_pull_request`, `update_pull_request_branch` | No | – | – | ✓ | – | – | – | – | – |
| `filesystem` (reads on `/tmp/speda_outputs`) | `read_file`, `read_text_file`, `read_media_file`, `read_multiple_files`, `list_directory`, `list_directory_with_sizes`, `directory_tree`, `search_files`, `get_file_info`, `list_allowed_directories` | Yes | ✓ | – | ✓ | – | – | ✓ | – | ✓ |
| `filesystem` (writes on `/tmp/speda_outputs`) | `write_file`, `edit_file`, `create_directory`, `move_file` | No | ✓ | – | ✓ | – | – | – | – | ✓ |
| `playwright` (vetted browser ops; excludes install/eval/upload) | `browser_navigate`, `browser_navigate_back`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_hover`, `browser_select_option`, `browser_press_key`, `browser_wait_for`, `browser_take_screenshot`, `browser_tabs`, `browser_close` | No | – | – | – | ✓ | – | – | – | – |
| `fetch` | `fetch` | Yes | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| `brave_search` | `brave_web_search`, `brave_local_search` | Yes | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| `tavily` | `tavily-search`, `tavily-extract`, `tavily_search`, `tavily_extract` | Yes | ✓ | ✓ | ✓ | ✓ | – | ✓ | ✓ | – |
| `exa` | `web_search_exa`, `research_paper_search`, `company_research`, `crawling`, `competitor_finder`, `linkedin_search`, `wikipedia_search_exa`, `github_search` | Yes | ✓ | ✓ | ✓ | ✓ | – | ✓ | ✓ | – |
| `arxiv` | `search_papers`, `download_paper`, `list_papers`, `read_paper` | Yes | ✓ | ✓ | ✓ | ✓ | – | – | – | – |
| `alpha_vantage` | `TIME_SERIES_INTRADAY`, `TIME_SERIES_DAILY`, `TIME_SERIES_DAILY_ADJUSTED`, `TIME_SERIES_WEEKLY`, `TIME_SERIES_MONTHLY`, `GLOBAL_QUOTE`, `SYMBOL_SEARCH`, `MARKET_STATUS`, `NEWS_SENTIMENT`, `OVERVIEW`, `INCOME_STATEMENT`, `BALANCE_SHEET`, `CASH_FLOW`, `EARNINGS`, `CURRENCY_EXCHANGE_RATE`, `FX_DAILY`, `DIGITAL_CURRENCY_DAILY`, `WTI`, `BRENT`, `CPI`, `INFLATION`, `FEDERAL_FUNDS_RATE`, `TREASURY_YIELD` (+ operator `mcp_approved_tools`) | Yes | – | – | – | – | – | – | ✓ | – |
| `cve_intelligence` | `search_cves`, `get_cve`, `get_cve_details`, `search_cpe`, `get_kev`, `list_recent_cves` (+ operator `mcp_approved_tools`) | Yes | – | – | ✓ | ✓ | – | ✓ | – | – |
| Any newly added / unlisted tool on any server above | Quarantined & denied by default (§3.2) | No | – | – | – | – | – | – | – | – |
| `owner_custom` / `operator_config` connections | Validated `allowed_agents` + `allowed_tools` + initial `_mcp_admitted_catalog` pin (dynamic additions quarantined until owner reconnect) |||||||||

*\*Bounded mail-calendar automation note*: On background `n8n` mail-watch runs with `trigger_payload["mail_calendar_create"] == True`, the existing narrow exception in `CapabilityRegistry` (`calendar_create_event` on primary calendar, future, private, no attendees, no recurrence, after a verified `calendar_list_events` check on that range) remains active for the three mailbox-authorized personas (`{speda, ultron, sentinel}`).

### 4.4 Delegation authority

| Delegation capability / worker role | SPEDA | Ultron | Optimus | Friday | Atomix | Scourge | Sentinel | Orion |
|:--|:-:|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| `collaborate` (`invite`, `address`, `consult`) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `collaborate` (`handoff`, `dismiss`) | Room lead only (`Coordinator.collaborate`) ||||||||
| `Task` + Legion roles (`scout`, `researcher`, `analyst`, `judge`, `archivist`, `general`) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| `legion_inspect`, `legion_status`, `legion_control` (`stop`, `interrupt`, `message`) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| `project_delegate`, `project_checkpoint`, `project_review`, `project_release` | ✓ | – | ✓ | – | – | ✓ | – | – |
| Forge `autobot` (`coder`) | ✓ | – | ✓ | – | – | – | – | – |
| Forge `decepticon` (`pentester`) | ✓ | – | – | – | – | ✓ | – | – |
| Forge `forge_reviewer` (`reviewer` alias) | ✓ | – | ✓ | – | – | ✓ | – | – |

---

## 5. Implementation instructions

### 5.1 Files to create

| File | Responsibility |
|:--|:--|
| `app/schemas/authority.py` | `ActionRule`, `ResourcePrefixRule`, `AuthorityGrant` (`mcp: Mapping[str, frozenset[str]]`, `resource_prefixes`), `EMPTY_GRANT`, `AuthorizationDenied(ProviderError)`. Zero persona-name literals. |
| `app/profiles/permissions.py` | `AGENTS`, `ACTION_RULES`, `RESOURCE_PREFIX_RULES`, `POLICY` matching §4.1–§4.4 verbatim, `MCP_READ_ONLY_TOOLS`, `NOTIFICATION_URGENCY_CAPS` (`{"optimus": "normal"}`), `SERVER_AGENTS`, `POLICY_REVISION`, `grant_for()`, `server_agents()`, `validate_security_target()`, `RegistryPolicy` (with startup validation of optional `settings.mcp_approved_tools`). |
| `app/services/notification_gate.py` | `NotificationGate` reading configurable `Settings` thresholds (§3.5), enforcing duplicate suppression, per-run/per-agent/global 15-min rate limits, quiet-hours `low` FCM suppression, and per-agent urgency ceiling. Zero persona-name literals. |
| `tests/test_permission_matrix.py` | Golden matrix tests asserting exact equality against the final approved Rev 3 policy (§4), 73-skill + 30-REST + built-in MCP + 2-adapter catalogue verification, default-deny checks, and Rule 10 AST/source check (§6.1). |
| `tests/test_role_boundaries.py` | Seven-surface security & functional tests, dynamic MCP catalogue quarantine tests, Hisar path-prefix tests, `security_analysis` target-scope tests, notification governance + separate-channel tests, and unconditional `IncidentJournal` tests (§6.2–§6.4). |

### 5.2 Files to modify

| File | Required changes |
|:--|:--|
| [config.py](../../../app/config.py), [config_schema.py](../../../app/config_schema.py), [configuration.py](../../../app/services/configuration.py) | Add configurable notification settings (`notification_max_per_run`, `notification_max_per_agent_window`, `notification_max_normal_window`, `notification_max_high_window`, `notification_window_seconds`, `notification_dedupe_seconds`, `notification_quiet_start_hour`, `notification_quiet_end_hour` → `'delivery'` group), `security_authorized_targets: str = ""` (→ `'connections'` group), and `mcp_approved_tools: str = "{}"` (JSON dict validated in `Configuration.validate` → `'connections'` group). |
| [context.py](../../../app/core/context.py) | Add `authority: object | None = None` and `originating_agent_id: str | None = None`. |
| [registry.py (profiles)](../../../app/profiles/registry.py) | Build `Persona.tools` and `Persona.worker_roles` from `permissions.grant_for(aid)`; include `"authority": grant.snapshot()` in `Persona.snapshot()` and `POLICY_REVISION` in `Persona.revision`. |
| [integration.py](../../../app/integration.py) | Derive `domain_tool_names(agent)` from `grant_for(agent).tools & {s.name for s in domain_skills()}`. |
| [mcp/client.py](../../../app/mcp/client.py) | Add `grant_source: Literal["policy", "owner_custom", "operator_config"] = "policy"` to `MCPClient`. |
| [mcp/servers.py](../../../app/mcp/servers.py#L214-L219), [services/oauth.py](../../../app/services/oauth.py#L175) | Set `server.allowed_agents = permissions.server_agents(name)` and `server.read_only_tools |= permissions.MCP_READ_ONLY_TOOLS.get(name, frozenset())` (`grant_source="policy"`). |
| [mcp/configuration.py](../../../app/mcp/configuration.py#L28-L60), [services/connections.py](../../../app/services/connections.py#L12-L199) | Import `AGENTS` from `app.profiles.permissions`; tag `operator_config` and `owner_custom` (`clone_connection` preserves `grant_source`); persist/verify `admitted_tools` schema fingerprints on `CustomConnection` save/reconnect. |
| [adapters/base.py](../../../app/adapters/base.py), [adapters/shannon.py](../../../app/adapters/shannon.py) | Add `read_only: bool = False` on `OSSAdapter`; enforce `validate_security_target(args, context, settings)` in `ShannonAdapter` as defence in depth alongside `CapabilityRegistry`. |
| [skills/hisar.py](../../../app/skills/hisar.py#L180-L199) | Pass `context` into `_list()` and filter ancestor directory entries (`/` or `/Documents`) to entries matching or leading to `context.authority.resource_prefixes["hisar"]["list"]` when `getattr(context, "authority", None)` is present (leaving `entries()` and bare-`_Ctx()` unit tests unchanged). |
| [core/registry.py](../../../app/core/registry.py) | Add `policy`, `audit`, and `_mcp_admitted_catalog`; enforce `_grant(context)` default-deny in `list_tools`/`_mcp_allowed`; quarantine dynamically added or schema-changed tools in `_refresh_mcp`/`_mcp_allowed`; validate tool/MCP grant, action grant, resource-prefix grant (`hisar`), target-scope grant (`security_analysis`), and worker-role grant (`Task`/`project_delegate`) in both `validate_call` (before `ToolExecutionReceipt` write) and `execute`; record `agent` and `originating_agent` in receipt completion metadata; emit idempotent `audit` facts on every `AuthorizationDenied`. |
| [core/orchestrator.py](../../../app/core/orchestrator.py#L740-L747) | Handle `authorization_denied`, `unknown_tool`, and `tool_not_loaded` in preflight batch rejection (`is_error: True` `tool_result` pairs) and abort on the 4th `AuthorizationDenied` in a single turn (`role_boundary_repeated`). |
| [services/coordination.py](../../../app/services/coordination.py#L264-L270), [L735-L762](../../../app/services/coordination.py#L735-L762) | Populate `profile['mcp_grants']` via `server_agents()` for `policy` servers; set `context.authority` (`pinned ∩ current`) and `context.originating_agent_id` on collaborated steps. |
| [services/chat_turns.py](../../../app/services/chat_turns.py#L46-L54) | Populate `context.authority` and `context.allowed_tools` from `grant_for(context.agent_id)` in `ChatTurns.start()`. |
| [services/task_runner.py](../../../app/services/task_runner.py#L51-L62), [services/projects.py](../../../app/services/projects.py#L263-L265) | Propagate `authority` and `originating_agent_id`; normalize worker roles via `canonical_worker_id` and audit `worker_authority` denials. |
| [services/mail_watch.py](../../../app/services/mail_watch.py#L65) | Check `grant_for(agent).allows_mcp(server, op)` for mailbox read tools in `MailWatches.binding()`. |
| [skills/notifications.py](../../../app/skills/notifications.py), [skills/telegram.py](../../../app/skills/telegram.py), [services/delivery.py](../../../app/services/delivery.py) | Wire `NotificationGate` onto `send_push_notification`, `send_telegram_message`, and `send_telegram_file` ONLY — leaving `Deliveries.enqueue_run`, `Deliveries.security_fallback`, `Reminders.tick`, `send_attendance_ask`, and `TelegramFollowups.send_due` completely independent of `NotificationGate` (§3.5.3). |
| [services/damage_control.py](../../../app/services/damage_control.py), [services/incident_journal.py](../../../app/services/incident_journal.py), [services/incident_details.py](../../../app/services/incident_details.py) | Add `"originating_agent"` to `turn_facts`; accept optional `journal` in `DamageControl.__init__` and `analysis=None` in `IncidentJournal.add()`; add new fields to `_fingerprint`; add `_guide` entries for `role_boundary_violation` and `role_boundary_repeated`. |
| [main.py](../../../app/main.py) | Unconditionally instantiate `journal = IncidentJournal(path)` on `app.state.damage_control_journal` (regardless of `damage_control_enabled`, `external_integrations_enabled`, or Telegram tokens); pass `journal` to `DamageControl` when enabled; instantiate `NotificationGate(settings)` on `app.state.notification_gate`; wire `registry.policy = RegistryPolicy(settings)` and `registry.audit = ...` right after `CapabilityRegistry(AsyncSessionLocal)` and assert both are set before `startup_registry_ready`. |
| [services/behavior_config.py](../../../app/services/behavior_config.py) | Bump `version` to `4`; export `default_posture: "deny"`, `authority_policy_revision`, `authority_by_agent`, `action_rules`, `resource_prefix_rules`, `server_agents`, `security_target_scope_configured: bool(...)` (boolean/count, never echoing sensitive host policy if treated as operational detail, or list of patterns), and `notification_policy` (current running `Settings` values), retaining all `v3` keys. |
| `docs/integration/capabilities.json` & [ORCHESTRATION.md](../../ORCHESTRATION.md) | Regenerate `capabilities.json` via `scripts/audit_integration.py` and document the runtime role boundaries, Hisar resource prefixes, MCP catalogue quarantine, target scope gate, notification gate, and `ADR-009` boundary in `docs/ORCHESTRATION.md`. |

---

## 6. Verification plan

All verification runs use the project virtualenv with bytecode and cache disabled:

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" -m pytest -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01" <targets> -q
```

### 6.1 Unit tests — `tests/test_permission_matrix.py`

1. **Golden matrix test (final Rev 3 policy)**: Assert exact `grant_for(agent).snapshot()` equality for all 8 personas against the final approved Rev 3 tables in §4.1–§4.4 — explicitly verifying `atomix` holds `reminders` `A` (`list`, `history`, `ask`, `answer`), `sentinel` holds `reminders` `R` (`list`, `history`), `optimus`/`friday`/`scourge` do not hold `reminders`, every `hisar` persona holds its exact §4.2.1 `resource_prefixes`, and every MCP server entry is an explicit `frozenset` (zero server-level wildcards).
2. **Complete catalogue & default-deny check**: Verify all 73 skills, `Task`, 30 REST operations, built-in MCP tool lists, and 2 adapters are accounted for, and prove an unclassified skill, adapter, MCP server, MCP tool name, or schema action defaults to `False` across all 8 personas.
3. **SPEDA executive boundary**: Assert SPEDA holds full delegation (`collaborate`, 6 Legion roles, `autobot`, `decepticon`, `forge_reviewer`) and zero specialist execution tools (§1.2).
4. **Rule 10 AST/source check**: Scan `app/core/*.py` and `app/services/notification_gate.py` to assert zero persona-name literals were introduced.

### 6.2 Multi-surface security & functional tests — `tests/test_role_boundaries.py`

1. **Surface 1 — Direct execution**: Discovery & execution parity across all 8 personas + `warroom` + `nightcrawler`; orchestrator recovery on 1–3 denials and termination on 4th denial (`role_boundary_repeated`).
2. **Surface 2 — Delegated execution**: Verify `originating_agent_id` + `agent_id` provenance on `collaborate`, Legion `Task`, and Forge tasks; non-escalation across `collaborate` and `return` turns; shared `CoordinationBudget` & `MemoryBudget`; non-bypass of `triggered_by == "user"` and owner-approval gates (`onyx` delete, `manage_automations` writes, `reminders` answer, `start_github_project`, `record_decision` accepted, `project_release`); pre-dispatch rejection of unauthorized Forge roles.
3. **Surface 3 — Legacy endpoints (`ChatTurns` `/chat` & `WS /ws`)**: Verify `ChatTurns.start()` populates `authority` and `allowed_tools` and blocks `security_analysis`, `system_ops`, `solus_accounting`, OSINT, and `/Media` Hisar reads.
4. **Surface 4 — Scheduled triggers (`POST /trigger/{agent_id}` / `AutomationAdmissions` / `MailWatches`)**: Verify n8n background runs enforce per-persona grants, reject owner-only mutations, allow `MailWatches.binding()` for `{speda, ultron, sentinel}` while rejecting `{friday, atomix, optimus, scourge, orion}`, and preserve `_bounded_mail_automation` only for `{speda, ultron, sentinel}`.
5. **Surface 5 — Worker contexts (`TaskRunner` inline & `background=True`)**: Verify `parent.authority ∩ read_only ∩ tool_scope` (including `filesystem`, `notion`, and `github` read-only MCP tool availability for authorized parents' workers, and strict denial of write MCP tools), `archivist` confinement to `memory_lookup`, and `worker_depth` blocking nested delegation.
6. **Surface 6 — Dynamic registrations & remote MCP catalogue mutations (Correction 2)**:
   - Dynamically registered unclassified `Skill`, `OSSAdapter`, and `MCPClient` (`grant_source="policy"`) are denied to all 8 personas.
   - **Dynamic remote MCP catalogue test**: Connect an `MCPServer` (both a `policy` server like `github`/`playwright` and an `owner_custom` server saved via `ConnectionManager.save` with `allowed_tools=None`), verify initial approved tool works, then dynamically register a new privileged tool (e.g. `delete_repository` / `exec_host`) on the live `MCPServer` and run `await client.refresh_tools()`: prove the newly introduced operation is **quarantined** (absent from `list_tools`/`search_tools` and rejected with `AuthorizationDenied` on `validate_call`/`execute`) until explicitly approved / reconnected by the owner!
7. **Surface 7 — Action parameters, Hisar resource prefixes & active security target scope (Corrections 3 & 7)**:
   - Multiplexed action denials (`sentinel` → `reminders(ask)`, `sentinel` → `hisar(deposit)`, `speda` → `news_watch(add)`, `friday` → `manage_automations(delete)`, unknown/non-string actions) vs. `atomix` → `reminders(ask)` allowed.
   - **Hisar resource-prefix tests**:
     - `optimus` reading `/Projects/spec.md` allowed; `optimus` reading `/Documents/tax.md` or `/Media/photo.png` denied (`resource_not_granted`); `optimus` listing `/` returns only `Forge/`, `Projects/`, `Speda/` (filtering out `Documents/`, `Media/`, `Desktop/`).
     - `sentinel` reading `/Documents/Finance/2026.csv` allowed; `sentinel` reading `/Documents/Courses/notes.md` or `/Projects/app.py` denied; `sentinel` depositing anywhere denied (`action_not_granted`).
     - `speda`/`orion` reading `/Documents/note.md` allowed; reading `/Media/video.mp4` or `/Desktop/secret.txt` denied; path traversal `/Speda/../Media/x` and backslash `\Media` denied.
   - **`security_analysis` target-scope tests**:
     - `scourge` calling `security_analysis(target="scan.example.com", analysis_type="vuln_scan")` when `security_authorized_targets=""` → denied (`target_not_authorized`) + incident recorded + zero HTTP requests to `shannon_url`.
     - `scourge` with `security_authorized_targets="authorized.example.com"` calling `target="other.example.com"`, `target="169.254.169.254"`, `target="127.0.0.1"`, or `target="authorized.example.com"` in an `n8n` run or an owner turn whose prompt did not name `authorized.example.com` → denied (`target_not_authorized`).
     - `scourge` in an owner-originated interactive run naming `authorized.example.com` with `security_authorized_targets="authorized.example.com"` → permitted.

### 6.3 Notification governance & channel-separation tests (Correction 5)

1. Verify `NotificationGate` respects overridden `Settings` values (e.g., custom `notification_max_per_run=1`, `notification_dedupe_seconds=60`) rather than hardcoded constants.
2. Verify same-run and rolling-window duplicate suppression, per-run/per-agent/normal/high rate caps, quiet-hours `low` FCM suppression, Telegram `disable_notification=True` on `low`, and `optimus` `normal` FCM priority cap.
3. **Separate-channel non-starvation test**: Exhaust the `NotificationGate` agent-skill quota completely (both `normal` and `high` buckets full), then execute (a) `Reminders.tick` / `send_attendance_ask` (deterministic reminder/adherence channel) and (b) `Deliveries.security_fallback` / `DamageControl` security alert: prove both succeed immediately without interference while retaining their own `dedupe_key` / `cycle_id` / `incident_id` duplicate suppression.

### 6.4 Unconditional incident-auditing & pre-effect receipt tests (Correction 6)

1. Boot `create_app()` lifespan with `DAMAGE_CONTROL_ENABLED=false`, `EXTERNAL_INTEGRATIONS_ENABLED=false`, and empty `TELEGRAM_BOT_TOKEN` / `TELEGRAM_BOT_TOKENS` on a fresh empty `SPEDA_DATA_DIR`: prove `app.state.damage_control_journal` is initialized, `incidents.sqlite3` is created, and a denied tool call writes a `role_boundary_violation` row (`status="recorded"`) queryable via `GET /iacon/hall-of-records/incidents`.
2. Prove `status="recorded"` rows are never picked up by `IncidentJournal.next()` even when `DamageControl` IS enabled (zero paid LLM calls, zero Telegram sends), and prove zero `ToolExecutionReceipt` rows are created on any denied call.

### 6.5 Measurable acceptance criteria

| # | Acceptance criterion | Verification |
|:-:|:--|:--|
| AC-1 | Default-deny `POLICY` in `app/profiles/permissions.py` matches §4.1–§4.4 verbatim (including `D-4` Atomix `reminders` `A`, explicit MCP tool sets with zero wildcards, and §4.2.1 Hisar prefixes) | `test_permission_matrix.py` (§6.1) |
| AC-2 | Dynamically added or schema-mutated remote MCP tools are quarantined and denied by default across `policy`, `owner_custom`, and `operator_config` connections | §6.2.6 |
| AC-3 | SPEDA retains executive coordination and full delegation while holding zero specialist execution privileges | §6.1.3, §6.2.1 |
| AC-4 | Hisar enforces per-persona path prefixes (`list` ancestor filtering, `read`/`deposit` confinement, traversal rejection) while preserving `/Speda` & `/Forge` write limits and workspace picker compatibility | §6.2.7, `test_hisar_skill.py` |
| AC-5 | `security_analysis` requires `scourge` + owner-originated interactive request naming the target + explicit match in `settings.security_authorized_targets` | §6.2.7 |
| AC-6 | Delegated operations (`collaborate`, Legion `Task`, Forge `project_delegate`) preserve `originating_agent_id` + `agent_id`, scope, root budgets, and owner-approval gates | §6.2.2 |
| AC-7 | `NotificationGate` enforces configurable `Settings` rate/dedupe/urgency defaults on agent notification skills without blocking deterministic reminder/medication ticks or critical infrastructure alerts | §6.3 |
| AC-8 | `IncidentJournal` records `status="recorded"` violations unconditionally regardless of `damage_control_enabled`, paid LLM analysis, or Telegram settings, with zero `ToolExecutionReceipt` rows and zero external side effects on denials | §6.4 |
| AC-9 | `GET /admin/evals/behavior-config` (`version: 4`) exposes the complete policy, resource/target rules, and running notification settings while retaining `v3` compatibility | Updated `test_behavior_config.py` |
| AC-10 | Zero persona-name literals added in `app/core/` or `app/services/notification_gate.py`; full existing test suite passes; regenerated `docs/integration/capabilities.json` matches §4; `ADR-009` indirect memory boundary documented | §6.1.4, full pytest run, `audit_integration.py` |

---

## 7. Deployment considerations & residual boundaries

- **Prerequisites**: Zero mandatory `.env` additions (`notification_*` defaults apply automatically; `security_authorized_targets` defaults to `""` fail-closed until the owner configures authorized targets; `mcp_approved_tools` defaults to `"{}"`). Zero SQL schema migrations.
- **Residual boundaries documented honestly**:
  1. **Indirect memory & history exposure (`ADR-009`)**: `memory_lookup`, `search_history`, and foreground `MemoryRuntime.prepare()` remain shared in `OPT-01` to preserve conversational continuity across personas without rewriting Iacon inside `OPT-01`. Sensitive health, financial, or personal facts stored in shared Iacon units or historical transcripts can therefore still be retrieved indirectly; domain-aware memory access scoping is tracked as a follow-up requirement for the Iacon optimization assignments (`OPT-02` / `OPT-03`).
  2. **Hisar folder-level granularity**: Resource-level `hisar` scoping isolates vault prefixes (`/Projects`, `/Documents/Finance`, `/Documents/Academic`, etc.) in Mark VI's runtime over a shared deployment `X-Hisar-Token`; files placed inside an authorized folder inherit that folder's persona visibility.
- **Rollback**: Single `git revert` restores previous grants with zero data migration; `status="recorded"` rows in `incidents.sqlite3` and new `Settings` defaults remain harmless.

---

## 8. Scope boundaries

### 8.1 Must not be modified

- `forge/`, `packages/{heartbreaker,striker,speda-go}/`, `.github/workflows/`, `scripts/deploy_*`, `scripts/orion_host_ops.py`, `app/middleware/auth.py`.
- `app/services/iacon_*` and memory modules (`memory_store.py`, `memory_runtime.py`, `semantic_index.py`, `history_lookup.py`, `episodic_cortex.py`) — per Correction 4 / `ADR-009`, do **not** expand `OPT-01` into an Iacon rewrite.
- `app/profiles/characters/*.md`, `../first`, `../final`.

### 8.2 Explicitly out of scope (tracked in downstream assignments)

- Domain-aware / sensitivity-scoped Iacon memory & episodic history retrieval (`OPT-02` / `OPT-03`, `ADR-009`).
- Cross-session persistent inter-agent delegation ledger (`OPT-08`).
- Full incident lifecycle state machine & SLA escalation (`OPT-09`).
- Legacy Igor protocols (`OPT-11`), Atomix Wear medication schedule/dose engine (`OPT-12`), and Phony voice call delivery (`OPT-17`).

---

## 9. Final approved decisions (`D-1` through `D-12`)

All twelve decisions below are **approved and binding**:

| ID | Topic | Approved binding decision |
|:--|:--|:--|
| **D-1** | Configurable shared notification governance & channel separation | `send_push_notification`, `send_telegram_message`, and `send_telegram_file` are shared across all 8 personas under `NotificationGate` using configurable `Settings` defaults (`notification_max_per_run=2`, `notification_max_per_agent_window=3`, `notification_max_normal_window=5`, `notification_max_high_window=3`, `notification_window_seconds=900`, `notification_dedupe_seconds=300`, `notification_quiet_start_hour=22`, `notification_quiet_end_hour=9`, `optimus` capped at `normal` FCM priority). Deterministic reminder/attendance/medication ticks and critical infrastructure/watchdog alerts run on separate non-competing channels with their own idempotency and bounded delivery limits (`ADR-008`). |
| **D-2** | Resource-level Hisar permissions | Preserve `/Speda` & `/Forge` non-overwriting `deposit` rules and enforce per-persona path prefixes (§4.2.1): `speda`/`orion` read `/Speda,/Forge,/Documents,/Projects` & deposit `/Speda,/Forge`; `ultron` reads `/Speda,/Projects,/Documents/Academic,/Documents/Courses` & deposits `/Speda`; `optimus` reads `/Forge,/Speda,/Projects` & deposits `/Forge,/Speda`; `friday` reads `/Speda,/Documents/Research` & deposits `/Speda`; `sentinel` reads `/Speda/Finance,/Documents/Finance` only (no deposit); `atomix` & `scourge` denied. Ancestor `list` filters entries to authorized prefixes. |
| **D-3** | Scheduler / workflow mutations (`manage_automations`) | **A** (`list`, `runs` + mutations, requiring `triggered_by == "user"` for mutations) for `{speda, orion}`; **R** (`list`, `runs`) for `{ultron, optimus, friday, atomix, scourge, sentinel}`. |
| **D-4** | Persistent reminders (`reminders`) — **Authoritative** | **A** (`list`, `history`, `ask`, `answer`, with `answer` requiring `triggered_by == "user"`) for `{speda, ultron, atomix, orion}` (Atomix retains full persistent reminder capabilities); **R** (`list`, `history`) for `{sentinel}`; denied (`–`) for `{optimus, friday, scourge}`. |
| **D-5** | Least-privilege sensitive data & SPEDA executive boundary | `health_data` & `on_duty_pharmacies` → `{speda, atomix}`; `generate_daily_training_program` → `{atomix}`; `solus_accounting` & `alpha_vantage` → `{sentinel}`; Gmail/Outlook reads → `{speda, ultron, sentinel}`; Gmail/Outlook writes & `contacts_search` → `{speda}`; Drive reads → `{speda, ultron, optimus, sentinel}`; Calendar reads → `{speda, ultron, friday, atomix, sentinel}` (writes `{speda, ultron}`); Tasks reads → `{speda, ultron, optimus, sentinel}` (writes `{speda, ultron}`); `check_attendance`/`read_schedule` → `{speda, ultron}`; academic mutations → `{ultron}`; `news_watch` writes → `{friday}` (`list` `{speda, friday}`); 12 OSINT tools → `{friday, scourge}`; mobility/weather → `{speda, ultron, friday, atomix}` (`track_aircraft` `{speda, friday}`). Indirect exposure via shared `memory_lookup`/`search_history` is documented and tracked in `ADR-009`. |
| **D-6** | Explicit MCP operation allowlists & dynamic catalogue quarantine | Eliminate server-level MCP wildcards; every built-in/vendor server in `POLICY` uses explicit per-operation `frozenset[str]` grants (§4.3), and `_mcp_admitted_catalog` quarantines/denies any newly introduced or schema-changed tool appearing during remote `refresh_tools()` updates across `policy`, `owner_custom`, and `operator_config` servers until explicitly approved/reconnected. |
| **D-7** | Global model budget toggle (`set_budget_mode`) | Granted to `{speda}` only (owner Settings UI / API unaffected). |
| **D-8** | Affected existing automations / mail-watches | Fail closed (`mail_disconnected` or `authorization_denied`); report any affected definitions for owner reassignment without silent mutation or deletion. |
| **D-9** | Default-deny posture vs. owner-configured custom MCPs | All code/dynamic capabilities and `grant_source="policy"` MCPs default to deny; `owner_custom` (default `['speda']`) and `operator_config` MCPs honor validated owner grants pinned to their initial admitted tool fingerprints. |
| **D-10** | Scratch container execution (`run_command`, `deliver_file`) | Granted to `{speda, ultron, optimus, friday, scourge, orion}`; denied to `{atomix, sentinel}`. |
| **D-11** | Tier-3 adapters & active security target authorization | `deep_research` (`read_only=True`) → `{speda, ultron, optimus, friday, scourge, sentinel}`; `security_analysis` (Shannon, `read_only=False`) → `{scourge}` **plus** mandatory owner-originated interactive request naming the target **and** match in `settings.security_authorized_targets` (default empty = deny all). `ChatTurns.start()` enforces full `speda` authority. |
| **D-12** | Unconditional local incident auditing & turn continuity | `IncidentJournal` (`incidents.sqlite3`) is initialized unconditionally at startup regardless of `damage_control_enabled`, paid LLM analysis, or Telegram configuration; denials write `status="recorded"` locally (zero receipts, zero LLM calls, zero Telegram/FCM side effects), return `is_error: True` `tool_result` blocks, and abort on the 4th denial/turn (`role_boundary_repeated`). |

---

## 10. Final handoff instructions for Gemini Neon

1. **Verify baseline**: Confirm `git rev-parse HEAD` is `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` and working tree contains only `docs/optimization/` files before starting.
2. **Branch & implement**: Create branch `opt-01-role-boundaries` (or commit on the owner-designated working branch with prefix `OPT-01:`). Implement §5 strictly within §8.1 scope boundaries. Do **not** push or deploy unless instructed by the owner.
3. **Verify**:
   - Run `tests/test_permission_matrix.py`, `tests/test_role_boundaries.py`, and the full regression suite using `C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe` with `PYTHONDONTWRITEBYTECODE=1 -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01"`.
   - Run `scripts/audit_integration.py --scratch "$env:TEMP\speda-audit"` to update `docs/integration/capabilities.json` and verify only `skills[*].agents` changed per §4.
   - Verify `git status --short -uall` shows zero `__pycache__`, `.pytest_cache`, or scratch artifacts.
4. **Submit implementation report for Phase 4 review**:
   - Write `docs/optimization/reports/OPT-01-implementation.md` recording: commit SHA(s); created/modified files; any modified existing tests with justification; exact test commands and pass/fail counts; `GET /admin/evals/behavior-config` (`version: 4`) snapshot excerpt; `capabilities.json` diff summary; and any flagged automations (`D-8`).
   - Update `docs/optimization/ROADMAP.md` §0.3 `OPT-01` status from `APPROVED_FOR_IMPLEMENTATION` to `IN_REVIEW` with report link.
