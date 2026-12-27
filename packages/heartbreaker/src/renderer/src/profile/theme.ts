// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * ════════════════════════════════════════════════════════════════════════════
 *  THE theme. Every colour, font, corner and glass value in Heartbreaker and
 *  SPEDA Go is written in this file and nowhere else.
 *
 *  To try a new look, edit the tables below:
 *
 *    AGENTS     one signature colour per agent; re-hues the whole palette
 *    STRUCTURE  backgrounds, surfaces, text, lines, frost (re-hued per agent)
 *    MATERIAL   how glass is lit, its rim, its blur, its shadows
 *    FONTS / RADII / BLURS   the type, corner and frost-depth scales
 *    TONES      fixed colours that mean something: warnings, files, maps, charts
 *    THEMES     the looks the owner picks from; each lists only what it changes
 *
 *  How it reaches the screen:
 *    components  import { tones, white, black, fade } from here, or use var(--…)
 *    CSS files   var(--…) from theme/tokens.css, generated from this file
 *    Android     ThemeTokens.kt, generated from this file
 *
 *  `npm run theme` regenerates both; dev and build scripts run it for you.
 *  tests/theme.test.cjs fails if a colour is written anywhere else.
 *
 *  This module imports nothing, so Node can load it directly.
 * ════════════════════════════════════════════════════════════════════════════
 */

// ── AGENTS ──────────────────────────────────────────────────────────────────

/** One accent per agent. `warroom` is the House Party resting colour. */
export const AGENTS = {
  speda: '#36abca',
  sentinel: '#d99c44',
  nightcrawler: '#9165e6',
  ultron: '#9e9e9e',
  scourge: '#d8483c',
  atomix: '#3fae74',
  optimus: '#2f4f8f',
  orion: '#e0703a',
  warroom: '#f2b75c',
} as const

/** Who parades during House Party on desktop, in order. The hbPartyCycle
 *  keyframes in heartbreaker.css have one stop for each. */
const PARTY = ['speda', 'sentinel', 'nightcrawler', 'ultron', 'scourge', 'atomix', 'optimus'] as const

/** One agent's turn in the parade. Drives both the palette and the CSS chrome. */
const MS_PER_STOP = 900

/** What a colourless accent (Ultron's grey) darkens toward. */
export const VOID_GREY = '#050505'

// ── STRUCTURE ───────────────────────────────────────────────────────────────

// Structural palette — the original cool-petrol values. Each is re-hued to the
// agent's hue at runtime. This is the whole UI: backgrounds, surfaces, text,
// lines, glass rims and the dim icon scale.
export const BASE_HEX: Record<string, string> = {
  '--hb-void': '#05070a', '--hb-base': '#080b10', '--hb-petrol': '#0e1319', '--hb-steel': '#161d26',
  '--hb-text': '#dbe6ec', '--hb-text-dim': '#93a6b1', '--hb-text-faint': '#5d6f7a',
  '--bg-code': '#0a0f15', '--bg-code-header': '#0e141b',
  '--hb-icon': '#7c8f9b', '--hb-icon-dim': '#5d6f7a', '--hb-icon-bright': '#93a6b1',
}
// rgba tokens — [base colour for hue/sat/light, alpha].
//
// NOTE on where colour is allowed to land. The reference deck is neutral where
// the material is structural (panel rims, separators, the frost itself) and
// accent-coloured only where the UI is saying something — the active row, the
// user's own bubble, a focused field, a live status pill. So the near-neutral
// bases below (#e6eef6, #dbe6ec) re-hue to almost nothing on purpose: they stay
// white-ish for every agent. The saturated bases carry the brand.
export const BASE_RGBA: Record<string, [string, number]> = {
  // Structural hairline stays neutral; the *bright* line is the accent one.
  '--hb-line': ['#dbe6ec', 0.08], '--hb-line-bright': ['#7fa4c4', 0.30],
  // --hb-edge (the resting panel rim) is deliberately NOT here: it is a fixed
  // neutral white rim defined once in STATIC below. Re-hueing it was what
  // made every panel read as a coloured box instead of a pane of glass.
  '--hb-edge-bright': ['#a9c6dc', 0.40],
  '--bg-sidebar': ['#0a0e14', 0.55], '--bg-hover': ['#bed7eb', 0.06], '--bg-input': ['#0a0e14', 0.50],
  '--bg-user-bubble': ['#7fa4c4', 0.16], '--scrollbar-thumb': ['#7fa4c4', 0.28], '--scrollbar-thumb-hover': ['#a9c6dc', 0.55],
  // Unified glass material — a near-white frost with only a whisper of brand in
  // it. Two stops so the slab can be lit across its face (160deg) rather than
  // washed flat; --glass-tint is also used on its own for ghost hovers.
  '--glass-tint': ['#e6eef6', 0.10], '--glass-tint-2': ['#e6eef6', 0.025],
  '--glass-tint-hi': ['#e6eef6', 0.15],
  // Frost diffuses the backdrop through a translucent pane.
  '--glass-fill': ['#070b11', 0.45],
  // Floating menus/dropdowns sit inside backdrop roots (composer, sidebar) where
  // their own blur is cancelled, so they need a near-opaque fill to occlude the
  // content behind them. Re-hued like the rest.
  '--glass-menu': ['#0b1016', 0.98],
}

/** SPEDA Go renders blur more cheaply than Chromium, so its frost is thinner. */
export const ANDROID_STRUCTURE: Record<string, [string, number]> = {
  '--glass-tint': ['#e6eef6', 0.07], '--glass-tint-2': ['#e6eef6', 0.02],
  '--glass-tint-hi': ['#e6eef6', 0.12],
  '--glass-fill': ['#070b11', 0.42], '--glass-menu': ['#0b1016', 0.95],
}
export const ANDROID_EDGE = 0.1

// ── TONES ───────────────────────────────────────────────────────────────────

/** Fixed colours: the same for every agent. Use a structure token first; reach
 *  for a tone only when the colour carries its own meaning. */
export const TONE_HEX = {
  // Light and dark. Use white(alpha) and black(alpha) for washes and shadows.
  white: '#ffffff',
  black: '#000000',

  // Near-black scrims and wells, deepest first.
  inkVoid: '#020408',
  inkBase: '#080b10',
  inkNight: '#05080a',
  inkWell: '#060c12',
  inkPanel: '#0c1018',
  inkTeal: '#04121a',
  inkSlab: '#0a1420',
  inkRaised: '#161a24',
  inkField: '#101b25',
  inkDot: '#162a33',
  inkMuted: '#333333',
  inkBlood: '#090304',
  inkBloodRaised: '#1c1416',

  // Light text on dark glass.
  textIce: '#ecf6f9',
  textFrost: '#dcedf3',
  textCode: '#cfe7ee',
  textMist: '#e6edf3',
  textTitle: '#eef7fa',
  textBubble: '#e7f0f5',
  textActive: '#eaf3f7',
  textBrand: '#eaf6fa',
  textHeading: '#e9f5f9',
  textCell: '#d7eef5',
  textSelected: '#eafaff',
  sheenFrom: '#e8f0f6',
  textField: '#edf4fa',
  textMinor: '#9bbac5',
  textGutter: '#46818f',
  wash: '#c6daeb',
  washPill: '#a0c8d7',
  washOption: '#9ebdca',
  clock: '#dbe6ec',
  fieldEdge: '#384858',

  // Cyan family outside the agent accent.
  cyan: '#36abca',
  steel: '#7fa4c4',
  ice: '#5fcce6',
  iceLink: '#8ee6f5',
  iceLive: '#bfe6f2',
  iceLabel: '#9adbe8',
  iceNote: '#9ac8d7',
  caret: '#96e1f5',
  caretGlow: '#beebfa',
  signal: '#00a3ff',

  // Memory explorer greys.
  greyText: '#9aa0a6',
  greyLabel: '#8b949e',
  greyBright: '#c9d1d9',
  greyNote: '#c3cad3',
  greyDim: '#5f6368',
  greyOff: '#4a4e52',
  greyFaint: '#6e7681',

  // Attention.
  amber: '#d99c44',
  amberBright: '#f2b75c',
  amberText: '#d3a04a',
  amberEdge: '#d39a3a',
  amberWatch: '#d9a441',
  amberSoft: '#e5b07c',
  amberFolder: '#d29922',
  orangeEdit: '#fb923c',

  // Danger, from structural to loud.
  red: '#c84a3a',
  alarm: '#d8483c',
  lockdown: '#e8564a',
  emergency: '#e0533d',
  dangerText: '#e5897c',
  dangerSoft: '#e88a7c',
  dangerCoral: '#f28484',
  dangerOffline: '#d98a7a',
  dangerOfflineText: '#7d6660',
  dangerOfflineFill: '#56221e',
  dangerFailed: '#e5484d',
  dangerPrompt: '#ff6b80',
  dangerUrgent: '#ff6a58',
  dangerDelete: '#ff6b6b',
  dangerTool: '#ff5a5a',
  dangerDeep: '#a03228',
  dangerParty: '#e8a196',
  dangerClose: '#e81123',
  dangerError: '#f87171',
  daybreak: '#e69883',

  // Good.
  green: '#4fa377',
  greenOn: '#5cc98f',
  greenBudget: '#5fc78f',
  greenText: '#8fdcb3',
  greenPass: '#7fd6a2',
  greenAdded: '#4ade80',

  // Code differences.
  diffAdded: '#86efac',
  diffRemoved: '#fca5a5',
  tokenInserted: '#8fd39a',

  // Memory categories.
  tagGreen: '#51cf66',
  tagBlue: '#4dabf7',
  tagPink: '#e599f7',
  tagYellow: '#ffd43b',
  tagTeal: '#20c997',

  // Chart series after the accent.
  chartGold: '#e8b96c',
  chartViolet: '#b8a3e8',

  // File badges: face, then depth.
  filePdf: '#e88a7c', filePdfDeep: '#a9463a',
  fileDoc: '#7fa4c4', fileDocDeep: '#3d5872',
  fileSlides: '#e0a86c', fileSlidesDeep: '#a06b32',
  fileSheet: '#7fc79f', fileSheetDeep: '#3f7a5c',
  fileOther: '#a9c6dc', fileOtherDeep: '#5b7691',

  // Map.
  mapGround: '#070b10', mapWater: '#0b1a22', mapLand: '#0d141b', mapLandEdge: '#13202a',
  mapStreet: '#243543', mapRoad: '#314654', mapHighway: '#2c5566', mapBorder: '#2a3a45',
  mapLabel: '#8fb6c6', mapLabelMinor: '#6f97a8', mapHalo: '#050a0e',
  mapRouteCase: '#0a1a22', mapRouteDim: '#1d5d70', mapPanel: '#060e16',
  mapHere: '#4da3ff', mapHereText: '#cfe6ff',
  trafficClear: '#3fd08a', trafficSlow: '#e8b53c', trafficJam: '#e0533d',

  // Other companies' logos. These are theirs: leave them alone in a redesign.
  googleBlue: '#4285f4', googleGreen: '#34a853', googleYellow: '#fbbc05', googleRed: '#ea4335',
  microsoft: '#4f8ff7',
  microsoftRed: '#f25022', microsoftGreen: '#7fba00', microsoftBlue: '#00a4ef', microsoftYellow: '#ffb900',

  // SPEDA Go only.
  goCard: '#081018', goSelectedText: '#f3e2c4', goAmberText: '#f6d9a8', goUnknownAgent: '#5d7f8a',
  goHover: '#bed7eb', goChartViolet: '#9b72cf', goPaper: '#f7f7f8',
} as const

export type Tone = keyof typeof TONE_HEX

/** Tones the map renderer, other companies' logos and SPEDA Go read as plain
 *  values. No theme changes them. */
const RAW_TONE = /^(map|traffic|google|microsoft|go[A-Z])/

export function toneVar(name: string): string {
  return `--tone-${name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}`
}

/** What components use. Each is a live reference, so a theme can change it. */
export const tones = Object.fromEntries(Object.entries(TONE_HEX).map(([name, hex]) =>
  [name, RAW_TONE.test(name) ? hex : `var(${toneVar(name)})`])) as Record<Tone, string>

/** "r, g, b" of a colour, for building an rgba() by hand. */
export function rgbOf(hex: string): string {
  const { r, g, b } = hexToRgb(hex)
  return `${r}, ${g}, ${b}`
}
/** Any colour at an opacity: a hex, a tone or a var(). */
export function fade(color: string, alpha: number): string {
  if (color.startsWith('#')) return `rgba(${rgbOf(color)}, ${alpha})`
  if (color.startsWith('var(--tone-')) return `rgba(${color.slice(0, -1)}-rgb), ${alpha})`
  return `color-mix(in srgb, ${color} ${+(alpha * 100).toFixed(1)}%, transparent)`
}
/** White light on glass: rims, sheens, hover washes. */
export function white(alpha: number): string { return fade(TONE_HEX.white, alpha) }
/** Shadow and scrim. */
export function black(alpha: number): string { return fade(TONE_HEX.black, alpha) }

// ── FONTS / RADII / BLURS ───────────────────────────────────────────────────

export const FONTS = {
  /** HUD chrome: headings, buttons, labels in capitals. */
  '--font-ui': "'Rajdhani', 'Saira', -apple-system, 'Segoe UI', sans-serif",
  /** Reading text. */
  '--font-read': "'Inter', -apple-system, 'Segoe UI', sans-serif",
  /** Labels and readouts. Inter by the owner's choice, not a real monospace. */
  '--font-mono': "'Inter', -apple-system, 'Segoe UI', sans-serif",
  /** The composer and project screens. */
  '--font-chat': "'SamsungOne', 'Inter', sans-serif",
  '--font-display': "'SamsungSharpSans', 'SamsungOne', sans-serif",
  /** Actual code. */
  '--font-code': "'JetBrains Mono', 'Fira Code', 'SF Mono', Consolas, monospace",
}

/** The whole corner vocabulary. heartbreaker.css squares everything that does
 *  not opt in through a class, so inline radii have no effect yet. */
export const RADII = {
  '--r-island': '26px',   // full-height columns, modal shells, standing panels
  '--r-card': '22px',     // bubbles, chart and tool cards
  '--r-ctl': '16px',      // rows, buttons, composer controls
  '--r-tile': '14px',     // icon tiles, small square controls
  '--r-xs': '8px',        // chips, code, small badges
  '--r-pill': '9999px',   // pills, dots, dials
}

/** How deep the frost is behind a pane. */
export const BLURS = {
  '--blur-hair': '3px', '--blur-1': '4px', '--blur-2': '6px', '--blur-3': '8px', '--blur-4': '10px',
  '--blur-5': '14px', '--blur-6': '16px', '--blur-7': '20px', '--blur-8': '22px', '--blur-9': '24px',
  '--blur-10': '28px', '--blur-pane': '32px', '--blur-veil': '44px',
}

// ── MATERIAL ────────────────────────────────────────────────────────────────

/** Everything that is not re-hued per agent. */
export const STATIC: Record<string, string> = {
  ...FONTS, ...RADII, ...BLURS,

  // Meaning-bearing colours.
  '--hb-amber': TONE_HEX.amber,                   // selection, folders, timestamps
  '--hb-amber-bright': TONE_HEX.amberBright,
  '--hb-amber-dim': fade(TONE_HEX.amber, 0.14),
  '--hb-red': TONE_HEX.red,                       // alert
  '--hb-green': TONE_HEX.green,                   // nominal

  // Header bars.
  '--hb-bar-light': 'linear-gradient(180deg, #edf3f5 0%, #cfdade 55%, #b9c9cf 100%)',
  '--hb-bar-light-text': '#16242c',
  '--hb-bar-cyan-text': '#eef3f6',

  // The glass. The resting rim is neutral white on purpose: a pane does not take
  // the colour of what it frames. The brand shows on --hb-edge-bright.
  '--hb-edge': white(0.14),
  '--hb-holo-fill': 'var(--glass-fill)',
  '--hb-holo-blur': 'blur(var(--blur-pane)) saturate(135%)',
  '--glass-shadow': `inset 0 1px 0 0 ${white(0.16)}, 0 24px 60px ${black(0.5)}`,
  '--glass-shadow-active': `inset 0 1.5px 0 0 ${white(0.24)}, 0 24px 60px ${black(0.55)}`,
  '--hb-holo-shadow': 'var(--glass-shadow)',
  '--hb-holo-shadow-active': `inset 0 1px 0 0 ${white(0.24)}, 0 24px 60px ${black(0.55)}`,
  // Lit across its face at 160deg, not washed flat.
  '--glass-sheen': 'linear-gradient(160deg, var(--glass-tint), var(--glass-tint-2))',
  '--glass-sheen-hi': 'linear-gradient(160deg, var(--glass-tint-hi), var(--glass-tint))',
  // Used where the browser cannot blur the backdrop.
  '--glass-fill-solid': '#070b11',
  '--glass-menu-solid': '#0b1016',
  '--glass-r': 'var(--r-card)',
  '--glass-r-pill': 'var(--r-pill)',

  // Names the older components ask for.
  '--text-primary': 'var(--hb-text)',
  '--text-secondary': 'var(--hb-text-dim)',
  '--text-muted': 'var(--hb-text-faint)',
  '--border': 'var(--hb-line)',
  '--border-focus': 'var(--hb-line-bright)',
  '--gradient-gem': 'linear-gradient(135deg, var(--hb-cyan-bright) 0%, var(--hb-cyan) 50%, var(--hb-cyan-dim) 100%)',
  '--shadow-lg': `0 0 0 1px rgba(var(--hb-accent-rgb), 0.18), 0 18px 50px ${black(0.6)}`,
  '--radius-bubble': 'var(--r-card)', '--radius-input': 'var(--r-ctl)', '--radius-card': 'var(--r-card)',
  '--radius-sm': 'var(--r-tile)', '--radius-xs': 'var(--r-xs)',

  // The longest brand name needs 280px to keep its model number visible.
  // What fills the window behind the glass, and what lies over everything.
  '--deck-bg': 'radial-gradient(1300px 900px at 50% -12%, rgba(var(--hb-accent-rgb), 0.10), transparent 60%), linear-gradient(175deg, var(--hb-void) 0%, var(--hb-base) 45%, var(--hb-petrol) 75%, var(--hb-void) 100%)',
  '--deck-veil': 'none',
  '--ambient': '1',         // strength of the drifting light
  '--ghost': '0',           // strength of the giant agent mark
  '--r-k': '1',             // scales corners written in the stylesheets
  '--on-accent': TONE_HEX.white, // a knob or glyph on an accent fill

  '--sidebar-width': '280px',
  '--party-lap': `${MS_PER_STOP * PARTY.length}ms`,
}

// ── THEMES ──────────────────────────────────────────────────────────────────

/** A theme restates only what it changes. Everything it leaves out is Stark. */
export interface Theme {
  /** STRUCTURE values. */
  hex?: Record<string, string>
  rgba?: Record<string, [string, number]>
  /** Keep each structure colour equally bright on every agent, so text stays
   *  readable when the background itself carries the agent's colour. */
  evenLight?: boolean
  /** Lift a dark accent until it is at least this bright (0 to 1). */
  accentFloor?: number
  /** Or mix the accent this far toward white: [accent, bright, dim]. */
  accentTint?: [number, number, number]
  /** Four background stops, re-hued with the accent, as --field-1 to --field-4. */
  field?: [string, string, string, string]
  /** MATERIAL values. */
  vars?: Record<string, string>
  tones?: Partial<Record<Tone, string>>
  /** Tones that take the agent's hue. */
  huedTones?: Partial<Record<Tone, string>>
  /** What SPEDA Go needs besides the tables above. */
  go?: {
    fonts: 'system' | 'condensed' | 'mono'
    corners: number               // scales every corner
    rim: { white?: number; accent?: number } // the resting pane edge
    plainType?: boolean           // sentence case, no wide tracking
  }
}

export const THEMES = {
  /** The holographic glass deck. This is the base; it changes nothing. */
  stark: {} as Theme,

  /** The setup window after dark: a deep field of the agent's colour, white on
   *  top, soft corners, plain type. Your own message is the one lit surface. */
  modern: {
    hex: {
      '--hb-void': '#050b18', '--hb-base': '#0a1530', '--hb-petrol': '#10203f', '--hb-steel': '#1a3059',
      '--hb-text': '#f2f6ff', '--hb-text-dim': '#b8c8e4', '--hb-text-faint': '#97abd0',
      '--bg-code': '#070f22', '--bg-code-header': '#0c1831',
      '--hb-icon': '#b8c8e4', '--hb-icon-dim': '#97abd0', '--hb-icon-bright': '#d3e0f8',
    },
    rgba: {
      '--hb-line': ['#dbe8ff', 0.1], '--hb-line-bright': ['#dbe8ff', 0.28], '--hb-edge-bright': ['#dbe8ff', 0.4],
      '--bg-sidebar': ['#050b18', 0.36], '--bg-hover': ['#dbe8ff', 0.07], '--bg-input': ['#050b18', 0.4],
      '--bg-user-bubble': ['#1f5ad2', 1], '--scrollbar-thumb': ['#dbe8ff', 0.2], '--scrollbar-thumb-hover': ['#dbe8ff', 0.4],
      '--glass-tint': ['#dbe8ff', 0.08], '--glass-tint-2': ['#dbe8ff', 0.055], '--glass-tint-hi': ['#dbe8ff', 0.15],
      '--glass-fill': ['#0a1530', 0.3], '--glass-menu': ['#13254a', 0.98],
    },
    evenLight: true,
    accentTint: [0.62, 0.8, 0.35],
    go: { fonts: 'system', corners: 1.15, rim: {}, plainType: true },
    field: ['#1a4183', '#122b5e', '#0b1938', '#071024'],
    vars: {
      '--font-ui': "'Segoe UI Variable Display', 'Segoe UI', 'Inter', system-ui, sans-serif",
      '--font-read': "'Segoe UI Variable Text', 'Segoe UI', 'Inter', system-ui, sans-serif",
      '--font-mono': "'Segoe UI Variable Text', 'Segoe UI', 'Inter', system-ui, sans-serif",
      '--font-chat': "'Segoe UI Variable Text', 'Segoe UI', 'Inter', system-ui, sans-serif",
      '--r-island': '28px', '--r-card': '20px', '--r-ctl': '14px', '--r-tile': '14px', '--r-xs': '10px',
      '--hb-edge': 'transparent',
      '--blur-pane': '18px',
      '--glass-shadow': 'none',
      '--glass-shadow-active': 'none',
      '--hb-holo-shadow-active': 'none',
      '--glass-fill-solid': 'var(--hb-petrol)', '--glass-menu-solid': 'var(--hb-petrol)',
      '--deck-bg': 'linear-gradient(to bottom left, var(--field-1) 0%, var(--field-2) 38%, var(--field-3) 72%, var(--field-4) 100%)',
      '--ambient': '0.12',
      '--ghost': '0.028',
      '--on-accent': 'var(--hb-base)',
      '--hb-amber': '#ffdc9c', '--hb-amber-bright': '#ffe7bd', '--hb-amber-dim': fade('#ffdc9c', 0.16),
      '--hb-red': '#ffb9ae', '--hb-green': '#a8f5cb',
    },
    tones: {
      cyan: '#e3f1ff', steel: '#cfe0ff', ice: '#ffffff', iceLink: '#ffffff', iceLive: '#ffffff', iceLabel: '#e3f1ff', iceNote: '#dbe8ff',
      textMinor: '#dbe8ff', textGutter: '#b4cffa', textFrost: '#ffffff', textCode: '#ffffff', textCell: '#ffffff', fieldEdge: '#8fb4f5',
      greyText: '#dbe8ff', greyLabel: '#cfe0ff', greyBright: '#ffffff', greyNote: '#eaf2ff', greyDim: '#b4cffa', greyOff: '#8fb4f5', greyFaint: '#b4cffa',
      amber: '#ffdc9c', amberBright: '#ffe7bd', amberText: '#ffdc9c', amberEdge: '#ffdc9c', amberWatch: '#ffdc9c', amberSoft: '#ffe0b8', amberFolder: '#ffdc9c', orangeEdit: '#ffd0a3',
      red: '#ffb9ae', dangerText: '#ffc9c0', dangerSoft: '#ffc9c0', dangerCoral: '#ffc9c0', dangerOffline: '#ffc9c0', dangerFailed: '#ffb9ae',
      dangerPrompt: '#ffc0c9', dangerUrgent: '#ffb9ae', dangerDelete: '#ffb9ae', dangerTool: '#ffb9ae', dangerError: '#ffc0c0', emergency: '#ffb9ae', daybreak: '#ffd2c4',
      green: '#a8f5cb', greenOn: '#a8f5cb', greenBudget: '#a8f5cb', greenText: '#c4f9dc', greenPass: '#a8f5cb', greenAdded: '#a8f5cb',
      diffAdded: '#c4f9dc', diffRemoved: '#ffd0cb', tokenInserted: '#a8f5cb',
      tagGreen: '#a8f5cb', tagBlue: '#cfe6ff', tagPink: '#f8d2ff', tagYellow: '#ffeaa0', tagTeal: '#a6f3e0',
    },
    huedTones: {
      inkVoid: '#030712', inkNight: '#050b18', inkWell: '#070f22', inkBase: '#0a1530', inkPanel: '#0c1935', inkTeal: '#050b18',
      inkSlab: '#0c1935', inkRaised: '#13254a', inkField: '#0c1935', inkDot: '#465c88', inkMuted: '#5a719e',
    },
  } as Theme,

  /** The stealth suit. Matte black, square, silent; only the accent is lit. */
  stealth: {
    hex: {
      '--hb-void': '#000000', '--hb-base': '#030303', '--hb-petrol': '#0d0d0d', '--hb-steel': '#1b1b1b',
      '--hb-text': '#ededed', '--hb-text-dim': '#a3a3a3', '--hb-text-faint': '#7a7a7a',
      '--bg-code': '#080808', '--bg-code-header': '#101010',
      '--hb-icon': '#8c8c8c', '--hb-icon-dim': '#7a7a7a', '--hb-icon-bright': '#b5b5b5',
    },
    rgba: {
      '--hb-line': ['#ffffff', 0.09], '--bg-sidebar': ['#000000', 1], '--bg-hover': ['#ffffff', 0.05], '--bg-input': ['#0a0a0a', 1],
      '--glass-tint': ['#ffffff', 0.045], '--glass-tint-2': ['#ffffff', 0.045], '--glass-tint-hi': ['#ffffff', 0.09],
      '--glass-fill': ['#070707', 1], '--glass-menu': ['#0d0d0d', 1],
    },
    accentFloor: 0.2,
    go: { fonts: 'condensed', corners: 0.15, rim: { white: 0.1 } },
    vars: {
      '--font-ui': "'Barlow Condensed', 'Rajdhani', 'Segoe UI', sans-serif",
      '--font-read': "'Barlow', 'Inter', 'Segoe UI', sans-serif",
      '--font-mono': "'Barlow', 'Inter', 'Segoe UI', sans-serif",
      '--font-chat': "'Barlow', 'Inter', 'Segoe UI', sans-serif",
      '--r-island': '3px', '--r-card': '3px', '--r-ctl': '2px', '--r-tile': '2px', '--r-xs': '2px', '--glass-r-pill': '2px', '--r-k': '0.15',
      '--hb-edge': white(0.1),
      '--hb-holo-blur': 'none',
      '--glass-shadow': 'none', '--glass-shadow-active': 'none', '--hb-holo-shadow-active': 'none',
      '--glass-fill-solid': '#070707', '--glass-menu-solid': '#0d0d0d',
      '--deck-bg': 'var(--hb-void)',
      '--ambient': '0',
    },
  } as Theme,

  /** Built in a cave. One phosphor in the agent's colour, one typeface, scan lines. */
  mark1: {
    hex: {
      '--hb-void': '#020704', '--hb-base': '#030a06', '--hb-petrol': '#07150d', '--hb-steel': '#0e2618',
      '--hb-text': '#a4ecc0', '--hb-text-dim': '#63bd87', '--hb-text-faint': '#469166',
      '--bg-code': '#030a06', '--bg-code-header': '#07150d',
      '--hb-icon': '#63bd87', '--hb-icon-dim': '#469166', '--hb-icon-bright': '#8adfab',
    },
    rgba: {
      '--hb-line': ['#50c980', 0.22], '--hb-line-bright': ['#50c980', 0.55], '--hb-edge-bright': ['#7ff0ab', 0.8],
      '--bg-sidebar': ['#030a06', 0.94], '--bg-hover': ['#50c980', 0.1], '--bg-input': ['#030a06', 1], '--bg-user-bubble': ['#50c980', 0.14],
      '--glass-tint': ['#50c980', 0.06], '--glass-tint-2': ['#50c980', 0.03], '--glass-tint-hi': ['#50c980', 0.16],
      '--glass-fill': ['#030a06', 0.94], '--glass-menu': ['#05100a', 1],
    },
    evenLight: true,
    accentFloor: 0.28,
    go: { fonts: 'mono', corners: 0, rim: { accent: 0.38 } },
    vars: {
      '--font-ui': "'JetBrains Mono', Consolas, monospace",
      '--font-read': "'JetBrains Mono', Consolas, monospace",
      '--font-mono': "'JetBrains Mono', Consolas, monospace",
      '--font-chat': "'JetBrains Mono', Consolas, monospace",
      '--r-island': '0', '--r-card': '0', '--r-ctl': '0', '--r-tile': '0', '--r-xs': '0', '--glass-r-pill': '0', '--r-k': '0',
      '--hb-edge': 'rgba(var(--hb-accent-rgb), 0.38)',
      '--hb-holo-blur': 'none',
      '--glass-shadow': 'none', '--glass-shadow-active': '0 0 14px rgba(var(--hb-accent-rgb), 0.3)', '--hb-holo-shadow-active': '0 0 14px rgba(var(--hb-accent-rgb), 0.3)',
      '--glass-fill-solid': 'var(--hb-base)', '--glass-menu-solid': 'var(--hb-petrol)',
      '--deck-bg': 'radial-gradient(120% 95% at 50% 45%, var(--hb-steel) 0%, var(--hb-base) 58%, var(--hb-void) 100%)',
      '--deck-veil': `repeating-linear-gradient(180deg, ${black(0.24)} 0 1px, transparent 1px 3px), radial-gradient(130% 110% at 50% 50%, transparent 62%, ${black(0.5)} 100%)`,
      '--ambient': '0',
      '--on-accent': 'var(--hb-void)',
    },
    huedTones: {
      white: '#d3ffe3', textIce: '#c4f7d6', textFrost: '#a4ecc0', textCode: '#a4ecc0', textMist: '#a4ecc0', textField: '#a4ecc0', textMinor: '#63bd87',
      textGutter: '#469166', textTitle: '#c4f7d6', textBubble: '#a4ecc0', textActive: '#c4f7d6', textBrand: '#c4f7d6', textHeading: '#c4f7d6', textCell: '#a4ecc0',
      cyan: '#63d98f', steel: '#63bd87', ice: '#8adfab', iceLink: '#a4ecc0', iceLive: '#a4ecc0', iceLabel: '#8adfab', iceNote: '#8adfab',
      greyText: '#63bd87', greyLabel: '#63bd87', greyBright: '#a4ecc0', greyNote: '#a4ecc0', greyDim: '#469166', greyOff: '#33704d', greyFaint: '#469166',
      inkVoid: '#020704', inkNight: '#020704', inkWell: '#030a06', inkBase: '#030a06', inkPanel: '#05100a', inkTeal: '#020704', inkSlab: '#07150d', inkRaised: '#0a1c12', inkField: '#07150d',
      inkDot: '#33704d', inkMuted: '#33704d',
    },
  } as Theme,
} satisfies Record<string, Theme>

export type ThemeId = keyof typeof THEMES
export const THEME_IDS = Object.keys(THEMES) as ThemeId[]
export function isThemeId(value: unknown): value is ThemeId { return THEME_IDS.includes(value as ThemeId) }

// ── ENGINE ──────────────────────────────────────────────────────────────────
//
// One accent in, the entire palette out. It reads the accent's HUE and rebuilds
// every structure token at that hue, keeping each token's own saturation and
// lightness, so depth and contrast stay identical and only the colour moves.

interface Rgb { r: number; g: number; b: number }

function hexToRgb(hex: string): Rgb {
  const h = hex.replace('#', '')
  return { r: parseInt(h.slice(0, 2), 16), g: parseInt(h.slice(2, 4), 16), b: parseInt(h.slice(4, 6), 16) }
}
function clamp(n: number): number { return Math.max(0, Math.min(255, Math.round(n))) }
function toHex(n: number): string { return clamp(n).toString(16).padStart(2, '0') }
function rgbToHex({ r, g, b }: Rgb): string { return `#${toHex(r)}${toHex(g)}${toHex(b)}` }

function rgbToHsl({ r, g, b }: Rgb): { h: number; s: number; l: number } {
  r /= 255; g /= 255; b /= 255
  const max = Math.max(r, g, b), min = Math.min(r, g, b)
  let h = 0, s = 0
  const l = (max + min) / 2
  if (max !== min) {
    const d = max - min
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
    if (max === r) h = (g - b) / d + (g < b ? 6 : 0)
    else if (max === g) h = (b - r) / d + 2
    else h = (r - g) / d + 4
    h /= 6
  }
  return { h: h * 360, s, l }
}

function hslToRgb(h: number, s: number, l: number): Rgb {
  h /= 360
  const hue2rgb = (p: number, q: number, t: number): number => {
    if (t < 0) t += 1
    if (t > 1) t -= 1
    if (t < 1 / 6) return p + (q - p) * 6 * t
    if (t < 1 / 2) return q
    if (t < 2 / 3) return p + (q - p) * (2 / 3 - t) * 6
    return p
  }
  if (s === 0) return { r: l * 255, g: l * 255, b: l * 255 }
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s
  const p = 2 * l - q
  return { r: hue2rgb(p, q, h + 1 / 3) * 255, g: hue2rgb(p, q, h) * 255, b: hue2rgb(p, q, h - 1 / 3) * 255 }
}

function mix(hex: string, target: string, t: number): string {
  const a = hexToRgb(hex), b = hexToRgb(target)
  return rgbToHex({ r: a.r + (b.r - a.r) * t, g: a.g + (b.g - a.g) * t, b: a.b + (b.b - a.b) * t })
}


/** Re-hue a base colour to `hue`, preserving its saturation & lightness.
 *  If `sat` is 0 (achromatic brand accent), base saturation drops to 0 so the
 *  material becomes pure metal/gray with zero color tint. */
function rehue(baseHex: string, hue: number, sat = 1): Rgb {
  const { s, l } = rgbToHsl(hexToRgb(baseHex))
  return hslToRgb(hue, s * sat, l)
}

/** How light a colour looks, 0 to 1. Kept free of pow() so that the Kotlin
 *  engine lands on the same byte. */
function lightOf({ r, g, b }: Rgb): number {
  return (0.2126 * r * r + 0.7152 * g * g + 0.0722 * b * b) / 65025
}

/** Re-hue, then find the lightness that looks as bright as the base colour. */
function rehueEven(baseHex: string, hue: number, sat: number): Rgb {
  const base = hexToRgb(baseHex)
  const { s } = rgbToHsl(base)
  const goal = lightOf(base)
  let low = 0, high = 1
  for (let i = 0; i < 20; i++) {
    const mid = (low + high) / 2
    if (lightOf(hslToRgb(hue, s * sat, mid)) < goal) low = mid
    else high = mid
  }
  return hslToRgb(hue, s * sat, high)
}

/** The accent as a theme shows it. */
function themeAccents(accent: string, theme: Theme): { accent: string; bright: string; dim: string } {
  if (theme.accentTint) {
    const [accentMix, brightMix, dimMix] = theme.accentTint
    return {
      accent: mix(accent, TONE_HEX.white, accentMix), bright: mix(accent, TONE_HEX.white, brightMix), dim: mix(accent, TONE_HEX.white, dimMix),
    }
  }
  let lit = accent
  for (let step = 1; step <= 20 && lightOf(hexToRgb(lit)) < (theme.accentFloor ?? 0); step++) lit = mix(accent, TONE_HEX.white, step * 0.05)
  return deriveAccents(lit)
}

/** Derive the bright (active) and dim shades from a single accent.
 *  The dim stop is a *readable* shade, not a shadow — it labels secondary
 *  routing rows and inactive chips, so it has to survive on the near-black
 *  base. 0.62 toward the void crushed it into the background. */
export function deriveAccents(accent: string): { accent: string; bright: string; dim: string } {
  const { s } = rgbToHsl(hexToRgb(accent))
  const voidColor = s === 0 ? VOID_GREY : BASE_HEX['--hb-void']
  return { accent, bright: mix(accent, TONE_HEX.white, 0.32), dim: mix(accent, voidColor, 0.32) }
}

/** Everything that follows the accent directly. During the House Party parade
 *  only these move. */
function accentVars(accent: string, theme: Theme): Record<string, string> {
  const shown = themeAccents(accent, theme)
  const { bright, dim } = shown
  const rgb = rgbOf(shown.accent)
  const out: Record<string, string> = {}
  // The EXACT brand colour in Stark (not re-hued, so it stays true).
  out['--hb-cyan'] = shown.accent
  out['--hb-cyan-bright'] = bright
  out['--hb-cyan-dim'] = dim
  out['--accent'] = shown.accent
  out['--accent-hover'] = bright
  out['--accent-muted'] = `rgba(${rgb}, 0.15)`
  out['--bg-active'] = `rgba(${rgb}, 0.16)`
  // Raw triplets so components can tint at any alpha.
  out['--hb-accent-rgb'] = rgb
  out['--hb-cyan-bright-rgb'] = rgbOf(bright)
  out['--hb-cyan-dim-rgb'] = rgbOf(dim)
  // Filled header-bar gradient.
  out['--hb-bar-cyan'] = `linear-gradient(180deg, ${bright} 0%, ${shown.accent} 70%, ${dim} 100%)`
  if (theme.field) {
    const { h, s } = rgbToHsl(hexToRgb(accent))
    theme.field.forEach((hex, i) => { out[`--field-${i + 1}`] = rgbToHex(rehueEven(hex, h, s === 0 ? 0 : 1)) })
  }
  return out
}

/** Build every CSS custom property the UI uses, re-hued to the brand accent. */
export function buildThemeVars(
  accent: string, overrides: Record<string, [string, number]> = {}, id: ThemeId = 'stark',
): Record<string, string> {
  const theme: Theme = THEMES[id]
  const { h, s } = rgbToHsl(hexToRgb(accent))
  const sat = s === 0 ? 0 : 1
  const turn = theme.evenLight ? rehueEven : rehue
  const out: Record<string, string> = {}

  for (const k in BASE_HEX) out[k] = rgbToHex(turn(theme.hex?.[k] ?? BASE_HEX[k], h, sat))
  for (const k in BASE_RGBA) {
    const [hex, alpha] = theme.rgba?.[k] ?? overrides[k] ?? BASE_RGBA[k]
    const c = turn(hex, h, sat)
    out[k] = `rgba(${clamp(c.r)}, ${clamp(c.g)}, ${clamp(c.b)}, ${alpha})`
  }
  for (const [name, hex] of Object.entries(theme.huedTones ?? {})) {
    const c = rgbToHex(turn(hex, h, sat))
    out[toneVar(name)] = c
    out[`${toneVar(name)}-rgb`] = rgbOf(c)
  }
  Object.assign(out, accentVars(accent, theme))
  out['--bg-primary'] = out['--hb-base']
  return out
}

/** A theme's fixed values, complete, so switching never leaves one behind. */
export function buildFixedVars(id: ThemeId): Record<string, string> {
  const theme: Theme = THEMES[id]
  const out: Record<string, string> = { ...STATIC, ...theme.vars }
  for (const [name, hex] of Object.entries({ ...TONE_HEX, ...theme.tones })) {
    out[toneVar(name)] = hex
    out[`${toneVar(name)}-rgb`] = rgbOf(hex)
  }
  return out
}

let _theme: ThemeId = 'stark'
let _accent: string = AGENTS.speda

function paint(vars: Record<string, string>): void {
  const root = document.documentElement
  for (const key in vars) root.style.setProperty(key, vars[key])
}

/** Apply a brand's palette to the document root. Call once at startup. */
export function applyTheme(accent: string): void {
  _accent = accent
  paint(buildThemeVars(accent, {}, _theme))
}

/** Put on a theme. The accent stays the agent's. */
export function selectTheme(id: ThemeId): void {
  _theme = id
  document.documentElement.dataset.theme = id
  paint(buildFixedVars(id))
  applyTheme(_accent)
}

let _morphRaf = 0

/* ══════════════════════════════════════════════════════════════════════════
   HOUSE PARTY PROTOCOL — the whole-app colour parade.

   While the protocol is engaged the ENTIRE palette (backgrounds, glass rims,
   text, icons — everything applyTheme touches) runs continuously through the
   full roster's signature colours, one agent at a time, in ROSTER order.
   The message: they are ALL here.

   PACE. At 3s per agent a full lap took 21 seconds — long enough that the
   thing read as a slow ambient wash and you could sit through a whole
   exchange seeing two colours. The protocol is the loud mode; it should look
   like the whole roster arriving at once. One stop is now MS_PER_STOP (900ms),
   so a lap is 6.3s across the seven parading agents. `.hb-party-cycle` and
   `.hb-party-rim` in heartbreaker.css read the same lap from --party-lap, so
   the CSS chrome and the JS palette stay in phase.

   The throttle came down with it: at this speed 12Hz visibly steps, so the
   palette is rebuilt at ~25Hz. That is still far short of a rebuild per
   frame, which would be wasted style recalc.
   ══════════════════════════════════════════════════════════════════════════ */

let _partyRaf = 0
let _partyOn = false

export function isPartyCycling(): boolean { return _partyOn }

/**
 * Fast-path accent update for the House Party colour cycle.
 *
 * During the parade, re-hueing all 38 structural tokens (void, base, text,
 * lines, glass fills) at 25Hz invalidates the style resolution cache of the
 * entire DOM tree on every tick, forcing Chromium to recalculate layout and
 * repaint all backdrop-blurs continuously.
 *
 * Instead, the war-room base palette is applied ONCE via applyTheme() when
 * entering. The parade cycle then only updates the accent tokens that the user
 * actually sees parading (wordmark, rims, glowing shadows, gradients, and the
 * ambient aura). The 90% of the UI using structural backgrounds and text remains
 * completely static on cached GPU layers.
 */
export function applyPartyAccent(accent: string): void {
  const vars = accentVars(accent, THEMES[_theme])
  const bright = vars['--hb-cyan-bright-rgb']
  vars['--hb-line-bright'] = `rgba(${bright}, 0.30)`
  vars['--hb-edge-bright'] = `rgba(${bright}, 0.40)`
  paint(vars)
}

export function startPartyCycle(fromAccent: string, msPerStop = MS_PER_STOP): void {
  stopPartyCycle()
  cancelAnimationFrame(_morphRaf)
  _partyOn = true
  // Apply full theme once to ensure structural palette is resting on warroom base
  applyTheme(fromAccent)
  const colors = PARTY_COLORS
  const n = colors.length
  const LEAD_MS = 320   // ease out of the current brand into the parade
  const TICK_MS = 40
  const start = performance.now()
  let last = 0
  const ease = (t: number): number => t * t * (3 - 2 * t)  // smoothstep
  const step = (now: number) => {
    _partyRaf = requestAnimationFrame(step)
    if (now - last < TICK_MS) return
    last = now
    const el = now - start
    if (el < LEAD_MS) { applyPartyAccent(mix(fromAccent, colors[0], ease(el / LEAD_MS))); return }
    const t = (el - LEAD_MS) / msPerStop
    const i = Math.floor(t) % n
    applyPartyAccent(mix(colors[i], colors[(i + 1) % n], ease(t - Math.floor(t))))
  }
  _partyRaf = requestAnimationFrame(step)
}

export function stopPartyCycle(): void {
  _partyOn = false
  cancelAnimationFrame(_partyRaf)
}

const PARTY_COLORS = PARTY.map((id) => AGENTS[id])

/**
 * Smoothly morph the entire UI from one accent to another over `ms` milliseconds.
 * Every frame, the accent is linearly interpolated and the full palette is
 * rebuilt + applied — so backgrounds, rims, text, icons, glass, everything
 * shifts hue together in real time. Returns a Promise that resolves when done.
 */
export function morphTheme(from: string, to: string, ms = 500): Promise<void> {
  cancelAnimationFrame(_morphRaf)
  return new Promise(resolve => {
    const start = performance.now()
    const step = (now: number) => {
      const t = Math.min((now - start) / ms, 1)
      const eased = t < 0.5 ? 2 * t * t : 1 - (-2 * t + 2) ** 2 / 2
      applyTheme(mix(from, to, eased))
      if (t < 1) { _morphRaf = requestAnimationFrame(step) }
      else resolve()
    }
    _morphRaf = requestAnimationFrame(step)
  })
}
