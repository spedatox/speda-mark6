// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useCallback, useEffect, useRef, useState } from 'react'
import LockScreensaver, { AgentCard, useAgentLook } from './LockScreensaver'
import type { SaverAgent } from './LockScreensaver'
import { useT } from '../lib/i18n'
import AgentMark from './AgentMark'

/**
 * SCREEN LOCK — the deck sealed behind a passcode.
 *
 * Covers everything, takes every key, and is not closable: the only ways out
 * are the right passcode or quitting the app. Ctrl+L raises it, and (when the
 * owner asks for it) so does opening the app and going idle.
 *
 * The time is deliberately NOT here — the screensaver carries it, and a lock
 * screen you are looking at is one you are about to answer, not consult.
 *
 * After `screensaverSeconds` of nothing, the keypad fades and the screensaver
 * takes the screen. Any input brings the keypad straight back — the screensaver
 * is a state of this screen, not a second screen stacked on top of it, so there
 * is never a moment where a keystroke goes somewhere the owner cannot see.
 *
 * The look is theme/lock.css, one design per theme.
 */

export default function LockScreen({ agent, agents, dwellMs, hasPasscode, screensaverSeconds, onUnlock }: {
  /** Whoever the deck was on when it locked — the keypad states that agent.
   *  Not the house brand: locking mid-conversation with Scourge and coming
   *  back to a Speda screen loses your place. */
  agent: SaverAgent
  /** The roster the screensaver parades. Striker passes its single agent. */
  agents: SaverAgent[]
  /** How long each agent holds before dissolving into the next. */
  dwellMs: number
  /** False when no passcode was ever set — the screen is then a privacy veil
   *  that any keypress lifts, and it says so rather than pretending. */
  hasPasscode: boolean
  /** Idle seconds before the screensaver takes over. 0 disables it. */
  screensaverSeconds: number
  /** Resolves true when the passcode is right. */
  onUnlock: (passcode: string) => Promise<boolean>
}) {
  const t = useT()
  const look = useAgentLook(agent.accent)
  const [entry, setEntry] = useState('')
  const [wrong, setWrong] = useState(false)
  const [saver, setSaver] = useState(false)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const idleRef = useRef<number | undefined>(undefined)

  /** Restart the idle countdown; leave the screensaver if it had started. */
  const stir = useCallback(() => {
    setSaver(false)
    window.clearTimeout(idleRef.current)
    if (screensaverSeconds > 0) {
      idleRef.current = window.setTimeout(() => setSaver(true), screensaverSeconds * 1000)
    }
  }, [screensaverSeconds])

  useEffect(() => {
    stir()
    return () => window.clearTimeout(idleRef.current)
  }, [stir])

  const submit = async () => {
    if (!hasPasscode) { await onUnlock(''); return }
    if (!entry) return
    const ok = await onUnlock(entry)
    if (ok) return
    setWrong(true)
    setEntry('')
    window.setTimeout(() => setWrong(false), 520)
  }
  // The window listener below is armed once, so it would otherwise close over
  // the first render's `submit` and forever compare an empty passcode.
  const submitRef = useRef(submit)
  submitRef.current = submit

  // The lock owns the keyboard while it is up. Everything underneath — the
  // composer, the switcher's arrow keys, Ctrl+L itself — must not see a thing.
  //
  // Enter is answered HERE rather than on the input's own onKeyDown. The field
  // is read-only when no passcode is set, and a screen whose whole instruction
  // is "press Enter" cannot afford for Enter to depend on which element the
  // focus happens to be sitting on.
  useEffect(() => {
    const swallow = (e: KeyboardEvent) => {
      stir()
      if (e.key === 'Escape' || (e.ctrlKey && e.key.toLowerCase() === 'l')) {
        e.preventDefault()
        e.stopPropagation()
        return
      }
      if (e.key === 'Enter') {
        e.preventDefault()
        e.stopPropagation()
        void submitRef.current()
        return
      }
      inputRef.current?.focus()
    }
    window.addEventListener('keydown', swallow, true)
    return () => window.removeEventListener('keydown', swallow, true)
  }, [stir])

  useEffect(() => { if (!saver) inputRef.current?.focus() }, [saver])


  const label = hasPasscode ? t.lockScreen.enterPasscode : t.lockScreen.pressEnter
  return (
    <div
      className="lk"
      style={look}
      onMouseMove={stir}
      onMouseDown={() => { stir(); inputRef.current?.focus() }}
      onWheel={stir}
    >
      {saver ? (
        <LockScreensaver agents={agents} dwellMs={dwellMs} lockedLabel={t.lockScreen.locked} />
      ) : (
        <div className="lk-page lk-pad">
          <AgentMark agentId={agent.agentId} finish="flat" className="hb-ghost" />
          <div aria-hidden className="lk-wash" />
          <div aria-hidden className="lk-sweep"><i /></div>
          <div className="lk-stage">
            <AgentCard agent={agent} animate={false} />
            <span className="lk-word">{t.lockScreen.locked}</span>
            <div className={wrong ? 'lk-entry lk-wrong' : 'lk-entry'}>
              <div className="lk-field">
                {/* Mark I types into a terminal line; the real field lies over it. */}
                <span aria-hidden className="lk-echo">{label}: {'*'.repeat(entry.length)}<i /></span>
                <input
                  ref={inputRef}
                  type="password"
                  autoFocus
                  value={entry}
                  readOnly={!hasPasscode}
                  onChange={e => { setEntry(e.target.value); stir() }}
                  placeholder={label}
                  aria-label={t.lockScreen.enterPasscode}
                />
                <span className="lk-hint" role="status">
                  {wrong ? t.lockScreen.wrong : hasPasscode ? t.lockScreen.hint : t.lockScreen.noPasscode}
                </span>
              </div>
              <button onClick={() => void submit()} className="lk-open glass-round">{t.lockScreen.unlock}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
