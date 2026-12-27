// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useEffect, useMemo, useState } from 'react'
import AgentMark from './AgentMark'
import { useSettings } from '../store/settings'
import { buildFixedVars, buildThemeVars } from '../profile/theme'

/**
 * The lock screen's screensaver — the roster, one agent at a time.
 *
 * Each beat is the welcome screen's own move, played alone on black: the mark
 * arrives, the name types itself out beside it, it holds, and the whole card
 * dissolves so the next agent can take the screen. Every beat is lit in that
 * agent's signature accent — the mark, the name, the rule and the wash behind
 * it — so the parade reads as the roster and not as one branded slide reused
 * eight times.
 *
 * This file owns the content and the timing. How it looks, and where it sits,
 * is theme/lock.css: every theme lays out the same markup its own way.
 *
 * Nothing here is invented chrome — the marks are the real wordmark geometry
 * (lib/agentMarks), the colours are the real brand accents, and the only text
 * is a name, a model number, a tagline and the time.
 */

export interface SaverAgent {
  agentId: string
  name: string
  modelNumber: string
  tagline: string
  accent: string
}

/** Milliseconds between one letter of the name starting and the next. */
const TYPE_MS = 62
/** How long ONE letter takes to arrive. Deliberately several times TYPE_MS, so
 *  letters overlap and the name flows on rather than ticking over — a reveal
 *  where each letter is fully in before the next begins reads as a slideshow of
 *  frames no matter how fine the interval. */
const CHAR_MS = 430
/** How long the mark leads the name by — it settles before the typing starts. */
const MARK_LEAD_MS = 700
/** When the tagline, the last line to arrive, follows the last letter. */
const TAGLINE_GAP_MS = 500
/** How long the trailing lines take to arrive. */
const LINE_MS = 520
/** The dissolve at the end of a beat. Long on purpose: this is the seam between
 *  two agents, and a fast cut is what makes a parade feel like a slideshow. */
const FADE_MS = 900

/** The whole palette in one agent's colour, for a screen that shows an agent
 *  other than the one the deck is on. */
export function useAgentLook(accent: string): React.CSSProperties {
  const { theme } = useSettings().settings
  return useMemo(() => ({ ...buildFixedVars(theme), ...buildThemeVars(accent, {}, theme) }) as React.CSSProperties, [accent, theme])
}

const FINISH = { stark: 'glass', modern: 'flat', stealth: 'etched', mark1: 'flat' } as const

/**
 * One agent stated in full: the mark, the name, the model number and the
 * tagline. The screensaver plays it as a reveal; the keypad shows it settled.
 */
export function AgentCard({ agent, animate = true }: { agent: SaverAgent; animate?: boolean }) {
  const { theme } = useSettings().settings
  const typed = MARK_LEAD_MS + (agent.name.length - 1) * TYPE_MS + CHAR_MS
  return (
    <div className={animate ? 'lk-card' : 'lk-card lk-still'} style={{ '--typed': `${typed}ms` } as React.CSSProperties}>
      <span className="lk-mark">
        <AgentMark agentId={agent.agentId} size={240} finish={FINISH[theme]} color="var(--hb-cyan)" />
      </span>
      {/* lang="en": Turkish casing would turn these brand names into ATOMİX. */}
      <div className="lk-id" lang="en">
        <span className="lk-name">
          {/* The letters are decoration; a screen reader gets the whole word. */}
          <span className="lk-letters" role="img" aria-label={agent.name}>
            {agent.name.split('').map((ch, i) => (
              <i key={i} aria-hidden style={{ '--at': `${MARK_LEAD_MS + i * TYPE_MS}ms` } as React.CSSProperties}>{ch}</i>
            ))}
          </span>
          <span className="lk-model">{agent.modelNumber}</span>
        </span>
        <div aria-hidden className="lk-rule" />
        <span className="lk-role">{agent.tagline}</span>
      </div>
    </div>
  )
}

export default function LockScreensaver({ agents, dwellMs, lockedLabel }: {
  /** The roster to parade. One entry is legal — Striker has exactly one. */
  agents: SaverAgent[]
  /** How long a finished card holds before it dissolves. */
  dwellMs: number
  /** The word under the clock — localised by the caller. */
  lockedLabel: string
}) {
  const [beat, setBeat] = useState(0)
  const [leaving, setLeaving] = useState(false)
  const [clock, setClock] = useState(() => new Date())


  const agent = agents[beat % agents.length]
  /** When the last letter has finished arriving — everything after the name is
   *  timed off this, so the order never depends on render timing. */
  const typeEnd = MARK_LEAD_MS + (agent.name.length - 1) * TYPE_MS + CHAR_MS

  useEffect(() => {
    const id = setInterval(() => setClock(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  // One beat, and only two timers in it. The reveal itself is CSS with staggered
  // delays — driving a letter-by-letter reveal from React state re-renders the
  // whole card once per letter, and what that looks like on screen is a reveal
  // running at the interval's frame rate instead of the display's.
  useEffect(() => {
    setLeaving(false)
    const settled = typeEnd + TAGLINE_GAP_MS + LINE_MS
    const a = window.setTimeout(() => setLeaving(true), settled + dwellMs)
    const b = window.setTimeout(() => setBeat(n => n + 1), settled + dwellMs + FADE_MS)
    return () => { clearTimeout(a); clearTimeout(b) }
  }, [beat, typeEnd, dwellMs])

  const two = (n: number) => String(n).padStart(2, '0')
  const look = useAgentLook(agent.accent)
  const dateLocale = useSettings().settings.locale === 'tr' ? 'tr-TR' : 'en-GB'

  return (
    <div className="lk-page lk-saver" style={look}>
      <AgentMark agentId={agent.agentId} finish="flat" className="hb-ghost" />
      <div key={`wash-${beat}`} aria-hidden className="lk-wash" />
      <div key={beat} className={leaving ? 'lk-stage lk-leaving' : 'lk-stage'}>
        <AgentCard agent={agent} />
      </div>
      <div className="lk-clock">
        <span className="lk-time">{two(clock.getHours())}:{two(clock.getMinutes())}</span>
        <span className="lk-date">
          {clock.toLocaleDateString(dateLocale, { weekday: 'long', day: 'numeric', month: 'long' })}
          {' · '}{lockedLabel}
        </span>
      </div>
    </div>
  )
}
