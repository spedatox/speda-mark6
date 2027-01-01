// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { authHeaders } from './api'
import type { MemoryFileInfo } from './api'
import type { AppConfig } from './types'

/** Iacon as its banks. The same shapes and rules as SPEDA Go's domain/Iacon.kt. */
export type BankId = 'person' | 'organization' | 'place' | 'project' | 'course' | 'event' | 'open' | 'fact'
  | 'preference' | 'pattern' | 'closed' | 'original'

export interface IaconRecord extends MemoryFileInfo {
  record_id: string
  version: number
  bank: BankId
  title: string
  text: string
  aliases: string[]
  date: string | null
  until: string | null
  status: string | null
  salience: string | null
  review_on: string | null
  question: string | null
  ends_when: string | null
  countermeasure: string | null
  related: { record_id: string; relation: string }[]
}
export interface IaconChapter { id: string; title: string; summary: string; updated_at: string; record_ids: string[] }
export interface IaconBoard { banks: { id: BankId; count: number }[]; records: IaconRecord[]; chapters: IaconChapter[] }
export interface IaconOrigin {
  said: { quote: string; by: string; at: string }[]
  history: { id: number; by: string; at: string; title: string; removed: boolean; text: string }[]
}

export class RecordChanged extends Error {}

async function call<T>(config: AppConfig, path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${config.apiBase}/memory${path}`, {
    ...init, headers: authHeaders(config, init.body ? { 'Content-Type': 'application/json' } : {}),
  })
  if (res.status === 409) throw new RecordChanged()
  if (!res.ok) throw new Error(`${res.status}`)
  return res.json()
}

export const iaconApi = {
  board: (c: AppConfig) => call<IaconBoard>(c, '/board'),
  origin: (c: AppConfig, id: string) => call<IaconOrigin>(c, `/records/${id}/origin`),
  save: (c: AppConfig, record: IaconRecord, edit: { title: string; text: string; aliases?: string[] }) =>
    call<MemoryFileInfo>(c, `/records/${record.record_id}`, {
      method: 'PUT', body: JSON.stringify({ expected_version: record.version, ...edit }),
    }),
}

/** Letters as a person types them in a search box: no case, no accents, ı and i alike. */
export const fold = (text: string) =>
  text.toLocaleLowerCase('tr').replace(/ı/g, 'i').normalize('NFD').replace(/\p{M}/gu, '')

/** Every word has to appear; a match in the name comes before one in the text. */
export function findRecords(records: IaconRecord[], query: string): IaconRecord[] {
  const words = fold(query).split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const named: IaconRecord[] = [], told: IaconRecord[] = []
  for (const r of records) {
    const name = fold([r.title, ...r.aliases].join(' '))
    if (words.every(w => name.includes(w))) named.push(r)
    else {
      const all = `${name} ${fold(r.text)} ${r.bank === 'original' ? fold(r.content) : ''}`
      if (words.every(w => all.includes(w))) told.push(r)
    }
  }
  return [...named, ...told]
}

export const localDay = (now = new Date()) =>
  `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`

export const isOverdue = (r: IaconRecord, today = localDay()) =>
  r.bank === 'open' && r.review_on != null && r.review_on < today

const TIMED = new Set<BankId>(['event', 'closed'])

/** Names in order, happenings newest first, open items by when they need a look. */
export function bankRecords(board: IaconBoard, bank: BankId): IaconRecord[] {
  const rows = board.records.filter(r => r.bank === bank)
  if (bank === 'open') return rows.sort((a, b) => (a.review_on ?? '9').localeCompare(b.review_on ?? '9'))
  if (TIMED.has(bank)) return rows.sort((a, b) => (b.date ?? b.updated_at ?? '').localeCompare(a.date ?? a.updated_at ?? ''))
  return rows
}

/** "12 Dec 2026", or "12 Dec 2026 to 3 Jan 2027". */
export function recordDate(r: Pick<IaconRecord, 'date' | 'until'>, locale: 'en' | 'tr'): string {
  const day = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString(
    locale === 'tr' ? 'tr-TR' : 'en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
  if (!r.date) return ''
  return r.until && r.until !== r.date ? `${day(r.date)} – ${day(r.until)}` : day(r.date)
}

export interface MapPoint { record: IaconRecord; x: number; y: number; size: number }
export interface MapSector { id: BankId; from: number; to: number }
export const MAP_RADIUS = 400
const INNER = 0.2, GAP = 0.03, LEAST = 0.2, TURN = Math.PI * 2, GOLDEN = 0.6180339887498949

/** Iacon drawn whole: one sector a bank, and the more a record is connected the nearer
 *  the middle it sits. The same memory always gives the same picture, on both clients. */
export function layoutMap(board: IaconBoard): { points: MapPoint[]; sectors: MapSector[] } {
  const banks = board.banks.filter(b => b.count > 0)
  // Square roots, so four people are not lost beside four hundred events.
  const total = banks.reduce((sum, b) => sum + Math.sqrt(b.count), 0)
  const gap = banks.length > 1 ? GAP : 0
  // Each bank gets room for its name; the rest is shared out by size.
  const free = TURN - (gap + LEAST) * banks.length
  const points: MapPoint[] = [], sectors: MapSector[] = []
  let at = -TURN / 4
  for (const bank of banks) {
    const span = LEAST + free * Math.sqrt(bank.count) / total
    sectors.push({ id: bank.id, from: at, to: at + span })
    const rows = board.records.filter(r => r.bank === bank.id)
      .sort((a, b) => b.related.length - a.related.length || (a.record_id < b.record_id ? -1 : 1))
    rows.forEach((record, i) => {
      const far = MAP_RADIUS * Math.sqrt(INNER ** 2 + (1 - INNER ** 2) * (i + 0.5) / rows.length)
      const angle = at + span * (((i + 1) * GOLDEN) % 1)
      points.push({ record, x: far * Math.cos(angle), y: far * Math.sin(angle),
        size: 2.2 + Math.min(7, Math.sqrt(record.related.length) * 1.5) })
    })
    at += span + gap
  }
  return { points, sectors }
}

/** The best-connected names, leaving out any that would print over another. */
export function mapLabels(points: MapPoint[], most = 10): MapPoint[] {
  const shown: MapPoint[] = []
  const names = points.filter(p => p.record.related.length > 1 && ['person', 'organization', 'place', 'project', 'course'].includes(p.record.bank))
    .sort((a, b) => b.record.related.length - a.record.related.length || (a.record.record_id < b.record.record_id ? -1 : 1))
  for (const p of names) {
    if (shown.length === most) break
    if (shown.every(s => Math.abs(s.y - p.y) > 30 || Math.abs(s.x - p.x) > 180)) shown.push(p)
  }
  return shown
}
