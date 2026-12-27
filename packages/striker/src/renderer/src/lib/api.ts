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

/** Thrown by {@link attachStream} when the backend does not know the request_id:
 *  the turn already finished and aged out of the replay grace window, or it never
 *  started at all. Either way there is nothing to tail — reload the session. */
export class AttachGone extends Error {
  constructor() { super('attach: no such turn') ; this.name = 'AttachGone' }
}

export interface StreamOpts {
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
  /** The turn's id, chosen HERE rather than read off the first `start` event.
   *  Re-attach, cancel and steer are all keyed on it, so minting it client-side
   *  is what makes the turn recoverable from the instant Send is pressed —
   *  including in a brand-new chat that has no session_id yet. */
  /** The project a BRAND-NEW chat is being started in. Only read on the turn
   *  that creates the session — a chat's project is fixed at birth, and the
   *  backend ignores this field on an existing session. */
  projectId?: number | null
  requestId?: string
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
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({
      message,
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
      client_context: { ...desktopClientContext(), ...(opts.voice ? { voice: true } : {}) },
    }),
    signal,
  })

  if (!res.ok) {
    const text = await res.text().catch(() => `HTTP ${res.status}`)
    throw new Error(text)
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

/** Re-attach to a detached, still-running (or just-finished) turn: replays the
 *  buffered events then tails the live stream, exactly like streamChat's output.
 *  Used when returning to a session whose turn kept running server-side. */
export async function* attachStream(
  config: AppConfig,
  requestId: string,
  signal: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const res = await fetch(`${config.apiBase}/chat/attach/${requestId}`, {
    headers: authHeaders(config),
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

/** Detached turns the backend is currently running (optionally one session). */
export async function fetchActiveRuns(config: AppConfig, sessionId?: number): Promise<ActiveRun[]> {
  try {
    const q = sessionId != null ? `?session_id=${sessionId}` : ''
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
    headers: authHeaders(config),
  })
  if (!res.ok) return []
  return res.json()
}

export async function fetchSessions(
  config: AppConfig,
  limit = 500
): Promise<Session[]> {
  const res = await fetch(`${config.apiBase}/sessions?agent_id=${config.agentId}&limit=${limit}`, {
    headers: authHeaders(config),
  })
  if (!res.ok) return []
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

/** Download a produced file (fetch with auth header, then save as a blob). */
export async function downloadFile(config: AppConfig, url: string, filename: string): Promise<void> {
  const res = await fetch(`${config.apiBase}${url}`, {
    headers: authHeaders(config),
  })
  if (!res.ok) throw new Error(`Download failed: HTTP ${res.status}`)
  const blob = await res.blob()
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

export interface AutomationInfo {
  id: number
  n8n_workflow_id: string | null
  name: string
  kind: 'schedule' | 'web_watch' | 'rss_watch' | 'webhook' | string
  intent: string
  active: boolean
  created_at: string | null
  expires_at: string | null
  last_fired_at: string | null
  summary: string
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

export async function toggleAutomation(config: AppConfig, id: number, active: boolean): Promise<void> {
  await fetch(`${config.apiBase}/automations/${id}/toggle`, {
    method: 'POST',
    headers: authHeaders(config, { 'Content-Type': 'application/json' }),
    body: JSON.stringify({ active }),
  })
}

export async function deleteAutomation(config: AppConfig, id: number): Promise<void> {
  await fetch(`${config.apiBase}/automations/${id}`, {
    method: 'DELETE',
    headers: authHeaders(config),
  })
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

/** Engage the House Party Protocol with the owner's authorization passphrase.
 *  The passphrase is validated server-side (never stored in chat). Returns
 *  {ok:false, error} on a wrong passphrase (403) or a network failure. */
export async function engageHouseParty(
  config: AppConfig,
  passphrase: string,
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetch(`${config.apiBase}/agents/house-party`, {
      method: 'POST',
      headers: authHeaders(config, { 'Content-Type': 'application/json' }),
      // `platform` gates the engage: the backend refuses any surface that is
      // not the deck, and a client that does not name itself counts as not the
      // deck. This is the path that must always carry it.
      body: JSON.stringify({ engaged: true, passphrase, platform: desktopClientContext().platform }),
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
