// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

// Generated from packages/heartbreaker/src/renderer/src/profile/theme.ts. Do not edit; run `npm run theme`.

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.ui.graphics.Color

/** The structure tables the [ThemeEngine] re-hues for each agent. */
object ThemeTokens {
    val AGENTS: Map<String, String> = linkedMapOf(
        "speda" to "#36abca",
        "sentinel" to "#d99c44",
        "nightcrawler" to "#9165e6",
        "ultron" to "#9e9e9e",
        "scourge" to "#d8483c",
        "atomix" to "#3fae74",
        "optimus" to "#2f4f8f",
        "orion" to "#e0703a",
        "warroom" to "#f2b75c",
    )

    val BASE_HEX: Map<String, String> = linkedMapOf(
        "--hb-void" to "#05070a",
        "--hb-base" to "#080b10",
        "--hb-petrol" to "#0e1319",
        "--hb-steel" to "#161d26",
        "--hb-text" to "#dbe6ec",
        "--hb-text-dim" to "#93a6b1",
        "--hb-text-faint" to "#5d6f7a",
        "--bg-code" to "#0a0f15",
        "--bg-code-header" to "#0e141b",
        "--hb-icon" to "#7c8f9b",
        "--hb-icon-dim" to "#5d6f7a",
        "--hb-icon-bright" to "#93a6b1",
    )

    /** Base colour, then alpha as the exact string JavaScript prints. */
    val BASE_RGBA: Map<String, Pair<String, String>> = linkedMapOf(
        "--hb-line" to ("#dbe6ec" to "0.08"),
        "--hb-line-bright" to ("#7fa4c4" to "0.3"),
        "--hb-edge-bright" to ("#a9c6dc" to "0.4"),
        "--bg-sidebar" to ("#0a0e14" to "0.55"),
        "--bg-hover" to ("#bed7eb" to "0.06"),
        "--bg-input" to ("#0a0e14" to "0.5"),
        "--bg-user-bubble" to ("#7fa4c4" to "0.16"),
        "--scrollbar-thumb" to ("#7fa4c4" to "0.28"),
        "--scrollbar-thumb-hover" to ("#a9c6dc" to "0.55"),
        "--glass-tint" to ("#e6eef6" to "0.07"),
        "--glass-tint-2" to ("#e6eef6" to "0.02"),
        "--glass-tint-hi" to ("#e6eef6" to "0.12"),
        "--glass-fill" to ("#070b11" to "0.42"),
        "--glass-menu" to ("#0b1016" to "0.95"),
    )

    /** Every theme, as what it changes from Stark. */
    val THEMES: Map<String, ThemeSpec> = linkedMapOf(
        "stark" to ThemeSpec(
        ),
        "modern" to ThemeSpec(
            hex = linkedMapOf("--hb-void" to "#050b18", "--hb-base" to "#0a1530", "--hb-petrol" to "#10203f", "--hb-steel" to "#1a3059", "--hb-text" to "#f2f6ff", "--hb-text-dim" to "#b8c8e4", "--hb-text-faint" to "#97abd0", "--bg-code" to "#070f22", "--bg-code-header" to "#0c1831", "--hb-icon" to "#b8c8e4", "--hb-icon-dim" to "#97abd0", "--hb-icon-bright" to "#d3e0f8"),
            rgba = linkedMapOf("--hb-line" to ("#dbe8ff" to "0.1"), "--hb-line-bright" to ("#dbe8ff" to "0.28"), "--hb-edge-bright" to ("#dbe8ff" to "0.4"), "--bg-sidebar" to ("#050b18" to "0.36"), "--bg-hover" to ("#dbe8ff" to "0.07"), "--bg-input" to ("#050b18" to "0.4"), "--bg-user-bubble" to ("#1f5ad2" to "1"), "--scrollbar-thumb" to ("#dbe8ff" to "0.2"), "--scrollbar-thumb-hover" to ("#dbe8ff" to "0.4"), "--glass-tint" to ("#dbe8ff" to "0.08"), "--glass-tint-2" to ("#dbe8ff" to "0.055"), "--glass-tint-hi" to ("#dbe8ff" to "0.15"), "--glass-fill" to ("#0a1530" to "0.3"), "--glass-menu" to ("#13254a" to "0.98")),
            evenLight = true,
            accentTint = listOf(0.62, 0.8, 0.35),
            field = listOf("#1a4183", "#122b5e", "#0b1938", "#071024"),
            tones = linkedMapOf("--tone-cyan" to "#e3f1ff", "--tone-steel" to "#cfe0ff", "--tone-ice" to "#ffffff", "--tone-ice-link" to "#ffffff", "--tone-ice-live" to "#ffffff", "--tone-ice-label" to "#e3f1ff", "--tone-ice-note" to "#dbe8ff", "--tone-text-minor" to "#dbe8ff", "--tone-text-gutter" to "#b4cffa", "--tone-text-frost" to "#ffffff", "--tone-text-code" to "#ffffff", "--tone-text-cell" to "#ffffff", "--tone-field-edge" to "#8fb4f5", "--tone-grey-text" to "#dbe8ff", "--tone-grey-label" to "#cfe0ff", "--tone-grey-bright" to "#ffffff", "--tone-grey-note" to "#eaf2ff", "--tone-grey-dim" to "#b4cffa", "--tone-grey-off" to "#8fb4f5", "--tone-grey-faint" to "#b4cffa", "--tone-amber" to "#ffdc9c", "--tone-amber-bright" to "#ffe7bd", "--tone-amber-text" to "#ffdc9c", "--tone-amber-edge" to "#ffdc9c", "--tone-amber-watch" to "#ffdc9c", "--tone-amber-soft" to "#ffe0b8", "--tone-amber-folder" to "#ffdc9c", "--tone-orange-edit" to "#ffd0a3", "--tone-red" to "#ffb9ae", "--tone-danger-text" to "#ffc9c0", "--tone-danger-soft" to "#ffc9c0", "--tone-danger-coral" to "#ffc9c0", "--tone-danger-offline" to "#ffc9c0", "--tone-danger-failed" to "#ffb9ae", "--tone-danger-prompt" to "#ffc0c9", "--tone-danger-urgent" to "#ffb9ae", "--tone-danger-delete" to "#ffb9ae", "--tone-danger-tool" to "#ffb9ae", "--tone-danger-error" to "#ffc0c0", "--tone-emergency" to "#ffb9ae", "--tone-daybreak" to "#ffd2c4", "--tone-green" to "#a8f5cb", "--tone-green-on" to "#a8f5cb", "--tone-green-budget" to "#a8f5cb", "--tone-green-text" to "#c4f9dc", "--tone-green-pass" to "#a8f5cb", "--tone-green-added" to "#a8f5cb", "--tone-diff-added" to "#c4f9dc", "--tone-diff-removed" to "#ffd0cb", "--tone-token-inserted" to "#a8f5cb", "--tone-tag-green" to "#a8f5cb", "--tone-tag-blue" to "#cfe6ff", "--tone-tag-pink" to "#f8d2ff", "--tone-tag-yellow" to "#ffeaa0", "--tone-tag-teal" to "#a6f3e0"),
            huedTones = linkedMapOf("--tone-ink-void" to "#030712", "--tone-ink-night" to "#050b18", "--tone-ink-well" to "#070f22", "--tone-ink-base" to "#0a1530", "--tone-ink-panel" to "#0c1935", "--tone-ink-teal" to "#050b18", "--tone-ink-slab" to "#0c1935", "--tone-ink-raised" to "#13254a", "--tone-ink-field" to "#0c1935", "--tone-ink-dot" to "#465c88", "--tone-ink-muted" to "#5a719e"),
            fonts = "system",
            corners = 1.15f,
            plainType = true,
            glass = false,
            rimWhite = 0f,
        ),
        "stealth" to ThemeSpec(
            hex = linkedMapOf("--hb-void" to "#000000", "--hb-base" to "#030303", "--hb-petrol" to "#0d0d0d", "--hb-steel" to "#1b1b1b", "--hb-text" to "#ededed", "--hb-text-dim" to "#a3a3a3", "--hb-text-faint" to "#7a7a7a", "--bg-code" to "#080808", "--bg-code-header" to "#101010", "--hb-icon" to "#8c8c8c", "--hb-icon-dim" to "#7a7a7a", "--hb-icon-bright" to "#b5b5b5"),
            rgba = linkedMapOf("--hb-line" to ("#ffffff" to "0.09"), "--bg-sidebar" to ("#000000" to "1"), "--bg-hover" to ("#ffffff" to "0.05"), "--bg-input" to ("#0a0a0a" to "1"), "--glass-tint" to ("#ffffff" to "0.045"), "--glass-tint-2" to ("#ffffff" to "0.045"), "--glass-tint-hi" to ("#ffffff" to "0.09"), "--glass-fill" to ("#070707" to "1"), "--glass-menu" to ("#0d0d0d" to "1")),
            accentFloor = 0.2,
            fonts = "condensed",
            corners = 0.15f,
            glass = false,
            rimWhite = 0.1f,
        ),
        "mark1" to ThemeSpec(
            hex = linkedMapOf("--hb-void" to "#020704", "--hb-base" to "#030a06", "--hb-petrol" to "#07150d", "--hb-steel" to "#0e2618", "--hb-text" to "#a4ecc0", "--hb-text-dim" to "#63bd87", "--hb-text-faint" to "#469166", "--bg-code" to "#030a06", "--bg-code-header" to "#07150d", "--hb-icon" to "#63bd87", "--hb-icon-dim" to "#469166", "--hb-icon-bright" to "#8adfab"),
            rgba = linkedMapOf("--hb-line" to ("#50c980" to "0.22"), "--hb-line-bright" to ("#50c980" to "0.55"), "--hb-edge-bright" to ("#7ff0ab" to "0.8"), "--bg-sidebar" to ("#030a06" to "0.94"), "--bg-hover" to ("#50c980" to "0.1"), "--bg-input" to ("#030a06" to "1"), "--bg-user-bubble" to ("#50c980" to "0.14"), "--glass-tint" to ("#50c980" to "0.06"), "--glass-tint-2" to ("#50c980" to "0.03"), "--glass-tint-hi" to ("#50c980" to "0.16"), "--glass-fill" to ("#030a06" to "0.94"), "--glass-menu" to ("#05100a" to "1")),
            evenLight = true,
            accentFloor = 0.28,
            huedTones = linkedMapOf("--tone-white" to "#d3ffe3", "--tone-text-ice" to "#c4f7d6", "--tone-text-frost" to "#a4ecc0", "--tone-text-code" to "#a4ecc0", "--tone-text-mist" to "#a4ecc0", "--tone-text-field" to "#a4ecc0", "--tone-text-minor" to "#63bd87", "--tone-text-gutter" to "#469166", "--tone-text-title" to "#c4f7d6", "--tone-text-bubble" to "#a4ecc0", "--tone-text-active" to "#c4f7d6", "--tone-text-brand" to "#c4f7d6", "--tone-text-heading" to "#c4f7d6", "--tone-text-cell" to "#a4ecc0", "--tone-cyan" to "#63d98f", "--tone-steel" to "#63bd87", "--tone-ice" to "#8adfab", "--tone-ice-link" to "#a4ecc0", "--tone-ice-live" to "#a4ecc0", "--tone-ice-label" to "#8adfab", "--tone-ice-note" to "#8adfab", "--tone-grey-text" to "#63bd87", "--tone-grey-label" to "#63bd87", "--tone-grey-bright" to "#a4ecc0", "--tone-grey-note" to "#a4ecc0", "--tone-grey-dim" to "#469166", "--tone-grey-off" to "#33704d", "--tone-grey-faint" to "#469166", "--tone-ink-void" to "#020704", "--tone-ink-night" to "#020704", "--tone-ink-well" to "#030a06", "--tone-ink-base" to "#030a06", "--tone-ink-panel" to "#05100a", "--tone-ink-teal" to "#020704", "--tone-ink-slab" to "#07150d", "--tone-ink-raised" to "#0a1c12", "--tone-ink-field" to "#07150d", "--tone-ink-dot" to "#33704d", "--tone-ink-muted" to "#33704d"),
            fonts = "mono",
            corners = 0f,
            glass = false,
            rimWhite = 0f,
            rimAccent = 0.38f,
        ),
    )

    /** The fixed colours in the order [Tone] reads them. */
    val TONES: List<Pair<String, String>> = listOf(
        "--tone-white" to "#ffffff",
        "--tone-black" to "#000000",
        "--tone-ink-void" to "#020408",
        "--tone-ink-base" to "#080b10",
        "--tone-ink-night" to "#05080a",
        "--tone-ink-well" to "#060c12",
        "--tone-ink-panel" to "#0c1018",
        "--tone-ink-teal" to "#04121a",
        "--tone-ink-slab" to "#0a1420",
        "--tone-ink-raised" to "#161a24",
        "--tone-ink-field" to "#101b25",
        "--tone-ink-dot" to "#162a33",
        "--tone-ink-muted" to "#333333",
        "--tone-ink-blood" to "#090304",
        "--tone-ink-blood-raised" to "#1c1416",
        "--tone-text-ice" to "#ecf6f9",
        "--tone-text-frost" to "#dcedf3",
        "--tone-text-code" to "#cfe7ee",
        "--tone-text-mist" to "#e6edf3",
        "--tone-text-title" to "#eef7fa",
        "--tone-text-bubble" to "#e7f0f5",
        "--tone-text-active" to "#eaf3f7",
        "--tone-text-brand" to "#eaf6fa",
        "--tone-text-heading" to "#e9f5f9",
        "--tone-text-cell" to "#d7eef5",
        "--tone-text-selected" to "#eafaff",
        "--tone-sheen-from" to "#e8f0f6",
        "--tone-text-field" to "#edf4fa",
        "--tone-text-minor" to "#9bbac5",
        "--tone-text-gutter" to "#46818f",
        "--tone-wash" to "#c6daeb",
        "--tone-wash-pill" to "#a0c8d7",
        "--tone-wash-option" to "#9ebdca",
        "--tone-clock" to "#dbe6ec",
        "--tone-field-edge" to "#384858",
        "--tone-cyan" to "#36abca",
        "--tone-steel" to "#7fa4c4",
        "--tone-ice" to "#5fcce6",
        "--tone-ice-link" to "#8ee6f5",
        "--tone-ice-live" to "#bfe6f2",
        "--tone-ice-label" to "#9adbe8",
        "--tone-ice-note" to "#9ac8d7",
        "--tone-caret" to "#96e1f5",
        "--tone-caret-glow" to "#beebfa",
        "--tone-signal" to "#00a3ff",
        "--tone-grey-text" to "#9aa0a6",
        "--tone-grey-label" to "#8b949e",
        "--tone-grey-bright" to "#c9d1d9",
        "--tone-grey-note" to "#c3cad3",
        "--tone-grey-dim" to "#5f6368",
        "--tone-grey-off" to "#4a4e52",
        "--tone-grey-faint" to "#6e7681",
        "--tone-amber" to "#d99c44",
        "--tone-amber-bright" to "#f2b75c",
        "--tone-amber-text" to "#d3a04a",
        "--tone-amber-edge" to "#d39a3a",
        "--tone-amber-watch" to "#d9a441",
        "--tone-amber-soft" to "#e5b07c",
        "--tone-amber-folder" to "#d29922",
        "--tone-orange-edit" to "#fb923c",
        "--tone-red" to "#c84a3a",
        "--tone-alarm" to "#d8483c",
        "--tone-lockdown" to "#e8564a",
        "--tone-emergency" to "#e0533d",
        "--tone-danger-text" to "#e5897c",
        "--tone-danger-soft" to "#e88a7c",
        "--tone-danger-coral" to "#f28484",
        "--tone-danger-offline" to "#d98a7a",
        "--tone-danger-offline-text" to "#7d6660",
        "--tone-danger-offline-fill" to "#56221e",
        "--tone-danger-failed" to "#e5484d",
        "--tone-danger-prompt" to "#ff6b80",
        "--tone-danger-urgent" to "#ff6a58",
        "--tone-danger-delete" to "#ff6b6b",
        "--tone-danger-tool" to "#ff5a5a",
        "--tone-danger-deep" to "#a03228",
        "--tone-danger-party" to "#e8a196",
        "--tone-danger-close" to "#e81123",
        "--tone-danger-error" to "#f87171",
        "--tone-daybreak" to "#e69883",
        "--tone-green" to "#4fa377",
        "--tone-green-on" to "#5cc98f",
        "--tone-green-budget" to "#5fc78f",
        "--tone-green-text" to "#8fdcb3",
        "--tone-green-pass" to "#7fd6a2",
        "--tone-green-added" to "#4ade80",
        "--tone-diff-added" to "#86efac",
        "--tone-diff-removed" to "#fca5a5",
        "--tone-token-inserted" to "#8fd39a",
        "--tone-tag-green" to "#51cf66",
        "--tone-tag-blue" to "#4dabf7",
        "--tone-tag-pink" to "#e599f7",
        "--tone-tag-yellow" to "#ffd43b",
        "--tone-tag-teal" to "#20c997",
        "--tone-chart-gold" to "#e8b96c",
        "--tone-chart-violet" to "#b8a3e8",
        "--tone-file-pdf" to "#e88a7c",
        "--tone-file-pdf-deep" to "#a9463a",
        "--tone-file-doc" to "#7fa4c4",
        "--tone-file-doc-deep" to "#3d5872",
        "--tone-file-slides" to "#e0a86c",
        "--tone-file-slides-deep" to "#a06b32",
        "--tone-file-sheet" to "#7fc79f",
        "--tone-file-sheet-deep" to "#3f7a5c",
        "--tone-file-other" to "#a9c6dc",
        "--tone-file-other-deep" to "#5b7691",
        "--tone-map-ground" to "#070b10",
        "--tone-map-water" to "#0b1a22",
        "--tone-map-land" to "#0d141b",
        "--tone-map-land-edge" to "#13202a",
        "--tone-map-street" to "#243543",
        "--tone-map-road" to "#314654",
        "--tone-map-highway" to "#2c5566",
        "--tone-map-border" to "#2a3a45",
        "--tone-map-label" to "#8fb6c6",
        "--tone-map-label-minor" to "#6f97a8",
        "--tone-map-halo" to "#050a0e",
        "--tone-map-route-case" to "#0a1a22",
        "--tone-map-route-dim" to "#1d5d70",
        "--tone-map-panel" to "#060e16",
        "--tone-map-here" to "#4da3ff",
        "--tone-map-here-text" to "#cfe6ff",
        "--tone-traffic-clear" to "#3fd08a",
        "--tone-traffic-slow" to "#e8b53c",
        "--tone-traffic-jam" to "#e0533d",
        "--tone-google-blue" to "#4285f4",
        "--tone-google-green" to "#34a853",
        "--tone-google-yellow" to "#fbbc05",
        "--tone-google-red" to "#ea4335",
        "--tone-microsoft" to "#4f8ff7",
        "--tone-microsoft-red" to "#f25022",
        "--tone-microsoft-green" to "#7fba00",
        "--tone-microsoft-blue" to "#00a4ef",
        "--tone-microsoft-yellow" to "#ffb900",
        "--tone-go-card" to "#081018",
        "--tone-go-selected-text" to "#f3e2c4",
        "--tone-go-amber-text" to "#f6d9a8",
        "--tone-go-unknown-agent" to "#5d7f8a",
        "--tone-go-hover" to "#bed7eb",
        "--tone-go-chart-violet" to "#9b72cf",
        "--tone-go-paper" to "#f7f7f8",
    )

    const val WHITE = "#ffffff"
    const val BLACK = "#000000"
    const val VOID_GREY = "#050505"
    const val UNKNOWN_AGENT = "#5d7f8a"

    /** The resting glass rim: neutral white, never re-hued. */
    const val EDGE = "rgba(255, 255, 255, 0.1)"
}

/** Agent accents as Compose colours. */
object AgentTone {
    val speda = Color(0xFF36ABCA)
    val sentinel = Color(0xFFD99C44)
    val nightcrawler = Color(0xFF9165E6)
    val ultron = Color(0xFF9E9E9E)
    val scourge = Color(0xFFD8483C)
    val atomix = Color(0xFF3FAE74)
    val optimus = Color(0xFF2F4F8F)
    val orion = Color(0xFFE0703A)
    val warroom = Color(0xFFF2B75C)
}

/** Colours that carry their own meaning, as the current theme shows them. */
object Tone {
    val white: Color get() = Look.tone(0)
    val black: Color get() = Look.tone(1)
    val inkVoid: Color get() = Look.tone(2)
    val inkBase: Color get() = Look.tone(3)
    val inkNight: Color get() = Look.tone(4)
    val inkWell: Color get() = Look.tone(5)
    val inkPanel: Color get() = Look.tone(6)
    val inkTeal: Color get() = Look.tone(7)
    val inkSlab: Color get() = Look.tone(8)
    val inkRaised: Color get() = Look.tone(9)
    val inkField: Color get() = Look.tone(10)
    val inkDot: Color get() = Look.tone(11)
    val inkMuted: Color get() = Look.tone(12)
    val inkBlood: Color get() = Look.tone(13)
    val inkBloodRaised: Color get() = Look.tone(14)
    val textIce: Color get() = Look.tone(15)
    val textFrost: Color get() = Look.tone(16)
    val textCode: Color get() = Look.tone(17)
    val textMist: Color get() = Look.tone(18)
    val textTitle: Color get() = Look.tone(19)
    val textBubble: Color get() = Look.tone(20)
    val textActive: Color get() = Look.tone(21)
    val textBrand: Color get() = Look.tone(22)
    val textHeading: Color get() = Look.tone(23)
    val textCell: Color get() = Look.tone(24)
    val textSelected: Color get() = Look.tone(25)
    val sheenFrom: Color get() = Look.tone(26)
    val textField: Color get() = Look.tone(27)
    val textMinor: Color get() = Look.tone(28)
    val textGutter: Color get() = Look.tone(29)
    val wash: Color get() = Look.tone(30)
    val washPill: Color get() = Look.tone(31)
    val washOption: Color get() = Look.tone(32)
    val clock: Color get() = Look.tone(33)
    val fieldEdge: Color get() = Look.tone(34)
    val cyan: Color get() = Look.tone(35)
    val steel: Color get() = Look.tone(36)
    val ice: Color get() = Look.tone(37)
    val iceLink: Color get() = Look.tone(38)
    val iceLive: Color get() = Look.tone(39)
    val iceLabel: Color get() = Look.tone(40)
    val iceNote: Color get() = Look.tone(41)
    val caret: Color get() = Look.tone(42)
    val caretGlow: Color get() = Look.tone(43)
    val signal: Color get() = Look.tone(44)
    val greyText: Color get() = Look.tone(45)
    val greyLabel: Color get() = Look.tone(46)
    val greyBright: Color get() = Look.tone(47)
    val greyNote: Color get() = Look.tone(48)
    val greyDim: Color get() = Look.tone(49)
    val greyOff: Color get() = Look.tone(50)
    val greyFaint: Color get() = Look.tone(51)
    val amber: Color get() = Look.tone(52)
    val amberBright: Color get() = Look.tone(53)
    val amberText: Color get() = Look.tone(54)
    val amberEdge: Color get() = Look.tone(55)
    val amberWatch: Color get() = Look.tone(56)
    val amberSoft: Color get() = Look.tone(57)
    val amberFolder: Color get() = Look.tone(58)
    val orangeEdit: Color get() = Look.tone(59)
    val red: Color get() = Look.tone(60)
    val alarm: Color get() = Look.tone(61)
    val lockdown: Color get() = Look.tone(62)
    val emergency: Color get() = Look.tone(63)
    val dangerText: Color get() = Look.tone(64)
    val dangerSoft: Color get() = Look.tone(65)
    val dangerCoral: Color get() = Look.tone(66)
    val dangerOffline: Color get() = Look.tone(67)
    val dangerOfflineText: Color get() = Look.tone(68)
    val dangerOfflineFill: Color get() = Look.tone(69)
    val dangerFailed: Color get() = Look.tone(70)
    val dangerPrompt: Color get() = Look.tone(71)
    val dangerUrgent: Color get() = Look.tone(72)
    val dangerDelete: Color get() = Look.tone(73)
    val dangerTool: Color get() = Look.tone(74)
    val dangerDeep: Color get() = Look.tone(75)
    val dangerParty: Color get() = Look.tone(76)
    val dangerClose: Color get() = Look.tone(77)
    val dangerError: Color get() = Look.tone(78)
    val daybreak: Color get() = Look.tone(79)
    val green: Color get() = Look.tone(80)
    val greenOn: Color get() = Look.tone(81)
    val greenBudget: Color get() = Look.tone(82)
    val greenText: Color get() = Look.tone(83)
    val greenPass: Color get() = Look.tone(84)
    val greenAdded: Color get() = Look.tone(85)
    val diffAdded: Color get() = Look.tone(86)
    val diffRemoved: Color get() = Look.tone(87)
    val tokenInserted: Color get() = Look.tone(88)
    val tagGreen: Color get() = Look.tone(89)
    val tagBlue: Color get() = Look.tone(90)
    val tagPink: Color get() = Look.tone(91)
    val tagYellow: Color get() = Look.tone(92)
    val tagTeal: Color get() = Look.tone(93)
    val chartGold: Color get() = Look.tone(94)
    val chartViolet: Color get() = Look.tone(95)
    val filePdf: Color get() = Look.tone(96)
    val filePdfDeep: Color get() = Look.tone(97)
    val fileDoc: Color get() = Look.tone(98)
    val fileDocDeep: Color get() = Look.tone(99)
    val fileSlides: Color get() = Look.tone(100)
    val fileSlidesDeep: Color get() = Look.tone(101)
    val fileSheet: Color get() = Look.tone(102)
    val fileSheetDeep: Color get() = Look.tone(103)
    val fileOther: Color get() = Look.tone(104)
    val fileOtherDeep: Color get() = Look.tone(105)
    val mapGround: Color get() = Look.tone(106)
    val mapWater: Color get() = Look.tone(107)
    val mapLand: Color get() = Look.tone(108)
    val mapLandEdge: Color get() = Look.tone(109)
    val mapStreet: Color get() = Look.tone(110)
    val mapRoad: Color get() = Look.tone(111)
    val mapHighway: Color get() = Look.tone(112)
    val mapBorder: Color get() = Look.tone(113)
    val mapLabel: Color get() = Look.tone(114)
    val mapLabelMinor: Color get() = Look.tone(115)
    val mapHalo: Color get() = Look.tone(116)
    val mapRouteCase: Color get() = Look.tone(117)
    val mapRouteDim: Color get() = Look.tone(118)
    val mapPanel: Color get() = Look.tone(119)
    val mapHere: Color get() = Look.tone(120)
    val mapHereText: Color get() = Look.tone(121)
    val trafficClear: Color get() = Look.tone(122)
    val trafficSlow: Color get() = Look.tone(123)
    val trafficJam: Color get() = Look.tone(124)
    val googleBlue: Color get() = Look.tone(125)
    val googleGreen: Color get() = Look.tone(126)
    val googleYellow: Color get() = Look.tone(127)
    val googleRed: Color get() = Look.tone(128)
    val microsoft: Color get() = Look.tone(129)
    val microsoftRed: Color get() = Look.tone(130)
    val microsoftGreen: Color get() = Look.tone(131)
    val microsoftBlue: Color get() = Look.tone(132)
    val microsoftYellow: Color get() = Look.tone(133)
    val goCard: Color get() = Look.tone(134)
    val goSelectedText: Color get() = Look.tone(135)
    val goAmberText: Color get() = Look.tone(136)
    val goUnknownAgent: Color get() = Look.tone(137)
    val goHover: Color get() = Look.tone(138)
    val goChartViolet: Color get() = Look.tone(139)
    val goPaper: Color get() = Look.tone(140)
}
