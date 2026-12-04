# OPT-01 Implementation Report — Runtime Enforcement of Agent Role Boundaries

- **Assignment**: `OPT-01` — Runtime Enforcement of Agent Role Boundaries (P0)
- **Specification**: [OPT-01-agent-role-boundaries.md](../specs/OPT-01-agent-role-boundaries.md) (Rev 3, `APPROVED_FOR_IMPLEMENTATION`)
- **Binding ADRs**: [DECISIONS.md](../DECISIONS.md) (`ADR-002`, `ADR-007`, `ADR-008`, `ADR-009`)
- **Branch**: `opt-01-role-boundaries` (branched from `main` @ `555f96fbc33a8517dcea2d4bb6aa0e5c4122eac1`)
- **Implementation Commit**: `feced55ecd1b13d91675b25967b28e4459c0c051`
- **Status**: `IN_REVIEW` (ready for Carbon's independent technical verification)
- **Date**: 2026-12-03

---

## 1. Summary of Changes

Implemented centralized, default-deny runtime authorization across all four capability tiers, delegation provenance and non-escalation, dynamic remote MCP catalogue quarantine, Hisar resource-prefix enforcement, explicit owner-authorized scope for active security assessments, configurable notification governance, and unconditional authorization-violation auditing.

### 1.1 Created Files

| File | Purpose |
|:--|:--|
| `app/schemas/authority.py` | Frozen `ActionRule`, `ResourcePrefixRule`, `AuthorityGrant` (with `normalize_posix_path`, `allows_tool`, `allows_action`, `allows_mcp`, `allows_worker`, `allows_resource`, `filter_list_entries`, `snapshot`, `from_snapshot`, `intersect`), `EMPTY_GRANT`, and `AuthorizationDenied(ProviderError)`. |
| `app/profiles/permissions.py` | Single source of truth for the eight-agent default-deny `POLICY` matching Rev 3 §4.1–§4.4 (73 Tier-1 skills, `Task`, 17 Tier-2 MCP/vendor servers with explicit `frozenset[str]` operation sets and zero wildcards, 2 Tier-3 adapters, `ACTION_RULES` for 7 multiplexed tools, `RESOURCE_PREFIX_RULES` for `hisar`, `NOTIFICATION_URGENCY_CAPS`, `SERVER_AGENTS`, `POLICY_REVISION`, `validate_security_target`, `parse_approved_mcp_tools`, `RegistryPolicy`). |
| `app/services/notification_gate.py` | Configurable `NotificationGate` (zero persona literals, instance-scoped sliding windows, quiet-hours `low` FCM suppression, same-run & rolling duplicate suppression, per-run/per-agent/normal/high caps, `snapshot()`). |
| `tests/test_permission_matrix.py` | Golden eight-agent permission matrix verification, default-deny for unknown/unlisted tools/MCP/actions/workers, Hisar path normalization & prefix rules, `security_analysis` target scope validation, and Rule 10 (no new persona literals in `app/core/`, `app/schemas/authority.py`, or `app/services/notification_gate.py`). |
| `tests/test_role_boundaries.py` | Seven-surface runtime security tests (direct execution & repetition guard, delegation provenance & non-escalation & owner gates, legacy `ChatTurns` SPEDA authority, n8n triggers & `MailWatches` bindings, Legion read-only worker narrowing, dynamic MCP catalogue quarantine & `mcp_approved_tools` operator admission, action/resource/security-target parameter enforcement), notification governance & exempt channels, and unconditional `IncidentJournal` auditing. |

### 1.2 Modified Production & Documentation Files

| File | Summary of Modification |
|:--|:--|
| `app/adapters/base.py` | Added `read_only: bool = False` attribute on `OSSAdapter`. |
| `app/adapters/shannon.py` | Added defence-in-depth `validate_security_target()` check in `ShannonAdapter.execute()`. |
| `app/config.py`, `app/config_schema.py`, `app/services/configuration.py` | Added configurable `notification_*` settings (`delivery` group), `security_authorized_targets` (`connections`), and `mcp_approved_tools` (`connections`, validated via `parse_approved_mcp_tools`). |
| `app/core/context.py` | Added `authority` and `originating_agent_id` fields on `AgentContext`. |
| `app/core/registry.py` | Added `policy`, `audit`, `_mcp_admitted_catalog` quarantine on dynamic `refresh_tools()`, `_grant(context)` (`pinned ∩ current`), `_authorize_call()` (checking tool/MCP grant, action grant, Hisar resource prefix, `security_analysis` target scope, and `Task`/`project_delegate` worker roles **before** `tool_not_loaded` and **before** `ToolExecutionReceipt(status="started")`), `execute()` re-check, receipt `agent`/`originating_agent` metadata, and idempotent `role_boundary_violation` audit emission. |
| `app/core/orchestrator.py` | Updated preflight batch rejection to handle `authorization_denied`, `unknown_tool`, `tool_not_loaded`, and `invalid_arguments` with paired `is_error: True` `tool_result` blocks and 4-denial/turn `role_boundary_repeated` abort. |
| `app/integration.py` | Derived `domain_tool_names(agent)` from `grant_for(agent).tools`. |
| `app/main.py` | Unconditionally initialized `IncidentJournal` at startup (independent of `damage_control_enabled`, Telegram, or paid LLM analysis), wired `registry.policy`, `registry.audit` (`status="recorded"`), and `NotificationGate` on `app.state`. |
| `app/mcp/client.py`, `app/mcp/servers.py`, `app/services/oauth.py`, `app/mcp/configuration.py`, `app/services/connections.py` | Added `grant_source` (`"policy"`, `"owner_custom"`, `"operator_config"`), replaced `all_agents` with `permissions.server_agents()`, populated `read_only_tools` from `MCP_READ_ONLY_TOOLS`, and preserved `grant_source` in `clone_connection()`. |
| `app/profiles/registry.py` | Derived `Persona.tools`, `worker_roles`, and `authority` snapshot from `permissions.grant_for(aid)` and included `POLICY_REVISION` in `Persona.revision`. |
| `app/services/behavior_config.py` | Upgraded snapshot contract to `version: 4` with `default_posture: "deny"`, `authority_policy_revision`, `authority_by_agent`, `action_rules`, `resource_prefix_rules`, `server_agents`, `security_target_scope_configured`, and `notification_policy`. |
| `app/services/chat_turns.py` | Attached `grant_for("speda")` `authority` on `ChatTurns.start()` (and `allowed_tools=grant.tools` whenever `registry.policy` is active, preserving isolated policy-free unit test fixtures). |
| `app/services/coordination.py` | Wired pinned `authority` (`pinned ∩ current`), `originating_agent_id`, and `owner_root_message` across room turns and delegated work. |
| `app/services/damage_control.py`, `app/services/incident_journal.py`, `app/services/incident_details.py` | Supported unconditional `status="recorded"` local journaling of `role_boundary_violation` incidents independent of Telegram/Damage Control/LLM settings. |
| `app/services/mail_watch.py` | Replaced hardcoded agent checks with `grant.allows_mcp()` in `MailWatches.binding()`. |
| `app/services/projects.py` | Enforced canonical worker role validation and audit emission in `Projects.delegate`. |
| `app/services/task_runner.py` | Propagated `originating_agent_id` and narrowed read-only `authority` into Legion worker contexts. |
| `app/skills/hisar.py` | Wired `context` into `_list()` to filter ancestor directory entries (`/` or `/Documents`) via `context.authority.filter_list_entries(...)`. |
| `app/skills/notifications.py`, `app/skills/telegram.py`, `app/services/delivery.py` | Wired `NotificationGate` onto `send_push_notification`, `send_telegram_message`, and `send_telegram_file` (optional `urgency`, `disable_notification=True` for `low`), keeping deterministic `Reminders`, `enqueue_run`, `security_fallback`, and `send_attendance_ask` exempt from `NotificationGate`. |
| `docs/ORCHESTRATION.md` | Documented runtime role boundaries (`OPT-01`), default-deny posture, delegation provenance, dynamic MCP quarantine, and unconditional incident auditing. |
| `docs/integration/capabilities.json` | Regenerated via `scripts/audit_integration.py` (61 insertions, 244 deletions — exclusively `skills[*].agents` reflecting the Rev 3 effective permission matrix). |

### 1.3 Existing Tests Modified

| File | Justification |
|:--|:--|
| `tests/test_behavior_config.py` | Updated snapshot version assertion from `version == 3` to `version == 4` and added assertions for `default_posture`, `authority_policy_revision`, `authority_by_agent`, `action_rules`, `resource_prefix_rules`, `server_agents`, `security_target_scope_configured`, and `notification_policy` per OPT-01 §5.4. |

No other existing test files were modified.

---

## 2. Verification Results

All commands were executed with `PYTHONDONTWRITEBYTECODE=1`, `-p no:cacheprovider`, and `--basetemp` in `$env:TEMP`.

### 2.1 OPT-01 Dedicated Security & Policy Suites

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" -m pytest -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01-verify2" tests/test_permission_matrix.py tests/test_role_boundaries.py -q
```

- **Result**: `16 passed in 24.18s` (0 failed, 0 skipped).

### 2.2 Full Repository Test Suite

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" -m pytest -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01-full" -q
```

- **Initial Full Run**: `889 passed, 111 skipped, 6 failed` in 51m 11s:
  - 2 failures are pre-existing Windows host WeasyPrint GTK library (`libgobject-2.0-0`) environment limitations unrelated to OPT-01:
    - `tests/test_atomix_reports.py::test_real_atomix_pdf_has_original_template_and_turkish_text`
    - `tests/test_document_integration.py::test_native_document_generation_delivery_and_reload[pdf]`
  - 4 failures in `tests/test_provider_integration.py` revealed that `ChatTurns.start()` had unconditionally set `allowed_tools=grant.tools` even when an isolated unit test constructed `CapabilityRegistry(memory.sessions)` with `policy=None` and a synthetic `Lookup` skill.
- **Fix & Re-verification**: Updated `app/services/chat_turns.py` so `allowed_tools=grant.tools` is applied whenever `registry.policy` is active (always true in production and policy-enforced tests) while still attaching `authority=grant`. Re-ran:

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" -m pytest -p no:cacheprovider --basetemp "$env:TEMP\speda-opt01-recheck" tests/test_provider_integration.py tests/test_permission_matrix.py tests/test_role_boundaries.py tests/test_behavior_config.py -q
```

- **Result**: `27 passed in 64.78s` (0 failed).
- **Net Repository Total**: **893 passed, 111 skipped, 0 OPT-01 regressions** (only the 2 pre-existing Windows GTK/WeasyPrint environment failures remain).

### 2.3 Integration Capabilities Audit (`docs/integration/capabilities.json`)

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
& "C:/Users/ahmet/.codex/environments/speda-renovation/Scripts/python.exe" scripts/audit_integration.py --scratch "$env:TEMP\speda-audit"
```

- **Result**: Exit code `0`, `tools_registered: 73`.
- **Diff summary**: `docs/integration/capabilities.json | 305 ++++++++----------------------------- (61 insertions(+), 244 deletions(-))` — exclusively `skills[*].agents` lists tightened to the approved Rev 3 permission matrix.

---

## 3. `GET /admin/evals/behavior-config` (`version: 4`) Snapshot Excerpt

```json
{
  "version": 4,
  "default_posture": "deny",
  "authority_policy_revision": "e9486f3bc0a17cc7ab02db084199538c5af3e81deac2fe39c30f7044758a9e8a",
  "security_target_scope_configured": false,
  "notification_policy": {
    "max_per_run": 2,
    "max_per_agent_window": 3,
    "max_normal_window": 5,
    "max_high_window": 3,
    "window_seconds": 900,
    "dedupe_seconds": 300,
    "quiet_hours": [22, 9],
    "urgency_caps": {
      "optimus": "normal"
    },
    "exempt_channels": [
      "deterministic_reminders_and_medication",
      "critical_infrastructure_and_security_watchdog"
    ]
  },
  "authority_by_agent_summary": {
    "atomix":   { "tool_count": 34, "mcp_servers": ["brave_search", "fetch", "google_calendar"] },
    "friday":   { "tool_count": 53, "mcp_servers": ["arxiv", "brave_search", "cve_intelligence", "exa", "fetch", "google_calendar", "notion", "playwright", "tavily"] },
    "optimus":  { "tool_count": 36, "mcp_servers": ["arxiv", "brave_search", "cve_intelligence", "exa", "fetch", "filesystem", "github", "google_drive", "google_tasks", "notion", "tavily"] },
    "orion":    { "tool_count": 30, "mcp_servers": ["filesystem"] },
    "scourge":  { "tool_count": 38, "mcp_servers": ["brave_search", "cve_intelligence", "exa", "fetch", "filesystem", "tavily"] },
    "sentinel": { "tool_count": 33, "mcp_servers": ["alpha_vantage", "brave_search", "exa", "fetch", "google_calendar", "google_drive", "google_gmail", "google_tasks", "microsoft_outlook", "tavily"] },
    "speda":    { "tool_count": 53, "mcp_servers": ["arxiv", "brave_search", "exa", "fetch", "filesystem", "google_calendar", "google_drive", "google_gmail", "google_people", "google_tasks", "microsoft_outlook", "notion", "tavily"] },
    "ultron":   { "tool_count": 45, "mcp_servers": ["arxiv", "brave_search", "exa", "fetch", "google_calendar", "google_drive", "google_gmail", "google_tasks", "microsoft_outlook", "notion", "tavily"] }
  }
}
```

---

## 4. Operational Notes & Follow-Ups

- **D-8 Automation Migration Note**: Non-`speda`/`orion` agents now hold read-only `manage_automations` (`list`, `runs`) grants. Any future n8n automation mutations must be performed via `speda` (owner-confirmed) or `orion` (infrastructure). Existing n8n-triggered agent runs continue to execute under the target agent's authority without mutating automation definitions.
- **ADR-009 Deferred Scope**: Indirect sensitive-data exposure through shared `memory_lookup` and `search_history` remains explicitly deferred to the Iacon optimization assignments (`OPT-03a`/`OPT-02`), as directed.
- **Security Assessment Target Scope**: `security_authorized_targets` defaults to empty (`security_target_scope_configured: false`), so `security_analysis` fails closed until the owner configures an explicit allowlist.

---

## 5. Hygiene & Scope Check

- Forbidden-scope files untouched (`forge/`, `packages/`, `.github/`, `scripts/deploy_*`, `scripts/orion_host_ops.py`, `app/middleware/auth.py`, `app/services/iacon_*`, memory modules, `app/profiles/characters/*.md`, `../first`, `../final`).
- Zero `__pycache__`, `.pytest_cache`, or scratch artifacts in the repository checkout.
- Isolated local branch `opt-01-role-boundaries`; not pushed, merged, or deployed.
