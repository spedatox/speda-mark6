// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Writes everything derived from src/renderer/src/profile/theme.ts:
 *
 *   src/renderer/src/theme/tokens.css   custom properties for the CSS files
 *   ThemeTokens.kt                      the same theme for SPEDA Go
 *   fixtures/theme_vars.json            what the Kotlin theme engine is tested against
 *
 *   npm run theme              regenerate (dev and build scripts do this for you)
 *   npm run theme -- --check   fail if a generated file is out of date
 *
 * Needs Node 22.18 or newer, which runs TypeScript directly.
 */
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as theme from '../src/renderer/src/profile/theme.ts'

const { AGENTS, ANDROID_EDGE, ANDROID_STRUCTURE, BASE_HEX, BASE_RGBA, STATIC, tones } = theme
const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const CSS_DIR = join(ROOT, 'src/renderer/src/theme')
const GO = join(ROOT, '../speda-go/designsystem/src')
const GENERATED = 'Generated from packages/heartbreaker/src/renderer/src/profile/theme.ts. Do not edit; run `npm run theme`.'

const kebab = (s) => s.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)

/** Custom properties for the stylesheet. Tones are emitted only where a CSS file
 *  uses them; components read tones straight from theme.ts. */
export function cssVars() {
  const css = readdirSync(CSS_DIR).filter((f) => f.endsWith('.css') && f !== 'tokens.css')
    .map((f) => readFileSync(join(CSS_DIR, f), 'utf8')).join('\n')
  const vars = { ...STATIC, ...theme.buildThemeVars(AGENTS.speda) }
  for (const [id, hex] of Object.entries(AGENTS)) vars[`--agent-${id}`] = hex
  for (const [name, hex] of Object.entries(tones)) {
    const key = `--tone-${kebab(name)}`
    if (css.includes(`var(${key})`)) vars[key] = hex
    if (css.includes(`var(${key}-rgb)`)) vars[`${key}-rgb`] = theme.rgbOf(hex)
  }
  return vars
}

function tokensCss() {
  const body = Object.entries(cssVars()).map(([k, v]) => `  ${k}: ${v};`).join('\n')
  return `/* ${GENERATED}\n   Per-agent values here are SPEDA's; applyTheme() replaces them at runtime. */\n:root {\n${body}\n}\n`
}

function themeTokensKt() {
  const q = JSON.stringify
  const structure = { ...BASE_RGBA, ...ANDROID_STRUCTURE }
  const rows = (o, f) => Object.entries(o).map(f).join('\n')
  return `// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

// ${GENERATED}

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.ui.graphics.Color

/** The structure tables the [ThemeEngine] re-hues for each agent. */
object ThemeTokens {
    val AGENTS: Map<String, String> = linkedMapOf(
${rows(AGENTS, ([k, v]) => `        ${q(k)} to ${q(v)},`)}
    )

    val BASE_HEX: Map<String, String> = linkedMapOf(
${rows(BASE_HEX, ([k, v]) => `        ${q(k)} to ${q(v)},`)}
    )

    /** Base colour, then alpha as the exact string JavaScript prints. */
    val BASE_RGBA: Map<String, Pair<String, String>> = linkedMapOf(
${rows(structure, ([k, [hex, a]]) => `        ${q(k)} to (${q(hex)} to ${q(String(a))}),`)}
    )

    const val WHITE = ${q(tones.white)}
    const val BLACK = ${q(tones.black)}
    const val VOID_GREY = ${q(theme.VOID_GREY)}
    const val UNKNOWN_AGENT = ${q(tones.goUnknownAgent)}

    /** The resting glass rim: neutral white, never re-hued. */
    const val EDGE = ${q(theme.white(ANDROID_EDGE))}
}

/** Agent accents as Compose colours. */
object AgentTone {
${rows(AGENTS, ([k, v]) => `    val ${k} = Color(0xFF${v.slice(1).toUpperCase()})`)}
}

/** Fixed colours that carry their own meaning, the same for every agent. */
object Tone {
${rows(tones, ([k, v]) => `    val ${k} = Color(0xFF${v.slice(1).toUpperCase()})`)}
}
`
}

function fixture() {
  const themeVars = {}, accentFamily = {}
  for (const [id, accent] of Object.entries(AGENTS)) {
    themeVars[id] = theme.buildThemeVars(accent, ANDROID_STRUCTURE)
    accentFamily[id] = theme.deriveAccents(accent)
  }
  return JSON.stringify({ accents: AGENTS, themeVars, accentFamily }, null, 2) + '\n'
}

export function outputs() {
  const files = [[join(CSS_DIR, 'tokens.css'), tokensCss()]]
  // Some builds check out the desktop client alone.
  if (existsSync(GO)) files.push(
    [join(GO, 'main/kotlin/com/speda/heartbreaker/designsystem/theme/ThemeTokens.kt'), themeTokensKt()],
    [join(GO, 'test/resources/fixtures/theme_vars.json'), fixture()],
  )
  return files
}

const lf = (s) => s.replace(/\r\n/g, '\n')
export function stale() {
  return outputs().filter(([file, text]) => !existsSync(file) || lf(readFileSync(file, 'utf8')) !== text).map(([file]) => file)
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const old = stale()
  if (process.argv.includes('--check')) {
    if (old.length) { console.error(`Out of date, run "npm run theme":\n${old.join('\n')}`); process.exit(1) }
  } else {
    for (const [file, text] of outputs()) if (old.includes(file)) { mkdirSync(dirname(file), { recursive: true }); writeFileSync(file, text); console.log(`wrote ${file}`) }
  }
}
