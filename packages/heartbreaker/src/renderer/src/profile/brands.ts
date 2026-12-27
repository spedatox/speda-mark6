// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { AGENTS } from './theme'
import type { Brand } from './types'

/**
 * ════════════════════════════════════════════════════════════════════════════
 *  Agent identity. Colours come from AGENTS in ./theme.ts.
 *
 *  One entry per agent: identity (name, model number, avatar, tagline),
 *  the backend agent it talks to (agentId), and the ONE accent colour that
 *  theme.ts expands into the entire UI palette.
 *
 *  Rebrand a fork  →  change its colour in ./theme.ts.
 *  Pick a fork     →  set VITE_AGENT=<key> at build/dev time (see ./index.ts).
 *  Tweak how a colour spreads across the UI  →  edit ./theme.ts.
 *
 *  (The back-end personality lives separately in
 *   packages/api/app/prompts/agents/{agentId}/01_identity.md.)
 * ════════════════════════════════════════════════════════════════════════════
 */

export const DEFAULT_AGENT = 'speda'

export const BRANDS: Record<string, Brand> = {
  speda: {
    agentId: 'speda', name: 'Speda', modelNumber: 'Mark VI', userName: 'Ahmet Erol',
    tagline: 'Main Assistant',
    avatarInitial: 'S', accent: AGENTS.speda,
  },
  ultron: {
    agentId: 'ultron', name: 'Ultron', modelNumber: 'Mark III', userName: 'Ahmet Erol',
    tagline: 'Academy and Work Operations',
    avatarInitial: 'U', accent: AGENTS.ultron,
  },
  scourge: {
    agentId: 'scourge', name: 'Scourge', modelNumber: 'Mark II', userName: 'Ahmet Erol',
    tagline: 'Cyber Security & Threat Intelligence',
    avatarInitial: 'C', accent: AGENTS.scourge,
  },
  sentinel: {
    agentId: 'sentinel', name: 'Sentinel', modelNumber: 'Mark II', userName: 'Ahmet Erol',
    tagline: 'Finance & Budget Intelligence',
    avatarInitial: 'S', accent: AGENTS.sentinel,
  },
  atomix: {
    agentId: 'atomix', name: 'Atomix', modelNumber: 'Mark I', userName: 'Ahmet Erol',
    tagline: 'Personal Health & Wellness',
    avatarInitial: 'A', accent: AGENTS.atomix,
  },
  nightcrawler: {
    agentId: 'nightcrawler', name: 'Friday', modelNumber: 'Mark III', userName: 'Ahmet Erol',
    tagline: 'OSINT & Web Surveillance',
    avatarInitial: 'F', accent: AGENTS.nightcrawler,
  },
  optimus: {
    agentId: 'optimus', name: 'Optimus', modelNumber: 'Mark III', userName: 'Ahmet Erol',
    tagline: 'Systems, Code & Infrastructure',
    avatarInitial: 'O', accent: AGENTS.optimus,
  },
  orion: {
    agentId: 'orion', name: 'Orion', modelNumber: 'Mark I', userName: 'Ahmet Erol',
    tagline: 'Mark VI Maintenance & Memory Custodian',
    avatarInitial: 'O', accent: AGENTS.orion,
  },
}

// Alias lookup must not add a second switcher/settings entry.
Object.defineProperty(BRANDS, 'friday', { value: BRANDS.nightcrawler, enumerable: false })
