// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useRef } from 'react'
import { flushSync } from 'react-dom'
import { buildFixedVars, buildThemeVars, THEME_IDS, type ThemeId } from '../profile/theme'
import { useT } from '../lib/i18n'
import { useProfile } from './Sidebar'

/** Each card wears its theme's real variables, so it can never show a look the
 *  deck would not. */
export default function ThemePicker({ value, onChange }: { value: ThemeId; onChange: (id: ThemeId) => void }) {
  const t = useT()
  const profile = useProfile()
  const cards = useRef<(HTMLButtonElement | null)[]>([])

  const choose = (id: ThemeId) => {
    if (id === value) return
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (still || !document.startViewTransition) onChange(id)
    else document.startViewTransition(() => flushSync(() => onChange(id)))
  }
  const onKey = (e: React.KeyboardEvent, i: number) => {
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0
    if (!step) return
    e.preventDefault()
    const next = (i + step + THEME_IDS.length) % THEME_IDS.length
    cards.current[next]?.focus()
    choose(THEME_IDS[next])
  }

  return (
    <div role="radiogroup" aria-label={t.settingsInterface.theme} className="hb-theme-grid">
      {THEME_IDS.map((id, i) => {
        const text = t.settingsInterface.themes[id]
        const vars = { ...buildFixedVars(id), ...buildThemeVars(profile.accent, {}, id) } as React.CSSProperties
        return (
          <button key={id} ref={(el) => { cards.current[i] = el }} type="button" role="radio" aria-checked={id === value}
            tabIndex={id === value ? 0 : -1} className="hb-theme-card" onClick={() => choose(id)} onKeyDown={(e) => onKey(e, i)}>
            <span className="hb-theme-view" data-look={id} style={vars} aria-hidden>
              <span className="hb-theme-name" lang="en">{profile.name}</span>
              <span className="hb-theme-said" />
              <span className="hb-theme-reply"><i /><i /></span>
              <span className="hb-theme-field"><b /></span>
            </span>
            <span className="hb-theme-label">{text.name}</span>
            <span className="hb-theme-desc">{text.desc}</span>
          </button>
        )
      })}
    </div>
  )
}
