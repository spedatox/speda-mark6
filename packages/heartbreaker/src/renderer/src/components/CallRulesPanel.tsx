// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * When agents may phone the owner: the rules they gave in conversation, and how
 * recent calls went. A verdict here teaches every agent, like the keys during a call.
 */

import { useCallback, useEffect, useState } from 'react'
import { endCallRule, getCalls, reactToCall, type AgentCall, type CallRule } from '../lib/api'
import type { AppConfig } from '../lib/types'
import { PillBtn } from './settingsUI'
import { useT } from '../lib/i18n'
import { tones } from '../profile/theme'

const small: React.CSSProperties = { fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.55, margin: 0 }
const line: React.CSSProperties = { ...small, fontSize: '0.875rem', color: 'var(--hb-text)' }

/** Only a call that rang can be judged. */
const RANG = ['answered', 'declined', 'missed', 'busy']

export default function CallRulesPanel({ config }: { config: AppConfig }) {
  const t = useT().agentCalls
  const [data, setData] = useState<{ rules: CallRule[]; calls: AgentCall[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try { setData(await getCalls(config)) } catch (e) { setError((e as Error).message) }
  }, [config])
  useEffect(() => { void load() }, [load])

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true); setError(null)
    try { await action() } catch (e) { setError((e as Error).message) }
    await load()
    setBusy(false)
  }

  return (
    <div style={{ marginTop: 22, display: 'flex', flexDirection: 'column', gap: 10 }}>
      <p style={line}>{t.title}</p>
      <p style={small}>{t.intro}</p>
      {error && <p role="alert" style={{ ...small, color: tones.dangerText }}>{t.failed(error)}</p>}
      {data?.rules.length === 0 && <p style={small}>{t.noRules}</p>}
      {data?.rules.map(rule => (
        <div key={rule.id} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <p style={line}>{rule.words}</p>
            <p style={small}>{[rule.once ? t.once : t.always, rule.at_night ? t.atNight : t.notAtNight].join(' · ')}</p>
          </div>
          <PillBtn disabled={busy} onClick={() => void act(() => endCallRule(config, rule.id))}>{t.endRule}</PillBtn>
        </div>
      ))}
      {!!data?.calls.length && <p style={{ ...line, marginTop: 8 }}>{t.recent}</p>}
      {data?.calls.map(call => (
        <div key={call.id} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <p style={line}>{call.matter}</p>
            <p style={small}>{[call.agent.toUpperCase(), call.at, t.statuses[call.status] ?? call.status,
              call.reaction && call.reaction !== 'missing' && t.reactions[call.reaction]].filter(Boolean).join(' · ')}</p>
          </div>
          {call.reason !== 'asked' && RANG.includes(call.status) && (['wanted', 'unwanted'] as const).map(reaction => (
            call.reaction !== reaction && (
              <PillBtn key={reaction} disabled={busy} onClick={() => void act(() => reactToCall(config, call.id, reaction))}>
                {t.reactions[reaction]}
              </PillBtn>
            )
          ))}
        </div>
      ))}
    </div>
  )
}
