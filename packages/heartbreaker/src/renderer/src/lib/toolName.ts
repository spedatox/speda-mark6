// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Human labels for tool calls in the step trace.
 *
 * The backend sends `display_name` on every tool event (app/core/tool_labels.py),
 * so `toolLabel` prefers it. `formatToolName` is the fallback for messages
 * stored before that field existed: it strips the registry's
 * `mcp_<server>_<slug>_<10-hex-hash>` framing (and Forge's
 * `mcp__<server>__<tool>`) and phrases the rest verb-first, e.g.
 * `mcp_google_tasks_tasks_list_lists_0a2cf2f17a` -> `List task lists`.
 * `humanizeToolName` is a literal port of the Python `humanize_tool_name`;
 * keep the two (and ToolStatus.kt in SPEDA Go) in step.
 */

const VERBS = new Set([
  'add', 'archive', 'cancel', 'check', 'clear', 'click', 'close', 'copy', 'create',
  'delete', 'download', 'draft', 'edit', 'execute', 'fetch', 'fill', 'find', 'forward',
  'generate', 'get', 'hover', 'insert', 'label', 'list', 'lookup', 'mark', 'move',
  'navigate', 'open', 'patch', 'post', 'press', 'query', 'read', 'remove', 'rename',
  'reply', 'resolve', 'respond', 'run', 'scan', 'schedule', 'search', 'select', 'send',
  'set', 'share', 'start', 'stop', 'submit', 'summarize', 'take', 'trash', 'type',
  'update', 'upload', 'watch', 'write',
])
const COLLECTION_VERBS = new Set(['list', 'search', 'find', 'query', 'clear', 'scan'])
const PREPOSITIONS = new Set(['to', 'from', 'for', 'in', 'on', 'by', 'with', 'into', 'of'])

function words(raw: string): string[] {
  const out: string[] = []
  for (const w of raw.trim().replace(/([a-z0-9])([A-Z])/g, '$1_$2').split(/[_\-\s.]+/)) {
    if (!w) continue
    const lw = w.toLowerCase()
    if (out.length === 0 || out[out.length - 1] !== lw) out.push(lw)
  }
  return out
}

function singular(w: string): string {
  return w.length > 3 && w.endsWith('s') && !w.endsWith('ss') ? w.slice(0, -1) : w
}

function phrase(ws: string[]): string {
  if (ws.length === 0) return ''
  let p = ws
  if (ws.length >= 2 && !VERBS.has(ws[0]) && VERBS.has(ws[1])) {
    const [domain, verb, ...rest] = ws
    if (rest.length === 0) p = [verb, COLLECTION_VERBS.has(verb) ? domain : singular(domain)]
    else if (PREPOSITIONS.has(rest[0])) p = [verb, ...rest]
    else if (rest.length === 1 && rest[0].endsWith('ed')) p = [verb, rest[0], domain]
    else p = [verb, singular(domain), ...rest]
  }
  const text = p.join(' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** `tasks_list_lists` -> `List task lists`. Port of humanize_tool_name. */
export function humanizeToolName(raw: string): string {
  return phrase(words(raw)) || raw.trim()
}

/** Best-effort label from the wire identity alone (no `display_name`). */
export function formatToolName(raw: string): string {
  const trimmed = raw.trim()
  if (!trimmed) return ''
  if (trimmed.startsWith('mcp__')) {
    // Forge framing: mcp__<server>__<tool> — the server boundary is explicit.
    const tool = trimmed.slice(5).split('__').slice(1).join('_')
    return humanizeToolName(tool || trimmed.slice(5))
  }
  if (!trimmed.startsWith('mcp_')) return humanizeToolName(trimmed)
  // Registry framing: mcp_<server>_<slug>_<hash>. Server names contain
  // underscores, so the boundary is a guess: the slug usually repeats the
  // server's last word (google_tasks + tasks_list) or its first word
  // (brave_search + brave_web_search) — start there if so.
  const parts = trimmed.slice(4).replace(/_[0-9a-f]{10}$/i, '').split('_').filter(Boolean)
  const lower = parts.map(w => w.toLowerCase())
  let start = lower.findIndex((w, i) => i > 0 && w === lower[i - 1])
  if (start < 0) start = lower.indexOf(lower[0], 1)
  return humanizeToolName((start > 0 ? parts.slice(start) : parts).join('_'))
}

/** The label a person sees for a tool call. */
export function toolLabel(tool: { name: string; display_name?: string }): string {
  return tool.display_name?.trim() || formatToolName(tool.name)
}
