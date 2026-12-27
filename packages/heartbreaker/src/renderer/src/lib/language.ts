// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useCallback } from 'react'
import { useSettings } from '../store/settings'
import { getConfigSnapshot, saveConfig } from './api'
import type { AppConfig } from './types'
import type { Locale } from './i18n'

/** Interface and local speech change immediately. The backend reply-language
 * preference is a versioned configuration write that the backend applies on
 * save, so the next reply follows the switch. Per-call speech locales stay explicit. */
const SPEECH_LOCALE: Record<Locale, string> = {
  tr: 'tr-TR',
  en: 'en-US',
}

export function speechLocale(locale: Locale): string {
  return SPEECH_LOCALE[locale] ?? SPEECH_LOCALE.en
}

/** Reduce anything locale-shaped ("tr-TR", "en_GB", `navigator.language`) to a
 *  supported code, falling back to English the way the backend does. */
export function asLocale(code: string | null | undefined): Locale {
  const base = (code ?? '').trim().toLowerCase().replace('_', '-').split('-')[0]
  return base === 'tr' || base === 'en' ? base : 'en'
}

/** Saves run one at a time, in the order they were chosen, and only the newest
 * choice is kept waiting. Two overlapping saves read the same revision, so the
 * backend refused the second one: a quick tr → en left every agent on Turkish
 * under an English interface. A refused or failed save re-reads and retries. */
const SAVE_ATTEMPTS = 4
let wanted: { config: AppConfig; language: Locale } | null = null
let saving: Promise<void> | null = null

export function saveReplyLanguage(config: AppConfig, language: Locale): Promise<void> {
  wanted = { config, language }
  saving ??= drainReplyLanguage().finally(() => { saving = null })
  return saving
}

async function drainReplyLanguage(): Promise<void> {
  let failures = 0
  while (wanted) {
    const choice = wanted
    try {
      const snapshot = await getConfigSnapshot(choice.config)
      if (wanted !== choice) continue
      await saveConfig(choice.config, { agent_language: choice.language }, snapshot.revision, crypto.randomUUID())
      failures = 0
      if (wanted === choice) wanted = null
    } catch (err) {
      if (wanted !== choice) { failures = 0; continue }
      if (++failures >= SAVE_ATTEMPTS) {
        console.warn('Backend language preference was not saved', err)
        wanted = null
      } else await new Promise(resolve => setTimeout(resolve, 250 * failures))
    }
  }
}

export function useLanguage(config: AppConfig): {
  language: Locale
  setLanguage: (next: Locale) => void
} {
  const { settings, update } = useSettings()

  const setLanguage = useCallback(
    (next: Locale) => {
      // Choosing the language already shown still saves it: another device may
      // have moved the backend since.
      // Local half first, so the switch feels instant and the UI has already
      // changed language by the time the request lands. Both local settings
      // move together — a voice locale left behind is exactly the drift this
      // switch exists to remove.
      update({ locale: next, voiceLocale: speechLocale(next) })
      // Save the backend preference with a versioned write; it applies live.
      void saveReplyLanguage(config, next)
    },
    [config, update],
  )

  return { language: settings.locale, setLanguage }
}
