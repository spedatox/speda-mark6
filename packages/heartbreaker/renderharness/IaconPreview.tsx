import { useLayoutEffect } from 'react'
import Iacon from '../src/renderer/src/components/Iacon'
import { BRANDS } from '../src/renderer/src/profile/brands'
import { applyTheme, isThemeId, selectTheme } from '../src/renderer/src/profile/theme'
import { useSettings } from '../src/renderer/src/store/settings'

/** #iacon, or #iacon&theme=modern&locale=en */
const query = new URLSearchParams(window.location.hash.slice(1))
const config = { apiBase: `${window.location.origin}/__side-pane`, apiKey: 'side-pane-demo', agentId: 'speda' }

export default function IaconPreview() {
  const { settings, update } = useSettings()
  const theme = query.get('theme'), locale = query.get('locale') === 'en' ? 'en' : 'tr'
  useLayoutEffect(() => {
    selectTheme(isThemeId(theme) ? theme : 'stark'); applyTheme(BRANDS.speda.accent)
    if (settings.locale !== locale) update({ locale })
  }, [theme, locale, settings.locale, update])
  return <Iacon config={config} onClose={() => {}} />
}
