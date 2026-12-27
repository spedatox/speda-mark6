// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

export type Role = 'user' | 'assistant'

export interface ToolBadge {
  id: string
  name: string
  input?: unknown    // arguments the model passed (what it searched/added/ran)
  result?: string    // truncated tool output
  display_name?: string  // human label from the backend (app/core/tool_labels.py)
  // How many characters of `content` had streamed when this tool fired — lets
  // the renderer interleave it at the point it actually happened instead of
  // always stacking every tool before the text. Undefined (older stored
  // messages, pre-dating this field) is treated as 0 — i.e. before all text,
  // reproducing the old stacked-on-top behavior with zero data migration.
  afterChars?: number
}

/** A tool without a receipt has no confirmed outcome. */
export function stepState(tool: ToolBadge, live: boolean): 'running' | 'unconfirmed' | 'failed' | 'done' {
  if (tool.result == null) return live ? 'running' : 'unconfirmed'
  const result = tool.result.trimStart().toLowerCase()
  if (/^(error|traceback|exception)\b/.test(result) || result.includes('error:')) return 'failed'
  return 'done'
}

/** One step a delegated agent took, for the subagent panel. */
export interface SubagentStep {
  kind: 'tool' | 'text'
  tool?: string
  input?: unknown
  result?: string
  text?: string
  toolCallId?: string
}

/**
 * One delegation a coding peer (Optimus, Scourge) made during a turn.
 *
 * It lives beside the message rather than inside `content` on purpose: a
 * subagent's work is NOT the answer. Streaming its report as prose is what made
 * a delegate's write-up appear as Optimus's own reply, and forwarding its
 * completion as the turn's `done` closed the stream while the peer was still
 * working. This is the channel that lets the work be shown — foldable, and
 * ignorable — without it ever being mistaken for the response.
 */
export interface SubagentRun {
  id: string
  agent: string       // explore | review | general
  label: string       // what the delegation is FOR, not which specialist ran it
  prompt?: string
  running: boolean
  ok?: boolean
  report?: string
  steps: SubagentStep[]
  /** Which mechanism produced this run — a coding peer's own delegation
   *  (Optimus/Scourge, forwarded 1:1 from its chat_event frames) or an
   *  in-process Legion (Task) dispatch. Absent = 'peer', for events emitted
   *  before this field existed. */
  source?: 'legion' | 'peer' | 'forge' | 'dispatch'
  /** Native durable execution identity; distinct from the parent reply/run. */
  executionId?: string
  ownerAgent?: string
  workerRole?: string
  /** Server-assigned worker name in its chat (Bumblebee, Starscream). */
  callsign?: string
  executionType?: 'legion' | 'forge'
  status?: string
  model?: string
  canInterrupt?: boolean
  canMessage?: boolean
  lastSequence?: number
  seenEventIds?: string[]
  activityPartial?: boolean
}

export interface ImageBlock {
  media_type: string
  data: string   // base64, no data: prefix
}

/** A non-image file upload (PDF, DOCX, XLSX, CSV, TXT, code, …). The backend
 *  extracts its text server-side; no client-side parsing. */
export interface DocBlock {
  name: string
  media_type: string
  data: string   // base64, no data: prefix
  size: number
}

/** Display chip for a file the user uploaded (not downloadable — just a marker). */
export interface UploadedFile {
  name: string
  size: number
}

export interface FileMeta {
  name: string
  title: string
  kind: string   // "PDF", "Word", "Image", …
  size: number
  url: string    // e.g. /files/report.pdf
}

/** Provenance for a turn the owner did not write — an n8n automation, or
 *  another agent dispatching a task, opening a session. Present only on such
 *  turns; the bubble is attributed to the sender instead of to the owner. */
export interface TriggerMeta {
  source: string        // "n8n" | "legion" | "agent" (inter-agent dispatch)
  label: string         // human name of the sender ("Morning brief", "Dispatch from SENTINEL")
  job?: string          // "dispatch" | "house party dispatch" | the automation's job
  automation?: string
  from_agent?: string   // agent_id of the dispatching agent (source === "agent")
  output_mode?: string  // "push" | "silent"
  /** Set when this turn is a background job REPORTING BACK — a legionnaire, or
   *  an agent that was dispatched to, finishing and waking the agent that sent
   *  it. Carried on the ASSISTANT message: the reply is the thing to read, and
   *  this is the receipt folded above it. */
  report?: ReportMeta
}

/** What a finished background job brought back, for the folded card. */
export interface ReportMeta {
  kind: 'legion' | 'dispatch'
  from: string          // the legionnaire's role, or the agent dispatched to
  task: string
  status: string        // "ok" | "error" | "timeout" | …
  ticket?: number | null
  result: string        // the raw findings the reply was written from
}

export interface ChatMessage {
  speaker?: string
  serverMessageId?: number
  roomSequence?: number
  roomOrder?: number
  roomNotice?: { action: 'invite' | 'dismiss' | 'handoff'; agent_id: string }
  createdAt?: string
  coordinationStepId?: string
  coordinationRunId?: string  // lets a run-wide stop end this reply
  isWorkerAnchor?: boolean
  id: string
  role: Role
  content: string
  tools: ToolBadge[]
  /** Delegations this turn made. Live-only: the backend does not persist them,
   *  because the report the model actually acted on is already stored as the
   *  `task` tool's result. */
  subagents?: SubagentRun[]
  isStreaming: boolean
  isError: boolean
  errorNote?: string  // error banner text — kept SEPARATE from content so an
                      // error (network drop, host restart) never erases what
                      // already streamed
  /** The turn died before the backend acknowledged it (no `start` event), so the
   *  user message it belongs to was never persisted server-side. Retrying such a
   *  turn has to RESEND that message, not regenerate on a history that never
   *  received it — see handleRegenerate in ChatMain. */
  unsent?: boolean
  images?: string[]   // data: URLs for display in the user bubble
  files?: FileMeta[]  // downloadable files Speda produced
  uploads?: UploadedFile[]  // non-image files the user attached (display chips)
  trigger?: TriggerMeta     // set when an automation, not the owner, sent this turn
  status?: string     // live status line while streaming (real phase, not looped filler)
  /** What a phone command is doing (`waiting`, `declined`, `unknown`…), as named by the
   *  server. Shown in the owner's language in place of `status`. */
  phone?: string
  sessionId?: number  // which session a STREAMING bubble belongs to — lets
                      // SELECT_SESSION preserve an in-flight tail instead of
                      // wiping it in the history-load race
  /** The model's reasoning for this turn, streamed live or recovered from the
   *  persisted `_speda_meta.thinking` field on reload. Display-only — never
   *  round-tripped back to the model as dialogue. */
  thinking?: string
  /** Part of the reasoning was safety-redacted (Anthropic) — shown as a note,
   *  the underlying content was never available to show. */
  thinkingRedacted?: boolean
  /** Set once the turn moves past thinking (first visible content, a tool
   *  call, or the turn finishing) — collapses the panel to a summary pill. */
  thinkingDone?: boolean
  /** Wall-clock ms spent thinking, stamped the moment thinkingDone flips —
   *  what the collapsed "Thought for Ns" pill reads off. */
  thinkingMs?: number
}

export interface Session {
  cwd?: string | null
  host_id?: string | null
  workshop_project_id?: string | null
  id: number
  title: string | null
  started_at: string
  /** When the chat last had a message (falls back to started_at). The list is
   *  ordered by this, newest first. Absent from backends older than the field. */
  last_activity_at?: string
  /** Running token spend for this session, across every provider. Absent on
   *  responses from a backend older than the counter. */
  tokens_in?: number
  tokens_out?: number
  /** The project (workspace) this chat belongs to, or null for a loose chat.
   *  Fixed when the chat is created and never changed — its history was
   *  produced under one set of standing instructions. The sidebar badges these
   *  rows rather than hiding them; the project view lists them on their own. */
  project_id?: number | null
  project_name?: string | null
}

/**
 * A project — a named workspace owning its own chats, standing instructions and
 * knowledge base.
 *
 * Isolated per agent, exactly like chat history: the backend filters every
 * listing by agent_id and refuses a cross-agent read, so switching agents
 * switches the entire project set. There is no shared project.
 */
export interface Project {
  cloud?: boolean
  cwd: string
  host_id: string
  workshop_project_id: string
  version: number
  id: number
  agent_id: string
  name: string
  /** The blurb on the card. Descriptive only — it is NOT sent to the model. */
  description: string
  /** Standing orders prepended to every turn in every chat in this project.
   *  This is the field that changes behaviour. */
  instructions: string
  icon: string          // one emoji, or '' to fall back to the generic mark
  color: string         // hex accent, or '' to inherit the agent's own
  pinned: boolean
  archived: boolean
  created_at: string
  updated_at: string
  last_activity_at: string
  chat_count: number
  file_count: number
}

/** One document in a project's knowledge base. The backend stores the EXTRACTED
 *  TEXT, not the original bytes, so `chars` (what the model sees) and `size`
 *  (what was uploaded) are different numbers on purpose. */
export interface ProjectFile {
  id: number
  name: string
  media_type: string
  size: number
  chars: number
  created_at: string
  /** Set on the upload response when the file was longer than the per-file cap
   *  and was stored truncated. Never present on a plain listing. */
  truncated?: boolean
}

export interface AppConfig {
  apiBase: string
  apiKey: string
  /** Backend agent this build targets — chat goes to /chat/{agentId} and the
   *  session list is scoped to it. Set from the active brand (profile). */
  agentId: string
}

/** How hard a model is asked to think. Mirrors llm_client.THINKING_LEVELS —
 *  the backend is the source of truth for the vocabulary. */
export type ThinkingLevel = string

export const THINKING_LEVELS: ThinkingLevel[] = ['none', 'low', 'medium', 'high']

export interface ModelInfo {
  id: string
  name: string
  description: string
  tags?: string[]
  provider?: string // 'anthropic' | 'openai' | 'gemini' | 'zai' | 'deepseek' | 'ollama' — absent on old backends
  /** Level in force for this model — the owner's pin, or the global default.
   *  Absent on old backends, where the control renders as unavailable. */
  thinking?: ThinkingLevel
  /** Whether `thinking` is the owner's own choice rather than the default. */
  thinking_pinned?: boolean
  /** Whether the backend has ANY reasoning knob for this model's provider.
   *  False for Ollama and NVIDIA — the control is shown disabled, not hidden,
   *  so the absence is legible rather than mysterious. */
  thinking_supported?: boolean
  thinking_options?: ThinkingLevel[]
  /** Explicit Responses cyber selection; null means the API chooses its default. */
  daybreak_program?: 'daybreak_blue' | 'daybreak_red' | null
  daybreak_selection?: 'standard' | 'daybreak_blue' | 'daybreak_red' | null
  daybreak_required?: boolean
}

/** One question in a mid-turn interaction from a peer. */
export interface InteractionQuestion {
  question: string
  header?: string
  multiSelect?: boolean
  options?: { label: string; description?: string }[]
}

export interface QuestionRequest {
  questions?: InteractionQuestion[]
}

/**
 * An irreversible operation an external peer's safety gate has stopped, waiting
 * on the owner. `action_key` is the exact command or path — shown verbatim and
 * never truncated, because approving a force-push means knowing which branch.
 */
export interface PendingAsk {
  ask_id: string
  agent_id: string
  tool: string
  action_key: string
  reason: string
  job_id: string
  chat_id: string | null
  seconds_left: number
}

export interface SSEEvent {
  // `subagent` — a coding peer took part of the turn; ChatMain routes it to the
  // subagent panel, and switched on it before the union admitted it existed.
  // `lockdown_auth` — the backend is asking the owner to authorize the Lockdown
  // Protocol; Layout opens the authorization modal on it.
  // `skyfall_arm` — Speda armed a launch project; Layout opens the countdown.
  // NOT an authorization ask and not a launch: nothing has been sent when this
  // arrives, and nothing will be unless the owner lets the clock run out.
  // `thinking` — a model's reasoning, streamed as it's produced and never
  // part of the answer. data is {text} per delta, or {redacted: true} for a
  // block Anthropic safety-redacted (nothing to show, just a marker).
  type: 'start' | 'chunk' | 'thinking' | 'tool' | 'tool_result' | 'file' | 'done' | 'error'
      | 'room_event'
      | 'subagent' | 'permission_request' | 'house_party_auth' | 'lockdown_auth'
      | 'skyfall_arm'
  data: unknown
  session_id: number
  request_id: string
}

export interface RoomInfo {
  id: string
  title: string
  lead: string
  members: string[]
  version: number
  sequence: number
  active_run: string | null
}

export interface RoomEvent {
  schema_version: number
  room_id: string
  sequence: number
  run_id: string | null
  step_id: string | null
  speaker: string
  kind: string
  payload: Record<string, unknown>
  created_at: string
}
