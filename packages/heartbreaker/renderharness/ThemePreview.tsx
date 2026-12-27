import { useEffect, useLayoutEffect, useReducer } from 'react'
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
const brand = BRANDS[query.get('agent') || 'speda'] ?? BRANDS.speda
const profile = { ...brand, accentHover: deriveAccents(brand.accent).bright }
const view = query.get('view') || 'welcome'
const asked = query.get('theme')
const config: AppConfig = { apiBase: `${window.location.origin}/__side-pane`, apiKey: 'side-pane-demo', agentId: brand.agentId }
const messages: ChatMessage[] = [
  { id: 'q', role: 'user', content: 'Yarınki sunum için neler hazır, neler eksik?', tools: [], isStreaming: false, isError: false },
  { id: 'a', role: 'assistant', tools: [], subagents: [workspaceTour, mapReview], isStreaming: false, isError: false,
    content: '## Sunum durumu\n\nSlaytların **on ikisi hazır**. Eksik olan tek bölüm bütçe; Sentinel rakamları [dün gece](https://example.com) güncelledi.\n\n- Açılış ve ürün turu tamam\n- `butce.xlsx` son hâliyle eklenecek\n\n| Bölüm | Durum |\n| --- | --- |\n| Açılış | Hazır |\n| Bütçe | Bekliyor |\n\n```python\ntoplam = sum(k.tutar for k in kalemler)  # TRY\nprint(f"{toplam:,.2f}")\n```\n\n> Prova için saat 16.00 uygun görünüyor.',
    files: [{ name: 'sunum.pptx', title: 'Yarınki sunum', kind: 'PPTX', size: 482_000, url: '/files/workspace-brief.pdf' }] },
  { id: 'q2', role: 'user', content: 'Harika, bütçeyi de ekle.', tools: [], isStreaming: false, isError: false },
]
const sessions = ['Yarınki sunum', 'Haftalık bütçe', 'Sunucu bakımı', 'Tatil planı'].map((title, i) => ({ id: i + 1, title, started_at: '2026-12-27T09:00:00Z' }))

export default function ThemePreview() {
  const store = useSettingsProvider()
  const theme = isThemeId(asked) && store.settings.theme === 'stark' ? asked : store.settings.theme
  useLayoutEffect(() => { selectTheme(theme); applyTheme(profile.accent) }, [theme])
  const [state, dispatch] = useReducer(chatReducer, {
    ...initialState, config, sessionsLoaded: true, sessions,
    activeSessionId: view === 'chat' ? 1 : null, messages: view === 'chat' ? messages : [],
  })
  useEffect(() => {
    document.documentElement.lang = 'tr'
    if (view !== 'settings') return
    const click = (match: RegExp) => [...document.querySelectorAll('button')].find((b) => match.test(b.title || b.textContent || ''))?.click()
    const steps = [/Ahmet Erol/, /^Ayarlar/, /^Arayüz/].map((label, i) => setTimeout(() => click(label), 200 + i * 300))
    return () => steps.forEach(clearTimeout)
  }, [])
  return (
    <SettingsContext.Provider value={{ ...store, settings: { ...store.settings, theme, model: 'demo', sidebarOpen: true, telemetryOpen: false } }}>
      <ChatContext.Provider value={{ state, dispatch }}>
        <ProfileContext.Provider value={profile}>
          <NeuralBackground agentId={profile.agentId} />
          <Layout profile={profile} config={config} switchAgent={() => {}} partyEngaged={false}
            inWarRoom={false} onEnterWarRoom={() => {}} onExitWarRoom={() => {}} />
        </ProfileContext.Provider>
      </ChatContext.Provider>
    </SettingsContext.Provider>
  )
}
