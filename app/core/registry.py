import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.adapters.base import OSSAdapter
    from app.core.context import AgentContext
    from app.mcp.client import MCPClient
    from app.skills.base import Skill

logger = logging.getLogger(__name__)

# The Task tool definition (Tier 0 — bounded in-process worker).
# Registered first at startup, before all other tiers.
_TASK_TOOL_DEFINITION: dict = {
    "name": "Task",
    "description": (
        "Runs an isolated read-only worker on a focused task with inherited model and thinking policy. "
        "Use this when a task requires 3+ independent information sources, deep multi-source research, "
        "or when intermediate results would significantly bloat this context window. "
        "Do not use this for lookups, writes, reminders, or tasks completable in 1–3 tool calls. "
        "Choose scout, researcher, analyst, judge, archivist or general for isolated read-only Legion work. "
        "Autobot, Decepticon and Forge reviewer roles run asynchronously in the chat's project or an isolated working folder for standalone tasks. "
        "Read-only work returns findings by default; background or run_in_background returns an admission to collect with legion_inspect or legion_status. "
        "All children share the admitted root budget and deadline, and workers cannot spawn more workers."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": "Clear, scoped task description for the sub-agent.",
            },
            "prompt": {
                "type": "string",
                "description": "Full prompt to send to the sub-agent.",
            },
            "thinking": {
                "type": "object",
                "properties": {"mode": {"enum": ["provider_default", "off", "enabled", "effort", "budget", "inherit"]},
                               "value": {"type": ["string", "integer", "null"]}},
                "required": ["mode"], "additionalProperties": False,
            },
            "worker_id": {"type":"string","enum":["scout","researcher","analyst","judge","archivist","general","autobot","decepticon","forge_reviewer"]},
            "subagent_type": {"type":"string"},
            "background": {"type":"boolean","description":"Detach read-only work into a tracked child; result must be collected. Forge work always queues asynchronously."},
            "run_in_background": {"type":"boolean","description":"Historical alias for background; conflicting values are refused."},
            "acceptance": {"type":"array","items":{"type":"string","maxLength":1000},"minItems":1,"maxItems":20},
            "dependencies": {"type":"array","items":{"type":"string"},"maxItems":20},
        },
        "required": ["description", "prompt"],
    },
}


class CapabilityRegistry:
    """
    Single plug-in interface for all four capability tiers.
    AgentOrchestrator calls list_tools() — it never hardcodes tool definitions.
    Adding a capability = register it here. The orchestrator never changes.

    Startup registration order (non-negotiable):
      Tier 0 (Task) → Tier 1 (Skills) → Tier 2 (MCP) → Tier 3 (Adapters)
    """

    def __init__(self, receipt_sessions=None) -> None:
        self._task_tool_registered = False
        self._receipt_sessions = receipt_sessions
        self._task_runner = None
        self._skills: dict[str, "Skill"] = {}
        self._mcp_clients: dict[str, "MCPClient"] = {}
        self._mcp_incarnations = {}
        self._mcp_tool_map: dict[str, str] = {}  # tool_name → server_name
        self._mcp_definitions = {}
        self._mcp_original_names = {}
        self._adapters: dict[str, "OSSAdapter"] = {}
        # Tools each open chat has loaded, in load order. Only a cache aid: lost on
        # restart, and every listing still applies the caller's own grants.
        self._chat_tools: dict[tuple, list[str]] = {}

    # ── Tier 0 ────────────────────────────────────────────────────────────────

    def register_task_tool(self) -> None:
        """Register the SDK built-in Task tool. Must be called FIRST."""
        self._task_tool_registered = True
        logger.info("registry_register", extra={"tier": 0, "capability": "Task"})

    # ── Tier 1 ────────────────────────────────────────────────────────────────

    async def register_skill(self, skill: "Skill") -> None:
        if skill.name in self._skills or skill.name in self._mcp_tool_map or skill.name == "Task":
            raise ValueError("Capability identity already registered")
        self._skills[skill.name] = skill
        logger.info("registry_register", extra={"tier": 1, "capability": skill.name})

    # ── Tier 2 ────────────────────────────────────────────────────────────────

    async def register_mcp(self, client: "MCPClient") -> None:
        if client.server_name in self._mcp_clients:
            raise ValueError("MCP server identity already registered")
        await client.connect()
        self._mcp_clients[client.server_name] = client
        from uuid import uuid4
        self._mcp_incarnations[client.server_name] = uuid4().hex
        self._refresh_mcp(client)
        client.on_catalog_changed = self._refresh_mcp
        logger.info(
            "registry_register",
            extra={"tier": 2, "capability": client.server_name, "tools": len(client._tools)},
        )

    def _refresh_mcp(self, client):
        if self._mcp_clients.get(client.server_name) is not client:
            return  # An old connection cannot republish after replacement/revocation.
        import hashlib
        import re
        for name in [n for n, s in self._mcp_tool_map.items() if s == client.server_name]:
            del self._mcp_tool_map[name]
            self._mcp_definitions.pop(name, None)
            self._mcp_original_names.pop(name, None)
        for definition in client._tools:
            original = definition['name']
            slug = re.sub(r'[^a-zA-Z0-9_]', '_', original)[:20]
            suffix = hashlib.sha256(f'{client.server_name}:{original}'.encode()).hexdigest()[:10]
            name = f'mcp_{client.server_name[:24]}_{slug}_{suffix}'
            if name in self._mcp_tool_map or name in self._skills:
                raise ValueError('MCP capability identity collision')
            self._mcp_tool_map[name] = client.server_name
            self._mcp_original_names[name] = original
            self._mcp_definitions[name] = definition

    def _mcp_allowed(self, name, context):
        client = self._mcp_clients[self._mcp_tool_map[name]]
        if not client._connected:
            return False
        if not getattr(client, 'active', True):
            return False
        if context is None:
            return True
        if context.agent_id not in client.allowed_agents or context.extra.get('offline_only'):
            return False
        users = getattr(client, 'allowed_users', None)
        if users is not None and getattr(context, 'user_id', None) not in users:
            return False
        active = context.extra.get('active_servers')
        if active is not None and client.server_name not in active:
            return False
        if context.task_role == 'worker' and not client.read_only(self._mcp_original_names[name]):
            return False
        # Pin grants on first discovery for the run; a new connection cannot
        # silently expand an already-running turn's authority.
        grants = context.extra.setdefault('mcp_grants', frozenset(s for s, c in self._mcp_clients.items()
            if context.agent_id in c.allowed_agents and c._connected and getattr(c, 'active', True)))
        bindings = context.extra.setdefault('mcp_bindings', dict(self._mcp_incarnations))
        return (client.server_name in grants and
                bindings.get(client.server_name) == self._mcp_incarnations.get(client.server_name))

    async def drop_mcp_server(self, name):
        """Revoke discovery/execution before waiting for the transport to close."""
        client = self._mcp_clients.pop(name, None)
        self._mcp_incarnations.pop(name, None)
        for tool in [n for n, server in self._mcp_tool_map.items() if server == name]:
            self._mcp_tool_map.pop(tool, None)
            self._mcp_definitions.pop(tool, None)
            self._mcp_original_names.pop(tool, None)
        if client:
            client.on_catalog_changed = None
            client.active = False
            await client.disconnect()

    # ── Tier 3 ────────────────────────────────────────────────────────────────

    async def register_adapter(self, adapter: "OSSAdapter") -> None:
        self._adapters[adapter.name] = adapter
        logger.info("registry_register", extra={"tier": 3, "capability": adapter.name})

    # ── Unified interface ──────────────────────────────────────────────────────

    def list_tools(self, context=None, *, include_deferred=False, for_execution=False) -> list[dict]:
        """
        Return all tools across all four tiers in Anthropic tool format.
        Claude sees no difference between tiers.
        """
        tools: list[dict] = []
        # Tools loaded on demand this turn (preload, tool_search). They go after the
        # always-offered tools so that prefix stays byte-identical across turns and
        # loop steps and remains in the provider's prompt cache.
        on_demand: set[str] = set()

        if self._task_tool_registered and not (context and (context.task_role == "worker" or context.extra.get("offline_only"))):
            tools.append(_TASK_TOOL_DEFINITION)

        for skill in self._skills.values():
            # This owner-authorized telemetry tool grants no access to external tools or data.
            if skill.name == "report_incident":
                continue
            if context and context.task_role == "worker" and not skill.read_only:
                continue
            if context is not None and hasattr(skill, "available") and not skill.available(context):
                continue
            if context is not None and not for_execution and not skill.offered(context):
                continue
            if context is not None and skill.restricted_to is not None and context.agent_id not in skill.restricted_to:
                continue
            if context is not None and context.extra.get("offline_only") and skill.requires_network:
                continue
            if context is not None and skill.deferred and not include_deferred and skill.name not in context.extra.get("loaded_tools", set()):
                continue
            if context is not None and skill.deferred and not include_deferred:
                on_demand.add(skill.name)
            tools.append(skill.to_tool_definition())

        for name, server in self._mcp_tool_map.items():
            if not self._mcp_allowed(name, context):
                continue
            if context is not None and not include_deferred and name not in context.extra.get('loaded_tools', ()):
                continue
            definition = self._mcp_definitions[name]
            if context is not None:
                from app.mcp.client import fingerprint
                context.extra.setdefault('mcp_schemas', {}).setdefault(name, fingerprint(definition))
            schema = definition["input_schema"]
            if context is not None and not include_deferred:
                on_demand.add(name)
            tools.append({"name": name, "description": definition['description'], "input_schema": schema})

        if not (context and context.task_role == "worker"):
            for adapter in self._adapters.values():
                tools.append(adapter.to_tool_definition())

        if context is not None and context.allowed_tools is not None:
            tools = [tool for tool in tools if tool["name"] in context.allowed_tools or
                     (tool["name"] in self._mcp_tool_map and self._mcp_allowed(tool["name"], context))]
        if context is not None and context.effective_policy and context.effective_policy.snapshot.budget_mode:
            tools = [tool for tool in tools if tool['name'] not in {'Task', 'project_delegate', 'coding_job'}]
        if context is not None and context.extra.get('worker_tool_scope') is not None:
            tools = [tool for tool in tools if tool['name'] in context.extra['worker_tool_scope']]
        if self._bounded_mail_automation(context) or self._colleague_news(context):
            # Outside text can steer these runs, so they reach nothing but the agents' own records.
            tools = [tool for tool in tools if self.call_is_read_only(tool['name'], {})
                     or getattr(self._skills.get(tool['name']), 'own_records', False)
                     # Ringing the owner is allowed there only for a rule they made; the tool enforces it.
                     or getattr(self._skills.get(tool['name']), 'owner_rules', False)
                     or (context.trigger_payload.get('mail_calendar_create') and self._mail_calendar_tool(tool['name']))]
        # Load order, so a newly loaded tool never moves the ones already sent.
        order = {name: i for i, name in enumerate(context.extra.get("tool_order", ()))} if on_demand else {}
        tail = sorted((tool for tool in tools if tool["name"] in on_demand),
                      key=lambda tool: (order.get(tool["name"], len(order)), tool["name"]))
        tools = [tool for tool in tools if tool["name"] not in on_demand]
        if incident_tool := self._skills.get("report_incident"):
            tools.append(incident_tool.to_tool_definition())
        return tools + tail

    def search_tools(self, query, context=None, *, agent_id=None, allowlist=None, active_servers=None):
        """Search only authorized definitions. Loading never grants authority."""
        import re
        if context is None:
            from types import SimpleNamespace
            context = SimpleNamespace(agent_id=agent_id or "speda", task_role="interactive",
                allowed_tools=allowlist, effective_policy=None, extra={"active_servers": active_servers})
        definitions = self.list_tools(context, include_deferred=True)
        # An exact tool identifier is a machine name, not language: load exactly that tool.
        wanted = query.strip().casefold()
        if re.fullmatch(r'[a-z][a-z0-9]*_[a-z0-9_]+', wanted):
            exact = [d for d in definitions if wanted in {d["name"].casefold(),
                     self._mcp_original_names.get(d["name"], d["name"]).casefold()}]
            if exact:
                return exact
        # Everything else is ranked by meaning, so 'hava durumu' finds weather and synonyms work.
        chosen = self._semantic_reads(query, definitions, limit=5)
        by_name = {d["name"]: d for d in definitions}
        return [by_name[name] for name in chosen]

    async def context_data(self, context):
        """Read only local context hooks within the caller's current tool grants."""
        import asyncio
        import json
        from sqlalchemy.exc import SQLAlchemyError
        result = {}
        authorized = {tool['name'] for tool in self.list_tools(context, include_deferred=True)}
        deadline = asyncio.get_running_loop().time() + .20
        remaining = 4096
        for name, skill in self._skills.items():
            hook = getattr(skill, 'context_data', None)
            if name not in authorized or not skill.read_only or skill.requires_network or hook is None:
                continue
            if asyncio.get_running_loop().time() >= deadline:
                break
            try:
                async with asyncio.timeout_at(deadline):
                    data = await hook(context)
                size = len(json.dumps({name: data}, ensure_ascii=False).encode())
                if data is not None and size <= remaining:
                    result[name] = data
                    remaining -= size
            except (TimeoutError, OSError, SQLAlchemyError, ValueError):
                result[name] = {'status':'unavailable', 'reason':'Local domain context could not be loaded in time.'}
        return result

    CHATS_REMEMBERED = 500

    @staticmethod
    def _chat_key(context):
        """The chat whose tool list should stay stable; None outside the owner's own chat turns."""
        if (getattr(context, "triggered_by", None) != "user" or getattr(context, "task_role", None) != "interactive"
                or getattr(context, "parent_step_id", None) or not getattr(context, "session_id", None)):
            return None
        return context.user_id, context.session_id, context.agent_id

    def load_tools(self, context, names):
        """Offer these on-demand tools from now on in this turn, and in the rest of the chat.

        Loading grants nothing: list_tools and execution still check every authority.
        """
        loaded = set(context.extra.get("loaded_tools", ()))
        order = list(context.extra.get("tool_order", ()))
        order += sorted(name for name in set(names) | loaded if name not in order)
        context.extra["loaded_tools"] = loaded | set(names)
        context.extra["tool_order"] = order
        if key := self._chat_key(context):
            self._chat_tools.pop(key, None)
            self._chat_tools[key] = order
            while len(self._chat_tools) > self.CHATS_REMEMBERED:
                self._chat_tools.pop(next(iter(self._chat_tools)))

    def preload_reads(self, context, cues):
        """Offer a small set of relevant, already-authorized read schemas.

        Tool schemas precede the whole prompt, so a different set on every message
        makes the provider re-read all of it at full price. A chat therefore preloads
        once and keeps what it has loaded; later messages only name what looks relevant.
        """
        kept = self._chat_tools.get(self._chat_key(context))
        if kept:
            context.extra["tool_order"] = list(kept)
            self.load_tools(context, kept)
        if getattr(context, "task_role", None) == "worker":
            authorized = {
                tool["name"]
                for tool in self.list_tools(context, include_deferred=True)
                if self.call_is_read_only(tool["name"], {})
            }
            context.extra.setdefault("loaded_tools", set()).update(
                authorized & {"browse_page", "memory_lookup", "search_history"}
            )
        # Meaning, not words: rank read-only schemas by embedding similarity to the turn.
        visible = {tool['name'] for tool in self.list_tools(context)}
        candidates = [tool for tool in self.list_tools(context, include_deferred=True)
                      if tool['name'] not in visible and self.call_is_read_only(tool['name'], {})]
        chosen = self._semantic_reads(cues, candidates)
        if kept:
            context.extra['suggested_tools'] = chosen
        else:
            self.load_tools(context, chosen)

    PRELOAD_LIMIT = 5

    def _tool_text(self, tool):
        name = tool['name']
        identity = self._mcp_original_names.get(name, name).replace('_', ' ')
        keywords = getattr(self._skills.get(name), 'search_keywords', '')
        return f"{identity}. {keywords}. {tool['description']}"[:1500]

    def _semantic_reads(self, cues, candidates, limit=None):
        """The tools whose purpose is closest in meaning to the text; none without an embedder."""
        if not (cues or '').strip() or not candidates:
            return []
        try:
            from app.services.semantic_index import NeuralEmbedder
            import numpy as np
            embedder = NeuralEmbedder.shared()
            cache = self.__dict__.setdefault('_tool_vectors', {})
            texts = {tool['name']: self._tool_text(tool) for tool in candidates}
            missing = [name for name, text in texts.items() if cache.get(name, (None,))[0] != text]
            if missing:
                vectors = embedder.embed_passages_sync([texts[name] for name in missing])
                for name, vector in zip(missing, vectors):
                    cache[name] = (texts[name], vector)
            query = embedder.embed_query_sync(cues)
            names = list(texts)
            scores = np.stack([cache[name][1] for name in names]) @ query
        except Exception as exc:
            logger.info('semantic_preload_unavailable', extra={'error_type': type(exc).__name__})
            return []
        order = sorted(range(len(names)), key=lambda i: -float(scores[i]))
        return [names[i] for i in order[:limit or self.PRELOAD_LIMIT]]

    def display_name(self, name: str) -> str:
        """Human label for a tool call in client step cards, never the wire identity."""
        from app.core.tool_labels import humanize_tool_name, mcp_display_name
        original = self._mcp_original_names.get(name)
        if original is not None:
            return mcp_display_name(original, self._mcp_definitions.get(name))
        return humanize_tool_name(name)

    def call_is_read_only(self, name, args):
        skill = self._skills.get(name)
        if skill is not None:
            return skill.read_only
        server = self._mcp_tool_map.get(name)
        return bool(server and self._mcp_clients[server].read_only(self._mcp_original_names[name]))

    def progress_summary(self, name, args, result, context):
        skill = self._skills.get(name)
        hook = getattr(skill, 'progress_summary', None)
        try:
            summary = hook(args, result, context) if hook else None
        except Exception as exc:
            logger.warning('tool_progress_summary_unavailable', extra={'tool':name, 'error_type':type(exc).__name__})
            return None
        return summary[:650] if isinstance(summary, str) and summary.strip() else None

    @staticmethod
    def _bounded_mail_automation(context):
        return (context is not None and context.task_role == 'background'
                and 'mail_calendar_create' in context.trigger_payload)

    @staticmethod
    def _colleague_news(context):
        return (context is not None and context.task_role == 'background'
                and context.trigger_payload.get('type') == 'colleague_news')

    def _mail_calendar_tool(self, name):
        return (self._mcp_tool_map.get(name) == 'google_calendar'
                and self._mcp_original_names.get(name) == 'calendar_create_event')

    @staticmethod
    def _calendar_instant(value):
        from datetime import datetime
        try:
            instant = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
        return instant if instant.tzinfo else None

    def _check_mail_calendar_args(self, args, context):
        from datetime import datetime, timezone
        from app.schemas.llm import ProviderError
        if args.get('attendees') or args.get('recurrence') or args.get('calendar_id', 'primary') != 'primary':
            raise ProviderError('unauthorized_tool', 'Mail automations can create only one-off primary calendar entries without attendees')
        start = self._calendar_instant(args.get('start'))
        end = self._calendar_instant(args.get('end'))
        if not start or not end or end <= start or start <= datetime.now(timezone.utc):
            raise ProviderError('invalid_arguments', 'Use a future start and end time with explicit UTC offsets')
        if not any(lower <= start and end <= upper for lower, upper in context.extra.get('mail_calendar_checked', ())):
            raise ProviderError('unauthorized_tool', 'Check the primary calendar for this time range before creating the entry')

    def discovery_index(self, context):
        visible = {tool['name'] for tool in self.list_tools(context)}
        return [tool['name'] for tool in self.list_tools(context, include_deferred=True) if tool['name'] not in visible]

    def validate_call(self, call, context):
        from jsonschema import Draft202012Validator
        from app.schemas.llm import ProviderError
        if not getattr(call, "id", None) or not getattr(call, "name", None) or not isinstance(getattr(call, "input", None), dict):
            raise ProviderError("invalid_call", "The model returned an incomplete tool call")
        definition = next((t for t in self.list_tools(context, for_execution=True) if t["name"] == call.name), None)
        if definition is None:
            raise ProviderError("unauthorized_tool", "The model requested an unavailable tool")
        if call.name in self._mcp_definitions:
            from app.mcp.client import fingerprint
            pinned = context.extra.get('mcp_schemas', {}).get(call.name)
            if pinned and pinned != fingerprint(self._mcp_definitions[call.name]):
                raise ProviderError('mcp_schema_changed', 'MCP tool changed during this run; start a new turn after reviewing the connection')
        issue = next(Draft202012Validator(definition["input_schema"]).iter_errors(call.input), None)
        if issue is not None:
            # jsonschema's messages can include the entire submitted value.
            # Give the model a field and a constraint without echoing that value.
            if issue.validator == "required":
                problem = issue.message
            elif issue.validator == "type":
                problem = f"expected type {issue.validator_value}"
            elif issue.validator == "additionalProperties":
                problem = "use only fields defined in the schema"
            else:
                problem = f"failed the {issue.validator} constraint"
            raise ProviderError("invalid_arguments",
                f"Tool arguments do not match the registered schema at {issue.json_path[:160]} ({problem[:200]})")
        if self._bounded_mail_automation(context) and self._mail_calendar_tool(call.name):
            self._check_mail_calendar_args(call.input, context)

    def supports_pending(self, call):
        """Only registered executor adapters can opt into durable suspension."""
        executor = self._skills.get(call.name) or self._adapters.get(call.name)
        return bool(getattr(executor, 'resumable_operations', False))

    async def execute_outcome(self, call, context):
        """Typed runtime boundary; legacy executor strings remain ordinary results."""
        from app.schemas.tool_outcome import CompletedToolResult, PendingOperation
        result = await self.execute_recorded(call, context)
        return result if isinstance(result, (CompletedToolResult, PendingOperation)) else self._tool_result(call, result)

    def _tool_result(self, call, result):
        import json
        import re
        from app.schemas.tool_outcome import CompletedToolResult, ToolObservation
        if call.name in {"memory_lookup", "search_history", "collaborate", "project_read", "run_command"}:
            try:
                payload = json.loads(result)
            except (TypeError, ValueError):
                payload = None
            if isinstance(payload, dict):
                status = payload.get("status")
                if call.name == "project_read" and status == "denied":
                    return CompletedToolResult(result, ToolObservation("denied", payload.get("code")))
                if call.name == "run_command":
                    if status == "reconciling":
                        return CompletedToolResult(result, ToolObservation("unavailable", "prior_command_unresolved"))
                    if status == "unknown":
                        return CompletedToolResult(result, ToolObservation("unavailable", "outcome_unknown"))
                    if status in {"rejected", "unconfigured"}:
                        return CompletedToolResult(result, ToolObservation("unavailable", status))
                    if status == "finished" and (payload.get("timed_out") or payload.get("exit_code") != 0):
                        return CompletedToolResult(result, ToolObservation("unavailable", "command_failed"))
                if call.name == "collaborate" and status in {"queued", "denied"}:
                    return CompletedToolResult(result, ToolObservation(status, payload.get("code"), payload.get("queued_step")))
                retained = status == "budget_exhausted" and bool(payload.get("retained_lookups"))
                if call.name != "collaborate" and not retained and status in {"unavailable", "deadline", "budget_exhausted"}:
                    return CompletedToolResult(result, ToolObservation("unavailable", status))
        if self._mail_calendar_tool(call.name) and isinstance(result, str):
            # This format is constructed by the native Calendar adapter after
            # a successful POST. Event titles themselves can contain arbitrary text.
            match = re.match(r"(?s)^Event '.*' created \[([a-zA-Z0-9_@.-]+)\]\.", result)
            if match:
                return CompletedToolResult(result, ToolObservation("accepted", reference=match[1]))
        return CompletedToolResult(result)

    async def execute_recorded(self, call, context):
        """Validate authorization/schema, admit durably, then execute at most once.

        A started receipt surviving an interruption has an unknown outcome and
        is never replayed automatically. This does not claim external exactly-once.
        """
        import hashlib
        import json
        from app.schemas.llm import ProviderError
        from app.schemas.tool_outcome import CompletedToolResult, PendingOperation
        self.validate_call(call, context)
        if context.coordination is not None:
            await context.coordination.ensure_active(context)
        context.tool_call_id = call.id
        if self._receipt_sessions is None:
            return await self.execute(call.name, call.input, context)
        from sqlalchemy import select
        from sqlalchemy.exc import IntegrityError
        from app.models.coordination import AgentStep
        from app.models.model_policy import ToolExecutionReceipt
        from app.database import write_session
        calendar_create = self._mail_calendar_tool(call.name) and bool(context.run_id)
        arguments = ({"calendar_id": "primary", **call.input} if calendar_create else call.input)
        digest = hashlib.sha256(json.dumps(arguments, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        receipt_call_id = f"calendar-create:{digest}" if calendar_create else call.id
        receipt_step = context.request_id
        async with write_session(self._receipt_sessions) as db:
            if calendar_create:
                # A returned peer can replan with a new provider call ID. The
                # operation retains the owner-run identity for reconciliation.
                root = await db.scalar(select(AgentStep.id).where(
                    AgentStep.run_id == context.run_id, AgentStep.operation_id == "owner"))
                receipt_step = root or receipt_step
            receipt = (await db.execute(select(ToolExecutionReceipt).where(
                ToolExecutionReceipt.user_id == context.user_id,
                ToolExecutionReceipt.request_id == receipt_step,
                ToolExecutionReceipt.call_id == receipt_call_id))).scalar_one_or_none()
            if receipt:
                if receipt.arguments_hash != digest or receipt.name != call.name:
                    raise ProviderError("call_conflict", "Tool identity was reused with different arguments")
                if receipt.status == "completed":
                    context.extra.setdefault('produced_files', []).extend(receipt.result.get('files', []))
                    return receipt.result["text"]
                raise ProviderError("tool_outcome_unknown", "An earlier tool execution has an unknown outcome; inspection is required")
            db.add(ToolExecutionReceipt(user_id=context.user_id, request_id=receipt_step,
                call_id=receipt_call_id, name=call.name, arguments_hash=digest, status="started",
                result={"provider_call_id": call.id} if calendar_create else None))
            try:
                await db.flush()
            except IntegrityError as exc:
                raise ProviderError("call_in_progress", "This tool execution is already admitted") from exc
        files_before = len(context.extra.get('produced_files', []))
        if extend := getattr(self._skills.get(call.name), 'extend_turn', None):
            await extend(call.input, context)  # hands-on work outlasts a chat reply's deadline
        if context.effective_policy:
            import asyncio
            from time import monotonic
            timeout_sec = context.effective_policy.remaining()
            if context.task_role == "worker" and context.extra.get("worker_deadline"):
                timeout_sec = min(timeout_sec, max(0.05, context.extra["worker_deadline"] - monotonic()))
            try:
                async with asyncio.timeout(timeout_sec):
                    result = await self.execute(call.name, call.input, context)
            except TimeoutError:
                if not (context.task_role == "worker" and self.call_is_read_only(call.name, call.input)):
                    raise
                context.extra["worker_timed_out"] = True
                result = json.dumps({
                    "status": "deadline",
                    "tool": call.name,
                    "message": "Read-only tool timed out against the worker time budget; synthesize findings from the evidence already collected.",
                })
        else:
            result = await self.execute(call.name, call.input, context)
        if isinstance(result, PendingOperation):
            return result
        outcome = result if isinstance(result, CompletedToolResult) else self._tool_result(call, result)
        from dataclasses import asdict
        async with write_session(self._receipt_sessions) as db:
            receipt = (await db.execute(select(ToolExecutionReceipt).where(
                ToolExecutionReceipt.user_id == context.user_id,
                ToolExecutionReceipt.request_id == receipt_step,
                ToolExecutionReceipt.call_id == receipt_call_id))).scalar_one()
            receipt.status, receipt.result = "completed", {"text": outcome.text,
                **({"provider_call_id": call.id} if calendar_create else {}),
                'files': context.extra.get('produced_files', [])[files_before:]}
            if outcome.observation:
                receipt.result = {**receipt.result, "observation": asdict(outcome.observation)}
            if context.coordination:
                await context.coordination.persist_memory(db, context)
        return outcome.text

    async def execute(self, tool_name: str, args: dict, context: "AgentContext") -> str:
        """Route a tool call to the correct tier handler."""
        from app.schemas.llm import ProviderError
        if tool_name not in {tool['name'] for tool in self.list_tools(context, include_deferred=True, for_execution=True)}:
            raise ProviderError("unauthorized_tool", "The requested capability is not authorized")
        try:
            if tool_name == "Task":
                return await self._execute_task(args, context)

            if tool_name in self._skills:
                if context.db is None and self._receipt_sessions is not None:
                    from dataclasses import replace
                    async with self._receipt_sessions() as db:
                        return await self._skills[tool_name].execute(args, replace(context, db=db))
                return await self._skills[tool_name].execute(args, context)

            if tool_name in self._mcp_tool_map:
                server_name = self._mcp_tool_map[tool_name]
                original_name = self._mcp_original_names[tool_name]
                if self._bounded_mail_automation(context) and self._mail_calendar_tool(tool_name):
                    self._check_mail_calendar_args(args, context)
                    args = {**args, 'visibility':'private'}
                result = await self._mcp_clients[server_name].call_tool(original_name, args,
                    expected_schema=context.extra.get('mcp_schemas', {}).get(tool_name))
                if (self._bounded_mail_automation(context) and server_name == 'google_calendar'
                        and original_name == 'calendar_list_events' and args.get('calendar_id', 'primary') == 'primary'
                        and not args.get('query') and 'More events exist in this range.' not in result):
                    lower = self._calendar_instant(args.get('time_min'))
                    upper = self._calendar_instant(args.get('time_max'))
                    if lower and upper and lower < upper:
                        context.extra.setdefault('mail_calendar_checked', []).append((lower, upper))
                return result

            if tool_name in self._adapters:
                return await self._adapters[tool_name].execute(args, context)

            return f"Unknown tool: '{tool_name}'"

        except ProviderError:
            raise
        except Exception as e:
            logger.error(
                "tool_execution_error",
                exc_info=True,
                extra={
                    "tool": tool_name,
                    "request_id": context.request_id,
                    "error_type": type(e).__name__,
                    "damage_control_handled": True,
                },
            )
            # A crashing tool must not end the turn in silence: the owner would get no
            # answer even when the work was done (a place saved, then a later line threw).
            # The agent is told plainly what is known, and checks before it retries.
            read_only = self.call_is_read_only(tool_name, args)
            import json
            return json.dumps({
                "status": "tool_error",
                "tool": tool_name,
                "error": f"{type(e).__name__}: {str(e)[:300]}",
                "outcome": "nothing was changed" if read_only else "unknown: it may or may not have taken effect",
                "next": ("Retry once or use another source." if read_only else
                         "Do not repeat this call blindly. Check the current state with a read tool first, "
                         "then tell the owner plainly what is done and what is not."),
            }, ensure_ascii=False)

    async def _execute_task(self, args: dict, context: "AgentContext") -> str:
        """
        Tier 0 — delegate to the app-owned worker runtime.
        """
        if self._task_runner:
            return await self._task_runner(args, context)
        logger.info(
            "task_tool_called",
            extra={
                "request_id": context.request_id,
                "description": args.get("description", ""),
            },
        )
        return (
            "Task worker runtime is unavailable. No worker was started."
        )

    async def health_check_all(self) -> dict:
        """Check health of all Tier 3 adapters. Called at startup and by Ratchet."""
        results: dict[str, bool] = {}
        for name, adapter in self._adapters.items():
            results[name] = await adapter.health_check()
        return results

    async def shutdown_adapters(self) -> None:
        """Disconnect all MCP clients on shutdown."""
        for client in self._mcp_clients.values():
            await client.disconnect()
