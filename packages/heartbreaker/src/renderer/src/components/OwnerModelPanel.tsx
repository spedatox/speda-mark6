// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import React, { useEffect, useMemo, useState } from 'react'
import { fetchContinuityLog, fetchOwnerModel } from '../lib/api'
import type { ContinuityLogSnapshot, MemoryFileInfo, OwnerModelItem, OwnerModelSnapshot } from '../lib/api'
import type { AppConfig } from '../lib/types'
import { fade, tones, white } from '../profile/theme'

const SECTIONS: { kind: string; label: string }[] = [
  { kind: 'core', label: 'Identity, preferences and standing rules' },
  { kind: 'person', label: 'People' },
  { kind: 'project', label: 'Projects' },
  { kind: 'course', label: 'Courses' },
]

export interface OwnerModelPanelProps {
  config: AppConfig
  files: MemoryFileInfo[]
  onOpenFile: (file: MemoryFileInfo) => void
  onClose: () => void
}

/** What the assistant knows on every turn without looking anything up.
 *  Read-only here: each entry opens the record it was compiled from. */
export default function OwnerModelPanel({ config, files, onOpenFile, onClose }: OwnerModelPanelProps) {
  const [snapshot, setSnapshot] = useState<OwnerModelSnapshot | null | undefined>(undefined)
  const [log, setLog] = useState<ContinuityLogSnapshot | null>(null)

  useEffect(() => {
    let live = true
    void fetchOwnerModel(config).then(s => { if (live) setSnapshot(s) })
    void fetchContinuityLog(config).then(l => { if (live) setLog(l) })
    return () => { live = false }
  }, [config])

  const byRecord = useMemo(() => {
    const map = new Map<string, MemoryFileInfo>()
    for (const f of files) if (f.record_id) map.set(`iacon:${f.record_id}`, f)
    return map
  }, [files])

  const grouped = useMemo(() => {
    const out = new Map<string, OwnerModelItem[]>()
    for (const item of snapshot?.items ?? []) out.set(item.kind, [...(out.get(item.kind) ?? []), item])
    return out
  }, [snapshot])

  let status: string
  if (snapshot === undefined) status = 'Loading…'
  else if (snapshot === null) status = 'Could not reach the backend.'
  else if (!snapshot.enabled) status = 'The owner model is turned off in the memory settings.'
  else if (!snapshot.available) status = 'The owner model could not be built in time. Try again.'
  else if (!snapshot.items.length) status = 'Nothing published yet. Saved people, projects and preferences appear here.'
  else status = `${snapshot.items.length} entries · ${Math.round(snapshot.bytes / 1024)} of ${Math.round(snapshot.budget_bytes / 1024)} KB`
    + (snapshot.omitted ? ` · ${snapshot.omitted} left out by the size limit` : '')

  return (
    <div
      onClick={onClose}
      style={{ position: 'absolute', inset: 0, zIndex: 50, background: fade(tones.inkVoid, 0.6),
        display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}
    >
      <div
        className="glass"
        onClick={e => e.stopPropagation()}
        style={{ width: 'min(820px, 100%)', maxHeight: '100%', display: 'flex', flexDirection: 'column',
          borderRadius: 'var(--r-tile)', border: `1px solid ${white(0.14)}`,
          background: fade(tones.inkPanel, 0.94), overflow: 'hidden' }}
      >
        <div style={{ padding: '14px 18px', borderBottom: `1px solid ${white(0.08)}`,
          display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 12 }}>
          <div>
            <div style={{ fontWeight: 700, fontSize: '0.95rem', color: tones.white }}>Always known</div>
            <div style={{ fontSize: '0.78rem', color: tones.greyText, marginTop: 4, lineHeight: 1.45 }}>
              The assistant receives this on every turn without a lookup. It is compiled from your
              published records; open an entry to change the record, and the change applies once it is published.
            </div>
            <div style={{ fontFamily: 'var(--font-mono), monospace', fontSize: '0.68rem',
              color: 'var(--hb-cyan-bright)', marginTop: 8 }}>{status}</div>
          </div>
          <button className="hb-btn" onClick={onClose} title="Close (Esc)">Close</button>
        </div>
        <div style={{ overflowY: 'auto', padding: '6px 18px 18px' }}>
          {SECTIONS.filter(s => grouped.has(s.kind)).map(section => (
            <div key={section.kind} style={{ marginTop: 14 }}>
              <div style={{ fontSize: '0.7rem', letterSpacing: '0.1em', textTransform: 'uppercase',
                color: 'var(--hb-amber-bright)', marginBottom: 6 }}>{section.label}</div>
              {grouped.get(section.kind)!.map(item => {
                const file = byRecord.get(item.stable_key)
                return (
                  <button
                    key={item.handle}
                    disabled={!file}
                    onClick={() => file && onOpenFile(file)}
                    title={file ? 'Open the record this entry comes from' : item.handle}
                    style={{ display: 'block', width: '100%', textAlign: 'left', padding: '8px 10px',
                      marginBottom: 4, borderRadius: 'var(--r-xs)', border: `1px solid ${white(0.06)}`,
                      background: white(0.03), color: tones.textMist,
                      cursor: file ? 'pointer' : 'default' }}
                  >
                    <div style={{ fontWeight: 600, fontSize: '0.84rem' }}>{item.title}</div>
                    <div style={{ fontSize: '0.8rem', color: tones.greyNote, whiteSpace: 'pre-wrap', marginTop: 2 }}>{item.text}</div>
                  </button>
                )
              })}
            </div>
          ))}
          {log?.enabled && log.items.length > 0 && (
            <div style={{ marginTop: 18 }}>
              <div style={{ fontSize: '0.7rem', letterSpacing: '0.1em', textTransform: 'uppercase',
                color: 'var(--hb-amber-bright)', marginBottom: 6 }}>
                Lately · last {log.window_days} days{log.omitted ? ` · ${log.omitted} older left out` : ''}
              </div>
              {log.items.map(item => {
                const file = byRecord.get(item.stable_key)
                const settled = item.status === 'completed' || item.status === 'cancelled' || item.status === 'superseded'
                return (
                  <button
                    key={item.handle}
                    disabled={!file}
                    onClick={() => file && onOpenFile(file)}
                    title={file ? 'Open this state' : item.handle}
                    style={{ display: 'block', width: '100%', textAlign: 'left', padding: '8px 10px',
                      marginBottom: 4, borderRadius: 'var(--r-xs)', border: `1px solid ${white(0.06)}`,
                      background: white(0.03), color: settled ? tones.greyText : tones.textMist,
                      cursor: file ? 'pointer' : 'default' }}
                  >
                    <div style={{ fontSize: '0.84rem' }}>
                      <span style={{ fontFamily: 'var(--font-mono), monospace', fontSize: '0.72rem', color: tones.greyText }}>
                        {item.changed_on}
                      </span>{' '}
                      <span style={{ fontWeight: 600 }}>{item.title}</span>{' '}
                      <span style={{ color: settled ? tones.greyText : 'var(--hb-cyan-bright)' }}>· {item.lifecycle}</span>
                    </div>
                    {item.question && (
                      <div style={{ fontSize: '0.8rem', color: tones.greyNote, marginTop: 2 }}>Open question: {item.question}</div>
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
