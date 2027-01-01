import React, { useRef, useState } from 'react'
import { memoryFileLabel, saveMemoryState } from '../lib/api'
import type { IaconStateFields, MemoryFileInfo } from '../lib/api'
import type { AppConfig } from '../lib/types'
import { useT } from '../lib/i18n'
import { fade, tones } from '../profile/theme'

const STATUSES: IaconStateFields['status'][] = ['active', 'waiting', 'planned', 'completed', 'cancelled', 'superseded']

function localDate(days = 0): string {
  const date = new Date()
  date.setDate(date.getDate() + days)
  return new Date(date.valueOf() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}

const fieldStyle: React.CSSProperties = {
  width: '100%', boxSizing: 'border-box', padding: '8px 10px', borderRadius: 'var(--r-xs)',
  border: `1px solid ${tones.fieldEdge}`, background: tones.inkField,
  color: 'var(--hb-text)', font: 'inherit',
}
const labelStyle: React.CSSProperties = { display: 'grid', gap: 5 }

export default function StateEditorModal({ config, file, onClose, onSaved, onHistory }: {
  config: AppConfig
  file?: MemoryFileInfo
  onClose: () => void
  onSaved: (file: MemoryFileInfo) => void
  onHistory?: () => void
}) {
  const t = useT().iacon
  const [title, setTitle] = useState(file ? memoryFileLabel(file) : '')
  const [state, setState] = useState<IaconStateFields>(() => file ? JSON.parse(file.content) : {
    summary: '', status: 'active', salience: 'normal', verified_on: localDate(),
    review_on: localDate(7), starts_on: null, ends_on: null, closed_on: null, question: '',
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<{ body: string; id: string } | null>(null)
  const terminal = ['completed', 'cancelled', 'superseded'].includes(state.status)

  function change<K extends keyof IaconStateFields>(key: K, value: IaconStateFields[K]) {
    setState(previous => ({ ...previous, [key]: value }))
  }

  async function save(event: React.FormEvent) {
    event.preventDefault()
    if (saving) return
    const payload = { ...state, summary: state.summary.trim(), question: state.question.trim(),
      closed_on: terminal ? state.closed_on || localDate() : null }
    if (!title.trim() || !payload.summary || !payload.question) {
      setError(t.state.missing)
      return
    }
    const body = JSON.stringify([title.trim(), payload])
    if (request.current?.body !== body) request.current = { body, id: crypto.randomUUID() }
    setSaving(true)
    setError('')
    try {
      onSaved(await saveMemoryState(config, title.trim(), payload, request.current.id, file))
    } catch (err) {
      setError(err instanceof Error ? err.message : t.failed)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div style={{ position: 'fixed', inset: 0, zIndex: 10000, display: 'grid', placeItems: 'center',
      background: fade(tones.inkVoid, 0.76), padding: 20 }}>
      <form role="dialog" aria-modal="true" aria-label={file ? t.state.edit : t.newItem} onSubmit={save}
        onKeyDown={event => {
          if (event.key === 'Escape' && !saving) { event.stopPropagation(); onClose() }
        }}
        style={{ width: 'min(100%, 600px)', maxHeight: '90vh', overflowY: 'auto', padding: 22,
          background: tones.inkField, color: 'var(--hb-text)',
          border: `1px solid ${tones.fieldEdge}`, borderRadius: 'var(--r-tile)', boxSizing: 'border-box' }}>
        <h2 style={{ margin: '0 0 16px' }}>{file ? t.state.edit : t.newItem}</h2>
        <fieldset disabled={saving} style={{ display: 'grid', gap: 12, minWidth: 0, border: 0, margin: 0, padding: 0 }}>
          <label style={labelStyle}>{t.state.title}
            <input autoFocus required maxLength={256} style={fieldStyle} value={title}
              onChange={event => setTitle(event.target.value)} />
          </label>
          <label style={labelStyle}>{t.state.summary}
            <textarea required maxLength={4000} rows={3} style={fieldStyle} value={state.summary}
              onChange={event => change('summary', event.target.value)} />
          </label>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12 }}>
            <label style={labelStyle}>{t.state.status}
              <select style={fieldStyle} value={state.status}
                onChange={event => change('status', event.target.value as IaconStateFields['status'])}>
                {STATUSES.map(value => <option key={value} value={value}>{t.status[value]}</option>)}
              </select>
            </label>
            <label style={labelStyle}>{t.state.priority}
              <select style={fieldStyle} value={state.salience}
                onChange={event => change('salience', event.target.value as IaconStateFields['salience'])}>
                <option value="high">{t.state.high}</option><option value="normal">{t.state.normal}</option><option value="low">{t.state.low}</option>
              </select>
            </label>
            <label style={labelStyle}>{t.state.verified}
              <input type="date" required style={fieldStyle} value={state.verified_on}
                onChange={event => change('verified_on', event.target.value)} />
            </label>
            <label style={labelStyle}>{t.state.review}
              <input type="date" required min={state.verified_on} style={fieldStyle} value={state.review_on}
                onChange={event => change('review_on', event.target.value)} />
            </label>
            <label style={labelStyle}>{t.state.starts}
              <input type="date" style={fieldStyle} value={state.starts_on ?? ''}
                onChange={event => change('starts_on', event.target.value || null)} />
            </label>
            <label style={labelStyle}>{t.state.ends}
              <input type="date" min={state.starts_on ?? undefined} style={fieldStyle} value={state.ends_on ?? ''}
                onChange={event => change('ends_on', event.target.value || null)} />
            </label>
            {terminal && <label style={labelStyle}>{t.state.closed}
              <input type="date" required style={fieldStyle} value={state.closed_on || localDate()}
                onChange={event => change('closed_on', event.target.value || null)} />
            </label>}
          </div>
          <label style={labelStyle}>{t.state.question}
            <textarea required maxLength={500} rows={2} style={fieldStyle} value={state.question}
              onChange={event => change('question', event.target.value)} />
          </label>
          {error && <div role="alert" style={{ color: 'var(--hb-red)' }}>{error}</div>}
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
            {onHistory && <button type="button" className="hb-btn" onClick={onHistory}>{t.history}</button>}
            <button type="button" className="hb-btn" onClick={onClose}>{t.cancel}</button>
            <button type="submit" className="hb-btn hb-btn-tint">{saving ? t.saving : t.save}</button>
          </div>
        </fieldset>
      </form>
    </div>
  )
}
