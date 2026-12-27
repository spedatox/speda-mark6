// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import type { AppConfig, SSEEvent, ModelInfo, ImageBlock, DocBlock, PendingAsk, Session } from './types'

/** Auth header for every backend call — the service X-API-Key. */
export function authHeaders(
  config: AppConfig,
  extra: Record<string, string> = {},
): Record<string, string> {
  return { ...extra, 'X-API-Key': config.apiKey }
}

/**
 * Load an image file, downscale to <=1568px on the long edge (Anthropic's
 * recommended max, keeps it well under the 5MB limit and cuts token cost),
 * and return a base64 image block ready for the API.
 */
export async function fileToImageBlock(file: File): Promise<ImageBlock> {
  const dataUrl: string = await new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(r.result as string)
    r.onerror = reject
    r.readAsDataURL(file)
  })

  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const i = new Image()
    i.onload = () => resolve(i)
    i.onerror = reject
    i.src = dataUrl
  })

  const MAX = 1568
  let { width, height } = img
  const longest = Math.max(width, height)
  if (longest > MAX) {
    const scale = MAX / longest
    width = Math.round(width * scale)
    height = Math.round(height * scale)
  }

  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  canvas.getContext('2d')!.drawImage(img, 0, 0, width, height)

  const outType = file.type === 'image/png' ? 'image/png' : 'image/jpeg'
  const out = canvas.toDataURL(outType, 0.9)        // data:image/...;base64,XXXX
  const comma = out.indexOf(',')
  const media_type = out.slice(5, out.indexOf(';')) // image/jpeg
  return { media_type, data: out.slice(comma + 1) }
}

/**
 * Read any file as a base64 document block for upload. No client-side parsing
 * or downscaling — the backend extracts the text (PDF/DOCX/XLSX/CSV/TXT/…) and
 * embeds it in the turn, so this works for every provider.
 */
export async function fileToDocBlock(file: File): Promise<DocBlock> {
  const dataUrl: string = await new Promise((resolve, reject) => {
    const r = new FileReader()
    r.onload = () => resolve(r.result as string)
    r.onerror = reject
    r.readAsDataURL(file)
  })
  const comma = dataUrl.indexOf(',')
  return {
    name: file.name || 'file',
    media_type: file.type || 'application/octet-stream',
    data: dataUrl.slice(comma + 1),
    size: file.size,
  }
}

export interface StreamOpts {
  addressedAgentId?: string
  replyTo?: number
  model?: string
  systemPrompt?: string
  images?: ImageBlock[]
  documents?: DocBlock[]
  /** Regenerate/edit: delete all but the first N stored messages before running. */
  keepMessages?: number
  /** Re-run on existing history without appending a new user message. */
  regenerate?: boolean
  /** The reply will be SPOKEN. Changes how the backend asks for it to be
   *  written — prose to be heard, artefacts fenced for the canvas — so it has to
   *  be known before the turn runs, not filtered out of it afterwards. */
  voice?: boolean
  /** Explicit presentation surface for this turn; independent of speech audio. */
  canvas?: boolean
  canvasMaxPanels?: number
  /** The project a BRAND-NEW chat is being started in. Only read on the turn
   *  that creates the session — a chat's project is fixed at birth, and the
   *  backend ignores this field on an existing session. */
  projectId?: number | null
  /** The turn's id, chosen HERE rather than read off the first `start` event.
   *  Re-attach, cancel and steer are all keyed on it, so minting it client-side
   *  is what makes the turn recoverable from the instant Send is pressed —
   *  including in a brand-new chat that has no session_id yet. */
  requestId?: string
}

/** A turn id for `StreamOpts.requestId` — a v4 UUID, which is what the backend
 *  validator accepts. `crypto.randomUUID` is unavailable on insecure origins
 *  (the dev web build over plain http), hence the fallback. */
export function newRequestId(): string {
  const c = globalThis.crypto
  if (c && typeof c.randomUUID === 'function') return c.randomUUID()
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, ch => {
    const r = (Math.random() * 16) | 0
    return (ch === 'x' ? r : (r & 0x3) | 0x8).toString(16)
  })
}

/**
 * Surface + locale for this client, so Speda knows the owner is on the desktop
 * app (or the dev web build) rather than the phone or Telegram. The backend
 * stamps it onto the live turn only — never stored (see app/core/surface.py).
 */
function desktopClientContext(): { platform: string; locale?: string } {
  const ua = typeof navigator !== 'undefined' ? navigator.userAgent : ''
  return {
    platform: /Electron/i.test(ua) ? 'desktop' : 'web',
    locale: typeof navigator !== 'undefined' ? navigator.language || undefined : undefined,
  }
}

export async function* streamChat(
  message: string,
  sessionId: number | null,
  config: AppConfig,
  signal: AbortSignal,
  opts: StreamOpts = {},
): AsyncGenerator<SSEEvent> {
  const res = await fetch(`${config.apiBase}/chat/${config.agentId}`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json', 'X-Chat-Format': 'room-v1' }),
    body: JSON.stringify({
      message,
      ...(opts.addressedAgentId ? { addressed_agent_id: opts.addressedAgentId } : {}),
      ...(opts.replyTo != null ? { reply_to: opts.replyTo } : {}),
      session_id: sessionId,
      ...(opts.model ? { model: opts.model } : {}),
      ...(opts.systemPrompt ? { system_prompt: opts.systemPrompt } : {}),
      ...(opts.images && opts.images.length ? { attachments: opts.images } : {}),
      ...(opts.documents && opts.documents.length ? { documents: opts.documents } : {}),
      ...(opts.keepMessages != null ? { keep_messages: opts.keepMessages } : {}),
      ...(opts.regenerate ? { regenerate: true } : {}),
      ...(opts.requestId ? { request_id: opts.requestId } : {}),
      ...(opts.projectId ? { project_id: opts.projectId } : {}),
      // Surface awareness — tell Speda whether this turn came from the desktop
      // app or the web build. (The Android app and Telegram set their own.)
      client_context: {
        ...desktopClientContext(), voice: !!opts.voice, canvas: !!opts.canvas, native_artifacts: true,
        ...(opts.canvas ? { canvas_max_panels: opts.canvasMaxPanels ?? 24 } : {}),
      },
    }),
    signal,
  })

  if (!res.ok) {
    const body = await res.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : body?.detail?.[0]?.msg
    throw new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`)
  }

  const reader = res.body!.getReader()
  const decoder = new TextDecoder()
  let buf = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buf += decoder.decode(value, { stream: true })
    const lines = buf.split('\n')
    buf = lines.pop() ?? ''

    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const raw = line.slice(6).trim()
      if (!raw) continue
      try {
        yield JSON.parse(raw) as SSEEvent
      } catch { /* malformed line */ }
    }
  }
}

/** A short JARVIS-style welcome remark for the home screen (cached server-side,
 *  cheapest model). Empty string on any failure — the UI keeps its greeting. */
export async function fetchWelcome(config: AppConfig, agentId: string): Promise<string> {
  try {
    const res = await fetch(`${config.apiBase}/welcome/${agentId}`, { headers: authHeaders(config) })
    if (!res.ok) return ''
    const d = await res.json()
    return typeof d.text === 'string' ? d.text : ''
  } catch { return '' }
}

/** Thrown by {@link attachStream} when the backend does not know the request_id:
 *  the turn already finished and aged out of the replay grace window, or it never
 *  started at all. Either way there is nothing to tail — reload the session. */
export class AttachGone extends Error {
  constructor() { super('attach: no such turn') ; this.name = 'AttachGone' }
}

/** Re-attach to a detached, still-running (or just-finished) turn: replays the
 *  buffered events then tails the live stream, exactly like streamChat's output.
 *  Used when returning to a session whose turn kept running server-side. */
export async function* attachStream(
  config: AppConfig,
  requestId: string,
  signal: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const res = await fetch(`${config.apiBase}/chat/attach/${requestId}`, {
    headers: authHeaders(config, { 'X-Chat-Format': 'room-v1' }),
    signal,
  })
  // 404 = the backend has never heard of this turn, or it finished and aged out
  // of the replay window. That is a DIFFERENT answer from "connected, nothing to
  // say", and the caller has to be able to tell them apart: one means reload the
  // session from the DB, the other means keep listening. Anything else non-OK is
  // a transport problem and is thrown, so the caller can retry rather than treat
  // a dead proxy as a finished turn.
  if (res.status === 404) throw new AttachGone()
  if (!res.ok || !res.body) throw new Error(`attach failed: HTTP ${res.status}`)
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    const lines = buf.split('\n')
    buf = lines.pop() ?? ''
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const raw = line.slice(6).trim()
      if (!raw) continue
      try { yield JSON.parse(raw) as SSEEvent } catch { /* malformed */ }
    }
  }
}

export interface ActiveRun {
  request_id: string
  agent_id: string
  session_id: number
  running_s: number
  idle_s: number
}

export interface ActiveLegionRun {
  execution_id?: string
  owner_agent?: string
  role?: string
  status?: string
  execution_type?: 'legion' | 'forge'
  callsign?: string | null
  ticket: number
  agent: string
  label: string
  room_session_id: number
  running_s: number
}

/** Background legionnaires currently running for a session — the ambient
 *  "N legionnaires running" indicator polls this the same way the reattach
 *  loop polls fetchActiveRuns for detached chat turns. */
export async function fetchActiveLegionRuns(config: AppConfig, sessionId?: number): Promise<ActiveLegionRun[]> {
  try {
    const q = sessionId != null ? `?session_id=${sessionId}` : ''
    const res = await fetch(`${config.apiBase}/legion/active${q}`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch { return [] }
}

/** Attach to a background legionnaire's live progress: replays whatever it
 *  has already reported, then tails until it finishes. Each item is the raw
 *  SUBAGENT-phase event dict (see app/legion/run_registry.py), NOT a full
 *  SSEEvent — the backend already unwraps it the same way it would for a
 *  `subagent`-typed streamChat/attachStream event's `.data`. */
export async function* attachLegionStream(
  config: AppConfig,
  ticket: number,
  signal: AbortSignal,
): AsyncGenerator<Record<string, unknown>> {
  const res = await fetch(`${config.apiBase}/legion/attach/${ticket}`, {
    headers: authHeaders(config),
    signal,
  })
  if (!res.ok || !res.body) return
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buf = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buf += decoder.decode(value, { stream: true })
    const lines = buf.split('\n')
    buf = lines.pop() ?? ''
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      const raw = line.slice(6).trim()
      if (!raw) continue
      try {
        const event = JSON.parse(raw) as SSEEvent
        yield event.data as Record<string, unknown>
      } catch { /* malformed */ }
    }
  }
}

export interface MemoryFolderInfo {
  path: string
  summary: string
  owner_agent: string | null
  open: boolean
}

/** Folders the store DECLARES — including ones holding no file yet.
 *  A folder with no files does not exist in the table, so without this the
 *  knowledge bank cannot show the owner where a thing will go before
 *  something has gone there. */
export async function fetchMemoryFolders(config: AppConfig): Promise<MemoryFolderInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/memory/folders`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch { return [] }
}

/** Detached turns the backend is currently running (optionally one session or agent). */
export async function fetchActiveRuns(config: AppConfig, sessionId?: number, agentId?: string): Promise<ActiveRun[]> {
  try {
    const params = new URLSearchParams()
    if (sessionId != null) params.set('session_id', String(sessionId))
    if (agentId) params.set('agent_id', agentId)
    const q = params.toString() ? `?${params.toString()}` : ''
    const res = await fetch(`${config.apiBase}/chat/active${q}`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch { return [] }
}

/** Cancel a running turn (the stop button). Dropping the SSE socket no longer
 *  cancels a run, so this is the only way to actually stop one. */
export async function cancelRun(config: AppConfig, requestId: string): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/chat/cancel/${requestId}`, {
      method: 'POST', headers: authHeaders(config),
    })
    if (!res.ok) return false
    const d = await res.json()
    return !!d.cancelled
  } catch { return false }
}

/** Inject `text` into the turn `requestId` is currently streaming, instead of
 *  waiting for it to finish. Resolves false (never throws) when the turn is
 *  no longer accepting input, so the caller can keep
 *  the composer text rather than losing it. */
export async function steerRun(config: AppConfig, requestId: string, text: string, messageId = newRequestId(), expectedStepId?: string): Promise<boolean> {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 15000)
  try {
    const res = await fetch(`${config.apiBase}/chat/steer/${requestId}`, {
      method: 'POST',
      signal: controller.signal,
      headers: { ...authHeaders(config), 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, message_id: messageId, expected_step_id: expectedStepId }),
    })
    if (!res.ok) return false
    const d = await res.json()
    return !!d.steered
  } catch { return false }
  finally { clearTimeout(timeout) }
}

export async function fetchMessages(
  config: AppConfig,
  sessionId: number
): Promise<import('./types').ChatMessage[]> {
  const res = await fetch(`${config.apiBase}/sessions/${sessionId}/messages`, {
    headers: authHeaders(config, { 'X-Chat-Format': 'room-v1' }),
  })
  if (!res.ok) return []
  return res.json()
}

export async function fetchSessions(
  config: AppConfig,
  limit = 500,
  before?: number
): Promise<Session[]> {
  const res = await fetch(`${config.apiBase}/sessions?agent_id=${config.agentId}&limit=${limit}${before == null ? '' : `&before=${before}`}`, {
    headers: authHeaders(config),
  })
  if (!res.ok) throw new Error(`Session history unavailable (${res.status})`)
  return res.json()
}

/* ── Projects ──────────────────────────────────────────────────────────────
 * Every call carries agent_id. That is not decoration: the backend refuses a
 * cross-agent read, so a call that forgets it silently addresses Speda's
 * workspaces from whichever agent this build is pointed at. The parameter comes
 * off `config`, which the agent switcher rewrites, so switching agents switches
 * the whole project set the way it already switches chat history.
 */

export async function fetchProjects(
  config: AppConfig,
  includeArchived = false
): Promise<import('./types').Project[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/projects?agent_id=${config.agentId}&include_archived=${includeArchived}`,
      { headers: authHeaders(config) }
    )
    if (!res.ok) throw new Error(await res.text().catch(() => `Project request failed (${res.status})`))
    return res.json()
  } catch (err) {
    throw err
  }
}

export async function createProject(
  config: AppConfig,
  body: { name: string; path: string; description?: string; instructions?: string; icon?: string; color?: string }
): Promise<import('./types').Project> {
  const res = await fetch(`${config.apiBase}/projects`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ ...body, agent_id: config.agentId }),
  })
  if (!res.ok) throw new Error(await res.text().catch(() => `HTTP ${res.status}`))
  return res.json()
}

export async function updateProject(
  config: AppConfig,
  projectId: number,
  patch: Partial<{
    name: string; description: string; instructions: string
    icon: string; color: string; pinned: boolean; archived: boolean
  }>
): Promise<import('./types').Project> {
  const res = await fetch(
    `${config.apiBase}/projects/${projectId}?agent_id=${config.agentId}`,
    {
      method: 'PATCH',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(patch),
    }
  )
  if (!res.ok) throw new Error(await res.text().catch(() => `HTTP ${res.status}`))
  return res.json()
}

export async function deleteProject(config: AppConfig, projectId: number): Promise<void> {
  const res = await fetch(`${config.apiBase}/projects/${projectId}?agent_id=${config.agentId}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
  if (!res.ok) throw new Error(await res.text())
}

export async function fetchProjectSessions(
  config: AppConfig,
  projectId: number
): Promise<Session[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/projects/${projectId}/sessions?agent_id=${config.agentId}`,
      { headers: authHeaders(config) }
    )
    if (!res.ok) throw new Error(await res.text().catch(() => `Project request failed (${res.status})`))
    return res.json()
  } catch (err) {
    throw err
  }
}

export async function fetchProjectFiles(
  config: AppConfig,
  projectId: number
): Promise<import('./types').ProjectFile[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/projects/${projectId}/files?agent_id=${config.agentId}`,
      { headers: authHeaders(config) }
    )
    if (!res.ok) throw new Error(await res.text().catch(() => `Project request failed (${res.status})`))
    return res.json()
  } catch (err) {
    throw err
  }
}

/** Upload one knowledge file. Reuses `fileToDocBlock` — the wire shape is the
 *  same as a chat attachment, and the backend runs the same extractor over it,
 *  so there is exactly one encoder in this client rather than two that drift. */
export async function uploadProjectFile(
  config: AppConfig,
  projectId: number,
  file: File
): Promise<import('./types').ProjectFile> {
  const block = await fileToDocBlock(file)
  const res = await fetch(
    `${config.apiBase}/projects/${projectId}/files?agent_id=${config.agentId}`,
    {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(block),
    }
  )
  if (!res.ok) {
    // The backend refuses an unreadable file and a full knowledge base by name,
    // so its message is worth more to the owner than "HTTP 400".
    const text = await res.text().catch(() => '')
    let detail = ''
    try { detail = JSON.parse(text)?.detail || '' } catch { detail = '' }
    throw new Error(detail || text || `HTTP ${res.status}`)
  }
  return res.json()
}

export async function deleteProjectFile(
  config: AppConfig,
  projectId: number,
  fileId: number
): Promise<void> {
  const res = await fetch(
    `${config.apiBase}/projects/${projectId}/files/${fileId}?agent_id=${config.agentId}`,
    { method: 'DELETE', headers: authHeaders(config) }
  )
  if (!res.ok) throw new Error(await res.text())
}

/** Pin how hard one model is asked to think, or clear the pin with level=null.
 *  Server-side and persisted, so Telegram and scheduled runs honour it too.
 *  Returns the resolved state, or null if the backend is too old to have the
 *  endpoint — the caller leaves its optimistic update in place either way and
 *  the next /models refresh tells the truth. */
export async function setModelThinking(
  config: AppConfig, model: string, level: string | null,
): Promise<{ thinking: string; thinking_pinned: boolean } | null> {
  try {
    const res = await fetch(`${config.apiBase}/models/thinking`, {
      method: 'POST',
      headers: { ...authHeaders(config), 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, level }),
    })
    if (!res.ok) return null
    return res.json()
  } catch {
    return null
  }
}

export async function setModelDaybreak(
  config: AppConfig, model: string, enabled: boolean,
): Promise<{ daybreak_selection: 'standard' | 'daybreak_blue' | 'daybreak_red'; daybreak_program: 'daybreak_blue' | 'daybreak_red'; daybreak_required: boolean }> {
  const res = await fetch(`${config.apiBase}/models/daybreak`, {
    method: 'POST',
    headers: { ...authHeaders(config), 'Content-Type': 'application/json' },
    body: JSON.stringify({ model, enabled }),
  })
  if (!res.ok) {
    const body = await res.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : `HTTP ${res.status}`)
  }
  return res.json()
}

export async function fetchModels(config: AppConfig): Promise<ModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/models`, {
      headers: authHeaders(config),
    })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/** Fetch a deliverable through the same authenticated route used for downloads. */
export async function fetchFile(config: AppConfig, path: string, signal?: AbortSignal, maxBytes?: number): Promise<Blob> {
  const url = new URL(`${config.apiBase}${path}`)
  if (!path.startsWith('/') || url.origin !== new URL(config.apiBase).origin) throw new Error('Invalid file URL')
  const res = await fetch(url, { headers: authHeaders(config), signal, redirect: 'error' })
  if (!res.ok) throw new Error(`Download failed: HTTP ${res.status}`)
  if (maxBytes && Number(res.headers.get('Content-Length')) > maxBytes) {
    void res.body?.cancel()
    throw new Error('File exceeds the preview limit')
  }
  const blob = await res.blob()
  if (maxBytes && blob.size > maxBytes) throw new Error('File exceeds the preview limit')
  return blob
}

export async function downloadFile(config: AppConfig, path: string, filename: string): Promise<void> {
  saveFileBlob(await fetchFile(config, path), filename)
}

export function saveFileBlob(blob: Blob, filename: string): void {
  const objUrl = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = objUrl
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(objUrl), 1000)
}

export interface MemoryFileInfo {
  path: string
  display_title?: string | null
  record_id?: string
  kind?: string
  version?: number
  content: string
  updated_at: string | null
  /** Canonical files are owner-editable from the board; system trails are not. */
  editable?: boolean
}

export interface OwnerModelItem {
  handle: string
  kind: 'core' | 'person' | 'project' | 'course' | string
  stable_key: string
  title: string
  text: string
}

/** The always-on owner model: what the assistant knows on every turn without a lookup. */
export interface OwnerModelSnapshot {
  enabled: boolean
  available: boolean
  epoch: number | null
  day: string | null
  bytes: number
  budget_bytes: number
  omitted: number
  items: OwnerModelItem[]
  text: string
}

export async function fetchOwnerModel(config: AppConfig): Promise<OwnerModelSnapshot | null> {
  try {
    const res = await fetch(`${config.apiBase}/memory/owner-model`, { headers: authHeaders(config) })
    if (!res.ok) return null
    return res.json()
  } catch { return null }
}

export interface ContinuityLogItem {
  handle: string
  record_id: string
  stable_key: string
  title: string
  status: string
  lifecycle: string
  changed_on: string
  question: string | null
  text: string
}

/** Recent states with their lifecycle, as the assistant receives them on every turn. */
export interface ContinuityLogSnapshot {
  enabled: boolean
  available: boolean
  window_days: number
  bytes: number
  budget_bytes: number
  omitted: number
  items: ContinuityLogItem[]
  text: string
}

export async function fetchContinuityLog(config: AppConfig): Promise<ContinuityLogSnapshot | null> {
  try {
    const res = await fetch(`${config.apiBase}/memory/continuity-log`, { headers: authHeaders(config) })
    if (!res.ok) return null
    return res.json()
  } catch { return null }
}

export function memoryFileLabel(file: MemoryFileInfo): string {
  return file.display_title?.trim() || file.path.split('/').pop() || file.path
}

export interface IaconStateFields {
  summary: string
  status: 'planned' | 'active' | 'waiting' | 'completed' | 'cancelled' | 'superseded'
  salience: 'high' | 'normal' | 'low'
  verified_on: string
  review_on: string
  starts_on: string | null
  ends_on: string | null
  closed_on: string | null
  question: string
}

export async function saveMemoryState(
  config: AppConfig, title: string, state: IaconStateFields, requestId: string, file?: MemoryFileInfo
): Promise<MemoryFileInfo> {
  const res = await fetch(`${config.apiBase}/memory/states`, {
    method: 'PUT',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      request_id: requestId, title, state, record_id: file?.record_id ?? null,
      expected_version: file?.version ?? 0,
    }),
  })
  if (res.ok) return res.json()
  if (res.status === 409) throw new Error('This state changed. Close and reopen it to review the latest version.')
  const detail = (await res.json().catch(() => null))?.detail
  throw new Error(typeof detail === 'string' ? detail : detail?.[0]?.msg ?? `Could not save state (${res.status}).`)
}

/** Speda's knowledge bank — the /memories virtual filesystem. */
export async function fetchMemoryFiles(config: AppConfig): Promise<MemoryFileInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/memory/files`, { headers: authHeaders(config)})
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

export interface MemoryConflict {
  conflict: true
  current: MemoryFileInfo
}

/** Commit an owner edit to a memory file. On a 409 (an agent wrote since the
 *  board loaded it) returns { conflict: true, current } so the caller can
 *  re-diff instead of clobbering. */
export async function commitMemoryFile(
  config: AppConfig,
  path: string,
  content: string,
  expectedUpdatedAt: string | null
): Promise<MemoryFileInfo | MemoryConflict> {
  const res = await fetch(`${config.apiBase}/memory/files`, {
    method: 'PUT',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ path, content, expected_updated_at: expectedUpdatedAt })
  })
  if (res.status === 409) {
    const body = await res.json().catch(() => null)
    return { conflict: true, current: body?.detail?.current }
  }
  if (!res.ok) throw new Error(`Commit failed (${res.status})`)
  return res.json()
}

export interface MemoryRevisionInfo {
  id: number
  path: string
  author: string
  action: string
  created_at: string | null
  before: string
  after: string
}

export async function fetchMemoryRevisions(config: AppConfig, path: string): Promise<MemoryRevisionInfo[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/memory/files/revisions?path=${encodeURIComponent(path)}`,
      { headers: authHeaders(config) }
    )
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

export async function restoreMemoryRevision(config: AppConfig, revisionId: number): Promise<MemoryFileInfo> {
  const res = await fetch(`${config.apiBase}/memory/files/restore`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ revision_id: revisionId })
  })
  if (!res.ok) throw new Error(`Restore failed (${res.status})`)
  return res.json()
}

export async function deleteMemoryFile(config: AppConfig, path: string): Promise<{ deleted: string; bytes: number; recoverable: boolean }> {
  const res = await fetch(`${config.apiBase}/memory/files?path=${encodeURIComponent(path)}`, {
    method: 'DELETE',
    headers: authHeaders(config)
  })
  if (!res.ok) {
    const err = await res.json().catch(() => null)
    throw new Error(err?.detail || `Delete failed (${res.status})`)
  }
  return res.json()
}

export async function renameMemoryFile(
  config: AppConfig,
  oldPath: string,
  newPath: string
): Promise<MemoryFileInfo> {
  const res = await fetch(`${config.apiBase}/memory/files/rename`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ old_path: oldPath, new_path: newPath })
  })
  if (res.ok) {
    return res.json()
  }
  if (res.status === 404 || res.status === 405) {
    const files = await fetchMemoryFiles(config)
    const existing = files.find(f => f.path === oldPath)
    if (!existing) throw new Error(`Source file '${oldPath}' not found`)
    const created = await commitMemoryFile(config, newPath, existing.content, null)
    if ('conflict' in created) throw new Error('Target file already exists or conflict occurred')
    await deleteMemoryFile(config, oldPath).catch(() => {})
    return created
  }
  const err = await res.json().catch(() => null)
  throw new Error(err?.detail || `Rename failed (${res.status})`)
}

export async function createMemoryFile(
  config: AppConfig,
  path: string,
  content = ''
): Promise<MemoryFileInfo> {
  const res = await commitMemoryFile(config, path, content, null)
  if ('conflict' in res) {
    throw new Error('File already exists or conflict occurred')
  }
  return res
}


export interface ConnectionInfo {
  server: string
  label: string
  connected: boolean
  active: boolean
  always_on?: boolean
  error?: string | null
  tools: number
  tokens: number
  needs: string | null
}

export async function getConnections(config: AppConfig): Promise<{ servers: ConnectionInfo[]; active_tool_tokens: number; itpm_limit: number | null }> {
  const res = await fetch(`${config.apiBase}/connections`, { headers: authHeaders(config)})
  if (!res.ok) return { servers: [], active_tool_tokens: 0, itpm_limit: null }
  return res.json()
}

export async function googleLoginUrl(config: AppConfig): Promise<{ auth_url?: string; error?: string }> {
  const res = await fetch(`${config.apiBase}/connections/google/login`, { headers: authHeaders(config)})
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function googleStatus(config: AppConfig): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/connections/google/status`, { headers: authHeaders(config)})
    if (!res.ok) return false
    return (await res.json()).connected === true
  } catch { return false }
}

export async function googleDisconnect(config: AppConfig): Promise<void> {
  await fetch(`${config.apiBase}/connections/google/disconnect`, {
    method: 'POST',
    headers: authHeaders(config),
  })
}

export async function microsoftLoginUrl(config: AppConfig): Promise<{ auth_url?: string; error?: string }> {
  const res = await fetch(`${config.apiBase}/connections/microsoft/login`, { headers: authHeaders(config)})
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function microsoftStatus(config: AppConfig): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/connections/microsoft/status`, { headers: authHeaders(config)})
    if (!res.ok) return false
    return (await res.json()).connected === true
  } catch { return false }
}

export async function microsoftDisconnect(config: AppConfig): Promise<void> {
  await fetch(`${config.apiBase}/connections/microsoft/disconnect`, {
    method: 'POST',
    headers: authHeaders(config),
  })
}

/* ── Hand-added MCP servers ───────────────────────────────────────────────
   A server is a command or a URL plus credentials, so the owner can wire one
   up without a code change — which is the whole point of MCP as a tier. */

export interface CustomMcpServer {
  name: string
  transport: 'stdio' | 'http'
  allowed_agents?: string[]
  allowed_tools?: string[] | null
  read_only_tools?: string[]
  command: string | string[]
  url: string
  /** Credential values come back MASKED; sending one back unchanged keeps the
      stored secret rather than overwriting it with the placeholder. */
  env: Record<string, string>
  headers: Record<string, string>
  enabled: boolean
  note: string
  added_at?: string
  connected?: boolean
  tools?: number
  tokens?: number
  error?: string | null
}

export async function getCustomMcpServers(
  config: AppConfig,
): Promise<{ servers: CustomMcpServer[]; reserved: string[] }> {
  const res = await fetch(`${config.apiBase}/connections/mcp`, { headers: authHeaders(config) })
  if (!res.ok) return { servers: [], reserved: [] }
  return res.json()
}

export async function saveCustomMcpServer(
  config: AppConfig,
  server: Partial<CustomMcpServer>,
): Promise<{ connected?: boolean; tools?: number; error?: string; message?: string }> {
  const res = await fetch(`${config.apiBase}/connections/mcp`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify(server),
  })
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function deleteCustomMcpServer(config: AppConfig, name: string): Promise<void> {
  await fetch(`${config.apiBase}/connections/mcp/${encodeURIComponent(name)}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
}

// ── Web portals — the sites the owner has an account on ─────────────────────
// The password comes back MASKED and is meant to be sent back that way: the
// backend reads an unchanged mask as "keep the stored one", which is what lets
// the owner fix a label without retyping a credential they can no longer see.

export interface Portal {
  name: string
  label: string
  login_url: string
  home_url: string
  username: string
  /** Masked on read. Send it back untouched to keep the stored password. */
  password: string
  selectors: Record<string, string>
  extra_fields: Record<string, string>
  success_selector: string
  success_url_contains: string
  allowed_agents: string[]
  note: string
  enabled: boolean
  added_at?: string
  last_login?: string
  last_status?: string
}

export interface BrowserStatus {
  status: 'ok' | 'down' | 'off'
  reason?: string
  sessions?: number
  profiles?: string[]
}

export async function getPortals(
  config: AppConfig,
): Promise<{ portals: Portal[]; browser: BrowserStatus; agents: string[] }> {
  const res = await fetch(`${config.apiBase}/connections/portals`, { headers: authHeaders(config) })
  if (!res.ok) return { portals: [], browser: { status: 'down', reason: `HTTP ${res.status}` }, agents: [] }
  return res.json()
}

export async function savePortal(
  config: AppConfig,
  portal: Partial<Portal> & { test?: boolean },
): Promise<{ ok?: boolean | null; error?: string; message?: string; landed_on?: string }> {
  const res = await fetch(`${config.apiBase}/connections/portals`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify(portal),
  })
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function portalLogin(
  config: AppConfig,
  name: string,
): Promise<{ ok?: boolean; already?: boolean; message?: string; landed_on?: string; error?: string }> {
  const res = await fetch(`${config.apiBase}/connections/portals/${encodeURIComponent(name)}/login`, {
    method: 'POST',
    headers: authHeaders(config),
  })
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function portalForget(config: AppConfig, name: string): Promise<void> {
  await fetch(`${config.apiBase}/connections/portals/${encodeURIComponent(name)}/forget`, {
    method: 'POST',
    headers: authHeaders(config),
  })
}

export async function deletePortal(config: AppConfig, name: string): Promise<void> {
  await fetch(`${config.apiBase}/connections/portals/${encodeURIComponent(name)}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
}

// ── Device bridge — the owner's phones as tools for the agents ──────────────

export interface PhoneEnrollment {
  id: string
  device_id: string
  label: string
  enabled: boolean
  revoked: boolean
  capabilities: Record<string, { granted?: boolean }>
  app_version: string
  /** UTC without an offset, as the server stores it. */
  last_seen: string | null
  /** Whether the phone has a push registration; the server refuses to enable without one. */
  push: boolean
  open_commands: { operation_id: string; tool: string; status: string }[]
}

/** Throws with the server's own reason, so a refusal is shown as it was given. */
async function phoneRequest(config: AppConfig, path: string, init: RequestInit = {}) {
  const res = await fetch(`${config.apiBase}/device-bridge/enrollments${path}`, init)
  const body = await res.json().catch(() => null)
  if (!res.ok) throw new Error(body?.detail || `HTTP ${res.status}`)
  return body
}

export async function getPhones(config: AppConfig): Promise<PhoneEnrollment[]> {
  const body = await phoneRequest(config, '', { headers: authHeaders(config) })
  return (body.enrollments as PhoneEnrollment[]).filter(phone => !phone.revoked)
}

export const setPhoneEnabled = (config: AppConfig, id: string, enabled: boolean) =>
  phoneRequest(config, `/${encodeURIComponent(id)}/enabled`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ enabled }),
  })

export const revokePhone = (config: AppConfig, id: string) =>
  phoneRequest(config, `/${encodeURIComponent(id)}`, { method: 'DELETE', headers: authHeaders(config) })

/** Clear a command whose outcome is unknown, once the owner has looked at the phone. */
export const resolvePhoneCommand = (config: AppConfig, id: string, operation: string) =>
  phoneRequest(config, `/${encodeURIComponent(id)}/commands/${encodeURIComponent(operation)}/resolve`, {
    method: 'POST', headers: authHeaders(config),
  })

// ── When agents may call: the owner's rules and how recent calls went ───────

export interface CallRule { id: string; words: string; once: boolean; at_night: boolean; agent: string }
export interface AgentCall {
  id: string
  agent: string
  /** Owner's local time, already formatted by the server. */
  at: string
  reason: string
  matter: string
  status: string
  reaction: 'wanted' | 'unwanted' | 'missing' | null
}

async function callsRequest(config: AppConfig, path = '', init: RequestInit = {}) {
  const res = await fetch(`${config.apiBase}/calls${path}`, { headers: authHeaders(config), ...init })
  const body = await res.json().catch(() => null)
  if (!res.ok) throw new Error(body?.detail || `HTTP ${res.status}`)
  return body
}

export const getCalls = (config: AppConfig): Promise<{ rules: CallRule[]; calls: AgentCall[] }> => callsRequest(config)

export const endCallRule = (config: AppConfig, id: string) =>
  callsRequest(config, `/rules/${encodeURIComponent(id)}`, { method: 'DELETE' })

export const reactToCall = (config: AppConfig, id: string, reaction: 'wanted' | 'unwanted') =>
  callsRequest(config, `/${encodeURIComponent(id)}/reaction`, {
    method: 'POST', headers: authHeaders(config, { 'Content-Type': 'application/json' }), body: JSON.stringify({ reaction }),
  })

export async function notionLoginUrl(config: AppConfig): Promise<{ auth_url?: string; error?: string }> {
  const res = await fetch(`${config.apiBase}/connections/notion/login`, { headers: authHeaders(config)})
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function notionStatus(config: AppConfig): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/connections/notion/status`, { headers: authHeaders(config)})
    if (!res.ok) return false
    return (await res.json()).connected === true
  } catch { return false }
}

export async function notionDisconnect(config: AppConfig): Promise<void> {
  await fetch(`${config.apiBase}/connections/notion/disconnect`, {
    method: 'POST',
    headers: authHeaders(config),
  })
}

export async function setConnection(config: AppConfig, server: string, active: boolean): Promise<void> {
  await fetch(`${config.apiBase}/connections`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ server, active }),
  })
}

/* ── Automations — Speda's proactive n8n watchers ─────────────────────────── */

/** The six things the owner can build from Settings — three fire on a clock,
 *  three ("hook_*") fire on an event instead. See templates.py. */
export type AutomationTemplate =
  | 'briefing' | 'task' | 'reminder' | 'proactive_ask'
  | 'hook_keyword' | 'hook_address' | 'hook_mail'

export type AutomationFrequency = 'once' | 'daily' | 'weekly' | 'monthly'

/**
 * When an automation fires, as STRUCTURE.
 *
 * The backend deliberately does not send a sentence: this pane renders in two
 * languages, and "Günde bir" chosen server-side would have picked one for the
 * owner. `cron` rides along for debugging only — never show it. See
 * packages/igor/app/automations/schedule.py.
 */
export interface AutomationSchedule {
  frequency: AutomationFrequency
  at: string                    // 'HH:MM' in the owner's timezone
  days?: number[]               // weekly — 1=Mon … 7=Sun
  dom?: number                  // monthly — day of month
  date?: string                 // once — 'YYYY-MM-DD'
  skips_short_months?: boolean  // monthly on the 29th+ — February eats it
  timezone: string
  cron: string | null
}

/**
 * A weekday class this automation's agent must be TOLD rather than left to work
 * out — "gym günü" on Mon/Wed/Fri. Computed by n8n at fire time and appended to
 * the instruction, because a model asked to derive it from a prose schedule
 * once told the owner he had trained on a day he had not.
 */
export interface AutomationDayFlag {
  label: string
  days: number[]   // 1=Mon … 7=Sun
}

/**
 * A Hook's structured watcher config — url/domain and polling interval, never
 * a sentence, same reason `AutomationSchedule` is structural. See
 * `composer.hook_display()`.
 */
export interface AutomationHook {
  type: 'keyword' | 'address' | 'mail'
  url?: string
  look_for?: string
  domain?: string
  recipient?: string
  interval_minutes: number
}

/** One agent that can own an automation, for the form's picker. */
export interface AutomationAgent {
  agent_id: string
  name: string
  domain: string
}

export interface AutomationInfo {
  id: number
  agent_id: string
  n8n_workflow_id: string | null
  name: string
  kind: 'schedule' | 'web_watch' | 'rss_watch' | 'webhook' | string
  intent: string
  active: boolean
  created_at: string | null
  expires_at: string | null
  last_fired_at: string | null
  summary: string
  /** Null for a raw agent-authored watcher — it has no template at all. */
  template: AutomationTemplate | null
  /** Null for a Hook or a raw watcher — neither has a clock. */
  schedule: AutomationSchedule | null
  /** Null for anything that isn't a Hook. */
  hook: AutomationHook | null
  /** The editable content half: what the owner asked for, possibly rewritten. */
  instruction: string | null
  /** His original wording, kept even after a polish so the editor can show it. */
  instruction_raw: string | null
  intent_status: 'raw' | 'polished' | 'failed' | null
  options: string[] | null
  every_minutes: number | null
  max_asks: number | null
  day_flags: AutomationDayFlag[] | null
  url: string | null
  look_for: string | null
  domain: string | null
  recipient: string | null
  interval_minutes: number | null
  /** Push automations only — reply spoken in the firing agent's TTS voice and
   *  sent as a Telegram audio message instead of text. Always false for
   *  proactive_ask, which already delivers through the reminders tool. */
  voice: boolean
  language?: string | null
}

/** The form's payload. Mirrors the composer spec; the backend validates it. */
export interface AutomationDraft {
  agent_id: string
  template: AutomationTemplate
  name: string
  instruction: string
  /** Required for the three schedule templates; absent for the three Hooks. */
  schedule?: {
    frequency: AutomationFrequency
    at: string
    days?: number[]
    dom?: number
    date?: string
  }
  options?: string[]
  every_minutes?: number
  max_asks?: number
  day_flags?: AutomationDayFlag[]
  /** Hook fields — hook_keyword/hook_address use url(+look_for); hook_mail
   *  uses domain(+recipient). interval_minutes applies to all three. */
  url?: string
  look_for?: string
  domain?: string
  recipient?: string
  interval_minutes?: number
  /** Any push template except proactive_ask. */
  voice?: boolean
  language?: string | null
}

export interface AutomationsStatus {
  n8n_configured: boolean
  n8n_online: boolean
  n8n_url: string
  telegram_configured: boolean
  telegram_connected: boolean
}

/** One past firing of an automation — what models/automation_run.py persists. */
export interface AutomationRun {
  id: number
  status: 'ok' | 'failed' | 'cancelled' | string
  delivered: boolean
  channel: 'text' | 'voice' | 'silent' | string
  report: string
  request_id: string
  fired_at: string | null
}

export async function getAutomations(config: AppConfig): Promise<AutomationInfo[]> {
  const res = await fetch(`${config.apiBase}/automations`, { headers: authHeaders(config)})
  if (!res.ok) return []
  return (await res.json()).automations ?? []
}

/** Toggle a watcher on/off. The backend refuses the flip — and leaves the row
 *  untouched — when it can't also sync n8n (unreachable, not configured), so
 *  the caller must check for `error` and revert its optimistic update rather
 *  than assume the POST landed. */
export async function toggleAutomation(
  config: AppConfig, id: number, active: boolean,
): Promise<{ error: string } | null> {
  try {
    const res = await fetch(`${config.apiBase}/automations/${id}/toggle`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ active }),
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok || data?.error) return { error: data?.error || `Request failed (${res.status})` }
    return null
  } catch (e) {
    return { error: e instanceof Error ? e.message : 'Could not reach the backend.' }
  }
}

export async function deleteAutomation(config: AppConfig, id: number): Promise<void> {
  await fetch(`${config.apiBase}/automations/${id}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
}

export async function getAutomationAgents(config: AppConfig): Promise<AutomationAgent[]> {
  try {
    const res = await fetch(`${config.apiBase}/automations/agents`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return (await res.json()).agents ?? []
  } catch { return [] }
}

/**
 * Create an automation. Resolves to the created row, or `{ error }` carrying the
 * backend's own message — which names the field and the fix, and is the only
 * feedback the form has to give.
 */
export async function createAutomation(
  config: AppConfig, draft: AutomationDraft,
): Promise<AutomationInfo | { error: string }> {
  try {
    const res = await fetch(`${config.apiBase}/automations`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(draft),
    })
    if (!res.ok) return { error: `HTTP ${res.status}` }
    return await res.json()
  } catch (e) { return { error: String(e) } }
}

/** Edit in place. The n8n workflow is updated, never recreated, so its "already
 *  fired today" memory and execution history survive the edit. */
export async function updateAutomation(
  config: AppConfig, id: number, draft: Partial<AutomationDraft>,
): Promise<AutomationInfo | { error: string }> {
  try {
    const res = await fetch(`${config.apiBase}/automations/${id}`, {
      method: 'PUT',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(draft),
    })
    if (!res.ok) return { error: `HTTP ${res.status}` }
    return await res.json()
  } catch (e) { return { error: String(e) } }
}

/**
 * Fire an automation's stored intent right now — the exact turn n8n would
 * start when its schedule comes due, not a mock. A push automation really
 * pushes to Telegram; a proactive ask really nags with real buttons. Never
 * touches n8n's own "already fired today" latch, so it cannot cause or be
 * mistaken for a duplicate real firing.
 */
export async function testAutomation(
  config: AppConfig, id: number,
): Promise<{ started: true; request_id: string } | { error: string }> {
  try {
    const res = await fetch(`${config.apiBase}/automations/${id}/test`, {
      method: 'POST',
      headers: authHeaders(config),
    })
    const body = await res.json().catch(() => ({}))
    if (!res.ok) return { error: body?.error || `HTTP ${res.status}` }
    if (body.error) return { error: body.error }
    return { started: true, request_id: body.request_id }
  } catch (e) { return { error: String(e) } }
}

/** Past firings of one automation, newest first — the Settings "History" view. */
export async function getAutomationRuns(
  config: AppConfig, id: number, limit = 30,
): Promise<AutomationRun[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/automations/${id}/runs?limit=${limit}`,
      { headers: authHeaders(config) },
    )
    if (!res.ok) return []
    return (await res.json()).runs ?? []
  } catch { return [] }
}

export async function getAutomationsStatus(config: AppConfig): Promise<AutomationsStatus | null> {
  try {
    const res = await fetch(`${config.apiBase}/automations/status`, { headers: authHeaders(config)})
    if (!res.ok) return null
    return res.json()
  } catch { return null }
}

export async function telegramConnect(config: AppConfig): Promise<{ link?: string; error?: string }> {
  const res = await fetch(`${config.apiBase}/automations/telegram/connect`, {
    method: 'POST',
    headers: authHeaders(config),
  })
  if (!res.ok) return { error: `HTTP ${res.status}` }
  return res.json()
}

export async function telegramStatus(config: AppConfig): Promise<{ configured: boolean; connected: boolean }> {
  const res = await fetch(`${config.apiBase}/automations/telegram/status`, { headers: authHeaders(config)})
  if (!res.ok) return { configured: false, connected: false }
  return res.json()
}

export async function getBudgetMode(config: AppConfig): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/budget-mode`, {
      headers: authHeaders(config),
    })
    if (!res.ok) return true
    const data = await res.json()
    return !!data.budget_mode
  } catch {
    return true
  }
}

export async function setBudgetMode(config: AppConfig, enabled: boolean): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/budget-mode`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ enabled }),
    })
    if (!res.ok) return enabled
    const data = await res.json()
    return !!data.budget_mode
  } catch {
    return enabled
  }
}

export async function deleteSession(config: AppConfig, sessionId: number): Promise<void> {
  try {
    await fetch(`${config.apiBase}/sessions/${sessionId}`, {
      method: 'DELETE',
      headers: authHeaders(config),
    })
  } catch { /* non-fatal */ }
}

export async function exportSession(config: AppConfig, sessionId: number): Promise<string | null> {
  const res = await fetch(`${config.apiBase}/sessions/${sessionId}/export`, {
    headers: authHeaders(config),
  })
  if (!res.ok) {
    const error = await res.json().catch(() => null)
    throw new Error(error?.detail || `HTTP ${res.status}`)
  }
  const content = JSON.stringify(await res.json(), null, 2)
  const filename = `chat-${sessionId}-debug-${new Date().toISOString().replace(/[:.]/g, '-')}.json`
  if (window.api?.saveChatExport) return window.api.saveChatExport(filename, content)
  const url = URL.createObjectURL(new Blob([content], { type: 'application/json;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
  return filename
}

export async function renameSession(
  config: AppConfig,
  sessionId: number,
  title: string
): Promise<void> {
  try {
    await fetch(`${config.apiBase}/sessions/${sessionId}`, {
      method: 'PATCH',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ title }),
    })
  } catch { /* non-fatal */ }
}

export async function importChats(
  config: AppConfig,
  file: File
): Promise<{ accepted: boolean; message: string }> {
  const form = new FormData()
  form.append('file', file)
  // NOTE: do not set Content-Type — the browser adds the multipart boundary.
  const res = await fetch(`${config.apiBase}/admin/import-chats`, {
    method: 'POST',
    headers: authHeaders(config),
    body: form,
  })
  if (!res.ok) {
    const text = await res.text().catch(() => `HTTP ${res.status}`)
    throw new Error(text)
  }
  return res.json()
}

export async function indexHistory(
  config: AppConfig
): Promise<{ accepted: boolean; job_id?: number; message: string }> {
  const res = await fetch(`${config.apiBase}/admin/index-history`, {
    method: 'POST',
    headers: authHeaders(config),
  })
  if (!res.ok) {
    const text = await res.text().catch(() => `HTTP ${res.status}`)
    throw new Error(text)
  }
  return res.json()
}

export interface MemoryStatus {
  job: {
    id: number
    status: 'pending' | 'running' | 'done' | 'failed'
    attempts: number
    last_error: string | null
    /** Written by the running rebuild itself, so a long job reports where it is. */
    progress?: { done: number; total: number; stored: number } | null
  } | null
  observations: number
  by_origin: Record<string, number>
  at_risk_facts: number
  thin_compositions: string[]
  verdict: string
}

/** Where the memory record stands. Cheap (no model call) — safe to poll. */
export async function memoryStatus(config: AppConfig): Promise<MemoryStatus> {
  const res = await fetch(`${config.apiBase}/admin/memory/status`, {
    headers: authHeaders(config),
  })
  if (!res.ok) {
    const text = await res.text().catch(() => `HTTP ${res.status}`)
    throw new Error(text)
  }
  return res.json()
}

/* ── Inter-agent comms (AGENT_COMMS tray) ─────────────────────────────────── */

export interface AgentCommEntry {
  id: number
  request_id: string
  from_agent: string
  to_agent: string
  kind: string          // dispatch | broadcast
  protocol: string      // direct | house_party
  task: string
  result: string | null
  status: string        // running | ok | error | timeout | offline | refused
  duration_ms: number | null
  created_at: string
  session_id?: number | null
}

/** Recent inter-agent traffic, newest first. after_id polls incrementally. */
export async function fetchAgentComms(
  config: AppConfig,
  limit = 100,
  afterId = 0,
): Promise<AgentCommEntry[]> {
  try {
    const res = await fetch(
      `${config.apiBase}/agents/comms?limit=${limit}&after_id=${afterId}`,
      { headers: authHeaders(config) },
    )
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

export async function getHouseParty(config: AppConfig): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/agents/house-party`, { headers: authHeaders(config) })
    if (!res.ok) return false
    return !!(await res.json()).engaged
  } catch {
    return false
  }
}

/** Protocol state must remain unknown on a transport failure, never silently off. */
export async function readHouseParty(config: AppConfig): Promise<boolean> {
  const res = await fetch(`${config.apiBase}/agents/house-party`, { headers: authHeaders(config) })
  if (!res.ok) throw new Error(`House Party status unavailable (${res.status})`)
  return !!(await res.json()).engaged
}

export async function standDownHouseParty(config: AppConfig): Promise<void> {
  const res = await fetch(`${config.apiBase}/agents/house-party`, {
    method: 'POST', headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ engaged: false, platform: desktopClientContext().platform }),
  })
  if (!res.ok || (await res.json()).engaged !== false) throw new Error('House Party stand-down was not confirmed. The room remains open.')
}

/** Stand the protocol down (and, historically, the un-gated toggle).
 *
 *  Engaging goes through engageHouseParty, which carries the passphrase. This
 *  still sends `platform` so an engage attempted through here is judged by the
 *  same rule rather than slipping past it. */
export async function setHouseParty(config: AppConfig, engaged: boolean): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/agents/house-party`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ engaged, platform: desktopClientContext().platform }),
    })
    if (!res.ok) return engaged
    return !!(await res.json()).engaged
  } catch {
    return engaged
  }
}

/* ── Lockdown Protocol ────────────────────────────────────────────────────── */

export interface LockdownState {
  /** Client-side only: false when THIS APP could not reach Igor at all. Without
   *  it the fallback below reads as `enabled: false`, and the panel then says
   *  "disabled on this deployment — set LOCKDOWN_PROTOCOL_ENABLED" about a
   *  server it never managed to ask. Same distinction the three host protocols
   *  carry, and it belongs here for the same reason: the comment below already
   *  said an unreachable backend is not proof containment is off, but nothing
   *  downstream could tell. */
  reachable: boolean
  engaged: boolean
  enabled: boolean
  /** What the host firewall actually shows, keyed by what each rule seals.
   *  Reported separately from `engaged` so a drift between the flag and the
   *  real rules is visible instead of averaged away. */
  rules: Record<string, boolean>
  report?: string | null
  /** Unix seconds at which the server lifts the lockdown by itself. */
  until?: number | null
}

export async function getLockdown(config: AppConfig): Promise<LockdownState> {
  try {
    const res = await fetch(`${config.apiBase}/agents/lockdown`, { headers: authHeaders(config) })
    if (!res.ok) return { reachable: false, engaged: false, enabled: false, rules: {} }
    return { ...(await res.json()), reachable: true }
  } catch {
    // Unreachable backend is NOT proof containment is off — say nothing rather
    // than render an all-clear the server never sent.
    return { reachable: false, engaged: false, enabled: false, rules: {} }
  }
}

/** Stand containment down. Never takes a passphrase: the way out must always be
 *  available, or a lockdown could outlive the owner's ability to lift it. */
export async function standDownLockdown(
  config: AppConfig,
): Promise<{ ok: boolean; error?: string; report?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/agents/lockdown`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ engaged: false }),
    })
    if (!res.ok) {
      const detail = await res.json().catch(() => null)
      return { ok: false, error: detail?.detail ?? `Stand down failed (HTTP ${res.status}).` }
    }
    const body = await res.json()
    return { ok: true, report: body.report }
  } catch {
    return { ok: false, error: "Couldn't reach the backend to stand down." }
  }
}


/* ── The host protocols ────────────────────────────────────────────────────
 *
 * Read-only status for the three protocols the owner drives through Orion, plus
 * the one action worth its own button.
 *
 * All four follow the rule getLockdown established: an unreachable backend is
 * NOT evidence that everything is fine. Each fallback is the shape that reads as
 * "unknown / no protection" rather than a green light the server never sent —
 * `status: 'error'` for the lifeboat, `stale: true` for Octavius. Otherwise the
 * panel reports a healthy disk and a fresh backup at precisely the moment the
 * server stopped answering.
 *
 * They are also deliberately absent from the pane's 5-second poll: a lifeboat
 * read is an SSH round trip to the host and an Octavius read is a Google API
 * call. Neither answer changes meaningfully in five seconds, and paying for them
 * at that rate for as long as a settings window is open would be absurd.
 */

export interface LifeboatReadings {
  filesystem?: string
  disk_pct?: number
  disk_free_gb?: number
  disk_total_gb?: number
  inode_pct?: number
  mem_pct?: number
  mem_available_gb?: number
  mem_total_gb?: number
  swap_pct?: number
  docker_reclaimable_gb?: number
}

export interface LifeboatState {
  /** Client-side only: false when THIS APP could not reach Igor at all. Kept
   *  apart from `status` because the three failures need different answers —
   *  the app cannot reach Igor, Igor cannot reach the host, or the protocol is
   *  switched off. Collapsing them is how a panel tells you a protocol is
   *  disabled when in fact nobody asked it anything. */
  reachable: boolean
  /** ok | error | disabled */
  status: string
  /** healthy | watch | critical — the WORST of disk, inodes and memory. */
  level: string
  by_resource: Record<string, string>
  pressed: string[]
  readings: LifeboatReadings
  summary: string
  recommendation: string
  target_free_gb: number
  detail: string
}

const lifeboatUnknown = (): LifeboatState => ({
  reachable: false, status: 'error', level: 'healthy', by_resource: {}, pressed: [],
  readings: {}, summary: '', recommendation: '', target_free_gb: 0, detail: '',
})

export async function getLifeboat(config: AppConfig): Promise<LifeboatState> {
  try {
    const res = await fetch(`${config.apiBase}/host/lifeboat`, { headers: authHeaders(config) })
    if (!res.ok) return lifeboatUnknown()
    return { ...(await res.json()), reachable: true }
  } catch {
    return lifeboatUnknown()
  }
}

export interface DoormatChecklistItem {
  provider: string
  where: string
  field: string
  value: string
  note: string
}

/** Whether a hostname reaches THIS server (its instance id), not merely whether something answers. */
export interface DoormatProbe {
  host: string
  addresses: string[]
  serving: boolean
  /** Why not, when not: 'does not resolve', 'another server answers (parked…)', … */
  reason: string
}

export interface DoormatSpareKey {
  /** <label>.<ip>.sslip.io — a free name that always resolves to the server's IP. */
  host: string
  address: string
  opened_at: string
  /** Telegram webhooks point at the spare name. */
  active: boolean
  serving: boolean
  reason: string
}

export interface DoormatRegistration {
  known: boolean
  domain: string
  expires_at: string
  days_left: number | null
  status: string[]
  error: string
}

export interface DoormatWebhook {
  agent: string
  host: string
  pending: number
  last_error: string
  ok: boolean
}

export interface DoormatState {
  /** Client-side only — see LifeboatState.reachable. */
  reachable: boolean
  enabled: boolean
  /** '' (idle) | 'staged' | 'cutover' */
  phase: string
  target: string
  previous: string
  staged_at: string
  cutover_at: string
  current_domain: string
  current_probe: DoormatProbe | null
  target_probe: DoormatProbe | null
  /** null while idle; otherwise whether the new domain actually reaches this server. */
  target_serving: boolean | null
  /** Cutover written but Igor not restarted, so it still runs on the old domain. */
  restart_pending: boolean
  peers: { host: string; serving: boolean; reason: string }[]
  spare_key: DoormatSpareKey | null
  registration: DoormatRegistration | null
  /** Only while a move or the Spare Key is in progress. */
  telegram: DoormatWebhook[]
  /** 'healthy' | 'watch' | 'critical' */
  level: string
  reasons: string[]
  checklist: DoormatChecklistItem[]
  history: { from: string; to: string; retired_at: string }[]
  detail: string
}

const doormatUnknown = (): DoormatState => ({
  reachable: false, enabled: false, phase: '', target: '', previous: '', staged_at: '', cutover_at: '',
  current_domain: '', current_probe: null, target_probe: null, target_serving: null, restart_pending: false,
  peers: [], spare_key: null, registration: null, telegram: [], level: '', reasons: [],
  checklist: [], history: [], detail: '',
})

export async function getDoormat(config: AppConfig): Promise<DoormatState> {
  try {
    const res = await fetch(`${config.apiBase}/host/doormat`, { headers: authHeaders(config) })
    if (!res.ok) return doormatUnknown()
    // Spread over the defaults so an older server without the newer fields still renders.
    return { ...doormatUnknown(), ...(await res.json()), reachable: true }
  } catch {
    return doormatUnknown()
  }
}

export interface BackupEntry {
  id: string
  name: string
  bytes: number
  mb: number
  created: string
  sha256: string
}

export interface OctaviusState {
  /** Client-side only — see LifeboatState.reachable. */
  reachable: boolean
  enabled: boolean
  count: number
  latest: BackupEntry | null
  age_hours: number | null
  /** Newest copy too old, none at all, or Drive unreachable. All three mean the
   *  same thing to whoever is reading: no protection you can count on. */
  stale: boolean
  detail: string
}

const octaviusUnknown = (): OctaviusState => ({
  reachable: false, enabled: false, count: 0, latest: null, age_hours: null, stale: true, detail: '',
})

export async function getOctavius(config: AppConfig): Promise<OctaviusState> {
  try {
    const res = await fetch(`${config.apiBase}/admin/octavius`, { headers: authHeaders(config) })
    if (!res.ok) return octaviusUnknown()
    return { ...(await res.json()), reachable: true }
  } catch {
    return octaviusUnknown()
  }
}

/** Take a backup now. Minutes on a large database — snapshot, gzip, upload — so
 *  the caller keeps its button disabled throughout rather than assuming speed.
 *  A failed run returns ok:false with the STAGE it stopped at, which the panel
 *  shows: an 'integrity' failure is a statement about the live database, not
 *  about the backup, and must not read as "try again later". */
export async function runOctaviusBackup(
  config: AppConfig,
): Promise<{ ok: boolean; name?: string; stage?: string; error?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/admin/octavius/backup`, {
      method: 'POST',
      headers: authHeaders(config),
    })
    if (!res.ok) return { ok: false, error: `Backup failed (HTTP ${res.status}).` }
    const body = await res.json()
    return { ok: !!body.ok, name: body.name, stage: body.stage, error: body.error }
  } catch {
    return { ok: false, error: 'Could not reach the server.' }
  }
}

export interface OctaviusRestoreState {
  job_id?: string
  phase: string
  name?: string
  error?: string
  rolled_back?: boolean
  rollback_path?: string
}

export async function getOctaviusBackups(config: AppConfig): Promise<BackupEntry[]> {
  const res = await fetch(`${config.apiBase}/admin/octavius/backups`, { headers: authHeaders(config) })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json()
}

export async function getOctaviusRestore(config: AppConfig, jobId = ''): Promise<OctaviusRestoreState | null> {
  try {
    const res = await fetch(`${config.apiBase}/admin/octavius/restore?job_id=${encodeURIComponent(jobId)}`, { headers: authHeaders(config) })
    return res.ok ? await res.json() : null
  } catch { return null }
}

export async function restoreOctavius(config: AppConfig, fileId: string): Promise<OctaviusRestoreState> {
  const jobId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
    byte => byte.toString(16).padStart(2, '0')).join('')
  try {
    const res = await fetch(`${config.apiBase}/admin/octavius/restore`, {
      method: 'POST', headers: { ...authHeaders(config), 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_id: fileId, job_id: jobId }),
    })
    // A gateway error can hide a job that did start, so only a refusal counts as one.
    if (res.status >= 500) return { phase: 'unknown', job_id: jobId }
    if (!res.ok) return { phase: 'failed', job_id: jobId, error: `HTTP ${res.status}` }
    const body = await res.json()
    return body.ok || body.job_id ? body : { phase: 'failed', job_id: jobId, error: body.error }
  } catch {
    // A lost response can mean the host worker has already stopped Igor.
    // Read durable status; never automatically POST again.
    return { phase: 'unknown', job_id: jobId }
  }
}


/* ── Skyfall ───────────────────────────────────────────────────────────────
 *
 * Projects are the owner's own launch targets. Two things about this client are
 * load-bearing:
 *
 * 1. **Header values never arrive here.** The server sends the header NAMES
 *    mapped to a mask; the values stay behind it. Saving a form rendered from
 *    that data sends the mask straight back, which the server reads as "leave
 *    this one alone" — so the owner does not have to retype every secret to
 *    change a description.
 *
 * 2. **`fire` is what the countdown calls at zero, and nothing else calls it.**
 *    Aborting is not an API call at all: it is this app never making one. That
 *    is the strongest form the abort can take — there is no request in flight to
 *    race, and a crashed renderer fails toward "did not fire".
 */

export interface SkyfallProject {
  id: string
  name: string
  description: string
  url: string
  method: string
  body: string
  /** Header NAMES → a mask. Values live on the server only. */
  headers: Record<string, string>
  has_body: boolean
  countdown_seconds: number
  created_at: string
  updated_at: string
  last_fired_at: string
  last_result: string
}

/** What the countdown screen needs. No body, no headers — the request is
 *  assembled server-side at zero, so this app never holds the secret and cannot
 *  turn an armed countdown into a different request than the one armed. */
export interface SkyfallArm {
  project_id: string
  name: string
  description: string
  method: string
  url: string
  countdown_seconds: number
  armed_at: string
}

export interface SkyfallResult {
  /** Did a request leave? Separate from `ok` on purpose: "went out and came back
   *  500" and "never left" are different events and must not render alike. */
  fired: boolean
  ok: boolean
  status: number
  body: string
  truncated: boolean
  error: string
  started_at: string
  finished_at: string
}

export async function listSkyfallProjects(config: AppConfig): Promise<SkyfallProject[]> {
  try {
    const res = await fetch(`${config.apiBase}/protocols/skyfall/projects`, {
      headers: authHeaders(config),
    })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

export async function saveSkyfallProject(
  config: AppConfig,
  project: Partial<SkyfallProject>,
): Promise<{ ok: boolean; project?: SkyfallProject; error?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/protocols/skyfall/projects`, {
      method: 'PUT',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(project),
    })
    const body = await res.json().catch(() => ({}))
    // The server validates and answers in words the pane can show as-is —
    // re-wording it here would put a second, drifting copy of the rules in the UI.
    if (!res.ok) return { ok: false, error: body?.detail || `HTTP ${res.status}` }
    return { ok: true, project: body }
  } catch {
    return { ok: false, error: 'Could not reach the server.' }
  }
}

export async function deleteSkyfallProject(config: AppConfig, id: string): Promise<boolean> {
  try {
    const res = await fetch(`${config.apiBase}/protocols/skyfall/projects/${id}`, {
      method: 'DELETE',
      headers: authHeaders(config),
    })
    return res.ok
  } catch {
    return false
  }
}

/** Get the countdown payload for a project picked from the list. Sends nothing. */
export async function armSkyfall(config: AppConfig, id: string): Promise<SkyfallArm | null> {
  try {
    const res = await fetch(`${config.apiBase}/protocols/skyfall/arm/${id}`, {
      method: 'POST',
      headers: authHeaders(config),
    })
    if (!res.ok) return null
    return res.json()
  } catch {
    return null
  }
}

/** The clock reached zero. This is the only caller. */
export async function fireSkyfall(config: AppConfig, id: string): Promise<SkyfallResult> {
  try {
    const res = await fetch(`${config.apiBase}/protocols/skyfall/fire`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ project_id: id }),
    })
    const body = await res.json().catch(() => ({}))
    if (res.status >= 500) throw new Error('unknown outcome')
    if (!res.ok) {
      // A 409 means nothing was sent — a deleted or unusable project. Say that,
      // rather than letting the screen imply a launch that never happened.
      return {
        fired: false, ok: false, status: 0, body: '', truncated: false,
        error: body?.detail || `HTTP ${res.status}`, started_at: '', finished_at: '',
      }
    }
    return body
  } catch {
    // The request may or may not have left this machine. `fired: true` is the
    // honest answer — the screen must not tell the owner nothing happened when
    // it cannot know that.
    return {
      fired: true, ok: false, status: 0, body: '', truncated: false,
      error: 'Lost contact with the server mid-launch — whether the request went '
        + 'out is unknown. Check the target before firing again.',
      started_at: '', finished_at: '',
    }
  }
}

/** Record that the owner stopped the clock. Best-effort: the abort already
 *  happened by NOT firing, and this call only writes it down. */
export async function abortSkyfall(
  config: AppConfig, id: string, remaining: number,
): Promise<void> {
  try {
    await fetch(`${config.apiBase}/protocols/skyfall/abort`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ project_id: id, remaining_seconds: remaining }),
    })
  } catch {
    /* nothing was sent either way */
  }
}

/** Engage containment with the owner's authorization passphrase (the same secret
 *  House Party uses). A 409 means the server refused to seal — the protocol is
 *  NOT active, so the caller must not render it as such. */
export async function engageLockdown(
  config: AppConfig,
  passphrase: string,
): Promise<{ ok: boolean; error?: string; report?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/agents/lockdown`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ engaged: true, passphrase }),
    })
    if (res.status === 403) return { ok: false, error: 'Authorization denied — incorrect passphrase.' }
    if (res.status === 409) {
      const body = await res.json().catch(() => ({}))
      return { ok: false, error: body.detail || 'Containment failed — the host was NOT sealed.' }
    }
    if (!res.ok) return { ok: false, error: `Engage failed (HTTP ${res.status}).` }
    const body = await res.json()
    return { ok: !!body.engaged, report: body.report }
  } catch {
    return { ok: false, error: "Couldn't reach the backend to engage." }
  }
}

/** Engage the House Party Protocol with the owner's authorization passphrase.
 *  The passphrase is validated server-side (never stored in chat). Returns
 *  {ok:false, error} on a wrong passphrase (403) or a network failure. */
export async function engageHouseParty(
  config: AppConfig,
  passphrase: string,
  objective = '',
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/agents/house-party`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      // `platform` gates the engage: the backend refuses any surface that is
      // not the deck, and a client that does not name itself counts as not the
      // deck. This is the path that must always carry it.
      body: JSON.stringify({ engaged: true, passphrase, objective: objective.slice(0, 300), platform: desktopClientContext().platform }),
    })
    if (res.status === 403) return { ok: false, error: 'Authorization denied — incorrect passphrase.' }
    if (res.status === 409) {
      const detail = await res.json().catch(() => null)
      return { ok: false, error: detail?.detail ?? 'The protocol is available on the desktop app only.' }
    }
    if (!res.ok) return { ok: false, error: `Engage failed (HTTP ${res.status}).` }
    return { ok: !!(await res.json()).engaged }
  } catch {
    return { ok: false, error: "Couldn't reach the backend to engage." }
  }
}

/* ── Per-agent source-of-truth memory files ───────────────────────────────── */

export interface SourceAgentInfo {
  agent_id: string
  name: string
  domain: string
  source: string | null   // the /memories/*.md file this agent reads+writes
  default: string | null
}

export interface MemorySources {
  authority?: string
  assignable?: boolean
  files: string[]          // editable /memories/*.md files to choose from
  agents: SourceAgentInfo[]
}

export async function getMemorySources(config: AppConfig): Promise<MemorySources> {
  try {
    const res = await fetch(`${config.apiBase}/memory/sources`, { headers: authHeaders(config) })
    if (!res.ok) return { files: [], agents: [] }
    return res.json()
  } catch {
    return { files: [], agents: [] }
  }
}

/** Assign (or clear, with null) an agent's source-of-truth file. */
export async function setMemorySource(
  config: AppConfig,
  agentId: string,
  path: string | null,
): Promise<{ agent_id: string; source: string | null }> {
  const res = await fetch(`${config.apiBase}/memory/sources`, {
    method: 'PUT',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ agent_id: agentId, path }),
  })
  if (!res.ok) throw new Error(`Assign failed (${res.status})`)
  return res.json()
}

/* ── Backend configuration (Settings → Configuration) ─────────────────────── */

export interface ConfigFieldInfo {
  key: string
  label: string
  // Mirrors FieldType in app/config_schema.py. 'float' was missing here while
  // the backend has always declared it, so a float field typed as text and
  // ConfigTab's step handling had no type it could match.
  type: 'text' | 'password' | 'bool' | 'int' | 'float' | 'select' | 'url'
  secret: boolean
  requires_restart: boolean
  help: string
  placeholder: string
  options: string[]
  is_set: boolean
  value?: string | number | boolean | null   // present for non-secret fields
  pending_restart?: boolean
  overridden?: boolean
  nullable?: boolean
  env_key?: string
  hint?: string                       // masked hint for secret fields
}

export interface ConfigGroupInfo {
  id: string
  label: string
  blurb: string
  fields: ConfigFieldInfo[]
}

export interface ConfigSaveResult {
  revision?: number
  applied_live: string[]
  restart_required: string[]
  rejected: string[]
}

export interface ConfigSnapshot {
  groups: ConfigGroupInfo[]
  revision: number
  instance_id: string
  restart_required: string[]
  restart: { available: boolean; detail: string; state: string }
  setting_count: number
}
export interface ConfigPolicy { id: string; label: string; revision: number; value: Record<string, unknown>; schema: Record<string, unknown> }

async function configResponse(res: Response): Promise<any> {
  const data = await res.json()
  if (!res.ok) throw new Error(data.detail || `Configuration request failed (${res.status})`)
  return data
}
export async function getConfigSnapshot(config: AppConfig): Promise<ConfigSnapshot> {
  return configResponse(await fetch(`${config.apiBase}/config`, { headers: authHeaders(config), cache: 'no-store' }))
}
export async function getConfigPolicies(config: AppConfig): Promise<ConfigPolicy[]> {
  return (await configResponse(await fetch(`${config.apiBase}/config/policies`, { headers: authHeaders(config) }))).policies
}
export async function saveConfigPolicy(config: AppConfig, policy: ConfigPolicy, value: Record<string, unknown>): Promise<ConfigPolicy[]> {
  return (await configResponse(await fetch(`${config.apiBase}/config/policies/${policy.id}`, {
    method: 'PUT', headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ expected_revision: policy.revision, value }),
  }))).policies
}
export async function restartBackend(config: AppConfig, revision: number, requestId: string): Promise<{ accepted: boolean; status: string; instance_id: string }> {
  return configResponse(await fetch(`${config.apiBase}/config/restart`, {
    method: 'POST', headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ expected_revision: revision, request_id: requestId }),
  }))
}
export async function waitForBackend(config: AppConfig, previousInstance: string, timeout = 90000): Promise<string> {
  const end = Date.now() + timeout
  while (Date.now() < end) {
    try {
      const response = await fetch(`${config.apiBase}/health/ready`, { cache: 'no-store', signal: AbortSignal.timeout(2500) })
      const value = await response.json()
      if (response.ok && value.status === 'ready' && value.instance_id && value.instance_id !== previousInstance) return value.instance_id
    } catch { /* only readiness is polled; restart requests are never retried here */ }
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
  throw new Error('Restart could not be confirmed. If the address or API key changed, update the client connection settings.')
}

export async function getConfig(config: AppConfig): Promise<ConfigGroupInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/config`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return (await res.json()).groups ?? []
  } catch {
    return []
  }
}

/** Persist only the changed keys. Secrets left untouched must NOT be sent;
 *  sending an empty credential disables it; reset removes the override. */
export async function saveConfig(
  config: AppConfig,
  values: Record<string, string | number | boolean | null>,
  expectedRevision: number,
  requestId: string,
  reset: string[] = [],
): Promise<ConfigSaveResult> {
  const res = await fetch(`${config.apiBase}/config`, {
    method: 'PUT',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ values, expected_revision: expectedRevision, request_id: requestId, reset }),
  })
  return configResponse(res)
}

/* ── Per-agent model routing ──────────────────────────────────────────────── */

export interface AgentModelInfo {
  agent_id: string
  name: string
  domain: string
  override: string | null
  telegram_override: string | null
  default_main: string
  default_background: string
}

export interface PersonalitySettings {
  instructions: string
  tone: 'default' | 'familiar' | 'professional'
  humor: 'default' | 'off' | 'dry' | 'playful'
  directness: 'default' | 'gentle' | 'direct'
  response_length: 'default' | 'brief' | 'detailed'
}

export interface AgentPersonalityInfo {
  agent_id: string
  name: string
  domain: string
  settings: PersonalitySettings
}

async function personalityRequest(config: AppConfig, body?: { agent_id: string; settings: PersonalitySettings }): Promise<AgentPersonalityInfo[]> {
  const res = await fetch(`${config.apiBase}/agents/personalities`, {
    method: body ? 'POST' : 'GET',
    headers: authHeaders(config, body ? { 'Content-Type': 'application/json' } : {}),
    ...(body ? { body: JSON.stringify(body) } : {}),
  })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json()
}

export function fetchAgentPersonalities(config: AppConfig): Promise<AgentPersonalityInfo[]> {
  return personalityRequest(config)
}

export function saveAgentPersonality(config: AppConfig, agentId: string, settings: PersonalitySettings): Promise<AgentPersonalityInfo[]> {
  return personalityRequest(config, { agent_id: agentId, settings })
}

export async function fetchAgentModels(config: AppConfig): Promise<AgentModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents/models`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/** Pin an agent to a model ref; null clears the pin (profile policy again). */
export async function pinAgentModel(
  config: AppConfig,
  agentId: string,
  model: string | null,
): Promise<AgentModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents/models`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ agent_id: agentId, model }),
    })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/* ── Voices — per-agent TTS voice + ElevenLabs tuning (Settings → Voices) ── */

/** ElevenLabs' per-voice tuning knobs. Any key omitted/undefined means "leave
 *  that voice's own dashboard default alone" — never send a zeroed default in
 *  its place, on either side of this API. */
export interface VoiceSettings {
  stability?: number
  similarity_boost?: number
  style?: number
  speed?: number
  use_speaker_boost?: boolean
}

export interface VoiceAgentInfo {
  agent_id: string
  name: string
  domain: string
  /** The profile's own default (or the engine default if the profile has none). */
  default_voice: string
  /** The owner's pin, or null if this agent still uses the profile default. */
  voice_id: string | null
  /** What will actually speak right now — voice_id if set, else default_voice. */
  effective_voice: string
  voice_settings: VoiceSettings | null
  languages?: Record<'tr' | 'en', {
    voice_id: string | null
    effective_voice: string
    voice_settings: VoiceSettings | null
    effective_voice_settings: VoiceSettings | null
  }>
}

export type VoiceAgentPatch = { language?: 'tr' | 'en'; voice_id?: string | null } & {
  [K in keyof VoiceSettings]?: VoiceSettings[K] | null
}

/** One voice from GET /voice/voices — spans every configured engine. */
export interface VoiceOption {
  id: string // full "provider:model:voice" ref
  name: string
  provider: 'azure' | 'openai' | 'elevenlabs' | string
  model: string
  locale: string
  gender: string
  display: string
}

export async function fetchVoiceAgents(config: AppConfig): Promise<VoiceAgentInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/voice/agents`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return (await res.json()).agents ?? []
  } catch { return [] }
}

export async function fetchVoiceOptions(config: AppConfig): Promise<VoiceOption[]> {
  try {
    const res = await fetch(`${config.apiBase}/voice/voices`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return (await res.json()).voices ?? []
  } catch { return [] }
}

/**
 * Save an agent's voice pin and/or tuning. Pass `null` for `voiceId` to clear
 * the pin back to the profile default; pass `null` for a tuning value to clear
 * that ONE knob back to ElevenLabs' own default (undefined leaves it as is —
 * only send the keys that actually changed).
 */
export async function saveVoiceAgent(
  config: AppConfig, agentId: string,
  patch: VoiceAgentPatch,
): Promise<VoiceAgentInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/voice/agents/${agentId}`, {
      method: 'PUT',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify(patch),
    })
    if (!res.ok) throw new Error('Voice settings could not be saved')
    return (await res.json()).agents ?? []
  } catch { throw new Error('Voice settings could not be saved') }
}

/** Reset only the selected language, or the shared fallback if omitted. */
export async function clearVoiceAgent(config: AppConfig, agentId: string, language?: 'tr' | 'en'): Promise<VoiceAgentInfo[]> {
  return saveVoiceAgent(config, agentId, language ? { language } : {})
}

/** Pin an agent to a Telegram-specific model; null clears (falls back to desktop model). */
export async function pinTelegramModel(
  config: AppConfig,
  agentId: string,
  model: string | null,
): Promise<AgentModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents/telegram-models`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ agent_id: agentId, model }),
    })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/* ── Legion worker model routing ──────────────────────────────────────────── */

export interface LegionModelInfo {
  worker_id: string
  when_to_use: string
  effort: string
  /** Human-readable description of the effort rule used when nothing is pinned. */
  derived_from: string
  override: string | null
  /** LEGION_MODEL_OVERRIDE from the deployment env — outranks every pin. */
  deployment_pin: string | null
}

export async function fetchLegionModels(config: AppConfig): Promise<LegionModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents/legion-models`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/** Pin a legionnaire to a model ref; null clears it (back to effort policy). */
export async function pinLegionModel(
  config: AppConfig,
  workerId: string,
  model: string | null,
): Promise<LegionModelInfo[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents/legion-models`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ worker_id: workerId, model }),
    })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}

/* ── Online external peers (the Forge link) ───────────────────────────────── */

/** One external peer agent currently connected over WS /agents/ws/<id> — i.e.
 *  an agent whose real engine is a standalone backend (the Forge, for Optimus).
 *  An agent absent from this list is answering from its in-process profile. */
export interface OnlineAgent {
  agent_id: string
  agent_name: string
  domain: string
  status: string
  last_seen: string | null
  capabilities: string[]
}

/** The list of external peers the backend currently sees as online. Feeds the
 *  FORGE LINK status indicator; a fetch failure is treated as "none online". */
export async function fetchOnlineAgents(config: AppConfig): Promise<OnlineAgent[]> {
  try {
    const res = await fetch(`${config.apiBase}/agents`, { headers: authHeaders(config) })
    if (!res.ok) return []
    return res.json()
  } catch {
    return []
  }
}


/** Irreversible operations a peer is waiting on the owner for.

    The guaranteed path. A chat job's card also arrives inline on its own
    stream, but a dispatched background job has no stream, and a window that was
    closed when the ask was raised never saw one either. */
export async function fetchPendingAsks(config: AppConfig): Promise<PendingAsk[]> {
  const res = await fetch(`${config.apiBase}/agents/asks`, { headers: authHeaders(config) })
  if (!res.ok) return []
  return res.json()
}

/** Send the owner's decision down to the peer.

    A 404 means the ask is gone — expired, already answered, or its agent
    disconnected. That is not a retry condition: the peer runs its own timeout
    and has already denied locally, so the operation did not happen either way. */
export async function answerAsk(
  config: AppConfig,
  askId: string,
  approved: boolean,
  remember = false,
  note = '',
): Promise<boolean> {
  const res = await fetch(`${config.apiBase}/agents/asks/${encodeURIComponent(askId)}`, {
    method: 'POST',
    headers: { ...authHeaders(config), 'Content-Type': 'application/json' },
    body: JSON.stringify({ approved, remember, note }),
  })
  return res.ok
}

/* ── Persistent reminders ─────────────────────────────────────────────────────
 * Standing reminders the owner configures in Settings ▸ Reminders. Igor asks
 * them on a schedule and keeps asking until answered; these endpoints are the
 * definitions, not the runs (see app/models/reminder_definition.py).
 */

export interface ReminderOption { label: string; value: string }
export interface ReminderDefinition {
  id: string
  agent: string
  text: string
  at: string
  days: string
  options: ReminderOption[]
  every_minutes: number
  max_asks: number
  /** Postpones the question instead of answering it; empty means no such button. */
  snooze_label?: string
  snooze_minutes?: number
  enabled: boolean
  version?: number
  updated_at?: string
}
export interface ReminderCycleInfo {
  reminder_id: string; day: string; status: string
  answer: string; via: string; asks: number; closed_at: string
}

export async function getReminders(config: AppConfig): Promise<ReminderDefinition[]> {
  const res = await fetch(`${config.apiBase}/reminders/definitions`, { headers: authHeaders(config) })
  if (!res.ok) return []
  return (await res.json()).definitions ?? []
}

export async function saveReminder(
  config: AppConfig,
  def: ReminderDefinition,
): Promise<{ status: string; detail?: string }> {
  const { id, version, updated_at: _updated, ...body } = def
  const res = await fetch(`${config.apiBase}/reminders/definitions/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ ...body, expected_version: version }),
  })
  if (!res.ok) return { status: 'error', detail: `HTTP ${res.status}` }
  return { status: 'ok' }
}

export async function deleteReminder(config: AppConfig, id: string): Promise<void> {
  await fetch(`${config.apiBase}/reminders/definitions/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
}

/** Recently closed cycles — what was actually taken or missed. */
export async function getReminderHistory(
  config: AppConfig, limit = 30,
): Promise<ReminderCycleInfo[]> {
  const res = await fetch(`${config.apiBase}/reminders/history?limit=${limit}`, {
    headers: authHeaders(config),
  })
  if (!res.ok) return []
  return (await res.json()).history ?? []
}

export async function reconnectConnection(config: AppConfig, server: string): Promise<void> {
  const res = await fetch(`${config.apiBase}/mcp/servers/${encodeURIComponent(server)}/reconnect`, {
    method: 'POST', headers: authHeaders(config),
  })
  if (!res.ok) throw new Error(`Reconnect failed (${res.status})`)
}

/** Native durable worker controls. These never target the parent reply/run. */
export interface WorkerExecution {
  last_sequence?: number
  result?: string | { report?: string; reason?: string } | null
  id?: string
  execution_id: string
  agent?: string
  role?: string
  owner_agent?: string
  label?: string
  status?: string
  execution_type?: 'legion' | 'forge'
  source?: 'legion' | 'forge'
  session_id?: number
  room_session_id?: number
  ticket?: number
  running_s?: number
  task?: string
  worker?: string
  model?: string
  backend?: 'legion' | 'forge'
  agent_id?: string
  can_interrupt?: boolean
  can_message?: boolean
  callsign?: string | null
}

export async function fetchWorkerExecutions(config: AppConfig, sessionId?: number): Promise<WorkerExecution[]> {
  const query = sessionId == null ? '' : `?session_id=${sessionId}`
  const res = await fetch(`${config.apiBase}/legion/executions${query}`, { headers: authHeaders(config) })
  if (!res.ok) throw new Error(`Worker history unavailable (${res.status})`)
  const data = await res.json()
  const rows: WorkerExecution[] = Array.isArray(data) ? data : data.executions ?? []
  return rows.map(row => ({ ...row, execution_id: row.execution_id || row.id || '' })).filter(row => row.execution_id)
}

export async function interruptWorker(config: AppConfig, executionId: string): Promise<Record<string, unknown>> {
  const res = await fetch(`${config.apiBase}/legion/executions/${encodeURIComponent(executionId)}/interrupt`, {
    method: 'POST', headers: authHeaders(config),
  })
  if (!res.ok) throw new Error(`Task stop was not confirmed (${res.status})`)
  return res.json()
}

export async function messageWorker(config: AppConfig, executionId: string, text: string, messageId: string): Promise<Record<string, unknown>> {
  const res = await fetch(`${config.apiBase}/legion/executions/${encodeURIComponent(executionId)}/messages`, {
    method: 'POST', headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ text, message_id: messageId }),
  })
  if (!res.ok) throw new Error(`Task input was not confirmed (${res.status})`)
  return res.json()
}

export async function* attachWorkerExecution(
  config: AppConfig, executionId: string, signal: AbortSignal, after = 0,
): AsyncGenerator<Record<string, unknown>> {
  yield* workerFrames(config, `/legion/executions/${encodeURIComponent(executionId)}/attach?after=${after}`, signal)
}

export async function* attachSessionWorkers(config: AppConfig, sessionId: number, signal: AbortSignal, after = 0, onActivity?: () => void) {
  yield* workerFrames(config, `/legion/sessions/${sessionId}/attach?after=${after}`, signal, onActivity)
}

async function* workerFrames(config: AppConfig, path: string, signal: AbortSignal, onActivity?: () => void): AsyncGenerator<Record<string, unknown>> {
  const res = await fetch(`${config.apiBase}${path}`, {
    headers: authHeaders(config), signal,
  })
  const { decodeWorkerFrames } = await import('./workerTransport')
  yield* decodeWorkerFrames(res, signal, onActivity)
}

export interface WorkerSessionSnapshot {
  session_id: number
  sequence: number
  omitted: number
  cards: { parent_step_id: string; parent_message_id?: string | null; run: import('./types').SubagentRun }[]
}

export async function snapshotSessionWorkers(config: AppConfig, sessionId: number, signal: AbortSignal): Promise<WorkerSessionSnapshot> {
  const res = await fetch(`${config.apiBase}/legion/sessions/${sessionId}/snapshot`, { headers: authHeaders(config), signal })
  const { WorkerTransportError, readWorkerJson } = await import('./workerTransport')
  const body = await readWorkerJson(res, signal) as WorkerSessionSnapshot
  if (!body || body.session_id !== sessionId || !Number.isSafeInteger(body.sequence) || body.sequence < 0 || !Array.isArray(body.cards) || body.cards.length > 64
    || body.cards.some(card => !card || !/^[a-f0-9]{32}$/.test(card.parent_step_id) || !card.run
      || !/^[a-f0-9]{32}$/.test(card.run.executionId || card.run.id)
      || typeof card.run.agent !== 'string' || typeof card.run.label !== 'string' || !Array.isArray(card.run.steps)
      || !Number.isSafeInteger(card.run.lastSequence) || (card.run.lastSequence ?? -1) < 0)) {
    throw new WorkerTransportError('Worker recovery returned an invalid snapshot', false)
  }
  return body
}

export async function inspectWorkerExecution(config: AppConfig, executionId: string): Promise<WorkerExecution> {
  const res = await fetch(`${config.apiBase}/legion/executions/${encodeURIComponent(executionId)}`, { headers: authHeaders(config) })
  if (!res.ok) throw new Error(`Worker status unavailable (${res.status})`)
  return res.json()
}
