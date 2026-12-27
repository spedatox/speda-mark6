// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The owner's phones, seen from the desktop: allow or stop agents, remove a
 * phone, and clear a command whose outcome is unknown. Enrolling happens on the
 * phone (SPEDA Go), because only the phone can hold its own key.
 */

import { useCallback, useEffect, useState } from 'react'
import { getPhones, resolvePhoneCommand, revokePhone, setPhoneEnabled, type PhoneEnrollment } from '../lib/api'
import type { AppConfig } from '../lib/types'
import { PillBtn, ServiceRow, Switch } from './settingsUI'
import { SkeletonList } from './Skeleton'
import { useT } from '../lib/i18n'
import type { Dict } from '../lib/i18n/en'
import { useSettings } from '../store/settings'
import { tones } from '../profile/theme'

const REFRESH_MS = 10_000
const small: React.CSSProperties = { fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.55, margin: 0 }

const PhoneIcon = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
    <rect x="7" y="2.5" width="10" height="19" rx="2.2" />
    <path d="M11 18.5h2" />
  </svg>
)

function describe(phone: PhoneEnrollment, t: Dict, locale: string): string {
  // Stored as UTC without an offset; without the Z a browser reads it as local time.
  const seen = phone.last_seen && new Date(`${phone.last_seen}Z`).toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' })
  return [phone.app_version && `SPEDA Go ${phone.app_version}`,
    seen ? t.phoneBridge.lastSeen(seen) : t.phoneBridge.neverSeen].filter(Boolean).join(' · ')
}

export default function PhoneBridgePanel({ config }: { config: AppConfig }) {
  const t = useT()
  const { settings } = useSettings()
  const [phones, setPhones] = useState<PhoneEnrollment[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [refusal, setRefusal] = useState<{ id: string; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [removing, setRemoving] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setPhones(await getPhones(config))
      setLoadError(null)
    } catch (error) {
      setLoadError((error as Error).message)
    }
  }, [config])

  useEffect(() => {
    void load()
    const timer = setInterval(() => void load(), REFRESH_MS)
    return () => clearInterval(timer)
  }, [load])

  const act = async (id: string, action: () => Promise<unknown>) => {
    setBusy(true); setRefusal(null)
    try { await action() } catch (error) { setRefusal({ id, text: (error as Error).message }) }
    await load()
    setBusy(false); setRemoving(null)
  }

  const name = (capability: string) => t.phoneBridge.capabilities[capability] ?? capability

  return (
    <div style={{ marginTop: -8 }}>
      <p style={{ ...small, margin: '0 0 14px' }}>{t.phoneBridge.intro}</p>
      {loadError && <p role="alert" style={{ ...small, color: tones.dangerText, marginBottom: 10 }}>{t.phoneBridge.unreachable(loadError)}</p>}
      {!phones && !loadError && <SkeletonList rows={1} />}
      {phones?.length === 0 && <p style={{ ...small, fontSize: '0.875rem' }}>{t.phoneBridge.none}</p>}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {phones?.map(phone => {
          const granted = Object.keys(phone.capabilities).filter(key => phone.capabilities[key]?.granted)
          const denied = Object.keys(phone.capabilities).filter(key => !phone.capabilities[key]?.granted)
          const unknown = phone.open_commands.filter(command => command.status === 'unknown')
          const pending = phone.open_commands.length - unknown.length
          return (
            <div key={phone.id} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <ServiceRow
                tint={phone.enabled ? tones.greenOn : undefined}
                icon={<PhoneIcon />}
                name={phone.label || phone.device_id}
                desc={describe(phone, t, settings.locale)}
              >
                {removing === phone.id ? (
                  <>
                    <PillBtn tone="danger" disabled={busy} onClick={() => void act(phone.id, () => revokePhone(config, phone.id))}>
                      {t.phoneBridge.confirmRemove}
                    </PillBtn>
                    <PillBtn onClick={() => setRemoving(null)}>{t.phoneBridge.keep}</PillBtn>
                  </>
                ) : (
                  <>
                    {/* Off always works; on needs push, and the server has the last word. */}
                    <Switch
                      on={phone.enabled}
                      disabled={busy || (!phone.enabled && !phone.push)}
                      onChange={on => void act(phone.id, () => setPhoneEnabled(config, phone.id, on))}
                      title={phone.enabled ? t.phoneBridge.turnOff : t.phoneBridge.turnOn}
                    />
                    <PillBtn tone="danger" title={t.phoneBridge.removeTitle} onClick={() => setRemoving(phone.id)}>
                      {t.phoneBridge.remove}
                    </PillBtn>
                  </>
                )}
              </ServiceRow>
              <div style={{ padding: '0 4px', display: 'flex', flexDirection: 'column', gap: 4 }}>
                {!phone.push && <p style={{ ...small, color: tones.amberSoft }}>{t.phoneBridge.noPush}</p>}
                {granted.length > 0 && <p style={small}>{t.phoneBridge.allowed(granted.map(name).join(', '))}</p>}
                {denied.length > 0 && <p style={small}>{t.phoneBridge.notAllowed(denied.map(name).join(', '))}</p>}
                {pending > 0 && <p style={small}>{t.phoneBridge.pending(pending)}</p>}
                {unknown.map(command => (
                  <div key={command.operation_id} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <p style={{ ...small, color: tones.amberSoft, flex: 1 }}>
                      {t.phoneBridge.unknown(name(command.tool.replace('_', '.')))}
                    </p>
                    <PillBtn disabled={busy} onClick={() => void act(phone.id, () => resolvePhoneCommand(config, phone.id, command.operation_id))}>
                      {t.phoneBridge.checked}
                    </PillBtn>
                  </div>
                ))}
                {refusal?.id === phone.id && <p role="alert" style={{ ...small, color: tones.dangerText }}>{refusal.text}</p>}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
