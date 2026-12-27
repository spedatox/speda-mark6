// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The news desk — Friday's front page.
 *
 * Friday's line on a story IS its headline here; the newspapers' own wording
 * only appears once a story is open. The page is finite on purpose: a lead, a
 * few more, and an end. Everything else stays behind "the rest". On a narrow
 * column the open story takes the whole surface instead of sitting beside the
 * page. SPEDA Go's twin is ui/news/NewsScreen.kt.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { AppConfig } from '../lib/types'
import {
  newsApi, newsQuestion, newsSections, newsScript, newsTime,
  type NewsDeskData, type NewsHeadline, type NewsStory, type NewsTopic,
} from '../lib/news'
import { useT } from '../lib/i18n'
import { VoiceSession } from '../lib/voice'
import { useSettings } from '../store/settings'
import AgentMark from './AgentMark'
import '../theme/news-desk.css'

export const NEWS_AGENT = 'nightcrawler'

function openLink(url: string | null) {
  if (!url) return
  if (window.api?.openExternal) window.api.openExternal(url)
  else window.open(url, '_blank', 'noopener')
}

/** The header's Listen button: Friday reads the page, and a second press stops it. */
export function NewsListen({ config, desk }: { config: AppConfig; desk: NewsDeskData | null }) {
  const t = useT().news
  const session = useRef<VoiceSession | null>(null)
  const [on, setOn] = useState(false)
  const stop = useCallback(() => { session.current?.stop(); session.current = null; setOn(false) }, [])
  useEffect(() => stop, [stop])
  const edition = desk?.edition
  if (!edition?.stories.length) return null
  const start = () => {
    const voice = new VoiceSession(config, { agentId: NEWS_AGENT, locale: edition.language })
    session.current = voice
    voice.onState = s => { if (s === 'idle' && session.current === voice) stop() }
    void voice.resume()
    voice.feed(newsScript(edition))
    voice.finish()
    setOn(true)
  }
  return <button className="news-listen" onClick={on ? stop : start} aria-pressed={on}>
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d={on ? 'M7 6h10v12H7z' : 'M7 4.5v15l12-7.5z'} /></svg>
    {on ? t.stop : t.listen}
  </button>
}

interface Props {
  config: AppConfig
  desk: NewsDeskData | null
  offline: boolean
  reload: () => Promise<void>
  topicId: number | null
  onTopic: (id: number | null) => void
  onAsk: (message: string) => void
}

export default function NewsDesk({ config, desk, offline, reload, topicId, onTopic, onAsk }: Props) {
  const t = useT().news
  const locale = useSettings().settings.locale
  const [picked, setPicked] = useState<number | null>(null)
  const [rest, setRest] = useState(false)
  const [failed, setFailed] = useState(false)
  const edition = desk?.edition
  // A story muted a moment ago stays open so muting it can be undone.
  const stories = useMemo(() => edition?.stories.filter(s => !s.muted) ?? [], [edition])
  const [wanted, setSection] = useState<string | null>(null)
  const sections = newsSections(stories)
  const section = wanted && sections.includes(wanted) ? wanted : null
  const shown = section ? stories.filter(s => s.section === section) : stories
  const open = edition?.stories.find(s => s.id === picked) ?? shown[0]
  const full = picked !== null || topicId !== null
  useEffect(() => { setPicked(null) }, [edition?.id])
  useEffect(() => { void reload() }, [reload])

  const act = async (work: Promise<unknown>) => {
    setFailed(false)
    try { await work; await reload() } catch { setFailed(true) }
  }
  const pick = (id: number) => { onTopic(null); setPicked(id) }
  const back = () => { onTopic(null); setPicked(null) }
  const sources = (s: NewsStory) => `${t.sources(s.sources.length)}, ${newsTime(s.at, locale)}`

  if (!desk || (!edition && topicId === null)) {
    return <div className="news-desk"><div className="news-empty">
      {!desk ? <p>{offline ? t.offline : t.loading}</p>
        : desk.writing ? <p>{t.writing}</p>
        : <><p>{desk.failed ? t.failed : t.none}</p>
            <button className="news-pill" onClick={() => void act(newsApi.write(config))}>{t.writeNow}</button></>}
      {failed && <p role="alert">{t.actionFailed}</p>}
    </div></div>
  }

  const [lead, ...others] = shown
  return <div className={full ? 'news-desk news-open' : 'news-desk'}><div className="news-columns">
    <div className="news-page">
      {rest ? <Rest config={config} desk={desk} onBack={() => setRest(false)}
          onUnmute={id => void act(newsApi.drop(config, id))} />
        : <>
          {sections.length > 1 && <Filter options={sections.map(s => [s, s])} value={section} onChange={s => { back(); setSection(s) }} />}
          {lead && <button className="news-lead" aria-current={topicId === null && open?.id === lead.id} onClick={() => pick(lead.id)}>
            <h2>{lead.take}</h2>
            {lead.sub && <p>{lead.sub}</p>}
            <span className="news-meta">{[lead.section, sources(lead)].filter(Boolean).join(', ')}</span>
          </button>}
          {others.map(s => <button key={s.id} className="news-row" aria-current={topicId === null && open?.id === s.id} onClick={() => pick(s.id)}>
            <h3>{s.take}</h3>
            <span className="news-meta"><em>{s.section}</em> <span>{sources(s)}</span></span>
          </button>)}
          <div className="news-end">
            <span>{edition && edition.day !== desk.today ? `${t.fromDay(newsDay(edition.day, locale))} ` : ''}
              {desk.writing ? t.writing : edition ? t.end(stories.length, edition.headline_count.toLocaleString(locale === 'tr' ? 'tr-TR' : 'en-GB')) : t.none}</span>
            <button onClick={() => setRest(true)}>{t.rest}</button>
          </div>
        </>}
    </div>
    <section className="news-pane hb-holo">
      {topicId !== null
        ? <TopicPane key={topicId} config={config} id={topicId} onBack={back} onSeen={reload}
            onDrop={() => { onTopic(null); void act(newsApi.drop(config, topicId)) }} />
        : open && edition && <StoryPane key={open.id} story={open} onBack={back} failed={failed}
            onFollow={() => void act(open.topic_id && !open.muted ? newsApi.drop(config, open.topic_id) : newsApi.mark(config, edition.id, open.id, false))}
            onMute={() => { setPicked(open.id); void act(open.muted && open.topic_id ? newsApi.drop(config, open.topic_id) : newsApi.mark(config, edition.id, open.id, true)) }}
            onAsk={q => onAsk(newsQuestion(q, open))} />}
    </section>
  </div></div>
}

export function newsDay(day: string, locale: 'en' | 'tr'): string {
  return new Date(`${day}T12:00:00`).toLocaleDateString(locale === 'tr' ? 'tr-TR' : 'en-GB', { day: 'numeric', month: 'long', weekday: 'long' })
}

function Back({ onClick }: { onClick: () => void }) {
  const t = useT().news
  return <button className="news-back" onClick={onClick}>
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>{t.title}
  </button>
}

function StoryPane({ story, onBack, onFollow, onMute, onAsk, failed }: {
  story: NewsStory; onBack: () => void; onFollow: () => void; onMute: () => void; onAsk: (q: string) => void; failed: boolean
}) {
  const t = useT().news
  const locale = useSettings().settings.locale
  const [question, setQuestion] = useState('')
  const following = story.topic_id !== null && !story.muted
  return <>
    <div className="news-scroll">
      <Back onClick={onBack} />
      <h2>{story.headline}</h2>
      <p className="news-meta">{story.sources.map((s, i) => <span key={s.outlet}>{i > 0 && ', '}
        {s.url ? <button className="news-link" onClick={() => openLink(s.url)}>{s.outlet}</button> : s.outlet}</span>)}</p>
      <div className="news-said"><AgentMark agentId={NEWS_AGENT} size={20} finish="flat" /><p>{story.say}</p></div>
      {story.facts.length > 0 && <><h4>{t.known}</h4>
        {story.facts.map(f => <p key={f.text} className="news-fact">{f.text} <span>{f.outlets.join(', ')}</span></p>)}</>}
      {story.developments.length > 0 && <><h4>{t.unfolded}</h4>
        <dl className="news-steps">{story.developments.map((d, i) => <div key={i}><dt>{newsTime(d.at, locale)}</dt><dd>{d.text}</dd></div>)}</dl></>}
    </div>
    {(story.muted || failed) && <p className="news-note" role="status">{failed ? t.actionFailed : t.muted(story.subject)}</p>}
    <div className="news-acts">
      {!story.muted && <button className="news-pill" aria-pressed={following} onClick={onFollow}>{following ? t.following : t.follow}</button>}
      <button className={story.muted ? 'news-pill' : 'news-quiet'} onClick={onMute}>{story.muted ? t.undo : t.mute}</button>
    </div>
    <form className="news-ask" onSubmit={e => { e.preventDefault(); if (question.trim()) onAsk(question) }}>
      <input value={question} onChange={e => setQuestion(e.target.value)} placeholder={t.ask} aria-label={t.ask} />
      <button disabled={!question.trim()} aria-label={t.send}>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6" /></svg></button>
    </form>
  </>
}

function TopicPane({ config, id, onBack, onDrop, onSeen }: {
  config: AppConfig; id: number; onBack: () => void; onDrop: () => void; onSeen: () => Promise<void>
}) {
  const t = useT().news
  const locale = useSettings().settings.locale
  const [topic, setTopic] = useState<NewsTopic | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    newsApi.topic(config, id).then(async next => {
      if (!alive) return
      setTopic(next)
      await newsApi.seen(config, id)
      await onSeen()
    }).catch(() => { if (alive) setFailed(true) })
    return () => { alive = false }
  }, [config, id, onSeen])
  return <>
    <div className="news-scroll">
      <Back onClick={onBack} />
      <h2>{topic?.name ?? (failed ? t.offline : t.loading)}</h2>
      {topic && <p className="news-meta">{topic.items.length ? t.unfolded : t.quiet}</p>}
      {topic?.items.map(i => <button key={i.id} className="news-report" onClick={() => openLink(i.url)}>
        <span className="news-meta">{newsTime(i.at, locale)}, {i.outlet}{i.new && i.changed && <b>{t.isNew}</b>}</span>
        <strong>{i.note}</strong>
        {i.note !== i.title && <span className="news-meta">{i.title}</span>}
      </button>)}
    </div>
    <div className="news-acts"><button className="news-pill" onClick={onDrop}>{t.unfollow}</button></div>
  </>
}

/** One topic at a time; pressing the chosen one again shows everything. */
function Filter({ options, value, onChange }: { options: [string, string][]; value: string | null; onChange: (v: string | null) => void }) {
  const t = useT().news
  return <div className="news-filter" role="group" aria-label={t.filter}>
    <button aria-pressed={value === null} onClick={() => onChange(null)}>{t.all}</button>
    {options.map(([id, name]) => <button key={id} aria-pressed={value === id} onClick={() => onChange(value === id ? null : id)}>{name}</button>)}
  </div>
}

/** Every other headline of the last two days, and what has been muted. */
function Rest({ config, desk, onBack, onUnmute }: {
  config: AppConfig; desk: NewsDeskData; onBack: () => void; onUnmute: (id: number) => void
}) {
  const t = useT().news
  const [topic, setTopic] = useState<string | null>(null)
  return <>
    <button className="news-back news-always" onClick={onBack}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="M15 5l-7 7 7 7" /></svg>{t.frontPage}
    </button>
    <Filter options={Object.entries(t.topics)} value={topic} onChange={setTopic} />
    {desk.muted.length > 0 && <div className="news-mutes"><span className="news-meta">{t.mutedTopics}</span>
      {desk.muted.map(m => <button key={m.id} className="news-pill" onClick={() => onUnmute(m.id)} title={t.unmute(m.name)} aria-label={t.unmute(m.name)}>{m.name} ×</button>)}</div>}
    <Headlines key={topic} config={config} desk={desk} topic={topic} />
  </>
}

function Headlines({ config, desk, topic }: { config: AppConfig; desk: NewsDeskData; topic: string | null }) {
  const t = useT().news
  const locale = useSettings().settings.locale
  const [rows, setRows] = useState<NewsHeadline[]>([])
  const [state, setState] = useState<'loading' | 'more' | 'end' | 'failed'>('loading')
  const onPage = useMemo(() => new Set(desk.edition?.stories.flatMap(s => s.item_ids)), [desk.edition])
  const load = useCallback(async (before?: number) => {
    setState('loading')
    try {
      const page = await newsApi.headlines(config, before, topic)
      setRows(old => before ? [...old, ...page] : page)
      setState(page.length < 60 ? 'end' : 'more')
    } catch { setState('failed') }
  }, [config, topic])
  useEffect(() => { void load() }, [load])
  return <>
    {rows.filter(r => !onPage.has(r.id)).map(r => <button key={r.id} className="news-row news-row-small" onClick={() => openLink(r.url)}>
      <h3>{r.title}</h3><span className="news-meta"><em>{r.outlet}</em> <span>{newsTime(r.at, locale)}</span></span>
    </button>)}
    <div className="news-end">{state === 'loading' ? <span>{t.loading}</span>
      : state === 'end' ? <span>{t.noMore}</span>
      : <button onClick={() => void load(rows.at(-1)?.id)}>{state === 'failed' ? t.retry : t.more}</button>}</div>
  </>
}
