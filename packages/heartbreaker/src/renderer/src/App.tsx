// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react'
import { ChatContext, chatReducer, initialState, type ChatState } from './store/chat'
import { saveMessages } from './store/messageCache'
import { SettingsContext, useSettingsProvider, useSettings } from './store/settings'
import { ProfileContext } from './components/Sidebar'
import DEFAULT_PROFILE from './profile'
import { BRANDS } from './profile/brands'
import { applyTheme, selectTheme, morphTheme, deriveAccents, startPartyCycle, stopPartyCycle, isPartyCycling, black, fade, tones } from './profile/theme'
import { WARROOM_PROFILE } from './profile/warroom'
import type { AppProfile } from './profile/types'
import Layout from './components/Layout'
import NeuralBackground from './components/NeuralBackground'
import PartyActivation from './components/PartyActivation'
import LockdownActivation from './components/LockdownActivation'
import LockScreen from './components/LockScreen'
import PendingAsksTray from './components/PendingAsksTray'
import ConnectionSetupModal from './components/ConnectionSetupModal'
import { Skeleton } from './components/Skeleton'
import type { AppConfig } from './lib/types'
import { fetchSessions, fetchMessages, readHouseParty, standDownHouseParty, getLockdown } from './lib/api'
import { resolveConnection } from './lib/connection'
import { useT } from './lib/i18n'
import { useScreenLock } from './lib/useScreenLock'
import 'katex/dist/katex.min.css'
import './theme/heartbreaker.css'

/** The containment is still on. Deliberately unmissable and unclosable — the
 *  failure this guards against is the owner forgetting the server is sealed and
 *  spending an afternoon debugging "why can't I SSH in". */
function LockdownStrip({ until }: { until: number | null }) {
  const t = useT()
  return (
    <div style={{
      position: 'fixed', top: 0, left: 0, right: 0, zIndex: 9500,
      display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 10,
      height: 26, pointerEvents: 'none',
      background: `linear-gradient(180deg, ${fade(tones.lockdown, 0.9)}, ${fade(tones.lockdown, 0.55)})`,
      borderBottom: `1px solid ${fade(tones.lockdown, 0.9)}`,
      fontFamily: 'var(--font-mono)', fontSize: '0.58rem',
      letterSpacing: '0.28em', textTransform: 'uppercase', color: tones.white,
      textShadow: `0 1px 2px ${black(0.5)}`,
    }}>
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4">
        <rect x="3" y="11" width="18" height="11" rx="2" /><path d="M7 11V7a5 5 0 0 1 10 0v4" />
      </svg>
      {t.app.lockdownStripActive}
      {until && <span style={{ letterSpacing: '0.1em', textTransform: 'none' }}>{t.protocolsTab.liftsItself(until)}</span>}
    </div>
  )
}

/** The roster the lock screensaver parades, in BRANDS order. The war room is
 *  not in it — it is a mode, not an agent, and has no mark of its own. */
const SAVER_ROSTER = Object.values(BRANDS).map(b => ({
  agentId: b.agentId, name: b.name, modelNumber: b.modelNumber,
  tagline: b.tagline, accent: b.accent,
}))

function buildProfile(agentId: string): AppProfile {
  // The war room is a real profile, not an overlay — switching to it is a
  // takeover exactly like any agent. It just never appears in BRANDS (so it
  // stays out of the switcher menu).
  if (agentId === 'warroom') return WARROOM_PROFILE
  const brand = BRANDS[agentId] || BRANDS['speda']
  return { ...brand, accentHover: deriveAccents(brand.accent).bright }
}

function AppInner() {
  const [state, dispatch] = useReducer(chatReducer, initialState)
  const chatStateRef = useRef(state)
  chatStateRef.current = state
  const previousChatRef = useRef<ChatState | null>(null)
  const [partyError, setPartyError] = useState('')
  const partyExitPending = useRef(false)
  const [profile, setProfile] = useState<AppProfile>(() => {
    try {
      const saved = localStorage.getItem('speda-last-agent')
      if (saved && BRANDS[saved]) return buildProfile(saved)
    } catch { /* Storage can be disabled by the browser. */ }
    return DEFAULT_PROFILE
  })
  useEffect(() => {
    if (profile.agentId === 'warroom') return
    try { localStorage.setItem('speda-last-agent', profile.agentId) } catch { /* Optional preference. */ }
  }, [profile.agentId])
  const [arrival, setArrival] = useState<AppProfile | null>(null)
  const arrivalRef = useRef<AppProfile | null>(null)
  const [config, setConfig] = useState<AppConfig | null>(null)
  // Raised on boot when nothing (env, a build-time bake, or a prior save) chose
  // a real server — see lib/connection.ts. `firstRun` only changes the copy;
  // Settings → Account reopens the same modal with it false.
  const [connectionPrompt, setConnectionPrompt] = useState<{ firstRun: boolean } | null>(null)

  // Turkish's special-casing rules (dotless ı/İ) only apply to CSS
  // `text-transform: uppercase` — used all over the deck's FUI labels — when
  // the document's language is actually declared. Without this, every such
  // label in Turkish renders with an ASCII-only uppercase pass.
  //
  // The flip side: brand text (agent name, model number, tagline — all English
  // constants from profile/brands.ts) must NOT get those rules, or Atomix reads
  // ATOMİX and Sentinel SENTİNEL. Every element carrying brand text declares
  // lang="en" of its own; see ChatMain, Sidebar and AgentSwitcherOverlay.
  const { settings: rootSettings } = useSettings()

  // Screen lock — Ctrl+L at any moment, on launch when the owner asked for it,
  // and after an idle stretch. It renders LAST and over everything: a lock that
  // a modal or a cinematic can sit on top of is not a lock.
  const screenLock = useScreenLock()
  useEffect(() => {
    document.documentElement.lang = rootSettings.locale
  }, [rootSettings.locale])

  // ── House Party Protocol / War Room ───────────────────────────────────────
  // Three states. off: a normal agent. standby: the owner opened the war room
  // from the UI — full branded takeover (roster colour parade, warroom
  // profile) but the protocol is NOT engaged. engaged: the owner told Speda to
  // run the protocol (backend flag) — same takeover, plus live dispatch and
  // STAND DOWN. Both war-room states parade the palette through the roster's
  // colours, so the background is never a flat single hue. Entering either
  // plays the activation cinematic; leaving plays the stand-down cinematic.
  type WarMode = 'off' | 'standby' | 'engaged'
  const [warMode, setWarMode] = useState<WarMode>('off')
  const warModeRef = useRef<WarMode>('off')
  const setWar = useCallback((m: WarMode) => { warModeRef.current = m; setWarMode(m) }, [])

  const [activation, setActivation] = useState<'engage' | 'standby' | 'standdown' | null>(null)
  const activationRef = useRef(activation)
  activationRef.current = activation
  /** Where an in-flight ENTER cinematic is heading (standby vs engaged). */
  const pendingRef = useRef<WarMode>('standby')
  /** The agent to return to after stand down — the last non-warroom profile. */
  const prevAgentRef = useRef(profile.agentId)
  const profileRef = useRef(profile)
  profileRef.current = profile
  const configRef = useRef(config)
  configRef.current = config

  // Before paint, so the deck never flashes the previous theme.
  useLayoutEffect(() => { selectTheme(rootSettings.theme) }, [rootSettings.theme])

  // While the party cycle owns the palette, a profile change must not snap
  // the theme back to a single accent.
  useEffect(() => {
    if (!isPartyCycling() && !arrivalRef.current) applyTheme(profile.accent)
  }, [profile.accent])

  // Mirror each session's transcript to local storage as turns SETTLE (not on
  // every streamed chunk — cheap, and the point is durability, not liveness). A
  // finished OR errored turn flips isStreaming off, so this captures the answer
  // even when the connection dropped mid-turn and the server never saved it.
  // Read back offline by the session loader (store/messageCache).
  useEffect(() => {
    if (state.isStreaming) return
    const sid = state.activeSessionId
    if (sid == null || !state.messages.length) return
    saveMessages(configRef.current?.agentId ?? profile.agentId, sid, state.messages)
  }, [state.isStreaming, state.messages, state.activeSessionId, profile.agentId])

  useEffect(() => {
    const load = async () => {
      const resolved = await resolveConnection()
      const cfg: AppConfig = { apiBase: resolved.apiBase, apiKey: resolved.apiKey, agentId: profile.agentId }
      dispatch({ type: 'SET_CONFIG', payload: cfg })
      setConfig(cfg)
      // Never for a local dev run — it already has a working default. Otherwise,
      // nobody chose this address, so ask instead of silently sitting on it.
      if (!resolved.configured && !resolved.isDev) setConnectionPrompt({ firstRun: true })
      try {
        const sessions = await fetchSessions(cfg)
        dispatch({ type: 'SET_SESSIONS', payload: sessions })
      } catch {
        // Backend unreachable — still mark sessions "loaded" (empty) so the
        // sidebar shows "No sessions yet" instead of skeletoning forever.
        dispatch({ type: 'SET_SESSIONS', payload: [] })
      }
    }
    load()
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Settings → Account's "Edit" reopens the same modal, outside first-run.
  useEffect(() => {
    const onOpen = () => setConnectionPrompt({ firstRun: false })
    window.addEventListener('speda:connection-setup', onOpen)
    return () => window.removeEventListener('speda:connection-setup', onOpen)
  }, [])

  const handleConnectionSaved = useCallback((apiBase: string, apiKey: string) => {
    const nextConfig: AppConfig = { apiBase, apiKey, agentId: configRef.current?.agentId ?? profile.agentId }
    setConfig(nextConfig)
    dispatch({ type: 'SET_CONFIG', payload: nextConfig })
    fetchSessions(nextConfig)
      .then(s => dispatch({ type: 'SET_SESSIONS', payload: s }))
      .catch(() => dispatch({ type: 'SET_SESSIONS', payload: [] }))
  }, [profile.agentId])

  /** Point the chat store + config at `agentId` and reload its sessions. */
  const retarget = useCallback((agentId: string) => {
    const cfg: AppConfig = {
      apiBase: configRef.current?.apiBase || 'http://localhost:8000',
      apiKey: configRef.current?.apiKey || '',
      agentId,
    }
    setConfig(cfg)
    dispatch({ type: 'SET_CONFIG', payload: cfg })
    dispatch({ type: 'NEW_CHAT' })
    dispatch({ type: 'SESSIONS_LOADING' })
    fetchSessions(cfg)
      .then(s => { if (configRef.current?.agentId === agentId) dispatch({ type: 'SET_SESSIONS', payload: s }) })
      .catch(() => { if (configRef.current?.agentId === agentId) dispatch({ type: 'SET_SESSIONS', payload: [] }) })
    return cfg
  }, [])

  /** Open the war room from the UI — branded STANDBY (protocol offline). */
  const enterWarRoom = useCallback(() => {
    if (warModeRef.current !== 'off' || activationRef.current || arrivalRef.current) return
    pendingRef.current = 'standby'
    setActivation('standby')
  }, [])

  /** Backend flag engaged from a cold start — full protocol boot. */
  const engageParty = useCallback(() => {
    pendingRef.current = 'engaged'
    setActivation('engage')
  }, [])

  /** Leave the war room entirely (EXIT from standby, or STAND DOWN / flag drop
   *  from engaged). userInitiated stand-downs also clear the backend flag. */
  const exitWarRoom = useCallback((userInitiated: boolean) => {
    if (warModeRef.current === 'off' || activationRef.current) return
    if (userInitiated && warModeRef.current === 'engaged' && configRef.current) {
      if (partyExitPending.current) return
      partyExitPending.current = true
      const requestedConfig = configRef.current
      setPartyError('')
      void standDownHouseParty(requestedConfig).then(() => {
        if (configRef.current === requestedConfig && warModeRef.current !== 'off') setActivation('standdown')
      }).catch(cause => setPartyError(cause instanceof Error ? cause.message : String(cause)))
        .finally(() => { partyExitPending.current = false })
      return
    }
    setActivation('standdown')
  }, [])

  // Mid-cinematic, screen fully covered: swap the world underneath.
  const igniteActivation = useCallback(() => {
    if (activationRef.current === 'standdown') {
      stopPartyCycle()
      const prev = buildProfile(prevAgentRef.current)
      setProfile(prev)   // applyTheme effect snaps the palette back under the veil
      const restoredConfig = retarget(prev.agentId)
      const saved = previousChatRef.current
      previousChatRef.current = null
      if (saved && saved.config?.agentId === prev.agentId && saved.config.apiBase === restoredConfig.apiBase && saved.config.apiKey === restoredConfig.apiKey) {
        dispatch({ type: 'RESTORE_CHAT', payload: { ...saved, config: restoredConfig } })
        if (saved.activeSessionId != null) {
          const sid = saved.activeSessionId
          void fetchMessages(restoredConfig, sid).then(messages => {
            if (configRef.current?.agentId === prev.agentId && chatStateRef.current.activeSessionId === sid)
              dispatch({ type: 'SELECT_SESSION', payload: { sessionId: sid, messages } })
          }).catch(() => {})
        }
      }
    } else {
      // Entering the war room (standby or engaged) — same takeover either way.
      const cur = profileRef.current
      if (cur.agentId !== 'warroom') { prevAgentRef.current = cur.agentId; previousChatRef.current = chatStateRef.current }
      startPartyCycle(cur.accent)
      setProfile(WARROOM_PROFILE)
      retarget('warroom')
    }
  }, [retarget])

  const activationDone = useCallback(() => {
    const mode = activationRef.current
    setActivation(null)
    if (mode === 'standdown') setWar('off')
    else setWar(pendingRef.current)   // enter → 'standby' or 'engaged'
  }, [setWar])

  // Watch the backend flag — the protocol is engaged by TELLING Speda.
  useEffect(() => {
    if (!config) return
    let live = true
    const check = async () => {
      let engaged: boolean
      try { engaged = await readHouseParty(config) }
      catch { return } // Retain the last confirmed mode while disconnected.
      if (!live || activationRef.current || arrivalRef.current) return   // never interrupt a running cinematic
      const wm = warModeRef.current
      if (engaged && wm === 'off') engageParty()
      else if (engaged && wm === 'standby') setWar('engaged')   // escalate in place — parade already running
      else if (!engaged && wm === 'engaged') exitWarRoom(false)
    }
    check()
    const t = setInterval(check, 4000)
    return () => { live = false; clearInterval(t) }
  }, [config, engageParty, exitWarRoom, setWar])

  // Instant trigger: the House Party authorization modal fires this the moment
  // the backend accepts the passphrase, so the war room ignites without waiting
  // for the 4s poll above (which stays as the fallback / stand-down watcher).
  useEffect(() => {
    const onEngaged = () => {
      if (activationRef.current || arrivalRef.current) return
      const wm = warModeRef.current
      if (wm === 'off') engageParty()
      else if (wm === 'standby') setWar('engaged')
    }
    window.addEventListener('speda:hpp-engaged', onEngaged)
    return () => window.removeEventListener('speda:hpp-engaged', onEngaged)
  }, [engageParty, setWar])

  // ── Lockdown Protocol ─────────────────────────────────────────────────────
  // Independent of the war room: containment can be engaged while the roster is
  // mobilized or while nothing else is happening, so it gets its own flag, its
  // own cinematic, and a persistent indicator (the cinematic is one-shot; the
  // strip is how the owner knows it is STILL on).
  const [lockdown, setLockdown] = useState(false)
  const [lockUntil, setLockUntil] = useState<number | null>(null)
  const lockdownRef = useRef(false)
  const [lockCine, setLockCine] = useState<'seal' | 'release' | null>(null)
  const lockCineRef = useRef<'seal' | 'release' | null>(null)
  lockCineRef.current = lockCine

  useEffect(() => {
    if (!config) return
    let live = true
    const check = async () => {
      const state = await getLockdown(config)
      if (!live || lockCineRef.current) return   // never interrupt a running cinematic
      if (!state.reachable) return   // no answer is not an all-clear: keep the last confirmed state
      setLockUntil(state.until ?? null)
      if (state.engaged && !lockdownRef.current) setLockCine('seal')
      else if (!state.engaged && lockdownRef.current) setLockCine('release')
    }
    check()
    const t = setInterval(check, 4000)
    return () => { live = false; clearInterval(t) }
  }, [config])

  // Instant trigger from the authorization modal, so the seal plays immediately
  // rather than up to 4s later on the poll above.
  useEffect(() => {
    const onEngaged = () => { if (!lockCineRef.current && !lockdownRef.current) setLockCine('seal') }
    window.addEventListener('speda:lockdown-engaged', onEngaged)
    return () => window.removeEventListener('speda:lockdown-engaged', onEngaged)
  }, [])

  const lockIgnite = useCallback(() => {
    const sealing = lockCineRef.current === 'seal'
    lockdownRef.current = sealing
    setLockdown(sealing)
  }, [])

  // The welcome screen reveals its own identity; only the palette waits.
  useEffect(() => {
    if (!arrival) return
    const from = getComputedStyle(document.documentElement).getPropertyValue('--hb-cyan').trim()
    const timer = window.setTimeout(() => {
      if (!isPartyCycling()) {
        void morphTheme(from || arrival.accent, arrival.accent, 700)
      }
    }, 900)
    const done = window.setTimeout(() => {
      arrivalRef.current = null
      setArrival(null)
    }, 1700)
    return () => { clearTimeout(timer); clearTimeout(done) }
  }, [arrival])

  const switchAgent = useCallback((agentId: string) => {
    if (arrivalRef.current || activationRef.current || agentId === profileRef.current.agentId) return
    if (agentId !== 'warroom' && warModeRef.current !== 'off') {
      prevAgentRef.current = agentId
      exitWarRoom(true)
      return
    }
    const next = buildProfile(agentId)
    if (agentId !== 'warroom') prevAgentRef.current = agentId
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setProfile(next)
      retarget(next.agentId)
      return
    }
    arrivalRef.current = next
    setArrival(next)
    setProfile(next)
    retarget(next.agentId)
  }, [retarget, exitWarRoom])

  // Built once and rendered in BOTH returns: the deck spends its first moments
  // on the boot skeleton, and a lock that only appears after the connection
  // resolves is a lock with a window in it.
  const lockOverlay = screenLock.locked ? (
    <LockScreen
      agent={{
        agentId: profile.agentId, name: profile.name, modelNumber: profile.modelNumber,
        tagline: profile.tagline, accent: profile.accent,
      }}
      agents={SAVER_ROSTER}
      dwellMs={rootSettings.lockSaverDwellMs}
      hasPasscode={screenLock.hasPasscode}
      screensaverSeconds={rootSettings.lockScreensaverSeconds}
      onUnlock={screenLock.unlock}
    />
  ) : null

  if (!config) {
    return (
      <div style={{
        height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center',
        background: 'var(--bg-primary)',
      }}>
        <div style={{ width: 220, display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Skeleton height={16} width="70%" />
          <Skeleton height={10} width="45%" />
        </div>
        {lockOverlay}
      </div>
    )
  }

  return (
    <ChatContext.Provider value={{ state, dispatch }}>
      <ProfileContext.Provider value={profile}>
        <NeuralBackground agentId={profile.agentId} />
        {/* HudFrame (the fixed top telemetry strip) is deliberately NOT mounted.
            Every readout it carried — host, link state, RTT, tool count, active
            model, session count — now lives in the deck's telemetry column,
            where it is readable rather than 10px tall, and the clock is on the
            welcome screen. It also drew corner brackets, which the design
            contract bans. The component is kept on disk for reference. */}
        <Layout
          profile={profile}
          config={config}
          switchAgent={switchAgent}
          partyEngaged={warMode === 'engaged'}
          inWarRoom={warMode !== 'off'}
          onEnterWarRoom={enterWarRoom}
          onExitWarRoom={() => exitWarRoom(true)}
        />
        <PendingAsksTray config={config} />
        {partyError && <div role="alert" className="hb-room-error" style={{ position: 'fixed', bottom: 20, left: 20, zIndex: 10060, background: 'var(--hb-base)' }}>{partyError}</div>}
        {connectionPrompt && (
          <ConnectionSetupModal
            initialApiBase={config.apiBase}
            initialApiKey={config.apiKey}
            firstRun={connectionPrompt.firstRun}
            onClose={() => setConnectionPrompt(null)}
            onSaved={handleConnectionSaved}
          />
        )}
        {lockdown && <LockdownStrip until={lockUntil} />}
        {activation && (
          <PartyActivation mode={activation} onIgnite={igniteActivation} onDone={activationDone} />
        )}
        {lockCine && (
          <LockdownActivation mode={lockCine} onIgnite={lockIgnite} onDone={() => setLockCine(null)} />
        )}
        {lockOverlay}
      </ProfileContext.Provider>
    </ChatContext.Provider>
  )
}

export default function App() {
  const settingsCtx = useSettingsProvider()
  return (
    <SettingsContext.Provider value={settingsCtx}>
      <AppInner />
    </SettingsContext.Provider>
  )
}
