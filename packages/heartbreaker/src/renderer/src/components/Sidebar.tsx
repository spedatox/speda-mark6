// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { createContext, useContext, useState, useMemo, useEffect, useRef, useCallback } from 'react'
import { BRANDS } from '../profile/brands'
import type { AppProfile } from '../profile/types'
import type { Session, AppConfig } from '../lib/types'
import { useChatContext, sessionActivity } from '../store/chat'
import { useSettings } from '../store/settings'
import { deleteSession, renameSession, exportSession, fetchActiveRuns, fetchProjects, fetchSessions } from '../lib/api'
import type { Project } from '../lib/types'
import { hasMark } from '../lib/agentMarks'
import AgentMark from './AgentMark'
import { SkeletonList } from './Skeleton'
import { useT } from '../lib/i18n'
import { black, fade, tones, white } from '../profile/theme'

const ProfileContext = createContext<AppProfile | null>(null)
export const useProfile = () => useContext(ProfileContext)!
export { ProfileContext }

/* ── Time grouping ────────────────────────────────────────────────────────── */
type GroupKey = 'today' | 'yesterday' | 'week' | 'month' | 'older'
const GROUP_ORDER: GroupKey[] = ['today', 'yesterday', 'week', 'month', 'older']

function groupSessions(sessions: Session[]): { key: GroupKey; items: Session[] }[] {
  const now = new Date()
  const tod = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const yest = new Date(tod.getTime() - 86400_000)
  const week = new Date(tod.getTime() - 7 * 86400_000)
  const month = new Date(tod.getTime() - 30 * 86400_000)
  const groups: Record<GroupKey, Session[]> = {
    today: [], yesterday: [], week: [], month: [], older: [],
  }
  for (const s of sessions) {
    const d = new Date(sessionActivity(s))
    if (d >= tod)   groups.today.push(s)
    else if (d >= yest)  groups.yesterday.push(s)
    else if (d >= week)  groups.week.push(s)
    else if (d >= month) groups.month.push(s)
    else groups.older.push(s)
  }
  return GROUP_ORDER.filter(k => groups[k].length).map(key => ({ key, items: groups[key] }))
}

/* ── Shared micro-styles ──────────────────────────────────────────────────── */
const mono: React.CSSProperties = {
  fontFamily: "var(--font-mono)",
}

/* ── Session item ─────────────────────────────────────────────────────────── */
function SessionItem({ session, active, onSelect, config, running }: {
  session: Session; active: boolean; onSelect: () => void; config: AppConfig; running?: boolean
}) {
  const t = useT()
  const { dispatch } = useChatContext()
  const [hover, setHover]       = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [renameVal, setRenameVal] = useState(session.title ?? '')
  const [exporting, setExporting] = useState(false)
  const [exportNotice, setExportNotice] = useState('')

  const handleExport = async (e: React.MouseEvent) => {
    e.stopPropagation()
    if (exporting) return
    setExporting(true)
    setExportNotice('')
    try {
      const path = await exportSession(config, session.id)
      if (path) setExportNotice(t.sidebar.exportSaved)
    } catch (error) {
      setExportNotice(`${t.sidebar.exportFailed}: ${error instanceof Error ? error.message : String(error)}`)
    } finally {
      setExporting(false)
    }
  }

  // Typewriter on title arrival
  const [displayTitle, setDisplayTitle] = useState(session.title ?? '')
  const prevRef = useRef<string | null>(session.title ?? null)
  useEffect(() => {
    const prev = prevRef.current
    const next = session.title ?? ''
    prevRef.current = next
    if (!prev && next) {
      setDisplayTitle('')
      setRenameVal(next)
      let i = 0
      const id = setInterval(() => {
        i++
        setDisplayTitle(next.slice(0, i))
        if (i >= next.length) clearInterval(id)
      }, 36)
      return () => clearInterval(id)
    }
    setDisplayTitle(next)
    // Only the typewriter branch has anything to tear down; saying so
    // explicitly is what stops the effect from returning `undefined` on one
    // path and a cleanup on another.
    return undefined
  }, [session.title])

  const handleDelete = async (e: React.MouseEvent) => {
    e.stopPropagation()
    dispatch({ type: 'DELETE_SESSION', payload: { id: session.id } })
    await deleteSession(config, session.id)
  }
  const handleRenameStart = (e: React.MouseEvent) => {
    e.stopPropagation()
    setRenameVal(session.title ?? '')
    setRenaming(true)
  }
  const handleRenameSave = async () => {
    setRenaming(false)
    if (!renameVal.trim()) return
    dispatch({ type: 'UPDATE_SESSION_TITLE', payload: { sessionId: session.id, title: renameVal.trim() } })
    await renameSession(config, session.id, renameVal.trim())
  }

  const lit = active || hover

  return (
    <>
    <div
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{ position: 'relative', marginBottom: '1px' }}
    >
      {renaming ? (
        <input
          autoFocus
          value={renameVal}
          onChange={e => setRenameVal(e.target.value)}
          onBlur={handleRenameSave}
          onKeyDown={e => {
            if (e.key === 'Enter') handleRenameSave()
            if (e.key === 'Escape') setRenaming(false)
          }}
          style={{
            width: '100%',
            padding: '0.4rem 0.6rem 0.4rem 0.85rem',
            background: 'rgba(var(--hb-accent-rgb),0.08)',
            border: '1px solid rgba(var(--hb-accent-rgb),0.55)',
            borderLeft: '2px solid var(--hb-cyan)',
            color: 'var(--hb-text)',
            fontSize: '0.855rem',
            fontFamily: 'var(--font-chat)',
            outline: 'none',
            userSelect: 'text',
          }}
        />
      ) : (
        <button
          onClick={onSelect}
          // The row you are in draws a surface; the rest of the stack stays
          // quiet. Material and states live in .hb-row / .hb-row-active so the
          // list shares the deck's one recipe (see heartbreaker.css).
          className={active ? 'hb-row hb-row-active' : 'hb-row'}
          style={{
            width: '100%',
            padding: '10px 14px',
            color: active ? 'var(--hb-text)' : hover ? 'var(--hb-text)' : 'var(--hb-text-dim)',
            cursor: 'pointer',
            fontSize: '0.905rem',
            fontFamily: 'var(--font-chat)',
            fontWeight: active ? 500 : 400,
            lineHeight: 1.45,
            textAlign: 'left',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            display: 'block',
            paddingRight: lit ? '5.5rem' : '14px',
          }}
        >
          {/* A chat that lives in a project says so. It stays in the main
              history list — hiding project chats here is how you lose one —
              but it is marked, so the list never implies a conversation was
              had outside the workspace that shaped it. */}
          {session.project_id ? (
            <span
              title={`${t.projects.inProject}: ${session.project_name ?? ''}`}
              style={{
                display: 'inline-flex', verticalAlign: -1, marginRight: 6,
                color: 'var(--hb-cyan-dim)',
              }}
            >
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor"
                strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
              </svg>
            </span>
          ) : null}
          {displayTitle || t.sidebar.newConversation}
        </button>
      )}

      {/* Live-run jewel — a turn is still working in this session (it survives
          navigation server-side). Hidden while the row is lit so it never
          collides with the hover action icons. */}
      {running && !lit && !renaming && (
        <span
          title={t.sidebar.turnRunning}
          style={{
            position: 'absolute', right: '0.7rem', top: '50%', transform: 'translateY(-50%)',
            width: 7, height: 7, borderRadius: 'var(--r-pill)',
            background: 'var(--hb-cyan-bright)',
            boxShadow: '0 0 6px var(--hb-cyan-bright)',
            animation: 'hbBlink 1.4s ease-in-out infinite',
            pointerEvents: 'none',
          }}
        />
      )}

      {/* Action icons */}
      {lit && !renaming && (
        <div style={{
          position: 'absolute', right: '0.3rem', top: '50%', transform: 'translateY(-50%)',
          display: 'flex', alignItems: 'center', gap: '2px',
        }}>
          <ActionIcon title={exporting ? t.sidebar.exporting : t.sidebar.exportDebug} onClick={handleExport} hoverColor="var(--hb-cyan-bright)">
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5" />
            </svg>
          </ActionIcon>
          <ActionIcon title={t.sidebar.rename} onClick={handleRenameStart} hoverColor="var(--hb-cyan-bright)">
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7"/>
              <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z"/>
            </svg>
          </ActionIcon>
          <ActionIcon title={t.sidebar.delete} onClick={handleDelete} hoverColor={tones.red}>
            <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <polyline points="3 6 5 6 21 6"/>
              <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
              <path d="M10 11v6M14 11v6"/>
              <path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>
            </svg>
          </ActionIcon>
        </div>
      )}
    </div>
    {exportNotice && <div role="status" style={{ fontSize: '0.75rem', padding: '0.3rem 0.85rem', color: 'var(--hb-text-dim)', overflowWrap: 'anywhere' }}>{exportNotice}</div>}
    </>
  )
}

function ActionIcon({ title, onClick, hoverColor, children }: {
  title: string; onClick: (e: React.MouseEvent) => void; hoverColor: string; children: React.ReactNode
}) {
  const [hover, setHover] = useState(false)
  return (
    <button
      title={title}
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        width: 22, height: 22,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        border: 'none', background: hover ? 'rgba(var(--hb-accent-rgb),0.12)' : 'transparent',
        color: hover ? hoverColor : 'var(--hb-icon-dim)',
        cursor: 'pointer', transition: 'color 0.1s, background 0.1s',
        flexShrink: 0,
      }}
    >
      {children}
    </button>
  )
}

/* ── Group label ──────────────────────────────────────────────────────────── */
function GroupLabel({ label }: { label: string }) {
  // A date divider, nothing more. The old version carried a ">>:" sigil and a
  // fading accent rule — decoration competing with the list it was labelling.
  // The deck's labels are plain caps and get out of the way.
  return (
    <div style={{
      fontFamily: 'var(--font-ui)',
      fontSize: '0.75rem',
      fontWeight: 600,
      letterSpacing: '0.18em',
      textTransform: 'uppercase',
      color: 'var(--hb-icon-dim)',
      padding: '0.85rem 14px 0.5rem',
      whiteSpace: 'nowrap',
    }}>
      {label}
    </div>
  )
}

/* ── Projects nav ─────────────────────────────────────────────────────────
   The entry to the workspace surface, plus the pinned projects underneath it —
   the same shape every commercial client settled on, and for the same reason:
   the two or three workspaces you are actually living in should be one click
   away, and the rest should be behind a list. Pinned rows are scoped to the
   current agent because the fetch is (see lib/api's project functions), so
   switching agents swaps this block wholesale. */
function ProjectsNav({ config, active, onOpen, pinnedOnly }: {
  config: AppConfig; active: boolean; onOpen: (projectId?: number) => void
  /** On the phone the bottom bar opens Projects, so the drawer keeps only the pinned ones. */
  pinnedOnly?: boolean
}) {
  const t = useT()
  const [hover, setHover] = useState(false)
  const [pinned, setPinned] = useState<Project[]>([])

  useEffect(() => {
    let alive = true
    // Refetched whenever the agent changes (config is a new object per switch),
    // and re-run on the pin event any pin/unpin raises, so the strip is never
    // a stale copy of another agent's shelf.
    const load = () => {
      fetchProjects(config).then(list => {
        if (alive) setPinned(list.filter(p => p.pinned).slice(0, 5))
      }).catch(() => { if (alive) setPinned([]) })
    }
    load()
    window.addEventListener('speda:projects-changed', load)
    return () => { alive = false; window.removeEventListener('speda:projects-changed', load) }
  }, [config])

  return (
    <div style={{ padding: '0 16px 4px' }}>
      {!pinnedOnly && <button
        onClick={() => onOpen()}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        className={active ? 'hb-row hb-row-active' : 'hb-row'}
        style={{
          width: '100%', height: 34, padding: '0 10px',
          display: 'flex', alignItems: 'center', gap: '0.6rem',
          cursor: 'pointer', textAlign: 'left',
          color: active || hover ? 'var(--hb-text)' : 'var(--hb-text-dim)',
          fontFamily: 'var(--font-chat)',
          fontSize: '0.885rem', fontWeight: active ? 500 : 400,
        }}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"
          style={{ color: active || hover ? 'var(--hb-cyan-bright)' : 'var(--hb-icon-dim)', flexShrink: 0 }}>
          <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
        </svg>
        {t.projects.nav}
      </button>}

      {pinned.map(p => (
        <button
          key={p.id}
          onClick={() => onOpen(p.id)}
          className="hb-row"
          style={{
            width: '100%', height: 28, padding: '0 10px 0 32px',
            display: 'flex', alignItems: 'center', gap: '0.45rem',
            cursor: 'pointer', textAlign: 'left',
            color: 'var(--hb-text-dim)',
            fontFamily: 'var(--font-chat)', fontSize: '0.82rem',
          }}
        >
          <span style={{ flexShrink: 0, fontSize: '0.8rem', lineHeight: 1 }}>{p.icon || '·'}</span>
          <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {p.name}
          </span>
        </button>
      ))}
    </div>
  )
}

/* ── News ─────────────────────────────────────────────────────────────────────
   The desk, and under it the topics the owner follows with what is new on each. */
function NewsNav({ news, mobile }: { news: NewsNavProps; mobile?: boolean }) {
  const t = useT().news
  const row = (on: boolean): React.CSSProperties => ({
    width: '100%', height: 34, padding: '0 10px', display: 'flex', alignItems: 'center', gap: '0.6rem',
    cursor: 'pointer', textAlign: 'left', color: on ? 'var(--hb-text)' : 'var(--hb-text-dim)',
    fontFamily: 'var(--font-chat)', fontSize: '0.885rem', fontWeight: on ? 500 : 400,
  })
  const deskOn = news.at !== null && news.at.topicId === null
  return (
    <div style={{ padding: '0 16px 4px' }}>
      {!mobile && <button className={deskOn ? 'hb-row hb-row-active' : 'hb-row'} style={row(deskOn)} onClick={() => news.onOpen(null)}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"
          style={{ color: deskOn ? 'var(--hb-cyan-bright)' : 'var(--hb-icon-dim)', flexShrink: 0 }}><path d={NEWS_ICON} /></svg>
        {t.title}
      </button>}
      {news.topics.length > 0 && <>
        <GroupLabel label={t.followed} />
        {news.topics.map(topic => {
          const on = news.at?.topicId === topic.id
          return <button key={topic.id} className={on ? 'hb-row hb-row-active' : 'hb-row'} style={row(on)} onClick={() => news.onOpen(topic.id)}>
            <span style={{ minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{topic.name}</span>
            {topic.new > 0 && <b style={{ marginLeft: 'auto', flexShrink: 0, fontWeight: 600, fontSize: '0.8rem' }}>{t.newCount(topic.new)}</b>}
          </button>
        })}
      </>}
    </div>
  )
}

/* ── New chat button ──────────────────────────────────────────────────────── */
function NewChatBtn({ onClick }: { onClick: () => void }) {
  const t = useT()
  const [hover, setHover] = useState(false)
  return (
    <button
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      title={t.sidebar.newConversation}
      // The sidebar's one accented surface. It is the only ACTION in a column
      // that is otherwise a list, so it is the only thing here allowed to carry
      // the brand — the selected row stays neutral on purpose. The class is
      // what supplies the corner: the global reset flattens inline radii.
      className="hb-glass-sm"
      style={{
        width: '100%', height: 44,
        padding: '0 14px',
        display: 'flex', alignItems: 'center', gap: '0.65rem',
        border: `1px solid rgba(var(--hb-accent-rgb), ${hover ? 0.44 : 0.28})`,
        background: `linear-gradient(160deg, rgba(var(--hb-accent-rgb),${hover ? 0.24 : 0.16}), rgba(var(--hb-accent-rgb),0.05))`,
        boxShadow: `inset 0 1px 0 ${white(0.14)}`,
        color: 'var(--hb-text)',
        cursor: 'pointer',
        transition: 'background 0.15s, border-color 0.15s',
        textAlign: 'left',
      }}
    >
      {/* plus icon */}
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--hb-cyan-bright)"
        strokeWidth="1.5" strokeLinecap="round" style={{ flexShrink: 0 }}>
        <path d="M12 5v14M5 12h14"/>
      </svg>
      <span style={{ fontSize: '0.905rem', fontWeight: 500 }}>
        {t.sidebar.newConversation}
      </span>
    </button>
  )
}

/* ── Search bar ───────────────────────────────────────────────────────────── */
function SearchBar({ value, onChange, onClose }: {
  value: string; onChange: (v: string) => void; onClose: () => void
}) {
  const t = useT()
  return (
    <div className="hb-seam-b" style={{
      display: 'flex', alignItems: 'center', gap: '0.4rem',
      padding: '0 0.75rem 0.5rem',
    }}>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2" style={{ color: 'var(--hb-cyan)', flexShrink: 0 }}>
        <circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>
      </svg>
      <input
        autoFocus
        type="text"
        placeholder={t.sidebar.searchPlaceholder}
        value={value}
        onChange={e => onChange(e.target.value)}
        style={{
          flex: 1,
          background: 'transparent',
          border: 'none',
          outline: 'none',
          color: 'var(--hb-text)',
          fontSize: '0.72rem',
          fontFamily: "var(--font-mono)",
          letterSpacing: '0.1em',
          userSelect: 'text',
        }}
      />
      <button onClick={onClose} style={{
        background: 'transparent', border: 'none',
        color: 'var(--hb-icon-dim)', cursor: 'pointer', padding: '2px',
        lineHeight: 1, flexShrink: 0,
      }}>
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
          <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
        </svg>
      </button>
    </div>
  )
}

/* ── Settings menu popup ──────────────────────────────────────────────────── */
function SettingsPopup({ onSettings, onClose }: { onSettings: () => void; onClose: () => void }) {
  const t = useT()
  return (
    <div className="hb-glass" style={{
      position: 'absolute', bottom: 'calc(100% + 4px)', left: 0, right: 0,
      // Occluding glass — the sidebar's backdrop-filter cancels ours (nested
      // backdrop roots), so the fill itself has to keep the rows readable.
      background:
        'linear-gradient(var(--glass-tint), var(--glass-tint)), var(--glass-menu)',
      backdropFilter: 'var(--hb-holo-blur)',
      WebkitBackdropFilter: 'var(--hb-holo-blur)',
      border: '1px solid var(--hb-edge)',
      boxShadow: `inset 0 1px 0 0 ${white(0.15)}`,
      animation: 'dropDown 0.12s ease',
      zIndex: 50,
      overflow: 'hidden',
    }}>
      <PopupItem
        icon={<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06-.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>}
        label={t.sidebar.settings}
        onClick={() => { onSettings(); onClose() }}
      />
    </div>
  )
}

function PopupItem({ icon, label, onClick }: { icon: React.ReactNode; label: string; onClick: () => void }) {
  const [hover, setHover] = useState(false)
  return (
    <button
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        width: '100%', padding: '0.55rem 0.85rem',
        display: 'flex', alignItems: 'center', gap: '0.6rem',
        background: hover ? 'rgba(var(--hb-accent-rgb),0.1)' : 'transparent',
        border: 'none',
        borderLeft: hover ? '2px solid var(--hb-cyan)' : '2px solid transparent',
        color: hover ? 'var(--hb-text)' : 'var(--hb-icon-bright)',
        cursor: 'pointer',
        fontFamily: 'var(--font-ui)',
        fontSize: '0.76rem', fontWeight: 600,
        letterSpacing: '0.12em', textTransform: 'uppercase',
        textAlign: 'left',
        transition: 'background 0.1s, color 0.1s, border-color 0.1s',
      }}
    >
      <span style={{ color: hover ? 'var(--hb-cyan)' : 'var(--hb-icon-dim)', flexShrink: 0 }}>{icon}</span>
      {label}
    </button>
  )
}

/* ── Agent switcher dropdown ──────────────────────────────────────────────── */
function AgentDropdown({ current, onSelect, onClose }: {
  current: string; onSelect: (id: string) => void; onClose: () => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) onClose() }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [onClose])

  const agents = Object.values(BRANDS)

  return (
    <div ref={ref} className="hb-holo" style={{
      position: 'absolute', top: 'calc(100% + 2px)', left: 0, right: 0,
      zIndex: 100, overflow: 'hidden',
      animation: 'dropDown 0.12s ease',
      // Occluding glass: the sidebar is a backdrop root, so this panel's own
      // blur is cancelled (nested backdrop roots) — the fill must do the work.
      background:
        'linear-gradient(var(--glass-tint), var(--glass-tint)), var(--glass-menu)',
    }}>
      {agents.map(b => {
        const active = b.agentId === current
        return (
          <AgentRow key={b.agentId} brand={b} active={active}
            onClick={() => { if (!active) onSelect(b.agentId); onClose() }}
          />
        )
      })}
    </div>
  )
}

function AgentRow({ brand, active, onClick }: {
  brand: (typeof BRANDS)[string]; active: boolean; onClick: () => void
}) {
  const [hover, setHover] = useState(false)
  return (
    <button
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        width: '100%', padding: '0.45rem 0.75rem',
        display: 'flex', alignItems: 'center', gap: '0.55rem',
        background: active ? 'rgba(var(--hb-accent-rgb), 0.12)' : hover ? 'rgba(var(--hb-accent-rgb), 0.06)' : 'transparent',
        border: 'none',
        borderLeft: active ? `2px solid ${brand.accent}` : '2px solid transparent',
        cursor: active ? 'default' : 'pointer',
        transition: 'background 0.1s',
        textAlign: 'left',
      }}
    >
      {/* The agent's own mark — carries the colour the dot used to */}
      <AgentMark
        agentId={brand.agentId}
        size={16}
        color={brand.accent}
        finish={active ? 'glass' : 'flat'}
        style={{ flexShrink: 0, opacity: active || hover ? 1 : 0.65,
                 transition: 'opacity 0.12s' }}
      />
      {/* Name + mark — lang="en" keeps CSS uppercase off Turkish casing
          rules, which would otherwise print ATOMİX / SENTİNEL. */}
      <div lang="en" style={{ minWidth: 0, flex: 1 }}>
        <span style={{
          fontFamily: 'var(--font-ui)',
          fontSize: '0.72rem', fontWeight: 700,
          letterSpacing: '0.1em', textTransform: 'uppercase',
          color: active ? tones.white : hover ? 'var(--hb-text)' : 'var(--hb-text-dim)',
        }}>
          {brand.name}
        </span>
        <span style={{
          fontFamily: 'var(--font-ui)',
          fontSize: '0.62rem', fontWeight: 600,
          letterSpacing: '0.08em', textTransform: 'uppercase',
          color: active ? brand.accent : 'var(--hb-text-faint)',
          marginLeft: '0.35rem',
        }}>
          {brand.modelNumber}
        </span>
      </div>
      {/* Domain chip */}
      <span style={{
        fontFamily: "var(--font-mono)",
        fontSize: '0.52rem', letterSpacing: '0.04em',
        color: 'var(--hb-text-faint)',
        whiteSpace: 'nowrap',
      }}>
        {brand.tagline.split(' ').slice(0, 2).join(' ')}
      </span>
    </button>
  )
}

/* ── Header ───────────────────────────────────────────────────────────────── */
function SidebarHeader({ profile, onToggle, onSearch, searchActive, switchAgent }: {
  profile: AppProfile; onToggle: () => void; onSearch: () => void; searchActive: boolean
  switchAgent: (agentId: string) => void
}) {
  const t = useT()
  const [dropdownOpen, setDropdownOpen] = useState(false)
  const toggleDropdown = useCallback(() => setDropdownOpen(v => !v), [])

  const brandLen = `${profile.name} ${profile.modelNumber}`.length
  const nameSize = brandLen > 18 ? '0.82rem' : brandLen > 14 ? '0.96rem' : '1.15rem'
  const markSize = brandLen > 18 ? '0.62rem' : brandLen > 14 ? '0.72rem' : '0.82rem'
  const tracking = brandLen > 14 ? '0.1em' : '0.18em'
  // The logo tracks the wordmark's size — a fixed box would tower over the
  // shrunken long names (NightCrawler) and crowd out the model number.
  const logoSize = brandLen > 18 ? 15 : brandLen > 14 ? 18 : 21

  return (
    <div className="hb-seam-b" style={{
      display: 'flex', alignItems: 'center', justifyContent: 'space-between',
      padding: '0 0.5rem 0 0.85rem',
      height: 40,
      flexShrink: 0,
      position: 'relative',
      gap: '0.4rem',
    }}>
      {/* Brand — clickable to open the agent switcher */}
      <button
        onClick={toggleDropdown}
        title={t.sidebar.switchAgent}
        style={{
          display: 'flex', alignItems: 'center', gap: '0.4rem',
          minWidth: 0, overflow: 'hidden',
          background: 'transparent', border: 'none', cursor: 'pointer',
          padding: 0, margin: 0,
        }}
      >
        <AgentMark agentId={profile.agentId} size={logoSize}
                   style={{ flexShrink: 0 }} />
        {/* Name and model number share a baseline of their own, so the logo
            beside them is centred against the pair rather than sitting on it —
            otherwise the two fall out of line whenever nameSize changes.
            Only the name may shrink; the model number never truncates. */}
        <span lang="en" style={{
          display: 'flex', alignItems: 'baseline', gap: '0.4rem',
          minWidth: 0,
        }}>
          <span data-brand-text style={{
            fontFamily: 'var(--font-ui)',
            fontSize: nameSize, fontWeight: 800,
            letterSpacing: tracking, textTransform: 'uppercase',
            color: tones.white,
            lineHeight: 1.1, whiteSpace: 'nowrap',
            minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis',
          }}>
            {profile.name}
          </span>
          <span data-brand-text style={{
            fontFamily: 'var(--font-ui)',
            fontSize: markSize, fontWeight: 800,
            letterSpacing: tracking, textTransform: 'uppercase',
            color: 'var(--hb-cyan)',
            lineHeight: 1.1, whiteSpace: 'nowrap', flexShrink: 0,
          }}>
            {profile.modelNumber}
          </span>
        </span>
        {/* Dropdown chevron */}
        <svg width="8" height="8" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="3" style={{
            color: 'var(--hb-cyan-dim)', flexShrink: 0,
            transform: dropdownOpen ? 'rotate(180deg)' : 'none',
            transition: 'transform 0.15s',
          }}>
          <polyline points="6 9 12 15 18 9"/>
        </svg>
      </button>

      {/* Agent dropdown */}
      {dropdownOpen && (
        <AgentDropdown
          current={profile.agentId}
          onSelect={switchAgent}
          onClose={() => setDropdownOpen(false)}
        />
      )}

      {/* Controls */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '2px' }}>
        <HeaderBtn title={t.sidebar.search} active={searchActive} onClick={onSearch}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>
          </svg>
        </HeaderBtn>
        <HeaderBtn title={t.sidebar.closeSidebar} onClick={onToggle}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
            <line x1="3" y1="6" x2="21" y2="6"/>
            <line x1="3" y1="12" x2="21" y2="12"/>
            <line x1="3" y1="18" x2="21" y2="18"/>
          </svg>
        </HeaderBtn>
      </div>
    </div>
  )
}

function HeaderBtn({ title, onClick, active, children }: {
  title: string; onClick: () => void; active?: boolean; children: React.ReactNode
}) {
  const [hover, setHover] = useState(false)
  return (
    <button
      title={title}
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        width: 28, height: 28,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
        border: 'none',
        background: active || hover ? 'rgba(var(--hb-accent-rgb),0.1)' : 'transparent',
        color: active ? 'var(--hb-cyan)' : hover ? 'var(--hb-text-dim)' : 'var(--hb-icon-dim)',
        cursor: 'pointer',
        transition: 'background 0.1s, color 0.1s',
        flexShrink: 0,
      }}
    >
      {children}
    </button>
  )
}

/* ── Footer (user profile row) ────────────────────────────────────────────── */
function SidebarFooter({ profile, onOpenSettings }: { profile: AppProfile; onOpenSettings: () => void }) {
  const { settings } = useSettings()
  const [menuOpen, setMenuOpen] = useState(false)
  const [hover, setHover]       = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!menuOpen) return
    const h = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setMenuOpen(false)
    }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [menuOpen])

  const displayName = settings.userName || profile.userName || profile.name

  return (
    <div ref={ref} style={{ position: 'relative', flexShrink: 0 }}>
      {menuOpen && (
        <SettingsPopup onSettings={onOpenSettings} onClose={() => setMenuOpen(false)} />
      )}
      <button
        className="hb-seam-t"
        onClick={() => setMenuOpen(v => !v)}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        style={{
          width: '100%', padding: '0.55rem 0.75rem 0.55rem 0.85rem',
          display: 'flex', alignItems: 'center', gap: '0.6rem',
          background: menuOpen || hover ? 'rgba(var(--hb-accent-rgb),0.07)' : 'transparent',
          border: 'none',
          cursor: 'pointer',
          transition: 'background 0.12s',
          textAlign: 'left',
        }}
      >
        {/* Avatar — the agent's mark, bare and full-height. Only the initial
            fallback keeps a plate, since a lone letter needs one to read. */}
        {hasMark(profile.agentId) ? (
          <AgentMark agentId={profile.agentId} size={30}
                     style={{ flexShrink: 0 }} />
        ) : (
          <div className="hb-glass-xs" style={{
            width: 28, height: 28,
            flexShrink: 0,
            background: 'rgba(var(--hb-accent-rgb),0.12)',
            boxShadow: `inset 0 1px 0 0 ${white(0.15)}`,
            border: `1px solid ${menuOpen || hover ? 'var(--hb-edge-bright)' : 'var(--hb-edge)'}`,
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            fontFamily: 'var(--font-ui)',
            fontSize: '0.8rem', fontWeight: 700,
            color: menuOpen || hover ? 'var(--hb-cyan-bright)' : 'var(--hb-cyan)',
            letterSpacing: '0.05em',
            transition: 'border-color 0.12s, color 0.12s',
            userSelect: 'none',
          }}>
            {(settings.userName?.[0] || profile.avatarInitial || '?').toUpperCase()}
          </div>
        )}

        {/* Name + tagline */}
        <div style={{ overflow: 'hidden', flex: 1, minWidth: 0 }}>
          <p style={{
            fontFamily: 'var(--font-chat)',
            fontSize: '0.83rem', fontWeight: 500,
            color: menuOpen || hover ? 'var(--hb-text)' : 'var(--hb-text-dim)',
            lineHeight: 1.2,
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            transition: 'color 0.12s',
          }}>
            {displayName}
          </p>
          <p data-brand-text style={{
            fontFamily: 'var(--font-chat)',
            fontSize: '0.68rem',
            color: fade(tones.washPill, 0.45),
            letterSpacing: '0.01em',
            whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
            marginTop: '2px',
          }}>
            {profile.tagline}
          </p>
        </div>

        {/* Chevron */}
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
          style={{
            color: menuOpen || hover ? 'var(--hb-cyan)' : 'var(--hb-icon-dim)',
            flexShrink: 0,
            transform: menuOpen ? 'rotate(180deg)' : 'none',
            transition: 'transform 0.15s, color 0.12s',
          }}>
          <polyline points="18 15 12 9 6 15"/>
        </svg>
      </button>
    </div>
  )
}

export const NEWS_ICON = 'M4 5h13v14H6a2 2 0 0 1-2-2zM17 9h3v8a2 2 0 0 1-2 2M7.5 9h6M7.5 12.5h6M7.5 16h3.5'

interface NewsNavProps {
  /** Where the desk is: closed, on the front page, or on one followed topic. */
  at: { topicId: number | null } | null
  topics: { id: number; name: string; new: number }[]
  onOpen: (topicId: number | null) => void
}

/* ── Main component ───────────────────────────────────────────────────────── */
interface Props {
  news: NewsNavProps
  profile: AppProfile
  config: AppConfig
  isOpen: boolean
  /** Under the 768px breakpoint the sidebar becomes an off-canvas drawer */
  mobile?: boolean
  onSelectSession: (id: number) => void
  onToggle: () => void
  onNewChat: () => void
  onOpenSettings: () => void
  switchAgent: (agentId: string) => void
  /** Open the projects surface — the grid, or straight into one project. */
  onOpenProjects: (projectId?: number) => void
  /** True while the projects view is the thing on screen, so the nav row reads
   *  as selected the same way an open conversation does. */
  projectsOpen: boolean
}

export default function Sidebar({ profile, config, isOpen, mobile, onSelectSession, onToggle, onNewChat, onOpenSettings, switchAgent, onOpenProjects, projectsOpen, news }: Props) {
  const t = useT()
  const { state, dispatch } = useChatContext()
  const [search, setSearch]         = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [loadingOlder, setLoadingOlder] = useState(false)
  const [oldestLoaded, setOldestLoaded] = useState<number | null>(null)
  const [olderError, setOlderError] = useState(false)
  const historyScope = `${config.apiBase}\n${config.apiKey}\n${config.agentId}`
  const historyScopeRef = useRef(historyScope)
  historyScopeRef.current = historyScope
  useEffect(() => { setLoadingOlder(false); setOldestLoaded(null); setOlderError(false) }, [historyScope])
  const lastSessionId = state.sessions.at(-1)?.id
  const loadOlder = async () => {
    if (loadingOlder || lastSessionId == null) return
    const scope = historyScope
    setLoadingOlder(true); setOlderError(false)
    try {
      const page = await fetchSessions(config, 500, lastSessionId)
      if (historyScopeRef.current !== scope) return
      dispatch({ type: 'APPEND_SESSIONS', payload: { sessions: page, config } })
      if (page.length < 500) setOldestLoaded(page.at(-1)?.id ?? lastSessionId)
    } catch {
      if (historyScopeRef.current === scope) setOlderError(true)
    } finally {
      if (historyScopeRef.current === scope) setLoadingOlder(false)
    }
  }

  // Keep the list live: a periodic re-fetch, plus one the moment the window
  // regains focus or the network comes back. A launch while the backend was
  // unreachable left the list empty; this is what fills it once it answers.
  useEffect(() => {
    let alive = true
    let inFlight = false
    const refresh = async () => {
      if (inFlight) return
      inFlight = true
      try {
        const sessions = await fetchSessions(config)
        if (alive) dispatch({ type: 'REFRESH_SESSIONS', payload: { sessions, config } })
      } catch { /* offline — keep what is shown, try again next tick */ }
      finally { inFlight = false }
    }
    const id = setInterval(refresh, 10000)
    const onWake = () => { if (document.visibilityState !== 'hidden') refresh() }
    window.addEventListener('focus', onWake)
    window.addEventListener('online', onWake)
    document.addEventListener('visibilitychange', onWake)
    return () => {
      alive = false
      clearInterval(id)
      window.removeEventListener('focus', onWake)
      window.removeEventListener('online', onWake)
      document.removeEventListener('visibilitychange', onWake)
    }
  }, [config, dispatch])

  // Which sessions have a turn still running server-side (survives navigation).
  // Light poll — presence changes on turn start/finish, not per second.
  const [runningSessions, setRunningSessions] = useState<Set<number>>(new Set())
  useEffect(() => {
    let alive = true
    const poll = async () => {
      const runs = await fetchActiveRuns(config)
      if (alive) setRunningSessions(new Set(runs.map(r => r.session_id)))
    }
    poll()
    const id = setInterval(poll, 8000)
    return () => { alive = false; clearInterval(id) }
  }, [config])

  const filtered = useMemo(() => {
    if (!search.trim()) return state.sessions
    const q = search.toLowerCase()
    return state.sessions.filter(s => (s.title ?? '').toLowerCase().includes(q))
  }, [state.sessions, search])

  const groups = useMemo(() => groupSessions(filtered), [filtered])

  return (
    <aside className={mobile ? 'hb-seam-r' : (isOpen ? 'hb-holo hb-island' : undefined)} style={mobile ? {
      // Off-canvas drawer — fixed under the HUD strip, slides in from the left
      // as a fully frosted glass sheet. Stays mounted off-screen so the slide
      // animates both ways.
      position: 'fixed', top: 0, bottom: 0, left: 0, zIndex: 9001,
      width: 'min(84vw, 330px)', minWidth: 0, height: 'auto',
      background: fade(tones.inkWell, 0.55),
      backdropFilter: 'var(--hb-holo-blur)',
      WebkitBackdropFilter: 'var(--hb-holo-blur)',
      boxShadow: `8px 0 40px ${black(0.5)}, inset 0 1px 0 0 ${white(0.12)}`,
      display: 'flex', flexDirection: 'column', overflow: 'hidden',
      transform: isOpen ? 'translateX(0)' : 'translateX(-105%)',
      transition: 'transform 0.28s cubic-bezier(0.32, 0.72, 0.33, 1)',
      flexShrink: 0,
    } : {
      width: isOpen ? 'var(--sidebar-width)' : '0px',
      minWidth: isOpen ? 'var(--sidebar-width)' : '0px',
      // A floating island, not a wall: inset on all four sides so the void
      // shows around it and the glass has an edge to catch light on. Material
      // comes from .hb-holo — the class list above — so this only owns layout.
      margin: isOpen ? '20px 0 20px 20px' : 0,
      display: 'flex', flexDirection: 'column', overflow: 'hidden',
      transition: 'width 0.2s ease, min-width 0.2s ease, margin 0.2s ease',
      flexShrink: 0,
    }}>
      <div style={{ width: mobile ? '100%' : 'var(--sidebar-width)', height: '100%', display: 'flex', flexDirection: 'column' }}>

        {/* Header */}
        <SidebarHeader
          profile={profile}
          onToggle={onToggle}
          onSearch={() => { setSearchOpen(v => !v); if (searchOpen) setSearch('') }}
          searchActive={searchOpen}
          switchAgent={switchAgent}
        />

        {/* Search */}
        {searchOpen && (
          <SearchBar
            value={search}
            onChange={setSearch}
            onClose={() => { setSearchOpen(false); setSearch('') }}
          />
        )}

        {/* New chat — inset to the column's 16px gutter, like everything below */}
        <div style={{ padding: '0 16px 6px' }}>
          <NewChatBtn onClick={onNewChat} />
        </div>

        {/* Projects — the workspace surface, above the loose chat history for
            the same reason it sits there in every client that has one: a
            project is where work lives, the list below is where it lands. */}
        <ProjectsNav config={config} active={projectsOpen} onOpen={onOpenProjects} pinnedOnly={mobile} />
        <NewsNav news={news} mobile={mobile} />

        {/* Session list */}
        <div style={{ flex: 1, overflowY: 'auto', padding: '0.25rem 16px 0.5rem' }}>
          {!state.sessionsLoaded ? (
            <SkeletonList rows={5} mark={false} markSize={28} />
          ) : groups.length === 0 ? (
            <div style={{
              padding: '2rem 0.85rem 1rem',
              textAlign: 'center',
            }}>
              <p style={{
                ...mono,
                fontSize: '0.63rem',
                letterSpacing: '0.12em',
                color: 'var(--hb-icon-dim)',
                textTransform: 'uppercase',
              }}>
                {search ? t.sidebar.noResults : t.sidebar.noSessionsYet}
              </p>
            </div>
          ) : (
            groups.map(({ key, items }) => (
              <div key={key}>
                <GroupLabel label={t.sidebar.groups[key]} />
                {items.map(session => (
                  <SessionItem
                    key={session.id}
                    session={session}
                    active={!news.at && state.activeSessionId === session.id}
                    onSelect={() => onSelectSession(session.id)}
                    config={config}
                    running={runningSessions.has(session.id)}
                  />
                ))}
              </div>
            ))
          )}
          {state.sessionsLoaded && state.sessions.length >= 500 && lastSessionId !== oldestLoaded &&
            <button onClick={() => void loadOlder()} disabled={loadingOlder}
              style={{ ...mono, width: '100%', padding: '0.85rem', color: 'var(--hb-text-dim)' }}>
              {loadingOlder ? t.common.loading : t.sidebar.loadOlder}
            </button>}
          {olderError && <p role="alert" style={{ ...mono, color: 'var(--hb-text-dim)' }}>{t.sidebar.olderFailed}</p>}
        </div>

        {/* Footer */}
        <SidebarFooter profile={profile} onOpenSettings={onOpenSettings} />

      </div>
    </aside>
  )
}
