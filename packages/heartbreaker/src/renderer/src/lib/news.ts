// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/** The news desk's data (app/news/desk.py). SPEDA Go's twin is domain/NewsDesk.kt. */
import { useCallback, useEffect, useState } from 'react'
import { authHeaders } from './api'
import { withQuotes } from './replyQuote'
import type { AppConfig } from './types'

export interface NewsStory {
  id: number
  take: string
  sub: string
  headline: string
  subject: string
  section: string
  say: string
  at: string
  sources: { outlet: string; url: string | null }[]
  facts: { text: string; outlets: string[] }[]
  developments: { at: string; text: string }[]
  item_ids: number[]
  topic_id: number | null
  muted: boolean
}
export interface NewsEdition {
  id: number; day: string; language: string; created_at: string; headline_count: number; stories: NewsStory[]
}
export interface NewsDeskData {
  today: string
  writing: boolean
  failed: boolean
  edition: NewsEdition | null
  topics: { id: number; name: string; new: number }[]
  muted: { id: number; name: string }[]
}
export interface NewsTopic {
  id: number; name: string
  items: { id: number; note: string; title: string; outlet: string; url: string; at: string; changed: boolean; new: boolean }[]
}
export interface NewsHeadline { id: number; title: string; url: string; outlet: string; at: string }

async function call<T>(config: AppConfig, path: string, method = 'GET', body?: unknown): Promise<T> {
  const res = await fetch(`${config.apiBase}/news${path}`, {
    method,
    headers: authHeaders(config, body ? { 'Content-Type': 'application/json' } : undefined),
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) throw new Error(`News request failed (${res.status})`)
  return res.json()
}

export const newsApi = {
  desk: (c: AppConfig) => call<NewsDeskData>(c, '/desk'),
  write: (c: AppConfig) => call(c, '/edition', 'POST'),
  mark: (c: AppConfig, edition_id: number, story_id: number, muted: boolean) =>
    call<{ id: number }>(c, '/topics', 'POST', { edition_id, story_id, muted }),
  topic: (c: AppConfig, id: number) => call<NewsTopic>(c, `/topics/${id}`),
  seen: (c: AppConfig, id: number) => call(c, `/topics/${id}/seen`, 'POST'),
  drop: (c: AppConfig, id: number) => call(c, `/topics/${id}`, 'DELETE'),
  headlines: (c: AppConfig, before?: number, category?: string | null) =>
    call<NewsHeadline[]>(c, `/items?since_hours=48&limit=60${before ? `&before_id=${before}` : ''}${category ? `&category=${category}` : ''}`),
}

/** The desk, kept current: the sidebar's counts need it even while the desk is closed. */
export function useNewsDesk(config: AppConfig) {
  const [desk, setDesk] = useState<NewsDeskData | null>(null)
  const [offline, setOffline] = useState(false)
  const { apiBase, apiKey } = config
  const reload = useCallback(async () => {
    try {
      const next = await newsApi.desk({ apiBase, apiKey } as AppConfig)
      setDesk(next)
      setOffline(false)
    } catch { setOffline(true) }
  }, [apiBase, apiKey])
  const writing = desk?.writing
  useEffect(() => {
    void reload()
    const id = setInterval(reload, writing ? 5_000 : 60_000)
    window.addEventListener('focus', reload)
    return () => { clearInterval(id); window.removeEventListener('focus', reload) }
  }, [reload, writing])
  return { desk, offline, reload }
}

const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString()

/** "today 07:00", "yesterday 17:00", "Friday 11:11", then a plain date. */
export function newsTime(iso: string, locale: 'en' | 'tr', now = new Date()): string {
  const at = new Date(iso)
  const lang = locale === 'tr' ? 'tr-TR' : 'en-GB'
  const time = at.toLocaleTimeString(lang, { hour: '2-digit', minute: '2-digit' }).replace(':', locale === 'tr' ? '.' : ':')
  const yesterday = new Date(now); yesterday.setDate(now.getDate() - 1)
  const days = (now.getTime() - at.getTime()) / 86_400_000
  const day = sameDay(at, now) ? (locale === 'tr' ? 'bugün' : 'today')
    : sameDay(at, yesterday) ? (locale === 'tr' ? 'dün' : 'yesterday')
    : days >= 0 && days < 6 ? at.toLocaleDateString(lang, { weekday: 'long' }).toLocaleLowerCase(lang)
    : at.toLocaleDateString(lang, { day: 'numeric', month: 'long' })
  return `${locale === 'en' ? day.replace(/^[mtwfs]/, c => (day === 'today' || day === 'yesterday' ? c : c.toUpperCase())) : day} ${time}`
}

/** The page's own topics, in page order. */
export const newsSections = (stories: NewsStory[]) => [...new Set(stories.map(s => s.section).filter(Boolean))]

/** What Friday reads aloud: each line, then what they have to say about it. */
export function newsScript(edition: NewsEdition): string {
  return edition.stories.filter(s => !s.muted).map(s => [s.take, s.sub || s.say].join(' ')).join('\n\n')
}

/** The owner's question, quoting the story it is about. */
export function newsQuestion(question: string, story: NewsStory): string {
  const links = story.sources.filter(s => s.url).slice(0, 4).map(s => `[${s.outlet}](${s.url!.replace(/\(/g, '%28').replace(/\)/g, '%29')})`)
  return withQuotes([[`**${story.headline}**`, story.take, links.join(', ')].filter(Boolean).join('\n')], question.trim())
}
