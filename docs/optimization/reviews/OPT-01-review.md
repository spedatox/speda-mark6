# OPT-01 Independent Technical Verification — Runtime Enforcement of Agent Role Boundaries

| Field | Value |
|:--|:--|
| **Assignment** | `OPT-01` — Mark VI: Runtime enforcement of agent role boundaries (P0) |
| **Governing Specification** | [OPT-01-agent-role-boundaries.md](../specs/OPT-01-agent-role-boundaries.md) (Rev 3 — Final Approved) |
| **Binding ADRs** | [DECISIONS.md](../DECISIONS.md) (`ADR-002`, `ADR-007`, `ADR-008`, `ADR-009`) |
| **Implementation Branch** | `opt-01-role-boundaries` |
| **Audited Baseline Commit** | `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` |
| **Reviewed Implementation Commit** | `feced55ecd1b13d91675b25967b28e4459c0c051` |
| **Reviewed Documentation Commit** | `48b3b40ac869296714c806e20adc7e5be63384ac` |
| **Implementation Report** | [OPT-01-implementation.md](../reports/OPT-01-implementation.md) |
| **Review Date** | 2026-12-03 |
| **Final Verdict** | **CHANGES REQUIRED** |

---

## 1. Executive Summary & Final Verdict

**Verdict: `CHANGES REQUIRED`**

Gemini Neon's implementation establishes a clean, well-structured runtime authorization architecture that satisfies the majority of OPT-01 Rev 3:
- The centralized eight-agent `POLICY` in `app/profiles/permissions.py` matches the approved Rev 3 permission matrix (§4.1–§4.4) **100% cell-for-cell** across all 8 personas, all 73 Tier-1 skills, Tier-0 `Task`, all 17 Tier-2 built-in/vendor MCP & REST servers (explicit `frozenset[str]` per-operation allowlists, zero wildcards), both Tier-3 adapters, all 7 `ACTION_RULES`, and `RESOURCE_PREFIX_RULES` for `hisar`.
- Pre-receipt validation (`_authorize_call()` before `ToolExecutionReceipt(status="started")`), orchestrator preflight batch handling and 4-denial/turn `role_boundary_repeated` termination, delegation provenance (`originating_agent_id`), Hisar vault path-prefix confinement and ancestor directory filtering, configurable `NotificationGate` with separate non-competing reminder/infrastructure channels, unconditional `IncidentJournal` startup (`status="recorded"`), `GET /admin/evals/behavior-config` (`version: 4`), Rule 10 persona-literal isolation, and §8.1 scope boundaries are all properly implemented and verified.
- Independent execution of the full repository test suite on commit `48b3b40ac869296714c806e20adc7e5be63384ac` yielded **893 passed, 111 skipped, 2 failed**, and both failures (`WeasyPrint` missing `libgobject-2.0-0` on Windows) were independently reproduced on the unmodified `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` baseline (**zero regressions** introduced by OPT-01).

However, independent code inspection and runtime reproduction identified **two substantive defects/omissions** against Rev 3 §3.2 / §5.2 / `AC-2` and **two security/test hardening gaps** that must be corrected before OPT-01 can be marked `APPROVED`:

1. **[HIGH — Security & Spec Deviation, `AC-2` / §3.2 Barrier 2 / §5.2]** **`admitted_tools` fingerprints are not persisted across restarts for `owner_custom` MCP connections.** `CapabilityRegistry._mcp_admitted_catalog` pins remote tool fingerprints only in process memory during `register_mcp()`. `ConnectionManager.save()` / `reconnect()` / `startup()` (`app/services/connections.py`) never persist or reload `admitted_tools: dict[str, str]` in `connections.json`. If a remote `owner_custom` MCP server (where `allowed_tools` defaults to `None`) introduces a new privileged or mutating operation and Mark VI restarts, `ConnectionManager.startup()` re-snapshots the modified remote catalogue as the new baseline and silently admits the unreviewed operation without owner re-approval.
2. **[MEDIUM — Functional Defect, §3.2 Barrier 1 / §5.1–§5.2]** **`settings.mcp_approved_tools` operator overrides are silently stripped in every real `Coordinator` and `ChatTurns` turn.** `RegistryPolicy(settings)` merges `mcp_approved_tools` into `self._grants`, but `ProfileRegistry`, `Coordinator`, `ChatTurns.start()`, and `BehaviorConfiguration` construct `context.authority` from module-level `grant_for(aid)` (`POLICY[aid]`, which ignores `mcp_approved_tools`). `CapabilityRegistry._grant(context)` then computes `pinned.intersect(resolved)`, intersecting `context.authority` against `policy.resolve(context)` and stripping every operator-approved MCP override (`REAL_CTX_ALLOWS_OVERRIDE == False`). `OAuthService.connect_vendor()` also omits `mcp_approved_tools[server]["read_only"]`.
3. **[MEDIUM — Security Hardening, `AC-5` / §3.4.2]** **Wildcard TLD matching in `security_authorized_targets` and missing `PUT /config` validation.** `_match_authorized_entry()` (`app/profiles/permissions.py:846-850`) checks `len(suffix) > 2`, which allows single-label TLD wildcards such as `*.com` (`suffix = ".com"`, `len == 4`) or public suffixes to match every `.com` domain on the internet, and `Configuration.validate()` (`app/services/configuration.py`) does not validate `security_authorized_targets` entries on save.
4. **[LOW-MEDIUM — Quarantine Reason Fidelity & Test Coverage Gaps, §3.2 / §6.1–§6.3]** `_authorize_call()` collapses schema-mutated MCP tools (`mcp_schema_changed`, §3.2 line 110) into `mcp_unapproved_dynamic_tool`, and several explicit test scenarios mandated by §6.1–§6.3 (full 8-agent snapshot equality in `test_permission_matrix.py`, `TaskRunner` inline/background + worker MCP read/write filtering in Surface 5, `ConnectionManager.save` + restart + policy-server quarantine in Surface 6, and full `normal`+`high` exhaustion + `Reminders.tick` non-starvation in §6.3.3) were abbreviated.

---

## 2. Reviewed Commits & Scope Compliance

- **Baseline commit**: `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` (`main` / `origin/main`)
- **Implementation commit**: `feced55ecd1b13d91675b25967b28e4459c0c051` (37 files changed, 3,129 insertions, 332 deletions)
- **Documentation commit**: `48b3b40ac869296714c806e20adc7e5be63384ac` (4 files changed, 1,202 insertions)
- **Combined diff (`555f96f..48b3b40`)**: 41 files changed, 4,331 insertions, 332 deletions.
- **Forbidden-scope audit (§8.1)**:
  - `forge/`, `packages/{heartbreaker,striker,speda-go}/`, `.github/workflows/`, `scripts/deploy_*`, `scripts/orion_host_ops.py`, `app/middleware/auth.py`: **0 changes** (verified).
  - `app/services/iacon_*` and memory modules (`memory_store.py`, `memory_runtime.py`, `semantic_index.py`, `history_lookup.py`, `episodic_cortex.py`): **0 changes** (verified).
  - `app/profiles/characters/*.md`: **0 changes** (verified).
  - Reference checkouts `../first` and `../final`: **clean / untouched** (verified via `git -C ../first status --short` and `git -C ../final status --short`).
  - Repository hygiene: **zero** `__pycache__`, `.pytest_cache`, or scratch artifacts in working tree.

---

## 3. Acceptance Criteria Compliance Matrix

| ID | Acceptance Criterion (Rev 3 §6.5) | Status | Verification Evidence & Notes |
|:--:|:--|:--:|:--|
| **AC-1** | Default-deny `POLICY` in `app/profiles/permissions.py` matches §4.1–§4.4 verbatim (including `D-4` Atomix `reminders` `A`, explicit MCP tool sets with zero wildcards, and §4.2.1 Hisar prefixes) | **PASS** | Independently verified cell-by-cell via audit script across all 8 personas, 73 skills, `Task`, 2 adapters, 17 MCP/REST servers, 7 `ACTION_RULES`, `RESOURCE_PREFIX_RULES`, and `worker_roles` (`TOOL_MISMATCHES=[]`, `MCP_SERVER_MISMATCHES=[]`, `EXACT_CELL_MATRIX_VERIFIED=True`). *(Note: expand `test_permission_matrix.py` to assert full `snapshot()` equality per §6.1.1 — see CA-4.)* |
| **AC-2** | Dynamically added or schema-mutated remote MCP tools are quarantined and denied by default across `policy`, `owner_custom`, and `operator_config` connections | **FAIL (Partial)** | In-memory `_mcp_admitted_catalog` quarantines live `refresh_tools()` additions/mutations, **but**: (1) `owner_custom` `admitted_tools` fingerprints are not persisted in `connections.json` across restarts (§3.2 / §5.2); (2) `settings.mcp_approved_tools` overrides are stripped by `pinned.intersect(resolved)` in real turns; (3) `mcp_schema_changed` reason is collapsed into `mcp_unapproved_dynamic_tool`. See **F-1, F-2, F-3**. |
| **AC-3** | SPEDA retains executive coordination and full delegation while holding zero specialist execution privileges | **PASS** | Verified in `permissions.py:375-431` and `test_permission_matrix.py:130-167`: SPEDA holds `collaborate`, `Task`, `project_delegate`, all 6 Legion roles, and `autobot`/`decepticon`/`forge_reviewer`, with zero specialist tools (`system_ops`, `start_github_project`, `security_analysis`, `solus_accounting`, academic mutations, `generate_daily_training_program`, 12 OSINT tools, `github`/`playwright`/`cve_intelligence`/`alpha_vantage` MCP, or `news_watch` writes). |
| **AC-4** | Hisar enforces per-persona path prefixes (`list` ancestor filtering, `read`/`deposit` confinement, traversal rejection) while preserving `/Speda` & `/Forge` write limits and workspace picker compatibility | **PASS** | Verified in `authority.py:12-35, 115-177`, `hisar.py:132, 180-188`, `permissions.py:85-92`, `test_role_boundaries.py:492-527`, and full pass of existing `test_hisar_skill.py`. Null bytes, backslashes, relative paths, and `..` segments rejected; `entries()` preserved for owner `/hisar/dirs` UI. |
| **AC-5** | `security_analysis` requires `scourge` + owner-originated interactive request naming the target + explicit match in `settings.security_authorized_targets` | **PARTIAL** | Persona restriction, default-empty fail-closed allowlist, RFC1918/loopback/link-local/internal-service exact-match guard, interactive `triggered_by=="user"` / `owner_collaboration` check, and `owner_root_message` substring check all work and are enforced in both `CapabilityRegistry` and `ShannonAdapter`. **However**, `_match_authorized_entry()` accepts single-label TLD wildcards (e.g., `*.com`) and `Configuration.validate()` does not validate `security_authorized_targets` syntax on save. See **F-4**. |
| **AC-6** | Delegated operations (`collaborate`, Legion `Task`, Forge `project_delegate`) preserve `originating_agent_id` + `agent_id`, scope, root budgets, and owner-approval gates | **PASS** | Verified in `coordination.py:759-790`, `task_runner.py:59-61`, `projects.py:263-272, 589`, `registry.py:462-489, 515-519`, and `damage_control.py:34-38`. Callee runs under `pinned ∩ current_grant` with `triggered_by="agent"`; owner-only gates in `onyx`, `manage_automations`, `reminders`, `start_github_project`, `record_decision`, and `project_release` remain intact. |
| **AC-7** | `NotificationGate` enforces configurable `Settings` rate/dedupe/urgency defaults on agent notification skills without blocking deterministic reminder/medication ticks or critical infrastructure alerts | **PASS** | Verified in `notification_gate.py`, `notifications.py`, `telegram.py`, `delivery.py`, and `reminders.py`. Only `NotificationsSkill` and `Deliveries.manual()` invoke `NotificationGate`; `Reminders.tick`, `Deliveries.enqueue_run`, `Deliveries.security_fallback`, `send_attendance_ask`, and `TelegramFollowups.send_due` bypass `NotificationGate` and retain their own `dedupe_key` / `cycle_id` / `incident_id` idempotency. *(Expand §6.3.3 test to also exhaust `high` and run `Reminders.tick` — see CA-4.)* |
| **AC-8** | `IncidentJournal` records `status="recorded"` violations unconditionally regardless of `damage_control_enabled`, paid LLM analysis, or Telegram settings, with zero `ToolExecutionReceipt` rows and zero external side effects on denials | **PASS** | Verified in `main.py:20-35, 82-102`, `registry.py:508`, `incident_journal.py`, and `routers/incident_journal.py`. `IncidentJournal` is always created on `app.state.damage_control_journal`; `_authorize_call()` runs before `ToolExecutionReceipt(status="started")`; `status="recorded"` rows are visible in `JournalView` (`GET /iacon/hall-of-records/incidents`) and ignored by `IncidentJournal.next()`. |
| **AC-9** | `GET /admin/evals/behavior-config` (`version: 4`) exposes the complete policy, resource/target rules, and running notification settings while retaining `v3` compatibility | **PASS** | Verified in `behavior_config.py:40-137` and `tests/test_behavior_config.py`. All `v3` keys preserved; `version: 4` adds `default_posture`, `authority_policy_revision`, `authority_by_agent`, `action_rules`, `resource_prefix_rules`, `server_agents`, `security_target_scope_configured`, and `notification_policy`. *(Note: once F-2 is fixed, `authority_by_agent` should reflect `registry.policy` grants if `mcp_approved_tools` is active.)* |
| **AC-10** | Zero persona-name literals added in `app/core/` or `app/services/notification_gate.py`; full existing test suite passes; regenerated `docs/integration/capabilities.json` matches §4; `ADR-009` indirect memory boundary documented | **PASS** | Rule 10 verified across `app/core/*.py`, `app/schemas/authority.py`, and `app/services/notification_gate.py` (0 new literals). Full regression suite verified (`893 passed, 111 skipped, 0 OPT-01 regressions`). `ADR-009` documented in `docs/ORCHESTRATION.md`. *(Minor inaccuracy in implementation report's description of `capabilities.json` diff noted in §6.)* |

---

## 4. Independent Test Execution Results

### 4.1 Complete Regression Suite on Final Commit (`48b3b40ac869296714c806e20adc7e5be63384ac`)

Executed independently during Phase 4 review:

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" -m pytest -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01-phase4-review" -q
```

- **Duration**: `1062.48s` (`0:17:42`)
- **Summary**: **`893 passed, 111 skipped, 2 failed, 2 warnings`**
- **Failures**:
  1. `tests/test_atomix_reports.py::test_real_atomix_pdf_has_original_template_and_turkish_text` — `OSError: cannot load library 'libgobject-2.0-0': error 0x7e`
  2. `tests/test_document_integration.py::test_native_document_generation_delivery_and_reload[pdf]` — identical WeasyPrint `libgobject-2.0-0` Windows host library absence (`[docx]` and `[pptx]` passed).

### 4.2 Independent Baseline Verification of WeasyPrint GTK Failures (`555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1`)

Exported a clean archive of unmodified baseline commit `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1` to `$env:TEMP\speda-baseline-555f96f` via `git archive` and ran both failing PDF tests against the same Python environment:

```powershell
git archive --format=tar --output "$env:TEMP\speda-base.tar" 555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1
# Executed pytest on tests/test_atomix_reports.py and tests/test_document_integration.py[pdf]
```

- **Baseline Result**: **`2 failed in 9.20s`** with the exact same `cannot load library 'libgobject-2.0-0': error 0x7e` error.
- **Conclusion**: Confirmed pre-existing Windows host GTK/Pango native library absence (WeasyPrint runs inside the Linux container in production). **Zero test regressions were introduced by OPT-01.**

---

## 5. Security & Architectural Findings

### 5.1 Substantive Defects Requiring Correction

#### F-1 (High — Security & Spec Deviation): Missing `admitted_tools` persistence across restarts for `owner_custom` MCP connections
- **Spec Reference**: Rev 3 §3.2 Barrier 2 (line 107), §5.2 (`services/connections.py`, line 317), `ADR-002.3`, `AC-2`.
- **Finding**: Spec §3.2 and §5.2 explicitly require `ConnectionManager.save` and `ConnectionManager.reconnect` to persist `admitted_tools: dict[str, str]` (`{tool_name: fingerprint(definition)}`) in `connections.json` for `owner_custom` connections and verify/restore that baseline on startup. In commit `feced55`, `app/services/connections.py` only added `grant_source='owner_custom'` and imported `AGENTS`. `CapabilityRegistry.register_mcp()` (`app/core/registry.py:105-107`) computes `_mcp_admitted_catalog` freshly from `client._tools` on every startup.
- **Security Impact**: Because `CustomConnection.allowed_tools` defaults to `None` (`app/services/connections.py:30`), if a previously approved remote `owner_custom` MCP server introduces a new privileged or mutating tool (or alters an existing tool's schema) and Mark VI restarts, `ConnectionManager.startup()` registers the server and treats the altered remote catalogue as admitted — bypassing Owner Correction 2 across restarts.

#### F-2 (Medium — Functional Defect): `settings.mcp_approved_tools` overrides are stripped by `AuthorityGrant.intersect()` in real turns
- **Spec Reference**: Rev 3 §3.2 Barrier 1 (line 104), §5.1 (`RegistryPolicy`), §5.2 (`config.py`, `configuration.py`).
- **Finding**: Independently reproduced via Python harness:
  - `RegistryPolicy(cfg)` (`app/profiles/permissions.py:949-969`) merges `parse_approved_mcp_tools(cfg.mcp_approved_tools)` into `self._grants[aid].mcp`.
  - However, `ProfileRegistry` (`app/profiles/registry.py:141`), `Coordinator` (`app/services/coordination.py:767-769`), `ChatTurns.start()` (`app/services/chat_turns.py:47`), and `BehaviorConfiguration.snapshot()` (`app/services/behavior_config.py:57`) all obtain `authority` from module-level `grant_for(aid)` (`POLICY[aid]`), which does not include `mcp_approved_tools`.
  - When `CapabilityRegistry._grant(context)` (`app/core/registry.py:149-153`) computes `pinned.intersect(resolved)`, set intersection (`pinned.mcp[s] & resolved.mcp[s]`) strips every operator-approved override (`BARE_CTX_ALLOWS_OVERRIDE=True`, `REAL_CTX_ALLOWS_OVERRIDE=False`).
  - Additionally, `OAuthService.connect_vendor()` (`app/services/oauth.py:179`) does not merge `overrides.get(name, {}).get("read_only", frozenset())` into `client.read_only_tools` (unlike `app/mcp/servers.py:222-223`).

#### F-3 (Low-Medium — Diagnostic Fidelity): Schema-mutated MCP tools report `mcp_unapproved_dynamic_tool` instead of `mcp_schema_changed`
- **Spec Reference**: Rev 3 §3.2 Barrier 2 (lines 109–110).
- **Finding**: `_mcp_quarantined(name)` (`app/core/registry.py:155-167`) returns a single `bool` for both newly introduced tool names (`original not in admitted`) and schema-mutated tools (`admitted[original] != fingerprint(definition)`), and `_authorize_call()` (`registry.py:409`) labels both with `reason="mcp_unapproved_dynamic_tool"`. Returning distinct reasons (`"mcp_unapproved_dynamic_tool"` vs. `"mcp_schema_changed"`) preserves accurate forensic distinction in `IncidentJournal`.

#### F-4 (Medium — Security Hardening): TLD wildcard acceptance in `_match_authorized_entry` and missing `PUT /config` validation for `security_authorized_targets`
- **Spec Reference**: Rev 3 §3.4.2, `AC-5`, Owner Correction 7.
- **Finding**:
  1. In `app/profiles/permissions.py:846-850`, `_match_authorized_entry()` accepts any wildcard `*.<suffix>` where `len(suffix) > 2`. An entry such as `*.com` (`suffix = ".com"`, `len == 4`) or `*.org` matches **every `.com` / `.org` domain on the public internet** rather than requiring a registrable multi-label domain (at least two dots in `suffix`, e.g. `*.example.com`, and disallowing IP-literal suffixes).
  2. In `app/services/configuration.py:90-93`, `Configuration.validate()` validates `mcp_approved_tools` via `parse_approved_mcp_tools(value)`, but performs **no** validation on `security_authorized_targets` (allowing malformed URLs like `https://example.com`, bare `*`, or `*.com` to be saved via `PUT /config` without an immediate `422` configuration error).

---

### 5.2 Audit of Specific Review Focus Areas

#### Review Requirement 5 — Preservation of Owner-Authorization & Security Safeguards
- **Verified intact**:
  - `OnyxSkill.execute()` (`app/skills/onyx.py:49-60`): `delete` still requires `context.triggered_by == "user"` and regex match on the admitted `user_message` `RoomEvent`.
  - `AutomationsSkill.execute()` (`app/skills/automations.py:28-29`): all mutations still require `context.triggered_by == "user"` and non-worker role.
  - `RemindersSkill.execute()` (`app/skills/reminders.py:28-44`): `answer` requires `context.triggered_by == "user"`; non-user `ask` requires a matching active `proactive_ask` `Automation` row bound to `automation_key` and `content_version`.
  - `StartGitHubProjectSkill.available()` (`app/skills/collaboration.py:84-97`): requires `optimus`, `triggered_by == "user"`, interactive 1:1 Optimus room, unbound project, and non-budget mode.
  - `DecisionSkill` (`app/skills/collaboration.py:213-221`) & `ProjectReleaseSkill` (`240-252`): agent `accepted` disposition still downgrades to `recommended`, and `project_release` still prepares a release plan requiring separate owner approval hash.
  - `HisarSkill._deposit()` (`app/skills/hisar.py`): server-side `/Speda` & `/Forge` write confinement and non-overwrite behavior remain intact underneath the new per-persona `resource_prefixes` gate.

#### Review Requirement 6 — Investigation of Conditional `registry.policy` Behavior in `ChatTurns.start()`
- **Inspected Code**: `app/services/chat_turns.py:46-55` and `app/main.py:98-102, 166, 205, 247`.
- **Analysis**:
  - In `ChatTurns.start()`, `enforced = getattr(getattr(self.orchestrator, "_registry", None), "policy", None) is not None` controls whether `allowed_tools=grant.tools` is set alongside `authority=grant`.
  - In production (`app/main.py`), `RegistryPolicy(settings)` is instantiated synchronously on line 100 and passed directly into `CapabilityRegistry(..., policy=RegistryPolicy(settings), audit=_audit_role_boundary)` **before** `AgentOrchestrator` (line 205) or `ChatTurns` (line 247) is constructed and **before** FastAPI's `lifespan` yields to serve traffic.
  - If `RegistryPolicy(settings)` fails (for example, due to a malformed `MCP_APPROVED_TOOLS` environment variable), `application_lifespan` raises immediately during startup, `lifespan` logs `backend_lifespan_error` and re-raises, and **uvicorn refuses to start** — zero HTTP or WebSocket requests can be served.
  - Thus, missing or failed policy initialization **cannot** result in unrestricted production execution; `enforced` is `False` exclusively in unit tests that construct a bare `CapabilityRegistry(memory.sessions)` without `policy` to test transport/receipt mechanics with synthetic skills (e.g., `Lookup` in `tests/test_provider_integration.py`).
  - **Defence-in-depth note**: Line 166 of `app/main.py` (`assert registry.policy is not None and registry.audit is not None`) uses a Python `assert` statement, which would be stripped if Python were ever invoked with `-O` (`PYTHONOPTIMIZE=1`). Replacing that `assert` with an explicit `if registry.policy is None or registry.audit is None: raise RuntimeError(...)` is recommended alongside the required changes (see **CA-5**).

#### Review Requirement 7 — Audit of Modified & New Test Assertions
- **Existing tests**: Only one existing test file was modified (`tests/test_behavior_config.py:39-43`), which **added** five new `version == 4` assertions without removing or relaxing any existing assertion.
- **New OPT-01 tests**:
  - In `test_role_boundaries.py:134-137`, checking `res2["status"] in {"failed", "reconciling"}` and `sum(inc["occurrences"] for inc in listed2["incidents"]) >= 5` accurately reflects `Coordinator.execute()` (`app/services/coordination.py:1128-1154`, which transitions mid-turn `ProviderError` runs other than `global_concurrency` to `"reconciling"` and emits a `run_stopped` `RoomEvent` with `error_code="role_boundary_repeated"`) and `IncidentJournal`'s fingerprint grouping (`occurrences == 5` across 1 + 4 denials). However, the test should also explicitly assert the `run_stopped` `RoomEvent` carries `"error_code": "role_boundary_repeated"` so termination cause is verified directly, not only via incident count.
  - In `test_permission_matrix.py:252-257`, `baseline_allowed` permits 1 pre-existing persona literal each in `core/context.py`, `core/orchestrator.py`, `core/registry.py`, and `core/session_manager.py` (all verified present at `555f96f`). Zero new literals were added.
  - Test coverage omissions against §6.1–§6.3 are detailed in **CA-4** below.

#### Advisory Defence-in-Depth Observation (Non-blocking for OPT-01)
- **`SystemOpsSkill` implicit action inference (`app/skills/system_ops.py:88-103`)**: When `action` is `"status"` or omitted, `SystemOpsSkill.execute()` infers `"exec"` / `"write_file"` / `"read_file"` if `command` or `path` is present in `args`. In OPT-01 this is safe because only `orion` holds `system_ops` (with `all_actions`). Before any future assignment (`OPT-04` / `OPT-16`) ever grants read-only `system_ops` (`ACTION_RULES["system_ops"].reads`) to another persona, `SystemOpsSkill` (or `ACTION_RULES`) must forbid `command`/`path`/`content` when `action == "status"`.

---

## 6. Specification Deviations & Report Discrepancies

1. **Missing persistent `admitted_tools` in `connections.json`** (`app/services/connections.py` vs. Spec §3.2 & §5.2) — see **F-1**.
2. **`mcp_approved_tools` stripped by `AuthorityGrant.intersect()` in `Coordinator`/`ChatTurns`/`ProfileRegistry`** (`app/profiles/registry.py`, `app/services/coordination.py`, `app/services/chat_turns.py` vs. Spec §3.2 & §5.1–§5.2) — see **F-2**.
3. **Collapsed MCP schema-mutation quarantine reason** (`app/core/registry.py:409` vs. Spec §3.2 line 110) — see **F-3**.
4. **Abbreviated verification test scenarios** (`tests/test_permission_matrix.py`, `tests/test_role_boundaries.py` vs. Spec §6.1.1, §6.2.5, §6.2.6, §6.3.3) — see **CA-4**.
5. **Implementation report inaccurate diff description (`OPT-01-implementation.md` §1.2 & §2.3)**: The report states `docs/integration/capabilities.json` changed *"exclusively `skills[*].agents` lists"*. Independent structural diff against `555f96f` showed `scripts/audit_integration.py` also updated `native_routes` (`210` → `274`), 15 `routes[*].status` entries (`pending` → `mounted_contract_unverified` for `/library/*`, `/media/proxy`, `/projects/*`), `registered_skill_count` (`61` → `72`), `system_ops` (`pending` → `registered_unverified`), and `product_acceptance.native_tree_sha256`. All active skills' `agents` lists match `POLICY` (with `legion_*` showing `[]` in unbound audit context, matching baseline behavior); the route/count updates are benign catch-up from prior commits, not regressions, but must be described accurately in the updated implementation report.

---

## 7. Remaining Risks

1. **Indirect sensitive-data exposure via shared memory (`ADR-009`)**: As explicitly approved and documented in `docs/ORCHESTRATION.md`, `memory_lookup`, `search_history`, and foreground `MemoryRuntime.prepare()` remain shared across personas in OPT-01; domain-aware memory scoping is tracked for the Iacon assignments (`OPT-02` / `OPT-03`).
2. **Hisar folder-level granularity**: Vault isolation operates on normalized POSIX path prefixes over Mark VI's shared deployment `X-Hisar-Token`; files placed inside a shared prefix (such as `/Speda` or `/Projects`) are readable by all personas granted that prefix.
3. **In-memory `NotificationGate` window**: Sliding-window rate-limit counters live on `app.state.notification_gate` and reset on process restart (acceptable for anti-spam throttling; deterministic reminders and security alerts retain SQLite/PostgreSQL `Delivery.dedupe_key` persistence).

---

## 8. Required Corrective Actions (for Gemini Neon)

Before resubmitting OPT-01 for re-verification, complete the following targeted fixes on `opt-01-role-boundaries`:

- **CA-1 (Fix F-1 — Persist `admitted_tools` for `owner_custom` MCP connections across restarts)**:
  - In `app/services/connections.py` and `app/core/registry.py`:
    1. Allow `CapabilityRegistry.register_mcp(client, *, admitted_catalog: dict[str, str] | None = None)` (or an attribute `client.admitted_tools`) so that when `admitted_catalog` is supplied (e.g., loaded from `connections.json` on `ConnectionManager.startup()`), `_mcp_admitted_catalog[client.server_name]` uses the stored owner-approved `{tool_name: schema_fingerprint}` map instead of blindly trusting whatever `client._tools` returned on boot.
    2. On `ConnectionManager.save()` (when `connected` is `True`) and `ConnectionManager.reconnect()` (when `connected` is `True` for a custom connection), capture `{t["name"]: fingerprint(t) for t in client._tools}` and persist `admitted_tools` in `connections.json` (preserving `old.get("admitted_tools")` when saving metadata edits when disconnected or disabled, and stripping/accepting `admitted_tools` cleanly in `CustomConnection` / `save()`).
    3. Verify that if a remote `owner_custom` MCP server adds a new tool or mutates a tool's schema while Mark VI restarts, `ConnectionManager.startup()` quarantines the unapproved/mutated tool until the owner explicitly runs `save` or `reconnect`.

- **CA-2 (Fix F-2 — Ensure `settings.mcp_approved_tools` works end-to-end in real turns)**:
  - Ensure `Coordinator` (`app/services/coordination.py`), `ChatTurns.start()` (`app/services/chat_turns.py`), `ProfileRegistry` (`app/profiles/registry.py`, or `registry.policy` resolution), and `BehaviorConfiguration.snapshot()` (`app/services/behavior_config.py`) resolve effective grants incorporating `settings.mcp_approved_tools` (rather than intersecting against raw `POLICY` without overrides and stripping them), while preserving monotonic narrowing (`pinned ∩ current`) across run admission.
  - Also include `parse_approved_mcp_tools(getattr(settings, "mcp_approved_tools", "{}")).get(name, {}).get("read_only", frozenset())` in `OAuthService.connect_vendor()` (`app/services/oauth.py:179`) to match `app/mcp/servers.py:222-223`.

- **CA-3 (Fix F-3 & F-4 — Quarantine reason fidelity & `security_authorized_targets` validation)**:
  - In `app/core/registry.py`, distinguish `"mcp_unapproved_dynamic_tool"` (tool name not in `_mcp_admitted_catalog[server]`) from `"mcp_schema_changed"` (tool name present in `_mcp_admitted_catalog[server]` with a different schema fingerprint) in `AuthorizationDenied.reason`.
  - In `app/profiles/permissions.py` (`_match_authorized_entry` / validator helper), reject single-label TLD wildcards such as `*.com` (require at least two non-empty labels after `*.`, e.g. `*.example.com`, and reject IP-literal wildcards), and validate `security_authorized_targets` entries in `Configuration.validate()` (`app/services/configuration.py`) so invalid entries (bare `*`, `*.com`, URLs with schemes/paths, invalid CIDRs) fail immediately with HTTP `422` on `PUT /config`.

- **CA-4 (Complete Spec §6.1–§6.3 Test Scenarios)**:
  - `tests/test_permission_matrix.py`: Assert complete `grant_for(aid)` (`tools`, `actions`, `mcp`, `worker_roles`, `resource_prefixes`) equality for all 8 personas against the Rev 3 §4 tables (not just subset spot-checks).
  - `tests/test_role_boundaries.py`:
    - Surface 1: Assert the emitted `run_stopped` `RoomEvent` on the 4-denial turn carries `error_code == "role_boundary_repeated"`.
    - Surface 2 / F-2: Add an end-to-end `Coordinator` + `ChatTurns` test proving an operator-configured `settings.mcp_approved_tools` entry is discoverable and executable by the authorized persona in a real room/chat turn (and still denied to unauthorized personas).
    - Surface 5: Exercise `TaskRunner` (`inline` and `background=True`) under `RegistryPolicy`, verifying worker MCP read-only availability (`filesystem`/`github`/`notion` reads) vs. MCP write denial, `archivist` confinement to `memory_lookup`, and `worker_depth` blocking nested delegation.
    - Surface 6: Exercise `ConnectionManager.save()` + simulated restart (`ConnectionManager.startup()` on a fresh `CapabilityRegistry`) proving an `owner_custom` server (`allowed_tools=None`) that adds a new tool or mutates a schema across restart has that tool quarantined (`mcp_unapproved_dynamic_tool` / `mcp_schema_changed`) until `ConnectionManager.reconnect()`, plus dynamic quarantine on a `policy` server.
    - §6.3.3: Exhaust **both** `normal` and `high` `NotificationGate` buckets, then verify both `Reminders.tick` and `Deliveries.security_fallback` succeed immediately.
    - §3.4.2 / CA-3: Add tests proving `*.com` and malformed `security_authorized_targets` entries are rejected by both `validate_security_target` and `Configuration.validate()`.

- **CA-5 (Minor Hardening & Report Accuracy)**:
  - Replace `assert registry.policy is not None and registry.audit is not None` in `app/main.py:166` with an explicit `if registry.policy is None or registry.audit is None: raise RuntimeError(...)` so `-O` bytecode optimization cannot elide the startup check.
  - Update `docs/optimization/reports/OPT-01-implementation.md` with the new commit SHA, updated test results, and an accurate summary of the `docs/integration/capabilities.json` diff.

---

## 9. Deployment Readiness Assessment

- **Current State**: **NOT READY FOR DEPLOYMENT** pending completion and re-verification of **CA-1 through CA-5**.
- **Database / Migration Impact**: None (SQLite `incidents.sqlite3` and PostgreSQL schema require zero migrations).
- **Configuration Compatibility**: Backward-compatible defaults (`notification_*` defaults active immediately; `security_authorized_targets=""` fails closed; `mcp_approved_tools="{}"`). Existing `connections.json` files without `admitted_tools` should gracefully bootstrap `admitted_tools` on first migration/reconnect or quarantine safely per **CA-1** (note: for pre-existing `owner_custom` entries lacking `admitted_tools` on upgrade, clarify/handle initial migration cleanly while enforcing persisted `admitted_tools` whenever present — i.e., persist `admitted_tools` on `save`/`reconnect` and on initial legacy upgrade if absent, and strictly enforce stored `admitted_tools` on every subsequent startup).
- **Rollback Safety**: Single `git revert` cleanly restores baseline behavior without data loss.
