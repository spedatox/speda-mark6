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
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import * as theme from '../src/renderer/src/profile/theme.ts'

const { AGENTS, ANDROID_EDGE, ANDROID_STRUCTURE, BASE_HEX, BASE_RGBA, TONE_HEX: tones } = theme
const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const CSS_DIR = join(ROOT, 'src/renderer/src/theme')
const GO = join(ROOT, '../speda-go/designsystem/src')
const GENERATED = 'Generated from packages/heartbreaker/src/renderer/src/profile/theme.ts. Do not edit; run `npm run theme`.'

/** Custom properties for the stylesheet: Stark, worn by SPEDA. */
export function cssVars() {
  const vars = { ...theme.buildFixedVars('stark'), ...theme.buildThemeVars(AGENTS.speda) }
  for (const [id, hex] of Object.entries(AGENTS)) vars[`--agent-${id}`] = hex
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
  const map = (o, value) => o && `linkedMapOf(${Object.entries(o).map(([k, v]) => `${q(k)} to ${value(v)}`).join(', ')})`
  const byVar = (o) => o && Object.fromEntries(Object.entries(o).map(([k, v]) => [theme.toneVar(k), v]))
  const real = (n) => (Number.isInteger(n) ? `${n}.0` : String(n))
  const spec = (t) => Object.entries({
    hex: map(t.hex, q), rgba: map(t.rgba, ([hex, a]) => `(${q(hex)} to ${q(String(a))})`),
    evenLight: t.evenLight, accentFloor: t.accentFloor && real(t.accentFloor),
    accentTint: t.accentTint && `listOf(${t.accentTint.map(real).join(', ')})`, field: t.field && `listOf(${t.field.map(q).join(', ')})`,
    tones: map(byVar(t.tones), q), huedTones: map(byVar(t.huedTones), q),
    fonts: t.go && q(t.go.fonts), corners: t.go && `${t.go.corners}f`, plainType: t.go?.plainType, glass: t.go && 'false',
    rimWhite: t.go && `${t.go.rim.white ?? 0}f`, rimAccent: t.go?.rim.accent && `${t.go.rim.accent}f`,
  }).filter(([, v]) => v).map(([k, v]) => `            ${k} = ${v},\n`).join('')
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

    /** Every theme, as what it changes from Stark. */
    val THEMES: Map<String, ThemeSpec> = linkedMapOf(
${rows(theme.THEMES, ([k, t]) => `        ${q(k)} to ThemeSpec(\n${spec(t)}        ),`)}
    )

    /** The fixed colours in the order [Tone] reads them. */
    val TONES: List<Pair<String, String>> = listOf(
${rows(tones, ([k, v]) => `        ${q(theme.toneVar(k))} to ${q(v)},`)}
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

/** Colours that carry their own meaning, as the current theme shows them. */
object Tone {
${Object.keys(tones).map((k, i) => `    val ${k}: Color get() = Look.tone(${i})`).join('\n')}
}
`
}

function fixture() {
  const themeVars = {}, accentFamily = {}
  for (const look of theme.THEME_IDS) {
    themeVars[look] = {}
    for (const [id, accent] of Object.entries(AGENTS)) themeVars[look][id] = theme.buildThemeVars(accent, ANDROID_STRUCTURE, look)
  }
  for (const [id, accent] of Object.entries(AGENTS)) accentFamily[id] = theme.deriveAccents(accent)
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
