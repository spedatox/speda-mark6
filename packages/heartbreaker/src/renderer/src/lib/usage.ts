// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { authHeaders } from './api'
import type { AppConfig } from './types'

/** Token ledger (Igor /usage): totals, breakdowns and single model calls. */

export interface UsageSums {
  calls: number
  input_tokens: number
  cached_tokens: number
  cache_write_tokens: number
  output_tokens: number
  reasoning_tokens: number
  cost_microdollars: number
  rejected_calls: number
  unpriced_calls: number
  unreported_calls: number
  missed_calls: number
}

export type UsageDimension = 'purpose' | 'model' | 'agent_id' | 'day' | 'cache_reason'
export type UsageFilters = Partial<Record<UsageDimension | 'request_id', string>>

export interface UsageGroup extends UsageSums { key: string }

export interface UsageTurn extends UsageSums {
  turn: string
  agent_id: string
  purpose: string
  detail: string | null
  session_id: number | null
  created_at: string
}

export interface UsageSummary {
  days: number
  totals: UsageSums
  groups: Record<UsageDimension, UsageGroup[]>
  turns: UsageTurn[]
  composition: { kind: string; estimated_tokens: number }[]
}

export interface UsageCall {
  id: string
  created_at: string
  source: string
  model: string
  agent_id: string
  role: string
  purpose: string
  detail: string | null
  session_id: number | null
  request_id: string | null
  step: number | null
  attempt: number
  status: string
  error_code: string | null
  reported: boolean
  input_tokens: number
  cached_tokens: number
  cache_write_tokens: number
  output_tokens: number
  reasoning_tokens: number
  cost_microdollars: number | null
  duration_ms: number | null
  request_bytes: number
  parts: Record<string, number> | null
  cache_reason: string | null
  cache_changed: string | null
  reusable_tokens: number | null
  idle_seconds: number | null
}

function query(days: number, filters: UsageFilters, extra: Record<string, string> = {}): string {
  const set = Object.fromEntries(Object.entries(filters).filter(([, v]) => v)) as Record<string, string>
  return new URLSearchParams({ days: String(days), ...set, ...extra }).toString()
}

async function read(config: AppConfig, path: string): Promise<Response> {
  const res = await fetch(`${config.apiBase}/usage/${path}`, { headers: authHeaders(config) })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res
}

export const usageApi = {
  summary: async (config: AppConfig, days: number, filters: UsageFilters): Promise<UsageSummary> =>
    (await read(config, `summary?${query(days, filters)}`)).json(),
  calls: async (config: AppConfig, days: number, filters: UsageFilters, missed: boolean, offset: number, limit: number): Promise<UsageCall[]> =>
    (await read(config, `calls?${query(days, filters, { missed: String(missed), offset: String(offset), limit: String(limit) })}`)).json(),
  csv: async (config: AppConfig, days: number, filters: UsageFilters, missed: boolean): Promise<Blob> =>
    (await read(config, `calls.csv?${query(days, filters, { missed: String(missed) })}`)).blob(),
}
