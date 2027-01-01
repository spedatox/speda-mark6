// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { Fragment, useEffect, useState } from 'react'
import { useT } from '../lib/i18n'
import { usageApi } from '../lib/usage'
import type { UsageCall, UsageDimension, UsageFilters, UsageSummary, UsageSums } from '../lib/usage'
import type { AppConfig } from '../lib/types'
import '../theme/usage.css'

/**
 * TOKEN LEDGER — where every token went.
 *
 * Any row in a breakdown is a filter: click an agent, then a model, then a miss
 * reason, and the totals, the other breakdowns and the call list all follow.
 */

const RANGES = [1, 7, 30, 90]
const PAGE = 100
const DIMENSIONS: UsageDimension[] = ['purpose', 'model', 'agent_id', 'cache_reason', 'day']

const hit = (s: { input_tokens: number; cached_tokens: number }): string =>
  s.input_tokens ? `${Math.round((s.cached_tokens / s.input_tokens) * 100)}%` : '—'

export default function TokenLedger({ config, onClose }: { config: AppConfig; onClose: () => void }) {
  const t = useT().usage
  // Follow the app's language, not the computer's: "1.600" reads as 1.6 in English.
  const full = (n: number): string => n.toLocaleString(t.numbers)
  const count = (n: number): string => n < 1e4 ? full(n)
    : `${(n / (n >= 1e6 ? 1e6 : 1e3)).toLocaleString(t.numbers, { minimumFractionDigits: 1, maximumFractionDigits: n >= 1e6 ? 2 : 1 })}${n >= 1e6 ? 'M' : 'k'}`
  const money = (micro: number | null): string => micro == null ? '—'
    : `$${(micro / 1e6).toLocaleString(t.numbers, { minimumFractionDigits: micro < 1e6 ? 4 : 2, maximumFractionDigits: micro < 1e6 ? 4 : 2 })}`
  const when = (iso: string): string => new Date(iso).toLocaleString(t.numbers)
  const [days, setDays] = useState(7)
  const [filters, setFilters] = useState<UsageFilters>({})
  const [missed, setMissed] = useState(false)
  const [by, setBy] = useState<UsageDimension>('purpose')
  const [summary, setSummary] = useState<UsageSummary | null>(null)
  const [calls, setCalls] = useState<UsageCall[]>([])
  const [more, setMore] = useState(false)
  const [open, setOpen] = useState<string | null>(null)
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [exportFailed, setExportFailed] = useState(false)
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let live = true
    setState('loading')
    Promise.all([usageApi.summary(config, days, filters), usageApi.calls(config, days, filters, missed, 0, PAGE)])
      .then(([s, c]) => {
        if (!live) return
        setSummary(s); setCalls(c); setMore(c.length === PAGE); setState('ready')
      })
      .catch(() => { if (live) setState('failed') })
    return () => { live = false }
  }, [config, days, filters, missed, reload])

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if (e.key !== 'Escape') return
      e.stopImmediatePropagation()
      onClose()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [onClose])

  const label = (dimension: string, key: string): string => {
    if (dimension === 'cache_reason') return (t.reasons as Record<string, string>)[key] ?? key
    if (dimension === 'purpose') return (t.purposes as Record<string, string>)[key] ?? key.replace(/^auto:/, `${t.automation}: `).replace(/_/g, ' ')
    return key
  }
  const pick = (dimension: keyof UsageFilters, key: string): void =>
    setFilters(f => ({ ...f, [dimension]: f[dimension] === key ? undefined : key }))

  const loadMore = (): void => {
    usageApi.calls(config, days, filters, missed, calls.length, PAGE)
      .then(next => {
        // New calls arrive at the top while the owner reads, which shifts later pages.
        setCalls(old => [...old, ...next.filter(n => !old.some(o => o.id === n.id))])
        setMore(next.length === PAGE)
      })
      .catch(() => setState('failed'))
  }
  const exportCsv = (): void => {
    setExportFailed(false)
    usageApi.csv(config, days, filters, missed).then(blob => {
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `speda-tokens-${days}d.csv`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    }).catch(() => setExportFailed(true))
  }

  const totals = summary?.totals
  const groups = (summary?.groups[by] ?? []).filter(g => !(by === 'cache_reason' && g.key === 'new_content'))
  const weight = (s: UsageSums): number => s.cost_microdollars || 0
  const top = Math.max(...groups.map(weight), 1)
  const parts = summary?.composition ?? []
  const partTotal = parts.reduce((n, p) => n + p.estimated_tokens, 0) || 1
  const active = Object.entries(filters).filter(([, v]) => v) as [keyof UsageFilters, string][]

  return (
    <div className="usage" role="dialog" aria-modal="true" aria-label={t.title}>
      <header>
        <h2>{t.title}</h2>
        <div className="usage-tabs">
          {RANGES.map(d => <button key={d} aria-pressed={d === days} onClick={() => setDays(d)}>{t.range(d)}</button>)}
        </div>
        <span className="usage-space" />
        {exportFailed && <span className="usage-warn">{t.exportFailed}</span>}
        <button onClick={() => setReload(n => n + 1)}>{t.refresh}</button>
        <button onClick={exportCsv}>{t.export}</button>
        <button onClick={onClose}>{t.close}</button>
      </header>

      {active.length > 0 && <div className="usage-filters">
        {active.map(([key, value]) => <button key={key} onClick={() => pick(key, value)}>
          {key === 'request_id' ? t.oneTurn : label(key, value)} ×</button>)}
        <button onClick={() => setFilters({})}>{t.clear}</button>
      </div>}

      {state === 'failed' ? <p className="usage-note">{t.failed} <button onClick={() => setReload(n => n + 1)}>{t.retry}</button></p>
        : !totals ? <p className="usage-note">{t.loading}</p>
        : <div className="usage-body" aria-busy={state === 'loading'}>
          <section className="usage-totals">
            <div><strong>{money(totals.cost_microdollars)}</strong>{t.cost}</div>
            <div><strong>{count(totals.input_tokens)}</strong>{t.input}</div>
            <div><strong>{hit(totals)}</strong>{t.cached(count(totals.cached_tokens))}</div>
            <div><strong>{count(totals.input_tokens - totals.cached_tokens)}</strong>{t.fresh}</div>
            <div><strong>{count(totals.output_tokens)}</strong>{t.output(count(totals.reasoning_tokens))}</div>
            <div><strong>{full(totals.calls)}</strong>{t.calls(totals.missed_calls)}</div>
          </section>
          {(totals.unreported_calls > 0 || totals.unpriced_calls > 0 || totals.rejected_calls > 0) && <p className="usage-note">
            {[totals.unreported_calls > 0 && t.unreported(totals.unreported_calls),
              totals.unpriced_calls > 0 && t.unpriced(totals.unpriced_calls),
              totals.rejected_calls > 0 && t.rejected(totals.rejected_calls)].filter(Boolean).join(' ')}
          </p>}

          <section>
            <div className="usage-tabs">
              {DIMENSIONS.map(d => <button key={d} aria-pressed={d === by} onClick={() => setBy(d)}>{t.by[d]}</button>)}
            </div>
            <div className="usage-scroll"><table>
              <thead><tr><th>{t.by[by]}</th><th>{t.cost}</th><th>{t.callsShort}</th><th>{t.input}</th><th>{t.hitRate}</th><th>{t.fresh}</th><th>{t.outputShort}</th></tr></thead>
              <tbody>{groups.map(g => <tr key={g.key} className={filters[by] === g.key ? 'on' : ''}>
                <td><button className="usage-row" disabled={g.key === 'not_recorded'} onClick={() => pick(by, g.key)}>{label(by, g.key)}</button>
                  <i style={{ width: `${(weight(g) / top) * 100}%` }} /></td>
                <td>{g.unpriced_calls === g.calls ? '—' : money(g.cost_microdollars)}</td><td>{full(g.calls)}</td>
                <td>{count(g.input_tokens)}</td><td>{hit(g)}</td>
                <td>{count(g.input_tokens - g.cached_tokens)}</td><td>{count(g.output_tokens)}</td>
              </tr>)}</tbody>
            </table></div>
          </section>

          {parts.length > 0 && <section>
            <h3>{t.inside}</h3>
            <p className="usage-note">{t.insideNote}</p>
            <ul className="usage-parts">{parts.map(p => <li key={p.kind}>
              <span>{(t.parts as Record<string, string>)[p.kind] ?? p.kind}</span>
              <b><i style={{ width: `${(p.estimated_tokens / partTotal) * 100}%` }} /></b>
              <span>{Math.round((p.estimated_tokens / partTotal) * 100)}% · {count(p.estimated_tokens)}</span>
            </li>)}</ul>
          </section>}

          {!filters.request_id && summary.turns.length > 0 && <section>
            <h3>{t.turns}</h3>
            <div className="usage-scroll"><table>
              <thead><tr><th>{t.when}</th><th>{t.by.agent_id}</th><th>{t.by.purpose}</th><th>{t.cost}</th><th>{t.callsShort}</th><th>{t.input}</th><th>{t.hitRate}</th></tr></thead>
              <tbody>{summary.turns.map(turn => <tr key={turn.turn}>
                <td><button className="usage-row" disabled={turn.purpose === 'agent_turn'} onClick={() => { setMissed(false); setFilters({ request_id: turn.turn }) }}>{when(turn.created_at)}</button></td>
                <td>{turn.agent_id}</td><td>{label('purpose', turn.purpose)}{turn.detail ? ` · ${turn.detail}` : ''}</td>
                <td>{money(turn.cost_microdollars)}</td><td>{turn.calls}</td><td>{count(turn.input_tokens)}</td><td>{hit(turn)}</td>
              </tr>)}</tbody>
            </table></div>
          </section>}

          <section>
            <h3>{t.every}</h3>
            <label className="usage-check"><input type="checkbox" checked={missed} onChange={e => setMissed(e.target.checked)} /> {t.onlyMissed}</label>
            <div className="usage-scroll"><table>
              <thead><tr><th>{t.when}</th><th>{t.by.agent_id}</th><th>{t.by.purpose}</th><th>{t.by.model}</th><th>{t.input}</th><th>{t.hitRate}</th><th>{t.outputShort}</th><th>{t.cost}</th><th>{t.by.cache_reason}</th></tr></thead>
              <tbody>{calls.map(c => <Fragment key={c.id}>
                <tr className={open === c.id ? 'on' : ''}>
                  <td><button className="usage-row" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>{when(c.created_at)}</button></td>
                  <td>{c.agent_id}</td><td>{label('purpose', c.purpose)}</td><td>{c.model}</td>
                  <td>{c.reported ? full(c.input_tokens) : '?'}</td><td>{c.reported ? hit(c) : '?'}</td>
                  <td>{c.reported ? full(c.output_tokens) : '?'}</td><td>{money(c.cost_microdollars)}</td>
                  <td>{c.status === 'rejected' ? t.refused(c.error_code ?? '') : c.cache_reason ? label('cache_reason', c.cache_reason) : '—'}</td>
                </tr>
                {open === c.id && <tr className="usage-detail"><td colSpan={9}>
                  <dl>
                    {c.detail && <><dt>{t.detail}</dt><dd>{c.detail}</dd></>}
                    <dt>{t.tokens}</dt><dd>{t.split(c.cached_tokens, c.input_tokens - c.cached_tokens, c.output_tokens, c.reasoning_tokens)}</dd>
                    {c.reusable_tokens != null && <><dt>{t.reusable}</dt><dd>~{full(c.reusable_tokens)}</dd></>}
                    {c.cache_changed && <><dt>{t.changed}</dt><dd>{c.cache_changed}</dd></>}
                    {c.idle_seconds != null && <><dt>{t.idle}</dt><dd>{t.minutes(c.idle_seconds / 60)}</dd></>}
                    {c.duration_ms != null && <><dt>{t.took}</dt><dd>{(c.duration_ms / 1000).toFixed(1)} s</dd></>}
                    {c.step != null && <><dt>{t.step}</dt><dd>{c.step + 1}</dd></>}
                    {c.parts && Object.entries(c.parts).sort((a, b) => b[1] - a[1]).map(([kind, size]) => <Fragment key={kind}>
                      <dt>{(t.parts as Record<string, string>)[kind] ?? kind}</dt>
                      <dd>{c.reported ? `~${full(Math.round((c.input_tokens * size) / Math.max(c.request_bytes, 1)))} ${t.tokensUnit}` : `${count(size)} B`}</dd></Fragment>)}
                  </dl>
                  {c.request_id && !filters.request_id && <button onClick={() => { setMissed(false); setFilters({ request_id: c.request_id as string }) }}>{t.wholeTurn}</button>}
                </td></tr>}
              </Fragment>)}</tbody>
            </table></div>
            {calls.length === 0 && <p className="usage-note">{t.empty}</p>}
            {more && <button onClick={loadMore}>{t.more}</button>}
          </section>
        </div>}
    </div>
  )
}
