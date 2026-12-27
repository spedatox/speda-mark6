// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { AGENTS } from '../profile/theme'

/** Shared agent identity bits for comms UI — colors mirror each backend
 *  profile's DocTheme accent (app/profiles/*.py). */

export const AGENT_COLORS: Record<string, string> = {
  ...AGENTS, friday: AGENTS.nightcrawler, all: AGENTS.warroom,
}

/** Every in-process agent, commander first — drives the agent switcher. */
export const ROSTER = ['speda', 'sentinel', 'nightcrawler', 'ultron', 'scourge', 'atomix', 'optimus', 'orion']

/**
 * House Party assembles everyone, including Orion, matching the Coordinator's
 * full-roster warroom. This list is presentation/branding only; live membership
 * is always read from the authenticated room.
 */
export const PARTY_ROSTER = ROSTER

export function agentColor(id: string): string {
  return AGENT_COLORS[id] ?? 'var(--hb-icon-bright)'
}

export function monogram(id: string): string {
  return agentDisplayName(id).slice(0, 2).toUpperCase()
}

export function fmtCommTime(iso: string): string {
  const d = new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z')
  const p = (n: number) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

/** Historical IDs remain storage/transport keys. */
export function agentDisplayName(id: string): string {
  return id === 'nightcrawler' || id === 'friday' ? 'Friday' : id
}
