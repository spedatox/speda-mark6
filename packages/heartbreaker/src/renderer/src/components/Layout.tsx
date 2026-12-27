// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useCallback, useState, useEffect, useRef, type ReactNode } from 'react'
import { SidePaneProvider, SidePaneDivider, sidePaneStyle } from './SidePane'
import type { AppProfile } from '../profile/types'
import type { AppConfig } from '../lib/types'
import { useChatContext } from '../store/chat'
import { useSettings } from '../store/settings'
import { useIsMobile, useViewportMatch } from '../lib/useIsMobile'
import { fetchMessages } from '../lib/api'
import { loadMessages, saveMessages } from '../store/messageCache'
import Sidebar, { NEWS_ICON } from './Sidebar'
import Header, { DeckRail } from './Header'
import ChatMain from './ChatMain'
import SettingsModal from './SettingsModal'
import SystemsBoard from './SystemsBoard'
import TelemetryColumn from './TelemetryColumn'
import CommsTray from './CommsTray'
import PartyRosterStrip from './PartyRosterStrip'
import RosterModelWindow from './RosterModelWindow'
import AgentSwitcherOverlay from './AgentSwitcherOverlay'
import HousePartyModal from './HousePartyModal'
import LockdownModal from './LockdownModal'
import SkyfallCountdown from './SkyfallCountdown'
import ProjectsView from './ProjectsView'
import NewsDesk, { NEWS_AGENT, NewsListen, newsDay } from './NewsDesk'
import { useNewsDesk } from '../lib/news'
import { useT } from '../lib/i18n'
import { useProjectNavigation } from '../lib/useProjectNavigation'
import type { SkyfallArm } from '../lib/api'
import { fade, tones } from '../profile/theme'

interface LayoutProps {
  profile: AppProfile
  config: AppConfig
  switchAgent: (agentId: string) => void
  /** War room live — App.tsx owns the state + cinematic takeover. `inWarRoom`
   *  is true in BOTH standby and engaged; `partyEngaged` narrows it to the
   *  engaged protocol. The Layout just shows the roster strip + config window
   *  and hands the enter/exit intents back up. */
  partyEngaged: boolean
  inWarRoom: boolean
  onEnterWarRoom: () => void
  onExitWarRoom: () => void
}

export default function Layout(props: LayoutProps) {
  return <SidePaneProvider key={props.config.apiBase}>{({ pane, visible, restore, width, setWidth }) =>
    <Deck {...props} pane={pane} paneVisible={visible} restorePane={restore} paneWidth={width} setPaneWidth={setWidth} />
  }</SidePaneProvider>
}

function Deck({
  profile, config, switchAgent, partyEngaged, inWarRoom, onEnterWarRoom, onExitWarRoom, pane, paneVisible, restorePane, paneWidth, setPaneWidth,
}: LayoutProps & { pane: ReactNode; paneVisible: boolean; restorePane?: () => void; paneWidth: number; setPaneWidth: (width: number) => void }) {
  const { state, dispatch } = useChatContext()
  const viewRef = useRef(state)
  viewRef.current = state
  const { settings, update } = useSettings()
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [boardOpen, setBoardOpen] = useState(false)
  const [commsOpen, setCommsOpen] = useState(false)
  // Voice mode is desktop-only: the orb takeover assumes room the phone layout
  // does not have, and the composer would be under the keyboard anyway.
  const [voiceOpen, setVoiceOpen] = useState(false)
  const [switcherOpen, setSwitcherOpen] = useState(false)
  // ROSTER CORES model-config window — only meaningful inside the war room.
  const [coresOpen, setCoresOpen] = useState(false)
  // House Party authorization modal — opened when Speda emits the hpp-warning
  // marker (via the in-chat trigger's `speda:hpp-authorize` event).
  const [hppAuth, setHppAuth] = useState<{ objective?: string } | null>(null)
  useEffect(() => {
    const onAuth = (e: Event) => {
      const detail = (e as CustomEvent).detail || {}
      setHppAuth({ objective: detail.objective || undefined })
    }
    window.addEventListener('speda:hpp-authorize', onAuth)
    return () => window.removeEventListener('speda:hpp-authorize', onAuth)
  }, [])

  // Lockdown authorization modal. Two ways in, one modal: the Protocols tab
  // opens it directly (setLockAuth below), and an agent asking for authorization
  // mid-chat raises the same event House Party uses.
  const [lockAuth, setLockAuth] = useState<{ reason?: string } | null>(null)
  // Skyfall arming, from EITHER route: Speda's tool raises the SSE event that
  // ChatMain forwards here, and the settings pane dispatches the identical
  // event after arming from the project list. One listener, one screen, so
  // there is no second path that could skip the countdown.
  const [skyfallArm, setSkyfallArm] = useState<SkyfallArm | null>(null)
  useEffect(() => {
    const onAuth = (e: Event) => {
      const detail = (e as CustomEvent).detail || {}
      setLockAuth({ reason: detail.reason || undefined })
    }
    const onArm = (e: Event) => setSkyfallArm((e as CustomEvent).detail as SkyfallArm)
    window.addEventListener('speda:lockdown-authorize', onAuth)
    window.addEventListener('speda:skyfall-arm', onArm as EventListener)
    return () => {
      window.removeEventListener('speda:lockdown-authorize', onAuth)
      window.removeEventListener('speda:skyfall-arm', onArm as EventListener)
    }
  }, [])

  // Esc leaves voice mode. Registered before the agent-switcher handler below
  // so the mode is what Esc closes while it is the thing on screen.
  useEffect(() => {
    if (!voiceOpen) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setVoiceOpen(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [voiceOpen])

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.altKey && e.key.toLowerCase() === 'a') {
        e.preventDefault()
        setSwitcherOpen(v => !v)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  // The right telemetry column. Permanent by default — it is the glanceable
  // half of the Systems Board — but collapsible from the rail, because two
  // 280px columns is a lot of horizontal room on a laptop.
  // The news desk, like the projects surface below, replaces the chat column. It
  // needs the telemetry column's room for the open story.
  const [newsAt, setNewsAt] = useState<{ topicId: number | null } | null>(null)
  const news = useNewsDesk(config)
  const { news: newsText, projects: { nav: projectsText } } = useT()
  const telemetryOpen = !paneVisible && !newsAt && settings.telemetryOpen !== false

  const isMobile = useIsMobile()
  const narrowDeck = useViewportMatch('(max-width: 1100px)')
  const useSidebarDrawer = isMobile || (paneVisible && narrowDeck)
  // Rail geometry, stated once: five 44px tiles on 8px gaps, one of which
  // (war room) hides inside the war room itself.
  const railTiles = (inWarRoom ? 4 : 5) - (paneVisible || newsAt ? 1 : 0)
  const railWidth = railTiles * 44 + (railTiles - 1) * 8
  // Mobile drawer state is session-local and starts closed — the drawer only
  // ever opens from an explicit tap on the header menu button.
  const [drawerOpen, setDrawerOpen] = useState(false)

  const sidebarOpen = settings.sidebarOpen

  // True only while a just-selected session has NO local cache to show
  // meanwhile — lets ChatMain skeleton the transcript instead of flashing the
  // "new chat" welcome screen for a conversation that already has history.
  const [historyLoading, setHistoryLoading] = useState(false)

  // The projects surface replaces the chat column rather than floating over it:
  // it is a place you go, not a dialog you dismiss, and the sidebar stays put so
  // the conversation list is still one click away. `null` = the chat view.
  const [projectsAt, setProjectsAt] = useState<{ projectId: number | null } | null>(null)

  const handleSelectSession = useCallback(async (sessionId: number, projectId?: number | null, agentIdOverride?: string) => {
    const expectedViewEpoch = viewRef.current.viewEpoch + (viewRef.current.activeSessionId === sessionId ? 0 : 1)
    setDrawerOpen(false)
    setProjectsAt(null)
    setNewsAt(null)
    setPendingAsk(null)
    const effectiveAgentId = agentIdOverride || config.agentId
    const effectiveConfig: AppConfig = { ...config, agentId: effectiveAgentId }
    // Show the cached transcript instantly (also the offline fallback), then let
    // the server refresh it. If the fetch fails (no network), the cache stays.
    const cached = loadMessages(effectiveAgentId, sessionId)
    dispatch({ type: 'SELECT_SESSION', payload: { sessionId, messages: cached ?? [], projectId } })
    if (!cached) setHistoryLoading(true)
    try {
      const messages = await fetchMessages(effectiveConfig, sessionId)
      // Server is authoritative when it actually returned the turn; if it came
      // back empty but we have a cached copy (e.g. an answer lost to a mid-turn
      // restart), keep showing the cache rather than blanking the view.
      if (messages.length || !cached) {
        dispatch({ type: 'SELECT_SESSION', payload: { sessionId, messages, projectId, expectedViewEpoch } })
        if (messages.length) saveMessages(effectiveAgentId, sessionId, messages)
      }
    } catch { /* offline — keep the cached transcript already shown */ }
    finally { setHistoryLoading(false) }
  }, [config, dispatch])

  useProjectNavigation(config, handleSelectSession)

  useEffect(() => {
    const onOpenChat = async (e: Event) => {
      const custom = e as CustomEvent<{ agentId: string; sessionId?: number }>
      const { agentId, sessionId } = custom.detail || {}
      if (!agentId) return
      if (agentId !== config.agentId) {
        await switchAgent(agentId)
      }
      if (sessionId != null) {
        await handleSelectSession(sessionId, undefined, agentId)
      }
    }
    window.addEventListener('speda:open-chat', onOpenChat)
    return () => window.removeEventListener('speda:open-chat', onOpenChat)
  }, [config.agentId, switchAgent, handleSelectSession])

  const handleNewChat = useCallback(() => {
    setDrawerOpen(false)
    setProjectsAt(null)
    setNewsAt(null)
    setPendingAsk(null)
    // No projectId — New chat from the sidebar is always a LOOSE chat, even
    // while a project is open. Inheriting the open project here is how a
    // workspace's standing instructions end up on an unrelated conversation.
    dispatch({ type: 'NEW_CHAT' })
  }, [dispatch])

  /** New chat bound to a project — the only path that carries a projectId. */
  const handleNewProjectChat = useCallback((projectId: number) => {
    setDrawerOpen(false)
    setProjectsAt(null)
    dispatch({ type: 'NEW_CHAT', payload: { projectId } })
  }, [dispatch])

  // A question about a story opens a new chat with Friday. Switching agents takes
  // a moment, so the message waits here until that chat is the one on screen.
  const [pendingAsk, setPendingAsk] = useState<string | null>(null)
  const askFriday = (message: string) => {
    setNewsAt(null)
    setPendingAsk(message)
    if (config.agentId === NEWS_AGENT) dispatch({ type: 'NEW_CHAT' })
    else switchAgent(NEWS_AGENT)
  }

  return (
    <div className={paneVisible ? 'hb-side-pane-layout' : undefined}
      style={{ ...sidePaneStyle(paneWidth), position: 'relative', display: 'flex', height: '100%', overflow: 'hidden', background: 'transparent' }}>
      {/* Mobile drawer backdrop — full glassmorphic blur sheet; tap to dismiss */}
      {useSidebarDrawer && drawerOpen && (
        <div
          onClick={() => setDrawerOpen(false)}
          style={{
            position: 'fixed', inset: 0, zIndex: 9000,
            background: fade(tones.inkNight, 0.45),
            backdropFilter: 'var(--hb-holo-blur)',
            WebkitBackdropFilter: 'var(--hb-holo-blur)',
            animation: 'fadeIn 0.2s ease both',
          }}
        />
      )}

      <Sidebar
        profile={profile}
        config={config}
        isOpen={useSidebarDrawer ? drawerOpen : sidebarOpen}
        mobile={useSidebarDrawer}
        onSelectSession={handleSelectSession}
        onToggle={() => (useSidebarDrawer ? setDrawerOpen(false) : update({ sidebarOpen: !sidebarOpen }))}
        onNewChat={handleNewChat}
        onOpenSettings={() => { setDrawerOpen(false); setSettingsOpen(true) }}
        switchAgent={switchAgent}
        onOpenProjects={(projectId) => {
          setDrawerOpen(false)
          setNewsAt(null)
          setProjectsAt({ projectId: projectId ?? null })
        }}
        projectsOpen={projectsAt !== null}
        news={{ at: newsAt, topics: news.desk?.topics ?? [], onOpen: topicId => { setDrawerOpen(false); setProjectsAt(null); setNewsAt({ topicId }) } }}
      />

      {/* The chat column. Inset on all four sides so it reads as an island
          floating on the void rather than a pane bolted to the window edge —
          the telemetry column supplies its own right margin, so this one only
          closes the gap when the column is folded away. */}
      <div className="hb-column" style={{
        flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden', minWidth: 0,
        margin: isMobile ? 0 : `20px ${telemetryOpen ? 0 : 20}px 20px 0`,
      }}>
        <Header
          config={config}
          sidebarOpen={useSidebarDrawer ? false : sidebarOpen}
          onToggleSidebar={() => (useSidebarDrawer ? setDrawerOpen(true) : update({ sidebarOpen: !sidebarOpen }))}
          // The rail floats over this row's right end when the telemetry column
          // is folded away; while it is open the column already holds that
          // space, so the title row needs none.
          onRestorePane={restorePane}
          railClearance={isMobile || telemetryOpen ? 0 : railWidth}
          heading={newsAt ? {
            title: newsText.title,
            detail: news.desk ? newsDay(news.desk.today, settings.locale) : undefined,
            action: <NewsListen config={config} desk={news.desk} />,
          } : undefined}
        />
        {inWarRoom && (
          <PartyRosterStrip
            config={config}
            engaged={partyEngaged}
            onExit={onExitWarRoom}
            onOpenConfig={() => setCoresOpen(true)}
          />
        )}
        {newsAt ? (
          <NewsDesk
            config={config}
            desk={news.desk}
            offline={news.offline}
            reload={news.reload}
            topicId={newsAt.topicId}
            onTopic={topicId => setNewsAt({ topicId })}
            onAsk={askFriday}
          />
        ) : projectsAt ? (
          <ProjectsView
            config={config}
            locale={settings.locale}
            initialProjectId={projectsAt.projectId}
            onClose={() => setProjectsAt(null)}
            onOpenChat={(sessionId, projectId) => handleSelectSession(sessionId, projectId)}
            onNewChat={handleNewProjectChat}
          />
        ) : null}
        {/* Kept mounted behind the other screens, so an unsent draft survives a visit to them. */}
        <div className={newsAt || projectsAt ? 'hb-away' : undefined} style={{ display: newsAt || projectsAt ? 'none' : 'contents' }}>
          <ChatMain
            config={config}
            onSelectSession={handleSelectSession}
            voiceOpen={voiceOpen && !isMobile}
            onCloseVoice={() => setVoiceOpen(false)}
            partyEngaged={partyEngaged}
            historyLoading={historyLoading}
            firstMessage={config.agentId === NEWS_AGENT ? pendingAsk : null}
            onFirstMessageSent={() => setPendingAsk(null)}
          />
        </div>
        {isMobile && !inWarRoom && (
          <nav className="hb-tabs" aria-label={newsText.tabs}>
            {([
              [newsText.chat, 'M20 11.5a7.5 7.5 0 0 1-11 6.6L4 19.5l1.4-4.4A7.5 7.5 0 1 1 20 11.5z', !newsAt && !projectsAt, () => { setNewsAt(null); setProjectsAt(null) }],
              [newsText.title, NEWS_ICON, !!newsAt, () => { setProjectsAt(null); setNewsAt({ topicId: null }) }],
              [projectsText, 'M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z', !!projectsAt && !newsAt, () => { setNewsAt(null); setProjectsAt({ projectId: null }) }],
              [newsText.systems, 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z', false, () => setBoardOpen(true)],
            ] as const).map(([label, icon, on, go]) => (
              <button key={label} aria-label={label} aria-current={on ? 'page' : undefined} onClick={go}>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={icon} /></svg>
              </button>
            ))}
          </nav>
        )}
      </div>

      {paneVisible && <SidePaneDivider width={paneWidth} setWidth={setPaneWidth} />}
      {pane}

      {/* Right island — telemetry. Starts below the rail's row so the floating
          tiles clear it, exactly as the deck has it. */}
      {!isMobile && telemetryOpen && (
        <div style={{ display: 'flex', flexDirection: 'column', paddingTop: 84 }}>
          <TelemetryColumn config={config} agentId={profile.agentId} open />
        </div>
      )}

      {/* The mode switches — floated over the deck, above the telemetry column */}
      {!isMobile && (
        <DeckRail
          boardOpen={boardOpen}
          onToggleBoard={() => setBoardOpen(v => !v)}
          commsOpen={commsOpen}
          onToggleComms={() => setCommsOpen(v => !v)}
          voiceOpen={voiceOpen}
          onToggleVoice={() => setVoiceOpen(v => !v)}
          telemetryOpen={telemetryOpen}
          onToggleTelemetry={paneVisible || newsAt ? undefined : () => update({ telemetryOpen: !telemetryOpen })}
          rightInset={paneVisible ? 'calc(40px + var(--hb-side-pane-width) + var(--hb-side-pane-divider-width))' : undefined}
          inWarRoom={inWarRoom}
          onOpenWarRoom={onEnterWarRoom}
        />
      )}

      {boardOpen && <SystemsBoard config={config} onClose={() => setBoardOpen(false)} />}
      {commsOpen && <CommsTray config={config} onClose={() => setCommsOpen(false)} />}
      {coresOpen && inWarRoom && <RosterModelWindow config={config} onClose={() => setCoresOpen(false)} />}
      {settingsOpen && (
        <SettingsModal
          config={config}
          onClose={() => setSettingsOpen(false)}
          onEngageLockdown={() => setLockAuth({})}
        />
      )}
      {hppAuth && (
        <HousePartyModal
          config={config}
          objective={hppAuth.objective}
          onClose={() => setHppAuth(null)}
          onEngaged={() => window.dispatchEvent(new CustomEvent('speda:hpp-engaged'))}
        />
      )}
      {lockAuth && (
        <LockdownModal
          config={config}
          reason={lockAuth.reason}
          onClose={() => setLockAuth(null)}
          onEngaged={() => window.dispatchEvent(new CustomEvent('speda:lockdown-engaged'))}
        />
      )}
      {/* Above the settings window on purpose: the owner can arm from the
          Protocols pane and the countdown must not open behind the pane they
          armed it from. */}
      {skyfallArm && (
        <SkyfallCountdown
          config={config}
          arm={skyfallArm}
          onClose={() => setSkyfallArm(null)}
        />
      )}
      {switcherOpen && (
        <AgentSwitcherOverlay
          currentAgentId={profile.agentId}
          onSelect={(id) => {
            switchAgent(id)
            setSwitcherOpen(false)
          }}
          onClose={() => setSwitcherOpen(false)}
        />
      )}
    </div>
  )
}
