import { useEffect, useLayoutEffect, useReducer, useState } from 'react'
import LockScreen from '../src/renderer/src/components/LockScreen'
import Layout from '../src/renderer/src/components/Layout'
import NeuralBackground from '../src/renderer/src/components/NeuralBackground'
import { ProfileContext } from '../src/renderer/src/components/Sidebar'
import { BRANDS } from '../src/renderer/src/profile/brands'
import { applyTheme, deriveAccents, isThemeId, selectTheme } from '../src/renderer/src/profile/theme'
import { ChatContext, chatReducer, initialState } from '../src/renderer/src/store/chat'
import { SettingsContext, useSettingsProvider } from '../src/renderer/src/store/settings'
import type { AppConfig, ChatMessage } from '../src/renderer/src/lib/types'
import { mapReview, workspaceTour } from './sidePaneDemoData'

const query = new URLSearchParams(window.location.hash.slice(1))
const buildProfile = (id: string) => {
  const brand = BRANDS[id] ?? BRANDS.speda
  return { ...brand, accentHover: deriveAccents(brand.accent).bright }
}
const firstProfile = buildProfile(query.get('agent') || 'speda')
const view = query.get('view') || 'welcome'
const asked = query.get('theme')
const firstConfig: AppConfig = { apiBase: `${window.location.origin}/__side-pane`, apiKey: 'side-pane-demo', agentId: firstProfile.agentId }
const messages: ChatMessage[] = [
  { id: 'q', role: 'user', content: 'Yarınki sunum için neler hazır, neler eksik?', tools: [], isStreaming: false, isError: false },
  { id: 'a', role: 'assistant', tools: [], subagents: [workspaceTour, mapReview], isStreaming: false, isError: false,
    content: '## Sunum durumu\n\nSlaytların **on ikisi hazır**. Eksik olan tek bölüm bütçe; Sentinel rakamları [dün gece](https://example.com) güncelledi.\n\n- Açılış ve ürün turu tamam\n- `butce.xlsx` son hâliyle eklenecek\n\n| Bölüm | Durum |\n| --- | --- |\n| Açılış | Hazır |\n| Bütçe | Bekliyor |\n\n```python\ntoplam = sum(k.tutar for k in kalemler)  # TRY\nprint(f"{toplam:,.2f}")\n```\n\n> Prova için saat 16.00 uygun görünüyor.',
    files: [{ name: 'sunum.pptx', title: 'Yarınki sunum', kind: 'PPTX', size: 482_000, url: '/files/workspace-brief.pdf' }] },
  { id: 'q2', role: 'user', content: 'Harika, bütçeyi de ekle.', tools: [], isStreaming: false, isError: false },
]
const step = (id: string, result: string) => ({ id, name: 'collaborate', display_name: 'Collaborate', result, afterChars: 0 })
const room: ChatMessage[] = [
  messages[0],
  { id: 'r1', role: 'assistant', speaker: 'scourge', roomSequence: 2, createdAt: '2026-12-27T15:40:00Z', isStreaming: false, isError: false,
    tools: [step('t1', '{"status": "queued"}'), step('t2', '{"status": "queued"}')], content: "Optimus'a soruyu ilettim; `butce.xlsx` dosyasını depodan doğrulayacak." },
  { id: 'r2', role: 'assistant', roomNotice: { action: 'invite', agent_id: 'optimus' }, content: '', tools: [], isStreaming: false, isError: false },
  { id: 'r3', role: 'assistant', speaker: 'optimus', roomSequence: 4, createdAt: '2026-12-27T15:40:00Z', isStreaming: false, isError: false, tools: [], content: 'Doğruladım, dosya güncel.' },
]
const sessions = ['Yarınki sunum', 'Haftalık bütçe', 'Sunucu bakımı', 'Tatil planı'].map((title, i) => ({ id: i + 1, title, started_at: '2026-12-27T09:00:00Z' }))

const roster = Object.values(BRANDS)

export default function ThemePreview() {
  const store = useSettingsProvider()
  const [profile, setProfile] = useState(firstProfile)
  const [config, setConfig] = useState(firstConfig)
  const theme = isThemeId(asked) && store.settings.theme === 'stark' ? asked : store.settings.theme
  useLayoutEffect(() => { selectTheme(theme); applyTheme(profile.accent) }, [theme, profile])
  const [state, dispatch] = useReducer(chatReducer, {
    ...initialState, config: firstConfig, sessionsLoaded: true, sessions,
    activeSessionId: view === 'chat' || view === 'room' ? 1 : null, messages: view === 'chat' ? messages : view === 'room' ? room : [],
  })
  const switchAgent = (id: string) => {
    const next = { ...config, agentId: id }
    setProfile(buildProfile(id)); setConfig(next); dispatch({ type: 'SET_CONFIG', payload: next })
  }
  useEffect(() => {
    document.documentElement.lang = 'tr'
    if (view === 'agents') { const id = setTimeout(() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', altKey: true })), 300); return () => clearTimeout(id) }
    if (view !== 'settings' && view !== 'news' && view !== 'agentmenu') return
    const click = (match: RegExp) => [...document.querySelectorAll('button')].find((b) => match.test(b.title || b.getAttribute('aria-label') || b.textContent || ''))?.click()
    if (view === 'news') { const id = setTimeout(() => click(/^Haberler/), 300); return () => clearTimeout(id) }
    if (view === 'agentmenu') { const id = setTimeout(() => click(/^Ajanı değiştir/), 300); return () => clearTimeout(id) }
    const steps = [/Ahmet Erol/, /^Ayarlar/, /^Arayüz/].map((label, i) => setTimeout(() => click(label), 200 + i * 300))
    return () => steps.forEach(clearTimeout)
  }, [])
  return (
    <SettingsContext.Provider value={{ ...store, settings: { ...store.settings, theme, model: 'demo', sidebarOpen: view !== 'telemetry', telemetryOpen: view === 'telemetry' } }}>
      <ChatContext.Provider value={{ state, dispatch }}>
        <ProfileContext.Provider value={profile}>
          <NeuralBackground agentId={profile.agentId} />
          <Layout profile={profile} config={config} switchAgent={switchAgent} partyEngaged={false}
            inWarRoom={false} onEnterWarRoom={() => {}} onExitWarRoom={() => {}} />
          {(view === 'lock' || view === 'saver') && <LockScreen agent={profile} agents={[profile, ...roster.filter((b) => b.agentId !== profile.agentId)]}
            dwellMs={6000} hasPasscode screensaverSeconds={view === 'saver' ? 0.2 : 0} onUnlock={async () => false} />}
        </ProfileContext.Provider>
      </ChatContext.Provider>
    </SettingsContext.Provider>
  )
}
