// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { Fragment, useState, useEffect, useRef, useCallback, useMemo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import rehypeKatex from 'rehype-katex'
import type { ChatMessage, FileMeta, ToolBadge, SubagentRun } from '../lib/types'
import { stepState } from '../lib/types'
import { TurnError } from './TurnError'
import { useChatContext } from '../store/chat'
import { useSettings } from '../store/settings'
import { downloadFile } from '../lib/api'
import CodeBlock from './CodeBlock'
import { SubagentPanel } from './SubagentPanel'
import SubagentDetailView from './SubagentDetailView'
import WidgetFrame from './WidgetFrame'
import ChartBlock from './ChartBlock'
import CalendarBlock from './CalendarBlock'
import MapBlock from './MapBlock'
import ErrorBoundary from './ErrorBoundary'
import { Spinner } from './VoiceActivity'
import { BoardChatBlock } from './VoicePanelBody'
import { MarkdownImage, MarkdownImageLink } from './ResearchImage'
import { BOARD_KINDS, type PanelKind } from '../lib/voicePanels'

const RENDERABLE_LANGS = new Set(['html', 'svg'])

/* ── Icons ─────────────────────────────────────────────────────────────────── */
function IconCopy()      { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg> }
function IconCheck()     { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg> }
function IconThumbUp()   { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3z"/><path d="M7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg> }
function IconThumbDown() { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3z"/><path d="M17 2h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg> }
function IconRefresh()   { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg> }
function IconSpeaker()   { return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"/></svg> }
function IconEdit()      { return <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/><path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/></svg> }
function IconTrash()     { return <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg> }

/* ── Working status ──────────────────────────────────────────────────────── */

// Map raw tool names → present-progressive natural-language status.
const TOOL_STATUS: Record<string, string> = {
  read_skill:             'Reviewing capabilities',
  generate_document:      'Preparing the document',
  document_studio:        'Opening the document studio',
  system_info:            'Checking system status',
  text_to_speech:         'Generating audio',
  device_call:            'Calling you',
  call_rules:             'Updating your call rules',
  device_notifications:   "Reading your phone's notifications",
  device_notification_reply: 'Asking you to approve a reply',
  speech_to_text:         'Transcribing audio',
  send_push_notification: 'Sending a notification',
  web_search:             'Searching the web',
  WebSearch:              'Searching the web',
  web_fetch:              'Reading the page',
  WebFetch:               'Reading the page',
  Task:                   'Deploying the Legion',
  legion_status:          'Checking on the Legion',
  // Forge (Optimus) execution + codebase-graph tools.
  run_command:            'Running a command',
  read_file:              'Reading a file',
  write_file:             'Writing a file',
  edit_file:              'Editing a file',
  graph_query:            'Searching the codebase graph',
  graph_path:             'Tracing the codebase graph',
  graph_overview:         'Mapping the codebase graph',
}

// Tool names that count as "web search" for the disclosure label
const SEARCH_TOOL_PATTERNS = [
  'tavily', 'exa', 'brave', 'search', 'fetch', 'web',
]
function isSearchTool(name: string): boolean {
  const n = name.toLowerCase()
  return SEARCH_TOOL_PATTERNS.some(p => n.includes(p))
}

/* ── Tool disclosure — "Searched the web ▸" collapsible ─────────────────── */
/* Per-tool detail: friendly name + what it did (input) + what came back (result). */
function ToolDetail({ tool }: { tool: ToolBadge }) {
  const name = tool.name.replace(/_/g, ' ').replace(/-/g, ' ')

  // Pull the most meaningful fields out of the tool input.
  const inputRows: [string, string][] = []
  if (tool.input && typeof tool.input === 'object') {
    for (const [k, v] of Object.entries(tool.input as Record<string, unknown>)) {
      if (v == null || v === '') continue
      const val = typeof v === 'string' ? v : JSON.stringify(v)
      inputRows.push([k, val.length > 400 ? val.slice(0, 400) + '…' : val])
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: '0.4rem',
        fontFamily: "var(--font-mono)", fontSize: '0.68rem',
        letterSpacing: '0.06em',
        color: isSearchTool(tool.name) ? 'var(--hb-cyan-bright)' : 'var(--hb-text-dim)',
      }}>
        <span style={{ color: 'var(--hb-cyan-dim)' }}>▸</span>{name}
      </div>
      {inputRows.length > 0 && (
        <div style={{ paddingLeft: '0.9rem', display: 'flex', flexDirection: 'column', gap: '1px' }}>
          {inputRows.map(([k, v]) => (
            <div key={k} style={{
              fontFamily: "var(--font-mono)", fontSize: '0.63rem',
              color: 'var(--hb-icon)', lineHeight: 1.45, whiteSpace: 'pre-wrap', wordBreak: 'break-word',
            }}>
              <span style={{ color: 'var(--hb-icon-dim)' }}>{k}:</span> {v}
            </div>
          ))}
        </div>
      )}
      {tool.result && (
        <details style={{ paddingLeft: '0.9rem' }}>
          <summary style={{
            cursor: 'pointer', fontFamily: "var(--font-mono)",
            fontSize: '0.6rem', letterSpacing: '0.08em', color: 'var(--hb-icon-dim)',
            textTransform: 'uppercase',
          }}>result</summary>
          <pre style={{
            margin: '0.2rem 0 0', fontFamily: "var(--font-mono)",
            fontSize: '0.62rem', color: 'var(--hb-icon-bright)', lineHeight: 1.5,
            whiteSpace: 'pre-wrap', wordBreak: 'break-word', maxHeight: 180, overflow: 'auto',
          }}>{tool.result}</pre>
        </details>
      )}
    </div>
  )
}

/* ── Live tool feed — visible per-tool activity, with diffs & command output ─ */

// Keep the last two path segments so long paths stay readable without noise.
function shortPath(p: string): string {
  const parts = p.split(/[/\\]/).filter(Boolean)
  return parts.length <= 2 ? p : '…/' + parts.slice(-2).join('/')
}

/**
 * One-line "what it did", Claude-Code style: a verb + a target.
 *
 * `running` picks the present tense, because voice mode's activity window shows
 * a step WHILE it happens and "Searched" under a spinner reads as already-done.
 * `_t` is accepted and unused: Heartbreaker's copy takes its verbs from the
 * locale dictionary, and matching the signature is what lets VoiceActivity be
 * the same file in both clients rather than a fork per brand.
 */
export function toolSummary(
  tool: ToolBadge, _t?: unknown, running = false,
): { verb: string; target?: string } {
  const inp = (tool.input && typeof tool.input === 'object')
    ? tool.input as Record<string, unknown> : {}
  const str = (k: string) => (typeof inp[k] === 'string' ? inp[k] as string : undefined)
  const path = str('path')
  switch (tool.name) {
    case 'edit_file':   return { verb: running ? 'Editing' : 'Edited', target: path && shortPath(path) }
    case 'write_file':  return { verb: running ? 'Writing' : 'Wrote', target: path && shortPath(path) }
    case 'read_file':   return { verb: running ? 'Reading' : 'Read', target: path && shortPath(path) }
    case 'run_command': return { verb: running ? 'Running' : 'Ran', target: str('command') }
    case 'system_ops': {
      const action = str('action')
      if (action === 'read_file')  return { verb: running ? 'Reading' : 'Read', target: path && shortPath(path) }
      if (action === 'write_file') return { verb: running ? 'Writing' : 'Wrote', target: path && shortPath(path) }
      return { verb: running ? 'Running' : 'Ran', target: str('command') }   // exec (default)
    }
    case 'graph_query':    return { verb: running ? 'Searching graph' : 'Searched graph', target: str('question') }
    case 'graph_path':     return { verb: 'Traced the codebase graph' }
    case 'graph_overview': return { verb: 'Mapped the codebase graph' }
    default:
      if (isSearchTool(tool.name)) return { verb: running ? 'Searching' : 'Searched', target: str('query') || str('question') }
      return { verb: tool.name.replace(/_/g, ' ').replace(/-/g, ' ') }
  }
}

/** A short right-aligned "what came back", taken from the real result text. */
export function resultSummary(tool: ToolBadge): string | null {
  if (!tool.result) return null
  const first = tool.result.split('\n').find(l => l.trim()) ?? ''
  const t = first.trim()
  if (!t) return null
  return t.length > 38 ? t.slice(0, 38) + '…' : t
}

// Red/green line diff. edit_file passes old→new; write_file passes new only.
function DiffBlock({ removed, added }: { removed?: string; added?: string }) {
  const rows: { sign: '+' | '-'; text: string }[] = []
  if (removed != null) for (const l of removed.split('\n')) rows.push({ sign: '-', text: l })
  if (added != null)   for (const l of added.split('\n'))   rows.push({ sign: '+', text: l })
  if (!rows.length) return null
  return (
    <div style={{
      fontFamily: 'var(--font-mono)', fontSize: '0.63rem', lineHeight: 1.55,
      borderRadius: '0.4rem', overflow: 'hidden', maxHeight: 340, overflowY: 'auto',
      border: '1px solid rgba(var(--hb-accent-rgb),0.14)',
    }}>
      {rows.map((r, i) => (
        <div key={i} style={{
          display: 'flex', gap: '0.5rem', padding: '0 0.5rem',
          whiteSpace: 'pre-wrap', wordBreak: 'break-word',
          background: r.sign === '+' ? 'rgba(74,222,128,0.09)' : 'rgba(248,113,113,0.09)',
          color:      r.sign === '+' ? 'rgba(134,239,172,0.95)' : 'rgba(252,165,165,0.92)',
        }}>
          <span style={{ opacity: 0.55, userSelect: 'none' }}>{r.sign}</span>
          <span style={{ flex: 1 }}>{r.text || ' '}</span>
        </div>
      ))}
    </div>
  )
}

// Command + its output (exit code / stdout live in the result string).
function CommandBlock({ command, result }: { command?: string; result?: string }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.3rem' }}>
      {command && (
        <div style={{
          fontFamily: 'var(--font-mono)', fontSize: '0.64rem', color: 'var(--hb-cyan-bright)',
          whiteSpace: 'pre-wrap', wordBreak: 'break-word',
        }}>
          <span style={{ color: 'var(--hb-icon-dim)' }}>$ </span>{command}
        </div>
      )}
      {result && (
        <pre style={{
          margin: 0, fontFamily: 'var(--font-mono)', fontSize: '0.62rem',
          color: 'var(--hb-icon-bright)', lineHeight: 1.5, whiteSpace: 'pre-wrap',
          wordBreak: 'break-word', maxHeight: 260, overflow: 'auto',
        }}>{result}</pre>
      )}
    </div>
  )
}

// One row in the feed: always-visible summary; click to expand diff/output/detail.
function ToolRow({ tool, live }: { tool: ToolBadge; live: boolean }) {
  const [open, setOpen] = useState(false)
  const { verb, target } = toolSummary(tool)
  const inp = (tool.input && typeof tool.input === 'object')
    ? tool.input as Record<string, unknown> : {}
  const action = typeof inp.action === 'string' ? inp.action : undefined
  const isEdit  = tool.name === 'edit_file'
  const isWrite = tool.name === 'write_file' || (tool.name === 'system_ops' && action === 'write_file')
  const isCmd   = tool.name === 'run_command'
    || (tool.name === 'system_ops' && action !== 'read_file' && action !== 'write_file')
  const hasDetail = isEdit || isWrite || isCmd || !!tool.result || Object.keys(inp).length > 0
  const state = stepState(tool, live)

  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      <button
        onClick={() => hasDetail && setOpen(v => !v)}
        style={{
          display: 'flex', alignItems: 'center', gap: '0.5rem', width: '100%',
          background: 'transparent', border: 'none', padding: '0.22rem 0',
          cursor: hasDetail ? 'pointer' : 'default', textAlign: 'left',
          fontFamily: 'var(--font-mono)', fontSize: '0.7rem', color: 'var(--hb-text-dim)',
        }}
      >
        {state === 'running'
          ? <Spinner />
          : <span style={{
              width: 6, height: 6, borderRadius: '50%', flexShrink: 0,
              background: state === 'failed' ? 'var(--hb-red)'
                : state === 'unconfirmed' ? 'var(--hb-text-faint)' : 'var(--hb-cyan-dim)',
            }} />}
        <span style={{ color: 'var(--hb-icon-bright)', flexShrink: 0 }}>{verb}</span>
        {target && (
          <span style={{
            color: 'var(--hb-text-dim)', overflow: 'hidden', textOverflow: 'ellipsis',
            whiteSpace: 'nowrap', flex: 1, minWidth: 0,
          }}>{target}</span>
        )}
        {hasDetail && (
          <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
            style={{
              flexShrink: 0, opacity: 0.5, marginLeft: target ? 0 : 'auto',
              transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 0.15s',
            }}>
            <polyline points="6 9 12 15 18 9"/>
          </svg>
        )}
      </button>
      {open && hasDetail && (
        <div style={{ padding: '0.35rem 0 0.55rem 1rem', animation: 'fadeIn 0.15s ease' }}>
          {isEdit ? (
            <DiffBlock
              removed={typeof inp.old_string === 'string' ? inp.old_string : undefined}
              added={typeof inp.new_string === 'string' ? inp.new_string : undefined}
            />
          ) : isWrite ? (
            <DiffBlock added={typeof inp.content === 'string' ? inp.content : undefined} />
          ) : isCmd ? (
            <CommandBlock
              command={typeof inp.command === 'string' ? inp.command : undefined}
              result={tool.result}
            />
          ) : (
            <ToolDetail tool={tool} />
          )}
        </div>
      )}
    </div>
  )
}

function ToolFeed({ tools, streaming }: { tools: ToolBadge[]; streaming: boolean }) {
  if (!tools.length) return null
  return (
    <div style={{
      marginBottom: '0.7rem', padding: '0.45rem 0.75rem',
      borderLeft: '2px solid rgba(var(--hb-accent-rgb),0.28)',
      background: 'rgba(6,14,20,0.4)', borderRadius: '0 0.4rem 0.4rem 0',
      display: 'flex', flexDirection: 'column', gap: '0.05rem',
      animation: 'fadeSlideIn 0.15s ease',
    }}>
      {tools.map((t, i) => (
        <ToolRow key={t.id} tool={t} live={streaming && i === tools.length - 1} />
      ))}
    </div>
  )
}

/* ── Segment builder — interleave tools into the text at the point they fired ─
 * A message stores flat text + a tool list stamped with afterChars (how many
 * characters had streamed when each tool fired). This turns that back into an
 * ordered sequence of {text} / {tools} segments so the renderer can show tool
 * activity AT the point it happened — "as they speak and execute" — instead of
 * always stacking every tool before the text. `revealedLen` clips to how far
 * the typewriter has revealed, so tools unlock progressively during a live
 * stream exactly in step with the text reaching them. Tools sharing the exact
 * same afterChars (parallel calls, or several fired back-to-back with no text
 * between) group into one feed block instead of one each. */
type Segment = { kind: 'text'; text: string } | { kind: 'tools'; tools: ToolBadge[] }

function buildSegments(fullText: string, tools: ToolBadge[], revealedLen: number): Segment[] {
  const visible = tools
    .filter(t => (t.afterChars ?? 0) <= revealedLen)
    .slice()
    .sort((a, b) => (a.afterChars ?? 0) - (b.afterChars ?? 0))

  const segments: Segment[] = []
  let cursor = 0
  let i = 0
  while (i < visible.length) {
    const pos = Math.min(visible[i].afterChars ?? 0, revealedLen)
    if (pos > cursor) {
      segments.push({ kind: 'text', text: fullText.slice(cursor, pos) })
      cursor = pos
    }
    const group: ToolBadge[] = []
    while (i < visible.length && Math.min(visible[i].afterChars ?? 0, revealedLen) === pos) {
      group.push(visible[i])
      i++
    }
    segments.push({ kind: 'tools', tools: group })
  }
  if (cursor < revealedLen) {
    segments.push({ kind: 'text', text: fullText.slice(cursor, revealedLen) })
  }
  return segments
}

function statusLabel(toolName: string): string {
  return TOOL_STATUS[toolName] ?? `Using ${toolName.replace(/_/g, ' ')}`
}

// Waiting lines, escalating with how long the turn has been silent. Bands run
// in order, one per THINKING_BAND_MS, and the last band repeats forever so an
// endless wait parks on the loop phase instead of running off the end.
// Heartbreaker keeps the same ladder in its i18n dictionary (t.message
// .thinkingPhases); Striker has no i18n surface, so it lives inline here.
const THINKING_PHASES: string[][] = [
  // 0-5s — nothing unusual yet
  ['Thinking…', 'Processing…', 'Compiling the logic…', 'Just connecting the dots…'],
  // 5-10s — noticing the pause
  ['Still thinking…', 'Warming up the processors…', 'Hold tight, turning the gears…', 'Awkward silence, am I right?'],
  // 10-15s — mild panic
  ['HMMMMMMMMMMMMMMMMM…', 'Okay, I am now embarrassing myself…', 'Did someone trip over the server cable?', 'Calculating… wait, I forgot to carry the one.'],
  // 15-20s — fourth wall
  ["Bro it's not that deep…", 'A lot of variables at play here, clearly.', "I'd offer you a coffee, but I lack physical form.", "I promise I'm usually faster than this."],
  // 20-25s — existential
  ['Something may or may not be wrong…', 'Sending a search party for my missing data packets.', 'Are we still here? Just checking.', "Either I'm about to give you the greatest answer ever, or I've completely crashed.", "If I don't respond in 10 seconds, avenge me."],
  // 25s+ — the infinite loop
  ['Elevator music playing softly in the background…', 'Honestly, I forgot what we were talking about.', 'Have you considered just googling it at this point?', '404: Motivation not found. Retrying…'],
]

const THINKING_BAND_MS = 10000
const THINKING_LINE_MS = 4000

// Pick a line from `pool` that isn't the one already on screen — a re-roll that
// lands on the same string reads as a frozen UI, which is the exact opposite of
// what these lines are for.
function rollLine(pool: string[], previous: string): string {
  if (pool.length <= 1) return pool[0] ?? previous
  const others = pool.filter(line => line !== previous)
  return others[Math.floor(Math.random() * others.length)]
}

// Mounted only while a turn is actually in flight, so mount time is the start
// of the wait.
function useWaitingLine(phases: string[][]): string {
  const startedAt = useRef(Date.now())
  const [line, setLine] = useState(() => rollLine(phases[0], ''))

  useEffect(() => {
    const id = setInterval(() => {
      const band = Math.min(
        phases.length - 1,
        Math.floor((Date.now() - startedAt.current) / THINKING_BAND_MS),
      )
      setLine(previous => rollLine(phases[band], previous))
    }, THINKING_LINE_MS)
    return () => clearInterval(id)
  }, [phases])

  return line
}

function WorkingStatus({ tools, status }: { tools: { id: string; name: string }[]; status?: string }) {
  const lastTool = tools.length ? tools[tools.length - 1].name : null
  const waiting = useWaitingLine(THINKING_PHASES)

  // Real status only when an active tool is executing or reconnecting.
  // Generic thinking ('Thinking') and watchdog stall notices ("no tokens yet")
  // stay on the escalating waiting line so the humorous lines continue uninterrupted.
  const isGenericOrStall = !status ||
    status === 'Thinking' ||
    status.includes('token')
  const real = lastTool ? statusLabel(lastTool) : (!isGenericOrStall ? status : null)
  const label = real ? `${real}…` : waiting

  return (
    <div style={{ display: 'flex', alignItems: 'center', padding: '0.15rem 0' }}>
      <span
        key={label}
        className="thinking-shimmer"
        style={{
          fontSize: '0.875rem', fontStyle: 'italic', fontWeight: 450,
          // Both animations, composed: naming only fadeIn here used to shadow
          // the shimmer sweep the class defines, so the light never moved.
          animation: 'fadeIn 0.35s ease, textShimmer 1.6s linear infinite',
        }}
      >
        {label}
      </span>
    </div>
  )
}

/**
 * Collapsible reasoning display — the DeepSeek/Claude-style thinking panel.
 * Auto-expands the instant reasoning starts streaming, auto-collapses to a
 * "Thought for Ns" pill the instant it's done (a real visible answer, a tool
 * call, or the turn finishing); a click always overrides whichever the live
 * state would otherwise pick. Works identically for a live stream and for a
 * reloaded message — reload just arrives with `streaming: false` and no `ms`.
 */
function ThinkingPanel({
  text, redacted, done, streaming, ms,
}: { text: string; redacted: boolean; done: boolean; streaming: boolean; ms?: number }) {
  const live = streaming && !done
  const [expanded, setExpanded] = useState(live)
  const prevLive = useRef(live)
  useEffect(() => {
    if (live !== prevLive.current) {
      setExpanded(live)
      prevLive.current = live
    }
  }, [live])

  const bodyRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (live && bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight
  }, [text, live])

  const waiting = useWaitingLine(THINKING_PHASES)
  const label = ms != null
    ? `Thought for ${Math.round(ms / 1000)}s`
    : live ? waiting : 'Show reasoning'

  if (!text && !redacted) return null

  return (
    <div style={{ margin: '0 0 0.65rem' }}>
      <button
        type="button"
        onClick={() => setExpanded(v => !v)}
        style={{
          display: 'flex', alignItems: 'center', gap: '0.5rem', background: 'none',
          border: 'none', padding: '0.15rem 0', cursor: 'pointer', font: 'inherit',
        }}
      >
        <span key={live ? label : 'done'} className={live ? 'thinking-shimmer' : undefined} style={{
          fontSize: '0.875rem', fontStyle: 'italic', fontWeight: 450,
          color: live ? undefined : 'var(--hb-text-faint)',
          animation: live ? 'fadeIn 0.35s ease, textShimmer 1.6s linear infinite' : undefined,
        }}>
          {label}
        </span>
        <span style={{
          fontSize: '0.7rem', opacity: 0.55, color: 'var(--hb-text-faint)',
          transform: expanded ? 'rotate(90deg)' : 'none', transition: 'transform 0.15s ease',
        }}>▸</span>
      </button>
      {expanded && (
        <div
          ref={bodyRef}
          style={{
            marginTop: '0.3rem', marginLeft: '1.75rem', padding: '0.1rem 0 0.1rem 0.65rem',
            borderLeft: '2px solid var(--hb-text-faint)', fontSize: '0.85rem', lineHeight: 1.55,
            color: 'var(--hb-text-faint)', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere',
            maxHeight: live ? '14em' : 'none', overflowY: live ? 'auto' : 'visible',
          }}
        >
          {text}
          {redacted && (
            <div style={{ marginTop: text ? '0.5rem' : 0, fontStyle: 'italic', opacity: 0.85 }}>
              Part of the reasoning was withheld for safety.
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function StreamingCursor() {
  return (
    <span
      style={{
        display: 'inline-block',
        width: '3px',
        height: '1.05em',
        marginLeft: '3px',
        verticalAlign: 'text-bottom',
        // bright white core over a cold cyan base + a slow light sweep
        background:
          'linear-gradient(180deg, #ffffff 0%, var(--hb-cyan-bright) 45%, rgba(150,225,245,0.9) 75%, rgba(var(--hb-cyan-bright-rgb),0.85) 100%)',
        backgroundSize: '100% 220%',
        boxShadow: '0 0 6px 1px rgba(190,235,250,0.55), 0 0 14px 2px rgba(var(--hb-cyan-bright-rgb),0.3)',
        animation: 'caretBreathe 1.15s ease-in-out infinite, caretSheen 2.4s linear infinite',
      }}
    />
  )
}

function ActionBtn({
  title, onClick, color, children,
}: { title: string; onClick: () => void; color?: string; children: React.ReactNode }) {
  const [hover, setHover] = useState(false)
  return (
    <button
      title={title}
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        width: 28, height: 28, display: 'flex', alignItems: 'center', justifyContent: 'center',
        borderRadius: '0.375rem', border: 'none',
        background: hover ? 'var(--bg-hover)' : 'transparent',
        color: color ?? (hover ? 'var(--text-primary)' : 'var(--text-muted)'),
        cursor: 'pointer', transition: 'background 0.1s, color 0.1s',
      }}
    >
      {children}
    </button>
  )
}

/**
 * Stark-style heading: "MAIN_SUB" → <span main> + <span sub>.
 * If no underscore, renders children as-is.
 * Only splits when children is a plain string (e.g. "MAY 2026_REPORT");
 * headings with nested bold/links pass through unchanged.
 */
function StarkHeading({
  tag: Tag,
  children,
}: {
  tag: 'h1' | 'h2' | 'h3' | 'h4'
  children?: React.ReactNode
}) {
  if (typeof children === 'string') {
    const idx = children.indexOf('_')
    if (idx > -1) {
      return (
        <Tag>
          <span className="hb-h-main">{children.slice(0, idx)}</span>
          <span className="hb-h-sub">_{children.slice(idx + 1)}</span>
        </Tag>
      )
    }
  }
  return <Tag>{children}</Tag>
}

/**
 * Detect a "Sources:" paragraph so it can get the source-chip styling.
 * Returns true only when the paragraph literally starts with "Sources" — this
 * avoids hijacking every paragraph that merely begins with bold text.
 */
function isSourcesParagraph(children: React.ReactNode): boolean {
  const arr = Array.isArray(children) ? children : [children]
  const first = arr[0]
  // First child is the <strong>Sources:</strong> element
  if (first && typeof first === 'object' && 'props' in first) {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const inner = (first as any).props?.children
    const text = typeof inner === 'string' ? inner : ''
    return /^sources\b/i.test(text.trim())
  }
  return false
}

// Plugin arrays and config are hoisted to module scope so their identity is
// stable across renders — recreating them inline makes react-markdown rebuild
// its remark/rehype processor on every render, defeating its internal reuse.
const REMARK_PLUGINS = [remarkGfm, remarkMath]
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const REHYPE_PLUGINS: any = [[rehypeKatex, { throwOnError: false, errorColor: '#f87171' }]]

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const mdComponents: any = {
  img: MarkdownImage, a: MarkdownImageLink,
  h1({ children }: { children?: React.ReactNode }) { return <StarkHeading tag="h1">{children}</StarkHeading> },
  h2({ children }: { children?: React.ReactNode }) { return <StarkHeading tag="h2">{children}</StarkHeading> },
  h3({ children }: { children?: React.ReactNode }) { return <StarkHeading tag="h3">{children}</StarkHeading> },
  h4({ children }: { children?: React.ReactNode }) { return <StarkHeading tag="h4">{children}</StarkHeading> },
  p({ children }: { children?: React.ReactNode }) {
    if (isSourcesParagraph(children)) {
      return <p className="hb-sources">{children}</p>
    }
    return <p>{children}</p>
  },
  code({ inline, className, children }: { inline?: boolean; className?: string; children?: React.ReactNode }) {
    const lang = /language-(\w+)/.exec(className || '')?.[1] ?? ''
    const code = String(children).replace(/\n$/, '')
    if (!inline && (lang || code.includes('\n'))) {
      // Rich blocks run third-party renderers (MapLibre/WebGL, charting) on
      // model-authored input — each one is a place a throw can escape and, with
      // no boundary, blank the entire window. Isolate them individually so a bad
      // block degrades to a chip instead of killing the conversation.
      if (lang === 'chart') {
        return <ErrorBoundary label="CHART"><ChartBlock>{code}</ChartBlock></ErrorBoundary>
      }
      if (lang === 'calendar') {
        return <ErrorBoundary label="CALENDAR"><CalendarBlock>{code}</CalendarBlock></ErrorBoundary>
      }
      if (lang === 'map') {
        return <ErrorBoundary label="MAP"><MapBlock>{code}</MapBlock></ErrorBoundary>
      }
      // The presentation kinds. They exist for voice mode's board, but an agent
      // can write one in an ordinary reply and before this they fell through to
      // the code block — a dossier arriving as raw text with colons in it.
      if (lang === 'table' || BOARD_KINDS.has(lang as PanelKind)) {
        return (
          <ErrorBoundary label={lang.toUpperCase()}>
            <BoardChatBlock kind={lang as PanelKind} source={code} />
          </ErrorBoundary>
        )
      }
      if (RENDERABLE_LANGS.has(lang)) {
        return <WidgetFrame language={lang}>{code}</WidgetFrame>
      }
      return <CodeBlock language={lang}>{code}</CodeBlock>
    }
    return (
      <code style={{
        background: 'rgba(var(--hb-accent-rgb),0.1)',
        border: '1px solid rgba(var(--hb-accent-rgb),0.18)',
        padding: '0.05em 0.4em', fontSize: '0.83em',
        color: 'var(--hb-cyan-bright)',
      }}>
        {children}
      </code>
    )
  },
}

/* ── Typewriter helpers ──────────────────────────────────────────────────── */

/**
 * Ensure every ``` fence starts on its own line.
 * Models sometimes emit "...sentence.```html" with no preceding newline,
 * which ReactMarkdown ignores (fences must be at the start of a line).
 */
function normalizeCodeFences(text: string): string {
  return text.replace(/([^\n])```/g, '$1\n```')
}

/**
 * Prepare math for KaTeX without breaking currency or code.
 * Operates only on non-code segments (code fences / inline code are preserved):
 *   1. Escape a lone `$` directly before a digit — that's currency ($5, $10.5),
 *      not math. Critical for a financial assistant.
 *   2. Normalise alternate delimiters: \[ \] → $$ $$ (display), \( \) → $ $ (inline),
 *      so math renders regardless of which style the model emits.
 */
function prepareMath(text: string): string {
  // Split keeps code regions at odd indices (``` blocks and `inline` code)
  const parts = text.split(/(```[\s\S]*?```|`[^`]*`)/g)
  return parts
    .map((seg, i) => {
      if (i % 2 === 1) return seg // code — leave untouched
      return seg
        .replace(/(?<![$\\])\$(?=\d)/g, '\\$')                 // currency first
        .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `$$${m}$$`)  // \[ \] → $$ $$
        .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => `$${m}$`)    // \( \) → $ $
    })
    .join('')
}

/**
 * Close any unclosed markdown fences so ReactMarkdown doesn't produce broken
 * output when we're only showing a partial string during streaming.
 */
function sanitizePartialMarkdown(text: string): string {
  // Close unclosed triple-backtick code fences
  const fences = (text.match(/```/g) ?? []).length
  if (fences % 2 !== 0) {
    const open = text.lastIndexOf('```')
    if (/^```[ \t]*image(?:[ \t|]|\r?\n|$)/i.test(text.slice(open))) return text.slice(0, open)
    text += '\n```'
  }
  // Close unclosed single inline-backtick (exclude what's inside fences)
  const stripped = text.replace(/```[\s\S]*?```/g, '')
  const ticks = (stripped.match(/(?<!`)`(?!`)/g) ?? []).length
  if (ticks % 2 !== 0) text += '`'
  return text
}

/** One interleaved text segment (see buildSegments). Its own component so the
 *  markdown parse — the single most expensive thing here — is memoized PER
 *  SEGMENT: a settled earlier segment's `text` prop stays value-equal across
 *  renders and skips re-parsing, while only the live tail segment re-parses as
 *  the typewriter advances. Applies the same partial-markdown-safe pipeline
 *  each individual segment gets (sanitize → normalize fences → math) that the
 *  whole message used to get once, since a tool can in principle fire mid-fence. */
export function TextSegment({ text }: { text: string }) {
  const visible = useMemo(
    () => prepareMath(normalizeCodeFences(sanitizePartialMarkdown(text))),
    [text],
  )
  return useMemo(
    () => (
      <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} components={mdComponents}>
        {visible}
      </ReactMarkdown>
    ),
    [visible],
  )
}

/* ── Lightbox — full-screen image viewer (click an attachment to open) ───── */
function Lightbox({ src, onClose }: { src: string; onClose: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed', inset: 0, zIndex: 1000,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'rgba(2,6,10,0.85)', backdropFilter: 'blur(8px)',
        WebkitBackdropFilter: 'blur(8px)', cursor: 'zoom-out',
        animation: 'fadeIn 0.15s ease',
      }}
    >
      <img src={src} alt="attachment"
        style={{ maxWidth: '92vw', maxHeight: '92vh', objectFit: 'contain',
                 border: '1px solid rgba(var(--hb-cyan-bright-rgb),0.3)', boxShadow: '0 12px 60px rgba(0,0,0,0.6)' }} />
      <button onClick={onClose} title="Close (Esc)" style={{
        position: 'fixed', top: 18, right: 18, width: 34, height: 34,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'rgba(8,20,28,0.7)', border: '1px solid rgba(var(--hb-cyan-bright-rgb),0.3)',
        color: '#cdeefa', cursor: 'pointer',
      }}>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
          <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
        </svg>
      </button>
    </div>
  )
}

/* ── File card — glassmorphism download card for produced files ──────────── */
function fmtBytes(b: number): string {
  if (b < 1024) return `${b} B`
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(0)} KB`
  return `${(b / 1024 / 1024).toFixed(1)} MB`
}

function FileCard({ file }: { file: FileMeta }) {
  const { state } = useChatContext()
  const [hover, setHover] = useState(false)
  const [busy, setBusy] = useState(false)

  const onDownload = async () => {
    if (!state.config || busy) return
    setBusy(true)
    try { await downloadFile(state.config, file.url, file.name) }
    catch { /* swallow — user can retry */ }
    finally { setBusy(false) }
  }

  return (
    <div
      className="hb-holo"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        position: 'relative',
        display: 'flex', alignItems: 'center', gap: '0.75rem',
        padding: '0.7rem 0.8rem',
        maxWidth: 420,
        borderColor: hover ? 'var(--hb-edge-bright)' : 'var(--hb-edge)',
        boxShadow: hover ? 'var(--hb-holo-shadow-active)' : undefined,
        transition: 'border-color 0.15s, box-shadow 0.15s',
      }}
    >
      {/* doc glyph in a tinted square */}
      <div className="hb-glass-xs" style={{
        width: 38, height: 38, flexShrink: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'rgba(var(--hb-accent-rgb),0.14)', border: '1px solid rgba(var(--hb-accent-rgb),0.28)',
        color: 'var(--hb-cyan-bright)',
      }}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
          <polyline points="14 2 14 8 20 8"/>
        </svg>
      </div>

      {/* title + meta */}
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{
          fontFamily: 'var(--font-read)', fontSize: '0.88rem', fontWeight: 600,
          color: 'var(--text-primary)',
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>{file.title}</div>
        <div style={{
          fontFamily: "var(--font-mono)", fontSize: '0.62rem',
          letterSpacing: '0.06em', color: 'var(--text-muted)', marginTop: '2px',
        }}>{file.kind} · {fmtBytes(file.size)}</div>
      </div>

      {/* download button — amber action chip, like the reference tags */}
      <button
        onClick={onDownload}
        title="Download"
        className="hb-glass-xs"
        style={{
          flexShrink: 0, display: 'flex', alignItems: 'center', gap: '0.4rem',
          padding: '0.4rem 0.7rem',
          border: '1px solid rgba(242,183,92,0.45)',
          background: busy ? 'rgba(217,156,68,0.1)' : 'rgba(217,156,68,0.16)',
          backdropFilter: 'var(--hb-holo-blur)',
          WebkitBackdropFilter: 'var(--hb-holo-blur)',
          color: '#f6d9a8', cursor: busy ? 'default' : 'pointer',
          fontFamily: "'Rajdhani',sans-serif", fontSize: '0.72rem', fontWeight: 700,
          letterSpacing: '0.1em', textTransform: 'uppercase',
          boxShadow: 'inset 0 1px 0 0 rgba(255,225,180,0.3)',
          transition: 'background 0.15s',
        }}
      >
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/>
          <polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>
        </svg>
        {busy ? '…' : 'Download'}
      </button>
    </div>
  )
}

/* ── Upload chip — a non-downloadable marker for a file the user attached ─── */
function UploadChip({ name, size }: { name: string; size: number }) {
  return (
    <div className="hb-glass-xs" style={{
      display: 'flex', alignItems: 'center', gap: '0.45rem',
      padding: '0.4rem 0.6rem 0.4rem 0.5rem',
      border: '1px solid rgba(var(--hb-accent-rgb),0.28)',
      background: 'rgba(var(--hb-accent-rgb),0.08)',
      maxWidth: 240,
    }}>
      <span style={{ color: 'var(--hb-cyan-bright)', flexShrink: 0, display: 'flex' }}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
          <polyline points="14 2 14 8 20 8"/>
        </svg>
      </span>
      <div style={{ minWidth: 0 }}>
        <div style={{
          fontFamily: "'SamsungOne','Inter',sans-serif", fontSize: '0.75rem',
          color: 'var(--hb-text)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
        }}>{name}</div>
        {size > 0 && (
          <div style={{
            fontFamily: "var(--font-mono)", fontSize: '0.6rem',
            color: 'var(--hb-icon-dim)', marginTop: '1px',
          }}>{fmtBytes(size)}</div>
        )}
      </div>
    </div>
  )
}

/* ── Props ───────────────────────────────────────────────────────────────── */
interface Props {
  message: ChatMessage
  onDelete?: () => void
  onRegenerate?: () => void
  onEditAndResend?: (newContent: string) => void
}

/* ── Component ───────────────────────────────────────────────────────────── */
export default function Message({ message, onDelete, onRegenerate, onEditAndResend }: Props) {
  const { settings } = useSettings()
  const [selectedSubagent, setSelectedSubagent] = useState<SubagentRun | null>(null)
  const [hovered, setHovered] = useState(false)
  const [copied, setCopied] = useState(false)
  const [thumbUp, setThumbUp] = useState(false)
  const [thumbDown, setThumbDown] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  const [editing, setEditing] = useState(false)
  const [editValue, setEditValue] = useState(message.content)
  const [lightbox, setLightbox] = useState<string | null>(null)

  // ── Typewriter reveal (rAF, adaptive catch-up) ───────────────────────────
  // A requestAnimationFrame loop reveals characters with exponential easing:
  // the further behind the buffer, the faster it types — so it always catches
  // up smoothly with the model and finishes gracefully when the stream ends,
  // instead of stuttering on a fixed interval or hard-snapping at the end.
  const targetRef = useRef(message.content)
  targetRef.current = message.content

  // Skip the typewriter when a code block is present — slicing mid-fence yields
  // malformed markdown, and WidgetFrame owns the visual reveal for those.
  const hasCodeBlock = message.content.includes('```')

  const revealedRef = useRef<number>(
    message.isStreaming && !hasCodeBlock ? 0 : message.content.length
  )
  const rafRef = useRef<number | null>(null)
  const lastTsRef = useRef<number>(0)
  const [displayLen, setDisplayLen] = useState<number>(revealedRef.current)

  const tick = useCallback((ts: number) => {
    const target = targetRef.current.length
    const dt = lastTsRef.current ? Math.min((ts - lastTsRef.current) / 1000, 0.05) : 0
    lastTsRef.current = ts

    const remaining = target - revealedRef.current
    if (remaining <= 0.5) {
      revealedRef.current = target
      setDisplayLen(target)
      rafRef.current = null
      lastTsRef.current = 0
      return
    }

    // chars/sec = max(floor, remaining × catch-up). Exponential-approach easing.
    const FLOOR = 45
    const CATCH_UP = 7
    const speed = Math.max(FLOOR, remaining * CATCH_UP)
    revealedRef.current = Math.min(target, revealedRef.current + speed * dt)

    setDisplayLen(Math.floor(revealedRef.current))
    rafRef.current = requestAnimationFrame(tick)
  }, [])

  useEffect(() => {
    if (hasCodeBlock) {
      // Reveal everything at once; WidgetFrame animates the block in.
      if (rafRef.current != null) { cancelAnimationFrame(rafRef.current); rafRef.current = null }
      revealedRef.current = targetRef.current.length
      setDisplayLen(targetRef.current.length)
      return
    }
    // Kick the loop if more content arrived and it isn't already running.
    if (rafRef.current == null && revealedRef.current < targetRef.current.length) {
      lastTsRef.current = 0
      rafRef.current = requestAnimationFrame(tick)
    }
  }, [message.content, hasCodeBlock, tick])

  useEffect(() => () => {
    if (rafRef.current != null) cancelAnimationFrame(rafRef.current)
  }, [])

  const fullLen = message.content.length
  const isRevealing = displayLen < fullLen

  // Debounce the markdown parse during streaming — the typewriter rAF fires at
  // 60fps but ReactMarkdown + remark/rehype only needs ~12fps to look smooth.
  // This cuts the #1 perf cost (full markdown re-parse on every frame).
  const [renderLen, setRenderLen] = useState(displayLen)
  const renderTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => {
    if (!isRevealing) {
      if (renderTimer.current) clearTimeout(renderTimer.current)
      setRenderLen(displayLen)
      return
    }
    if (renderTimer.current) return
    renderTimer.current = setTimeout(() => {
      renderTimer.current = null
      setRenderLen(revealedRef.current)
    }, 80)
  }, [displayLen, isRevealing])

  // How far the typewriter has revealed — same debounced cadence the markdown
  // parse always used, now also gating which tools have "unlocked" into the
  // segment list (buildSegments) so they interleave in step with the text
  // actually reaching them, live or on reload.
  const revealedLen = isRevealing ? renderLen : fullLen

  // Ordered text/tools segments — see buildSegments. Each text segment is its
  // own memoized TextSegment, so a settled earlier segment never re-parses;
  // only the live tail segment re-parses as the typewriter advances.
  const segments = useMemo(
    () => buildSegments(message.content, message.tools, revealedLen),
    [message.content, message.tools, revealedLen],
  )

  const copy = () => {
    navigator.clipboard.writeText(message.content).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    })
  }

  const readAloud = () => {
    if (speaking) {
      speechSynthesis.cancel()
      setSpeaking(false)
      return
    }
    const text = message.content.replace(/[#*`>]/g, '').trim()
    const utterance = new SpeechSynthesisUtterance(text)
    utterance.onend = () => setSpeaking(false)
    utterance.onerror = () => setSpeaking(false)
    speechSynthesis.speak(utterance)
    setSpeaking(true)
  }

  const saveEdit = () => {
    setEditing(false)
    if (editValue.trim() && editValue.trim() !== message.content) {
      onEditAndResend?.(editValue.trim())
    }
  }

  /* ── User message ─────────────────────────────────────────────────────── */
  if (message.role === 'user') {
    return (
      <div
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '1rem', animation: 'fadeSlideIn 0.2s ease' }}
      >
        <div style={{ maxWidth: '75%', minWidth: 0, display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: '0.375rem' }}>
          {editing ? (
            <div style={{ width: '100%', display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              <textarea
                autoFocus
                value={editValue}
                onChange={e => setEditValue(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); saveEdit() } if (e.key === 'Escape') { setEditing(false); setEditValue(message.content) } }}
                rows={3}
                className="hb-glass-xs"
                style={{
                  width: '100%', background: 'rgba(10, 22, 30, 0.55)',
                  boxShadow: 'inset 0 1px 2px rgba(0,0,0,0.35), inset 0 -1px 0 0 rgba(255,255,255,0.05)',
                  border: '1px solid var(--border-focus)',
                  padding: '0.625rem 1rem',
                  color: 'var(--text-primary)', fontSize: '0.9375rem',
                  lineHeight: 1.65, fontFamily: 'inherit', resize: 'none',
                  outline: 'none', userSelect: 'text',
                }}
              />
              <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
                <button
                  className="hb-btn"
                  onClick={() => { setEditing(false); setEditValue(message.content) }}
                  style={{ padding: '0.35rem 0.875rem', fontSize: '0.8rem' }}
                >
                  Cancel
                </button>
                <button
                  className="hb-btn hb-btn-tint"
                  onClick={saveEdit}
                  style={{
                    padding: '0.35rem 0.875rem', color: 'var(--hb-cyan-bright)',
                    fontSize: '0.8rem', fontWeight: 600,
                  }}
                >
                  Save & Send
                </button>
              </div>
            </div>
          ) : (
            <>
              {message.images && message.images.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', justifyContent: 'flex-end', marginBottom: message.content ? '0.4rem' : 0 }}>
                  {message.images.map((src, i) => (
                    <img
                      key={i} src={src} alt="attachment"
                      onClick={() => setLightbox(src)}
                      style={{ maxWidth: 220, maxHeight: 220, objectFit: 'cover', border: '1px solid var(--border)', display: 'block', cursor: 'zoom-in' }}
                    />
                  ))}
                </div>
              )}
              {message.uploads && message.uploads.length > 0 && (
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem', justifyContent: 'flex-end', marginBottom: message.content ? '0.4rem' : 0 }}>
                  {message.uploads.map((u, i) => (
                    <UploadChip key={i} name={u.name} size={u.size} />
                  ))}
                </div>
              )}
              {message.content && (
                <div className="hb-holo" style={{
                  padding: '0.6rem 0.95rem',
                  color: '#dfeef4', fontSize: '0.9375rem',
                  fontFamily: 'var(--font-read)',
                  lineHeight: 1.65, whiteSpace: 'pre-wrap', userSelect: 'text',
                  // Break long unbroken strings (URLs, tokens, JSON) so they wrap
                  // inside the bubble instead of stretching it past its max-width.
                  overflowWrap: 'anywhere', wordBreak: 'break-word', maxWidth: '100%',
                }}>
                  {message.content}
                </div>
              )}
              <div style={{ opacity: hovered ? 1 : 0, transition: 'opacity 0.15s', display: 'flex', alignItems: 'center', gap: '0.125rem' }}>
                {onEditAndResend && (
                  <ActionBtn title="Edit message" onClick={() => { setEditValue(message.content); setEditing(true) }}>
                    <IconEdit />
                  </ActionBtn>
                )}
                <ActionBtn title={copied ? 'Copied!' : 'Copy'} onClick={copy} color={copied ? 'var(--accent)' : undefined}>
                  {copied ? <IconCheck /> : <IconCopy />}
                </ActionBtn>
                {onDelete && (
                  <ActionBtn title="Delete" onClick={onDelete}>
                    <span style={{ color: 'inherit' }}><IconTrash /></span>
                  </ActionBtn>
                )}
              </div>
            </>
          )}
        </div>
        {lightbox && <Lightbox src={lightbox} onClose={() => setLightbox(null)} />}
      </div>
    )
  }

  /* ── Assistant message ────────────────────────────────────────────────── */
  return (
    <div
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      style={{ display: 'flex', marginBottom: '1.5rem', alignItems: 'flex-start', animation: 'fadeSlideIn 0.2s ease' }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        {/* The model's reasoning, if this turn (or provider) produced any —
            live while streaming, recovered from persisted history on reload.
            Always above the answer: reasoning precedes what it led to. */}
        {settings.showThinking && (message.thinking || message.thinkingRedacted) && (
          <ThinkingPanel
            text={message.thinking ?? ''}
            redacted={!!message.thinkingRedacted}
            done={!!message.thinkingDone}
            streaming={!!message.isStreaming}
            ms={message.thinkingMs}
          />
        )}
        {/* Text and tool activity INTERLEAVED in the order they actually
            happened (see buildSegments) — a tool fired mid-answer shows up
            between the sentences around it, not stacked above the whole
            response. The cursor rides on the last segment only if it's text;
            a still-running tool's own spinner covers the "something's
            happening" signal otherwise. (If the turn errored, a banner sits
            BENEATH all of this — the streamed text and tools stay on screen.) */}
        {message.content || message.tools.length > 0 ? (
          <div className="prose" style={{ userSelect: 'text', overflowWrap: 'anywhere', wordBreak: 'break-word', minWidth: 0, maxWidth: '100%' }}>
            {segments.map((seg, i) => {
              const isLast = i === segments.length - 1
              if (seg.kind === 'tools') {
                return <ToolFeed key={`t${i}`} tools={seg.tools} streaming={!!message.isStreaming} />
              }
              return (
                <Fragment key={`x${i}`}>
                  <TextSegment text={seg.text} />
                  {isLast && (message.isStreaming || (!hasCodeBlock && isRevealing)) && <StreamingCursor />}
                </Fragment>
              )
            })}
          </div>
        ) : message.isStreaming ? (
          // Nothing at all has streamed yet — show the natural-language working
          // indicator, unless the thinking panel above is already saying exactly
          // that (the generic "Thinking" placeholder set at the START event) —
          // a real watchdog escalation like "waiting on model 45s" still shows.
          (!settings.showThinking || !message.thinking) && (
            <WorkingStatus tools={message.tools} status={message.status} />
          )
        ) : null}

        {message.subagents?.length ? <SubagentPanel runs={message.subagents} onSelect={setSelectedSubagent} /> : null}
        {selectedSubagent && <SubagentDetailView key={selectedSubagent.id} run={message.subagents?.find(run => run.id === selectedSubagent.id) ?? selectedSubagent} onClose={() => setSelectedSubagent(null)} />}

        {message.isError && (
          <TurnError
            error={message.errorNote || message.content || 'Something went wrong.'}
            onRetry={onRegenerate}
            style={{ marginTop: message.content || message.tools.length ? '0.5rem' : 0 }}
          />
        )}

        {/* Downloadable files Speda produced this turn */}
        {message.files && message.files.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', marginTop: '0.75rem' }}>
            {message.files.map((f, i) => <FileCard key={i} file={f} />)}
          </div>
        )}

        {/* Action bar — appears on hover once streaming ends */}
        {!message.isStreaming && message.content && (
          <div style={{
            opacity: hovered ? 1 : 0,
            transition: 'opacity 0.15s',
            marginTop: '0.5rem',
            display: 'flex', alignItems: 'center', gap: '0.125rem',
          }}>
            <ActionBtn title={copied ? 'Copied!' : 'Copy'} onClick={copy} color={copied ? 'var(--accent)' : undefined}>
              {copied ? <IconCheck /> : <IconCopy />}
            </ActionBtn>
            <ActionBtn title="Good response" onClick={() => { setThumbUp(v => !v); setThumbDown(false) }} color={thumbUp ? 'var(--accent)' : undefined}>
              <IconThumbUp />
            </ActionBtn>
            <ActionBtn title="Bad response" onClick={() => { setThumbDown(v => !v); setThumbUp(false) }} color={thumbDown ? '#f87171' : undefined}>
              <IconThumbDown />
            </ActionBtn>
            <ActionBtn title={speaking ? 'Stop reading' : 'Read aloud'} onClick={readAloud} color={speaking ? 'var(--accent)' : undefined}>
              <IconSpeaker />
            </ActionBtn>
            {onRegenerate && !message.isError && (
              <ActionBtn title="Regenerate response" onClick={onRegenerate}>
                <IconRefresh />
              </ActionBtn>
            )}
            {onDelete && (
              <ActionBtn title="Delete" onClick={onDelete}>
                <IconTrash />
              </ActionBtn>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
