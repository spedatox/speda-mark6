// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { commitMemoryFile, deleteMemoryFile, fetchContinuityLog, fetchOwnerModel, renameMemoryFile, restoreMemoryRevision } from '../lib/api'
import type { ContinuityLogSnapshot, MemoryFileInfo, OwnerModelSnapshot } from '../lib/api'
import { RecordChanged, bankRecords, findRecords, iaconApi, isOverdue, recordDate } from '../lib/iacon'
import type { BankId, IaconBoard, IaconChapter, IaconOrigin, IaconRecord } from '../lib/iacon'
import { useT } from '../lib/i18n'
import type { AppConfig } from '../lib/types'
import { useSettings } from '../store/settings'
import IaconMap from './IaconMap'
import MemoryEditorModal from './MemoryEditorModal'
import StateEditorModal from './StateEditorModal'
import '../theme/iacon.css'

type View = { at: 'home' } | { at: 'known' } | { at: 'new-note' } | { at: 'bank'; id: BankId } | { at: 'record'; id: string } | { at: 'chapter'; id: string }
type Editor = { kind: 'state'; file?: IaconRecord } | { kind: 'document'; file: MemoryFileInfo } | null

const PLUGINS = [remarkGfm]
const PAGE = 120
/** Banks whose records are names; the others are sentences and need a line each. */
const NAMED = new Set<BankId>(['person', 'organization', 'place', 'project', 'course'])

/** One record as a line in a list. */
function Row({ record, onOpen, note, pick }: {
  record: IaconRecord; onOpen: (r: IaconRecord) => void; note?: string; pick?: { on: boolean; toggle: () => void }
}) {
  const t = useT().iacon
  const { settings } = useSettings()
  const late = isOverdue(record)
  const side = note ?? (record.bank === 'open' && record.review_on
    ? recordDate({ date: record.review_on, until: null }, settings.locale) : recordDate(record, settings.locale))
  return <button className="iac-row" onClick={pick ? pick.toggle : () => onOpen(record)} disabled={pick && !record.editable}
    role={pick ? 'checkbox' : undefined} aria-checked={pick?.on}>
    {pick && <span className="iac-tick" aria-hidden="true">{pick.on ? '✓' : ''}</span>}
    <span className="iac-row-body">
      <strong>{record.title}</strong>
      {record.text && record.text !== record.title && <span>{record.text}</span>}
    </span>
    {side && <span className="iac-side" data-late={late || undefined}>{side}{late && <em>{t.overdue}</em>}</span>}
  </button>
}

/** Iacon's own face: the whole memory as a map, and beside it whatever is open. */
export default function Iacon({ config, start, onClose, onChanged }: {
  config: AppConfig; start?: BankId | null; onClose: () => void; onChanged?: (board: IaconBoard) => void
}) {
  const t = useT().iacon
  const [board, setBoard] = useState<IaconBoard | null>(null)
  const [offline, setOffline] = useState(false)
  const [trail, setTrail] = useState<View[]>(start ? [{ at: 'home' }, { at: 'bank', id: start }] : [{ at: 'home' }])
  const [query, setQuery] = useState('')
  const [editor, setEditor] = useState<Editor>(null)
  const [picked, setPicked] = useState<Set<string> | null>(null)
  const [asking, setAsking] = useState<string[] | null>(null)
  const [notice, setNotice] = useState<{ text: string; undo?: string[] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [editing, setEditing] = useState(false)
  const pane = useRef<HTMLDivElement>(null)
  const changed = useRef(onChanged)
  changed.current = onChanged

  const reload = useCallback(async () => {
    try {
      const next = await iaconApi.board(config)
      setBoard(next); setOffline(false); changed.current?.(next)
      return next
    } catch { setOffline(true); return null }
  }, [config])
  useEffect(() => { void reload() }, [reload])

  const view = trail[trail.length - 1]
  const searching = query.trim().length > 0
  const go = (next: View) => { setQuery(''); setPicked(null); setAsking(null); setEditing(false); setNotice(null); setTrail(old => [...old, next]) }
  const back = () => {
    setEditing(false); setAsking(null)
    if (searching) setQuery('')
    else if (picked) setPicked(null)
    else if (trail.length > 1) setTrail(old => old.slice(0, -1))
    else onClose()
  }
  const open = (record: IaconRecord) => go({ at: 'record', id: record.record_id })
  const openBank = (id: BankId) => { setQuery(''); setPicked(null); setAsking(null); setEditing(false); setNotice(null); setTrail([{ at: 'home' }, { at: 'bank', id }]) }
  useEffect(() => { pane.current?.scrollTo(0, 0) }, [trail, searching])

  // Escape goes back one step here; the board underneath must not hear it.
  const onEscape = useRef(back)
  onEscape.current = () => {
    if (asking) setAsking(null)
    else if (editing) setEditing(false)
    else back()
  }
  useEffect(() => {
    if (editor) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.stopImmediatePropagation(); onEscape.current()
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [editor])

  const byId = useMemo(() => new Map(board?.records.map(r => [r.record_id, r])), [board])
  const found = useMemo(() => (board && searching ? findRecords(board.records, query) : []), [board, query, searching])
  const record = view.at === 'record' ? byId.get(view.id) : undefined
  const chapter = view.at === 'chapter' ? board?.chapters.find(c => c.id === view.id) : undefined
  const lit = useMemo(() => {
    if (searching) return { center: null, ids: new Set(found.map(r => r.record_id)) }
    if (record) return { center: record.record_id, ids: new Set([record.record_id, ...record.related.map(r => r.record_id)]) }
    return chapter ? { center: null, ids: new Set(chapter.record_ids) } : null
  }, [searching, found, record, chapter])

  const forget = async (ids: string[]) => {
    setBusy(true)
    const gone: string[] = []
    for (const id of ids) {
      const target = byId.get(id)
      try { if (target) { await deleteMemoryFile(config, target.path); gone.push(id) } } catch { /* counted below */ }
    }
    setBusy(false); setAsking(null); setPicked(null)
    await reload()
    if (view.at === 'record' && gone.includes(view.id)) setTrail(old => old.slice(0, -1))
    setNotice(gone.length === ids.length ? { text: t.forgotten(gone.length), undo: gone } : { text: t.failed, undo: gone.length ? gone : undefined })
  }
  const undo = async (ids: string[]) => {
    setBusy(true)
    try {
      for (const id of ids) {
        const last = (await iaconApi.origin(config, id)).history.find(h => !h.removed)
        if (last) await restoreMemoryRevision(config, last.id)
      }
      setNotice({ text: t.restored })
    } catch { setNotice({ text: t.failed }) }
    setBusy(false)
    await reload()
  }
  const saved = async () => { setEditor(null); await reload(); setNotice({ text: t.saved }) }

  const confirm = asking && <div className="iac-confirm" role="alertdialog" aria-label={t.forget}>
    <p>{t.forgetAsk(asking.length)}</p>
    <button className="hb-btn iac-btn iac-danger" disabled={busy} onClick={() => void forget(asking)}>{t.forget}</button>
    <button className="hb-btn iac-btn" disabled={busy} autoFocus onClick={() => setAsking(null)}>{t.cancel}</button>
  </div>

  let body: React.ReactNode
  if (!board) body = <div className="iac-empty">{offline ? <><p>{t.offline}</p><button className="hb-btn iac-btn" onClick={() => void reload()}>{t.retry}</button></> : <p role="status">{t.loading}</p>}</div>
  else if (searching) body = found.length
    ? <><h2>{t.results(found.length)}</h2><Rows records={found} onOpen={open} noteBank /></>
    : <p className="iac-quiet">{t.none(query.trim())}</p>
  else if (view.at === 'bank') {
    const rows = bankRecords(board, view.id)
    body = <>
      <div className="iac-head">
        <h2>{t.banks[view.id]}<small>{rows.length}</small></h2>
        {view.id === 'open' && <button className="hb-btn iac-btn" onClick={() => setEditor({ kind: 'state' })}>{t.newItem}</button>}
        {view.id === 'original' && <button className="hb-btn iac-btn" onClick={() => go({ at: 'new-note' })}>{t.newNote}</button>}
        {rows.some(r => r.editable) && <button className="hb-btn iac-btn" onClick={() => { setPicked(picked ? null : new Set()); setAsking(null) }}>{picked ? t.done : t.select}</button>}
      </div>
      {picked && !asking && <div className="iac-picked"><span>{t.selected(picked.size)}</span>
        <button className="hb-btn iac-btn iac-danger" disabled={!picked.size || busy} onClick={() => setAsking([...picked])}>{t.forget}</button></div>}
      {confirm}
      {rows.length ? <Rows key={view.id} records={rows} onOpen={open} picked={picked} onPick={id => setPicked(old => {
        const next = new Set(old); next.has(id) ? next.delete(id) : next.add(id); return next
      })} /> : <p className="iac-quiet">{t.empty}</p>}
    </>
  } else if (record) body = <RecordView key={`${record.record_id}:${record.version}`} config={config} record={record} board={board} byId={byId} editing={editing} setEditing={setEditing}
    onOpen={open} onChapter={c => go({ at: 'chapter', id: c.id })} confirm={confirm} onForget={() => setAsking([record.record_id])}
    onEditor={setEditor} onSaved={async text => { setEditing(false); await reload(); setNotice({ text }) }} onStale={reload} />
  else if (chapter) body = <article className="iac-record">
    <span className="iac-kind">{t.chapter}</span><h1>{chapter.title}</h1>
    <div className="prose"><ReactMarkdown remarkPlugins={PLUGINS}>{chapter.summary}</ReactMarkdown></div>
    <Rows records={chapter.record_ids.map(id => byId.get(id)).filter((r): r is IaconRecord => !!r)} onOpen={open} noteBank />
  </article>
  else if (view.at === 'known') body = <Known config={config} byId={byId} onOpen={open} />
  else if (view.at === 'new-note') body = <NewNote config={config} board={board} onCancel={back}
    onCreated={async file => { setTrail(old => old.slice(0, -1)); await reload(); setEditor({ kind: 'document', file }) }} />
  else {
    const waiting = bankRecords(board, 'open'), late = waiting.filter(r => isOverdue(r))
    const look = (late.length ? late : waiting).slice(0, 6)
    body = <>
      {look.length > 0 && <section>
        <div className="iac-head"><h2>{t.needsLook}</h2>
          {waiting.length > look.length && <button className="iac-more" onClick={() => openBank('open')}>{t.allOpen(waiting.length)}</button>}</div>
        {look.map(r => <Row key={r.record_id} record={r} onOpen={open} />)}
      </section>}
      {board.chapters.length > 0 && <section>
        <h2>{t.chapters}</h2>
        {board.chapters.map(c => <button key={c.id} className="iac-chapter" onClick={() => go({ at: 'chapter', id: c.id })}>
          <strong>{c.title}</strong><span>{c.summary.replace(/[#*_`>]/g, '')}</span></button>)}
      </section>}
      {!look.length && !board.chapters.length && <p className="iac-quiet">{t.empty}</p>}
    </>
  }

  const bank = view.at === 'bank' ? view.id : null
  return <div className="iac" role="dialog" aria-modal="true" aria-label={t.title}>
    <header className="iac-top">
      <button className="iac-mark" onClick={() => { setQuery(''); setTrail([{ at: 'home' }]) }}>{t.title}</button>
      {board && <span className="iac-size">{t.size(board.records.length, board.chapters.length)}</span>}
      <input type="search" className="iac-search" value={query} placeholder={t.search} aria-label={t.search} onChange={e => { setQuery(e.target.value); setPicked(null); setEditing(false) }} />
      <button className="hb-btn iac-btn" aria-pressed={view.at === 'known'} onClick={() => view.at !== 'known' && go({ at: 'known' })}>{t.known}</button>
      <button className="hb-btn iac-btn" onClick={onClose}>{t.close}</button>
    </header>
    {board && <nav className="iac-banks" aria-label={t.title}>
      {board.banks.filter(b => b.count || b.id === 'open' || b.id === 'original').map(b => <button key={b.id} data-bank={b.id} aria-current={bank === b.id || (!searching && record?.bank === b.id) || undefined} onClick={() => openBank(b.id)}>
        <i aria-hidden="true" />{t.banks[b.id]}<small>{b.count}</small></button>)}
    </nav>}
    <div className="iac-stage">{board && <IaconMap board={board} bank={bank} lit={lit} onBank={openBank} onRecord={open} />}</div>
    <main className="iac-pane hb-holo" ref={pane}>
      {(trail.length > 1 || searching) && <button className="iac-back" onClick={back}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>{t.back}</button>}
      {notice && <p className="iac-notice" role="status">{notice.text}{notice.undo && <button disabled={busy} onClick={() => void undo(notice.undo!)}>{t.undo}</button>}</p>}
      {board && offline && <p className="iac-notice" role="status">{t.offline}<button onClick={() => void reload()}>{t.retry}</button></p>}
      {body}
    </main>
    {editor?.kind === 'state' && <StateEditorModal config={config} file={editor.file} onClose={() => setEditor(null)} onSaved={() => void saved()} />}
    {editor?.kind === 'document' && <MemoryEditorModal config={config} file={editor.file} onClose={() => { setEditor(null); void reload() }} />}
  </div>
}

function Rows({ records, onOpen, picked, onPick, noteBank, first = PAGE }: {
  records: IaconRecord[]; onOpen: (r: IaconRecord) => void; first?: number; picked?: Set<string> | null; onPick?: (id: string) => void; noteBank?: boolean
}) {
  const t = useT().iacon
  const [most, setMost] = useState(first)
  return <div>
    {records.slice(0, most).map(r => <Row key={r.record_id} record={r} onOpen={onOpen} note={noteBank ? t.one[r.bank] : undefined}
      pick={picked && onPick ? { on: picked.has(r.record_id), toggle: () => onPick(r.record_id) } : undefined} />)}
    {records.length > most && <button className="iac-more" onClick={() => setMost(n => n + PAGE)}>{t.allOpen(records.length)}</button>}
  </div>
}

function RecordView({ config, record, board, byId, editing, setEditing, confirm, onOpen, onChapter, onForget, onEditor, onSaved, onStale }: {
  config: AppConfig; record: IaconRecord; board: IaconBoard; byId: Map<string, IaconRecord>; editing: boolean; setEditing: (on: boolean) => void
  confirm: React.ReactNode; onOpen: (r: IaconRecord) => void; onChapter: (c: IaconChapter) => void; onForget: () => void
  onEditor: (e: Editor) => void; onSaved: (notice: string) => Promise<void>; onStale: () => Promise<unknown>
}) {
  const t = useT().iacon
  const { settings } = useSettings()
  const document = record.bank === 'original', state = record.kind === 'state'
  const [origin, setOrigin] = useState<IaconOrigin | null>(null)
  const [name, setName] = useState(document ? record.path.replace(/^\/memories\//, '') : record.title)
  const [text, setText] = useState(record.text)
  const [aliases, setAliases] = useState(record.aliases.join(', '))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    iaconApi.origin(config, record.record_id).then(o => { if (live) setOrigin(o) }).catch(() => {})
    return () => { live = false }
  }, [config, record.record_id])

  const save = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      if (document) await renameMemoryFile(config, record.path, `/memories/${name.trim()}`)
      else await iaconApi.save(config, record, { title: name.trim(), text: text.trim(),
        ...(record.kind === 'entity' ? { aliases: aliases.split(',').map(a => a.trim()).filter(Boolean) } : {}) })
      await onSaved(t.saved)
    } catch (err) {
      setError(err instanceof RecordChanged ? t.changed : t.failed)
      setBusy(false)
    }
  }
  const restore = async (id: number) => {
    setBusy(true)
    try { await restoreMemoryRevision(config, id); await onSaved(t.restored) } catch { setError(t.failed); setBusy(false) }
  }
  const linked = record.related.map(r => byId.get(r.record_id)).filter((r): r is IaconRecord => !!r)
  const related = new Map(board.banks.map(b => [b.id, bankRecords({ ...board, records: linked }, b.id)] as const).filter(([, rows]) => rows.length))
  const chapters = board.chapters.filter(c => c.record_ids.includes(record.record_id))
  const facts: [string, string][] = ([
    [t.ask, record.bank === 'open' ? record.question : null], [t.endsWhen, record.bank === 'open' ? record.ends_when : null],
    [t.review, record.bank === 'open' && record.review_on ? recordDate({ date: record.review_on, until: null }, settings.locale) : null],
    [t.countermeasure, record.countermeasure], [t.aliases, record.aliases.join(', ')],
  ] as [string, string | null][]).filter((f): f is [string, string] => !!f[1])

  if (editing) return <form className="iac-form" onSubmit={e => void save(e)}>
    <label>{document ? t.notePath : t.name}<input required maxLength={256} value={name} autoFocus onChange={e => setName(e.target.value)} /></label>
    {!document && <label>{t.text}<textarea required maxLength={8000} rows={12} value={text} onChange={e => setText(e.target.value)} /></label>}
    {record.kind === 'entity' && <label>{t.aliases}<input value={aliases} placeholder={t.aliasHint} onChange={e => setAliases(e.target.value)} /></label>}
    {error && <p role="alert" className="iac-error">{error}{error === t.changed && <button type="button" className="iac-more" onClick={() => void onStale()}>{t.retry}</button>}</p>}
    <div className="iac-actions"><button className="hb-btn hb-btn-tint iac-btn" disabled={busy || !name.trim() || (!document && !text.trim())}>{busy ? t.saving : t.save}</button>
      <button type="button" className="hb-btn iac-btn" disabled={busy} onClick={() => setEditing(false)}>{t.cancel}</button></div>
  </form>

  return <article className="iac-record" data-bank={record.bank}>
    <span className="iac-kind">{t.one[record.bank]}{record.status && state ? ` · ${t.status[record.status] ?? record.status}` : ''}{record.date ? ` · ${recordDate(record, settings.locale)}` : ''}</span>
    <h1>{record.title}</h1>
    {document ? <div className="prose"><ReactMarkdown remarkPlugins={PLUGINS}>{record.content}</ReactMarkdown></div>
      : record.text ? <p className="iac-text">{record.text}</p> : <p className="iac-quiet">{t.blank}</p>}
    {facts.length > 0 && <dl>{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>}
    {record.editable || state ? <div className="iac-actions">
      <button className="hb-btn iac-btn" onClick={() => (state ? onEditor({ kind: 'state', file: record }) : document ? onEditor({ kind: 'document', file: record }) : setEditing(true))}>{document ? t.editText : t.edit}</button>
      {document && <button className="hb-btn iac-btn" onClick={() => setEditing(true)}>{t.rename}</button>}
      {record.editable && <button className="hb-btn iac-btn" onClick={onForget}>{t.forget}</button>}
    </div> : <p className="iac-quiet">{t.readOnly}</p>}
    {confirm}
    {error && <p role="alert" className="iac-error">{error}</p>}
    {related.size > 0 && <section><h2>{t.connected}</h2>
      {[...related].map(([bank, rows]) => <div key={bank} className="iac-links"><h3>{t.banks[bank]}</h3>
        {NAMED.has(bank) ? <div>{rows.map(r => <button key={r.record_id} data-bank={r.bank} onClick={() => onOpen(r)}><i aria-hidden="true" />{r.title}</button>)}</div>
          : <Rows records={rows} onOpen={onOpen} first={5} />}</div>)}
    </section>}
    {chapters.length > 0 && <section><h2>{t.inChapters}</h2>
      {chapters.map(c => <button key={c.id} className="iac-chapter" onClick={() => onChapter(c)}><strong>{c.title}</strong></button>)}</section>}
    {origin && origin.said.length > 0 && <section><h2>{t.said}</h2>
      {origin.said.map((s, i) => <blockquote key={i}><p>{s.quote}</p><footer>{t.saidBy[s.by as keyof typeof t.saidBy] ?? s.by}, {recordDate({ date: s.at, until: null }, settings.locale)}</footer></blockquote>)}
    </section>}
    {origin && origin.history.length > 1 && <details><summary>{t.history}<small>{origin.history.length - 1}</small></summary>
      {origin.history.slice(1).map(h => <div key={h.id} className="iac-version"><span>{recordDate({ date: h.at, until: null }, settings.locale)}</span>
        <strong>{h.title.startsWith('/memories/') ? h.title.slice(10) : h.title}</strong><p>{h.removed ? t.removed : h.text}</p>
        {!h.removed && record.editable && <button className="iac-more" disabled={busy} onClick={() => void restore(h.id)}>{t.restore}</button>}</div>)}
    </details>}
  </article>
}

/** What every agent is given on every turn, and the items that changed lately. */
function Known({ config, byId, onOpen }: { config: AppConfig; byId: Map<string, IaconRecord>; onOpen: (r: IaconRecord) => void }) {
  const t = useT().iacon
  const [model, setModel] = useState<OwnerModelSnapshot | null | undefined>()
  const [log, setLog] = useState<ContinuityLogSnapshot | null>(null)
  useEffect(() => {
    let live = true
    void fetchOwnerModel(config).then(m => { if (live) setModel(m) })
    void fetchContinuityLog(config).then(l => { if (live) setLog(l) })
    return () => { live = false }
  }, [config])
  const entry = (item: { handle: string; stable_key: string; title: string }, text: string, side?: string) => {
    const source = byId.get(item.stable_key.replace(/^iacon:/, ''))
    return <button key={item.handle} className="iac-row" disabled={!source} onClick={() => source && onOpen(source)}>
      <span className="iac-row-body iac-full"><strong>{item.title}</strong><span>{text}</span></span>{side && <span className="iac-side">{side}</span>}</button>
  }
  return <>
    <h2>{t.known}</h2><p className="iac-quiet">{t.knownNote}</p>
    {model === undefined ? <p role="status" className="iac-quiet">…</p> : !model?.available || !model.enabled ? <p className="iac-quiet">{t.knownOff}</p>
      : !model.items.length ? <p className="iac-quiet">{t.knownNone}</p>
      : (['core', 'person', 'project', 'course'] as const).filter(k => model.items.some(i => i.kind === k)).map(k => <section key={k}>
        <h2>{t.knownKinds[k]}</h2>{model.items.filter(i => i.kind === k).map(i => entry(i, i.text))}</section>)}
    {log?.enabled && log.items.length > 0 && <section><h2>{t.lately}</h2>{log.items.map(i => entry(i, i.question ?? '', i.changed_on))}</section>}
  </>
}

function NewNote({ config, board, onCreated, onCancel }: {
  config: AppConfig; board: IaconBoard; onCreated: (file: MemoryFileInfo) => Promise<void>; onCancel: () => void
}) {
  const t = useT().iacon
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const create = async (e: React.FormEvent) => {
    e.preventDefault()
    const path = `/memories/${name.trim().replace(/^\/+/, '').replace(/\.md$/, '')}.md`
    if (board.records.some(r => r.path === path)) { setError(t.taken); return }
    setBusy(true); setError('')
    try {
      const file = await commitMemoryFile(config, path, `# ${path.split('/').pop()!.slice(0, -3)}\n\n`, null)
      if ('conflict' in file) { setError(t.taken); setBusy(false) } else await onCreated(file)
    } catch { setError(t.failed); setBusy(false) }
  }
  return <form className="iac-form" onSubmit={e => void create(e)}>
    <h2>{t.newNote}</h2>
    <label>{t.notePath}<input required autoFocus maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
    {error && <p role="alert" className="iac-error">{error}</p>}
    <div className="iac-actions"><button className="hb-btn hb-btn-tint iac-btn" disabled={busy || !name.trim()}>{t.create}</button>
      <button type="button" className="hb-btn iac-btn" onClick={onCancel}>{t.cancel}</button></div>
  </form>
}
